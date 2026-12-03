"""Choose and measure one font for an entire single-line replacement."""
from dataclasses import dataclass, replace
import hashlib
from io import BytesIO
from pathlib import Path
import re
import subprocess
import sys

import pymupdf as fitz
from fontTools.cffLib import CFFFontSet
from fontTools.pens.boundsPen import BoundsPen
from fontTools.ttLib import TTFont, TTLibError, newTable
from fontTools.ttLib.tables._c_m_a_p import CmapSubtable

from pdfcore import fontassets, fontidentity, glyphstyle, textappearance, textedit
from pdfcore.pdfunicode import embedded_unicode_by_gid


@dataclass(frozen=True)
class FontMatch:
    runs: list[textedit.StyledRun]
    bounds: tuple[float, float, float, float]
    label: str
    exact: bool

    @property
    def fallback(self):
        return not self.exact


def _face_key(name):
    return re.sub(r"[^\w]", "", textedit.strip_subset_prefix(name).casefold())


def _same_face(resource_name, reported_name):
    resource, reported = _face_key(resource_name), _face_key(reported_name)
    # MuPDF's span font name can truncate a long subset PostScript name.
    # Only accept long prefixes; the unique-buffer check below rejects ties.
    return resource == reported or (len(reported) >= 20 and resource.startswith(reported))


def _restore_name(font, source_name):
    """Keep the source PDF's font name when its embedded outlines omit it."""
    if "name" in font or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 ,.\-]{0,62}", source_name):
        return
    postscript = re.sub(r"[^A-Za-z0-9.\-]", "", source_name)
    table = newTable("name")
    revision = font["head"].fontRevision
    for key, value in ((1, source_name), (4, source_name), (5, f"Version {revision:.4f}"), (6, postscript)):
        table.setName(value, key, 3, 1, 0x409)
    font["name"] = table


def _restore_subset_cmap(buffer, traces, name, authoritative):
    """PDF subsets often omit cmap; recover it from decoded Unicode/glyph pairs.

    Keep the glyph order and outlines intact. Never guess from character codes
    or use a glyph from a different face. CFF fonts retain their own mappings.
    """
    try:
        with TTFont(BytesIO(buffer), recalcTimestamp=False) as font:
            glyphs = font.getGlyphOrder()
            # Older FontTools raises KeyError rather than returning None for
            # PDF font subsets that deliberately omit the cmap table.
            mapping = dict((font.getBestCmap() if "cmap" in font else None) or {})
            authoritative = {cp: gid for cp, gid in authoritative.items() if 0 < gid < len(glyphs)}
            if "loca" in font:
                offsets = font["loca"].locations
                authoritative = {cp: gid for cp, gid in authoritative.items()
                                 if offsets[gid] != offsets[gid + 1] or chr(cp).isspace()}
            mapping.update((codepoint, glyphs[gid]) for codepoint, gid in authoritative.items())
            conflicts = set()
            observed = {}
            for trace in traces:
                if _face_key(trace["font"]) != _face_key(name):
                    continue
                for codepoint, gid, *_ in trace["chars"]:
                    if not (0 < codepoint < 0x110000 and codepoint != 0xfffd
                            and 0 < gid < len(glyphs)):
                        continue
                    if codepoint in observed and observed[codepoint] != glyphs[gid]:
                        conflicts.add(codepoint)
                    if codepoint in authoritative and authoritative[codepoint] != gid:
                        conflicts.add(codepoint)
                    observed[codepoint] = glyphs[gid]
            mapping.update(observed)
            for codepoint in conflicts:
                mapping.pop(codepoint, None)
            # MuPDF traces the ordinary space glyph as NBSP for some subsets.
            if 0xa0 in mapping:
                mapping.setdefault(0x20, mapping[0xa0])
            if not mapping:
                return buffer
            cmap = newTable("cmap")
            cmap.tableVersion = 0
            table = CmapSubtable.newSubtable(12)
            table.platformID, table.platEncID, table.language = 3, 10, 0
            table.cmap = mapping
            cmap.tables = [table]
            font["cmap"] = cmap
            _restore_name(font, name)
            output = BytesIO()
            font.save(output)
            return output.getvalue()
    except Exception:  # unsupported/malformed program: coverage decides fallback
        return buffer


def _original_unicode_map(doc, xrefs, glyph_count, wanted):
    """Read the PDF's own Unicode mapping for this verified font resource.

    A shared font program doesn't identify which PDF encoding drew the
    selection. If multiple resources wrap it, require agreement for the
    characters being edited and bound the number of CMaps we inspect.
    """
    if len(xrefs) > 4:
        return None
    maps = iter(embedded_unicode_by_gid(doc, xref, glyph_count) for xref in xrefs)
    authoritative = next(maps, {})
    for other in maps:
        if any(authoritative.get(cp) != other.get(cp) for cp in wanted):
            return None
    return authoritative


def _embedded_face(doc, page_index, span, text="", appearance=None):
    candidates = {}
    external_match = False
    for entry in doc.get_page_fonts(page_index):
        if entry[1] == "n/a":
            external_match |= _same_face(entry[3], span.font)
            continue
        try:
            buffer = doc.extract_font(entry[0])[3]
            if not buffer:
                continue
            matches = _same_face(entry[3], span.font)
            if not matches:
                # Type0 resources and their CID descendants may record
                # different names for the same face. Extraction uses the
                # descendant's name in many Office PDFs.
                descendants = doc.xref_get_key(entry[0], "DescendantFonts")[1]
                for xref in re.findall(r"(\d+)\s+\d+\s+R", descendants):
                    kind, name = doc.xref_get_key(int(xref), "BaseFont")
                    if kind == "name" and _same_face(name.lstrip("/"), span.font):
                        matches = True
                        break
            if not matches:
                # The PDF resource can say "Arial Regular" while extraction
                # reports "ArialMT". Match aliases recorded in this very font,
                # rather than guessing a family or borrowing another weight.
                try:
                    with TTFont(BytesIO(buffer), lazy=True) as font:
                        matches = any(_same_face(n.toUnicode(), span.font)
                                      for n in font["name"].names if n.nameID in (4, 6))
                except Exception:
                    matches = False
            if matches:
                candidates.setdefault(buffer, set()).add(entry[0])
        except (RuntimeError, ValueError):
            continue
    # Distinct subsets can share a name. Without a unique resource identity,
    # borrowing their glyph indices could change the actual letter shapes.
    if external_match or not candidates:
        return None
    ambiguous_name = len(candidates) != 1
    if ambiguous_name:
        digest = textappearance.capture_font_digest(doc[page_index], span, appearance)
        if not digest:
            return None
        candidates = {program: xrefs for program, xrefs in candidates.items()
                      if hashlib.sha256(program).hexdigest() == digest}
        if len(candidates) != 1:
            return None
    buffer, xrefs = next(iter(candidates.items()))
    try:
        font = fitz.Font(fontbuffer=buffer)
        wanted = {ord(c) for c in span.text + text if not c.isspace()}
        authoritative = _original_unicode_map(doc, xrefs, font.glyph_count, wanted)
        if authoritative is None:
            return None
        glyphs = {cp: font.has_glyph(cp) for cp in wanted}
        # A PDF can assign a different Unicode identity to an existing glyph.
        # Character availability in the raw font isn't proof that it agrees
        # with the PDF. Rebuild only if the relevant maps actually differ.
        disagrees = any(cp in authoritative and authoritative[cp] != gid for cp, gid in glyphs.items())
        name_missing = font.name in {"", "(null)"} and span.font != "(null)"
        if name_missing or disagrees or not all(glyphs.values()):
            # Traces with the same display name may carry unrelated GIDs.
            # An ambiguous name can use only the selected resource's map.
            traces = [] if ambiguous_name or len(xrefs) > 1 else doc[page_index].get_texttrace()
            buffer = _restore_subset_cmap(buffer, traces, span.font, authoritative)
            font = fitz.Font(fontbuffer=buffer)
            if any(font.has_glyph(cp) not in (0, gid) for cp, gid in authoritative.items() if cp in wanted):
                return None
        return buffer, font
    except (RuntimeError, ValueError):
        return None


def _latin_code(span, font=None):
    flags = span.flags
    if font is not None:
        # Some PDF descriptors mislabel a sans face as serif. Prefer the
        # actual embedded face and its name over those document flags.
        flags = sum(bit for key, bit in (("mono", textedit.FLAG_MONOSPACED),
                    ("serif", textedit.FLAG_SERIFED), ("bold", textedit.FLAG_BOLD),
                    ("italic", textedit.FLAG_ITALIC)) if font.flags.get(key))
    mapped = textedit.map_font_to_base14(span.font, flags)
    if mapped:
        return mapped
    name = span.font.casefold()
    if any(word in name for word in ("sans", "calibri", "aptos", "segoe", "黑")):
        family = "helv"
    elif any(word in name for word in ("serif", "roman", "song", "simsun", "宋")):
        family = "tiro"
    else:
        family = "cour" if flags & textedit.FLAG_MONOSPACED else (
            "tiro" if flags & textedit.FLAG_SERIFED else "helv")
    bold = bool(flags & textedit.FLAG_BOLD) or any(
        word in name for word in ("bold", "heavy", "black"))
    italic = bool(flags & textedit.FLAG_ITALIC) or any(
        word in name for word in ("italic", "oblique"))
    return textedit._BASE14_CODES[family][int(bold) + 2 * int(italic)]


def _regular_latin_code(code):
    for regular, bold, italic, bold_italic in textedit._BASE14_CODES.values():
        if code in (regular, bold):
            return regular
        if code in (italic, bold_italic):
            return italic
    return code


def _covered_characters(buffer, font, text, original_text):
    """A nonzero glyph ID is insufficient: CFF subsets keep empty slots.

    Inspect the outlines too, or an apparently supported new letter can be
    saved as searchable text that is completely invisible on the page.
    """
    wanted = {c for c in text if font.has_glyph(ord(c))}
    try:
        try:
            source = TTFont(BytesIO(buffer))
        except TTLibError:
            cff = CFFFontSet()
            cff.decompile(BytesIO(buffer), None)
            top = cff[cff.fontNames[0]]
            order, glyphs = top.charset, top.CharStrings
            source = None
        else:
            order, glyphs = source.getGlyphOrder(), source.getGlyphSet()
        try:
            covered = set()
            for char in wanted:
                if char.isspace():
                    covered.add(char)
                    continue
                gid = font.has_glyph(ord(char))
                if gid >= len(order):
                    continue
                pen = BoundsPen(glyphs)
                glyphs[order[gid]].draw(pen)
                if pen.bounds is not None:
                    covered.add(char)
            return covered
        finally:
            if source is not None:
                source.close()
    except Exception:  # unsupported font program: retain only observed glyphs
        return wanted & set(original_text)


def _serif_name(name):
    return any(word in name.casefold() for word in (
        "song", "simsun", "ming", "mincho", "serif", "times", "roman", "jigmo",
        "babelstone", "宋", "明", "kai", "楷",
    ))


def _cjk_code(span):
    name = span.font.casefold()
    if any(word in name for word in ("sans", "heiti", "simhei", "黑体", "黑體", "gothic")):
        return "china-s"
    if _serif_name(name) or span.flags & textedit.FLAG_SERIFED:
        return "china-ss"
    return "china-s"


_CJK_ORIGINALS = {"heiti": "china-s", "song": "china-ss",
                  "fangti": "china-t", "ming": "china-ts",
                  "gothic": "japan", "mincho": "japan-s",
                  "dotum": "korea", "batang": "korea-s"}


def _builtin_covers(code, font, char):
    value = ord(char)
    # CJK predefined CMaps accept UTF-16, but omit several non-CJK symbols.
    if code in _CJK_ORIGINALS.values():
        return (value < 128 or 0x2e80 <= value <= 0xffff) and bool(font.has_glyph(value))
    return value <= 255 and bool(font.has_glyph(value))


def _has_cjk(text):
    return any(0x2e80 <= ord(c) <= 0xd7ff or 0xf900 <= ord(c) <= 0xfaff
               or 0xff00 <= ord(c) <= 0xffef or 0x20000 <= ord(c) <= 0x323af for c in text)


def _system_cjk_sources(serif, bold):
    if sys.platform == "darwin":
        fonts = Path("/System/Library/Fonts")
        if serif:
            # Songti SC has separate Light, Regular and Bold faces in the TTC.
            yield fonts / "Supplemental/Songti.ttc", 1 if bold else 6
        else:
            face = "Medium" if bold else "Light"
            yield fonts / f"STHeiti {face}.ttc", 1
    elif sys.platform.startswith("linux"):
        family = ("Noto Serif CJK SC,Source Han Serif SC,AR PL UMing CN" if serif
                  else "Noto Sans CJK SC,Source Han Sans SC,WenQuanYi Zen Hei")
        weight = "bold" if bold else "regular"
        try:
            result = subprocess.run(
                ["fc-match", "-f", "%{file}\n%{index}\n", f"{family}:lang=zh-cn:weight={weight}"],
                capture_output=True, check=True, text=True, timeout=1,
            )
            path, index = result.stdout.splitlines()
            yield Path(path), int(index)
        except (OSError, ValueError, subprocess.SubprocessError):
            return


def _visible_face(buffer, text, *, bold=None, italic=None, label=None):
    if buffer:
        face = fitz.Font(fontbuffer=buffer)
        if bold is not None and face.is_bold != bold:
            return None
        if italic is not None and face.is_italic != italic:
            return None
        if set(text) <= _covered_characters(buffer, face, text, ""):
            return buffer, label or face.name
    return None


def _system_cjk_face(text, code, bold):
    for path, index in _system_cjk_sources(code == "china-ss", bold):
        try:
            with TTFont(path, fontNumber=index, lazy=True, recalcTimestamp=False) as font:
                match = _visible_face(fontassets.subset_buffer(font, text), text, bold=bold)
                # Fontconfig can return its default rather than the requested
                # family. Don't accept a sans face for a Song/serif request.
                if match and (code != "china-ss" or _serif_name(match[1])):
                    return match
        except fontassets.FONT_ERRORS:
            continue
    return None


def _portable_cjk(text, serif, bold, weight=None):
    weight = weight if weight is not None else (700 if bold else 400)
    label = {100: "Thin", 200: "ExtraLight", 300: "Light", 400: "Regular", 500: "Medium",
             600: "SemiBold", 700: "Bold", 800: "ExtraBold", 900: "Black"}
    name = ("Noto Serif SC" if serif else "Noto Sans SC") + " " + label[weight]
    try:
        return _visible_face(fontassets.noto(text, serif, weight), text, label=name)
    except fontassets.FONT_ERRORS:
        return None


def _wide_cjk(text):
    try:
        return _visible_face(fontassets.extended_han(text), text, label="零一广覆盖黑体")
    except fontassets.FONT_ERRORS:
        return None


def _wide_serif(text):
    try:
        return _visible_face(fontassets.extended_serif(text), text, bold=False, label="零一广覆盖宋体")
    except fontassets.FONT_ERRORS:
        return None


def _without_inherited_stroke(style):
    appearance = style.appearance
    if appearance is None or appearance.stroke is None:
        return style
    fill_visible = appearance.fill is not None and appearance.fill_opacity > 0
    fill = appearance.fill if fill_visible else appearance.stroke
    opacity = appearance.fill_opacity if fill_visible else appearance.stroke_opacity
    return replace(style, appearance=replace(appearance, fill=fill, fill_opacity=opacity,
                                               stroke=None, stroke_width=0, stroke_opacity=1))


def _imported_styles(data, text, base, *, original=None, source=None, bold=False, italic=False):
    if not data:
        return
    if original and source is None:
        return
    match = (lambda name: _same_face(name, original)) if original else None
    verify = (lambda candidate: fontidentity.matches_face(source, candidate)) if original else None
    try:
        for buffer, name in fontassets.imported_subsets(data, text, match,
                                                       weight=(700 if bold else 400) if original else None,
                                                       verify=verify):
            if _visible_face(buffer, text, bold=bold if original else None, italic=italic if original else None):
                yield replace(base, fontbuffer=buffer, font_label=name), True
    except fontassets.FONT_ERRORS:
        return


def _native_code(doc, page_index, span):
    """Recognize the actual standard resource, never a metric substitute."""
    key = _face_key(span.font)
    matches = [entry for entry in doc.get_page_fonts(page_index) if _face_key(entry[3]) == key]
    if not matches or any(entry[1] != "n/a" for entry in matches):
        return None
    code = _CJK_ORIGINALS.get(key)
    if code:
        encoding = {"china-s": "UniGB", "china-ss": "UniGB", "china-t": "UniCNS", "china-ts": "UniCNS",
                    "japan": "UniJIS", "japan-s": "UniJIS", "korea": "UniKS", "korea-s": "UniKS"}[code] + "-UTF16-H"
        return code if all(entry[2] == "Type0" and entry[5] == encoding for entry in matches) else None
    code = span.base14
    if code and _face_key(fitz.Font(code).name) == key:
        if all(entry[2] == "Type1" and entry[5] == "WinAnsiEncoding" for entry in matches):
            return code
    return None


_NOTO_WEIGHTS = {"thin": 100, "extralight": 200, "light": 300, "regular": 400,
                 "medium": 500, "semibold": 600, "bold": 700, "extrabold": 800, "black": 900}


def _bundled_original(span, source, text, base):
    """Re-open a matching shipped Noto face, without relaxing verification."""
    match = re.fullmatch(r"noto(serif|sans)sc([a-z]*)", _face_key(span.font))
    if not match:
        return None
    family, style = match.groups()
    if style and style not in _NOTO_WEIGHTS:
        return None
    serif, weight = family == "serif", _NOTO_WEIGHTS.get(style, 400)
    sample = fontidentity.sample_text(source)
    if not sample:
        return None
    try:
        comparison = fontassets.noto(text + sample, serif, weight)
        if comparison is None or not fontidentity.matches(source, comparison):
            return None
        subset = fontassets.noto(text, serif, weight)
        if _visible_face(subset, text):
            return replace(base, fontbuffer=subset, font_label=span.font)
    except fontassets.FONT_ERRORS:
        return None
    return None


def _replacement_styles(doc, page_index, span, text, base, imported, face, allow_substitute,
                        font_library):
    if face and set(text) <= _covered_characters(face[0], face[1], text, span.text):
        yield replace(base, fontbuffer=face[0], font_label=span.font), True
    original_code = _native_code(doc, page_index, span)
    if original_code:
        original = fitz.Font(original_code)
        if all(_builtin_covers(original_code, original, c) for c in text):
            yield replace(base, code=original_code, font_label=span.font), True

    latin = fitz.Font(_latin_code(span, face[1] if face else None))
    yield from _imported_styles(imported, text, base, original=span.font,
                                source=face[0] if face else None,
                                bold=latin.is_bold, italic=latin.is_italic)
    if face and font_library is not None:
        for source_font in font_library.candidates(span.font):
            yield from _imported_styles(source_font, text, base, original=span.font, source=face[0],
                                        bold=latin.is_bold, italic=latin.is_italic)
    if face:
        original = _bundled_original(span, face[0], text, base)
        if original is not None:
            yield original, True
    if not allow_substitute:
        return
    cjk_text = _has_cjk(text) or _has_cjk(span.text)
    if not cjk_text:
        regular = fitz.Font(_regular_latin_code(_latin_code(span, face[1] if face else None)))
        if all(regular.has_glyph(ord(c)) for c in text):
            yield replace(base, fontbuffer=regular.buffer, font_label=regular.name), False

    code = _cjk_code(span)
    serif = code == "china-ss"
    if cjk_text and not _face_key(span.font).startswith("droidsansfallback"):
        calibration = None
        if face:
            sample = span.text
            if len(set(sample)) < 3:
                # The restored embedded cmap can supply samples even for a short field.
                sample += "".join(chr(cp) for cp in face[1].valid_codepoints()
                                  if 0x4e00 <= cp <= 0x9fff)[:24]
            calibration = glyphstyle.calibrate(face[0], fontassets.SERIF if serif else fontassets.SANS,
                                               sample, 400, maximum_weight=400)
        portable = _portable_cjk(text, serif, False, calibration.weight if calibration else None)
        if portable:
            buffer, name = portable
            style = replace(base, fontbuffer=buffer, font_label=name)
            if calibration:
                style = replace(style, visual_yscale=calibration.vertical_scale,
                                visual_baseline_delta=calibration.baseline_delta)
            yield style, False
        system = _system_cjk_face(text, code, False)
        if system:
            buffer, name = system
            yield replace(base, fontbuffer=buffer, font_label=name), False
        if serif:
            wide = _wide_serif(text)
            if wide:
                buffer, name = wide
                yield replace(base, fontbuffer=buffer, font_label=name), False
            return  # Never switch a Song/serif selection to an unrequested black face.

    # The bundled Unicode CJK face also has proportional Latin glyphs, unlike
    # the predefined CJK PDF fonts. Use one face for mixed-script text as well.
    cjk = fitz.Font("cjk")
    if all(cjk.has_glyph(ord(c)) for c in text):
        with TTFont(BytesIO(cjk.buffer), recalcTimestamp=False) as font:
            buffer_and_name = _visible_face(fontassets.subset_buffer(font, text), text)
        if buffer_and_name:
            buffer, name = buffer_and_name
            yield replace(base, fontbuffer=buffer, font_label=name), False
    wide = _wide_cjk(text)
    if wide:
        buffer, name = wide
        yield replace(base, fontbuffer=buffer, font_label=name), False


def _chosen_styles(text, base, choice, imported):
    if choice == "custom":
        yield from _imported_styles(imported, text, base)
    elif choice in {"china-s", "china-ss"}:
        primary = _portable_cjk(text, choice == "china-ss", False)
        if primary:
            buffer, name = primary
            yield replace(base, fontbuffer=buffer, font_label=name), True
        wide = _wide_serif(text) if choice == "china-ss" else _wide_cjk(text)
        if wide:
            buffer, name = wide
            yield replace(base, fontbuffer=buffer, font_label=name), True
    else:
        face = fitz.Font(choice)
        if all(_builtin_covers(choice, face, c) for c in text):
            yield replace(base, code=choice), True
        elif _visible_face(face.buffer, text):
            yield replace(base, fontbuffer=face.buffer, font_label=face.name), True


def _original_error(span, text, face, imported):
    name = span.font
    missing = ""
    if face:
        try:
            with TTFont(BytesIO(face[0]), lazy=True) as program:
                revision = program["head"].fontRevision if "head" in program else None
        except fontassets.FONT_ERRORS:
            revision = None
        if revision and revision > 0:
            name += f" v{revision:.2f}"
        covered = _covered_characters(face[0], face[1], text, span.text)
        missing_chars = list(dict.fromkeys(c for c in text if not c.isspace() and c not in covered))
        if missing_chars:
            missing = "缺少「" + "、".join(missing_chars[:8]) + ("…" if len(missing_chars) > 8 else "") + "」的字形。"
    next_step = ("已导入的字体未能验证为可用原字体，请检查版本与字形范围。"
                 if imported else "请导入对应版本的完整字体。")
    return ValueError(f"原字体 {name} {missing or '无法验证能完整写入。'}原文未改。{next_step}")


def resolve(doc, page_index, span, text, size, color, choice="auto", imported=None, *, font_library=None):
    """Return one measured run, or reject an edit no single font can write."""
    if not text.strip():
        return FontMatch([], (0, 0, 0, 0), span.font, True)
    text = text.rstrip()
    appearance = textappearance.capture(doc[page_index], span)
    if appearance and color != span.color:
        rgb = textedit.srgb_to_rgb(color)
        appearance = replace(appearance,
                             fill=rgb if appearance.fill is not None else None,
                             stroke=rgb if appearance.stroke is not None else None)
    if appearance and size != span.size:
        ratio = size / span.size
        appearance = replace(appearance, stroke_width=appearance.stroke_width * ratio,
                             tracking=appearance.tracking * ratio)
    base = textedit.TextStyle(size=size, color=color, underline=span.underline,
                              strike=span.strike, appearance=appearance)
    automatic = choice in {"auto", "compatible"}
    face = _embedded_face(doc, page_index, span, text, appearance) if automatic else None
    styles = (_replacement_styles(doc, page_index, span, text, base, imported, face, choice == "compatible",
                                  font_library)
              if automatic else _chosen_styles(text, base, choice, imported))
    for style, exact in styles:
        if not automatic or not exact:
            style = _without_inherited_stroke(style)
        runs = [textedit.StyledRun(text, style)]
        try:
            bounds = textedit.measure_span_runs(runs)
        except (ValueError, RuntimeError):
            continue  # Try the next complete face, never some of its glyphs.
        return FontMatch(runs, bounds, style.font_label or style.code, exact)
    if choice == "auto":
        raise _original_error(span, text, face, imported)
    if choice == "china-ss" or (choice == "compatible" and _cjk_code(span) == "china-ss"
                               and (_has_cjk(text) or _has_cjk(span.text))):
        raise ValueError("宋体字库无法写完整段，原文未改。可导入完整字体，或手动选择另一种字体。")
    if choice != "compatible":
        raise ValueError("所选字体无法完整写入。请切换「保留原字体」或导入能显示整段的字体。")
    raise ValueError("当前字体无法完整写入。可导入能显示整段的字体，或修改输入。")


def new_text_style(text, size, color):
    # Newlines are handled by the actual textbox; here we test its glyphs.
    sample = "".join(text.splitlines()).rstrip()
    base = textedit.TextStyle(size=size, color=color)
    choices = ("china-s",) if _has_cjk(sample) else ("helv", "china-s")
    for choice in choices:
        for style, _ in _chosen_styles(sample, base, choice, None):
            try:
                textedit.measure_span_runs([textedit.StyledRun(sample, style)])
            except (ValueError, RuntimeError):
                continue
            return style
    raise ValueError("当前字体无法完整写入这些字符。")

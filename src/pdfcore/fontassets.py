"""Portable, licensed font resources and on-demand subsets for PDF writing."""
from copy import deepcopy
from functools import lru_cache
from io import BytesIO
import logging
import lzma
from pathlib import Path

from fontTools import subset
from fontTools.merge import Merger
from fontTools.ttLib import TTFont, TTLibError
from fontTools.ttLib.scaleUpem import scale_upem
from fontTools.varLib.instancer import instantiateVariableFont


FONT_DIR = Path(__file__).resolve().parents[2] / "resources" / "fonts"
SERIF = "NotoSerifSC"
SANS = "NotoSansSC"
EXTENSIONS = ("PlangothicP1-Regular", "PlangothicP2-Regular")
SERIF_EXTENSIONS = ("Jigmo2", "Jigmo3")
FONT_ERRORS = (OSError, ValueError, TTLibError, RuntimeError, KeyError, IndexError,
               AssertionError, lzma.LZMAError)

# FontTools progress can include glyph names from the user's edit.
for logger_name in (subset.__name__, "fontTools.merge", instantiateVariableFont.__module__):
    logging.getLogger(logger_name).setLevel(logging.WARNING)


def embeddable(font):
    os2 = font.get("OS/2")
    return os2 is None or not os2.fsType & (0x0002 | 0x0100 | 0x0200)


def _split_shared_glyphs(font, chars):
    """Give distinct requested Unicode characters separate PDF glyph IDs."""
    if "glyf" not in font:
        return
    cmap = font.getBestCmap()
    tables = [t for t in font["cmap"].tables if t.isUnicode() and t.format != 14]
    seen = set()
    order = list(font.getGlyphOrder())
    glyf = font["glyf"]
    for c in sorted(set(chars)):
        cp = ord(c)
        glyph = cmap.get(cp)
        if not glyph:
            continue
        if glyph not in seen:
            seen.add(glyph)
            continue
        alias = f"huoye.uni{cp:06X}"
        while alias in glyf:
            alias += ".alt"
        glyf[alias] = deepcopy(glyf[glyph])
        order.append(alias)
        for key in ("hmtx", "vmtx"):
            if key in font:
                font[key].metrics[alias] = font[key].metrics[glyph]
        for table in tables:
            if cp in table.cmap:
                table.cmap[cp] = alias
    font.setGlyphOrder(order)


def subset_buffer(font, chars, *, weight=None, merge=False, update_names=False):
    """A Unicode subset with all requested glyphs, or None if unavailable."""
    cmap = font.getBestCmap()
    if not embeddable(font) or not cmap or not all(ord(c) in cmap for c in chars):
        return None
    options = subset.Options()
    options.ignore_missing_unicodes = False
    options.layout_features = []
    options.drop_tables += ["feat", "meta", "morx", "FFTM"]
    if merge:
        options.hinting = False  # Distinct source fonts have different hinting programs.
        options.drop_tables += ["GSUB", "GPOS", "GDEF", "BASE", "vhea", "vmtx", "VORG", "VVAR"]
    subsetter = subset.Subsetter(options=options)
    subsetter.populate(text="".join(sorted(set(chars))))
    subsetter.subset(font)
    if "fvar" in font:
        axes = {axis.axisTag: axis.defaultValue for axis in font["fvar"].axes}
        if "wght" in axes and weight is not None:
            axis = next(a for a in font["fvar"].axes if a.axisTag == "wght")
            axes["wght"] = max(axis.minValue, min(axis.maxValue, weight))
        instantiateVariableFont(font, axes, inplace=True, updateFontNames=update_names,
                                downgradeCFF2="CFF2" in font)
    if merge and font["head"].unitsPerEm != 1000:
        scale_upem(font, 1000)
    _split_shared_glyphs(font, chars)
    output = BytesIO()
    font.save(output)
    return output.getvalue()


@lru_cache(maxsize=2)
def _asset_bytes(name):
    with lzma.open(FONT_DIR / (name + ".ttf.xz"), "rb") as source:
        return source.read()


@lru_cache(maxsize=4)
def _asset_coverage(name):
    with TTFont(BytesIO(_asset_bytes(name)), lazy=True) as font:
        return frozenset(font.getBestCmap())


def _asset_subset(name, chars, *, weight=None, merge=False):
    with TTFont(BytesIO(_asset_bytes(name)), lazy=True, recalcTimestamp=False) as font:
        return subset_buffer(font, chars, weight=weight, merge=merge,
                             update_names=name in (SERIF, SANS))


def noto(text, serif, weight):
    name = SERIF if serif else SANS
    if all(ord(c) in _asset_coverage(name) for c in text):
        return _asset_subset(name, text, weight=weight)
    return None


def extended_han(text):
    """Combine same-style regular outlines into ONE font for a single edit.

    Plangothic extends Source Han Sans (Noto Sans CJK). Its companion files
    cover different codepoints. Merge only the glyphs needed for this edit.
    """
    return _extended_face(text, SANS, EXTENSIONS, "Sans")


def extended_serif(text):
    """Extend regular Noto Serif with CC0 Jigmo Mincho Han glyphs."""
    return _extended_face(text, SERIF, SERIF_EXTENSIONS, "Serif")


def _extended_face(text, primary, extensions, family):
    remaining = set(text)
    pieces = []
    for name in (primary, *extensions):
        cmap = _asset_coverage(name)
        chars = {c for c in remaining if ord(c) in cmap}
        if chars:
            pieces.append((name, chars))
            remaining -= chars
        if not remaining:
            break
    if remaining:
        return None
    blobs = [_asset_subset(name, chars, weight=400, merge=len(pieces) > 1)
             for name, chars in pieces]
    if any(blob is None for blob in blobs):
        return None
    if len(blobs) == 1:
        return blobs[0]
    with Merger().merge([BytesIO(blob) for blob in blobs]) as font:
        # Keep the merged font distinct from the upstream faces.
        family_name = f"Huoye Han {family}"
        full_name = f"{family_name} Regular"
        names = {1: family_name, 2: "Regular", 3: full_name, 4: full_name,
                 6: f"HuoyeHan{family}-Regular", 16: family_name, 17: "Regular"}
        table = font["name"]
        table.names = [record for record in table.names if record.nameID not in names]
        for index, name in names.items():
            table.setName(name, index, 3, 1, 0x409)
        output = BytesIO()
        font.save(output)
        return output.getvalue()


def face_count(header):
    """Count selectable faces from the first 12 bytes of a font file."""
    count = int.from_bytes(header[8:12], "big") if header[:4] == b"ttcf" else 1
    if not 1 <= count <= 64:
        raise ValueError("字体集合的文件结构无效。")
    return count


def face_metadata(font):
    """Return the name and aliases of a usable, embeddable face."""
    if "name" not in font or not font.getBestCmap() or not embeddable(font):
        return None
    records = font["name"]
    name = records.getBestFullName()
    if not name:
        return None
    family, style = records.getBestFamilyName(), records.getBestSubFamilyName()
    aliases = {name, records.getDebugName(4), records.getDebugName(6)}
    if family and style:
        aliases.add(f"{family} {style}")
    return name, aliases - {None}


def _faces(data):
    for index in range(face_count(data[:12])):
        with TTFont(BytesIO(data), fontNumber=index, lazy=True, recalcTimestamp=False) as font:
            metadata = face_metadata(font)
            if metadata:
                name, aliases = metadata
                yield name, aliases, font


def imported_names(data):
    return [name for name, _, _ in _faces(data)]


def imported_subsets(data, text, matches=None, *, weight=None, verify=None):
    for name, aliases, font in _faces(data):
        if matches is not None and not any(matches(alias) for alias in aliases):
            continue
        try:
            if verify is not None and not verify(font):
                continue
            buffer = subset_buffer(font, text, weight=weight)
            if buffer:
                yield buffer, name
        except FONT_ERRORS:
            continue

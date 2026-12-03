"""Write supplementary characters correctly in MuPDF-generated ToUnicode maps."""
import re
from struct import iter_unpack

import pymupdf


_SINGLE = re.compile(rb"^(<[0-9a-fA-F]{4}>[ \t]+)<([0-9a-fA-F]{5,6})>$", re.M)
_RANGE = re.compile(rb"^(<[0-9a-fA-F]{4}>)[ \t]+(<[0-9a-fA-F]{4}>)[ \t]+<([0-9a-fA-F]{4,6})>$", re.M)


def _utf16(codepoint):
    return b"<" + chr(codepoint).encode("utf-16-be").hex().encode("ascii") + b">"


def repair_generated_map(doc, font_xref):
    """Normalize raw Unicode scalars emitted by the pinned PDF writer.

    PDF maps destinations as UTF-16BE strings. An entry such as <20bb7>
    loses bits when read back. For ranges, use explicit destinations because
    incrementing a UTF-16 surrogate pair does not work across all planes.
    """
    kind, ref = doc.xref_get_key(font_xref, "ToUnicode")
    if kind != "xref":
        return
    xref = int(ref.split()[0])
    original = doc.xref_stream(xref)
    if original is None:
        return

    def expand_range(match):
        first, last, start = match.groups()
        length = int(last[1:-1], 16) - int(first[1:-1], 16) + 1
        codepoint = int(start, 16)
        if codepoint + length - 1 <= 0xffff:
            return match[0]
        destinations = b"\n".join(_utf16(codepoint + offset) for offset in range(length))
        return first + b" " + last + b" [\n" + destinations + b"\n]"

    corrected = _SINGLE.sub(lambda m: m[1] + _utf16(int(m[2], 16)), original)
    corrected = _RANGE.sub(expand_range, corrected)
    if corrected != original:
        doc.update_stream(xref, corrected)


def embedded_unicode_by_gid(doc, font_xref, glyph_count):
    """Recover an Identity-H TrueType face's single-character Unicode map.

    Identity-H provides the original character code -> CID relation. Use the
    descendant's actual CID -> GID map and MuPDF's native ToUnicode decoder;
    the result must still be checked against the font's outline availability.
    """
    if not 1 <= glyph_count <= 65536:
        return {}
    try:
        if doc.xref_get_key(font_xref, "Subtype") != ("name", "/Type0"):
            return {}
        if doc.xref_get_key(font_xref, "Encoding") != ("name", "/Identity-H"):
            return {}
        descendant_kind, descendants = doc.xref_get_key(font_xref, "DescendantFonts")
        descendant = re.fullmatch(r"\[\s*(\d+)\s+\d+\s+R\s*\]", descendants)
        if descendant_kind != "array" or descendant is None:
            return {}
        descendant = int(descendant[1])
        if doc.xref_get_key(descendant, "Subtype") != ("name", "/CIDFontType2"):
            return {}

        gid_kind, gid_ref = doc.xref_get_key(descendant, "CIDToGIDMap")
        if gid_kind == "null" or (gid_kind, gid_ref) == ("name", "/Identity"):
            gids = range(glyph_count)
        elif gid_kind == "xref":
            gid_data = doc.xref_stream(int(gid_ref.split()[0]))
            if gid_data is None or len(gid_data) % 2 or len(gid_data) > 2 * 65536:
                return {}
            gids = (gid for (gid,) in iter_unpack(">H", gid_data))
        else:
            return {}

        unicode_kind, unicode_ref = doc.xref_get_key(font_xref, "ToUnicode")
        if unicode_kind != "xref":
            return {}
        xref, generation, _ = unicode_ref.split()
        mupdf = pymupdf.mupdf
        pdf = pymupdf._as_pdf_document(doc.this)
        ref = mupdf.pdf_new_indirect(pdf, int(xref), int(generation))
        cmap = mupdf.pdf_load_embedded_cmap(pdf, ref)

        mapping, conflicts = {}, set()
        for cid, gid in enumerate(gids):
            if not 0 < gid < glyph_count:
                continue
            # The single-scalar lookup rejects ligatures and other mappings
            # to sequences automatically.
            codepoint = mupdf.pdf_lookup_cmap(cmap, cid)
            if not 0 < codepoint <= 0x10ffff or 0xd800 <= codepoint <= 0xdfff or codepoint == 0xfffd:
                continue
            if mapping.setdefault(codepoint, gid) != gid:
                conflicts.add(codepoint)
        for codepoint in conflicts:
            del mapping[codepoint]
        return mapping
    except (AttributeError, RuntimeError, TypeError, ValueError, IndexError):
        return {}

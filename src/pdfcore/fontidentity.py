"""Check an imported font against actual glyph data embedded in the PDF."""

from io import BytesIO
from math import isfinite
import struct

from fontTools.pens.recordingPen import DecomposingRecordingPen
from fontTools.ttLib import TTFont, TTLibError


_MIN_OUTLINES = 3
_MAX_SAMPLES = 32
_FONT_ERRORS = (
    OSError, ValueError, TypeError, TTLibError, RuntimeError, KeyError,
    IndexError, AssertionError, AttributeError, OverflowError, struct.error,
)


def _samples(cmap):
    # Spread samples over the source repertoire, rather than checking only
    # the first ASCII characters in a PDF with a mixed Chinese/Latin subset.
    values = sorted(cp for cp in cmap if 0 < cp <= 0x10FFFF
                    and cp != 0xFFFD and not 0xD800 <= cp <= 0xDFFF
                    and not chr(cp).isspace())
    if len(values) <= _MAX_SAMPLES:
        return values
    last = len(values) - 1
    return [values[i * last // (_MAX_SAMPLES - 1)] for i in range(_MAX_SAMPLES)]


def _outline(glyphs, name, em):
    pen = DecomposingRecordingPen(glyphs, skipMissingComponents=False)
    glyphs[name].draw(pen)
    return tuple((op, tuple(None if point is None else
                            (round(point[0] / em, 7), round(point[1] / em, 7))
                            for point in args)) for op, args in pen.value)


def _compare(source, candidate):
    source_head, candidate_head = source["head"], candidate["head"]
    source_revision, candidate_revision = source_head.fontRevision, candidate_head.fontRevision
    if not all(isfinite(v) and v > 0 for v in (source_revision, candidate_revision)):
        return False
    # The head version is a Fixed 16.16 field retained by ordinary subsetting.
    if round(source_revision * 65536) != round(candidate_revision * 65536):
        return False
    src_em, dst_em = source_head.unitsPerEm, candidate_head.unitsPerEm
    if not src_em or not dst_em:
        return False
    if ("glyf" in source) != ("glyf" in candidate):
        return False
    for table in ("fpgm", "prep", "cvt "):
        if table in source and (table not in candidate
                                or source.getTableData(table) != candidate.getTableData(table)):
            return False

    src_map, dst_map = source.getBestCmap(), candidate.getBestCmap()
    if not src_map or not dst_map:
        return False
    src_glyphs, dst_glyphs = source.getGlyphSet(), candidate.getGlyphSet()
    src_metrics, dst_metrics = source["hmtx"].metrics, candidate["hmtx"].metrics
    verified = set()
    for cp in _samples(src_map):
        src_name = src_map[cp]
        outline = _outline(src_glyphs, src_name, src_em)
        if not any(op in ("lineTo", "qCurveTo", "curveTo") for op, _ in outline):
            continue  # Ignore unfilled glyph slots and control characters.
        dst_name = dst_map.get(cp)
        if not dst_name or outline != _outline(dst_glyphs, dst_name, dst_em):
            return False
        if any(lhs * dst_em != rhs * src_em
               for lhs, rhs in zip(src_metrics[src_name], dst_metrics[dst_name])):
            return False
        verified.add(outline)
    return len(verified) >= _MIN_OUTLINES


def matches_face(source_buffer: bytes, candidate: TTFont) -> bool:
    """Verify one open face, including a face selected from a TTC collection."""
    try:
        with TTFont(BytesIO(source_buffer), lazy=True) as source:
            return _compare(source, candidate)
    except _FONT_ERRORS:
        return False


def matches(source_buffer: bytes, candidate_buffer: bytes) -> bool:
    """Verify a standalone candidate or a subset retaining the source samples."""
    try:
        with TTFont(BytesIO(candidate_buffer), lazy=True) as candidate:
            return matches_face(source_buffer, candidate)
    except _FONT_ERRORS:
        return False


def sample_text(source_buffer: bytes) -> str:
    """Characters to retain when preparing a candidate for verification."""
    try:
        with TTFont(BytesIO(source_buffer), lazy=True) as font:
            return "".join(map(chr, _samples(font.getBestCmap() or {})))
    except _FONT_ERRORS:
        return ""

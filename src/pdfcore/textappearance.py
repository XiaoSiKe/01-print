"""Read the effective transform and paint used to draw a PDF text span."""
from dataclasses import dataclass
from hashlib import sha256
import math
import re
from statistics import median

import pymupdf


@dataclass(frozen=True)
class TextAppearance:
    fill: tuple[float, ...] | None = None
    stroke: tuple[float, ...] | None = None
    fill_opacity: float = 1.0
    stroke_opacity: float = 1.0
    stroke_width: float = 0.0
    miter_limit: float = 10.0
    xscale: float = 1.0
    yscale: float = 1.0
    shear: float = 0.0
    tracking: float = 0.0
    ctm: tuple[float, float, float, float] | None = None
    text_matrix: tuple[float, float, float, float] | None = None
    line_join: int = 0
    source_font_digest: str | None = None

    @property
    def render_mode(self):
        return 2 if self.fill is not None and self.stroke is not None else int(self.stroke is not None)


_SUBSET_TAG = re.compile(r"^[A-Z]{6}\+")
_DEVICE_COLORS = {"DeviceGray": 1, "DeviceRGB": 3, "DeviceCMYK": 4}
_mupdf = pymupdf.mupdf


@dataclass(frozen=True)
class _Paint:
    same_name: bool
    is_stroke: bool
    shape: tuple[float, float, float]
    color: tuple[float, ...]
    alpha: float
    width: float
    miter: float
    tracking: float
    ctm: tuple[float, float, float, float]
    text_matrix: tuple[float, float, float, float]
    line_join: int
    source_font_digest: str | None


def _linear(matrix):
    return matrix.a, matrix.b, matrix.c, matrix.d


def _color(colorspace, components, params):
    count = _DEVICE_COLORS.get(_mupdf.ll_fz_colorspace_name(colorspace))
    if count:
        return tuple(_mupdf.floats_getitem(components, i) for i in range(count))
    # ICC, Indexed and Separation colors have no equivalent insert_text
    # operands. Preserve their rendered RGB representation instead.
    source = _mupdf.FzColorspace(_mupdf.ll_fz_keep_colorspace(colorspace))
    return tuple(_mupdf.fz_convert_color(
        source, components, _mupdf.fz_device_rgb(), _mupdf.FzColorspace(),
        _mupdf.FzColorParams(params),
    )[:3])


def _font_digest(font):
    """Fingerprint the program the selected draw actually used."""
    try:
        native = font.m_internal
        if not native or not native.buffer:
            return None
        flags = native.flags
        if flags.ft_substitute or flags.fake_bold or flags.fake_italic:
            return None
        # Hold a reference to the font program for the lifetime of the view.
        buffer = _mupdf.FzBuffer(_mupdf.ll_fz_keep_buffer(native.buffer))
        return sha256(_mupdf.fz_buffer_storage_memoryview(buffer)).hexdigest()
    except (AttributeError, RuntimeError, TypeError, ValueError):
        return None


def _one_digest(digests):
    found = set(digests)
    return next(iter(found)) if len(found) == 1 else None


class _TextDevice(_mupdf.FzDevice2):
    def __init__(self, span, *, identity_only=False):
        super().__init__()
        self.use_virtual_fill_text()
        self.use_virtual_stroke_text()
        self.origin = span.origin
        self.size = span.size
        self.wanted = tuple(ord(ch) for ch in span.text if not ch.isspace())
        self.font = span.font.casefold()
        self.identity_only = identity_only
        self.matches = []
        self.digests = []

    def fill_text(self, ctx, text, ctm, colorspace, color, alpha, params):
        self._record(text, ctm, colorspace, color, alpha, params, None)

    def stroke_text(self, ctx, text, stroke, ctm, colorspace, color, alpha, params):
        self._record(text, ctm, colorspace, color, alpha, params, stroke)

    def _record(self, text, ctm, colorspace, color, alpha, params, stroke):
        matrix = _mupdf.FzMatrix(ctm)
        node = text.head
        while node:
            run = _mupdf.FzTextSpan(node)
            node = node.next
            if run.m_internal.wmode or not run.m_internal.len:
                continue
            if self.identity_only:
                if self._find_chars(run, matrix) is not None:
                    self.digests.append(_font_digest(run.font()))
                continue
            text_matrix = run.trm()
            transform = _mupdf.fz_concat(text_matrix, matrix)
            if transform.a <= 0 or transform.d >= 0 or abs(transform.b) > .01:
                continue
            match = self._find_chars(run, matrix)
            if match is None:
                continue
            font = run.font()
            name = _SUBSET_TAG.sub("", pymupdf.JM_font_name(font)).casefold()
            tracking = _tracking(run, matrix, transform, match)
            shape = (transform.a / self.size, -transform.d / self.size, transform.c / self.size)
            paint = _color(colorspace, color, params)
            width = stroke.linewidth * _mupdf.fz_matrix_expansion(matrix) if stroke is not None else 0.0
            miter = max(1.0, stroke.miterlimit) if stroke is not None else 10.0
            join = stroke.linejoin if stroke is not None and stroke.linejoin in (0, 1, 2) else 0
            self.matches.append(_Paint(name == self.font, stroke is not None, shape, paint,
                                       alpha, width, miter, tracking, _linear(matrix),
                                       tuple(x / self.size for x in _linear(text_matrix)), join,
                                       _font_digest(font)))

    def _find_chars(self, run, matrix):
        for first in range(run.m_internal.len):
            item = run.items(first)
            p = _point(item, matrix)
            if abs(p.x - self.origin[0]) > .06 or abs(p.y - self.origin[1]) > .06:
                continue
            found = 0
            for last in range(first, run.m_internal.len):
                code = run.items(last).ucs
                if not 0 <= code <= 0x10ffff:
                    return None
                if chr(code).isspace():
                    continue
                if code != self.wanted[found]:
                    break
                found += 1
                if found == len(self.wanted):
                    return first, last
        return None


def _point(item, matrix):
    return _mupdf.fz_transform_point(_mupdf.fz_make_point(item.x, item.y), matrix)


def _tracking(run, matrix, transform, indexes):
    """Copy uniform tracking. Varying gaps usually represent pair kerning."""
    first, last = indexes
    gaps = []
    font = run.font()
    for i in range(first, last):
        left, right = run.items(i), run.items(i + 1)
        if left.gid <= 0 or right.gid <= 0:
            continue
        advance = font.fz_advance_glyph(left.gid, 0) * transform.a
        gaps.append(_point(right, matrix).x - _point(left, matrix).x - advance)
    if len(gaps) < 2 or max(gaps) - min(gaps) > .015:
        return 0.0
    midpoint = median(gaps)
    return midpoint if abs(midpoint) >= .015 else 0.0


def _run_device(page, device):
    try:
        matrix = _mupdf.FzMatrix(*page.derotation_matrix)
        _mupdf.fz_run_page_contents(page.this, device, matrix, _mupdf.FzCookie())
        _mupdf.fz_close_device(device)
        return True
    except (AttributeError, RuntimeError, TypeError, ValueError):
        return False


def capture_font_digest(page, span, appearance=None):
    """Identify a draw even when its paint cannot be safely reconstructed."""
    if appearance is not None and appearance.source_font_digest is not None:
        return appearance.source_font_digest
    if span.rotation != 0 or not span.text.strip():
        return None
    device = _TextDevice(span, identity_only=True)
    return _one_digest(device.digests) if _run_device(page, device) else None


def capture(page, span):
    """Return actual fill, stroke, and geometry of an unambiguous horizontal span."""
    if span.rotation != 0 or not span.text.strip() or not math.isfinite(span.size) or span.size <= 0:
        return None
    device = _TextDevice(span)
    if not _run_device(page, device):
        return None
    matches = device.matches
    if any(m.same_name for m in matches):
        matches = [m for m in matches if m.same_name]
    fills = [m for m in matches if not m.is_stroke]
    strokes = [m for m in matches if m.is_stroke]
    if not matches or len(fills) > 1 or len(strokes) > 1:
        return None
    if fills and strokes and fills[0].shape != strokes[0].shape:
        return None
    fill = fills[0] if fills else None
    stroke = strokes[0] if strokes else None
    xscale, yscale, shear = matches[0].shape
    geometry = stroke or fill
    return TextAppearance(
        fill=fill.color if fill else None, stroke=stroke.color if stroke else None,
        fill_opacity=fill.alpha if fill else 1.0, stroke_opacity=stroke.alpha if stroke else 1.0,
        stroke_width=stroke.width if stroke else 0.0, miter_limit=stroke.miter if stroke else 10.0,
        xscale=xscale, yscale=yscale, shear=shear, tracking=geometry.tracking,
        ctm=geometry.ctm, text_matrix=geometry.text_matrix, line_join=geometry.line_join,
        source_font_digest=_one_digest(m.source_font_digest for m in matches),
    )

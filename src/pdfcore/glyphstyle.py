"""Compare source outlines with the portable face before substituting it."""

from dataclasses import dataclass
from io import BytesIO
from math import isfinite, log
from statistics import median

from fontTools.pens.areaPen import AreaPen
from fontTools.pens.boundsPen import BoundsPen
from fontTools.ttLib import TTFont

from pdfcore import fontassets


@dataclass(frozen=True)
class Calibration:
    weight: int
    vertical_scale: float
    baseline_delta: float
    ink_error: float


def _han(char: str) -> bool:
    codepoint = ord(char)
    return (0x3400 <= codepoint <= 0x4DBF or 0x4E00 <= codepoint <= 0x9FFF
            or 0x20000 <= codepoint <= 0x323AF)


def _profile(glyphs, name, em):
    bounds = BoundsPen(glyphs)
    ink = AreaPen(glyphs)
    glyphs[name].draw(bounds)
    glyphs[name].draw(ink)
    if not bounds.bounds:
        return None
    left, bottom, right, top = bounds.bounds
    width, height = right - left, top - bottom
    if width <= 0 or height <= 0 or not ink.value:
        return None
    metrics = (abs(ink.value) / (width * height), height / em, (bottom + top) / (2 * em))
    return metrics if min(metrics[:2]) > 0 and all(isfinite(value) for value in metrics) else None


def calibrate(
    source_buffer: bytes | None, fallback_asset_name: str, text_sample: str, reference_weight: int, *,
    maximum_weight: int = 900,
) -> Calibration | None:
    """Estimate a compatible Noto weight and baseline using shared Han glyphs.

    Compare actual outlines instead of rendered darkness so source opacity,
    paint color and PDF text strokes do not affect the font weight estimate.
    A positive baseline delta moves the replacement down by that fraction
    of the displayed font size.
    """
    if not source_buffer:
        return None
    try:
        with (
            TTFont(BytesIO(source_buffer), lazy=True) as original,
            TTFont(BytesIO(fontassets._asset_bytes(fallback_asset_name)), lazy=True) as fallback,
        ):
            original_cmap, fallback_cmap = original.getBestCmap(), fallback.getBestCmap()
            if not original_cmap or not fallback_cmap or "fvar" not in fallback:
                return None

            source_glyphs = original.getGlyphSet()
            original_em = original["head"].unitsPerEm
            fallback_em = fallback["head"].unitsPerEm
            if not original_em or not fallback_em:
                return None

            samples = []
            for char in dict.fromkeys(text_sample):
                cp = ord(char)
                if _han(char) and cp in original_cmap and cp in fallback_cmap:
                    profile = _profile(source_glyphs, original_cmap[cp], original_em)
                    if profile:
                        samples.append((fallback_cmap[cp], profile))
                        if len(samples) == 12:
                            break
            if len(samples) < 3:
                return None

            # Do not convert a bold face to a light one, or the reverse, just
            # because different families draw a few strokes differently.
            weights = sorted({
                int(instance.coordinates["wght"]) for instance in fallback["fvar"].instances
                if "wght" in instance.coordinates
                and instance.coordinates["wght"] <= maximum_weight
                and (instance.coordinates["wght"] >= 600) == (reference_weight >= 600)
            })
            candidates = []
            for weight in weights:
                face = fallback.getGlyphSet(location={"wght": weight})
                pairs = []
                for name, source in samples:
                    candidate = _profile(face, name, fallback_em)
                    if candidate:
                        pairs.append((source, candidate))
                if len(pairs) < 3:
                    continue
                scale = max(0.90, min(1.10, median(a[1] / b[1] for a, b in pairs)))
                delta = max(-0.08, min(0.08, median(b[2] * scale - a[2] for a, b in pairs)))
                ink_error = median(abs(log(b[0] / a[0])) for a, b in pairs)
                candidates.append(Calibration(weight, scale, delta, ink_error))
            return min(candidates, key=lambda c: (c.ink_error, abs(c.weight - reference_weight)),
                       default=None)
    except fontassets.FONT_ERRORS:
        # A malformed or unusual embedded font must not block substitution.
        return None

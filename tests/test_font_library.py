import sys
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from fontTools.fontBuilder import FontBuilder
from fontTools.pens.ttGlyphPen import TTGlyphPen
from fontTools.ttLib import TTCollection, TTFont

# Load the application import path used by the server.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from pdfcore import fontlibrary
from pdfcore.fontlibrary import FontLibrary, MAX_FONT_BYTES


def _face(family, *, width=320, fs_type=0):
    builder = FontBuilder(1000, isTTF=True)
    builder.setupGlyphOrder([".notdef", "a"])
    builder.setupCharacterMap({97: "a"})
    pen = TTGlyphPen(None)
    pen.moveTo((10, 0))
    pen.lineTo((20, 200))
    pen.lineTo((width, 10))
    pen.closePath()
    builder.setupGlyf({".notdef": TTGlyphPen(None).glyph(), "a": pen.glyph()})
    builder.setupHorizontalMetrics({".notdef": (600, 0), "a": (600, 10)})
    builder.setupHorizontalHeader(ascent=800, descent=-200)
    builder.setupNameTable({"familyName": family, "styleName": "Regular",
                            "psName": family.replace(" ", "") + "-Regular"})
    builder.setupOS2(sTypoAscender=800, sTypoDescender=-200, usWinAscent=800,
                     usWinDescent=200, fsType=fs_type)
    builder.setupPost()
    stream = BytesIO()
    builder.save(stream)
    return stream.getvalue()


class FontLibraryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name) / "private-fonts"
        self.directory.mkdir()
        self.library = FontLibrary(self.directory)

    def test_real_font_aliases_are_indexed_and_replace_after_lookup(self):
        directory = self.directory
        old = _face("Official Face")
        new = _face("Updated Face")
        path = directory / "Shortcut Name.ttf"
        self.assertEqual(list(self.library.candidates("OfficialFace-Regular")), [])
        path.write_bytes(old)
        self.assertEqual(list(self.library.candidates("ABCDEF+OfficialFace-Regular")), [old])
        self.assertEqual(list(self.library.candidates("Shortcut Name")), [])
        path.write_bytes(new)
        self.assertEqual(list(self.library.candidates("OfficialFace-Regular")), [])
        self.assertEqual(list(self.library.candidates("Updated Face Regular")), [new])
        path.unlink()
        self.assertEqual(list(self.library.candidates("Updated Face Regular")), [])

    def test_ttc_face_names_restricted_assets_and_private_boundaries(self):
        first, second = _face("Other Face"), _face("Collection Face")
        collection = TTCollection()
        collection.fonts = [TTFont(BytesIO(first)), TTFont(BytesIO(second))]
        bundled = self.directory / "combined.ttc"
        try:
            collection.save(bundled)
        finally:
            collection.close()

        blocked = _face("Restricted Face", fs_type=0x0002)
        (self.directory / "Restricted.ttf").write_bytes(blocked)
        (self.directory / "Bad.ttf").write_bytes(b"\x00\x01\x00\x00")
        with (self.directory / "Giant.ttf").open("wb") as giant:
            giant.truncate(MAX_FONT_BYTES + 1)
        outside = self.directory.parent / "outside.ttf"
        outside.write_bytes(_face("Outside Face"))
        (self.directory / "symlink.ttf").symlink_to(outside)
        nested = self.directory / "nested"
        nested.mkdir()
        (nested / "extra.ttf").write_bytes(_face("Nested Face"))

        self.assertEqual(list(self.library.candidates("CollectionFace-Regular")),
                         [bundled.read_bytes()])
        for name in ("Restricted Face Regular", "Bad", "Outside Face Regular", "Nested Face Regular"):
            self.assertEqual(list(self.library.candidates(name)), [])

    def test_matching_candidate_order_is_deterministic(self):
        first, last = _face("Shared Face", width=310), _face("Shared Face", width=320)
        (self.directory / "z.ttf").write_bytes(last)
        (self.directory / "A.ttf").write_bytes(first)
        self.assertEqual(list(self.library.candidates("SharedFace-Regular")), [first, last])

    def test_cold_index_reads_full_bytes_only_for_matching_candidates(self):
        match, other = _face("Requested Face"), _face("Unrelated Face")
        path = self.directory / "match.ttf"
        path.write_bytes(match)
        (self.directory / "other.ttf").write_bytes(other)
        with patch.object(fontlibrary, "_read", wraps=fontlibrary._read) as read:
            self.assertEqual(list(self.library.candidates("Missing Face")), [])
            read.assert_not_called()

            cold_match = FontLibrary(self.directory)
            self.assertEqual(list(cold_match.candidates("RequestedFace-Regular")), [match])
            read.assert_called_once()
            self.assertEqual(read.call_args.args[0].path, path)

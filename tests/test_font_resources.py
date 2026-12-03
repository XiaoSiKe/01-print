"""Verify the portable fonts included in an offline copy or release."""
import hashlib
import lzma
from pathlib import Path
import re
import unittest

import editor  # Makes the source-layout PDF engine importable.
from pdfcore import fontassets


class FontResourceTests(unittest.TestCase):
    def test_every_required_font_matches_its_upstream_checksum(self):
        directory = Path(fontassets.FONT_DIR)
        manifest = (directory / "SOURCES.md").read_text(encoding="utf-8")
        hashes = dict(re.findall(
            r"^\| ([\w.-]+\.ttf) \| [^|]+ \| `([0-9a-f]{64})` \|$", manifest, re.M,
        ))
        required = {fontassets.SERIF, fontassets.SANS, *fontassets.EXTENSIONS, *fontassets.SERIF_EXTENSIONS}
        self.assertEqual(set(hashes), {stem + ".ttf" for stem in required})
        for name, expected in hashes.items():
            with self.subTest(font=name), lzma.open(directory / (name + ".xz"), "rb") as stream:
                digest = hashlib.sha256()
                for chunk in iter(lambda: stream.read(256 * 1024), b""):
                    digest.update(chunk)
                self.assertEqual(digest.hexdigest(), expected)

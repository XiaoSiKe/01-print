import unittest

import pymupdf as fitz

from editor import Editor, open_pdf


class OriginalUnicodeMapTests(unittest.TestCase):
    def test_replacement_uses_pdf_mapping_even_with_complete_embedded_cmap(self):
        font = fitz.Font("cjk")
        gid = {char: font.has_glyph(ord(char)) for char in "ABCD"}
        with fitz.open() as doc:
            page = doc.new_page()
            xref = page.insert_font("source", fontbuffer=font.buffer)
            page.insert_text((40, 60), "BA", fontname="source")
            unicode_xref = int(doc.xref_get_key(xref, "ToUnicode")[1].split()[0])
            # Both pairs are remapped; the source selection only draws A/B.
            pairs = "\n".join(f"<{gid[left]:04X}> <{ord(right):04X}>" for left, right in zip("ABCD", "BADC"))
            doc.update_stream(unicode_xref, f"""
/CIDInit /ProcSet findresource begin
12 dict begin
begincmap
/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def
/CMapName /OriginalGlyphMap def
/CMapType 2 def
1 begincodespacerange
<0000> <FFFF>
endcodespacerange
4 beginbfchar
{pairs}
endbfchar
endcmap
CMapName currentdict /CMap defineresource pop
end
end
""".encode("ascii"))
            original = doc.tobytes()

        editor = Editor(original)
        item = next(obj for obj in editor.page_info(0)["objects"] if obj.get("text") == "AB")
        result = editor.edit_text({"page": 0, "revision": 0, "id": item["id"], "text": "BADC"})
        self.assertTrue(result["exact_font"])
        with open_pdf(editor.data) as edited:
            page = edited[0]
            self.assertEqual(page.get_text().strip(), "BADC")
            self.assertEqual([char[1] for char in page.get_texttrace()[0]["chars"]],
                             [gid[char] for char in "ABCD"])

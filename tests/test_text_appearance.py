import unittest

import pymupdf as fitz

from editor import Editor
from pdfcore import fontassets


class TextAppearanceTests(unittest.TestCase):
    origin = fitz.Point(55, 75)
    size = 15.625
    original = "Draft 408"
    replacement = "Final 247"

    def make_pdf(self, text, **appearance):
        with fitz.open() as doc:
            page = doc.new_page(width=280, height=150)
            page.draw_rect(page.rect, fill=(0.92,), color=None)
            page.insert_text(self.origin, text, fontname="helv", fontsize=self.size,
                             **appearance)
            return doc.tobytes()

    def assert_appearance_matches_reference(self, **appearance):
        original = self.make_pdf(self.original, **appearance)
        reference = self.make_pdf(self.replacement, **appearance)
        editor = Editor(original)
        item = next(item for item in editor.page_info(0)["objects"]
                    if item.get("text") == self.original)
        editor.edit_text({"page": 0, "id": item["id"], "revision": 0,
                          "text": self.replacement, "font": "auto",
                          "size": item["size"], "color": item["color"]})

        with fitz.open(stream=editor.data, filetype="pdf") as actual_doc, \
                fitz.open(stream=reference, filetype="pdf") as reference_doc:
            page = actual_doc[0]
            self.assertEqual(page.get_text().strip(), self.replacement)
            zoom = fitz.Matrix(4, 4)
            self.assertTrue(
                page.get_pixmap(matrix=zoom).samples
                == reference_doc[0].get_pixmap(matrix=zoom).samples,
                "The edited text should render exactly like an independent draw in the source style",
            )

    def test_scaled_gray_fill_and_cmyk_outline_preserve_both_opacities(self):
        self.assert_appearance_matches_reference(
            morph=(self.origin, fitz.Matrix(0.74, 0, 0.10, 1.28, 0, 0)),
            render_mode=2,
            fill=(0.247,),
            color=(0.15, 0.34, 0.22, 0.48),
            fill_opacity=0.563,
            stroke_opacity=0.777,
            border_width=0.021,
            miter_limit=8,
        )

    def test_stroke_only_text_preserves_cmyk_and_remains_searchable(self):
        self.assert_appearance_matches_reference(
            render_mode=1,
            color=(0.51, 0.25, 0.04, 0.21),
            stroke_opacity=0.643,
            border_width=0.041,
            miter_limit=6,
        )

    def test_cmyk_fill_preserves_original_ink_and_opacity(self):
        self.assert_appearance_matches_reference(
            fill=(0.37, 0.09, 0.21, 0.45),
            fill_opacity=0.618,
        )

    def test_substitution_uses_only_visible_fill_and_never_inherits_a_bold_outline(self):
        for mode, choice in ((1, "china-ss"), (2, "compatible")):
            with self.subTest(mode=mode), fitz.open() as doc:
                page = doc.new_page()
                kwargs = {"fill": (0.15, 0.33, 0.49), "fill_opacity": .57} if mode == 2 else {}
                page.insert_text(self.origin, "Source text", fontname="tibo", fontsize=self.size,
                                 render_mode=mode, color=(.4, .2, .12), stroke_opacity=.64,
                                 border_width=.055, **kwargs)
                editor = Editor(doc.tobytes())
                item = next(o for o in editor.page_info(0)["objects"] if o.get("text") == "Source text")
                result = editor.edit_text({"page": 0, "revision": 0, "id": item["id"], "text": "姓名𠮷𱁬",
                                           "font": choice})
                self.assertEqual(result["font_used"], "零一广覆盖宋体")
                with fitz.open(stream=editor.data, filetype="pdf") as output:
                    trace, = output[0].get_texttrace()
                    self.assertEqual(trace["type"], 0)
                    self.assertFalse(trace["flags"] & 16)
                    self.assertAlmostEqual(trace["opacity"], .64 if mode == 1 else .57, places=5)
                    self.assertEqual(output[0].get_text().strip(), "姓名𠮷𱁬")

    def test_bundled_complete_noto_face_reuses_original_light_weight(self):
        original_text = "中文姓名活动"
        with fitz.open() as doc:
            page = doc.new_page()
            page.insert_font(fontname="source", fontbuffer=fontassets.noto(original_text, True, 300))
            page.insert_text(self.origin, original_text, fontsize=self.size, fontname="source", color=(0,))
            editor = Editor(doc.tobytes())
        item = next(item for item in editor.page_info(0)["objects"] if item.get("text") == original_text)
        result = editor.edit_text({"page": 0, "revision": 0, "id": item["id"],
                                   "text": original_text + "新增"})
        self.assertTrue(result["exact_font"])
        self.assertEqual(result["font_used"], "NotoSerifSC-Light")
        with fitz.open(stream=editor.data, filetype="pdf") as output:
            self.assertEqual(output[0].get_text().strip(), original_text + "新增")


if __name__ == "__main__":
    unittest.main()

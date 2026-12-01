import io
import unittest

import pymupdf as fitz
from docx import Document

from conversions import convert, page_range
from editor import Editor, EditError, demo_pdf


def scanned_pdf():
    with fitz.open() as original, fitz.open() as scan:
        page = original.new_page(width=500, height=220)
        page.insert_text((32, 80), "本地文字识别测试", fontname="china-s", fontsize=28)
        page.insert_text((32, 145), "OFFLINE EDITABLE TEXT", fontsize=22)
        target = scan.new_page(width=500, height=220)
        target.insert_image(target.rect, stream=page.get_pixmap(matrix=fitz.Matrix(2, 2)).tobytes("png"))
        return scan.tobytes(garbage=4, deflate=True)


class ConversionTests(unittest.TestCase):
    def export(self, editor, kind, pages="all", **extras):
        before = editor.data
        result = convert(editor.data, editor.name, { "format": kind, "range": pages, **extras})
        self.assertIs(editor.data, before)
        return result

    def test_page_ranges_and_invalid_input(self):
        self.assertEqual(page_range("3， 1–2", 3), [2, 0, 1])
        for value in ("", "0", "2-1", "-1", "1,1", "1-4", "1, ", "1.5", 1):
            with self.subTest(value=value), self.assertRaises(EditError):
                page_range(value, 3)

    def test_native_word_preserves_editable_chinese_tables_and_image(self):
        with fitz.open() as src:
            p = src.new_page(width=450, height=400)
            p.insert_text((30, 52), "项目报价", fontname="china-s", fontsize=22)
            for x in [30, 180, 330]:
                p.draw_line((x, 80), (x, 160))
            for y in [80, 120, 160]:
                p.draw_line((30, y), (330, y))
            for i, label in enumerate(["项目", "数量", "设计", "十二"]):
                p.insert_text((42 + (i % 2) * 150, 105 + (i // 2) * 40), label, fontname="china-s")
            editor = Editor(src.tobytes())
        tabledoc = Document(io.BytesIO(self.export(editor, "word").data))
        self.assertTrue(any("设计" in cell.text for table in tabledoc.tables for row in table.rows for cell in row.cells))
        doc = Document(io.BytesIO(self.export(Editor(demo_pdf()), "word", "2,1").data))
        text = "".join(doc.element.xpath("//w:t/text()"))
        self.assertLess(text.index("Field notes"), text.index("Form"))
        self.assertIn("形态研究", text)
        self.assertGreaterEqual(len(doc.inline_shapes), 1)

    def test_mix_native_and_scan_and_edit_recognized_word_paragraph(self):
        src = Editor(demo_pdf(), "测试.pdf")
        src.merge_pdf({"revision": 0, "page": 0}, scanned_pdf())
        word = self.export(src, "word")
        doc = Document(io.BytesIO(word.data))
        self.assertEqual(len(doc.sections), 3)
        self.assertIn("1 页使用本机 OCR", word.note)
        text = "".join(doc.element.xpath("//w:t/text()"))
        self.assertIn("本地文字识别", "".join(text.split()))
        self.assertLess(text.index("会议时间"), text.index("OFFLINE EDITABLE TEXT"))
        self.assertLess(text.index("OFFLINE EDITABLE TEXT"), text.index("Field notes"))
        target = next(p for p in doc.paragraphs if "OFFLINE" in p.text)
        target.text = "已在 Word 段落中修改"
        out = io.BytesIO()
        doc.save(out)
        self.assertIn("已在 Word 段落中修改", Document(out).element.xpath("//w:t/text()"))
        txt = self.export(src, "text", "2").data.decode("utf-8-sig")
        self.assertIn("本地文字识别测试", "".join(txt.split()))

    def test_forced_ocr_reads_scan_with_a_native_page_number(self):
        with fitz.open(stream=scanned_pdf()) as src:
            src[0].insert_text((40, 200), "Page 1", fontsize=12)
            editor = Editor(src.tobytes())
        self.assertNotIn("OFFLINE", self.export(editor, "text").data.decode("utf-8-sig"))
        result = self.export(editor, "text", force_ocr=True)
        self.assertIn("OFFLINE EDITABLE TEXT", result.data.decode("utf-8-sig"))

    def test_word_keeps_mixed_direction_visible_labels_once(self):
        with fitz.open() as src:
            p = src.new_page()
            for i, r in enumerate((0, 90, 180, 270)):
                p.insert_text((220, 80 + 100 * i), f"Label {r}", rotate=r, fontsize=15)
            p.insert_text((220, 480), "Invisible marker", rotate=180, render_mode=3)
            editor = Editor(src.tobytes())
        word = Document(io.BytesIO(self.export(editor, "word").data))
        runs = word.element.xpath("//w:t/text()")
        for r in (0, 90, 180, 270):
            self.assertEqual(runs.count(f"Label {r}"), 1)
        self.assertNotIn("Invisible marker", runs)

    def test_rotated_native_page_keeps_editable_text_and_picture(self):
        editor = Editor(demo_pdf())
        editor.change_page({"page": 0, "action": "rotate", "revision": 0})
        doc = Document(io.BytesIO(self.export(editor, "word", "1").data))
        self.assertIn("形态研究", doc.element.xpath("//w:t/text()"))
        self.assertEqual(len(doc.inline_shapes), 1)

    def test_blank_and_unrecognized_art_page(self):
        with fitz.open() as src:
            src.new_page()
            p = src.new_page()
            p.draw_circle((100, 100), 34, color=(0, 0, 0), fill=(.5, .5, .5))
            editor = Editor(src.tobytes())
        word = self.export(editor, "word")
        doc = Document(io.BytesIO(word.data))
        self.assertEqual(len(doc.sections), 2)
        self.assertEqual(len(doc.inline_shapes), 1)
        self.assertIn("保留页图", word.note)
        with self.assertRaisesRegex(EditError, "未识别出文字"):
            self.export(editor, "text")

    def test_pdf_extract_preserves_form_link_target_order_and_rotation(self):
        with fitz.open() as src:
            for label in ["first", "second", "third"]:
                src.new_page().insert_text((35, 50), label)
            p = src[0]
            w = fitz.Widget()
            w.field_name, w.field_type, w.rect = "name", fitz.PDF_WIDGET_TYPE_TEXT, fitz.Rect(20, 80, 110, 105)
            w.field_value = "sample"
            p.add_widget(w)
            p.insert_link({"kind": fitz.LINK_GOTO, "from": fitz.Rect(20, 30, 90, 55), "page": 2})
            src[2].set_rotation(90)
            editor = Editor(src.tobytes())
        pdf = self.export(editor, "pdf", "3,1")
        with fitz.open(stream=pdf.data) as out:
            self.assertEqual(len(out), 2)
            self.assertIn("third", out[0].get_text())
            self.assertEqual(out[0].rotation, 90)
            self.assertEqual(out[1].get_links()[0]["page"], 0)
            self.assertTrue(out.is_form_pdf)
            self.assertEqual(next(out[1].widgets()).field_value, "sample")
        image = fitz.Pixmap(self.export(editor, "png", "3").data)
        self.assertGreater(image.width, image.height)

    def test_merge_move_undo_and_failure_is_atomic(self):
        editor = Editor(demo_pdf())
        original = editor.data
        with self.assertRaises(EditError):
            editor.merge_pdf({"page": 0, "revision": 0}, b"not a PDF")
        self.assertEqual(editor.data, original)
        editor.merge_pdf({"page": 0, "revision": 0}, scanned_pdf())
        with self.assertRaises(EditError):
            editor.change_page({"action": "later", "page": 1, "revision": 0})
        self.assertEqual(editor.change_page({"action": "later", "page": 1, "revision": 1})["page"], 2)
        with fitz.open(stream=editor.data) as out:
            self.assertIn("Field notes", out[1].get_text())
            self.assertEqual(out[2].get_text(), "")
        with self.assertRaises(EditError):
            editor.change_page({"action": "later", "page": 2, "revision": 2})
        for _ in range(2):
            editor.undo()
        self.assertEqual(editor.data, original)

    def test_copy_permission_survives_an_edit(self):
        with fitz.open(stream=demo_pdf()) as src:
            protected = src.tobytes(encryption=fitz.PDF_ENCRYPT_AES_256, owner_pw="owner",
                                    permissions=fitz.PDF_PERM_MODIFY | fitz.PDF_PERM_ASSEMBLE)
        editor = Editor(protected)
        editor.change_page({"page": 0, "action": "rotate", "revision": 0})
        with self.assertRaisesRegex(EditError, "限制内容提取"):
            self.export(editor, "text")
        with self.assertRaisesRegex(EditError, "限制内容复制"):
            Editor(demo_pdf()).merge_pdf({"revision": 0, "page": 0}, protected)


if __name__ == "__main__":
    unittest.main()

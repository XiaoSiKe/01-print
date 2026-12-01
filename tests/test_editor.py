import unittest

import pymupdf as fitz

from editor import EditError, Editor, demo_pdf, open_pdf


class EditorTests(unittest.TestCase):
    def setUp(self):
        self.original = demo_pdf()
        self.editor = Editor(self.original)

    def text_item(self, part):
        return next(o for o in self.editor.page_info(0)["objects"] if o["kind"] == "text" and part in o["text"])

    def edit(self, part, replacement, **kwargs):
        item = self.text_item(part)
        return self.editor.edit_text({"page": 0, "id": item["id"], "revision": self.editor.revision,
                                      "text": replacement, "size": item["size"], **kwargs})

    def test_chinese_replacement_removes_original_and_preserves_neighbors(self):
        self.edit("会议时间", "会议时间：明天下午")
        with open_pdf(self.editor.data) as doc:
            text = doc[0].get_text()
            self.assertIn("会议时间：明天下午", text)
            self.assertNotIn("2026 年 12 月 01 日", text)
            self.assertIn("项目名称：自由编辑计划", text)
            self.assertEqual(len(doc[0].get_image_info()), 1)
        with open_pdf(self.original) as source:
            self.assertIn("2026 年 12 月 01 日", source[0].get_text())

    def test_undo_redo_restores_exact_bytes_and_branches_history(self):
        self.edit("会议时间", "会议时间：明天")
        edited = self.editor.data
        self.editor.undo()
        self.assertEqual(self.editor.data, self.original)
        self.editor.undo(redo=True)
        self.assertEqual(self.editor.data, edited)
        self.editor.undo()
        self.edit("项目名称", "项目名称：新项目")
        self.assertFalse(self.editor.info()["can_redo"])

    def test_failed_edit_keeps_document_and_history_unchanged(self):
        with self.assertRaises(EditError):
            self.edit("会议时间", "文字" * 100)
        self.assertEqual(self.editor.data, self.original)
        self.assertEqual(self.editor.revision, 0)
        with self.assertRaises(EditError):
            self.edit("会议时间", "第一行\n第二行")
        self.assertEqual(self.editor.revision, 0)

    def test_delete_text_preserves_other_text_and_bitmap(self):
        self.edit("项目名称", "")
        with open_pdf(self.editor.data) as doc:
            self.assertNotIn("项目名称", doc[0].get_text())
            self.assertIn("会议时间", doc[0].get_text())
            self.assertEqual(len(doc[0].get_image_info()), 1)

    def test_new_chinese_text_is_searchable(self):
        self.editor.add_text({"page": 0, "revision": 0, "text": "新增备注：免费编辑", "x": 48, "y": 620})
        with open_pdf(self.editor.data) as doc:
            self.assertIn("新增备注：免费编辑", doc[0].get_text())
            self.assertIn("会议时间", doc[0].get_text())

    def test_image_replacement_updates_exported_pixels(self):
        image = next(o for o in self.editor.page_info(0)["objects"] if o["kind"] == "image")
        pix = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 100, 50), False)
        pix.clear_with(240)
        pix.set_rect(fitz.IRect(0, 0, 100, 50), (200, 30, 40))
        self.editor.replace_image({"page": 0, "revision": 0, "id": image["id"]}, pix.tobytes("png"))
        with open_pdf(self.editor.data) as doc:
            found = doc[0].get_image_info(xrefs=True)[0]
            result = fitz.Pixmap(doc, found["xref"])
            self.assertEqual(result.pixel(25, 25)[:3], (200, 30, 40))
            self.assertIn("会议时间", doc[0].get_text())

    def test_rotation_coordinates_and_edit(self):
        with open_pdf(self.original) as doc:
            doc[0].set_rotation(90)
            editor = Editor(doc.tobytes())
        info = editor.page_info(0)
        self.assertEqual(info["width"], 780)
        item = next(o for o in info["objects"] if o["kind"] == "text" and "会议时间" in o["text"])
        self.assertNotEqual(item["bbox"], item["display_bbox"])
        editor.edit_text({"page": 0, "revision": 0, "id": item["id"], "text": "会议时间：明天"})
        with open_pdf(editor.data) as doc:
            self.assertEqual(doc[0].rotation, 90)
            self.assertIn("会议时间：明天", doc[0].get_text())

    def test_scan_has_no_editable_text_and_allows_added_text(self):
        with fitz.open() as doc:
            page = doc.new_page()
            image = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 300, 400), False)
            image.clear_with(230)
            page.insert_image(page.rect, pixmap=image)
            editor = Editor(doc.tobytes())
        self.assertFalse(any(o["kind"] == "text" for o in editor.page_info(0)["objects"]))
        editor.add_text({"page": 0, "revision": 0, "text": "补充内容", "x": 50, "y": 50})
        with open_pdf(editor.data) as doc:
            self.assertIn("补充内容", doc[0].get_text())
            self.assertEqual(len(doc[0].get_image_info()), 1)

    def test_invalid_and_password_protected_files_are_rejected(self):
        with self.assertRaises(EditError):
            Editor(b"not a pdf")
        with open_pdf(self.original) as doc:
            encrypted = doc.tobytes(encryption=fitz.PDF_ENCRYPT_AES_256, user_pw="secret", owner_pw="owner")
        with self.assertRaisesRegex(EditError, "密码"):
            Editor(encrypted)

    def test_layout_operations_share_history_and_preserve_page_content(self):
        def change(action, index):
            return self.editor.change_page({"revision": self.editor.revision, "page": index, "action": action})

        self.assertEqual(change("insert", 0), {"page": 1})
        self.assertEqual(self.editor.info()["page_count"], 3)
        with open_pdf(self.editor.data) as doc:
            self.assertEqual(doc[1].get_text(), "")
            self.assertIn("Field notes", doc[2].get_text())
        self.assertEqual(change("rotate", 2), {"page": 2})
        with open_pdf(self.editor.data) as doc:
            self.assertEqual(doc[2].rotation, 90)
        self.assertEqual(change("delete", 1), {"page": 1})
        self.editor.undo()
        self.assertEqual(self.editor.info()["page_count"], 3)
        for _ in range(2):
            self.editor.undo()
        self.assertEqual(self.editor.data, self.original)
        self.assertEqual(self.editor.info()["snapshot"], 0)
        self.editor.undo(redo=True)
        self.assertEqual(self.editor.info()["page_count"], 3)

    def test_last_page_deletion_is_atomic(self):
        with fitz.open() as doc:
            doc.new_page()
            editor = Editor(doc.tobytes())
        with self.assertRaisesRegex(EditError, "保留一页"):
            editor.change_page({"revision": 0, "page": 0, "action": "delete"})
        self.assertEqual(editor.info()["snapshot"], 0)
        self.assertFalse(editor.info()["can_undo"])

    def test_edit_preserves_link_over_edited_text(self):
        with open_pdf(self.original) as doc:
            page = doc[0]
            rect = page.search_for("会议时间")[0]
            page.insert_link({"kind": fitz.LINK_URI, "from": rect, "uri": "https://example.org/"})
            self.editor = Editor(doc.tobytes())
        self.edit("会议时间", "会议时间：明天")
        with open_pdf(self.editor.data) as result:
            self.assertEqual(result[0].get_links()[0]["uri"], "https://example.org/")

    def test_cjk_replacement_uses_written_width_for_borders_and_neighbors(self):
        for with_neighbor in (False, True):
            with self.subTest(with_neighbor=with_neighbor), fitz.open() as source:
                p = source.new_page(width=350 if with_neighbor else 240, height=160)
                p.insert_text((90, 65), "Name", fontsize=16)
                if with_neighbor:
                    p.insert_text((210, 65), "End", fontsize=16)
                editor = Editor(source.tobytes())
                item = next(i for i in editor.page_info(0)["objects"] if i["text"] == "Name")
                original = editor.data
                with self.assertRaisesRegex(EditError, "超出页面|相邻文字"):
                    editor.edit_text({"revision":0, "page":0, "id":item["id"], "size":16, "text":"校" + "i" * 12})
                self.assertEqual(editor.data, original)
                editor.edit_text({"revision":0, "page":0, "id":item["id"], "size":8, "text":"校" + "i" * 12})
                with open_pdf(editor.data) as out:
                    self.assertIn("校" + "i" * 12, out[0].get_text())

    def test_unwritable_glyphs_leave_text_and_history_intact(self):
        original = self.editor.data
        for text in ("中文🎉", "中文•稿", "𠮷"):
            with self.subTest(text=text), self.assertRaisesRegex(EditError, "字体"):
                self.editor.add_text({"page":0, "revision":0, "text":text, "x":50, "y":50})
            self.assertEqual(self.editor.data, original)
        with self.assertRaisesRegex(EditError, "字体"):
            self.edit("会议时间", "Euro €", font="helv")
        self.assertEqual(self.editor.revision, 0)

    def test_stale_revision_is_rejected(self):
        self.edit("会议时间", "会议时间：明天")
        with self.assertRaisesRegex(EditError, "已经更新"):
            self.editor.add_text({"page": 0, "revision": 0, "text": "冲突", "x": 50, "y": 620})

    def test_does_not_apply_preexisting_redaction_marks(self):
        with open_pdf(self.original) as doc:
            doc[0].add_redact_annot(fitz.Rect(40, 40, 300, 100))
            self.editor = Editor(doc.tobytes())
        original = self.editor.data
        with self.assertRaisesRegex(EditError, "涂黑标记"):
            self.edit("会议时间", "会议时间：明天")
        self.assertEqual(self.editor.data, original)


if __name__ == "__main__":
    unittest.main()

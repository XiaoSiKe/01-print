import unittest
from io import BytesIO
from unittest.mock import patch

import pymupdf as fitz
from fontTools.ttLib import TTFont

from editor import EditError, Editor, demo_pdf, open_pdf
from pdfcore import fontmatch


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
                    editor.edit_text({"revision":0, "page":0, "id":item["id"], "size":16, "font":"china-s", "text":"校" * 11})
                self.assertEqual(editor.data, original)
                editor.edit_text({"revision":0, "page":0, "id":item["id"], "size":8, "font":"china-s", "text":"校" * 11})
                with open_pdf(editor.data) as out:
                    self.assertIn("校" * 11, out[0].get_text())

    def test_unwritable_glyphs_leave_text_and_history_intact(self):
        original = self.editor.data
        for text in ("中文🎉", "中文\u0378"):
            with self.subTest(text=text), self.assertRaisesRegex(EditError, "字体"):
                self.editor.add_text({"page":0, "revision":0, "text":text, "x":50, "y":50})
            self.assertEqual(self.editor.data, original)
        with self.assertRaisesRegex(EditError, "字体"):
            self.edit("会议时间", "纯中文", font="helv")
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


class FontPreservationTests(unittest.TestCase):
    def embedded_pdf(self, code, text, subset=False, size=15.234567):
        with fitz.open() as doc:
            page = doc.new_page()
            page.insert_font(fontname="source", fontbuffer=fitz.Font(code).buffer)
            page.insert_text((40, 80), text, fontname="source", fontsize=size)
            if subset:
                doc.subset_fonts()
            return doc.tobytes()

    def replace(self, editor, text, **options):
        item = next(i for i in editor.page_info(0)["objects"] if i["kind"] == "text")
        result = editor.edit_text({"page": 0, "revision": editor.revision,
                                   "id": item["id"], "text": text, **options})
        return item, result

    def test_embedded_faces_keep_pixels_weight_and_precise_size(self):
        for code in ("helv", "hebo", "tiro", "tiit", "china-s"):
            for subset in (False, True):
                with self.subTest(code=code, subset=subset):
                    before, after = ("中文正文 ABC", "正文中文 ABC") if code == "china-s" else ("Regular text", "text Regular")
                    editor = Editor(self.embedded_pdf(code, before, subset))
                    item, result = self.replace(editor, after)
                    self.assertTrue(result["exact_font"], result)
                    self.assertFalse(result["font_fallback"], result)
                    reference = self.embedded_pdf(code, after, size=item["size"])
                    with open_pdf(editor.data) as actual, open_pdf(reference) as expected:
                        clip = fitz.Rect(20, 40, 360, 110)
                        actual_pixels = actual[0].get_pixmap(clip=clip, matrix=fitz.Matrix(2, 2)).samples
                        expected_pixels = expected[0].get_pixmap(clip=clip, matrix=fitz.Matrix(2, 2)).samples
                        self.assertTrue(actual_pixels == expected_pixels, "Replacement changed the original font outlines or weight")
                        self.assertEqual(actual[0].get_text().strip(), after)

    def test_missing_han_glyphs_use_one_face_for_the_whole_replacement(self):
        original = self.embedded_pdf("china-s", "活动", subset=True)
        editor = Editor(original)
        replacement = "阿和空间啊姐卡活动"
        with self.assertRaisesRegex(EditError, "原字体.*原文未改"):
            self.replace(editor, replacement)
        self.assertEqual(editor.data, original)
        self.assertEqual(editor.revision, 0)
        _, result = self.replace(editor, replacement, font="compatible")
        self.assertTrue(result["font_fallback"])
        self.assertFalse(result["exact_font"])
        with open_pdf(editor.data) as actual:
            page = actual[0]
            self.assertEqual(page.get_text().strip(), replacement)
            traces = page.get_texttrace()
            self.assertEqual(len({s["font"] for s in traces}), 1)
            self.assertEqual({s["type"] for s in traces}, {0}, "No synthetic bold stroke")
            self.assertTrue(all(not s["flags"] & 16 for s in traces))
        self.assertIn("整段", result["notice"])
        edited = editor.data
        editor.undo()
        self.assertEqual(editor.data, original)
        editor.undo(redo=True)
        self.assertEqual(editor.data, edited)

    def test_predefined_chinese_serif_and_sans_stay_in_their_families(self):
        for code, expected_font in (("china-ss", "Song"), ("china-s", "Heiti")):
            with self.subTest(code=code), fitz.open() as doc:
                doc.new_page().insert_text((40, 80), "中文正文", fontname=code)
                editor = Editor(doc.tobytes())
                _, result = self.replace(editor, "正文中文")
                self.assertTrue(result["exact_font"])
                with open_pdf(editor.data) as actual:
                    spans = [s for b in actual[0].get_text("dict")["blocks"] for l in b["lines"] for s in l["spans"]]
                    self.assertTrue(all(s["font"] == expected_font for s in spans))

    def test_cff_subset_empty_glyph_slots_use_visible_fallback(self):
        for code in ("helv", "hebo", "tiro"):
            with self.subTest(code=code):
                editor = Editor(self.embedded_pdf(code, "Hello", subset=True))
                _, result = self.replace(editor, "Hello Q", font="compatible")
                self.assertTrue(result["font_fallback"])
                expected = {"helv": "Helvetica", "hebo": "Helvetica", "tiro": "Times-Roman"}[code]
                self.assertEqual(expected, result["font_used"])
                with open_pdf(editor.data) as actual:
                    self.assertEqual(actual[0].get_text().strip(), "Hello Q")
                    box = actual[0].search_for("Q")[0]
                    pixels = actual[0].get_pixmap(clip=box, matrix=fitz.Matrix(2, 2)).samples
                    self.assertTrue(any(value < 100 for value in pixels), "A searchable glyph must also be visible")

    def test_truetype_postscript_name_matches_its_full_name_resource(self):
        with TTFont(BytesIO(fitz.Font("china-s").buffer)) as font:
            names = {1: "Office Sans", 2: "Regular", 3: "OfficeSansUnique",
                     4: "Office Sans Regular", 6: "OfficeSansMT"}
            for record in font["name"].names:
                if record.nameID in names:
                    record.string = names[record.nameID].encode(record.getEncoding())
            output = BytesIO()
            font.save(output)
        buffer = output.getvalue()
        with fitz.open() as doc:
            page = doc.new_page()
            xref = page.insert_font(fontname="original", fontbuffer=buffer)
            page.insert_text((40, 80), "Regular text", fontname="original", fontsize=14)
            # Office exports can use the full name on the Type0 resource and
            # a PostScript alias on its descendant (Arial Regular/ArialMT).
            descendant = int(doc.xref_get_key(xref, "DescendantFonts")[1].strip("[]").split()[0])
            doc.xref_set_key(descendant, "BaseFont", "/OfficeSansMT")
            editor = Editor(doc.tobytes())
            item = editor.page_info(0)["objects"][0]
            self.assertNotEqual(item["font"], page.get_fonts()[0][3])
        _, result = self.replace(editor, "text Regular")
        self.assertTrue(result["exact_font"], result)
        with open_pdf(editor.data) as actual, fitz.open() as expected:
            page = expected.new_page()
            page.insert_font(fontname="reference", fontbuffer=buffer)
            page.insert_text((40, 80), "text Regular", fontname="reference", fontsize=14)
            clip = fitz.Rect(20, 40, 360, 110)
            self.assertEqual(actual[0].get_pixmap(clip=clip).samples, page.get_pixmap(clip=clip).samples)

    def test_auto_fallback_keeps_latin_width_in_one_face_and_preserves_neighbors(self):
        with fitz.open() as doc:
            page = doc.new_page(width=350, height=160)
            page.insert_text((90, 65), "Name", fontsize=16)
            page.insert_text((210, 65), "End", fontsize=16)
            editor = Editor(doc.tobytes())
        _, result = self.replace(editor, "校" + "i" * 12, font="compatible")
        self.assertTrue(result["font_fallback"])
        with open_pdf(editor.data) as actual:
            self.assertIn("End", actual[0].get_text())
            boxes = actual[0].search_for("i" * 12)
            self.assertEqual(len(boxes), 1)
            self.assertLess(boxes[0].x1, 210)
            traces = [s for s in actual[0].get_texttrace() if 89 < s["bbox"][0] < 210]
            self.assertEqual(len({s["font"] for s in traces}), 1)

    def test_unwritable_auto_glyph_does_not_mutate_document(self):
        editor = Editor(self.embedded_pdf("china-s", "中文正文", subset=True))
        original = editor.data
        with self.assertRaisesRegex(EditError, "字体"):
            self.replace(editor, "中文🎉")
        self.assertEqual(editor.data, original)
        self.assertEqual(editor.revision, 0)
        self.assertFalse(editor.info()["can_undo"])

    def test_unchanged_auto_edit_keeps_original_bytes(self):
        editor = Editor(self.embedded_pdf("china-s", "中文正文", subset=True))
        original = editor.data
        self.replace(editor, "中文正文")
        self.assertEqual(editor.data, original)
        self.assertEqual(editor.revision, 0)

    def test_continued_edits_keep_regular_and_bold_faces_separate(self):
        with fitz.open() as doc:
            page = doc.new_page()
            for code, y, text in (("helv", 80, "Regular text"), ("hebo", 120, "Bold type")):
                page.insert_font(fontname=code + "source", fontbuffer=fitz.Font(code).buffer)
                page.insert_text((40, y), text, fontname=code + "source", fontsize=14)
            doc.subset_fonts()
            editor = Editor(doc.tobytes())
        for before, after in (("Regular text", "text Regular"), ("Bold type", "type Bold"), ("text Regular", "Regular text")):
            item = next(i for i in editor.page_info(0)["objects"] if i.get("text") == before)
            result = editor.edit_text({"page": 0, "revision": editor.revision, "id": item["id"], "text": after})
            self.assertTrue(result["exact_font"])
        with open_pdf(editor.data) as actual:
            spans = [s for b in actual[0].get_text("dict")["blocks"] for l in b["lines"] for s in l["spans"]]
            self.assertFalse(next(s for s in spans if s["text"] == "Regular text")["flags"] & 16)
            self.assertTrue(next(s for s in spans if s["text"] == "type Bold")["flags"] & 16)

    def test_extended_han_and_symbols_export_with_one_visible_searchable_face(self):
        original = self.embedded_pdf("tiro", "Original field", subset=True)
        editor = Editor(original)
        replacement = "姓名𠮷𡌛𰻞𱁬𱍊𪚥，〇·€"
        _, result = self.replace(editor, replacement, font="compatible")
        self.assertTrue(result["font_fallback"])
        self.assertEqual(result["font_used"], "零一广覆盖宋体")
        with open_pdf(editor.data) as output:
            page = output[0]
            self.assertEqual(page.get_text().strip(), replacement)
            self.assertEqual(len(page.search_for(replacement)), 1)
            self.assertEqual(len(page.get_fonts()), 1)
            self.assertTrue(page.get_fonts()[0][1] in {"ttf", "otf"})
            trace, = page.get_texttrace()
            self.assertFalse(trace["flags"] & 16)
            self.assertEqual(trace["type"], 0)
            for _, _, _, bbox in trace["chars"]:
                pix = page.get_pixmap(clip=fitz.Rect(bbox), matrix=fitz.Matrix(3, 3))
                self.assertLess(min(pix.samples), 200, "Each codepoint must draw visible ink")
        editor.undo()
        self.assertEqual(editor.data, original)

    def test_song_never_silently_switches_to_black_when_no_song_face_covers_the_edit(self):
        original = self.embedded_pdf("tiro", "Original field", subset=True)
        editor = Editor(original)
        with patch.object(fontmatch, "_system_cjk_face", return_value=None), \
                patch.object(fontmatch, "_wide_serif", return_value=None):
            with self.assertRaisesRegex(EditError, "宋体字库.*原文未改"):
                self.replace(editor, "姓名𠮷𱁬", font="compatible")
        self.assertEqual(editor.data, original)
        self.assertEqual(editor.revision, 0)
        _, result = self.replace(editor, "姓名𠮷𱁬", font="china-s")
        self.assertEqual(result["font_used"], "零一广覆盖黑体")

    def test_compatible_song_substitute_is_regular_even_if_original_is_bold(self):
        editor = Editor(self.embedded_pdf("tibo", "Bold", subset=True))
        _, result = self.replace(editor, "加粗的中文", font="compatible")
        self.assertEqual(result["font_used"], "Noto Serif SC Regular")
        with open_pdf(editor.data) as output:
            trace, = output[0].get_texttrace()
            self.assertFalse(trace["flags"] & 16)
            self.assertEqual(trace["type"], 0)

    def test_shared_han_outlines_keep_distinct_unicode_characters(self):
        editor = Editor(self.embedded_pdf("tiro", "Original field"))
        replacement = "不不 串串 丹丹"
        self.replace(editor, replacement, font="compatible")
        with open_pdf(editor.data) as output:
            self.assertEqual(output[0].get_text().strip(), replacement)
            self.assertEqual(len(output[0].get_fonts()), 1)

    def test_imported_complete_face_preserves_outlines_for_new_glyphs(self):
        editor = Editor(self.embedded_pdf("china-s", "活动正文", subset=True))
        original = editor.data
        editor.import_font({"revision": 0}, fitz.Font("cjk").buffer)
        self.assertEqual(editor.data, original)
        _, result = self.replace(editor, "姓名活动正文")
        self.assertTrue(result["exact_font"], result)
        with open_pdf(editor.data) as actual, open_pdf(self.embedded_pdf("china-s", "姓名活动正文")) as reference:
            clip = fitz.Rect(20, 40, 360, 110)
            self.assertEqual(actual[0].get_pixmap(clip=clip).samples, reference[0].get_pixmap(clip=clip).samples)

    def test_same_name_import_with_changed_letterform_metrics_is_not_original(self):
        editor = Editor(self.embedded_pdf("china-s", "活动正文", subset=True))
        original = editor.data
        with TTFont(BytesIO(fitz.Font("cjk").buffer)) as face:
            name = face.getBestCmap()[ord("活")]
            width, bearing = face["hmtx"].metrics[name]
            face["hmtx"].metrics[name] = (width + 50, bearing)
            modified = BytesIO()
            face.save(modified)
        editor.import_font({"revision": 0}, modified.getvalue())
        with self.assertRaisesRegex(EditError, "原字体.*原文未改"):
            self.replace(editor, "姓名活动正文")
        self.assertEqual(editor.data, original)
        self.assertEqual(editor.revision, 0)

    def test_unembedded_arial_like_font_is_not_marked_as_helvetica_original(self):
        with fitz.open() as doc:
            page = doc.new_page()
            xref = page.insert_font(fontname="helv")
            page.insert_text((40, 80), "Old text")
            doc.xref_set_key(xref, "BaseFont", "/ArialMT")
            editor = Editor(doc.tobytes())
        original = editor.data
        with self.assertRaisesRegex(EditError, "原字体.*原文未改"):
            self.replace(editor, "New text")
        self.assertEqual(editor.data, original)

    def test_multiple_legacy_nameless_fonts_use_actual_source_outlines(self):
        from pdfcore import fontassets

        originals = ("宋体正文", "黑体正文")
        replacements = ("正文宋体", "正文黑体")
        with fitz.open() as doc:
            page = doc.new_page()
            for i, words in enumerate(originals):
                with TTFont(BytesIO(fontassets.noto(words, serif=i == 0, weight=400))) as face:
                    del face["name"]
                    buffer = BytesIO()
                    face.save(buffer)
                resource = f"legacy{i}"
                page.insert_font(fontname=resource, fontbuffer=buffer.getvalue())
                page.insert_text((40, 70 + i * 70), words, fontname=resource, fontsize=14)
            editor = Editor(doc.tobytes())
        self.assertEqual([item["font"] for item in editor.page_info(0)["objects"]], ["(null)", "(null)"])
        for old, new in zip(originals, replacements):
            selected = next(o for o in editor.page_info(0)["objects"] if o.get("text") == old)
            result = editor.edit_text({"page": 0, "id": selected["id"], "revision": editor.revision, "text": new})
            self.assertTrue(result["exact_font"], result)
        with open_pdf(editor.data) as output:
            self.assertEqual(set(output[0].get_text().splitlines()), set(replacements))

    def test_fullwidth_spaces_are_not_mistaken_for_lost_original_glyphs(self):
        editor = Editor(self.embedded_pdf("china-s", "中文　正文", subset=True))
        _, result = self.replace(editor, "正文　中文")
        self.assertTrue(result["exact_font"])
        with open_pdf(editor.data) as output:
            self.assertEqual(output[0].get_text().strip(), "正文　中文")

    def test_to_unicode_can_reuse_an_undrawn_glyph_in_the_embedded_original(self):
        with open_pdf(self.embedded_pdf("china-s", "活动正文")) as doc:
            xref = doc[0].get_fonts()[0][0]
            descendant = int(doc.xref_get_key(xref, "DescendantFonts")[1].strip("[]").split()[0])
            descriptor = int(doc.xref_get_key(descendant, "FontDescriptor")[1].split()[0])
            stream = int(doc.xref_get_key(descriptor, "FontFile2")[1].split()[0])
            with TTFont(BytesIO(doc.xref_stream(stream))) as face:
                del face["cmap"]
                binary = BytesIO()
                face.save(binary)
            doc.update_stream(stream, binary.getvalue())
            editor = Editor(doc.tobytes())
        _, result = self.replace(editor, "姓名活动正文")
        self.assertTrue(result["exact_font"], result)
        with open_pdf(editor.data) as actual, open_pdf(self.embedded_pdf("china-s", "姓名活动正文")) as reference:
            clip = fitz.Rect(20, 40, 360, 110)
            self.assertEqual(actual[0].get_pixmap(clip=clip).samples, reference[0].get_pixmap(clip=clip).samples)

    def test_add_text_supports_supplementary_han_and_symbols(self):
        editor = Editor(self.embedded_pdf("tiro", "Original field"))
        editor.add_text({"page": 0, "revision": 0, "text": "𠮷𱁬•稿\n新行€", "x": 40, "y": 120})
        with open_pdf(editor.data) as output:
            self.assertIn("𠮷𱁬•稿\n新行€", output[0].get_text())


if __name__ == "__main__":
    unittest.main()

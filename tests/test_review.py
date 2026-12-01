import unittest
from unittest.mock import patch

import pymupdf as fitz

from editor import Editor, EditError, demo_pdf
from review import annotate, number_pages, search


class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.editor = Editor(demo_pdf())

    def mark(self, **fields):
        return annotate(self.editor, {"revision": self.editor.revision, "page": 0, **fields})

    def test_cross_page_search_and_annotated_pdf_round_trip(self):
        result = search(self.editor, {"query": "STUDIO ARCHIVE", "revision": 0})
        self.assertEqual([h["page"] for h in result["hits"]], [0, 1])
        self.assertIsNone(result["next"])
        self.mark(action="highlight", page=1, query="STUDIO ARCHIVE", ordinal=0, note="校对标题")
        reopened = Editor(self.editor.data)
        [marker] = reopened.page_info(1)["marks"]
        self.assertEqual((marker["kind"], marker["note"]), ("highlight", "校对标题"))
        self.mark(action="update", page=1, xref=marker["xref"], note="已核对")
        saved = self.editor.data
        self.assertEqual(self.editor.page_info(1)["marks"][0]["note"], "已核对")
        self.mark(action="remove", page=1, xref=self.editor.page_info(1)["marks"][0]["xref"])
        self.assertEqual(self.editor.page_info(1)["marks"], [])
        self.editor.undo()
        self.assertEqual(self.editor.data, saved)

    def test_search_cursor_keeps_all_occurrences(self):
        with fitz.open() as src:
            for count in (75, 42):
                p = src.new_page(height=950)
                for row in range(count):
                    p.insert_text((20, 18 + row * 12), "review", fontsize=8)
            editor = Editor(src.tobytes())
        args = {"query": "review", "revision": 0}
        first = search(editor, args)
        second = search(editor, {**args, **first["next"]})
        hits = [(h["page"], h["ordinal"]) for h in first["hits"] + second["hits"]]
        self.assertEqual(len(set(hits)), 117)
        self.assertIsNone(second["next"])
        self.assertEqual(first["hits"][0]["box"][0], 20)

    def test_rotated_display_search_highlight_and_sticky(self):
        self.editor.change_page({"action": "rotate", "page": 0, "revision": 0})
        [hit] = search(self.editor, {"query": "会议时间", "revision": 1})["hits"]
        self.mark(action="highlight", query="会议时间", ordinal=0, note="")
        box = fitz.Rect(self.editor.page_info(0)["marks"][0]["box"])
        self.assertTrue(box.contains(fitz.Rect(hit["box"]).tl))
        self.mark(action="sticky", x=84, y=111, note="复核图片")
        item = next(m for m in self.editor.page_info(0)["marks"] if m["kind"] == "sticky")
        self.assertTrue((fitz.Rect(item["box"]) + (-25, -25, 25, 25)).contains(fitz.Point(84, 111)))
        self.assertEqual(item["note"], "复核图片")

    def test_invalid_mark_does_not_commit(self):
        original = self.editor.data
        for fields in [{"action":"sticky", "note":"", "x":20, "y":20},
                       {"action":"highlight", "query":"absent", "ordinal":0},
                       {"action":"remove", "xref":5}]:
            with self.assertRaises(EditError):
                self.mark(**fields)
        self.assertEqual(self.editor.data, original)
        self.assertEqual(self.editor.revision, 0)

    def test_annotating_restricted_pdf_is_refused(self):
        with fitz.open(stream=demo_pdf()) as src:
            restricted = src.tobytes(encryption=fitz.PDF_ENCRYPT_AES_256, owner_pw="owner",
                                     permissions=fitz.PDF_PERM_MODIFY)
        self.editor = Editor(restricted)
        with self.assertRaisesRegex(EditError, "限制批注"):
            self.mark(action="sticky", x=20, y=20, note="批准")
        self.assertEqual(self.editor.data, restricted)

    def test_batch_number_order_position_rotation_and_undo(self):
        self.editor.change_page({"action":"rotate","page":0,"revision":0})
        before = self.editor.data
        number_pages(self.editor, {"revision":1, "range":"2,1", "start":41, "position":"right"})
        with fitz.open(stream=self.editor.data) as result:
            for i, label in enumerate(("42", "41")):
                p = result[i]
                [hit] = p.search_for(label)
                viewed = hit * p.rotation_matrix
                self.assertAlmostEqual(viewed.x1, p.rect.width - 16, delta=1)
                self.assertGreater(viewed.y0, p.rect.height - 35)
        self.editor.undo()
        self.assertEqual(self.editor.data, before)

    def test_preview_reuses_image_inventory_until_the_document_changes(self):
        def uses():
            return next(i["uses"] for i in self.editor.page_info(0)["objects"] if i["kind"] == "image")

        original = uses()
        visited = []
        extract = fitz.Page.get_image_info

        def record(page, *args, **kwargs):
            visited.append(page.number)
            return extract(page, *args, **kwargs)

        with patch.object(fitz.Page, "get_image_info", record):
            self.assertEqual(uses(), original)
            self.assertNotIn(1, visited)
        self.editor.merge_pdf({"page": 1, "revision": 0}, demo_pdf())
        self.assertEqual(uses(), original * 2)
        self.editor.undo()
        self.assertEqual(uses(), original)

    def test_note_is_wholly_visible_at_page_edges_for_every_rotation(self):
        for rotation in (0, 90, 180, 270):
            with self.subTest(rotation=rotation), fitz.open() as doc:
                p = doc.new_page(width=200, height=300)
                p.set_rotation(rotation)
                bounds = p.rect
                editor = Editor(doc.tobytes())
                annotate(editor, {"page":0, "revision":0, "action":"sticky", "note":"页边",
                                  "x":bounds.width - 1, "y":bounds.height - 1})
                reopened = Editor(editor.data)
                [item] = reopened.page_info(0)["marks"]
                self.assertTrue(bounds.contains(fitz.Rect(item["box"])))
                self.assertEqual(item["note"], "页边")

    def test_tiny_page_rolls_back_whole_batch(self):
        with fitz.open() as src:
            src.new_page()
            src.new_page(width=30, height=30)
            editor = Editor(src.tobytes())
        with self.assertRaisesRegex(EditError, "第 2 页"):
            number_pages(editor, {"revision":0, "range":"all"})
        self.assertEqual(editor.revision, 0)


if __name__ == "__main__":
    unittest.main()

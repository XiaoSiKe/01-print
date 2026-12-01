"""Searchable text, native PDF review annotations and printed page numbers."""
import pymupdf as fitz

from conversions import page_range
from editor import EditError, number, objects_for_page, open_pdf


def keyword(payload):
    value = payload.get("query")
    if not isinstance(value, str) or not value.strip():
        raise EditError("请输入查找内容。")
    return value.strip()


def search(editor, payload):
    editor.check_revision(payload)
    query = keyword(payload)
    first = editor.page_number(payload.get("from_page", 0))
    offset = payload.get("offset", 0)
    if type(offset) is not int or offset < 0:
        raise EditError("查找位置无效。")
    hits = []
    with open_pdf(editor.data) as doc:
        for index in range(first, len(doc)):
            page = doc[index]
            quads = page.search_for(query, quads=True)
            for ordinal in range(offset if index == first else 0, len(quads)):
                if len(hits) == 100:
                    return {"hits": hits, "next": {"from_page": index, "offset": ordinal}}
                hits.append({"page": index, "ordinal": ordinal,
                             "box": list(quads[ordinal].rect * page.rotation_matrix)})
    return {"hits": hits, "next": None}


def annotate(editor, payload):
    editor.check_revision(payload)
    index = editor.page_number(payload.get("page"))
    action = payload.get("action")
    note = payload.get("note", "")
    if not isinstance(note, str) or len(note) > 4000:
        raise EditError("批注限 4000 字。")
    with open_pdf(editor.data) as doc:
        if not doc.permissions & fitz.PDF_PERM_ANNOTATE:
            raise EditError("这份 PDF 限制批注。")
        page = doc[index]
        if action in {"update", "remove"}:
            xref = payload.get("xref")
            annot = next((a for a in page.annots(types=[fitz.PDF_ANNOT_TEXT, fitz.PDF_ANNOT_HIGHLIGHT])
                          if a.xref == xref), None)
            if annot is None:
                raise EditError("这条批注已变化，请重新选择。")
            if action == "remove":
                page.delete_annot(annot)
            else:
                if annot.type[0] == fitz.PDF_ANNOT_TEXT and not note.strip():
                    raise EditError("请输入便签内容。")
                annot.set_info(content=note)
        elif action == "sticky":
            if not note.strip():
                raise EditError("请输入便签内容。")
            x = number(payload.get("x"), 0, page.rect.width, "横坐标")
            y = number(payload.get("y"), 0, page.rect.height, "纵坐标")
            # The native Note icon occupies 16 pt from its viewed anchor.
            if min(page.rect.width, page.rect.height) < 16:
                raise EditError("当前页面太小，放不下便签图标。")
            point = fitz.Point(min(x, page.rect.width - 16), min(y, page.rect.height - 16)) * page.derotation_matrix
            annot = page.add_text_annot(point, note, icon="Note")
            annot.set_colors(stroke=(.68, .68, .68))
            annot.update()
        elif action == "highlight":
            if "id" in payload:
                item = editor.select(objects_for_page(page), payload["id"], "text")
                quad = fitz.Rect(item["bbox"]).quad
            else:
                quads = page.search_for(keyword(payload), quads=True)
                n = payload.get("ordinal")
                if type(n) is not int or not 0 <= n < len(quads):
                    raise EditError("查找结果已变化，请重新查找。")
                quad = quads[n]
            annot = page.add_highlight_annot(quad)
            annot.set_info(content=note)
            annot.set_colors(stroke=(.64, .64, .64))
            annot.update(opacity=.46)
        else:
            raise EditError("批注操作无效。")
        editor.commit(doc)
    return {"page": index}


def number_pages(editor, payload):
    editor.check_revision(payload)
    indexes = page_range(payload.get("range"), editor.count)
    start = payload.get("start", 1)
    position = payload.get("position", "center")
    if type(start) is not int or start < 1 or start > 999999:
        raise EditError("起始页码须为 1 至 999999 的整数。")
    if position not in ("left", "center", "right"):
        raise EditError("请选择页码的位置。")
    with open_pdf(editor.data) as doc:
        for offset, index in enumerate(indexes):
            page = doc[index]
            text = str(start + offset)
            width = fitz.get_text_length(text, fontname="helv", fontsize=10)
            if page.rect.width < width + 32 or page.rect.height < 36:
                raise EditError(f"第 {index + 1} 页过小，无法放置页码。")
            x = {"left": 16, "center": (page.rect.width - width) / 2, "right": page.rect.width - width - 16}[position]
            origin = fitz.Point(x, page.rect.height - 14) * page.derotation_matrix
            page.insert_text(origin, text, fontsize=10, fontname="helv", color=(.28, .28, .28), rotate=page.rotation)
        editor.commit(doc)
    return {"page": indexes[0], "numbered": len(indexes)}

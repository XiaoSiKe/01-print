"""Local PDF object editing. All changes are committed as new in-memory snapshots."""
import math
import re
import sys
from pathlib import Path
from collections import Counter

import pymupdf as fitz

# Run the upstream src-layout engine directly from the local checkout.
sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))
from pdfcore import boxregistry, fontassets, fontmatch, pages, textedit
from pdfcore.fontlibrary import MAX_FONT_BYTES


class EditError(ValueError):
    pass


def open_pdf(data, require_modify=True):
    try:
        doc = fitz.open(stream=data, filetype="pdf")
    except Exception as exc:
        raise EditError("无法打开这个 PDF，文件可能已损坏。") from exc
    if not doc.is_pdf:
        doc.close()
        raise EditError("请选择有效的 PDF 文件。")
    if doc.needs_pass:
        doc.close()
        raise EditError("这个 PDF 有打开密码，请先用密码解锁后再打开。")
    if not doc.page_count:
        doc.close()
        raise EditError("这个 PDF 没有页面。")
    if require_modify and not doc.permissions & fitz.PDF_PERM_MODIFY:
        doc.close()
        raise EditError("这个 PDF 限制了编辑，请使用允许编辑的副本。")
    return doc


def render_png(page, scale):
    scale = min(scale, 2400 / max(page.rect.width, page.rect.height))
    return page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False).tobytes("png")


def color_hex(value):
    return "#%06x" % value


def color_tuple(value):
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", str(value)):
        raise EditError("请选择有效的文字颜色。")
    return tuple(int(value[i:i + 2], 16) / 255 for i in (1, 3, 5))


def number(value, low, high, label):
    try:
        value = float(value)
    except (ValueError, TypeError) as exc:
        raise EditError(label + "无效。") from exc
    if not math.isfinite(value) or not low <= value <= high:
        raise EditError(f"{label}应在 {low:g} 到 {high:g} 之间。")
    return value


def objects_for_page(page, spans=None):
    if spans is None:
        spans = textedit.extract_spans(page.parent, page.number)
    embedded_names = {textedit.strip_subset_prefix(entry[3]) for entry in page.get_fonts()
                      if entry[1] != "n/a"}
    items = []
    for index, span in enumerate(spans):
        if not span.text.strip():
            continue
        items.append({
            "id": f"t-{index}", "kind": "text", "text": span.text,
            "bbox": list(span.bbox), "display_bbox": list(fitz.Rect(span.bbox) * page.rotation_matrix),
            "origin": list(span.origin), "size": span.size, "font": span.font,
            "base14": span.base14, "color": color_hex(span.color), "editable": span.rotation == 0,
            "font_embedded": span.font in embedded_names,
        })
    for index, info in enumerate(page.get_image_info(xrefs=True)):
        bbox = fitz.Rect(info["bbox"])
        visible = bbox & page.rect * page.derotation_matrix
        if visible.is_empty or visible.is_infinite:
            continue
        items.append({
            "id": f"i-{index}", "kind": "image", "bbox": list(bbox),
            "display_bbox": list(bbox * page.rotation_matrix),
            "xref": info["xref"], "width": info["width"], "height": info["height"],
            "editable": info["xref"] > 0,
        })
    return items


class Editor:
    def __init__(self, data, name="文档.pdf", *, font_library=None):
        with open_pdf(data) as doc:
            self.count = doc.page_count
        self.name = name
        self.history = [(data, self.count, 0)]
        self.position = 0
        self.revision = 0
        self.image_uses = None
        self.history_limit = 180 * 1024 ** 2
        self.result_limit = None
        self.page_limit = None
        self.imported_font = None
        self.imported_font_names = []
        self.font_library = font_library

    @property
    def data(self):
        return self.history[self.position][0]

    def info(self):
        return {"name": self.name, "page_count": self.count, "snapshot": self.history[self.position][2], "revision": self.revision,
                "can_undo": self.position > 0, "can_redo": self.position < len(self.history) - 1,
                "imported_font_names": self.imported_font_names}

    def check_revision(self, payload):
        if payload.get("revision") != self.revision:
            raise EditError("文档已经更新，请刷新页面后再试。")

    def page_number(self, value):
        try:
            index = int(value)
        except (TypeError, ValueError) as exc:
            raise EditError("页码无效。") from exc
        if not 0 <= index < self.count:
            raise EditError("页码超出文档范围。")
        return index

    def page_info(self, index):
        with open_pdf(self.data) as doc:
            page = doc[self.page_number(index)]
            items = objects_for_page(page)
            images = [x for x in items if x["kind"] == "image"]
            if images:
                if self.image_uses is None:
                    self.image_uses = Counter(i["xref"] for p in doc for i in p.get_image_info(xrefs=True))
                for item in images:
                    item["uses"] = self.image_uses[item["xref"]]
            marks = [{"xref": a.xref, "kind": "sticky" if a.type[0] == fitz.PDF_ANNOT_TEXT else "highlight",
                      "note": a.info["content"], "box": list(a.rect * page.rotation_matrix)}
                     for a in page.annots(types=[fitz.PDF_ANNOT_TEXT, fitz.PDF_ANNOT_HIGHLIGHT])]
            return {**self.info(), "page": index, "marks": marks, "width": page.rect.width,
                    "height": page.rect.height, "rotation": page.rotation, "objects": items}

    def render(self, index, scale=1.5):
        with open_pdf(self.data) as doc:
            page = doc[self.page_number(index)]
            return render_png(page, scale)

    def commit(self, doc):
        data = doc.tobytes(garbage=4, deflate=True, encryption=fitz.PDF_ENCRYPT_KEEP)
        if self.result_limit and len(data) > self.result_limit:
            raise EditError("编辑结果超过当前工作室的内存上限，请减少合并页面或改用本机版本。")
        if self.page_limit and doc.page_count > self.page_limit:
            raise EditError(f"在线版单份文档最多 {self.page_limit} 页，请先提取需要的页面。")
        self.history = self.history[:self.position + 1] + [(data, doc.page_count, self.revision + 1)]
        # Bound undo memory by both count and bytes. Always keep the current snapshot.
        while len(self.history) > 1 and (len(self.history) > 16 or sum(len(snapshot) for snapshot, _, _ in self.history) > self.history_limit):
            self.history.pop(0)
        self.image_uses = None
        self.count = doc.page_count
        self.position = len(self.history) - 1
        self.revision += 1

    def undo(self, redo=False):
        target = self.position + (1 if redo else -1)
        if 0 <= target < len(self.history):
            self.image_uses = None
            self.position = target
            self.count = self.history[target][1]
            self.revision += 1

    def select(self, objects, object_id, kind):
        for item in objects:
            if item["id"] == object_id and item["kind"] == kind:
                if not item["editable"]:
                    raise EditError("首版暂不支持编辑这个对象。文字需为横排，图片需为独立图片对象。")
                return item
        raise EditError("这个对象已经变化，请重新点选。")

    def import_font(self, payload, data):
        self.check_revision(payload)
        if len(data) > MAX_FONT_BYTES:
            raise EditError("字体文件不能超过 32 MB。")
        if not data.startswith((b"\x00\x01\x00\x00", b"OTTO", b"ttcf", b"true")):
            raise EditError("请选择 TTF、OTF 或 TTC 字体文件。")
        try:
            names = fontassets.imported_names(data)
        except fontassets.FONT_ERRORS as exc:
            raise EditError("无法读取这份字体，请选择有效的字体文件。") from exc
        if not names:
            raise EditError("这份字体没有可嵌入的字形，请选择允许嵌入的完整字体。")
        self.imported_font = data
        self.imported_font_names = list(dict.fromkeys(names))

    def edit_text(self, payload):
        self.check_revision(payload)
        text = payload.get("text", "")
        if not isinstance(text, str) or len(text) > 5000:
            raise EditError("文字不能超过 5000 字。")
        if "\n" in text or "\r" in text:
            raise EditError("当前按原有文字片段编辑，请保持单行；新增文字可以换行。")
        with open_pdf(self.data) as doc:
            page = doc[self.page_number(payload.get("page"))]
            spans = textedit.extract_spans(doc, page.number)
            objects = objects_for_page(page, spans)
            item = self.select(objects, payload.get("id"), "text")
            if any(page.annots(types=[fitz.PDF_ANNOT_REDACT]) or ()):
                raise EditError("这一页有尚未应用的涂黑标记，请使用不含待处理涂黑标记的副本。")
            size = number(payload.get("size", item["size"]), 4, 144, "字号")
            color = payload.get("color", item["color"])
            color_tuple(color)
            font = payload.get("font", "auto")
            if not isinstance(font, str) or font not in {"auto", "compatible", "custom", "china-s", "china-ss", "helv", "hebo", "heit", "hebi", "tiro", "tibo", "tiit", "tibi", "cour", "cobo", "coit", "cobi"}:
                raise EditError("字体无效。")
            span = spans[int(item["id"][2:])]
            if font == "auto" and text == span.text and size == span.size and color.lower() == item["color"]:
                return {"font_used": span.font, "exact_font": True, "font_fallback": False,
                        "notice": "内容未变化，已保留原文字。"}
            try:
                matched = fontmatch.resolve(doc, page.number, span, text, size, int(color[1:], 16),
                                            font, self.imported_font, font_library=self.font_library)
            except (ValueError, RuntimeError) as exc:
                raise EditError(str(exc)) from exc
            origin = fitz.Point(item["origin"])
            target = fitz.Rect(matched.bounds) + (origin.x, origin.y, origin.x, origin.y)
            bounds = page.rect * page.derotation_matrix
            if text and not bounds.contains(target):
                raise EditError("文字会超出页面，请缩小字号或减少字数。")
            # Do not silently write over nearby text if the replacement expands.
            old = fitz.Rect(item["bbox"])
            for other in objects:
                if other["kind"] != "text" or other["id"] == item["id"]:
                    continue
                box = fitz.Rect(other["bbox"])
                new_hit = box & target
                old_hit = box & old
                if text and new_hit.get_area() > old_hit.get_area() + 2:
                    raise EditError("新文字会碰到相邻文字，请缩小字号或减少字数。")
            # Character boxes can overlap between tightly spaced lines. Use the
            # middle of the selected line, and reject overlapping text objects.
            redaction = fitz.Rect(old.x0 + .05, origin.y - item["size"] * .55,
                                  old.x1 - .05, origin.y - item["size"] * .10)
            for other in objects:
                if other["kind"] == "text" and other["id"] != item["id"]:
                    if fitz.Rect(other["bbox"]).intersects(redaction):
                        raise EditError("这段文字与其他文字重叠，首版无法安全单独修改。")
            textedit.replace_span_runs(doc, page.number, span, matched.runs, exact_font=matched.exact,
                                       verify=True)
            self.commit(doc)
        if not matched.runs:
            notice = "已删除原文字，可以撤销。"
        elif matched.fallback:
            notice = f"原字体无法写全，已为整段统一使用 {matched.label}。"
        else:
            notice = "已修改，保留原字体。" if font in {"auto", "compatible"} else "已修改，使用所选字体。"
        return {"font_used": matched.label, "exact_font": matched.exact and font in {"auto", "compatible"},
                "font_fallback": matched.fallback, "notice": notice}

    def add_text(self, payload):
        self.check_revision(payload)
        text = payload.get("text", "")
        if not isinstance(text, str) or not text.strip() or len(text) > 2000:
            raise EditError("请输入 1 到 2000 字的内容。")
        with open_pdf(self.data) as doc:
            page = doc[self.page_number(payload.get("page"))]
            x = number(payload.get("x"), 0, page.rect.width, "横坐标")
            y = number(payload.get("y"), 0, page.rect.height, "纵坐标")
            size = number(payload.get("size", 14), 4, 144, "字号")
            hex_color = payload.get("color", "#111111")
            color = color_tuple(hex_color)
            # New text is placed in displayed page coordinates, even on rotated pages.
            rotate = page.rotation
            shape = page.new_shape()
            rect = fitz.Rect(x, y, page.rect.width - 12, page.rect.height - 12)
            if rect.width < size or rect.height < size * 1.5:
                raise EditError("当前位置太靠近页面边缘，请点选更靠内的位置。")
            unrotated = rect * page.derotation_matrix
            text = text.replace("\r\n", "\n").replace("\r", "\n").expandtabs(4)
            try:
                style = fontmatch.new_text_style(text, size, int(hex_color[1:], 16))
                kwargs = textedit.font_kwargs(style, page, text)
                spare = shape.insert_textbox(unrotated, text, fontsize=size,
                                             color=color, rotate=rotate, **kwargs)
            except (ValueError, RuntimeError) as exc:
                raise EditError(str(exc)) from exc
            if spare < 0:
                raise EditError("剩余空间放不下这些文字，请缩小字号或换个位置。")
            previous = textedit.painted_text_snapshot(page)
            shape.commit()
            try:
                textedit.verify_painted_text(page, text, previous)
            except ValueError as exc:
                raise EditError(str(exc)) from exc
            self.commit(doc)

    def replace_image(self, payload, data):
        self.check_revision(payload)
        if len(data) > 20 * 1024 ** 2:
            raise EditError("图片不能超过 20 MB。")
        if not data.startswith((b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff")):
            raise EditError("请选择 PNG 或 JPG 图片。")
        try:
            pix = fitz.Pixmap(data)
            if pix.width * pix.height > 40_000_000:
                raise EditError("图片尺寸过大，请使用 4000 万像素以内的图片。")
            if pix.colorspace is None:
                raise EditError("这个图片格式暂不支持。")
        except EditError:
            raise
        except Exception as exc:
            raise EditError("无法读取这张图片，请使用 PNG 或 JPG。") from exc
        with open_pdf(self.data) as doc:
            page = doc[self.page_number(payload.get("page"))]
            item = self.select(objects_for_page(page), payload.get("id"), "image")
            page.replace_image(item["xref"], stream=data)
            self.commit(doc)

    def change_page(self, payload):
        self.check_revision(payload)
        index = self.page_number(payload.get("page"))
        action = payload.get("action")
        with open_pdf(self.data) as doc:
            if not doc.permissions & fitz.PDF_PERM_ASSEMBLE:
                raise EditError("这份文档限制了页面整理。")
            if action == "rotate":
                pages.rotate(doc, [index], 90)
            elif action == "insert":
                rect = doc[index].rect
                index += 1
                pages.insert_blank(doc, index, rect.width, rect.height)
            elif action in {"earlier", "later"}:
                target = index + (-1 if action == "earlier" else 1)
                if not 0 <= target < doc.page_count:
                    raise EditError("当前页已经位于文档边界。")
                # Move the later of the two adjacent pages before the earlier.
                # Keeping the original catalog also preserves interactive forms.
                doc.move_page(max(index, target), min(index, target))
                mapping = {i: i for i in range(doc.page_count)}
                mapping[index], mapping[target] = target, index
                boxregistry.remap_pages(doc, mapping)
                index = target
            elif action == "delete":
                if doc.page_count == 1:
                    raise EditError("文档至少需要保留一页。")
                pages.delete(doc, [index])
                index = min(index, doc.page_count - 1)
            else:
                raise EditError("页面操作无效。")
            self.commit(doc)
        return {"page": index}

    def merge_pdf(self, payload, data):
        self.check_revision(payload)
        at = self.page_number(payload.get("page")) + 1
        with open_pdf(self.data) as doc, open_pdf(data, require_modify=False) as source:
            if not doc.permissions & fitz.PDF_PERM_ASSEMBLE:
                raise EditError("当前 PDF 限制页面整理。")
            if not source.permissions & fitz.PDF_PERM_COPY:
                raise EditError("要插入的 PDF 限制内容复制。")
            added = source.page_count
            pages.insert_from(doc, source, at)
            self.commit(doc)
        return {"page": at, "added": added}


def demo_pdf():
    return (Path(__file__).resolve().parent / "samples" / "形态研究.pdf").read_bytes()

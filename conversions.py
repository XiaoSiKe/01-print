"""Local DOCX, text and page-range exports from the current PDF snapshot."""
from contextlib import closing
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
import re

import pymupdf as fitz

from editor import EditError, open_pdf, render_png
from pdfcore import boxregistry

TESSDATA = Path(__file__).resolve().parent / "resources" / "tessdata"
DOCX_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def page_range(value, count):
    """Parse one-based pages in the user's chosen order."""
    if value == "all":
        return list(range(count))
    if not isinstance(value, str) or not value.strip():
        raise EditError("请输入页码，例如 1-3, 5。")
    order = []
    seen = set()
    for part in value.replace("，", ",").split(","):
        match = re.fullmatch(r"\s*([0-9]+)(?:\s*[-–]\s*([0-9]+))?\s*", part)
        if not match:
            raise EditError("页码格式无效，请使用 1-3, 5 这样的格式。")
        first = int(match[1])
        last = int(match[2] or first)
        if not 1 <= first <= last <= count:
            raise EditError(f"页码须在 1 至 {count} 之间，区间须从小到大。")
        for index in range(first - 1, last):
            if index in seen:
                raise EditError(f"第 {index + 1} 页重复了，请检查页码。")
            order.append(index)
            seen.add(index)
    return order


@dataclass
class Export:
    data: bytes
    mime: str
    name: str
    note: str = ""


def editable_text(page, force_ocr=False):
    """Return readable paragraphs and whether local OCR was necessary."""
    native = page.get_text("blocks", sort=True, flags=fitz.TEXTFLAGS_BLOCKS & ~fitz.TEXT_PRESERVE_IMAGES)
    lines = [b[4].strip() for b in native if b[6] == 0 and b[4].strip()]
    if (lines and not force_ocr) or not page.get_contents():
        return lines, False
    # Bound the rendered bitmap for large sheets such as A0 engineering plans.
    dpi = min(240, max(1, int(3600 * 72 / max(page.rect.width, page.rect.height))))
    try:
        textpage = page.get_textpage_ocr(language="chi_sim+eng", dpi=dpi, full=True, tessdata=str(TESSDATA))
    except (RuntimeError, OSError) as exc:
        raise EditError(f"第 {page.number + 1} 页 OCR 未完成，请检查随工具附带的中英文识别模型。") from exc
    blocks = page.get_text("blocks", textpage=textpage, sort=True)
    return [b[4].strip() for b in blocks if b[6] == 0 and b[4].strip()], True


def has_visible_text(page):
    # An existing invisible OCR layer is useful text, but the layout converter
    # ignores it. Send those pages through the editable-paragraph path.
    return any(span["type"] in (0, 1, 2) and span.get("opacity", 1) > 0 and
               any(c[0] > 32 for c in span["chars"]) for span in page.get_texttrace())


def clean_text(text):
    # XML 1.0 excludes most C0 controls, which can occur in PDF text.
    return re.sub(r"[^\x09\x0a\x0d\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]", "", text)


def write_flow_page(word, page, paragraphs, first):
    from docx.enum.section import WD_SECTION
    from docx.shared import Inches, Pt

    section = word.sections[0] if first else word.add_section(WD_SECTION.NEW_PAGE)
    section.page_width, section.page_height = Inches(8.27), Inches(11.69)
    section.left_margin = section.right_margin = Inches(.82)
    section.top_margin = section.bottom_margin = Inches(.78)
    if paragraphs:
        for paragraph in paragraphs:
            word.add_paragraph(clean_text(paragraph))
    elif page.get_contents():
        scale = min(2, 1800 / max(page.rect.width, page.rect.height))
        image = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
        width = min(475, 675 * image.width / image.height)
        word.add_picture(BytesIO(image.tobytes("png")), width=Pt(width))
    else:
        word.add_paragraph()


def supplement_native_text(word, page, layout_has_text):
    # pdf2docx 0.5.13 keeps horizontal and bottom-to-top lines. Restore the
    # other visible directions as editable paragraphs, including on mixed pages.
    flags = fitz.TEXTFLAGS_DICT & ~fitz.TEXT_PRESERVE_IMAGES
    for block in page.get_text("dict", flags=flags, sort=True)["blocks"]:
        for line in block.get("lines", ()):
            dx, dy = line["dir"]
            if layout_has_text and (dx == 1 or dy == -1):
                continue
            text = "".join(s["text"] for s in line["spans"] if s["char_flags"] & 48 and s["alpha"] > 0)
            if text.strip():
                word.add_paragraph(clean_text(text))


def export_word(data, doc, indexes, force_ocr, name):
    from docx import Document
    from pdf2docx import Converter

    word = Document()
    word.core_properties.title = name
    native = {i for i in indexes if not force_ocr and has_visible_text(doc[i])}
    ocr_pages = image_pages = 0
    # Let the upstream layout engine reconstruct native tables, images and runs.
    with closing(Converter(stream=data)) as converter:
        if native:
            # Work in the PDF content's own coordinate system. pdf2docx can
            # discard horizontal source spans when the page has a display rotation.
            for index in native:
                converter.fitz_doc[index].set_rotation(0)
            settings = {**converter.default_settings, "ignore_page_error": False, "raw_exceptions": True}
            converter.parse(pages=sorted(native), **settings)
        for position, index in enumerate(indexes):
            if index in native:
                body = word.element.body
                before = len(body) - 1  # final section properties remain at the end
                converter.pages[index].make_docx(word)
                layout_has_text = any(node.xpath(".//w:t") for node in list(body)[before:-1])
                supplement_native_text(word, doc[index], layout_has_text)
                continue
            page = doc[index]
            paragraphs, used_ocr = editable_text(page, force_ocr)
            ocr_pages += int(used_ocr)
            image_pages += int(not paragraphs and bool(page.get_contents()))
            write_flow_page(word, page, paragraphs, position == 0)
    result = BytesIO()
    word.save(result)
    note = f"已导出 Word，共处理 {len(indexes)} 页。"
    if ocr_pages:
        note += f"其中 {ocr_pages} 页使用本机 OCR，请校对识别结果。"
    if image_pages:
        note += f"{image_pages} 页没有识别出文字，已保留页图。"
    return Export(result.getvalue(), DOCX_TYPE, name + "-可编辑.docx", note)


def extract_pdf(doc, indexes):
    # Copy the contiguous source span once so links between selected pages
    # survive insertion. Remove surplus pages before serializing the result.
    low, high = min(indexes), max(indexes)
    with fitz.open() as result:
        result.insert_pdf(doc, from_page=low, to_page=high)
        # Retain the AcroForm catalog: select() drops it from form PDFs.
        page_ids = [result.page_xref(i - low) for i in indexes]
        keep = set(page_ids)
        for i in reversed(range(result.page_count)):
            if result.page_xref(i) not in keep:
                result.delete_page(i)
        for destination, xref in enumerate(page_ids):
            if result.page_xref(destination) != xref:
                current = next(i for i in range(destination + 1, result.page_count) if result.page_xref(i) == xref)
                result.move_page(current, destination)
        mapping = {old: new for new, old in enumerate(indexes)}
        records = [boxregistry.BoxRecord(b.id, mapping[b.page], b.rect, b.text, b.width)
                   for b in boxregistry.read_boxes(doc) if b.page in mapping]
        if records:
            boxregistry.write_boxes(result, records)
        return result.tobytes(garbage=4, deflate=True)


def convert(data, filename, payload):
    kind = payload.get("format")
    name = Path(filename).stem
    force_ocr = payload.get("force_ocr") is True
    with open_pdf(data) as doc:
        indexes = page_range(payload.get("range"), doc.page_count)
        if not doc.permissions & fitz.PDF_PERM_COPY:
            raise EditError("这份 PDF 限制内容提取，请使用允许复制的版本。")
        if kind == "word":
            return export_word(data, doc, indexes, force_ocr, name)
        if kind == "pdf":
            return Export(extract_pdf(doc, indexes), "application/pdf", name + "-选页.pdf")
        if kind == "png":
            if len(indexes) != 1:
                raise EditError("PNG 每次导出一页。")
            return Export(render_png(doc[indexes[0]], 3), "image/png", f"{name}-第{indexes[0] + 1}页.png")
        if kind == "text":
            contents = []
            empty = 0
            for index in indexes:
                paragraphs, _ = editable_text(doc[index], force_ocr)
                empty += int(not paragraphs)
                contents.append("\n\n".join(paragraphs))
            if empty == len(indexes):
                raise EditError("所选页面未识别出文字，可导出为页面图片。")
            note = f"其中 {empty} 页未识别出文字。" if empty else ""
            return Export("\n\n\f\n\n".join(contents).encode("utf-8-sig"), "text/plain; charset=utf-8",
                          name + "-正文.txt", "已导出正文。" + note)
        raise EditError("请选择有效的导出格式。")

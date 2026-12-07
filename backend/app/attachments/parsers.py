"""Bounded local extraction. Uploaded content is data, never executable instructions."""
from __future__ import annotations

import csv
import io
import math
import re
import threading
import zipfile
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import PurePosixPath

MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_TOTAL_BYTES = 20 * 1024 * 1024
MAX_FILES = 5
MAX_ROWS = 10000
MAX_COLUMNS = 100
MAX_CELLS = 200000
MAX_TEXT = 45000
MAX_PAGES = 30
MAX_OCR_PAGES = 8
ALLOWED = {".csv", ".tsv", ".xlsx", ".xls", ".pdf", ".docx", ".txt", ".md", ".png", ".jpg", ".jpeg", ".webp"}
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp"}
_ocr_lock = threading.Lock()
_pdf_lock = threading.Lock()
_ocr_engine = None


class AttachmentError(ValueError):
    pass


@dataclass
class Table:
    label: str
    columns: list[str]
    rows: list[list]
    name: str = ""


@dataclass
class Attachment:
    name: str
    size: int
    kind: str
    text: str = ""
    tables: list[Table] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    image: bytes | None = None
    pages: int | None = None

    def metadata(self) -> dict:
        return {"name": self.name, "size": self.size, "kind": self.kind,
                "characters": len(self.text), "pages": self.pages,
                "tables": [{"name": t.name, "label": t.label, "columns": t.columns, "rows": len(t.rows)} for t in self.tables],
                "warnings": self.warnings}


def safe_name(name: str) -> str:
    return PurePosixPath(name.replace("\\", "/")).name[:180] or "未命名文件"


def _decode(data: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-16" if data.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8", "gb18030"):
        try:
            text = data.decode(encoding)
            if "\x00" in text:
                raise AttachmentError("文件包含二进制内容，无法作为文本读取。")
            return text
        except UnicodeError:
            continue
    raise AttachmentError("无法识别文本编码，请另存为 UTF-8 后重试。")


def _cell(value):
    if value is None:
        return None
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, (float, int)):
        return value if math.isfinite(value) else None
    text = str(value).strip()
    if len(text) > 4000:
        raise AttachmentError("表格单元格超过 4000 字，请精简后上传。")
    if not text:
        return None
    # Preserve IDs with leading zeros, dates, currency symbols and percentages as text.
    if re.fullmatch(r"[-+]?(?:0|[1-9]\d*)(?:\.\d+)?", text):
        try:
            number = Decimal(text)
            if len(number.as_tuple().digits) <= 15 and abs(number) < Decimal("1e15"):
                return int(number) if number == number.to_integral() else float(number)
        except InvalidOperation:
            pass
    return text


def _table(label: str, source) -> Table | None:
    iterator = iter(source)
    header = next((list(row) for row in iterator if any(v is not None and str(v).strip() for v in row)), None)
    if header is None:
        return None
    while header and header[-1] is None:
        header.pop()
    if len(header) > MAX_COLUMNS:
        raise AttachmentError(f"每张表最多支持 {MAX_COLUMNS} 列，请先拆分文件。")
    columns, seen = [], set()
    for i, value in enumerate(header):
        base = str(value).strip()[:100] if value is not None and str(value).strip() else f"列{i+1}"
        name, suffix = base, 2
        while name in seen:
            name = f"{base}_{suffix}"
            suffix += 1
        seen.add(name)
        columns.append(name)
    rows = []
    for row in iterator:
        values = list(row)
        if not any(v is not None and str(v).strip() for v in values):
            continue
        if any(v is not None and str(v).strip() for v in values[len(columns):]):
            raise AttachmentError("表格存在超出表头的单元格，请补全表头后重试。")
        if len(rows) >= MAX_ROWS or (len(rows)+1) * len(columns) > MAX_CELLS:
            raise AttachmentError(f"每张表最多 {MAX_ROWS:,} 行、{MAX_CELLS:,} 个单元格，请拆分后上传。")
        rows.append([_cell(v) for v in (values+[None]*len(columns))[:len(columns)]])
    return Table(label=label, columns=columns, rows=rows)


def _check_zip(data: bytes):
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        infos = archive.infolist()
        if len(infos) > 3000 or sum(item.file_size for item in infos) > 40*1024*1024:
            raise AttachmentError("文件解压后过大，请拆分或精简后上传。")
        if any(item.flag_bits & 1 for item in infos):
            raise AttachmentError("不支持加密文件，请解除密码后上传。")


def ocr_image(image) -> tuple[str, list[str]]:
    import numpy as np
    global _ocr_engine
    with _ocr_lock:
        if _ocr_engine is None:
            from rapidocr import RapidOCR
            _ocr_engine = RapidOCR(params={"EngineConfig.onnxruntime.intra_op_num_threads": 2, "EngineConfig.onnxruntime.inter_op_num_threads": 2})
        result = _ocr_engine(np.asarray(image.convert("RGB")))
    if not result:
        return "", []
    lines = list(result.txts or [])
    low = sum(float(score) < .8 for score in (result.scores or []))
    warnings = ["部分文字识别置信度较低，请对照原图核实。"] if low else []
    return "\n".join(lines), warnings


def _image(data: bytes, out: Attachment):
    from PIL import Image, ImageOps, UnidentifiedImageError
    try:
        image = Image.open(io.BytesIO(data))
        if image.format not in {"JPEG", "PNG", "WEBP"}:
            raise AttachmentError("仅支持 PNG、JPG、WEBP 图片。")
        if image.width * image.height > 25000000:
            raise AttachmentError("图片最多支持 2500 万像素，请缩小后上传。")
        image.load()
        image = ImageOps.exif_transpose(image).convert("RGB")
        image.thumbnail((2200, 2200))
        out.text, notices = ocr_image(image)
        out.warnings.extend(notices)
        if not out.text.strip():
            out.warnings.append("未识别到可读文字。")
        buffer = io.BytesIO()
        image.save(buffer, format="JPEG", quality=88)
        out.image = buffer.getvalue()
        out.warnings.append("图片文字经 OCR 提取，可能有识别误差，请核对原图。")
        image.close()
    except (UnidentifiedImageError, Image.DecompressionBombError) as exc:
        raise AttachmentError("图片损坏或像素过大，无法识别。") from exc


def _pdf(data: bytes, out: Attachment):
    import pypdfium2 as pdfium
    document = pdfium.PdfDocument(data)
    try:
        out.pages = len(document)
        if out.pages > MAX_PAGES:
            out.warnings.append(f"共 {out.pages} 页，仅读取前 {MAX_PAGES} 页。")
        parts, scanned, used = [], 0, 0
        for index in range(min(len(document), MAX_PAGES)):
            page = document[index]
            try:
                textpage = page.get_textpage()
                try:
                    text = textpage.get_text_range()
                finally:
                    textpage.close()
                if len(text.strip()) < 12:
                    if scanned >= MAX_OCR_PAGES:
                        out.warnings.append(f"第 {index+1} 页为扫描页，超过 {MAX_OCR_PAGES} 页 OCR 额度，未读取。")
                        continue
                    scanned += 1
                    width, height = page.get_size()
                    bitmap = page.render(scale=min(2, 2200/max(width, height)))
                    try:
                        image = bitmap.to_pil()
                        text, notices = ocr_image(image)
                        out.warnings.extend(notices)
                        image.close()
                    finally:
                        bitmap.close()
                if text.strip():
                    fragment = f"[第 {index+1} 页]\n{text}"
                    parts.append(fragment[:MAX_TEXT-used])
                    used += len(fragment)
                if used >= MAX_TEXT:
                    out.warnings.append(f"正文超过 {MAX_TEXT:,} 字，后续内容未读取。")
                    break
            finally:
                page.close()
        out.text = "\n\n".join(parts)
        if scanned:
            out.warnings.append("扫描页已通过 OCR 提取，数字与版式请对照原文件核实。")
    finally:
        document.close()


def parse_attachment(name: str, data: bytes) -> Attachment:
    name = safe_name(name)
    ext = PurePosixPath(name.lower()).suffix
    if ext not in ALLOWED:
        raise AttachmentError(f"{name}：不支持此类型。Word 请另存为 .docx，图片请使用 PNG/JPG/WEBP。")
    if not data or len(data) > MAX_FILE_BYTES:
        raise AttachmentError(f"{name}：文件不能为空，单个文件最多 10 MB。")
    kind = "image" if ext in IMAGE_EXTENSIONS else "table" if ext in {".csv", ".tsv", ".xlsx", ".xls"} else "document"
    out = Attachment(name=name, size=len(data), kind=kind)
    try:
        if ext in {".csv", ".tsv"}:
            text = _decode(data)
            csv.field_size_limit(100000)
            dialect = "excel-tab" if ext == ".tsv" else "excel"
            try:
                dialect = csv.Sniffer().sniff(text[:8192], delimiters=",;\t")
            except csv.Error:
                pass
            table = _table(name, csv.reader(io.StringIO(text), dialect=dialect))
            if table:
                out.tables.append(table)
        elif ext == ".xlsx":
            from openpyxl import load_workbook
            _check_zip(data)
            workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
            try:
                if len(workbook.worksheets) > 10:
                    raise AttachmentError("Excel 最多支持 10 个工作表，请拆分后上传。")
                for sheet in workbook.worksheets:
                    if (sheet.max_row or 0) > MAX_ROWS+100 or (sheet.max_column or 0) > MAX_COLUMNS:
                        raise AttachmentError("Excel 工作表范围过大，请清除多余空行、空列后重试。")
                    table = _table(sheet.title, sheet.iter_rows(values_only=True))
                    if table:
                        out.tables.append(table)
                out.warnings.append("Excel 公式使用文件中保存的计算结果；若公式值为空，请先用 Excel 重算并保存。")
            finally:
                workbook.close()
        elif ext == ".xls":
            import xlrd
            workbook = xlrd.open_workbook(file_contents=data, on_demand=True)
            try:
                if workbook.nsheets > 10:
                    raise AttachmentError("Excel 最多支持 10 个工作表。")
                for sheet in workbook.sheets():
                    def values():
                        for r in range(sheet.nrows):
                            yield [xlrd.xldate.xldate_as_datetime(c.value, workbook.datemode).isoformat() if c.ctype == xlrd.XL_CELL_DATE else c.value for c in sheet.row(r)]
                    table = _table(sheet.name, values())
                    if table:
                        out.tables.append(table)
            finally:
                workbook.release_resources()
        elif ext == ".docx":
            from docx import Document
            _check_zip(data)
            document = Document(io.BytesIO(data))
            # iter_inner_content preserves the order of paragraphs and tables.
            parts, used = [], 0
            for block in document.iter_inner_content():
                text = block.text if hasattr(block, "text") else "\n".join(" | ".join(cell.text for cell in row.cells) for row in block.rows)
                parts.append(text[:MAX_TEXT-used])
                used += len(text)
                if used >= MAX_TEXT:
                    out.warnings.append(f"正文超过 {MAX_TEXT:,} 字，后续内容未读取。")
                    break
            out.text = "\n".join(parts)
            out.warnings.append("已读取正文与表格；页眉、页脚、批注和嵌入图片未读取。")
        elif ext == ".pdf":
            with _pdf_lock:
                _pdf(data, out)
        elif ext in IMAGE_EXTENSIONS:
            _image(data, out)
        else:
            text = _decode(data)
            out.text = text[:MAX_TEXT]
            if len(text) > MAX_TEXT:
                out.warnings.append(f"正文超过 {MAX_TEXT:,} 字，后续内容未读取。")
        if not out.text.strip() and not out.tables and not out.image:
            raise AttachmentError("未提取到可读取的正文或表格，请检查文件内容。")
        if sum(len(t.rows)*len(t.columns) for t in out.tables) > MAX_CELLS:
            raise AttachmentError(f"单个文件最多支持 {MAX_CELLS:,} 个数据单元格，请拆分后上传。")
        return out
    except AttachmentError:
        raise
    except Exception as exc:
        raise AttachmentError(f"{name}：文件解析失败，请确认文件完整、未加密，且扩展名与内容一致。") from exc

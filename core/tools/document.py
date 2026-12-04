"""Documents: read and edit PDF, Word, Excel, PowerPoint and OpenDocument files.

Reading goes through MarkItDown (with small built-in fallbacks). Editing uses the
native OOXML libraries so formatting survives where the library supports it; a
backup is made before every write. Legacy binary Office files (.doc/.xls/.ppt)
are intentionally not supported.
"""
from __future__ import annotations

import json
import os
import pathlib
import re
import uuid
from typing import Any, Callable

from . import A, B, I, S, Tool, ToolError, get_bool, get_int, get_str, need

DOC_SUFFIXES = {".pdf", ".docx", ".xlsx", ".xlsm", ".pptx", ".odt", ".ods", ".odp", ".epub", ".html", ".htm",
                ".msg", ".ipynb"}
EDIT_SUFFIXES = {".docx", ".xlsx", ".xlsm", ".pptx", ".odt", ".ods", ".odp", ".pdf"}
# These must never be overwritten by files.write: plain text would destroy the container.
BINARY_DOCS = {".docx", ".xlsx", ".xlsm", ".pptx", ".odt", ".ods", ".odp", ".pdf", ".epub", ".msg",
               ".doc", ".xls", ".ppt"}
LIMIT = 12000
_cache: dict[tuple[str, float], str] = {}


def chunk(text: str, start: int = 0, limit: int = LIMIT, header: str = "") -> str:
    start = max(0, int(start or 0))
    part = text[start:start + limit]
    rest = len(text) - start - len(part)
    out = (header + "\n" if header else "") + part
    if rest > 0:
        out += f"\n…[ещё {rest} символов — продолжите с start={start + len(part)}]"
    return out


def _markitdown(path: pathlib.Path) -> str:
    from markitdown import MarkItDown  # type: ignore

    try:
        converter = MarkItDown(enable_plugins=False)
    except TypeError:
        converter = MarkItDown()
    result = converter.convert(str(path))
    return getattr(result, "markdown", None) or getattr(result, "text_content", "") or ""


def _fallback(path: pathlib.Path) -> str:
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        from pypdf import PdfReader  # type: ignore

        return "\n\n".join((page.extract_text() or "") for page in PdfReader(str(path)).pages)
    if suffix == ".docx":
        import docx  # type: ignore

        return "\n".join(p.text for p in docx.Document(str(path)).paragraphs)
    if suffix in (".html", ".htm"):
        raw = path.read_text(encoding="utf-8", errors="replace")
        raw = re.sub(r"(?is)<(script|style).*?</\1>", " ", raw)
        return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", raw))
    if suffix in (".xlsx", ".xlsm"):
        from openpyxl import load_workbook  # type: ignore

        book = load_workbook(str(path), read_only=True, data_only=True)
        lines = []
        for sheet in book.worksheets:
            lines.append(f"## {sheet.title}")
            for row in sheet.iter_rows(values_only=True):
                values = ["" if value is None else str(value) for value in row]
                if any(values):
                    lines.append(" | ".join(values))
        return "\n".join(lines)
    if suffix == ".pptx":
        from pptx import Presentation  # type: ignore

        prs = Presentation(str(path))
        lines = []
        for number, slide in enumerate(prs.slides, 1):
            lines.append(f"## Слайд {number}")
            for shape in slide.shapes:
                if getattr(shape, "has_text_frame", False) and shape.text.strip():
                    lines.append(shape.text)
        return "\n".join(lines)
    if suffix in (".odt", ".ods", ".odp"):
        from odf.opendocument import load  # type: ignore
        from odf.teletype import extractText  # type: ignore

        doc = load(str(path))
        root = getattr(doc, "text", None) or getattr(doc, "spreadsheet", None) or getattr(doc, "presentation", None)
        return extractText(root) if root is not None else ""
    raise ToolError("для этого формата нужен пакет markitdown (установите зависимости через Setup.ps1)")


def convert(path: pathlib.Path) -> str:
    path = pathlib.Path(path)
    if not path.exists():
        raise ToolError(f"файл не найден: {path}")
    key = (str(path), path.stat().st_mtime)
    if key in _cache:
        return _cache[key]
    try:
        text = _markitdown(path)
    except ImportError:
        text = _fallback(path)
    except Exception as exc:  # noqa: BLE001 - try the small fallbacks before giving up
        try:
            text = _fallback(path)
        except Exception:  # noqa: BLE001
            raise ToolError(f"не удалось прочитать документ: {exc}") from exc
    text = (text or "").strip() or "(в документе нет текста — возможно, это скан; откройте его и используйте OCR)"
    if len(_cache) >= 12:
        _cache.pop(next(iter(_cache)))
    _cache[key] = text
    return text


# ------------------------------------------------------------------ shared helpers

def _files():
    from .files import backup, is_protected, is_secret, resolve

    return resolve, is_secret, is_protected, backup


def _target(raw: str, write: bool = False) -> pathlib.Path:
    resolve, is_secret, is_protected, _backup = _files()
    path = resolve(raw)
    if is_secret(path):
        raise ToolError("это файл с паролями/ключами — доступ запрещён")
    if write and is_protected(path):
        raise ToolError("сюда писать нельзя: системный файл или файл IDOS")
    if path.suffix.lower() not in DOC_SUFFIXES:
        raise ToolError(f"формат {path.suffix or 'без расширения'} не поддержан; "
                        "поддерживаются PDF, DOCX, XLSX, PPTX, ODT/ODS/ODP, HTML, EPUB, MSG, IPYNB")
    return path


def _prepare(path: pathlib.Path, overwrite: bool) -> str:
    """Create parent, back up an existing file; return a note for the result."""
    _resolve, is_secret, is_protected, backup = _files()
    if path.exists() and not overwrite:
        raise ToolError(f"файл уже существует: {path} (добавьте overwrite=true)")
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and path.stat().st_size:
        saved = backup(path)
        return f"прежняя версия: {saved}"
    return ""


def _atomic(path: pathlib.Path, writer: Callable[[pathlib.Path], None]) -> None:
    temp = path.with_name(f".{path.stem}.{uuid.uuid4().hex[:8]}{path.suffix}")
    try:
        writer(temp)
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def _value(text: str) -> Any:
    low = text.strip().lower()
    if low in ("true", "да"):
        return True
    if low in ("false", "нет"):
        return False
    try:
        return int(text)
    except ValueError:
        try:
            return float(text)
        except ValueError:
            return text


def _rows(raw: str) -> list[list[Any]]:
    """Rows from JSON [[...]] or from newline/semicolon separated text."""
    raw = (raw or "").strip()
    if not raw:
        return []
    try:
        data = json.loads(raw)
        if isinstance(data, list):
            return [row if isinstance(row, list) else [row] for row in data]
    except ValueError:
        pass
    return [[cell.strip() for cell in line.split(";")] for line in raw.splitlines() if line.strip()]


def _replace_paragraph(paragraph: Any, old: str, new: str, all_: bool) -> int:
    count = 0
    for run in paragraph.runs:
        if old in run.text:
            n = run.text.count(old) if all_ else 1
            run.text = run.text.replace(old, new) if all_ else run.text.replace(old, new, 1)
            count += n
            if not all_ and count:
                return count
    if count:
        return count
    # The needle may span runs: fall back to plain paragraph text (formatting of
    # that paragraph is lost, but the user explicitly asked to replace it).
    if old in paragraph.text:
        count = paragraph.text.count(old) if all_ else 1
        paragraph.text = paragraph.text.replace(old, new) if all_ else paragraph.text.replace(old, new, 1)
    return count


def _docx_paragraphs(doc: Any):
    for paragraph in doc.paragraphs:
        yield paragraph
    for table in doc.tables:
        for row in table.rows:
            for cell in row.cells:
                for paragraph in cell.paragraphs:
                    yield paragraph
    for section in doc.sections:
        for part in (section.header, section.footer):
            try:
                for paragraph in part.paragraphs:
                    yield paragraph
            except Exception:  # noqa: BLE001
                pass


def _pptx_shapes(shapes: Any):
    for shape in shapes:
        yield shape
        if getattr(shape, "shape_type", None) == 6 and hasattr(shape, "shapes"):
            yield from _pptx_shapes(shape.shapes)


def _replace_text_frame(frame: Any, old: str, new: str, all_: bool) -> int:
    count = 0
    for paragraph in frame.paragraphs:
        for run in paragraph.runs:
            if old in run.text:
                n = run.text.count(old) if all_ else 1
                run.text = run.text.replace(old, new) if all_ else run.text.replace(old, new, 1)
                count += n
                if not all_ and count:
                    return count
    if not count and old in frame.text:
        frame.text = frame.text.replace(old, new) if all_ else frame.text.replace(old, new, 1)
        count = frame.text.count(new) if False else 1
    return count


def _odf_replace(node: Any, old: str, new: str, all_: bool) -> int:
    count = 0
    for child in list(getattr(node, "childNodes", [])):
        if getattr(child, "nodeType", None) == 3 and hasattr(child, "data"):
            if old in child.data:
                n = child.data.count(old) if all_ else 1
                child.data = child.data.replace(old, new) if all_ else child.data.replace(old, new, 1)
                count += n
                if not all_ and count:
                    return count
        else:
            count += _odf_replace(child, old, new, all_)
            if not all_ and count:
                return count
    return count


# ------------------------------------------------------------------ DOCX

def _docx_replace(path: pathlib.Path, old: str, new: str, all_: bool, overwrite: bool) -> str:
    import docx  # type: ignore

    doc = docx.Document(str(path))
    total = sum(_replace_paragraph(p, old, new, all_) for p in _docx_paragraphs(doc))
    if not total:
        raise ToolError(f"текст не найден: {old!r}")
    note = _prepare(path, overwrite=True)
    _atomic(path, lambda tmp: doc.save(str(tmp)))
    return f"заменено вхождений: {total}\n{note}"


def _docx_append(path: pathlib.Path, text: str, style: str, overwrite: bool) -> str:
    import docx  # type: ignore

    doc = docx.Document(str(path))
    for line in (text or "").splitlines() or [""]:
        doc.add_paragraph(line, style=style or None)
    note = _prepare(path, overwrite=True)
    _atomic(path, lambda tmp: doc.save(str(tmp)))
    return f"добавлено абзацев: {len((text or '').splitlines()) or 1}\n{note}"


def _docx_create(path: pathlib.Path, text: str, title: str, overwrite: bool) -> str:
    import docx  # type: ignore

    doc = docx.Document()
    if title:
        doc.add_heading(title, level=1)
    for line in (text or "").splitlines():
        doc.add_paragraph(line)
    note = _prepare(path, overwrite)
    _atomic(path, lambda tmp: doc.save(str(tmp)))
    return f"создан DOCX: {path}\n{note}"


# ------------------------------------------------------------------ XLSX

def _xlsx_replace(path: pathlib.Path, old: str, new: str, all_: bool, overwrite: bool) -> str:
    from openpyxl import load_workbook  # type: ignore

    book = load_workbook(str(path), keep_vba=path.suffix.lower() == ".xlsm")
    total = 0
    for sheet in book.worksheets:
        for row in sheet.iter_rows():
            for cell in row:
                if isinstance(cell.value, str) and old in cell.value:
                    count = cell.value.count(old) if all_ else 1
                    cell.value = cell.value.replace(old, new) if all_ else cell.value.replace(old, new, 1)
                    total += count
                    if not all_ and total:
                        break
            if not all_ and total:
                break
        if not all_ and total:
            break
    if not total:
        raise ToolError(f"текст не найден: {old!r}")
    note = _prepare(path, overwrite=True)
    _atomic(path, lambda tmp: book.save(str(tmp)))
    return f"заменено ячеек: {total}\n{note}"


def _xlsx_set_cell(path: pathlib.Path, sheet_name: str, cell_ref: str, value: str, overwrite: bool) -> str:
    from openpyxl import load_workbook  # type: ignore

    book = load_workbook(str(path), keep_vba=path.suffix.lower() == ".xlsm")
    sheet = book[sheet_name] if sheet_name else book.active
    sheet[cell_ref] = value if str(value).startswith("=") else _value(value)
    note = _prepare(path, overwrite=True)
    _atomic(path, lambda tmp: book.save(str(tmp)))
    return f"записано: {sheet.title}!{cell_ref}\n{note}"


def _xlsx_add_row(path: pathlib.Path, sheet_name: str, values: str, overwrite: bool) -> str:
    from openpyxl import load_workbook  # type: ignore

    book = load_workbook(str(path), keep_vba=path.suffix.lower() == ".xlsm")
    sheet = book[sheet_name] if sheet_name else book.active
    rows = _rows(values)
    if not rows:
        raise ToolError("нужны значения строки: values=[[...]] или строки через ;")
    for row in rows:
        sheet.append(row)
    note = _prepare(path, overwrite=True)
    _atomic(path, lambda tmp: book.save(str(tmp)))
    return f"добавлено строк: {len(rows)}\n{note}"


def _xlsx_create(path: pathlib.Path, text: str, title: str, overwrite: bool) -> str:
    from openpyxl import Workbook  # type: ignore

    book = Workbook()
    sheet = book.active
    sheet.title = (title or "Лист1")[:31] or "Лист1"
    for row in _rows(text):
        sheet.append(row)
    note = _prepare(path, overwrite)
    _atomic(path, lambda tmp: book.save(str(tmp)))
    return f"создан XLSX: {path}\n{note}"


# ------------------------------------------------------------------ PPTX

def _pptx_replace(path: pathlib.Path, old: str, new: str, all_: bool, overwrite: bool) -> str:
    from pptx import Presentation  # type: ignore

    prs = Presentation(str(path))
    total = 0
    for slide in prs.slides:
        for shape in _pptx_shapes(slide.shapes):
            if getattr(shape, "has_text_frame", False):
                total += _replace_text_frame(shape.text_frame, old, new, all_)
                if not all_ and total:
                    break
            if getattr(shape, "has_table", False):
                for row in shape.table.rows:
                    for cell in row.cells:
                        total += _replace_text_frame(cell.text_frame, old, new, all_)
                        if not all_ and total:
                            break
                    if not all_ and total:
                        break
            if not all_ and total:
                break
        if not all_ and total:
            break
    if not total:
        raise ToolError(f"текст не найден: {old!r}")
    note = _prepare(path, overwrite=True)
    _atomic(path, lambda tmp: prs.save(str(tmp)))
    return f"заменено вхождений: {total}\n{note}"


def _pptx_add_slide(path: pathlib.Path, title: str, text: str, overwrite: bool) -> str:
    from pptx import Presentation  # type: ignore

    prs = Presentation(str(path))
    slide = prs.slides.add_slide(prs.slide_layouts[1])
    slide.shapes.title.text = title or ("Слайд " + str(len(prs.slides)))
    body = slide.placeholders[1].text_frame
    body.clear()
    for i, line in enumerate((text or "").splitlines()):
        paragraph = body.paragraphs[0] if i == 0 else body.add_paragraph()
        paragraph.text = line
    note = _prepare(path, overwrite=True)
    _atomic(path, lambda tmp: prs.save(str(tmp)))
    return f"добавлен слайд: {title or len(prs.slides)}\n{note}"


def _pptx_create(path: pathlib.Path, text: str, title: str, overwrite: bool) -> str:
    from pptx import Presentation  # type: ignore

    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[1])
    slide.shapes.title.text = title or "Презентация"
    body = slide.placeholders[1].text_frame
    body.clear()
    for i, line in enumerate((text or "").splitlines() or [""]):
        paragraph = body.paragraphs[0] if i == 0 else body.add_paragraph()
        paragraph.text = line
    note = _prepare(path, overwrite)
    _atomic(path, lambda tmp: prs.save(str(tmp)))
    return f"создан PPTX: {path}\n{note}"


# ------------------------------------------------------------------ ODF

def _odf_load(path: pathlib.Path):
    from odf.opendocument import load  # type: ignore

    return load(str(path))


def _odf_replace_file(path: pathlib.Path, old: str, new: str, all_: bool, overwrite: bool) -> str:
    doc = _odf_load(path)
    root = getattr(doc, "spreadsheet", None) or getattr(doc, "presentation", None) or doc.text
    total = _odf_replace(root, old, new, all_)
    if not total:
        raise ToolError(f"текст не найден: {old!r}")
    note = _prepare(path, overwrite=True)
    _atomic(path, lambda tmp: doc.save(str(tmp)))
    return f"заменено вхождений: {total}\n{note}"


def _odf_append(path: pathlib.Path, text: str, overwrite: bool) -> str:
    from odf.text import P  # type: ignore

    doc = _odf_load(path)
    for line in (text or "").splitlines() or [""]:
        doc.text.addElement(P(text=line))
    note = _prepare(path, overwrite=True)
    _atomic(path, lambda tmp: doc.save(str(tmp)))
    return f"добавлено абзацев: {len((text or '').splitlines()) or 1}\n{note}"


def _odt_create(path: pathlib.Path, text: str, title: str, overwrite: bool) -> str:
    from odf.opendocument import OpenDocumentText  # type: ignore
    from odf.text import H, P  # type: ignore

    doc = OpenDocumentText()
    if title:
        doc.text.addElement(H(outlinelevel=1, text=title))
    for line in (text or "").splitlines():
        doc.text.addElement(P(text=line))
    note = _prepare(path, overwrite)
    _atomic(path, lambda tmp: doc.save(str(tmp)))
    return f"создан ODT: {path}\n{note}"


def _ods_create(path: pathlib.Path, text: str, title: str, overwrite: bool) -> str:
    from odf.opendocument import OpenDocumentSpreadsheet  # type: ignore
    from odf.table import Table, TableCell, TableRow  # type: ignore
    from odf.text import P  # type: ignore

    doc = OpenDocumentSpreadsheet()
    table = Table(name=title or "Лист1")
    for values in _rows(text):
        row = TableRow()
        for value in values:
            cell = TableCell(valuetype="string")
            cell.addElement(P(text=str(value)))
            row.addElement(cell)
        table.addElement(row)
    doc.spreadsheet.addElement(table)
    note = _prepare(path, overwrite)
    _atomic(path, lambda tmp: doc.save(str(tmp)))
    return f"создан ODS: {path}\n{note}"


# ------------------------------------------------------------------ PDF

def _pdf_merge(paths: list[str], out: pathlib.Path, overwrite: bool) -> str:
    from pypdf import PdfWriter  # type: ignore

    writer = PdfWriter()
    for item in paths:
        source = _target(item)
        writer.append(str(source))
    note = _prepare(out, overwrite)
    _atomic(out, lambda tmp: writer.write(str(tmp)))
    return f"объединено файлов: {len(paths)} → {out}\n{note}"


def _pdf_meta(path: pathlib.Path, title: str, author: str, overwrite: bool) -> str:
    from pypdf import PdfReader, PdfWriter  # type: ignore

    reader = PdfReader(str(path))
    writer = PdfWriter()
    for page in reader.pages:
        writer.add_page(page)
    meta = dict(reader.metadata or {})
    if title:
        meta["/Title"] = title
    if author:
        meta["/Author"] = author
    writer.add_metadata(meta)
    note = _prepare(path, overwrite=True)
    _atomic(path, lambda tmp: writer.write(str(tmp)))
    return f"метаданные обновлены: {path}\n{note}"


def _pdf_to_docx(path: pathlib.Path, out: pathlib.Path, overwrite: bool) -> str:
    note = _prepare(out, overwrite)
    try:
        from pdf2docx import Converter  # type: ignore

        def convert(tmp: pathlib.Path) -> None:
            converter = Converter(str(path))
            try:
                converter.convert(str(tmp), start=0, end=None)
            finally:
                converter.close()

        _atomic(out, convert)
        return f"PDF → DOCX: {out}\n{note}"
    except Exception as exc:  # noqa: BLE001 - text fallback is better than no conversion
        # Keep working without the heavy pdf2docx stack: preserve text, not layout.
        from pypdf import PdfReader  # type: ignore
        import docx  # type: ignore

        document = docx.Document()
        for page in PdfReader(str(path)).pages:
            for line in (page.extract_text() or "").splitlines():
                document.add_paragraph(line)
        _atomic(out, lambda tmp: document.save(str(tmp)))
        return f"PDF → DOCX (текстовый режим, без вёрстки): {out}\n{note}\nпричина: {exc}"


def _docx_to_pdf(path: pathlib.Path, out: pathlib.Path, overwrite: bool) -> str:
    from reportlab.lib.pagesizes import A4  # type: ignore
    from reportlab.lib.styles import getSampleStyleSheet  # type: ignore
    from reportlab.lib.units import mm  # type: ignore
    from reportlab.pdfbase import pdfmetrics  # type: ignore
    from reportlab.pdfbase.ttfonts import TTFont  # type: ignore
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer  # type: ignore
    from xml.sax.saxutils import escape  # type: ignore
    import docx  # type: ignore

    note = _prepare(out, overwrite)
    source = docx.Document(str(path))
    styles = getSampleStyleSheet()
    # Helvetica в reportlab не содержит кириллицы: подключаем системный TTF.
    font_name = "Helvetica"
    for candidate in (r"C:\Windows\Fonts\arial.ttf", r"C:\Windows\Fonts\segoeui.ttf",
                      "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"):
        if os.path.isfile(candidate):
            try:
                pdfmetrics.registerFont(TTFont("AgentSans", candidate))
                font_name = "AgentSans"
                break
            except Exception:  # noqa: BLE001
                continue
    for style_name in ("BodyText", "Heading2"):
        styles[style_name].fontName = font_name

    def build(tmp: pathlib.Path) -> None:
        doc = SimpleDocTemplate(str(tmp), pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm,
                                topMargin=16 * mm, bottomMargin=16 * mm, title=path.stem)
        story = []
        for paragraph in source.paragraphs:
            text = paragraph.text.strip()
            if not text:
                story.append(Spacer(1, 4))
                continue
            style = styles["Heading2"] if paragraph.style and paragraph.style.name.startswith("Heading") else styles["BodyText"]
            story.append(Paragraph(escape(text), style))
        for table in source.tables:
            for row in table.rows:
                text = " | ".join(cell.text.strip() for cell in row.cells)
                if text.strip(" |"):
                    story.append(Paragraph(escape(text), styles["BodyText"]))
        doc.build(story)

    _atomic(out, build)
    return f"DOCX → PDF (текст/таблицы, без сложной вёрстки): {out}\n{note}"


# ------------------------------------------------------------------ dispatch

def _resolve_out(raw: str, source: pathlib.Path) -> pathlib.Path:
    if raw:
        return _target(raw, write=True)
    return source.with_suffix(".docx" if source.suffix.lower() == ".pdf" else ".pdf")


def run_sync(action: str, args: dict) -> str:
    if action in ("", "read"):
        path = _target(need(args, "path"))
        return chunk(convert(path), get_int(args, "start", 0) or 0, LIMIT, header=f"{path.name}:")
    path = _target(need(args, "path"), write=True)
    overwrite = get_bool(args, "overwrite")
    if action == "replace":
        old, new = get_str(args, "old"), get_str(args, "new")
        if not old:
            raise ToolError("нужен old — что заменить")
        all_ = not get_bool(args, "first")
        suffix = path.suffix.lower()
        if suffix == ".docx":
            return _docx_replace(path, old, new, all_, overwrite)
        if suffix in (".xlsx", ".xlsm"):
            return _xlsx_replace(path, old, new, all_, overwrite)
        if suffix == ".pptx":
            return _pptx_replace(path, old, new, all_, overwrite)
        if suffix in (".odt", ".ods", ".odp"):
            return _odf_replace_file(path, old, new, all_, overwrite)
        if suffix == ".pdf":
            raise ToolError("PDF нельзя править как текст — сначала convert to=docx, отредактируйте DOCX, "
                            "затем convert to=pdf")
    if action == "append":
        text = get_str(args, "text")
        if path.suffix.lower() == ".docx":
            return _docx_append(path, text, get_str(args, "style"), overwrite)
        if path.suffix.lower() == ".pptx":
            return _pptx_add_slide(path, "", text, overwrite)
        if path.suffix.lower() == ".odt":
            return _odf_append(path, text, overwrite)
        raise ToolError("append поддержан для DOCX, PPTX и ODT")
    if action == "create":
        text, title = get_str(args, "text"), get_str(args, "title")
        suffix = path.suffix.lower()
        if suffix == ".docx":
            return _docx_create(path, text, title, overwrite)
        if suffix in (".xlsx", ".xlsm"):
            return _xlsx_create(path, text, title, overwrite)
        if suffix == ".pptx":
            return _pptx_create(path, text, title, overwrite)
        if suffix == ".odt":
            return _odt_create(path, text, title, overwrite)
        if suffix == ".ods":
            return _ods_create(path, text, title, overwrite)
        raise ToolError("create поддержан для DOCX, XLSX, PPTX, ODT и ODS")
    if action == "set_cell":
        if path.suffix.lower() not in (".xlsx", ".xlsm"):
            raise ToolError("set_cell поддержан для XLSX/XLSM")
        cell = get_str(args, "cell").strip()
        if not cell:
            raise ToolError("нужна ячейка, например A1")
        return _xlsx_set_cell(path, get_str(args, "sheet"), cell, get_str(args, "value"), overwrite)
    if action == "add_row":
        if path.suffix.lower() not in (".xlsx", ".xlsm"):
            raise ToolError("add_row поддержан для XLSX/XLSM")
        return _xlsx_add_row(path, get_str(args, "sheet"), get_str(args, "values"), overwrite)
    if action == "add_slide":
        if path.suffix.lower() != ".pptx":
            raise ToolError("add_slide поддержан для PPTX")
        return _pptx_add_slide(path, get_str(args, "title"), get_str(args, "text"), overwrite)
    if action == "merge_pdf":
        raw = get_str(args, "paths")
        try:
            paths = json.loads(raw) if raw.strip().startswith("[") else [p.strip() for p in raw.split(";") if p.strip()]
        except ValueError:
            paths = [p.strip() for p in raw.split(";") if p.strip()]
        if not paths:
            raise ToolError("нужны paths — список PDF")
        out = _target(get_str(args, "out"), write=True) if get_str(args, "out") else path
        if out.suffix.lower() != ".pdf":
            raise ToolError("out должен быть .pdf")
        return _pdf_merge(paths, out, overwrite)
    if action == "metadata":
        if path.suffix.lower() != ".pdf":
            raise ToolError("metadata поддержан для PDF; для DOCX/PPTX/XLSX правьте свойства в приложении")
        return _pdf_meta(path, get_str(args, "title"), get_str(args, "author"), overwrite)
    if action == "convert":
        target = get_str(args, "to").lower().lstrip(".")
        out = _resolve_out(get_str(args, "out"), path)
        if path.suffix.lower() == ".pdf" and target == "docx":
            return _pdf_to_docx(path, out, overwrite)
        if path.suffix.lower() == ".docx" and target == "pdf":
            return _docx_to_pdf(path, out, overwrite)
        raise ToolError("convert: поддерживается PDF → DOCX и DOCX → PDF")
    raise ToolError(f"неизвестное действие document: {action}")


async def handler(action: str, args: dict, ctx: Any) -> str:
    import asyncio

    return await asyncio.to_thread(run_sync, action, args)


def register(reg: Any, app: Any) -> None:
    reg.add(Tool(
        "document",
        "Документы: читать и редактировать DOCX/XLSX/PPTX/ODT/ODS/ODP, PDF (merge/metadata/конвертация). "
        "Перед изменением делается backup. Для PDF: convert to=docx → правка DOCX → convert to=pdf.",
        {"read": A("Читаю документ {path}", "read"), "replace": A("Меняю текст в {path}"),
         "append": A("Дополняю {path}"), "create": A("Создаю {path}"),
         "set_cell": A("Пишу {cell} в {path}"), "add_row": A("Добавляю строку в {path}"),
         "add_slide": A("Добавляю слайд в {path}"),
         "convert": A("Конвертирую {path} в {to}"),
         "merge_pdf": A("Объединяю PDF"), "metadata": A("Меняю свойства PDF")},
        {"path": S("путь к документу"), "start": I("с какого символа читать"),
         "old": S("что заменить"), "new": S("на что заменить"), "first": B("заменить только первое вхождение"),
         "text": S("текст для create/append"), "title": S("заголовок/имя листа"), "style": S("стиль абзаца DOCX"),
         "sheet": S("лист XLSX"), "cell": S("ячейка, напр. A1"), "value": S("значение ячейки"),
         "values": S("строки: [[...]] или строки через ;"), "to": S("docx или pdf"), "out": S("куда сохранить"),
         "paths": S("список PDF через ; или JSON-массив"), "overwrite": B("заменить существующий файл")},
        handler, timeout=240, default_action="read"))

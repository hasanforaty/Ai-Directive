from pathlib import Path

from app import main


def test_text_from_docx_attachment(tmp_path: Path):
    from docx import Document

    path = tmp_path / "note.docx"
    doc = Document()
    doc.add_paragraph("DOCX_ATTACHMENT_VALUE: silver pine")
    doc.save(path)

    text = main._text_from_attachment({
        "path": str(path),
        "type": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    })
    assert text is not None
    assert "DOCX_ATTACHMENT_VALUE: silver pine" in text


def test_text_from_xlsx_attachment(tmp_path: Path):
    from openpyxl import Workbook

    path = tmp_path / "sheet.xlsx"
    wb = Workbook()
    ws = wb.active
    ws.title = "Values"
    ws.append(["key", "value"])
    ws.append(["XLSX_ATTACHMENT_VALUE", "amber river"])
    wb.save(path)

    text = main._text_from_attachment({
        "path": str(path),
        "type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    })
    assert text is not None
    assert "XLSX_ATTACHMENT_VALUE\tamber river" in text

from pathlib import Path
import json

from fastapi.testclient import TestClient

from app import config, db, main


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


def test_attachment_content_endpoint_serves_confined_file(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(config, "CHAT_ATTACHMENTS_DIR", tmp_path)
    aid = "abc123"
    stored = tmp_path / f"{aid}.txt"
    stored.write_text("served attachment")
    (tmp_path / f"{aid}.json").write_text(json.dumps({
        "id": aid,
        "name": "served.txt",
        "size": stored.stat().st_size,
        "type": "text/plain",
        "kind": "file",
        "path": str(stored),
    }))

    res = TestClient(main.app).get(f"/api/chat/attachments/{aid}/content")
    assert res.status_code == 200
    assert res.text == "served attachment"
    assert res.headers["content-type"].startswith("text/plain")


def test_hydrate_image_attachment_gets_reload_url():
    msg = db._hydrate_message({
        "role": "user",
        "content": "look",
        "meta": json.dumps({
            "attachments": [{
                "id": "img1",
                "name": "chart.png",
                "size": 10,
                "type": "image/png",
                "kind": "image",
            }],
        }),
    })
    assert msg["attachments"][0]["url"] == "/api/chat/attachments/img1/content"

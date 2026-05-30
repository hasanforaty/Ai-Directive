"""Mechanical check that docs/API.md lists every concrete FastAPI API route."""

import re
from pathlib import Path

from app.main import app


def _api_routes() -> set[tuple[str, str]]:
    routes: set[tuple[str, str]] = set()
    for route in app.routes:
        path = getattr(route, "path", "")
        if not (path.startswith("/api") or path.startswith("/v1")):
            continue
        for method in getattr(route, "methods", set()) - {"HEAD", "OPTIONS"}:
            routes.add((method, path))
    return routes


def _documented_routes() -> set[tuple[str, str]]:
    doc = Path(__file__).resolve().parents[2] / "docs" / "API.md"
    rows: set[tuple[str, str]] = set()
    row_re = re.compile(r"^\|\s*([A-Z]+)\s*\|\s*`([^`?]+)")
    for line in doc.read_text().splitlines():
        match = row_re.match(line)
        if match:
            rows.add((match.group(1), match.group(2)))
    return rows


def test_api_docs_list_every_route_exactly():
    actual = _api_routes()
    documented = _documented_routes()
    assert actual - documented == set()

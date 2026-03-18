"""Web tools — SSRF guard, search parsing, text extraction, registration."""

import pytest

from app import config, tools, web


def _resolve_to(monkeypatch, ip: str):
    """Force DNS resolution to a fixed IP (hermetic — no real network)."""
    monkeypatch.setattr(web.socket, "getaddrinfo",
                        lambda *a, **k: [(2, 1, 6, "", (ip, 0))])


# --- SSRF guard --------------------------------------------------------------

def test_rejects_non_http_scheme():
    with pytest.raises(web.WebError):
        web._assert_public("ftp://example.com/x")
    with pytest.raises(web.WebError):
        web._assert_public("file:///etc/passwd")


@pytest.mark.parametrize("ip", ["127.0.0.1", "10.0.0.5", "192.168.1.10",
                                "169.254.169.254", "0.0.0.0"])
def test_rejects_private_and_metadata_addresses(monkeypatch, ip):
    _resolve_to(monkeypatch, ip)
    with pytest.raises(web.WebError):
        web._assert_public("http://anything.example/")


def test_allows_public_address(monkeypatch):
    _resolve_to(monkeypatch, "93.184.216.34")            # example.com
    web._assert_public("https://example.com/")           # no raise


# --- search ------------------------------------------------------------------

def test_search_not_configured_errors(monkeypatch):
    monkeypatch.setattr(config, "SEARXNG_URL", "")
    monkeypatch.setattr(config, "WEB_ENABLED", True)
    with pytest.raises(web.WebError):
        web.search("anything")


def test_search_parses_searxng_results(monkeypatch):
    monkeypatch.setattr(config, "SEARXNG_URL", "http://searxng:8080")
    monkeypatch.setattr(config, "WEB_ENABLED", True)

    class _Resp:
        def raise_for_status(self): pass
        def json(self):
            return {"results": [
                {"title": "A", "url": "https://a.test", "content": "snip a"},
                {"title": "B", "url": "https://b.test", "content": "snip b"},
                {"title": "C", "url": "https://c.test", "content": "snip c"},
            ]}

    monkeypatch.setattr(web.httpx, "get", lambda *a, **k: _Resp())
    results = web.search("hello", max_results=2)
    assert len(results) == 2                              # max_results honored
    assert results[0] == {"title": "A", "url": "https://a.test", "snippet": "snip a"}


# --- fetch / text extraction -------------------------------------------------

def test_to_text_strips_html_and_finds_title():
    html = b"<html><head><title>Hi</title></head><body><p>Body <b>text</b></p><script>x()</script></body></html>"
    title, text = web._to_text(html, "text/html")
    assert title == "Hi"
    assert "Body text" in text and "x()" not in text     # script removed


def test_fetch_disabled_errors(monkeypatch):
    monkeypatch.setattr(config, "WEB_ENABLED", False)
    with pytest.raises(web.WebError):
        web.fetch("https://example.com")


# --- registry ----------------------------------------------------------------

def test_web_tools_registered():
    assert tools.get("web_search") is not None
    assert tools.get("web_fetch") is not None
    assert tools.get("web_search").mutates is False       # read-only → no approval gate

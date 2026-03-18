"""Web access — search + SSRF-safe fetch, exposed through the shared tool registry.

Local-first by design: search goes through a **self-hosted SearXNG**
(`AIDIR_SEARXNG_URL`, or `docker compose --profile search up`), so there's no
third-party API key and nothing leaves your machines except the query itself.

Fetch is the dangerous half, so it is guarded three ways (R5):
  * **SSRF guard** — the host is resolved and rejected if any address is
    private/loopback/link-local/reserved, at every redirect hop. Stops an agent
    (or a hostile page) reaching `169.254.169.254`, `localhost`, or the LAN.
  * **size cap** — the body is read up to a byte limit, so a huge page can't
    blow up memory or the model's context.
  * **hard timeout** — a slow/hostile server can't hang the turn.
"""

from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urljoin, urlparse

import httpx

from . import config

_UA = "AI-Directive/1.0 (+local web tool)"


class WebError(Exception):
    """A web request was refused (disabled/SSRF/timeout) — surfaced to the model."""


def _assert_public(url: str) -> None:
    """Raise WebError unless `url` is http(s) and resolves only to public IPs."""
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise WebError(f"only http(s) URLs are allowed, not '{parsed.scheme or url}'")
    host = parsed.hostname
    if not host:
        raise WebError(f"URL has no host: {url}")
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    try:
        infos = socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)
    except socket.gaierror as exc:
        raise WebError(f"cannot resolve host '{host}'") from exc
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if (ip.is_private or ip.is_loopback or ip.is_link_local
                or ip.is_reserved or ip.is_multicast or ip.is_unspecified):
            raise WebError(f"host '{host}' resolves to a non-public address ({ip}) — blocked")
    # NOTE: a determined attacker could DNS-rebind between this check and the
    # connect (TOCTOU). For this local-first threat model the resolve-and-reject
    # check blocks the practical SSRF cases (metadata IP, localhost, LAN).


def _get_guarded(url: str, max_bytes: int, max_redirects: int = 3) -> tuple[str, str, bytes, bool]:
    """GET `url`, checking the SSRF guard at every hop. Returns
    (final_url, content_type, body, truncated)."""
    for _ in range(max_redirects + 1):
        _assert_public(url)
        with httpx.stream("GET", url, timeout=config.WEB_TIMEOUT,
                          follow_redirects=False, headers={"User-Agent": _UA}) as resp:
            if resp.is_redirect:
                location = resp.headers.get("location")
                if not location:
                    raise WebError("redirect without a location header")
                url = urljoin(str(resp.url), location)
                continue
            resp.raise_for_status()
            ctype = resp.headers.get("content-type", "")
            body, total = bytearray(), 0
            for chunk in resp.iter_bytes():
                body += chunk
                total += len(chunk)
                if total >= max_bytes:
                    break
            return str(resp.url), ctype, bytes(body), total >= max_bytes
    raise WebError("too many redirects")


def _to_text(raw: bytes, content_type: str) -> tuple[str, str]:
    """Return (title, text). HTML is stripped to readable text via BeautifulSoup."""
    if "html" in content_type or raw[:200].lstrip().lower().startswith(b"<!doctype html"):
        from bs4 import BeautifulSoup
        soup = BeautifulSoup(raw, "html.parser")
        for tag in soup(["script", "style", "noscript"]):
            tag.decompose()
        title = (soup.title.string or "").strip() if soup.title else ""
        return title, soup.get_text(" ", strip=True)
    return "", raw.decode("utf-8", errors="replace")


def fetch(url: str) -> dict:
    """Fetch a web page and return its readable text (SSRF-guarded, size-capped)."""
    if not config.WEB_ENABLED:
        raise WebError("web access is disabled (set AIDIR_WEB_ENABLED=1)")
    try:
        final_url, ctype, body, truncated = _get_guarded(url, config.WEB_FETCH_MAX_BYTES)
    except httpx.HTTPError as exc:
        raise WebError(f"fetch failed: {exc}") from exc
    title, text = _to_text(body, ctype)
    return {
        "url": final_url,
        "title": title,
        "text": text[:config.WEB_FETCH_MAX_CHARS],
        "truncated": truncated or len(text) > config.WEB_FETCH_MAX_CHARS,
    }


def search(query: str, max_results: int = 5) -> list[dict]:
    """Search the web via SearXNG. Returns [{title, url, snippet}] (the sources)."""
    if not config.WEB_ENABLED:
        raise WebError("web access is disabled (set AIDIR_WEB_ENABLED=1)")
    if not config.SEARXNG_URL:
        raise WebError("no search provider configured — set AIDIR_SEARXNG_URL "
                       "(or run `docker compose --profile search up`)")
    try:
        resp = httpx.get(f"{config.SEARXNG_URL}/search",
                         params={"q": query, "format": "json"},
                         timeout=config.WEB_TIMEOUT, headers={"User-Agent": _UA})
        resp.raise_for_status()
        data = resp.json()
    except httpx.HTTPError as exc:
        raise WebError(f"search failed: {exc}") from exc
    return [
        {"title": r.get("title", ""), "url": r.get("url", ""), "snippet": r.get("content", "")}
        for r in (data.get("results") or [])[:max_results]
    ]

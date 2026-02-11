"""Crawl the OFFICIAL Ollama library (ollama.com) for discovery + metadata.

Ollama has no official list/search API, so we scrape the public website — the
authoritative source, rather than a third-party mirror. Everything here is
best-effort and defensive: any failure degrades to empty/None so the app keeps
working offline. You can always add a model by exact name, and accurate
params/family/size backfill locally from Ollama's /api/show after download.
"""

import re

import httpx
from bs4 import BeautifulSoup

BASE = "https://ollama.com"

# Map a model-name prefix to a display family (offline, reliable).
_FAMILIES = {
    "llama": "Llama", "codellama": "Llama", "qwen": "Qwen", "deepseek": "DeepSeek",
    "gemma": "Gemma", "phi": "Phi", "mistral": "Mistral", "mixtral": "Mistral",
    "glm": "GLM", "llava": "LLaVA", "gpt-oss": "gpt-oss", "granite": "Granite",
    "command": "Command-R", "kimi": "Kimi", "minimax": "MiniMax", "smollm": "SmolLM",
}

# Capability words shown on ollama.com -> our filter vocabulary.
_CAP_WORDS = {"vision": "vision", "code": "code", "coder": "code",
              "reasoning": "reasoning", "thinking": "reasoning", "tools": "tools",
              "embedding": "embedding"}


def infer_family(name: str) -> str | None:
    # Drop any "user/" namespace and ":tag" so community models classify too.
    base = name.split(":")[0].split("/")[-1].lower()
    for key, fam in _FAMILIES.items():
        if base.startswith(key):
            return fam
    return None


def _caps_from_text(text: str) -> list[str]:
    found = []
    for word, tag in _CAP_WORDS.items():
        if re.search(rf"\b{word}\b", text, re.I) and tag not in found:
            found.append(tag)
    return found


async def _get(path: str, params: dict | None = None) -> str:
    async with httpx.AsyncClient(
        timeout=8, follow_redirects=True, headers={"User-Agent": "AI-Directive/0.1"}
    ) as client:
        resp = await client.get(f"{BASE}{path}", params=params)
        resp.raise_for_status()
        return resp.text


# Path prefixes that look like "/<x>/<y>" but are not models.
_NOT_NAMESPACES = {
    "library", "public", "search", "blog", "docs", "download", "signin",
    "signup", "models", "new", "settings", "help", "pricing", "x", "github",
    "discord", "api",
}


def _listing_name(href: str, text: str) -> str | None:
    """Map a listing anchor to a model name, or None if it isn't one.

    Official models live at /library/<name>; community models live at
    /<user>/<name>. For the namespaced ones we require the anchor text to
    repeat the name (it always does on listing pages) so we don't pick up
    asset/nav links that happen to have two path segments.
    """
    m = re.match(r"^/library/([^/?#]+)$", href)
    if m:
        return m.group(1)
    m = re.match(r"^/([^/?#]+/[^/?#]+)$", href)
    if m and m.group(1).split("/")[0] not in _NOT_NAMESPACES:
        name = m.group(1)
        if text.lower().startswith(name.lower()):
            return name
    return None


def _parse_listing(html: str, limit: int) -> list[dict]:
    """Pull model entries out of a library/search listing page."""
    soup = BeautifulSoup(html, "html.parser")
    out: dict[str, dict] = {}
    for a in soup.select("a[href]"):
        text = " ".join(a.get_text(" ", strip=True).split())
        name = _listing_name(a.get("href", ""), text)
        if not name or name in out:
            continue
        if text.lower().startswith(name.lower()):  # listing repeats the name
            text = text[len(name):].strip()
        out[name] = {
            "name": name,
            "label": name,
            "description": text[:200],
            "tags": _caps_from_text(text),
            "family": infer_family(name),
            "pulls": None,
            # Cloud models run on Ollama's servers — there's no local file to pull.
            "cloud": bool(re.search(r"\bcloud\b", text, re.I)),
        }
        if len(out) >= limit:
            break
    return list(out.values())


async def search(query: str, limit: int = 24) -> dict:
    """Search the library. Returns {ok, results, error}; never raises."""
    try:
        html = await _get("/search", {"q": query}) if query else await _get("/library")
        return {"ok": True, "results": _parse_listing(html, limit), "error": None}
    except Exception as exc:
        return {"ok": False, "results": [], "error": str(exc)}


async def popular(limit: int = 20) -> dict:
    """The most popular models, for seeding / quick-add."""
    try:
        html = await _get("/library", {"sort": "popular"})
        return {"ok": True, "results": _parse_listing(html, limit), "error": None}
    except Exception as exc:
        return {"ok": False, "results": [], "error": str(exc)}


async def fetch_model(name: str) -> dict | None:
    """Metadata for one model from its library page (description, capabilities)."""
    # Community models (user/model) live at /<name>; official ones at /library/<name>.
    path = f"/{name}" if "/" in name else f"/library/{name}"
    try:
        html = await _get(path)
    except Exception:
        return None
    soup = BeautifulSoup(html, "html.parser")
    desc = None
    og = soup.find("meta", attrs={"property": "og:description"})
    if og and og.get("content"):
        desc = og["content"].strip()
    head = soup.get_text(" ", strip=True)[:1500]
    return {
        "name": name,
        "label": name,
        "description": desc,
        "tags": _caps_from_text(head),
        "family": infer_family(name),
    }

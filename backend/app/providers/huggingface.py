"""Discover downloadable GGUF models on Hugging Face.

So users don't have to know any `/resolve/` URL: search HF for repos that carry
GGUF files, then list a repo's quant files (with sizes) and hand back a ready
download URL for each. The actual fetch is done by ollama.download_models.

Everything is best-effort and defensive: any failure degrades to {ok: False,
results: []} so the app keeps working offline.
"""

import re

import httpx

API = "https://huggingface.co/api"
SITE = "https://huggingface.co"

# A quant tag inside a GGUF filename, e.g. Q4_K_M, IQ3_XS, Q8_0, f16.
_QUANT_RE = re.compile(r"\b(IQ\d[A-Z0-9_]*|Q\d[A-Z0-9_]*|BF16|F16|F32)\b", re.I)
# The default most people want: good size/quality trade-off.
_RECOMMENDED = "Q4_K_M"

# Provenance — so users can tell first-party / trusted repos from random forks.
# Model authors who publish their own GGUFs (first-party).
_OFFICIAL_ORGS = {
    "openbmb", "qwen", "google", "meta-llama", "mistralai", "deepseek-ai",
    "microsoft", "ibm-granite", "nvidia", "allenai", "tiiuae", "01-ai",
    "internlm", "thudm", "cohereforai", "stabilityai", "huggingfaceh4",
    "ai21labs", "moonshotai", "zai-org", "inclusionai",
}
# Well-known community GGUF publishers — reliable conversions of others' models.
_TRUSTED_QUANTERS = {
    "bartowski", "unsloth", "lmstudio-community", "ggml-org", "thebloke",
    "mradermacher", "maziyarpanahi", "nvidia",
}
# Sort weight: official first, then trusted, then everyone else.
_KIND_RANK = {"official": 0, "trusted": 1, None: 2}


def _publisher_kind(owner: str) -> str | None:
    """Classify a repo owner: 'official' (model author), 'trusted' (known quanter), or None."""
    o = owner.lower()
    if o in _OFFICIAL_ORGS:
        return "official"
    if o in _TRUSTED_QUANTERS:
        return "trusted"
    return None


async def _get_json(path: str, params: dict | None = None):
    async with httpx.AsyncClient(
        timeout=10, follow_redirects=True, headers={"User-Agent": "AI-Directive/0.1"}
    ) as client:
        resp = await client.get(f"{API}{path}", params=params)
        resp.raise_for_status()
        return resp.json()


async def search_gguf(query: str, limit: int = 20) -> dict:
    """Search HF for GGUF-bearing repos, most-downloaded first.

    Returns {ok, results: [{repo, label, downloads, likes, gated}], error}.
    """
    query = (query or "").strip()
    if not query:
        return {"ok": True, "results": [], "error": None}
    try:
        data = await _get_json("/models", {
            "search": query, "filter": "gguf", "sort": "downloads",
            "direction": "-1", "limit": limit,
        })
    except Exception as exc:
        return {"ok": False, "results": [], "error": str(exc)}

    results = []
    for m in data:
        repo = m.get("id")
        if not repo:
            continue
        owner = repo.split("/")[0]
        results.append({
            "repo": repo,
            "label": repo.split("/")[-1],
            "owner": owner,
            "publisher": _publisher_kind(owner),  # 'official' | 'trusted' | None
            "downloads": m.get("downloads") or 0,
            "likes": m.get("likes") or 0,
            "gated": bool(m.get("gated")),  # gated/private repos need auth to download
        })
    # Surface first-party + trusted repos above unknown forks; downloads break ties.
    results.sort(key=lambda r: (_KIND_RANK[r["publisher"]], -r["downloads"]))
    return {"ok": True, "results": results, "error": None}


def _quant_of(filename: str) -> str | None:
    m = _QUANT_RE.search(filename)
    return m.group(1).upper() if m else None


async def list_gguf_files(repo: str) -> dict:
    """List a repo's .gguf files with sizes + a ready download URL each.

    mmproj (vision projector) files are flagged so the UI can offer them as the
    second file of a multimodal model. Returns {ok, repo, files, error}.
    """
    repo = (repo or "").strip()
    if not repo:
        return {"ok": False, "repo": repo, "files": [], "error": "no repo given"}
    try:
        tree = await _get_json(f"/models/{repo}/tree/main", {"recursive": "true"})
    except Exception as exc:
        return {"ok": False, "repo": repo, "files": [], "error": str(exc)}

    files = []
    for f in tree:
        path = f.get("path", "")
        if not path.lower().endswith(".gguf"):
            continue
        name = path.split("/")[-1]
        is_mmproj = "mmproj" in name.lower() or "projector" in name.lower()
        files.append({
            "filename": name,
            "path": path,
            "size_bytes": f.get("size") or 0,
            "size_gb": round((f.get("size") or 0) / 1e9, 2),
            "quant": _quant_of(name),
            "is_mmproj": is_mmproj,
            "recommended": (not is_mmproj) and _RECOMMENDED in name.upper(),
            "url": f"{SITE}/{repo}/resolve/main/{path}?download=true",
        })
    # Recommended first, then smallest model files, projectors last.
    files.sort(key=lambda x: (x["is_mmproj"], not x["recommended"], x["size_bytes"]))
    return {"ok": True, "repo": repo, "files": files, "error": None}

from app.providers import ollama


async def _collect(async_iter):
    out = []
    async for item in async_iter:
        out.append(item)
    return out


async def test_load_normalizes_legacy_string_resident_keep_alive(monkeypatch):
    captured: dict = {}

    class FakeResponse:
        def raise_for_status(self) -> None:
            pass

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def post(self, url, json):
            captured["url"] = url
            captured["json"] = json
            return FakeResponse()

    monkeypatch.setattr(ollama, "ollama_host", lambda: "http://ollama.test")
    monkeypatch.setattr(ollama.httpx, "AsyncClient", FakeClient)

    await ollama.load("llama3.2", "-1")

    assert captured["url"] == "http://ollama.test/api/generate"
    assert captured["json"]["keep_alive"] == -1


async def test_load_preserves_duration_keep_alive(monkeypatch):
    captured: dict = {}

    class FakeResponse:
        def raise_for_status(self) -> None:
            pass

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def post(self, url, json):
            captured["json"] = json
            return FakeResponse()

    monkeypatch.setattr(ollama.httpx, "AsyncClient", FakeClient)
    monkeypatch.setattr(ollama, "ollama_host", lambda: "http://ollama.test")

    await ollama.load("llama3.2", "30m")

    assert captured["json"]["keep_alive"] == "30m"


async def test_download_models_blocks_private_hosts(monkeypatch, tmp_path):
    monkeypatch.setattr(ollama.web.socket, "getaddrinfo",
                        lambda *a, **k: [(2, 1, 6, "", ("127.0.0.1", 0))])

    events = await _collect(ollama.download_models(
        "blocked",
        ["http://internal.example/model.gguf"],
        tmp_path,
    ))

    assert "non-public address" in events[-1]["error"]
    assert not list(tmp_path.rglob("*.gguf"))


async def test_download_models_rejects_content_length_over_limit(monkeypatch, tmp_path):
    monkeypatch.setattr(ollama.web.socket, "getaddrinfo",
                        lambda *a, **k: [(2, 1, 6, "", ("93.184.216.34", 0))])
    monkeypatch.setattr(ollama.config, "MODEL_DOWNLOAD_MAX_BYTES", 10)

    class FakeResponse:
        status_code = 200
        is_redirect = False
        headers = {"Content-Length": "11"}
        url = "https://example.com/model.gguf"

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def aiter_bytes(self, chunk_size):
            yield b"too-large"

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        def stream(self, *args, **kwargs):
            return FakeResponse()

    monkeypatch.setattr(ollama.httpx, "AsyncClient", FakeClient)

    events = await _collect(ollama.download_models(
        "too-large",
        ["https://example.com/model.gguf"],
        tmp_path,
    ))

    assert "larger than the configured limit" in events[-1]["error"]
    assert not list(tmp_path.rglob("*.gguf"))

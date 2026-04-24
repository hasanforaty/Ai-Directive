from app.providers import ollama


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

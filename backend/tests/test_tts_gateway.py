"""OpenAI-compatible /v1/audio/speech TTS gateway routes (synthesis mocked)."""

from fastapi.testclient import TestClient

from app import db, gateway, main, tts


def _fresh_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "gateway-tts.db")
    db.init_db()


def _headers(token):
    return {"Authorization": f"Bearer {token}"}


def _voice_on(monkeypatch, captured):
    """Enable voice and stub synthesize so no ComfyUI/GPU is touched."""
    monkeypatch.setattr(tts.config, "VOICE_ENABLED", True)

    async def _fake(text, voice, seed=None, save_node=None):
        captured.update(text=text, voice=voice, seed=seed, save_node=save_node)
        return b"FAKEAUDIO", ("mp3" if save_node == "SaveAudioMP3" else "flac"), seed

    monkeypatch.setattr(tts, "synthesize", _fake)


def _tts_conn(**kw):
    params = dict(name="Voice", api_style="openai", model_alias="aidir-voice", route_type="tts",
                  route_config={"voices": ["preset:Ryan", "designed:2"], "default_voice": "preset:Ryan"})
    params.update(kw)
    return gateway.create_connection(**params)


def _err(resp):
    return resp.json()["error"]["message"]


def test_speech_happy_path_and_content_free_audit(tmp_path, monkeypatch):
    _fresh_db(tmp_path, monkeypatch)
    cap = {}
    _voice_on(monkeypatch, cap)
    tok = _tts_conn()["token"]
    r = TestClient(main.app).post("/v1/audio/speech", headers=_headers(tok),
                                  json={"model": "aidir-voice", "input": "Hello world", "voice": "preset:Ryan", "seed": 42})
    assert r.status_code == 200 and r.content == b"FAKEAUDIO"
    assert r.headers["content-type"] == "audio/flac"
    assert r.headers["x-voice-id"] == "preset:Ryan" and r.headers["x-voice-seed"] == "42"
    assert cap["text"] == "Hello world" and cap["voice"] == "preset:Ryan"
    events = db.list_api_connection_events(limit=5)
    ok = next(e for e in events if e["status"] == "ok")
    assert "Hello world" not in str(ok)                 # audit never logs the input text
    assert ok["usage"]["audio_bytes"] == len(b"FAKEAUDIO")


def test_speech_missing_token_401(tmp_path, monkeypatch):
    _fresh_db(tmp_path, monkeypatch); _voice_on(monkeypatch, {}); _tts_conn()
    r = TestClient(main.app).post("/v1/audio/speech", json={"model": "aidir-voice", "input": "hi"})
    assert r.status_code == 401


def test_speech_rejects_non_tts_route(tmp_path, monkeypatch):
    _fresh_db(tmp_path, monkeypatch); _voice_on(monkeypatch, {})
    tok = gateway.create_connection(name="Chat", api_style="openai", model_alias="aidir-chat",
                                    route_type="chat", route_config={"model_id": "ollama/x"})["token"]
    r = TestClient(main.app).post("/v1/audio/speech", headers=_headers(tok), json={"model": "aidir-chat", "input": "hi"})
    assert r.status_code == 400 and "does not serve" in _err(r)


def test_speech_voice_not_in_allowlist(tmp_path, monkeypatch):
    _fresh_db(tmp_path, monkeypatch); _voice_on(monkeypatch, {})
    tok = _tts_conn()["token"]
    r = TestClient(main.app).post("/v1/audio/speech", headers=_headers(tok),
                                  json={"model": "aidir-voice", "input": "hi", "voice": "preset:Vivian"})
    assert r.status_code == 400 and "not allowed" in _err(r)


def test_speech_cloned_requires_optin(tmp_path, monkeypatch):
    _fresh_db(tmp_path, monkeypatch); _voice_on(monkeypatch, {})
    tok = _tts_conn(route_config={"voices": ["cloned:1"], "default_voice": "cloned:1"})["token"]
    r = TestClient(main.app).post("/v1/audio/speech", headers=_headers(tok),
                                  json={"model": "aidir-voice", "input": "hi", "voice": "cloned:1"})
    assert r.status_code == 400 and "cloned" in _err(r)


def test_speech_cloned_allowed_when_optin(tmp_path, monkeypatch):
    _fresh_db(tmp_path, monkeypatch); cap = {}; _voice_on(monkeypatch, cap)
    tok = _tts_conn(route_config={"voices": ["cloned:1"], "default_voice": "cloned:1", "allow_cloned": True})["token"]
    r = TestClient(main.app).post("/v1/audio/speech", headers=_headers(tok),
                                  json={"model": "aidir-voice", "input": "hi", "voice": "cloned:1"})
    assert r.status_code == 200 and cap["voice"] == "cloned:1"


def test_speech_no_allowlist_is_presets_only(tmp_path, monkeypatch):
    _fresh_db(tmp_path, monkeypatch); cap = {}; _voice_on(monkeypatch, cap)
    tok = _tts_conn(route_config={"default_voice": "preset:Ryan"})["token"]
    c = TestClient(main.app)
    assert c.post("/v1/audio/speech", headers=_headers(tok),
                  json={"model": "aidir-voice", "input": "hi", "voice": "preset:Ryan"}).status_code == 200
    bad = c.post("/v1/audio/speech", headers=_headers(tok),
                 json={"model": "aidir-voice", "input": "hi", "voice": "designed:2"})
    assert bad.status_code == 400 and "preset" in _err(bad)


def test_speech_response_format_mp3_picks_save_node(tmp_path, monkeypatch):
    _fresh_db(tmp_path, monkeypatch); cap = {}; _voice_on(monkeypatch, cap)
    tok = _tts_conn()["token"]
    r = TestClient(main.app).post("/v1/audio/speech", headers=_headers(tok),
                                  json={"model": "aidir-voice", "input": "hi", "voice": "preset:Ryan", "response_format": "mp3"})
    assert r.status_code == 200 and cap["save_node"] == "SaveAudioMP3"
    assert r.headers["content-type"] == "audio/mpeg"


def test_speech_input_size_limit(tmp_path, monkeypatch):
    _fresh_db(tmp_path, monkeypatch); _voice_on(monkeypatch, {})
    tok = _tts_conn(limits={"max_request_bytes": 5})["token"]
    r = TestClient(main.app).post("/v1/audio/speech", headers=_headers(tok),
                                  json={"model": "aidir-voice", "input": "this is way too long", "voice": "preset:Ryan"})
    assert r.status_code == 400 and "too large" in _err(r)


def test_speech_disabled_returns_503(tmp_path, monkeypatch):
    _fresh_db(tmp_path, monkeypatch)
    monkeypatch.setattr(tts.config, "VOICE_ENABLED", False)
    tok = _tts_conn()["token"]
    r = TestClient(main.app).post("/v1/audio/speech", headers=_headers(tok),
                                  json={"model": "aidir-voice", "input": "hi", "voice": "preset:Ryan"})
    assert r.status_code == 503

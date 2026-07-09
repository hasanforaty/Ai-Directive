"""Voice (TTS) seam: workflow assembly, voice discovery, and the background
job lifecycle — all with the ComfyUI sidecar mocked (no network, no GPU)."""

import asyncio
from pathlib import Path

import pytest

from app import db, tts
from app.providers import comfyui


@pytest.fixture
def voice_on(monkeypatch, tmp_path):
    """Enable voice, isolate produced-audio, and give the voice bank a fresh DB."""
    monkeypatch.setattr(tts.config, "VOICE_ENABLED", True)
    monkeypatch.setattr(tts.config, "VOICE_BACKEND", "comfyui")
    monkeypatch.setattr(tts.config, "VOICE_OUTPUT_DIR", tmp_path / "audio")
    monkeypatch.setattr(tts.config, "VOICE_ASSETS_DIR", tmp_path / "assets")
    monkeypatch.setattr(tts.config, "VOICE_PRESETS", ["Ryan", "Serena"])
    # comfyui_base() reads a UI setting from SQLite; pin it so status() never
    # depends on DB state (mirrors how the ollama tests monkeypatch ollama_host()).
    monkeypatch.setattr(comfyui, "comfyui_base", lambda: "http://localhost:8188")
    # The voice bank (designed/cloned) persists in tts_voices — point DB at a temp file.
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "voice.db")
    db.init_db()
    tts._JOBS.clear()
    yield
    tts._JOBS.clear()


def _object_info_with_speakers(*names):
    return {"FB_Qwen3TTSCustomVoice": {"input": {"required": {"speaker": [list(names), {}]}}}}


async def _wait_for(jid, statuses={"done", "error"}, timeout=3.0):
    waited = 0.0
    while waited < timeout:
        job = tts.get_job(jid)
        if job and job["status"] in statuses:
            return job
        await asyncio.sleep(0.02)
        waited += 0.02
    raise AssertionError(f"job {jid} did not reach {statuses} in time")


# --- workflow assembly ------------------------------------------------------

def test_custom_voice_graph_substitutes_and_strips_comment():
    graph = tts._custom_voice_graph('He said "hi"\nthen left', "Ryan")
    assert not any(k.startswith("_") for k in graph)          # comment key dropped
    inputs = graph["custom_voice"]["inputs"]
    assert inputs["text"] == 'He said "hi"\nthen left'         # quotes/newlines intact
    assert inputs["speaker"] == "Ryan"
    # every required node input is present (else ComfyUI rejects the prompt)
    assert inputs["model_choice"] == tts.config.VOICE_MODEL
    assert inputs["device"] == "auto" and inputs["precision"] == "bf16" and inputs["language"] == "Auto"
    assert graph["save_audio"]["class_type"] == tts.config.VOICE_SAVE_NODE
    assert graph["save_audio"]["inputs"]["audio"] == ["custom_voice", 0]


def test_combo_options_parses_and_defends():
    info = _object_info_with_speakers("A", "B")
    assert comfyui.combo_options(info, "FB_Qwen3TTSCustomVoice", "speaker") == ["A", "B"]
    assert comfyui.combo_options({}, "FB_Qwen3TTSCustomVoice", "speaker") == []
    assert comfyui.combo_options(info, "FB_Qwen3TTSCustomVoice", "missing") == []


# --- voices + status --------------------------------------------------------

async def test_status_disabled(monkeypatch):
    monkeypatch.setattr(tts.config, "VOICE_ENABLED", False)
    monkeypatch.setattr(comfyui, "comfyui_base", lambda: "http://localhost:8188")
    st = await tts.status()
    assert st["enabled"] is False and st["reachable"] is False and st["voices"] == []


async def test_status_prefers_live_node_voices(monkeypatch, voice_on):
    monkeypatch.setattr(comfyui, "is_reachable", lambda: _async(True))
    monkeypatch.setattr(comfyui, "object_info", lambda *_a, **_k: _async(_object_info_with_speakers("Nova", "Sol")))
    st = await tts.status()
    assert st["enabled"] and st["reachable"] and st["node_installed"]
    assert [v["id"] for v in st["voices"]] == ["preset:Nova", "preset:Sol"]


async def test_available_voices_falls_back_to_presets(monkeypatch, voice_on):
    monkeypatch.setattr(comfyui, "object_info", lambda *_a, **_k: _async({}))
    voices = await tts.available_voices()
    assert [v["id"] for v in voices] == ["Ryan", "Serena"]


# --- job lifecycle ----------------------------------------------------------

async def test_job_success_flow(monkeypatch, voice_on):
    ref = {"filename": "aidir_tts_00001_.flac", "subfolder": "", "type": "output"}
    monkeypatch.setattr(comfyui, "queue_prompt", lambda *_a, **_k: _async("pid-1"))
    monkeypatch.setattr(comfyui, "get_history", lambda _pid: _async(
        {"pid-1": {"outputs": {"save_audio": {"audio": [ref]}},
                   "status": {"completed": True, "status_str": "success"}}}))
    monkeypatch.setattr(comfyui, "fetch_output", lambda _ref: _async(b"FAKEAUDIO"))

    started = tts.start_job("read this aloud", "Ethan")
    assert started["status"] == "pending"
    job = await _wait_for(started["id"])

    assert job["status"] == "done"
    assert job["audio_url"] == f"/api/tts/audio/{started['id']}"
    assert job["seed"] is None                                 # none requested → none echoed
    path, ext = tts.job_audio(started["id"])
    assert ext == "flac" and path.read_bytes() == b"FAKEAUDIO"


async def test_seed_applied_and_echoed_when_node_supports_it(monkeypatch, voice_on):
    info = {"FB_Qwen3TTSCustomVoice": {"input": {"required": {"speaker": [["Ethan"], {}]},
                                                 "optional": {"seed": ["INT", {}]}}}}
    captured = {}

    def _queue(graph, _cid):
        captured["graph"] = graph
        return _async("pid-s")

    monkeypatch.setattr(comfyui, "object_info", lambda *_a, **_k: _async(info))
    monkeypatch.setattr(comfyui, "queue_prompt", _queue)
    monkeypatch.setattr(comfyui, "get_history", lambda _pid: _async(
        {"pid-s": {"outputs": {"save_audio": {"audio": [{"filename": "x.wav"}]}},
                   "status": {"completed": True}}}))
    monkeypatch.setattr(comfyui, "fetch_output", lambda _ref: _async(b"A"))

    job = await _wait_for(tts.start_job("hi", "Ethan", 42)["id"])
    assert job["status"] == "done" and job["seed"] == 42
    assert captured["graph"]["custom_voice"]["inputs"]["seed"] == 42


async def test_seed_ignored_when_node_lacks_it(monkeypatch, voice_on):
    monkeypatch.setattr(comfyui, "object_info", lambda *_a, **_k: _async(_object_info_with_speakers("Ethan")))
    monkeypatch.setattr(comfyui, "queue_prompt", lambda _g, _cid: _async("pid-n"))
    monkeypatch.setattr(comfyui, "get_history", lambda _pid: _async(
        {"pid-n": {"outputs": {"save_audio": {"audio": [{"filename": "x.wav"}]}},
                   "status": {"completed": True}}}))
    monkeypatch.setattr(comfyui, "fetch_output", lambda _ref: _async(b"A"))

    job = await _wait_for(tts.start_job("hi", "Ethan", 42)["id"])
    assert job["status"] == "done" and job["seed"] is None     # requested but unsupported → not applied


async def test_job_error_flow_surfaces_comfyui_error(monkeypatch, voice_on):
    def _boom(*_a, **_k):
        raise comfyui.ComfyUIError("ComfyUI rejected the workflow: missing node CustomVoiceNode")
    monkeypatch.setattr(comfyui, "queue_prompt", _boom)

    started = tts.start_job("hello", "Ethan")
    job = await _wait_for(started["id"])
    assert job["status"] == "error"
    assert "missing node" in job["error"]
    assert job["audio_url"] is None


async def test_no_audio_output_is_an_error(monkeypatch, voice_on):
    monkeypatch.setattr(comfyui, "queue_prompt", lambda *_a, **_k: _async("pid-2"))
    monkeypatch.setattr(comfyui, "get_history", lambda _pid: _async(
        {"pid-2": {"outputs": {}, "status": {"completed": True, "status_str": "success"}}}))
    started = tts.start_job("hello", "Ethan")
    job = await _wait_for(started["id"])
    assert job["status"] == "error" and "no audio" in job["error"]


def test_start_job_requires_enabled(monkeypatch):
    monkeypatch.setattr(tts.config, "VOICE_ENABLED", False)
    with pytest.raises(tts.TtsError):
        tts.start_job("hi", "Ethan")


# --- voice bank (designed voices, Phase 1) ----------------------------------

async def test_designed_voice_create_list_delete(monkeypatch, voice_on):
    monkeypatch.setattr(comfyui, "object_info", lambda *_a, **_k: _async(_object_info_with_speakers("Cherry")))
    v = tts.create_designed_voice("Narrator", "a calm deep documentary narrator", 7)
    assert v == {**v, "id": "designed:1", "kind": "designed", "seed": 7}
    ids = [x["id"] for x in await tts.list_voices()]
    assert "preset:Cherry" in ids and "designed:1" in ids
    tts.delete_voice("designed:1")
    assert "designed:1" not in [x["id"] for x in await tts.list_voices()]


def test_create_designed_voice_needs_name_and_description(voice_on):
    with pytest.raises(tts.TtsError):
        tts.create_designed_voice("", "desc")
    with pytest.raises(tts.TtsError):
        tts.create_designed_voice("name", "   ")


async def test_synthesize_designed_voice_uses_design_template(monkeypatch, voice_on):
    tts.create_designed_voice("Narrator", "warm storyteller", None)
    captured = {}

    def _queue(graph, _cid):
        captured["graph"] = graph
        return _async("pid-d")

    monkeypatch.setattr(comfyui, "queue_prompt", _queue)
    monkeypatch.setattr(comfyui, "get_history", lambda _pid: _async(
        {"pid-d": {"outputs": {"save_audio": {"audio": [{"filename": "x.wav"}]}},
                   "status": {"completed": True}}}))
    monkeypatch.setattr(comfyui, "fetch_output", lambda _ref: _async(b"D"))

    job = await _wait_for(tts.start_job("hello", "designed:1")["id"])
    assert job["status"] == "done"
    node = captured["graph"]["voice_design"]["inputs"]
    assert node["instruct"] == "warm storyteller" and node["text"] == "hello"


def test_resolve_voice_variants(voice_on):
    assert tts._resolve_voice("Ethan") == {"kind": "preset", "speaker": "Ethan"}
    assert tts._resolve_voice("preset:Cherry") == {"kind": "preset", "speaker": "Cherry"}
    with pytest.raises(tts.TtsError):
        tts._resolve_voice("designed:999")     # unknown id
    with pytest.raises(tts.TtsError):
        tts._resolve_voice("cloned:1")         # Phase 2, not yet synthesizable


# --- voice cloning (Phase 2) ------------------------------------------------

def test_clone_requires_consent(voice_on):
    with pytest.raises(tts.TtsError):
        tts.create_cloned_voice("Alex", b"WAV", "a.wav", "hi", consent=False)


def test_clone_rejects_oversized_audio(monkeypatch, voice_on):
    monkeypatch.setattr(tts.config, "VOICE_MAX_REF_BYTES", 4)
    with pytest.raises(tts.TtsError):
        tts.create_cloned_voice("Alex", b"toolong", "a.wav", "hi", consent=True)


def test_clone_create_is_sensitive_and_hides_biometric(voice_on):
    v = tts.create_cloned_voice("Alex", b"WAVDATA", "alex.wav", "hello there", consent=True)
    assert v["id"] == "cloned:1" and v["kind"] == "cloned" and v["sensitive"] is True
    assert "asset_path" not in v                      # the reference path is never exported
    row = db.get_tts_voice(1)
    assert Path(row["asset_path"]).read_bytes() == b"WAVDATA" and row["instruct"] == "hello there"


async def test_clone_synthesize_uploads_ref_and_uses_clone_template(monkeypatch, voice_on):
    tts.create_cloned_voice("Alex", b"WAVDATA", "alex.wav", "hello there", consent=True)
    captured = {}

    def _queue(graph, _cid):
        captured["graph"] = graph
        return _async("pid-c")

    monkeypatch.setattr(comfyui, "upload_audio", lambda _n, _d: _async("alex.wav"))
    monkeypatch.setattr(comfyui, "queue_prompt", _queue)
    monkeypatch.setattr(comfyui, "get_history", lambda _pid: _async(
        {"pid-c": {"outputs": {"save_audio": {"audio": [{"filename": "x.wav"}]}},
                   "status": {"completed": True}}}))
    monkeypatch.setattr(comfyui, "fetch_output", lambda _ref: _async(b"C"))

    job = await _wait_for(tts.start_job("read this aloud", "cloned:1")["id"])
    assert job["status"] == "done"
    clone = captured["graph"]["voice_clone"]["inputs"]
    assert clone["target_text"] == "read this aloud" and clone["ref_text"] == "hello there"
    assert captured["graph"]["load_ref"]["inputs"]["audio"] == "alex.wav"


def test_delete_cloned_removes_reference_asset(voice_on):
    v = tts.create_cloned_voice("Alex", b"WAV", "a.wav", "hi", consent=True)
    asset = Path(db.get_tts_voice(1)["asset_path"])
    assert asset.exists()
    tts.delete_voice(v["id"])
    assert not asset.exists() and db.get_tts_voice(1) is None


def _async(value):
    """A coroutine that immediately returns `value` — for monkeypatching async fns."""
    async def _coro():
        return value
    return _coro()

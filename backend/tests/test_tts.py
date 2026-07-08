"""Voice (TTS) seam: workflow assembly, voice discovery, and the background
job lifecycle — all with the ComfyUI sidecar mocked (no network, no GPU)."""

import asyncio

import pytest

from app import tts
from app.providers import comfyui


@pytest.fixture
def voice_on(monkeypatch, tmp_path):
    """Enable voice and isolate produced-audio to a temp dir."""
    monkeypatch.setattr(tts.config, "VOICE_ENABLED", True)
    monkeypatch.setattr(tts.config, "VOICE_BACKEND", "comfyui")
    monkeypatch.setattr(tts.config, "VOICE_OUTPUT_DIR", tmp_path)
    monkeypatch.setattr(tts.config, "VOICE_PRESETS", ["Cherry", "Ethan"])
    # comfyui_base() reads a UI setting from SQLite; tests don't init the DB, so
    # pin it (mirrors how the ollama tests monkeypatch ollama_host()).
    monkeypatch.setattr(comfyui, "comfyui_base", lambda: "http://localhost:8188")
    tts._JOBS.clear()
    yield
    tts._JOBS.clear()


def _object_info_with_speakers(*names):
    return {"CustomVoiceNode": {"input": {"required": {"speaker": [list(names), {}]}}}}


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
    graph = tts._custom_voice_graph('He said "hi"\nthen left', "Ethan")
    assert not any(k.startswith("_") for k in graph)          # comment key dropped
    inputs = graph["custom_voice"]["inputs"]
    assert inputs["text"] == 'He said "hi"\nthen left'         # quotes/newlines intact
    assert inputs["speaker"] == "Ethan"
    assert graph["save_audio"]["inputs"]["audio"] == ["custom_voice", 0]


def test_combo_options_parses_and_defends():
    info = _object_info_with_speakers("A", "B")
    assert comfyui.combo_options(info, "CustomVoiceNode", "speaker") == ["A", "B"]
    assert comfyui.combo_options({}, "CustomVoiceNode", "speaker") == []
    assert comfyui.combo_options(info, "CustomVoiceNode", "missing") == []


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
    assert [v["id"] for v in st["voices"]] == ["Nova", "Sol"]


async def test_available_voices_falls_back_to_presets(monkeypatch, voice_on):
    monkeypatch.setattr(comfyui, "object_info", lambda *_a, **_k: _async({}))
    voices = await tts.available_voices()
    assert [v["id"] for v in voices] == ["Cherry", "Ethan"]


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
    info = {"CustomVoiceNode": {"input": {"required": {"speaker": [["Ethan"], {}]},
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


def _async(value):
    """A coroutine that immediately returns `value` — for monkeypatching async fns."""
    async def _coro():
        return value
    return _coro()

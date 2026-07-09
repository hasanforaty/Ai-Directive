"""Voice model management: catalog, install status, download jobs, remove
(the huggingface_hub download is mocked — no network)."""

import asyncio
from pathlib import Path

import pytest

from app import voice_models as vm


@pytest.fixture
def models_dir(monkeypatch, tmp_path):
    """A local ComfyUI models dir so management is 'available'."""
    d = tmp_path / "models"
    d.mkdir()
    monkeypatch.setattr(vm.config, "COMFYUI_MODELS_DIR", str(d))
    vm._JOBS.clear()
    yield d
    vm._JOBS.clear()


async def _wait(jid, timeout=3.0):
    waited = 0.0
    while waited < timeout:
        job = vm.get_job(jid)
        if job and job["status"] in {"done", "error"}:
            return job
        await asyncio.sleep(0.02)
        waited += 0.02
    raise AssertionError("download job did not finish")


def test_available_and_catalog(models_dir):
    assert vm.available() is True
    data = vm.list_models()
    assert data["available"] and len(data["models"]) == len(vm.CATALOG)
    assert all(not m["installed"] for m in data["models"])
    assert data["models"][0]["required"] is True   # tokenizer


def test_unavailable_when_no_local_dir(monkeypatch, tmp_path):
    monkeypatch.setattr(vm.config, "COMFYUI_MODELS_DIR", str(tmp_path / "nope"))
    assert vm.available() is False
    data = vm.list_models()
    assert data["available"] is False and data["root"] is None


async def test_download_marks_installed(monkeypatch, models_dir):
    import huggingface_hub

    def fake(repo_id, local_dir, **kw):
        p = Path(local_dir)
        p.mkdir(parents=True, exist_ok=True)
        (p / "model.safetensors").write_bytes(b"X" * 1000)
        return str(p)

    monkeypatch.setattr(huggingface_hub, "snapshot_download", fake)
    repo = "Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice"
    started = vm.start_download(repo)
    assert started["status"] == "pending" and started["repo"] == repo
    job = await _wait(started["id"])
    assert job["status"] == "done" and job["downloaded_bytes"] == 1000
    entry = next(m for m in vm.list_models()["models"] if m["repo"] == repo)
    assert entry["installed"] and entry["size_bytes"] == 1000 and entry["downloading"] is False


async def test_download_error_is_surfaced(monkeypatch, models_dir):
    import huggingface_hub

    def boom(repo_id, local_dir, **kw):
        raise RuntimeError("429 rate limited")

    monkeypatch.setattr(huggingface_hub, "snapshot_download", boom)
    job = await _wait(vm.start_download("Qwen/Qwen3-TTS-Tokenizer-12Hz")["id"])
    assert job["status"] == "error" and "429" in job["error"]


def test_download_unknown_repo(models_dir):
    with pytest.raises(vm.VoiceModelError):
        vm.start_download("Qwen/not-a-real-model")


def test_download_unavailable_raises(monkeypatch, tmp_path):
    monkeypatch.setattr(vm.config, "COMFYUI_MODELS_DIR", str(tmp_path / "nope"))
    with pytest.raises(vm.VoiceModelError):
        vm.start_download("Qwen/Qwen3-TTS-Tokenizer-12Hz")


def test_incomplete_partial_is_not_installed(models_dir):
    root = vm.models_root()
    d = root / "Qwen3-TTS-Tokenizer-12Hz"
    d.mkdir(parents=True)
    (d / "shard.incomplete").write_bytes(b"partial")
    entry = next(m for m in vm.list_models()["models"] if m["repo"].endswith("Tokenizer-12Hz"))
    assert entry["installed"] is False


def test_remove_deletes_folder(models_dir):
    root = vm.models_root()
    d = root / "Qwen3-TTS-12Hz-0.6B-Base"
    d.mkdir(parents=True)
    (d / "model.bin").write_bytes(b"X" * 10)
    assert next(m for m in vm.list_models()["models"] if m["repo"].endswith("0.6B-Base"))["installed"]
    vm.remove("Qwen/Qwen3-TTS-12Hz-0.6B-Base")     # accepts repo id
    assert not d.exists()


def test_remove_unknown_raises(models_dir):
    with pytest.raises(vm.VoiceModelError):
        vm.remove("something-random")

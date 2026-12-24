from importlib.util import find_spec

import pytest
import samples

from brain_kit.extract import time_limit
from brain_kit.ingest import Scanner


def test_recordings_get_more_time_and_go_last(world):
    assert time_limit("lecture.MP3") >= 3 * 3600 > time_limit("notes.pdf")
    world.drop("a.mp3", b"x")
    world.drop("b.txt", "x")
    assert [p.name for p in Scanner(world.brain).scan()[0]] == ["b.txt", "a.mp3"]


def test_without_speech_recognition_a_recording_is_still_filed(world, monkeypatch):
    import sys

    from brain_kit import extract
    monkeypatch.setitem(sys.modules, "faster_whisper", None)
    p = world.drop("song.wav", samples.silent_wav())
    out = extract.read_media(p)
    assert "Recording named song.wav" in out["text"] and "not installed" in out["meta"]["note"]


@pytest.mark.skipif(not find_spec("faster_whisper"), reason="[audio] not installed")
def test_damaged_recording_goes_to_review(world):
    world.drop("bad.mp3", b"ID3" + b"\0" * 200)
    world.run()
    assert world.item("bad.mp3")["status"] == "review"


@pytest.mark.skipif(not find_spec("faster_whisper"), reason="[audio] not installed")
def test_sound_can_be_decoded(tmp_path):
    """Catches incompatible versions of the audio libraries, without downloading a model."""
    from faster_whisper.audio import decode_audio
    (tmp_path / "a.wav").write_bytes(samples.silent_wav(2))
    assert len(decode_audio(str(tmp_path / "a.wav"))) == 32000


@pytest.mark.skipif(not find_spec("faster_whisper"), reason="[audio] not installed")
def test_broken_graphics_card_falls_back_to_the_processor(monkeypatch, tmp_path):
    import types

    import faster_whisper

    from brain_kit import extract
    used = []

    class Model:
        def __init__(self, size, device, **kw):
            used.append(device)
            if device == "cuda":
                raise RuntimeError("CUDA out of memory")

    class Pipeline:
        def __init__(self, model): pass
        def transcribe(self, path, **kw):
            return [types.SimpleNamespace(text=" hello ")], types.SimpleNamespace(duration=60, language="en")
    monkeypatch.setattr(extract, "gpu_ready", lambda: True)
    monkeypatch.setattr(faster_whisper, "WhisperModel", Model)
    monkeypatch.setattr(faster_whisper, "BatchedInferencePipeline", Pipeline)
    assert extract.transcribe(tmp_path / "x.mp3") == ("hello", 60, "en", "cpu") and used == ["cuda", "cpu"]

"""A recording made elsewhere, transcribed as an interview."""

import json
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf
from fastapi.testclient import TestClient

from aku import config, diarize
from aku.api.server import create_app
from aku.audio import decode, wav
from aku.sessions.manager import Busy, Manager
from aku.sessions.store import all_sessions

from test_interview import MIC_DIAR
from test_transcript import seg


def tone_file(path: Path, seconds: float = 3.0, rate: int = 44100, channels: int = 2) -> Path:
    t = np.arange(int(seconds * rate)) / rate
    mono = 0.3 * np.sin(2 * np.pi * 440 * t)
    sf.write(str(path), np.stack([mono] * channels, axis=1), rate, format="FLAC" if path.suffix == ".flac" else "WAV")
    return path


@pytest.fixture(params=["ffmpeg", "soundfile"])
def decoder(request, monkeypatch):
    if request.param == "soundfile":
        monkeypatch.setattr(decode, "_ffmpeg", lambda: None)
    elif decode._ffmpeg() is None:
        pytest.skip("FFmpeg is not installed")
    return request.param


def test_any_rate_and_channel_count_becomes_16k_mono(tmp_path, decoder):
    src = tone_file(tmp_path / "phone.flac")
    seconds = decode.probe(src)
    assert seconds == pytest.approx(3.0, abs=0.05)
    seen = []
    frames = decode.decode(src, tmp_path / "out.wav", seconds, seen.append)
    assert frames == pytest.approx(3 * 16000, abs=200)
    info = sf.info(str(tmp_path / "out.wav"))
    assert (info.samplerate, info.channels) == (16000, 1)
    assert 0.2 < np.abs(wav.read(tmp_path / "out.wav")).max() / 32767 < 0.4  # the level survives
    assert seen and seen[-1] == pytest.approx(1.0, abs=0.02)


def test_a_file_without_audio_is_refused(tmp_path, decoder):
    bad = tmp_path / "notes.m4a"
    bad.write_text("not audio at all")
    with pytest.raises(decode.DecodeError):
        decode.probe(bad)


def test_silent_track_is_sparse_and_reads_as_zeros(tmp_path):
    path = tmp_path / "system.wav"
    decode.silent_wav(path, 16000 * 3600)
    assert wav.frames(path) == 16000 * 3600
    assert not wav.read(path, 16000 * 1800, 1000).any()
    assert path.stat().st_blocks * 512 < 1024 * 1024  # an hour of silence takes (almost) no space


class FakeBackend:
    name, model = "fake", "fake"
    def start(self): pass
    def close(self): pass


@pytest.fixture
def fakes(monkeypatch):
    seen = {}

    def fake_transcribe_file(path, track, backend, on_segment, prompt="", language="en", **kw):
        seen["track"], seen["frames"] = track, wav.frames(path)
        on_segment(seg("mic", 0.0, "one two three four five six seven eight nine ten"))
        on_segment(seg("mic", 10.0, "back again"))
        return 2

    def fake_run(wav_path, out_path, speakers=None, engine="auto", progress=None):
        seen.setdefault("diarized", []).append((Path(wav_path).name, speakers))
        Path(out_path).write_text(json.dumps(MIC_DIAR))
        return MIC_DIAR

    monkeypatch.setattr("aku.sessions.manager.transcribe_file", fake_transcribe_file)
    monkeypatch.setattr(diarize, "run", fake_run)
    monkeypatch.setattr(Manager, "make_backend", lambda self, *a, **k: FakeBackend())
    return seen


def test_import_goes_through_interview_mode(tmp_path, fakes):
    m = Manager()
    upload = tone_file(tmp_path / "upload.tmp", seconds=12.0)
    s = m.import_recording(upload, "Interview with Bo.m4a", language="da", mic_speakers=2)
    m.wait(s["id"])
    d = m.detail(s["id"])
    session = m.session(s["id"])
    assert d["status"] == "naming", d["error"]
    assert d["interview"] and d["system_off"] and d["imported"] == "Interview with Bo.m4a"
    assert d["language"] == "da" and d["mic_speakers_requested"] == 2
    assert fakes["track"] == "mic" and fakes["frames"] == pytest.approx(12 * 16000, abs=200)
    assert fakes["diarized"] == [("mic.wav", 2)]  # the silent computer-audio track is not separated
    assert [s["id"] for s in d["speakers"]] == ["M1", "M2"]
    assert [(l["name"], l["text"]) for l in d["lines"]] == [
        ("Guest 1", "one two three four five"), ("Guest 2", "six seven eight nine ten"), ("Guest 1", "back again")]
    assert session.has_audio and wav.frames(session.system) == wav.frames(session.mic)
    assert not upload.exists() and not list(session.dir.glob("original*"))  # only the 16 kHz copy is kept
    assert config.load_settings()["language"] != "da"  # recording defaults are left alone


def test_import_default_title_says_interview(tmp_path, fakes):
    m = Manager()
    s = m.import_recording(tone_file(tmp_path / "u.tmp", seconds=12.0), "x.wav")
    m.wait(s["id"])
    out = Path(m.finalize(s["id"], None, str(tmp_path / "out"))["output_path"])
    assert out.name.endswith(" Interview.md") and out.read_text().startswith("# Interview ")


def test_import_is_refused_during_a_recording_and_cleans_up(tmp_path, fakes):
    m = Manager()
    m.active = object()  # something is recording
    upload = tone_file(tmp_path / "u.tmp")
    with pytest.raises(Busy):
        m.import_recording(upload, "x.wav")
    assert not upload.exists() and all_sessions() == []


def test_api_upload(tmp_path, fakes):
    m = Manager()
    client = TestClient(create_app(m, port=4587), base_url="http://127.0.0.1:4587")
    body = tone_file(tmp_path / "talk.wav", seconds=12.0).read_bytes()
    r = client.post("/sessions/import?filename=talk.wav&mic_speakers=auto&recorded=1762945200000", content=body)
    assert r.status_code == 200, r.text
    sid = r.json()["id"]
    m.wait(sid)
    d = client.get(f"/sessions/{sid}").json()
    assert d["status"] == "naming" and d["imported"] == "talk.wav"
    assert d["created"].startswith("2025-11-12")

    r = client.post("/sessions/import?filename=notes.mp3", content=b"definitely not audio")
    assert r.status_code == 400
    r = client.post("/sessions/import?filename=empty.wav", content=b"")
    assert r.status_code == 400
    assert [s.id for s in all_sessions()] == [sid]
    assert not list(config.sessions_dir().glob(".upload-*"))

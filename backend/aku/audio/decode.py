"""Turn an audio or video file someone already has into Aku's 16 kHz mono WAV.

FFmpeg reads almost anything (phone recordings in .m4a, video calls in .mp4). Without it,
soundfile still reads WAV, FLAC, Ogg/Opus and MP3.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from math import gcd
from pathlib import Path
from typing import Callable

import numpy as np

from ..config import SAMPLE_RATE as SR
from .wav import HEADER_SIZE, WavWriter, _header

MIN_SECONDS = 1.0


class DecodeError(ValueError):
    """The file is not audio Aku can read."""


def _ffmpeg() -> tuple[str, str] | None:
    ffmpeg, ffprobe = shutil.which("ffmpeg"), shutil.which("ffprobe")
    return (ffmpeg, ffprobe) if ffmpeg and ffprobe else None


def probe(path: Path) -> float:
    """Seconds of audio in the file. Raises DecodeError when there is none Aku can read."""
    tools = _ffmpeg()
    if tools:
        r = subprocess.run(
            [tools[1], "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=index:format=duration",
             "-of", "json", str(path)],
            capture_output=True, text=True, timeout=60,
        )
        try:
            info = json.loads(r.stdout or "{}")
        except ValueError:
            info = {}
        if r.returncode != 0 or not info.get("streams"):
            raise DecodeError("Aku could not find any audio in this file.")
        try:
            seconds = float(info.get("format", {}).get("duration") or 0)
        except ValueError:
            seconds = 0.0
    else:
        import soundfile as sf

        try:
            info = sf.info(str(path))
        except Exception as e:  # noqa: BLE001 - libsndfile says "format not recognised" in many ways
            raise DecodeError(
                "Aku could not read this file. Install FFmpeg to open more formats (Fedora: sudo dnf install ffmpeg-free)."
            ) from e
        seconds = info.frames / info.samplerate if info.samplerate else 0.0
    if 0 < seconds < MIN_SECONDS:
        raise DecodeError("The recording is shorter than a second.")
    return seconds  # 0: unknown length (some streams do not say); decode finds out


def decode(path: Path, out: Path, seconds: float = 0.0, progress: Callable[[float], None] | None = None) -> int:
    """Write the first audio stream as 16 kHz mono WAV. Returns the number of frames."""
    writer = WavWriter(out, SR)
    try:
        if _ffmpeg():
            _decode_ffmpeg(path, writer, seconds, progress)
        else:
            _decode_soundfile(path, writer, progress)
    finally:
        writer.close()
    if writer.frames < MIN_SECONDS * SR:
        raise DecodeError("Aku found less than a second of audio in this file.")
    return writer.frames


def _decode_ffmpeg(path: Path, writer: WavWriter, seconds: float, progress) -> None:
    cmd = [_ffmpeg()[0], "-nostdin", "-v", "error", "-i", str(path), "-map", "0:a:0", "-vn",
           "-ac", "1", "-ar", str(SR), "-f", "s16le", "-"]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    total = seconds * SR
    try:
        while chunk := proc.stdout.read(SR * 2 * 5):  # 5 s at a time
            writer.write(np.frombuffer(chunk[: len(chunk) // 2 * 2], dtype="<i2"))
            if progress and total:
                progress(min(1.0, writer.frames / total))
        err = proc.stderr.read().decode(errors="replace").strip()
    finally:
        proc.stdout.close()
        proc.stderr.close()
        code = proc.wait()
    if code != 0 and writer.frames == 0:
        raise DecodeError(f"FFmpeg could not read this file: {err.splitlines()[-1] if err else f'exit {code}'}")


def _decode_soundfile(path: Path, writer: WavWriter, progress) -> None:
    import soundfile as sf
    from scipy.signal import resample_poly

    with sf.SoundFile(str(path)) as f:
        rate, total = f.samplerate, f.frames
        g = gcd(SR, rate)
        done = 0
        for block in f.blocks(blocksize=rate * 10, dtype="float32", always_2d=True):
            mono = block.mean(axis=1)
            if rate != SR:
                mono = resample_poly(mono, SR // g, rate // g)
            writer.write((np.clip(mono, -1.0, 1.0) * 32767).astype("<i2"))
            done += len(block)
            if progress and total > 0:
                progress(min(1.0, done / total))


def silent_wav(path: Path, frames: int) -> None:
    """A WAV of silence, written as a sparse file so it takes almost no disk space."""
    with open(path, "wb") as f:
        f.write(_header(SR, frames * 2))
        f.truncate(HEADER_SIZE + frames * 2)

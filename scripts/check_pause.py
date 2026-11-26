"""Pause check: a paused stretch is left out, and both tracks stay aligned after resuming.

Uses a silent virtual output device, so nothing is played on real speakers.
Run:  cd backend && uv run python ../scripts/check_pause.py
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
import time
from pathlib import Path

from check_capture import SINK, click_track, offset_ms, play

from aku.audio import wav
from aku.audio.capture import SR, Capture

BEFORE, PAUSE, AFTER = 5.0, 4.0, 5.0


def main() -> int:
    mod = subprocess.run(
        ["pactl", "load-module", "module-null-sink", f"sink_name={SINK}", "sink_properties=device.description=AkuCheck"],
        capture_output=True, text=True, check=True,
    ).stdout.strip()
    ok = True
    try:
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            clicks = tmp / "clicks.wav"
            click_track(clicks, 30)
            player = play(clicks)
            time.sleep(1.0)
            cap = Capture(tmp, {"input": SINK, "output": SINK, "scope": "all", "apps": []}, tag="checkpause")
            cap.mic_stream.capture_sink = True  # the "mic" listens to the same virtual device
            closed = []
            cap.mic.on_pause.append(lambda: closed.append(cap.mic.written))
            cap.start()
            time.sleep(BEFORE)
            cap.pause()
            time.sleep(PAUSE)
            elapsed_paused = cap.elapsed()
            cap.resume()
            time.sleep(AFTER)
            recorded = cap.stop()
            player.terminate()

            mic, system = wav.read(tmp / "mic.wav"), wav.read(tmp / "system.wav")
            print(f"\nrecorded {recorded:.3f}s (wall clock {BEFORE + PAUSE + AFTER:.0f}s)  mic {len(mic)/SR:.3f}s  system {len(system)/SR:.3f}s")
            print(f"  pauses: {cap.pauses}; errors: {cap.errors() or 'none'}")
            checks = [
                ("recording time leaves the pause out", abs(recorded - (BEFORE + AFTER)) < 0.3),
                ("clock stood still while paused", abs(elapsed_paused - BEFORE) < 0.3),
                ("pause hook ran (open chunk closed)", len(closed) == 1),
                ("pause recorded", len(cap.pauses) == 1 and abs(cap.pauses[0]["seconds"] - PAUSE) < 0.3),
            ]
            for name, x in (("mic", mic), ("system", system)):
                checks.append((f"{name} length matches recording time ({abs(len(x)/SR - recorded)*1000:.0f} ms)",
                               abs(len(x) / SR - recorded) < 0.1))
            a, b = int((BEFORE + 1) * SR), int((BEFORE + AFTER - 0.5) * SR)  # after resuming
            off = offset_ms(mic[a:b], system[a:b])
            checks.append((f"after resume: system vs mic offset {off:+.1f} ms", abs(off) < 100))
            checks.append(("after resume: audio is there", int(abs(system[a:b]).max()) > 200))
            for name, good in checks:
                ok &= good
                print(f"  {name}  {'OK' if good else 'FAIL'}")
    finally:
        subprocess.run(["pactl", "unload-module", mod])
    print("\nRESULT:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())

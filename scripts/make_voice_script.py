"""Compose a synthetic spoken test script (macOS `say` voices) for the browser fake-mic.

Segments are separated by long silences so the Live agent can reply between turns. Synthetic
TTS speech, not a human recording; used only to exercise the real browser mic path end to end.
"""
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

RATE = 48000
SEGMENTS = [  # (voice, text, silence_after_seconds)
    ("Rishi", "Sharma Traders ko barah cartons deliver kiya, ek damaged hai, payment Friday ko due hai.", 14),
    ("Rishi", "Invoice number I N V two two nine one.", 14),
    ("Rishi", "Haan, nau baje ka reminder set kar do. Aur haan, yeh ek nayi delivery hai.", 24),
    ("Rishi", "Haan, confirm karo.", 16),
]


def tts(voice: str, text: str, out: Path) -> bytes:
    aiff = out.with_suffix(".aiff")
    subprocess.run(["say", "-v", voice, "-o", str(aiff), text], check=True)
    subprocess.run(["afconvert", "-f", "WAVE", "-d", f"LEI16@{RATE}", "-c", "1", str(aiff), str(out)], check=True)
    with wave.open(str(out)) as w:
        return w.readframes(w.getnframes())


def main(dest: str) -> None:
    pcm = b"\x00\x00" * RATE * 3  # 3 s lead-in so the session is ready
    with tempfile.TemporaryDirectory() as td:
        for i, (voice, text, gap) in enumerate(SEGMENTS):
            pcm += tts(voice, text, Path(td) / f"s{i}.wav") + b"\x00\x00" * RATE * gap
    with wave.open(dest, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(pcm)
    print(dest, round(len(pcm) / 2 / RATE, 1), "s")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "spikes/fixtures/browser_script.wav")

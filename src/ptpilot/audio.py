"""Short previews and the before/after sound check."""
from __future__ import annotations

import base64
import io
import math
from pathlib import Path

import numpy as np
import soundfile as sf

from . import ear

PREVIEW_S = 8.0
QUIET = 10 ** (-50 / 20)


def preview(files: list[tuple[Path, int, int | None]], peaks: int = 96) -> dict | None:
    """[(file, first sample, last sample or None)] (one entry, or left + right) -> playable wav + waveform."""
    chans, rate = [], 48000
    for path, start, end in files[:2]:
        with sf.SoundFile(str(path)) as f:
            rate = f.samplerate
            if start >= f.frames:
                return None
            f.seek(max(0, start))
            room = (min(end, f.frames) if end else f.frames) - start
            data = f.read(min(room, int(rate * 60)), dtype="float32", always_2d=True)
        chans.append(data.mean(axis=1))
    if not chans or not len(chans[0]):
        return None
    n = min(map(len, chans))
    x = np.mean([c[:n] for c in chans], axis=0)
    loud = np.flatnonzero(np.abs(x) > QUIET)
    if not len(loud):
        return None
    a = max(0, int(loud[0]) - rate // 50)
    x = x[a:a + int(rate * PREVIEW_S)]
    return playable(x, rate, peaks)


def playable(x: np.ndarray, rate: int, peaks: int = 96) -> dict:
    top = float(np.abs(x).max()) or 1.0
    y = x / top * 0.8
    fade = min(len(y) // 4, rate // 20)
    if fade:
        y[-fade:] *= np.linspace(1, 0, fade)
    buf = io.BytesIO()
    sf.write(buf, y, rate, format="WAV", subtype="PCM_16")
    wave = [float(np.abs(c).max()) if len(c) else 0.0 for c in np.array_split(y, peaks)]
    return {"wav": base64.b64encode(buf.getvalue()).decode(), "peaks": [round(w / 0.8, 3) for w in wave],
            "seconds": round(len(y) / rate, 2), "guess": ear.guess(x, rate)}


def resample(src: Path, dst: Path, rate: int) -> None:
    """Write `src` at another sample rate, 24-bit. Whole-file FFT, so there is no filter to tune.

    Pro Tools' own ImportAudioToClipList gives up halfway when a file has to go down in rate (48 -> 44.1 kHz).
    shortcut: holds the whole file in memory, fine up to about an hour of audio.
    """
    data, old = sf.read(str(src), dtype="float64", always_2d=True)
    g = math.gcd(old, rate)
    up, down = rate // g, old // g
    frames = len(data)
    size = -(-(frames + old // 10) // down) * down  # a tail of silence stops the end from wrapping to the start
    out_size = size // down * up
    spec = np.fft.rfft(data, size, axis=0)
    keep = min(size, out_size) // 2 + 1
    out = np.fft.irfft(spec[:keep], out_size, axis=0)[:round(frames * rate / old)] * (out_size / size)
    sf.write(str(dst), np.clip(out, -1, 1), rate, subtype="PCM_24")


def _levels(x: np.ndarray, rate: int) -> np.ndarray:
    n = rate // 2
    x = x[:len(x) // n * n].reshape(-1, n, x.shape[1])
    return 10 * np.log10((x ** 2).mean(axis=(1, 2)) + 1e-9)


def _gap(a: np.ndarray, b: np.ndarray, rate: int) -> tuple[float, float, float]:
    """(largest sample difference, mean and worst level gap in dB over the audible half-seconds)."""
    n = min(len(a), len(b))
    a, b = a[:n], b[:n]
    la, lb = _levels(a, rate), _levels(b, rate)
    d = np.abs(la - lb)[np.maximum(la, lb) > -65]
    return float(np.abs(a - b).max(initial=0)), float(d.mean()) if len(d) else 0.0, float(d.max(initial=0))


def compare(before: Path, before2: Path, after: Path) -> dict:
    """Is `after` the same mix? `before2` is a second bounce of the same thing: some effects are random."""
    (a, rate), (b, _), (c, _) = (sf.read(str(p), dtype="float32", always_2d=True) for p in (before, before2, after))
    peak = float(np.abs(a).max(initial=0))
    if len(a) == 0 or peak < 1e-4:
        return {"verdict": "silent", "text": "The checked part of the song is silent, so there was nothing to compare."}
    if abs(len(a) - len(c)) > rate // 10 or a.shape[1] != c.shape[1]:
        return {"verdict": "different", "text": "The sorted mix has a different length."}
    diff, mean, worst = _gap(a, c, rate)
    noise, nmean, nworst = _gap(a, b, rate)
    out = {"difference_db": round(20 * math.log10(diff), 1) if diff else None, "level_gap_db": round(worst, 2), "own_gap_db": round(nworst, 2)}
    if diff <= 1e-5:
        return {**out, "verdict": "identical", "text": "Sounds identical, checked sample by sample."}
    if noise > 1e-5 and mean <= nmean * 2 + 0.15 and worst <= nworst * 2 + 0.75:
        return {**out, "verdict": "same", "text": "Sounds the same. Some effects in this song are random, so no two bounces match exactly."}
    if round(worst, 1) <= 0.1:  # the user's call: 0.1 dB is not worth a warning
        return {**out, "verdict": "same", "text": "Sounds the same, within 0.1 dB."}
    return {**out, "verdict": "different", "text": f"The sorted mix sounds different (up to {worst:.1f} dB)."}

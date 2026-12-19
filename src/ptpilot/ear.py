"""Guesses a group from the sound alone, for tracks whose names say nothing ("Audio 14").

A small table of weights over 16 plain measurements (how much low end, how noisy, how spiky ...). No AI
service, nothing leaves the computer. On sound packs it had never heard, its answers were right 82% of the
time at this threshold. So it only ever suggests; the user decides.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

GROUPS = ["vocals", "melodies", "bass", "drums", "sfx"]
SURE = 0.6
_MODEL = json.loads((Path(__file__).parent / "ear.json").read_text(encoding="utf-8"))
_MEAN, _STD, _WEIGHTS = (np.array(_MODEL[k]) for k in ("mean", "std", "weights"))


def measure(x: np.ndarray, rate: int) -> list[float]:
    """Mono audio -> the 16 measurements the weights were made for. Changing one means retraining."""
    x = x[:rate * 8]
    x = x / (np.abs(x).max() + 1e-9)
    n, hop = 2048, 1024
    if len(x) < n * 2:
        x = np.pad(x, (0, n * 2 - len(x)))
    spec = np.abs(np.fft.rfft(np.lib.stride_tricks.sliding_window_view(x, n)[::hop] * np.hanning(n), axis=1)) ** 2
    f = np.fft.rfftfreq(n, 1 / rate)
    e = spec.sum(1)
    on = e > e.max() * 1e-4
    spec, e = spec[on], e[on]
    total = spec.sum(0)
    t = total.sum() + 1e-12
    centre = (total * f).sum() / t
    flat = np.exp(np.log(spec + 1e-12).mean(1)) / (spec.mean(1) + 1e-12)
    step = np.diff(np.log10(e + 1e-9))
    root = np.sqrt(spec)
    flux = np.maximum(np.diff(root, axis=0), 0).sum(1) / (root[:-1].sum(1) + 1e-9) if len(spec) > 1 else np.zeros(1)
    top = np.sort(spec, axis=1)[:, -6:].sum(1) / (spec.sum(1) + 1e-12)
    crest = np.abs(x).max() / (np.sqrt((x ** 2).mean()) + 1e-9)

    def band(lo, hi):
        return total[(f >= lo) & (f < hi)].sum() / t
    return [band(0, 120), band(120, 300), band(300, 1000), band(1000, 4000), band(4000, 30000), np.log10(centre + 20),
            f[min(np.searchsorted(np.cumsum(total) / t, .85), len(f) - 1)] / 1e4, np.median(flat) ** .25, top.mean(), np.median(top),
            float(np.mean(flux)), float(np.std(flux)), float(np.std(step)) if len(step) else 0.0, np.log10(crest),
            np.log10(len(x) / rate + .05), float(on.mean())]


def guess(x: np.ndarray, rate: int) -> dict | None:
    """{"group", "sure"} or None when it is not sure enough."""
    z = np.clip((np.array(measure(x, rate)) - _MEAN) / _STD, -4, 4)
    i, j = np.triu_indices(len(z))
    s = np.concatenate([[1.0], z, z[i] * z[j]]) @ _WEIGHTS
    q = np.exp(s - s.max())
    q /= q.sum()
    k = int(q.argmax())
    return {"group": GROUPS[k], "sure": round(float(q[k]), 2)} if q[k] >= SURE else None

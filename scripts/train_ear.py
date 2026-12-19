"""Makes src/ptpilot/ear.json: learns what the groups sound like from sounds whose file names say what they are.

    uv run python scripts/train_ear.py <folder> [<folder> ...]

Any sample library works. Nothing is copied from it: only the weights over ear.measure() are saved.
"""
import collections
import json
import random
import sys
import zlib
from pathlib import Path

import numpy as np
import soundfile as sf

from ptpilot.ear import GROUPS, measure
from ptpilot.rules import Rules

PER_GROUP = 1100


def as_track(x: np.ndarray, rate: int, group: str, rnd: random.Random) -> np.ndarray:
    """A one-shot repeats when it is on a track, so repeat it here too."""
    x = x[np.flatnonzero(np.abs(x) > .003)[0]:]
    if len(x) >= rate * 1.6:
        return x
    step, size = int(rate * rnd.choice([.25, .375, .5, .75, 1.0])), rate * 8
    out = np.zeros(size, dtype="float32")
    for i in range(0, size, step):
        if i == 0 or rnd.random() < .75:
            n = min(len(x), size - i, step if group in ("bass", "melodies") else size)
            out[i:i + n] += x[:n] * rnd.uniform(.6, 1)
    return out


def collect(folders: list[str]):
    rules, rnd, by = Rules(), random.Random(1), collections.defaultdict(list)
    for folder in folders:
        for p in Path(folder).rglob("*"):
            if p.suffix.lower() in (".wav", ".aif", ".aiff") and (m := rules.match(p.stem)).group in GROUPS and m.weight >= 3:
                by[m.group].append(p)
    rows, labels, packs = [], [], []
    for group, files in by.items():
        rnd.shuffle(files)
        for p in files[:PER_GROUP]:
            try:
                data, rate = sf.read(str(p), dtype="float32", always_2d=True, frames=48000 * 20)
            except Exception:  # noqa: BLE001 - libraries contain broken and locked files
                continue
            x = data.mean(1)
            if len(x) > 500 and np.abs(x).max() > .004:
                rows.append(measure(as_track(x, rate, group, rnd), rate))
                labels.append(GROUPS.index(group))
                packs.append(zlib.crc32(str(p.parent.parent).encode()) % 5)  # same pack, same test round
    return np.array(rows), np.array(labels), np.array(packs)


def expand(x, mean, std):
    z = np.clip((x - mean) / std, -4, 4)
    i, j = np.triu_indices(z.shape[1])
    return np.hstack([np.ones((len(z), 1)), z, z[:, i] * z[:, j]])


def soft(s):
    q = np.exp(s - s.max(1, keepdims=True))
    return q / q.sum(1, keepdims=True)


def fit(x, y, steps=1500, hold=.003):
    """Softmax regression with Adam."""
    mean, std, k = x.mean(0), x.std(0) + 1e-6, len(GROUPS)
    p, want = expand(x, mean, std), np.eye(k)[y]
    share = 1 / np.maximum(np.bincount(y, minlength=k), 1)[y]
    share /= share.mean()
    w = np.zeros((p.shape[1], k))
    m, v = np.zeros_like(w), np.zeros_like(w)
    for t in range(1, steps + 1):
        g = p.T @ ((soft(p @ w) - want) * share[:, None]) / len(y) + hold * w
        m, v = .9 * m + .1 * g, .999 * v + .001 * g * g
        w -= .02 * (m / (1 - .9 ** t)) / (np.sqrt(v / (1 - .999 ** t)) + 1e-8)
    return mean, std, w


def main() -> None:
    x, y, pack = collect(sys.argv[1:])
    print(len(y), "sounds", dict(collections.Counter(GROUPS[i] for i in y)))
    q = np.zeros((len(y), len(GROUPS)))
    for r in range(5):  # test every pack on weights that never heard it
        if (test := pack == r).any():
            mean, std, w = fit(x[~test], y[~test])
            q[test] = soft(expand(x[test], mean, std) @ w)
    right, sure = q.argmax(1) == y, q.max(1)
    for limit in (.5, .6, .7, .8):
        print(f"sure >= {limit}: answers {np.mean(sure >= limit):.0%}, right {np.mean(right[sure >= limit]):.0%}")
    mean, std, w = fit(x, y)
    out = Path(__file__).resolve().parents[1] / "src" / "ptpilot" / "ear.json"
    out.write_text(json.dumps({"mean": mean.round(5).tolist(), "std": std.round(5).tolist(), "weights": w.round(4).tolist()}), encoding="utf-8")
    print("saved", out)


if __name__ == "__main__":
    main()

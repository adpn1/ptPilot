"""ptPilot without Pro Tools: a made-up messy song, real rules and planning, synthesised previews."""
from __future__ import annotations

import time
import zlib

import numpy as np

from . import audio, sorter
from .client import PilotClient
from .service import Service
from .sorter import PilotError

_SONG = """
01 vox dbl L|TT_Audio|#5B5B5B|
Audio 14|TT_Audio|#7A6A12|
kick_FINAL2|TT_Audio|#104A7A|
Serum pluck|TT_Instrument|#6B1F6B|
808 slide|TT_Audio|#1F6B2C|
Drum Bus|TT_RoutingFolder|#7A3A10|
snare top|TT_Audio|#7A3A10|Drum Bus
HH closed|TT_Audio|#7A3A10|Drum Bus
Lead Vox|TT_Audio|#12706B|
riser 8bar|TT_Audio|#701212|
old stuff|TT_BasicFolder|#444444|
Pno upright|TT_Audio|#3B3B8A|old stuff
gtr clean|TT_Audio|#8A3B5F|old stuff
Audio 7_02|TT_Audio|#5B5B5B|old stuff
clap layer|TT_Audio|#2E6B12|
open hat|TT_Audio|#70125B|
Adlibs|TT_Audio|#5B5B5B|
shaker loop|TT_Audio|#12706B|
Juno pad|TT_Instrument|#7A6A12|
vinyl crackle|TT_Audio|#104A7A|
BGV stack|TT_Audio|#6B1F6B|
gtr chug R|TT_Audio|#701212|
New Track 12|TT_Audio|#3B3B8A|
impact boom|TT_Audio|#1F6B2C|
Verb Return|TT_Aux|#444444|
Delay Return|TT_Aux|#444444|
MIX BUS|TT_Aux|#444444|
Print|TT_Audio|#5B5B5B|
Master 1|TT_Master|#444444|
"""
SECRET = {"Audio 14": "bass", "Audio 7_02": "vocals", "New Track 12": "perc"}


def _tracks() -> list[dict]:
    out = []
    for line in _SONG.strip().splitlines():
        name, type_, color, parent = line.split("|")
        out.append({"name": name, "type": type_, "format": "TF_None" if type_ == "TT_BasicFolder" else "TF_Stereo", "timebase": "TTB_Samples",
                    "color": color, "parent": parent or None, "clips": type_ == "TT_Audio", "automation": False, "muted": False,
                    "soloed": False, "frozen": False, "hidden": False, "inactive": False})
    return out


def _sound(kind: str | None, seed: int) -> tuple[np.ndarray, int]:
    """Four seconds that roughly sound like the part."""
    rate, rnd = 44100, np.random.default_rng(seed)
    out = np.zeros(rate * 4)
    beat = rate // 2

    def put(at: int, x: np.ndarray) -> None:
        n = min(len(x), len(out) - at)
        out[at:at + n] += x[:n]

    def tone(freq: float, secs: float, shape=(1, .5, .25, .12)) -> np.ndarray:
        t = np.arange(int(rate * secs)) / rate
        env = np.minimum(t / .01, 1) * np.exp(-t * 2 / secs)
        return sum(a * np.sin(2 * np.pi * freq * (i + 1) * t) for i, a in enumerate(shape)) * env
    t = np.arange(rate // 3) / rate
    noise = rnd.standard_normal(len(t))
    bright = np.diff(noise, prepend=0)
    if kind == "kick":
        for b in range(8):
            put(b * beat, np.sin(2 * np.pi * (50 * t + 8 * (1 - np.exp(-t * 30)))) * np.exp(-t * 12))
    elif kind in ("snare", "clap"):
        for b in (1, 3, 5, 7):
            put(b * beat, (noise * .6 + np.sin(2 * np.pi * 190 * t) * (kind == "snare")) * np.exp(-t * 18))
    elif kind in ("hihat", "openhat", "perc"):
        for b in range(16):
            put(b * beat // 2, bright * np.exp(-t * (14 if kind == "openhat" else 45)) * (.5 + .5 * (b % 2)))
    elif kind == "bass":
        for b, f in enumerate((41.2, 41.2, 49, 36.7)):
            put(b * beat * 2, tone(f, 1, (1, .3, .05)))
    elif kind == "vocals":
        tt = np.arange(len(out)) / rate
        f0 = 220 * 2 ** (np.repeat([0, 3, 5, 3, 7, 5, 3, 0], beat)[:len(out)] / 12) * (1 + .008 * np.sin(2 * np.pi * 5.5 * tt))
        ph = 2 * np.pi * np.cumsum(f0) / rate
        out += sum(np.exp(-((i * 250 - 700) / 600) ** 2) * np.sin(i * ph) for i in range(1, 14)) * (.6 + .4 * np.sin(2 * np.pi * .5 * tt) ** 2)
    elif kind == "sfx":
        tt = np.linspace(0, 1, len(out))
        out += rnd.standard_normal(len(out)) * tt ** 3 + np.sin(2 * np.pi * np.cumsum(200 + 1800 * tt ** 2) / rate) * tt ** 2
    else:
        for b, f in enumerate((261.6, 329.6, 392, 523.3, 392, 329.6, 293.7, 349.2)):
            put(b * beat, tone(f, 1.2) + tone(f * 1.5, 1.2) * .5)
    return out.astype("float32"), rate


class DemoService(Service):
    def __init__(self, send, store=None):
        super().__init__(send, store, client=PilotClient(engine_factory=lambda **_: (_ for _ in ()).throw(RuntimeError("demo"))))
        self.sorted = False
        self.built: str | None = None
        self.closed = False

    PATH, COPY = r"C:\Music\Late Night Idea 7\Late Night Idea 7.ptx", r"C:\Music\Late Night Idea 7\Late Night Idea 7 (ptPilot).ptx"

    def status(self) -> dict:
        if self.built:
            return {"state": "open", "path": self.built, "name": self.built.rsplit("\\", 1)[-1][:-4], "tracks": 12, "demo": True}
        if self.closed:
            return {"state": "empty", "demo": True}
        pair = {"original": self.PATH, "copy": self.COPY, "when": sorter.now()}
        base = {"state": "open", "tracks": len(_tracks()), "demo": True}
        if self.sorted:
            return {**base, "path": self.COPY, "name": "Late Night Idea 7 (ptPilot)", "undo": pair}
        return {**base, "path": self.PATH, "name": "Late Night Idea 7", **({"redo": pair} if self.session and self.session.get("done") else {})}

    def read(self) -> dict:
        self.session = {"name": "Late Night Idea 7", "path": self.PATH, "tracks": _tracks(), "takes": [], "done": bool(self.session and self.session.get("done"))}
        return self.preview()

    def snippet(self, track: str, kind: str = "session") -> dict | None:
        if kind == "stems":
            return super().snippet(track, kind)
        t = next((t for t in _tracks() if t["name"] == track), None)
        if not t or t["type"] != "TT_Audio":
            return None
        from .rules import Rules
        m = Rules().match(track)
        what = SECRET.get(track) or (m.group if m.group != "drums" else m.slot)
        x, rate = _sound(what, zlib.crc32(track.encode()))
        return audio.playable(x, rate)

    def _walk(self, steps: list[str]) -> None:
        for i, what in enumerate(steps):
            self._progress(what, (i + .5) / len(steps))
            time.sleep(.55)
        self._progress("Done", 1)

    def sort(self, path: str, overrides: dict | None = None, layout: dict | None = None) -> dict:
        plan = self.preview(overrides, layout)["plan"]
        self._walk(["Reading the song", "Saving your original", "Making a safe copy", "Listening to the mix first", "Clearing the copy",
                    "Laying out the tracks", "Bringing everything back", "Painting", "Checking every clip and plug-in", "Listening again"])
        self.sorted, self.session["done"] = True, True
        return {"original": self.PATH, "copy": self.COPY, "problems": [], "seconds": 5.5, "tracks": len(_tracks()) - len(plan["deleted"]), "clips": 148, "plugins": 37,
                "sound": {"verdict": "identical", "text": "Sounds identical, checked sample by sample."}, "counts": plan["counts"]}

    def build(self, name: str, location: str, overrides: dict | None = None, layout: dict | None = None) -> dict:
        if not self.closed:
            raise PilotError("A song is open in Pro Tools. Save and close it first.", "SESSION_OPEN")
        plan = self.preview_stems(overrides, layout)["plan"]
        self._walk(["Creating the song", "Laying out the tracks", "Bringing in the audio", "Painting", "Checking"])
        self.built = f"{location}\\{name}\\{name}.ptx"
        n = len(self.stems["files"]) - len(plan["deleted"])
        return {"original": None, "copy": self.built, "problems": [], "sound": None, "seconds": 2.8, "tracks": n, "clips": n, "plugins": 0, "counts": plan["counts"],
                "bpm": self.stems["bpm"]}

    def switch(self, to: str) -> dict:
        time.sleep(.6)
        self.sorted = to == self.COPY
        return self.status()

    def close_song(self, path: str) -> dict:
        self.closed, self.built = True, None
        return self.status()

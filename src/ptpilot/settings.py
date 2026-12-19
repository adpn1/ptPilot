"""ptPilot's settings file: one JSON file in the user's app-data folder."""
from __future__ import annotations

import json
import os
import re
from copy import deepcopy
from pathlib import Path

from protools_mcp.orchestrator import nearest_palette_index

from .rules import SLOTS, normalize_word

SWITCHES = {"use_folders": True, "use_colors": True, "ask_unknown": True, "sound_check": True, "tidy_names": True,
            "open_with_pro_tools": False, "always_on_top": False, "sounds": True}
COLORS = {"other_color": "#472C0C", "mix_color": "#13355F"}  # Other and Mix: the loose tracks at the bottom. Pro Tools has no gray: these are its own colors
_GROUPS = [("vocals", "Vocals", "#2184FC"), ("melodies", "Melodies", "#1EC654"), ("bass", "Bass", "#BC000D"),
           ("drums", "Drums", "#BD520E"), ("sfx", "SFX", "#8800FC")]
# Pro Tools' 69 track colors (GetColorPalette, tests/fixtures/GetColorPalette.json). Every saved color is one of
# them, so the app shows what a sort will really paint. The app has the same list in `ui/state.ts`.
PALETTE = ["#2C00FC", "#5600FC", "#8800FC", "#BF00FC", "#BE00C0", "#BD0088", "#BD0054", "#BC000D", "#BD1E0D", "#BD520E",
           "#BE8911", "#C0C514", "#89C511", "#57C610", "#2EC60F", "#1CC60E", "#1EC654", "#20C488", "#23C3C1", "#27C1FD",
           "#2184FC", "#1C4AFC", "#1900FC", "#1E00A3", "#3700A3", "#5500A3", "#7400A4", "#7C0089", "#7B0066", "#7A0046",
           "#7A000B", "#7A120B", "#7A310C", "#7B510D", "#898010", "#66800E", "#48800D", "#2D800C", "#18800C", "#158033",
           "#167F51", "#1A8C7E", "#1D8DA4", "#1969A4", "#1646A3", "#1423A3", "#14005F", "#21005F", "#31005F", "#41005F",
           "#4B0057", "#470042", "#470031", "#47000B", "#470C0B", "#471C0B", "#472C0C", "#574D0F", "#424A0C", "#324A0C",
           "#234A0C", "#154B0B", "#0F4A1D", "#0F4A2C", "#14594C", "#16595F", "#14475F", "#13355F", "#11225F"]


def snap(color: str) -> str:
    """The Pro Tools color a sort will really use for `color`."""
    return PALETTE[nearest_palette_index(color, PALETTE) - 1]


def _slots(group: str) -> list[dict]:
    return [{"id": s.id, "label": s.label} for s in SLOTS if s.group == group]


def defaults() -> dict:
    return {"version": 1, **SWITCHES, **COLORS,
            "groups": [{"id": i, "name": n, "color": c, "folder": True, "slots": _slots(i)} for i, n, c in _GROUPS],
            "words": [], "muted_words": []}


def clean(data: dict) -> dict:
    """Whatever came in -> valid settings. Unknown keys go, broken parts fall back to defaults."""
    out = defaults()
    for k, d in SWITCHES.items():
        if isinstance(data.get(k), bool):
            out[k] = data[k]
    for k in COLORS:
        if re.fullmatch(r"#[0-9a-fA-F]{6}", str(data.get(k, ""))):
            out[k] = snap(data[k])
    groups, seen, names = [], set(), set()
    for g in data.get("groups") or []:
        name = str(g.get("name", "")).strip()[:40]
        gid = re.sub(r"[^a-z0-9_]", "", str(g.get("id", "")).lower())[:40]
        if not name or not gid or gid in seen or gid in ("mix", "unsorted") or name.casefold() in names:
            continue
        seen.add(gid)
        names.add(name.casefold())
        base = _slots(gid) or [{"id": gid, "label": name}]
        want = [s.get("id") for s in g.get("slots") or [] if isinstance(s, dict)]
        base.sort(key=lambda s: want.index(s["id"]) if s["id"] in want else len(want))
        color = str(g.get("color", ""))
        groups.append({"id": gid, "name": name, "folder": bool(g.get("folder", True)), "slots": base,
                       "color": snap(color if re.fullmatch(r"#[0-9a-fA-F]{6}", color) else "#8A8A8A")})
    if groups:
        out["groups"] = groups
    slots = {g["id"]: [s["id"] for s in g["slots"]] for g in out["groups"]}
    words: dict[str, dict] = {}
    for w in data.get("words") or []:
        text = normalize_word(str(w.get("text", "")))[:60]
        if text and w.get("group") in slots:
            s = w.get("slot")
            words[text] = {"text": text, "group": w["group"], "slot": s if s in slots[w["group"]] else slots[w["group"]][-1]}
    out["words"] = list(words.values())
    out["muted_words"] = sorted({normalize_word(str(m)) for m in data.get("muted_words") or []} - {""})
    return out


def default_dir() -> Path:
    return Path(os.environ.get("PILOT_DATA") or Path(os.environ.get("APPDATA") or Path.home()) / "ptPilot")


class Store:
    def __init__(self, folder: Path | None = None):
        self.folder = Path(folder or default_dir())
        self.path = self.folder / "settings.json"
        self.history_path = self.folder / "history.json"
        self.notice: str | None = None
        self.data = self._load()
        self._take_installer_choices()

    def _take_installer_choices(self) -> None:
        """The installer leaves the user's choices (e.g. open with Pro Tools) in install.json. They go into settings once."""
        f = self.folder / "install.json"
        if not f.exists():
            return
        try:
            self.data = clean({**self.data, **json.loads(f.read_text(encoding="utf-8"))})
            self._write(self.path, self.data)
        except (ValueError, TypeError, OSError):
            pass
        f.unlink(missing_ok=True)

    def _load(self) -> dict:
        if not self.path.exists():
            return defaults()
        try:
            return clean(json.loads(self.path.read_text(encoding="utf-8")))
        except (ValueError, AttributeError, TypeError, OSError):
            try:
                self.path.replace(self.path.with_suffix(".broken.json"))
            except OSError:
                pass
            self.notice = "Your settings file was damaged, so ptPilot went back to the defaults. The old file was kept."
            return defaults()

    def _write(self, path: Path, data) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)

    def save(self, data: dict) -> dict:
        self.data = clean(data)
        self._write(self.path, self.data)
        return self.data

    def reset(self) -> dict:
        """Rules back to defaults. The app's own switches stay."""
        keep = {k: self.data[k] for k in ("open_with_pro_tools", "always_on_top", "sounds")}
        return self.save({**defaults(), **keep})

    def remember(self, text: str, group: str, slot: str | None) -> dict:
        d = deepcopy(self.data)
        d["words"] = [w for w in d["words"] if w["text"] != normalize_word(text)] + [{"text": text, "group": group, "slot": slot}]
        return self.save(d)

    # ---- which sorted copy came from which original (undo survives a restart)

    def history(self) -> list[dict]:
        try:
            h = json.loads(self.history_path.read_text(encoding="utf-8"))
            return [x for x in h if isinstance(x, dict) and x.get("original") and x.get("copy")]
        except (ValueError, OSError):
            return []

    def add_history(self, original: str, copy: str, when: str) -> None:
        self._write(self.history_path, ([{"original": original, "copy": copy, "when": when}] + self.history())[:50])

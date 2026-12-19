"""A folder of audio files -> a new, sorted session."""
from __future__ import annotations

import os
import re
import tempfile
import time
from collections import Counter
from pathlib import Path

import soundfile as sf

from protools_mcp.schemas import Placement
from protools_mcp.timeline import spot_audio_hits

from . import audio
from .client import PilotClient
from .plan import Plan, build_plan, check_plan
from .sorter import PilotError, Progress, create_tracks, set_colors

EXTENSIONS = {".wav", ".aif", ".aiff"}
OTHER_AUDIO = {".mp3", ".flac", ".m4a", ".ogg", ".wma"}
RATES = {44100, 48000, 88200, 96000, 176400, 192000}
MAX_FILES = 300


def scan(paths: list[str], tidy: bool = True) -> dict:
    """Files and folders -> the usable audio files, with the track names they will get."""
    found: list[Path] = []
    for p in map(Path, paths):
        found += sorted(x for x in p.rglob("*") if x.is_file()) if p.is_dir() else [p]
    files, skipped = [], []
    for p in found:
        if p.name.startswith("._") or p.suffix.lower() not in EXTENSIONS:
            if p.suffix.lower() in OTHER_AUDIO:
                skipped.append(f"{p.name}: only WAV and AIFF for now")
            continue
        if len(files) >= MAX_FILES:
            raise PilotError(f"That is more than {MAX_FILES} audio files. Pick a smaller folder.")
        try:
            i = sf.info(str(p))
        except Exception:  # noqa: BLE001
            skipped.append(f"{p.name}: could not be read")
            continue
        if i.channels not in (1, 2):
            skipped.append(f"{p.name}: {i.channels} channels")
        elif i.frames == 0:
            skipped.append(f"{p.name}: empty")
        else:
            files.append({"path": str(p), "rate": i.samplerate, "channels": i.channels, "seconds": round(i.duration, 1)})
    for f, n in zip(files, track_names([Path(f["path"]).stem for f in files], tidy)):
        f["name"] = n
    first = Path(paths[0]) if paths else Path()
    folder = first if first.is_dir() else first.parent
    return {"files": files, "skipped": skipped, "folder": str(folder), "bpm": bpm_of([folder.name, *(Path(f["path"]).stem for f in files)]), "title": folder.name or "New song"}


def bpm_of(names: list[str]) -> int | None:
    """The tempo most of the names agree on: 'Kick_140bpm', 'Night Drive 92 BPM'."""
    found = [int(m[1]) for n in names if (m := re.search(r"(?<!\d)(\d{2,3})[\s_\-]?bpm\b", n, flags=re.I))]
    top = Counter(found).most_common(1)
    return top[0][0] if top and (top[0][1] * 2 > len(found)) and 40 <= top[0][0] <= 300 else None


def track_names(stems: list[str], tidy: bool = True) -> list[str]:
    """File names -> unique track names. Tidy: 'MySong_01_Kick_140bpm' among its siblings -> 'Kick'."""
    out = [s.strip() for s in stems]
    if tidy:
        if len(out) >= 3:
            low = [s.casefold() for s in out]
            pre = os.path.commonprefix(low)
            cut = max((m.end() for m in re.finditer(r"[\s_\-.]+", pre)), default=0)
            post = os.path.commonprefix([s[::-1] for s in low])[::-1]
            m = re.search(r"[\s_\-.]+", post)
            end = len(post) - m.start() if m else 0
            if all(len(s) - cut - end >= 2 for s in out):
                out = [s[cut:len(s) - end] for s in out]
        out = [re.sub(r"^\d{1,3}[\s_\-.)]+(?=.*[A-Za-z]|808|909)", "", s) for s in out]
        out = [re.sub(r"[\s_\-.]+\d{2,3}\s?bpm\b", "", s, flags=re.I) for s in out]
        out = [re.sub(r"\s+", " ", s.replace("_", " ")).strip(" -.") or o for s, o in zip(out, stems)]
    final, used = [], set()
    for s in out:
        n, i = s, 2
        while n.casefold() in used:
            n, i = f"{s} {i}", i + 1
        used.add(n.casefold())
        final.append(n)
    return final


def as_tracks(files: list[dict]) -> list[dict]:
    """Stems as the planner's track dicts."""
    return [{"name": f["name"], "type": "TT_Audio", "format": "TF_Mono" if f["channels"] == 1 else "TF_Stereo", "timebase": "TTB_Samples",
             "color": None, "parent": None, "clips": True, "automation": False, "muted": False, "soloed": False, "frozen": False,
             "hidden": False, "inactive": False} for f in files]


def build_session(client: PilotClient, files: list[dict], name: str, location: str, settings: dict, overrides: dict,
                  progress: Progress, layout: dict | None = None) -> dict:
    t0 = time.monotonic()
    name = name.strip().rstrip(".")
    folder = Path(location) / name
    if not files:
        raise PilotError("There are no audio files to use.", "NO_FILES")
    if not name or re.search(r'[<>:"/\\|?*\x00-\x1f]', name):
        raise PilotError("That song name has characters Windows does not allow.", "BAD_NAME")
    if not Path(location).is_dir():
        raise PilotError("That folder does not exist.", "BAD_PLACE")
    if folder.exists():
        raise PilotError(f"There is already a folder named “{name}” there. Pick another name.", "EXISTS")
    if client.session_path():
        raise PilotError("A song is open in Pro Tools. Save and close it first.", "SESSION_OPEN")
    tracks = as_tracks(files)
    plan = build_plan(tracks, settings, overrides, layout)
    check_plan(tracks, plan)
    if not plan.rows:
        raise PilotError("Every file is set to be deleted. Keep at least one.", "NO_FILES")
    rate = next((r for r, _ in Counter(f["rate"] for f in files).most_common() if r in RATES), 48000)

    progress("Creating the song", 0.04)
    ptx = folder / f"{name}.ptx"
    client.own(ptx)
    client.create_session(name, str(location), sample_rate=rate, bit_depth="24", file_format="wav", interleaved=True)
    try:
        problems = _fill(client, ptx, files, tracks, plan, progress)
    except Exception as exc:
        raise PilotError(f"Building stopped: {exc} Your audio files are untouched. The unfinished song is in “{folder}”.", "BUILD_FAILED") from exc
    progress("Done", 1.0)
    return {"copy": str(ptx), "original": None, "problems": problems, "sound": None, "seconds": round(time.monotonic() - t0, 1),
            "tracks": len(files) - len(plan.deleted), "clips": len(files) - len(plan.deleted), "plugins": 0, "counts": plan.counts, "rate": rate}


def _fill(client: PilotClient, ptx: Path, files: list[dict], tracks: list[dict], plan: Plan, progress: Progress) -> list[str]:
    """Tracks, audio and colours into the new empty session. Returns problems in plain words."""
    _wait_for(client, ptx)
    extra = [t["name"] for t in client.raw_tracks()]
    if extra:  # new sessions can come with a click track
        client.run("DeleteTracks", {"track_names": extra})
    create_tracks(client, plan.rows, {t["name"]: t for t in tracks}, lambda what, p: progress(what, 0.10 + 0.30 * p))
    rate = client.session_info()["sample_rate"]
    by_name = {f["name"]: f for f in files}
    order = [r.name for r in plan.rows if r.name in by_name]
    bad: list[str] = []
    for i in range(0, len(order), 8):
        part = order[i:i + 8]
        progress("Bringing in the audio", 0.40 + 0.48 * i / len(order))
        with tempfile.TemporaryDirectory(prefix="pilot_rate_") as tmp:
            rows = {}
            for k, n in enumerate(part):
                f, path = by_name[n], by_name[n]["path"]
                if f["rate"] != rate:
                    (Path(tmp) / str(k)).mkdir()
                    path = str(Path(tmp) / str(k) / (Path(path).stem + ".wav"))
                    audio.resample(Path(f["path"]), Path(path), rate)
                rows[n] = {"abs_path": path, "exists": True, "channels": f["channels"], "sample_rate": rate}
            res = spot_audio_hits(client, [Placement(sample_id=n, track=n, position=0) for n in part], time_format="samples", lookup=rows.get)
        bad += [h.track for h in res.hits if not h.ok]
    progress("Painting", 0.90)
    set_colors(client, {r.name: r.color for r in plan.rows if r.color})
    progress("Checking", 0.95)
    got = [(t["name"], t.get("parent_folder_name") or None) for t in client.raw_tracks()]
    problems = [f"{len(bad)} files did not land at the start: {', '.join(bad[:3])}"] if bad else []
    if got != [(r.name, r.parent) for r in plan.rows]:
        problems.append("Some tracks are not where they should be.")
    client.save_session()
    return problems


def _wait_for(client: PilotClient, ptx: Path) -> None:
    """Pro Tools can answer before the new session is really open."""
    for _ in range(40):
        p = client.session_path()
        if p and client.owns(p):
            return
        time.sleep(0.5)
    raise PilotError(f"Pro Tools did not open “{ptx.stem}”.")

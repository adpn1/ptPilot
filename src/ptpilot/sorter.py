"""Sorts the open session: copy it, rebuild the tracks in order, import everything back, check it.

Pro Tools has no command to move a track. The way round it: empty the copy, make the tracks again
in the new order, then import the original into them by name. The original file is saved once, before the copy, and never written to again.
"""
from __future__ import annotations

import re
import tempfile
import time
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Callable

from protools_mcp.orchestrator import nearest_palette_index

from . import audio, esi
from .client import PilotClient, _norm
from .plan import DELETE, Plan, Row, build_plan, check_plan, from_raw

Progress = Callable[[str, float], None]  # (what is happening, 0..1)


class PilotError(RuntimeError):
    """A problem to show the user, in plain words."""

    def __init__(self, text: str, code: str = "PROBLEM"):
        super().__init__(text)
        self.code = code


def read_session(client: PilotClient) -> dict:
    info = client.session_info()
    if not info or not info["path"]:
        raise PilotError("No song is open in Pro Tools.", "NO_SESSION")
    tracks = [from_raw(t) for t in client.raw_tracks()]
    return {**info, "tracks": tracks, "takes": extra_takes(client, tracks)}


def blockers(tracks: list[dict]) -> str | None:
    """A reason this session cannot be sorted, or None."""
    if not tracks:
        return "This song has no tracks yet."
    doubles = [n for n, c in Counter(t["name"].casefold() for t in tracks).items() if c > 1]
    if doubles:
        return f"Two tracks are both named “{doubles[0]}”. Rename one in Pro Tools, then try again."
    return None


def extra_takes(client: PilotClient, tracks: list[dict]) -> list[str]:
    """Audio tracks with more than one playlist. Scripts can only bring back the active one."""
    out = []
    for t in tracks:
        if t["type"] == "TT_Audio":
            body = client._raw("GetTrackPlaylists", {"track_name": t["name"]}) or {}
            if len([p for p in body.get("playlists") or [] if p.get("playlist_type") == "PType_Main"]) > 1:
                out.append(t["name"])
    return out


def warnings(takes: list[str]) -> list[str]:
    if not takes:
        return []
    return [f"{len(takes)} track{'s have' if len(takes) > 1 else ' has'} extra playlists ({', '.join(takes[:3])}). "
            "The sorted copy only gets the active one. Your original keeps them all."]


def copy_path(original: Path) -> Path:
    """'Song.ptx' -> 'Song (ptPilot).ptx', then 'Song (ptPilot 2).ptx'. Sorting a copy does not stack names."""
    stem = re.sub(r" \(ptPilot(?: \d+)?\)$", "", original.stem)
    for i in range(1, 1000):
        p = original.with_name(f"{stem} (ptPilot{'' if i == 1 else f' {i}'}).ptx")
        if not p.exists():
            return p
    raise PilotError("There are too many ptPilot copies in this folder.")


def import_body(source: Path, start: str) -> dict:
    return {"session_path": str(source), "import_type": "Session",
            "session_data": {"audio_options": "LinkToSourceAudio", "audio_handle_size": 1000, "video_options": "LinkToSourceVideo",
                             "match_options": "MT_MatchTracks", "playlist_options": "ImportReplaceExistingPlaylists",
                             "track_data_to_import": {"track_data_preset_path": "", "clip_gain": True, "clips_and_media": True,
                                                      "volume_automation": True},
                             "timecode_mapping_units": "MaintainAbsoluteTimeCodeValues", "timecode_mapping_start_time": start,
                             "adjust_session_start_time_to_match_source": False},
            "audio_data": {"file_list": [], "audio_operations": "AOperations_Unknown", "destination_path": "",
                           "destination": "MDestination_Unknown", "location": "MLocation_Unknown"}}


def create_tracks(client: PilotClient, rows: list[Row], shape: dict[str, dict], progress: Progress) -> None:
    """Make the empty tracks in order. Neighbours of one kind are made in one call, then renamed (about a third faster)."""
    def kind(r: Row):
        s = shape.get(r.name) or {"type": r.type, "format": "TF_None", "timebase": "TTB_Samples"}
        return r.parent, s["type"], s["format"], s["timebase"]

    i = 0
    while i < len(rows):
        parent, type_, fmt, base = kind(rows[i])
        j = i + 1
        if "Folder" not in type_:
            while j < len(rows) and j - i < 50 and kind(rows[j]) == kind(rows[i]):
                j += 1
        count = j - i
        body = {"number_of_tracks": count, "track_name": rows[i].name if count == 1 else f"pilot tmp {i}", "track_format": fmt,
                "track_type": type_, "track_timebase": "TTB_Samples" if base == "TTB_None" else base}
        if parent:
            body.update(insertion_point_position="TIPoint_Last", insertion_point_track_name=parent)
        made = (client.run("CreateNewTracks", body) or {}).get("created_track_names") or []
        if len(made) != count or (count == 1 and made != [rows[i].name]):
            raise PilotError(f"Pro Tools made “{', '.join(made) or 'nothing'}” instead of “{rows[i].name}”.")
        if count > 1:
            for old, r in zip(made, rows[i:j]):
                client.run("RenameTargetTrack", {"current_name": old, "new_name": r.name})
        progress("Laying out the tracks", j / len(rows))
        i = j


def set_colors(client: PilotClient, wanted: dict[str, str]) -> None:
    """{track: hex}."""
    palette = client.color_palette()
    by_index: dict[int, list[str]] = {}
    for name, color in wanted.items():
        by_index.setdefault(nearest_palette_index(color, palette), []).append(name)
    for idx, names in by_index.items():
        client.run("SetTrackColor", {"track_names": names, "color_index": idx})


_STATES = {"muted": "SetTrackMuteState", "soloed": "SetTrackSoloState", "inactive": "SetTrackInactiveState", "hidden": "SetTrackHiddenState"}


def restore_states(client: PilotClient, before: dict[str, dict]) -> None:
    now = {t["name"]: from_raw(t) for t in client.raw_tracks()}
    for key, command in _STATES.items():
        for on in (True, False):
            names = [n for n, t in before.items() if n in now and t[key] is on and now[n][key] is not on]
            if names:
                client.run(command, {"track_names": names, "enabled": on})


def verify(before: dict, after: dict, plan: Plan) -> list[str]:
    """Plain-language problems. `before`/`after`: {"tracks", "text", "markers"}."""
    bad = []
    want = [(r.name, r.parent) for r in plan.rows]
    got = [(t["name"], t["parent"]) for t in after["tracks"]]
    if want != got:
        lost = [n for n, _ in want if n not in {g for g, _ in got}]
        bad.append(f"{len(lost)} tracks are missing: {', '.join(lost[:4])}" if lost else "Some tracks are not where they should be.")
    old, new = {t["name"]: t for t in before["tracks"]}, {t["name"]: t for t in after["tracks"]}
    checks = (("automation", "automation"), ("clips", "clips"), ("muted", "mute"), ("inactive", "active state"), ("hidden", "hidden state"))
    for key, label in checks:
        diff = [n for n, t in old.items() if n in new and t["type"] != "TT_BasicFolder" and t[key] != new[n][key]]
        if diff:
            bad.append(f"The {label} changed on {len(diff)} track{'s' if len(diff) > 1 else ''}: {', '.join(diff[:3])}")
    a, b = esi.clips(before["text"]), esi.clips(after["text"])

    def key_of(clips):
        return [(c.channel, c.base, c.start, c.end, c.state) for c in clips]
    moved = [n for n in a if key_of(a[n]) != key_of(b.get(n, []))]
    if moved:
        bad.append(f"Clips differ on {len(moved)} track{'s' if len(moved) > 1 else ''}: {', '.join(moved[:3])}")
    na, nb = esi.notes(before["text"]), esi.notes(after["text"])
    noted = [n for n in na if na[n] != nb.get(n)]
    if noted:
        bad.append(f"The comments or delay changed on {len(noted)} track{'s' if len(noted) > 1 else ''}: {', '.join(noted[:3])}")
    pa, pb = esi.plugins(before["text"]), esi.plugins(after["text"])
    if pa != pb:
        bad.append("Plug-ins differ: " + ", ".join(sorted({k[0] for k in (pa - pb) + (pb - pa)})[:4]))
    if before["markers"] != after["markers"]:
        bad.append("The markers changed.")
    return bad


class SoundCheck:
    """Bounces the same busy stretch of the song before and after. It never stops a sort: it says so when it cannot run."""

    SECONDS = 30

    def __init__(self, client: PilotClient, text: str, rate: int, names: list[str]):
        self.client, self.names, self.rate = client, names, rate
        self.dir = Path(tempfile.mkdtemp(prefix="pilot_check_"))
        self.error: str | None = None
        spans = [(c.start, c.end) for cs in esi.clips(text).values() for c in cs if c.end > c.start]
        size = self.SECONDS * rate
        starts = sorted({s for s, _ in spans})[:400]
        begin = max(starts, default=0, key=lambda s: sum(max(0, min(e, s + size) - max(b, s)) for b, e in spans))
        self.range = (begin, begin + size)

    def bounce(self, tag: str) -> None:
        if self.error:
            return
        c = self.client
        try:
            source = ((c.run("GetExportMixSourceList", {"type": "EMSType_PhysicalOut"}) or {}).get("source_list") or [None])[0]
            if not source:
                raise RuntimeError("no main output")
            c.run("SelectTracksByName", {"track_names": self.names[:1], "selection_mode": "SM_Replace"})
            c.run("SetTimelineSelection", {"in_time": str(self.range[0]), "out_time": str(self.range[1]), "location_type": "TLType_Samples"})
            c.run("ExportMix", {
                "file_name": tag, "file_type": "EM_WAV", "files_list": [{"source_type": "PhysicalOut", "name": source}],
                "audio_info": {"compression_type": "CT_PCM", "export_format": "EF_Interleaved", "bit_depth": "Bit24",
                               "sample_rate": f"SR_{self.rate}", "pad_to_frame_boundary": "TB_False", "delivery_format": "EM_DF_FilePerMixSource"},
                "video_info": {"include_video": "TB_False", "export_option": "VE_None", "replace_timecode_track": "TB_False"},
                "location_info": {"import_after_bounce": "TB_False", "file_destination": "EM_FD_Directory", "directory": str(self.dir)},
                "dolby_atmos_info": {}, "offline_bounce": "TB_True"})
        except Exception as exc:  # noqa: BLE001 - the check is a bonus, the sort goes on
            self.error = str(exc)

    def result(self) -> dict:
        files = {t: next(iter(self.dir.glob(f"{t}*.wav")), None) for t in ("before", "again", "after")}
        try:
            if self.error or not all(files.values()):
                return {"verdict": "skipped", "text": "Pro Tools would not bounce this song, so the sound was not compared.", "detail": self.error}
            return audio.compare(files["before"], files["again"], files["after"])
        except Exception as exc:  # noqa: BLE001
            return {"verdict": "skipped", "text": "The sound could not be compared.", "detail": str(exc)}

    def clean(self) -> None:
        for f in self.dir.glob("*"):
            f.unlink(missing_ok=True)
        self.dir.rmdir()


def _snapshot(client: PilotClient) -> dict:
    marks = [(m.get("number"), m.get("name"), m.get("start_time"), m.get("comments")) for m in client.memory_locations()]
    return {"tracks": [from_raw(t) for t in client.raw_tracks()], "text": client.info_text(), "markers": marks,
            "cursor": client.timeline_selection()}


def _put_cursor_back(client: PilotClient, track: str, cursor: dict) -> None:
    """The sound check moved the selection. Cosmetic, so a failure is fine."""
    try:
        client.run("SelectTracksByName", {"track_names": [track], "selection_mode": "SM_Replace"})
        client.run("SetTimelineSelection", {"in_time": cursor["in_time"], "out_time": cursor["out_time"], "location_type": "TLType_Samples"})
    except Exception:  # noqa: BLE001
        pass


def sort_session(client: PilotClient, expected_path: str, settings: dict, overrides: dict, progress: Progress,
                 on_copy: Callable[[str, str], None] = lambda original, copy: None, layout: dict | None = None) -> dict:
    """Sort the open session into a copy. `on_copy` is called as soon as the copy exists (for undo)."""
    t0 = time.monotonic()
    progress("Reading the song", 0.02)
    session = read_session(client)
    if _norm(session["path"]) != _norm(expected_path):
        raise PilotError("A different song is open now. Look at the preview again first.", "SESSION_CHANGED")
    if (why := blockers(session["tracks"])):
        raise PilotError(why, "BLOCKED")
    plan = build_plan(session["tracks"], settings, overrides, layout)
    check_plan(session["tracks"], plan)
    if not plan.rows:
        raise PilotError("Every track is set to be deleted. Keep at least one, then sort.", "BLOCKED")
    original = Path(session["path"])
    copy = copy_path(original)

    progress("Saving your original", 0.05)
    if not client.owns(original):
        client.permit("SaveSession", original)
    client.save_session()
    before = _snapshot(client)
    progress("Making a safe copy", 0.10)
    client.copy_session(copy)
    on_copy(str(original), str(copy))

    check = None
    try:
        if settings.get("sound_check", True):
            progress("Listening to the mix first", 0.15)
            check = SoundCheck(client, before["text"], session["sample_rate"] or 48000, [t["name"] for t in before["tracks"]])
            check.bounce("before")
            check.bounce("again")
        progress("Clearing the copy", 0.30)
        client.run("DeleteTracks", {"track_names": [t["name"] for t in before["tracks"]]})
        if (left := client.raw_tracks()):
            raise PilotError(f"Pro Tools would not let go of “{left[0]['name']}”.")
        # Tracks the user deleted are made too, at the bottom, so the import only lands on exact names. They go after the checks.
        shape = {t["name"]: t for t in before["tracks"]}
        made = Plan(plan.rows + [Row(n, None, shape[n]["type"], DELETE, None) for n in plan.deleted], plan.ask, plan.removed_folders)
        create_tracks(client, made.rows, shape, lambda what, p: progress(what, 0.32 + 0.38 * p))
        progress("Bringing everything back", 0.72)
        client.run("Import", import_body(original, esi.start_time(before["text"])))
        progress("Painting", 0.80)
        old_colors = {t["name"]: t["color"] for t in before["tracks"] if t["color"]}
        set_colors(client, {r.name: c for r in plan.rows if (c := r.color or old_colors.get(r.name))})
        restore_states(client, {t["name"]: t for t in before["tracks"]})
        progress("Checking every clip and plug-in", 0.86)
        problems = verify(before, _snapshot(client), made)
        sound = None
        if check:
            progress("Listening again", 0.92)
            check.bounce("after")
            sound = check.result()
            if sound["verdict"] == "different":
                problems.append(sound["text"])
        if plan.deleted:
            progress("Throwing out what you deleted", 0.96)
            client.run("DeleteTracks", {"track_names": plan.deleted})
        _put_cursor_back(client, plan.rows[0].name, before["cursor"])
        client.save_session()
    except Exception as exc:
        raise PilotError(f"Sorting stopped: {exc} Your original song is safe.", "SORT_FAILED") from exc
    finally:
        if check:
            check.clean()
    progress("Done", 1.0)
    return {"original": str(original), "copy": str(copy), "problems": problems, "sound": sound, "seconds": round(time.monotonic() - t0, 1),
            "tracks": len(before["tracks"]) - len(plan.deleted), "clips": sum(len({(c.start, c.base.rsplit('.', 1)[0]) for c in cs}) for n, cs in esi.clips(before["text"]).items() if n not in plan.deleted),
            "plugins": sum(esi.instances(before["text"])), "counts": plan.counts}


def switch_session(client: PilotClient, to: str) -> None:
    """Save and close the open session, then open `to`. Undo and redo, both started by the user."""
    if not Path(to).exists():
        raise PilotError("That file is not there any more.", "MISSING")
    current = client.session_path()
    if current and _norm(current) == _norm(to):
        return
    if current:
        if not client.owns(current):
            client.permit("CloseSession", current)
        client.close_session(save=True)
    client.permit("OpenSession", to)
    client.open_session(to)


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")

"""Layer 2 (Phase 4B): markers, timeline selection edits and sample spotting.

Same rules as orchestrator.py: no ptsl / grpc imports; every check runs before Pro Tools is
touched; positions are converted only through Pro Tools (timing.TimeConverter -> GetTimeAsType).
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING, Callable

from . import catalog as catalog_mod
from .orchestrator import SessionRefused, _check_open_in_sandbox
from .schemas import (HitResult, ImportPlan, LayoutAction, Marker, MarkerResult, MarkerSpec,
                      Placement, SelectionResult, SpotResult)
from .timing import TimeConverter, TimeFormatError, normalize, tl_type

if TYPE_CHECKING:
    from .ptsl_client import ProToolsClient

FADE_PRESETS_ROOT = Path.home() / "Documents" / "Pro Tools" / "Fade Presets" / "Batch Fade"
MAX_REPEATS = 100
IMPORT_OPS = {"copy": "CopyAudio", "convert": "ConvertAudio"}


class TimelineRefused(SessionRefused):
    """A marker / selection / spot request was refused before anything changed."""


# ---------------------------------------------------------------- shared

def _session(client: "ProToolsClient", mutating: bool) -> str:
    client.connect()
    path = client.session_path()
    if path is None:
        raise TimelineRefused("NO_SESSION_OPEN", "Open a session first.")
    if mutating:
        _check_open_in_sandbox(client, path)
    return path


def _converter(client: "ProToolsClient") -> TimeConverter:
    return TimeConverter(client.time_as)


def _to_samples(conv: TimeConverter, value, fmt: str, what: str) -> int:
    try:
        return conv.to_samples(value, fmt)
    except TimeFormatError as exc:
        raise TimelineRefused("BAD_POSITION", f"{what}: {exc}") from None


def _norm_path(path: str) -> str:
    return os.path.normcase(os.path.normpath(path))


# ---------------------------------------------------------------- markers

def _ref_format(raw: dict) -> str:
    return "bars_beats" if raw.get("reference") == "MLR_BarBeat" else "samples"


def marker_from_raw(raw: dict, conv: TimeConverter, fmt: str) -> Marker:
    src = _ref_format(raw)
    start = raw.get("start_time") or "0"
    samples = conv.to_samples(start, src)
    kind = "selection" if raw.get("time_properties") == "TP_Selection" else "marker"
    position = normalize(start, src) if src == fmt else conv.from_samples(samples, fmt)
    end_position = None
    if kind == "selection":
        end = raw.get("end_time") or start
        end_position = normalize(end, src) if src == fmt else conv.from_samples(conv.to_samples(end, src), fmt)
    return Marker(number=int(raw.get("number") or 0), name=raw.get("name", ""), position=position,
                  samples=samples, kind=kind, end_position=end_position, comments=raw.get("comments") or "")


def _start_fields(conv: TimeConverter, value, fmt: str, what: str) -> tuple[dict, int]:
    """Request fields for a marker at `value`: Bars|Beats stays musical (MLR_BarBeat, follows tempo
    changes); timecode and samples are pinned to an absolute sample (MLR_Absolute)."""
    samples = _to_samples(conv, value, fmt, what)
    if fmt == "bars_beats":
        text = normalize(value, fmt)
        return {"start_time": text, "end_time": text, "reference": "MLR_BarBeat"}, samples
    return {"start_time": str(samples), "end_time": str(samples), "reference": "MLR_Absolute"}, samples


def _edit_body(raw: dict) -> dict:
    """Full EditMemoryLocation body from a read-back entry (partial bodies fail or reset colour)."""
    src = _ref_format(raw)
    body = {k: raw[k] for k in ("number", "name", "time_properties", "reference", "location",
                                "comments", "color_index") if k in raw}
    body["comments"] = raw.get("comments") or ""
    body["start_time"] = normalize(raw.get("start_time") or "0", src)
    body["end_time"] = normalize(raw.get("end_time") or raw.get("start_time") or "0", src)
    gp = dict(raw.get("general_properties") or {})
    gp.pop("window_configuration_index", None)
    gp.pop("window_configuration_name", None)
    if gp:
        body["general_properties"] = gp
    return body


def manage_markers(client: "ProToolsClient", action: str, markers: list[MarkerSpec] | None = None,
                   time_format: str = "bars_beats", dry_run: bool = False) -> MarkerResult:
    try:
        tl_type(time_format)
    except TimeFormatError as exc:
        raise TimelineRefused("BAD_TIME_FORMAT", str(exc)) from None
    mutating = action in ("create", "edit") and not dry_run
    _session(client, mutating)
    conv = _converter(client)
    existing = client.memory_locations()
    result = MarkerResult(mode=client.mode, action=action, dry_run=dry_run, time_format=time_format)

    if action == "list":
        result.markers = [marker_from_raw(m, conv, time_format) for m in existing]
        return result
    if not markers:
        raise TimelineRefused("NO_MARKERS", f"Give at least one marker to {action}.")
    if action == "create":
        actions, expect = _plan_create(markers, existing, conv, time_format)
    elif action == "edit":
        actions, expect = _plan_edit(markers, existing, conv, time_format)
    else:
        raise TimelineRefused("BAD_ACTION", "action must be list, create or edit.")
    result.actions = actions
    if dry_run:
        return result

    for a in actions:
        client.run(a.command, a.body)
    after = client.memory_locations()
    problems = []
    for key, samples in expect:
        found = [m for m in after if (m.get("number") == key if isinstance(key, int) else m.get("name") == key)]
        if len(found) != 1:
            problems.append(f"{key}: not found after {action}")
            continue
        got = marker_from_raw(found[0], conv, time_format)
        if got.samples != samples:
            problems.append(f"{got.name}: at sample {got.samples}, expected {samples}")
        result.markers.append(got)
    if problems:
        raise RuntimeError(f"MARKER_VERIFY_FAILED: {'; '.join(problems)}")
    return result


def _plan_create(specs, existing, conv, fmt):
    names = {m.get("name") for m in existing}
    numbers = {m.get("number") for m in existing}
    problems, seen, actions, expect = [], set(), [], []
    for s in specs:
        if not s.name.strip():
            problems.append("a marker has an empty name")
        if s.name in names or s.name in seen:
            problems.append(f"'{s.name}' already exists (use action=edit)")
        if s.number is not None and s.number in numbers:
            problems.append(f"number {s.number} is taken")
        if s.position is None:
            problems.append(f"'{s.name}' needs a position")
        seen.add(s.name)
    if problems:
        raise TimelineRefused("MARKER_REFUSED", "; ".join(problems))
    for s in specs:
        fields, samples = _start_fields(conv, s.position, fmt, f"marker '{s.name}'")
        body = {"name": s.name, **fields, "time_properties": "TP_Marker", "location": "MLC_MainRuler"}
        if s.number is not None:
            body["number"] = s.number
        if s.comments:
            body["comments"] = s.comments
        actions.append(LayoutAction(step="create_marker", command="CreateMemoryLocation", body=body))
        expect.append((s.name, samples))
    return actions, expect


def _plan_edit(specs, existing, conv, fmt):
    actions, expect, problems = [], [], []
    for s in specs:
        if s.number is not None:
            found = [m for m in existing if m.get("number") == s.number]
        else:
            found = [m for m in existing if m.get("name") == s.name]
        label = f"number {s.number}" if s.number is not None else f"'{s.name}'"
        if not found:
            problems.append(f"{label}: no such marker")
            continue
        if len(found) > 1:
            problems.append(f"{label}: several markers have this name; give `number`")
            continue
        raw = found[0]
        body = _edit_body(raw)
        if s.new_name:
            body["name"] = s.new_name
        if s.comments is not None:
            body["comments"] = s.comments
        samples = marker_from_raw(raw, conv, "samples").samples
        if s.position is not None:
            if raw.get("time_properties") == "TP_Selection":
                problems.append(f"{label}: is a selection memory location; only markers can be moved")
                continue
            fields, samples = _start_fields(conv, s.position, fmt, f"marker {label}")
            body.update(fields)
        actions.append(LayoutAction(step="edit_marker", command="EditMemoryLocation", body=body))
        expect.append((int(raw["number"]), samples))
    if problems:
        raise TimelineRefused("MARKER_REFUSED", "; ".join(problems))
    return actions, expect


# ---------------------------------------------------------------- selection + edits

def list_fade_presets(root: Path | None = None) -> list[str]:
    root = root or FADE_PRESETS_ROOT
    return sorted(p.stem for p in root.glob("*.fdpreset")) if root.is_dir() else []


def _selection(client: "ProToolsClient", conv: TimeConverter, fmt: str) -> dict:
    sel = client.timeline_selection("TLType_Samples")
    a, b = int(sel.get("in_time") or 0), int(sel.get("out_time") or 0)
    return {"start": conv.from_samples(a, fmt), "end": conv.from_samples(b, fmt),
            "start_samples": a, "end_samples": b}


def set_selection_and_edit(client: "ProToolsClient", tracks: list[str], start, end,
                           time_format: str = "bars_beats", edit: str = "none", repeat_count: int = 1,
                           fade_preset: str | None = None, dry_run: bool = False,
                           fade_presets: Callable[[], list[str]] = list_fade_presets) -> SelectionResult:
    try:
        tl_type(time_format)
    except TimeFormatError as exc:
        raise TimelineRefused("BAD_TIME_FORMAT", str(exc)) from None
    _session(client, mutating=not dry_run)
    if not tracks:
        raise TimelineRefused("NO_TRACKS", "Name at least one track to select.")
    known = {t["name"] for t in client.track_list()}
    unknown = [t for t in tracks if t not in known]
    if unknown:
        raise TimelineRefused("UNKNOWN_TRACK", f"No track named: {', '.join(unknown)} (names are exact).")
    conv = _converter(client)
    a = _to_samples(conv, start, time_format, "start")
    b = _to_samples(conv, end, time_format, "end")
    if b <= a:
        raise TimelineRefused("BAD_RANGE", f"end ({end}) must be after start ({start}).")

    actions = [
        LayoutAction(step="select_tracks", command="SelectTracksByName",
                     body={"track_names": list(tracks), "selection_mode": "SM_Replace"}),
        LayoutAction(step="select_range", command="SetTimelineSelection",
                     body={"in_time": str(a), "out_time": str(b), "location_type": "TLType_Samples"}),
    ]
    if edit == "duplicate":
        actions.append(LayoutAction(step="duplicate", command="DuplicateSelection", body={}))
    elif edit == "repeat":
        if not 1 <= repeat_count <= MAX_REPEATS:
            raise TimelineRefused("BAD_REPEAT", f"repeat_count must be 1-{MAX_REPEATS}.")
        actions.append(LayoutAction(step="repeat", command="RepeatSelection", body={"num_repeats": repeat_count}))
    elif edit == "consolidate":
        actions.append(LayoutAction(step="consolidate", command="ConsolidateClip", body={}))
    elif edit == "fades":
        presets = fade_presets()
        if fade_preset not in presets:
            # An unknown preset name returns OK in Pro Tools and does nothing: refuse it here.
            raise TimelineRefused("UNKNOWN_FADE_PRESET",
                                  f"Batch fade presets: {', '.join(presets) or 'none found'}.")
        actions.append(LayoutAction(step="fades", command="CreateFadesBasedOnPreset",
                                    body={"fade_preset_name": fade_preset, "auto_adjust_bounds": True}))
    elif edit != "none":
        raise TimelineRefused("BAD_EDIT", "edit must be none, duplicate, repeat, consolidate or fades.")

    result = SelectionResult(mode=client.mode, dry_run=dry_run, tracks=list(tracks), time_format=time_format,
                             start=conv.from_samples(a, time_format), end=conv.from_samples(b, time_format),
                             start_samples=a, end_samples=b, edit=edit, actions=actions)
    if dry_run:
        return result
    for act in actions[:2]:
        client.run(act.command, act.body)
    sel = client.timeline_selection("TLType_Samples")
    if (int(sel.get("in_time") or -1), int(sel.get("out_time") or -1)) != (a, b):
        raise RuntimeError(f"SELECTION_MISMATCH: asked {a}-{b}, Pro Tools has "
                           f"{sel.get('in_time')}-{sel.get('out_time')}. No edit was made.")
    for act in actions[2:]:
        client.run(act.command, act.body)
    result.selection_after = _selection(client, conv, time_format)
    return result


# ---------------------------------------------------------------- spotting

def plan_spot(placements: list[Placement], rows: dict[str, dict | None], tracks: dict[str, dict],
              session_rate: int | None) -> tuple[list[ImportPlan], list[str]]:
    """Check every placement and plan the imports. Raises TimelineRefused listing every problem.

    rows: sample_id -> catalog row (None = unknown id). tracks: name -> normalized track.
    """
    unknown = sorted({p.sample_id for p in placements if rows.get(p.sample_id) is None})
    if unknown:
        raise TimelineRefused("UNKNOWN_SAMPLE", f"Not in the catalog: {', '.join(unknown)}. "
                              "Use search_sample_catalog to find ids.")
    missing = sorted({rows[p.sample_id]["abs_path"] for p in placements if not rows[p.sample_id].get("exists")})
    if missing:
        raise TimelineRefused("MISSING_FILE", f"Files not found on disk: {'; '.join(missing)}. "
                              "Re-index with scripts/index_samples.py.")
    problems: list[str] = []
    stereo_mono: set[str] = set()
    for i, p in enumerate(placements):
        t = tracks.get(p.track)
        ch = rows[p.sample_id].get("channels")
        if t is None:
            problems.append(f"hit {i}: no track named '{p.track}'")
        elif t.get("type") != "audio":
            problems.append(f"hit {i}: '{p.track}' is a {t.get('type')} track, not audio")
        elif t.get("format") not in ("mono", "stereo"):
            problems.append(f"hit {i}: '{p.track}' is {t.get('format')}; only mono/stereo tracks")
        elif ch not in (1, 2):
            problems.append(f"hit {i}: {p.sample_id} has {ch} channels; only mono/stereo files")
        elif ch == 2 and t["format"] == "mono":
            problems.append(f"hit {i}: {p.sample_id} is stereo but '{p.track}' is mono")
        elif ch == 1 and t["format"] == "stereo":
            stereo_mono.add(p.sample_id)
    if problems:
        raise TimelineRefused("SPOT_REFUSED", "; ".join(problems))

    imports: list[ImportPlan] = []
    for sid in dict.fromkeys(p.sample_id for p in placements):
        row = rows[sid]
        rate = row.get("sample_rate")
        imports.append(ImportPlan(
            sample_id=sid, file=row["abs_path"],
            operation="convert" if rate and session_rate and rate != session_rate else "copy",
            sample_rate=rate, channels=row.get("channels"), copies=2 if sid in stereo_mono else 1))
    warnings = []
    if stereo_mono:
        warnings.append("Mono samples on stereo tracks are imported twice (one clip per side): "
                        + ", ".join(sorted(stereo_mono)))
    return imports, warnings


def _run_imports(client: "ProToolsClient", imports: list[ImportPlan], dest: str) -> None:
    """Import every planned copy; fill clip_ids / imported_as. Raises on any failure."""
    by_path = {_norm_path(i.file): i for i in imports}
    for copy in (1, 2):
        for op in ("copy", "convert"):
            files = [i.file for i in imports if i.operation == op and i.copies >= copy]
            if not files:
                continue
            resp = client.import_audio(files, IMPORT_OPS[op], dest)
            failures = resp.get("failure_list") or []
            for entry in resp.get("file_list") or []:
                plan = by_path.get(_norm_path(entry.get("original_input_path", "")))
                dst = (entry.get("destination_file_list") or [{}])[0]
                if plan is None or not dst.get("clip_id_list"):
                    continue
                plan.clip_ids.append(list(dst["clip_id_list"]))
                plan.imported_as.append(dst.get("file_path", ""))
            if failures:
                text = "; ".join(f"{f.get('file_path')}: {f.get('failure_message')}" for f in failures)
                raise RuntimeError(f"IMPORT_FAILED: {text}. Nothing was spotted.")
    short = [i.sample_id for i in imports if len(i.clip_ids) < i.copies]
    if short:
        raise RuntimeError(f"IMPORT_FAILED: no clips came back for {', '.join(short)}. Nothing was spotted.")


def _order_channels(clip_ids: list[str], names: dict[str, str]) -> list[str]:
    """Stereo clip pair in L, R order (by clip name suffix; import order is already L, R)."""
    if len(clip_ids) != 2:
        return clip_ids
    return sorted(clip_ids, key=lambda c: 1 if names.get(c, "").endswith(".R") else 0)


def spot_audio_hits(client: "ProToolsClient", placements: list[Placement], time_format: str = "bars_beats",
                    dry_run: bool = False, lookup: Callable[[str], dict | None] = catalog_mod.get) -> SpotResult:
    try:
        tl_type(time_format)
    except TimeFormatError as exc:
        raise TimelineRefused("BAD_TIME_FORMAT", str(exc)) from None
    if not placements:
        raise TimelineRefused("NO_PLACEMENTS", "Give at least one placement.")
    path = _session(client, mutating=not dry_run)
    info = client.session_info() or {}
    rate = info.get("sample_rate")
    rows = {sid: lookup(sid) for sid in dict.fromkeys(p.sample_id for p in placements)}
    tracks = {t["name"]: t for t in client.track_list()}
    imports, warnings = plan_spot(placements, rows, tracks, rate)
    conv = _converter(client)
    hits = []
    for i, p in enumerate(placements):
        samples = _to_samples(conv, p.position, time_format, f"hit {i} ({p.sample_id})")
        hits.append(HitResult(index=i, sample_id=p.sample_id, track=p.track,
                              position=normalize(p.position, time_format), samples=samples))
    result = SpotResult(mode=client.mode, dry_run=dry_run, ok=True, session_sample_rate=rate,
                        imports=imports, hits=hits, warnings=warnings)
    if dry_run:
        return result

    _run_imports(client, imports, str(Path(path).parent / "Audio Files"))
    names = {c.get("clip_id"): c.get("clip_full_name", "") for c in client.clip_list()}
    plan_by_id = {i.sample_id: i for i in imports}
    for hit in hits:
        plan = plan_by_id[hit.sample_id]
        if plan.channels == 2:
            clips = _order_channels(plan.clip_ids[0], names)
        elif tracks[hit.track]["format"] == "stereo":
            # One mono clip on a stereo track lands on the NEXT track (verified): use two copies.
            clips = [plan.clip_ids[0][0], plan.clip_ids[1][0]]
        else:
            clips = [plan.clip_ids[0][0]]
        try:
            client.run("SpotClipsByID", {
                "src_clips": clips, "dst_track_name": hit.track,
                "dst_location_data": {"location_type": "Start",
                                      "location": {"location": str(hit.samples), "time_type": "TLType_Samples"}}})
            sel = client.timeline_selection("TLType_Samples")
            hit.landed_samples = int(sel.get("in_time") or -1)
            selected = [t["name"] for t in client.track_list() if t.get("selected")]
            hit.landed_track = selected[0] if len(selected) == 1 else ", ".join(selected) or None
            hit.ok = hit.landed_samples == hit.samples and selected == [hit.track]
            if not hit.ok:
                hit.error = (f"landed at sample {hit.landed_samples} on {hit.landed_track}, "
                             f"expected {hit.samples} on {hit.track}")
        except Exception as exc:  # keep going: report each hit
            hit.ok, hit.error = False, str(exc)
    result.ok = all(h.ok for h in hits)
    return result

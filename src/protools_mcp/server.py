"""Layer 1: FastMCP server `protools` (stdio). No ptsl import here."""
from __future__ import annotations

import atexit
import threading

from fastmcp import FastMCP

from . import catalog, orchestrator, timeline
from .envelope import AuditAndErrors
from .schemas import (BitDepth, CatalogResult, CloseCurrent, EditOp, FileFormat, LayoutResult,
                      MarkerAction, MarkerResult, MarkerSpec, OnConflict, Placement, Position,
                      SampleRate, SampleRow, SelectionResult, SessionAction, SessionActionResult,
                      SessionOverview, SpotResult, TimeFormat, TrackGroup, UpdateResult,
                      HistoryAction, HistoryResult)

mcp = FastMCP(
    "protools",
    instructions=(
        "Controls Avid Pro Tools through PTSL. Call get_session_overview first to see the open "
        "session (sample rate, bit depth, counter format, tracks) before changing anything. "
        'Every change acts on the open session; in "test" mode only sandbox sessions can be changed. '
        "Only track deletion needs a confirm token. Errors are JSON {code, message, hint}."
    ),
)
mcp.add_middleware(AuditAndErrors())

_client = None
_client_lock = threading.Lock()


def get_client():
    """One ProToolsClient per server process, created on first use (lazy PTSL connect)."""
    global _client
    with _client_lock:
        if _client is None:
            from .ptsl_client import ProToolsClient  # keeps grpc out of import time
            _client = ProToolsClient()
        return _client


def _close_client() -> None:
    if _client is not None:
        _client.close()


atexit.register(_close_client)


@mcp.tool(annotations={"read_only_hint": True, "idempotent_hint": True, "open_world_hint": False})
def get_session_overview() -> SessionOverview:
    """Inspect the open Pro Tools session without changing it: name, path, sample rate,
    bit depth, main counter format, and every track (name, type, format, folder, flags).
    `session` is null when no session is open. `mode` is "test" (changes limited to the
    sandbox folder) or "live"."""
    return orchestrator.session_overview(get_client())


_CHANGES = {"read_only_hint": False, "destructive_hint": True, "open_world_hint": False}


@mcp.tool(annotations=_CHANGES)
def create_session(
    name: str,
    sample_rate: SampleRate = 48000,
    bit_depth: BitDepth = "24",
    file_format: FileFormat = "wav",
    interleaved: bool = True,
    location: str | None = None,
    close_current: CloseCurrent = "refuse",
) -> SessionActionResult:
    """Create a new blank Pro Tools session at <location>\\<name>\\<name>.ptx and open it.
    `location` defaults to the configured sessions folder. Never overwrites. Sample rate cannot
    be changed after creation, so confirm it with the user if unsure. If a session is already
    open, `close_current` must be "save" or "discard"; ask the user which."""
    args = dict(name=name, sample_rate=sample_rate, bit_depth=bit_depth, file_format=file_format,
                interleaved=interleaved, location=location, close_current=close_current)
    return orchestrator.create_session(get_client(), **args)


@mcp.tool(annotations=_CHANGES)
def create_session_from_template(
    name: str,
    template: str | None = None,
    template_group: str | None = None,
    template_name: str | None = None,
    sample_rate: SampleRate = 48000,
    bit_depth: BitDepth = "24",
    file_format: FileFormat = "wav",
    location: str | None = None,
    close_current: CloseCurrent = "refuse",
) -> SessionActionResult:
    """Create a new session from an installed Pro Tools template and open it. Give `template`
    (full path to a .ptxt under Documents\\Pro Tools\\Session Templates) or `template_group` +
    `template_name` (e.g. "Getting Started" + "Beats"). Other fields as in create_session."""
    args = dict(name=name, template=template, template_group=template_group,
                template_name=template_name, sample_rate=sample_rate, bit_depth=bit_depth,
                file_format=file_format, location=location, close_current=close_current)
    if not (template or template_name):
        raise orchestrator.SessionRefused(
            "INVALID_TEMPLATE",
            f"Name a template. Installed: {', '.join(orchestrator.list_templates())}")
    return orchestrator.create_session(get_client(), **args)


@mcp.tool(annotations=_CHANGES)
def manage_session(
    action: SessionAction,
    path: str | None = None,
    name: str | None = None,
    location: str | None = None,
    close_current: CloseCurrent = "refuse",
) -> SessionActionResult:
    """Open, save, save as, or close a Pro Tools session.
    open: `path` to a .ptx; if another session is open, `close_current` must be "save" or "discard".
    save: saves the open session. save_as: new `name` (and optional `location`, default the
    sessions folder); never overwrites, and audio files stay in the original session folder.
    close: `close_current` must be "save" or "discard".
    Opening a session can raise a dialog inside Pro Tools (for example missing plugins). The call
    then waits until someone clicks it: tell the user to look at Pro Tools."""
    args = dict(action=action, path=path, name=name, location=location, close_current=close_current)
    return orchestrator.manage_session(get_client(), **args)


@mcp.tool(annotations={"read_only_hint": False, "destructive_hint": False, "open_world_hint": False})
def build_track_layout(
    groups: list[TrackGroup],
    dry_run: bool = False,
    on_conflict: OnConflict = "fail",
) -> LayoutResult:
    """Build many tracks in one call, in the order given. Each group: `name` (exact name, or the
    prefix when count > 1: "Audio" x10 -> "Audio 01".."Audio 10"), `type` (audio, aux, instrument,
    midi, master, routing_folder, basic_folder), `format` (mono/stereo), optional `color` (name like
    "red"/"blue" or "#RRGGBB"; mapped to the nearest Pro Tools palette colour), `timebase`, and
    `folder` (put the tracks inside a folder track listed earlier in this call or already in the
    session). If any name already exists nothing is created and the conflicts are returned, unless
    on_conflict="suffix" (adds "_2", "_3"...). dry_run=true returns the exact plan without changing
    anything. Pro Tools scripting cannot route outputs or set inputs: tracks in a routing folder
    still play to the main output, and `warnings` tells the user what to set by hand. Pass the
    warnings on to the user."""
    return orchestrator.build_track_layout(get_client(), groups, dry_run=dry_run, on_conflict=on_conflict)


@mcp.tool(annotations=_CHANGES)
def update_tracks(
    names: list[str],
    mute: bool | None = None,
    solo: bool | None = None,
    hidden: bool | None = None,
    inactive: bool | None = None,
    record_arm: bool | None = None,
    delete: bool = False,
    confirm_token: str | None = None,
    dry_run: bool = False,
) -> UpdateResult:
    """Change tracks by exact name (case matters): set mute, solo, hidden, inactive and/or
    record_arm to true/false. Any unknown name fails the whole call and nothing changes.
    Delete is two steps and cannot be undone: call with delete=true (no token) to get a `plan` and
    `confirm_token`; show the plan to the user and get a yes; then call again with the same names,
    delete=true and the token. The token works once, for 5 minutes, only if no tracks changed.
    dry_run=true returns the planned calls without changing anything (and issues no token)."""
    return orchestrator.update_tracks(get_client(), names, mute=mute, solo=solo, hidden=hidden,
                                      inactive=inactive, record_arm=record_arm, delete=delete,
                                      confirm_token=confirm_token, dry_run=dry_run)


# ---------------------------------------------------------------- Phase 4B

@mcp.tool(annotations={"read_only_hint": True, "idempotent_hint": True, "open_world_hint": False})
def search_sample_catalog(
    query: str | None = None,
    tags: list[str] | None = None,
    folder: str | None = None,
    min_dur: float | None = None,
    max_dur: float | None = None,
    channels: int | None = None,
    sample_rate: int | None = None,
    limit: int = 20,
) -> CatalogResult:
    """Search the local sound library index (no Pro Tools needed). Every word of `query` and every
    tag must match (tag hits rank first, then file name, then folder). `folder` filters by a part of
    the folder path; durations are seconds; channels 1 = mono, 2 = stereo. Returns ids for
    spot_audio_hits. `exists` false means the file moved: re-index before spotting it."""
    args = dict(query=query, tags=tags, folder=folder, min_dur=min_dur, max_dur=max_dur,
                channels=channels, sample_rate=sample_rate, limit=limit)
    rows = catalog.search(**args)
    return CatalogResult(count=len(rows), samples=[SampleRow(**r) for r in rows])


@mcp.tool(annotations=_CHANGES)
def manage_markers(
    action: MarkerAction = "list",
    markers: list[MarkerSpec] | None = None,
    time_format: TimeFormat = "bars_beats",
    dry_run: bool = False,
) -> MarkerResult:
    """List, create or edit markers (memory locations). Positions use `time_format`:
    bars_beats "9|1|000" (bar|beat|ticks, 960 ticks per beat; such markers follow tempo changes),
    timecode "01:00:02:00" (session timecode) or samples. create: each marker needs `name` and
    `position`; names must be new. edit: pick a marker by `number` (or unique `name`) and give
    `position`, `new_name` and/or `comments`. Results show each marker's position and sample."""
    return timeline.manage_markers(get_client(), action, markers, time_format, dry_run)


@mcp.tool(annotations=_CHANGES)
def set_selection_and_edit(
    tracks: list[str],
    start: Position,
    end: Position,
    time_format: TimeFormat = "bars_beats",
    edit: EditOp = "none",
    repeat_count: int = 1,
    fade_preset: str | None = None,
    dry_run: bool = False,
) -> SelectionResult:
    """Select a time range on the named tracks (exact names), then optionally edit it:
    duplicate (copy right after the range), repeat (`repeat_count` copies), consolidate (render the
    range into one clip) or fades (apply a Pro Tools batch fade preset by name, e.g. "Only New
    Fades"; unknown names are refused with the list). Returns the selection afterwards."""
    args = dict(tracks=tracks, start=start, end=end, time_format=time_format, edit=edit,
                repeat_count=repeat_count, fade_preset=fade_preset, dry_run=dry_run)
    return timeline.set_selection_and_edit(get_client(), **args)


@mcp.tool(annotations={"read_only_hint": False, "destructive_hint": False, "open_world_hint": False})
def spot_audio_hits(
    placements: list[Placement],
    time_format: TimeFormat = "bars_beats",
    dry_run: bool = False,
) -> SpotResult:
    """Place library samples on audio tracks at exact positions. Each placement: `sample_id` (from
    search_sample_catalog), `track` (exact audio track name), `position` (clip start in
    `time_format`). Each file is copied once into the session's Audio Files (converted to the
    session sample rate if needed), then spotted; every hit is read back and `ok` says whether it
    landed at the exact sample on the right track. Unknown ids, missing files, unknown tracks and
    stereo files on mono tracks fail the whole batch before anything changes. dry_run=true returns
    the plan (imports, conversions, sample position per hit) without changing anything."""
    return timeline.spot_audio_hits(get_client(), placements, time_format, dry_run)


@mcp.tool(annotations=_CHANGES)
def session_history(action: HistoryAction, steps: int = 1) -> HistoryResult:
    """Undo or redo `steps` entries of Pro Tools' edit history; `operations` names what moved.
    The history holds clip edits (spot, duplicate...) and markers (a new marker takes 2 steps).
    Track create, delete and mute are NOT in it: deleted tracks cannot be brought back, and undo
    after a track change reverts the edit before it instead (which can also roll that change back).
    The history includes the user's own edits, so undo only what you know you did, or ask."""
    return orchestrator.session_history(get_client(), action, steps)


def main() -> None:
    mcp.run(transport="stdio", show_banner=False)


if __name__ == "__main__":
    main()

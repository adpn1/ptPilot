"""Pydantic request/response models with human-readable values."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class SessionInfo(BaseModel):
    name: str
    path: str | None = Field(None, description="Full path of the open .ptx")
    sample_rate: int | None = Field(None, description="Hz, e.g. 48000")
    bit_depth: str | None = Field(None, description='"16-bit", "24-bit" or "32-bit float"')
    counter_format: str | None = Field(
        None, description='Main counter: "Bars|Beats", "Min:Sec", "Timecode", "Feet+Frames" or "Samples"')


class TrackSummary(BaseModel):
    index: int | None = None
    name: str
    type: str = Field(description='e.g. "audio", "aux", "instrument", "midi", "routing_folder", "basic_folder"')
    format: str = Field(description='e.g. "mono", "stereo", "5.1"')
    folder: str | None = Field(None, description="Parent folder track name, if any")
    hidden: bool = False
    inactive: bool = False
    muted: bool = False


SampleRate = Literal[44100, 48000, 88200, 96000, 192000]
BitDepth = Literal["16", "24", "32_float"]
FileFormat = Literal["wav", "aiff"]
CloseCurrent = Literal["refuse", "save", "discard"]
SessionAction = Literal["open", "save", "save_as", "close"]


class SessionActionResult(BaseModel):
    action: str = Field(description='"create", "open", "save", "save_as" or "close"')
    mode: Literal["test", "live"]
    session: SessionInfo | None = Field(None, description="Session open after the action; null after close")
    closed_previous: str | None = Field(None, description="Path of a session closed to do this")


class SessionOverview(BaseModel):
    mode: Literal["test", "live"]
    ptsl_version: int | None = None
    session: SessionInfo | None = Field(None, description="null when no session is open")
    track_count: int = 0
    tracks: list[TrackSummary] = Field(default_factory=list)


# ---------------------------------------------------------------- tracks (Phase 3)
# Human value -> PTSL JSON enum name. Every name verified in ptsl.PTSL_pb2 and live on PT 2026.R1.1
# (tests/test_layout.py checks them against PTSL_pb2).

TRACK_TYPE_ARGS = {
    "audio": "TT_Audio", "aux": "TT_Aux", "instrument": "TT_Instrument", "midi": "TT_Midi",
    "master": "TT_Master", "routing_folder": "TT_RoutingFolder", "basic_folder": "TT_BasicFolder",
}
TRACK_FORMAT_ARGS = {"mono": "TF_Mono", "stereo": "TF_Stereo", "none": "TF_None"}
TIMEBASE_ARGS = {"samples": "TTB_Samples", "ticks": "TTB_Ticks"}
# Pro Tools ignores the format of these (they come out as "none"); routing folders need one.
FORMATLESS_TYPES = {"midi", "basic_folder"}
FOLDER_TYPES = {"routing_folder", "basic_folder"}
RECORDABLE_TYPES = {"audio", "midi", "instrument"}

TrackType = Literal["audio", "aux", "instrument", "midi", "master", "routing_folder", "basic_folder"]
TrackFormat = Literal["mono", "stereo"]
Timebase = Literal["samples", "ticks"]
OnConflict = Literal["fail", "suffix"]


class TrackGroup(BaseModel):
    name: str
    count: int = Field(1, ge=1, le=128)
    type: TrackType = "audio"
    format: TrackFormat = "stereo"
    color: str | None = None
    timebase: Timebase | None = None
    zero_pad: bool = True
    folder: str | None = None


class LayoutAction(BaseModel):
    step: str = Field(description='"create", "rename", "color" or "timebase"')
    command: str
    body: dict


class LayoutResult(BaseModel):
    mode: Literal["test", "live"]
    dry_run: bool
    created: list[str] = Field(default_factory=list, description="Final track names, in creation order")
    renamed_for_conflict: dict[str, str] = Field(
        default_factory=dict, description='on_conflict="suffix": requested name -> name used')
    actions: list[LayoutAction] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class TrackState(BaseModel):
    name: str
    type: str
    muted: bool = False
    soloed: bool = False
    hidden: bool = False
    inactive: bool = False
    record_armed: bool = False


class UpdateResult(BaseModel):
    mode: Literal["test", "live"]
    dry_run: bool = False
    actions: list["LayoutAction"] = Field(default_factory=list, description="dry_run and delete plan: PTSL calls")
    applied: list[str] = Field(default_factory=list, description="What was changed")
    tracks: list[TrackState] = Field(default_factory=list, description="State read back after the change")
    deleted: list[str] = Field(default_factory=list)
    plan: str | None = Field(None, description="Delete step 1: what will happen. Show it to the user.")
    confirm_token: str | None = Field(None, description="Delete step 1: pass back with the same names to delete")
    expires_in_s: int | None = None


# ---------------------------------------------------------------- history (Phase 5)

HistoryAction = Literal["undo", "redo"]


class HistoryResult(BaseModel):
    mode: Literal["test", "live"]
    action: str
    steps_done: int
    operations: list[str] = Field(default_factory=list, description="Pro Tools history entries undone/redone")
    warnings: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------- timeline (Phase 4B)

TimeFormat = Literal["bars_beats", "timecode", "samples"]
Position = str | int
MarkerAction = Literal["list", "create", "edit"]
EditOp = Literal["none", "duplicate", "repeat", "consolidate", "fades"]


class MarkerSpec(BaseModel):
    name: str
    position: Position | None = None
    number: int | None = Field(None, ge=1)
    new_name: str | None = None
    comments: str | None = None


class Marker(BaseModel):
    number: int
    name: str
    position: str = Field(description="In the requested time_format")
    samples: int
    kind: str = Field(description='"marker" or "selection"')
    end_position: str | None = Field(None, description="Selection memory locations only")
    comments: str = ""


class MarkerResult(BaseModel):
    mode: Literal["test", "live"]
    action: str
    dry_run: bool = False
    time_format: str
    markers: list[Marker] = Field(default_factory=list, description="list: all; create/edit: the ones touched")
    actions: list[LayoutAction] = Field(default_factory=list, description="PTSL calls (planned for dry_run)")


class SelectionResult(BaseModel):
    mode: Literal["test", "live"]
    dry_run: bool = False
    tracks: list[str]
    time_format: str
    start: str
    end: str
    start_samples: int
    end_samples: int
    edit: str
    actions: list[LayoutAction] = Field(default_factory=list)
    selection_after: dict | None = Field(
        None, description="Timeline selection after the edit: start/end in time_format and samples")
    warnings: list[str] = Field(default_factory=list)


class Placement(BaseModel):
    sample_id: str
    track: str
    position: Position


class ImportPlan(BaseModel):
    sample_id: str
    file: str
    operation: str = Field(description='"copy" (rates match) or "convert" (to the session rate)')
    sample_rate: int | None = None
    channels: int | None = None
    copies: int = Field(1, description="2 when a mono file goes on a stereo track (one clip per side)")
    clip_ids: list[list[str]] = Field(default_factory=list, description="Per copy, after import")
    imported_as: list[str] = Field(default_factory=list, description="Files written into Audio Files")


class HitResult(BaseModel):
    index: int
    sample_id: str
    track: str
    position: str
    samples: int
    ok: bool | None = Field(None, description="null in a dry run")
    landed_samples: int | None = None
    landed_track: str | None = None
    error: str | None = None


class SpotResult(BaseModel):
    mode: Literal["test", "live"]
    dry_run: bool
    ok: bool
    session_sample_rate: int | None = None
    imports: list[ImportPlan] = Field(default_factory=list)
    hits: list[HitResult] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class SampleRow(BaseModel):
    id: str
    filename: str
    abs_path: str
    tags: list[str] = Field(default_factory=list)
    duration_sec: float | None = None
    sample_rate: int | None = None
    channels: int | None = None
    exists: bool = True


class CatalogResult(BaseModel):
    count: int
    samples: list[SampleRow] = Field(default_factory=list)

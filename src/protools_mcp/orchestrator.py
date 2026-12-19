"""Layer 2: turns tool requests into ProToolsClient call sequences and shapes the results.

No ptsl / grpc imports here: only ProToolsClient's plain-Python methods.

Rule for every session change: run all checks first, then touch Pro Tools. A request that is
going to fail must never close the session the user has open. An open session is always closed
explicitly (CloseSession) before create/open, so Pro Tools has no reason to show a dialog.
"""
from __future__ import annotations

import os
import re
import secrets
import time
from pathlib import Path
from typing import TYPE_CHECKING

from .schemas import SessionActionResult, SessionInfo, SessionOverview, TrackSummary
from .schemas import (FOLDER_TYPES, FORMATLESS_TYPES, RECORDABLE_TYPES, TIMEBASE_ARGS,
                      TRACK_FORMAT_ARGS, TRACK_TYPE_ARGS, LayoutAction, LayoutResult, TrackGroup,
                      TrackState, UpdateResult, HistoryResult)

if TYPE_CHECKING:
    from .ptsl_client import ProToolsClient

TEMPLATES_ROOT = Path.home() / "Documents" / "Pro Tools" / "Session Templates"
_BAD_NAME_CHARS = set('<>:"/\\|?*')


class SessionRefused(RuntimeError):
    """A session request was refused before anything changed. The message starts with `code`."""

    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(f"{code}: {message}")


def session_overview(client: "ProToolsClient") -> SessionOverview:
    """Read-only snapshot: mode, PTSL version, session facts, tracks. Never mutates."""
    client.connect()
    info = client.session_info()
    tracks = client.track_list() if info is not None else []
    return SessionOverview(
        mode=client.mode,
        ptsl_version=client.ptsl_version,
        session=SessionInfo(**info) if info is not None else None,
        track_count=len(tracks),
        tracks=[
            TrackSummary(
                index=t.get("index"),
                name=t.get("name", ""),
                type=t.get("type", "unknown"),
                format=t.get("format", "unknown"),
                folder=t.get("parent_folder"),
                hidden=bool(t.get("hidden")),
                inactive=bool(t.get("inactive")),
                muted=bool(t.get("muted")),
            )
            for t in tracks
        ],
    )


# ---------------------------------------------------------------- session lifecycle

def create_session(client: "ProToolsClient", *, name: str, location: str | None = None,
                   sample_rate: int = 48000, bit_depth: str = "24", file_format: str = "wav",
                   interleaved: bool = True, close_current: str = "refuse",
                   template: str | None = None, template_group: str | None = None,
                   template_name: str | None = None) -> SessionActionResult:
    """Blank session, or from a template when `template` / `template_name` is given."""
    if template or template_name or template_group:
        template_group, template_name = resolve_template(template, template_group, template_name)
    folder, ptx = _new_session_paths(client, name, location)
    _check_target(client, ptx)
    open_path = _check_open_session(client, close_current)

    folder.parent.mkdir(parents=True, exist_ok=True)
    closed = _close_open(client, open_path, close_current)
    client.create_session(name, str(folder.parent), sample_rate=sample_rate, bit_depth=bit_depth,
                          file_format=file_format, interleaved=interleaved,
                          template_group=template_group, template_name=template_name)
    return _result(client, "create", expect=ptx, closed=closed)


def manage_session(client: "ProToolsClient", *, action: str, path: str | None = None,
                   name: str | None = None, location: str | None = None,
                   close_current: str = "refuse") -> SessionActionResult:
    if action == "open":
        return _open(client, path, close_current)
    if action == "save_as":
        return _save_as(client, name, location)
    open_path = client.session_path()
    if open_path is None:
        raise SessionRefused("NO_SESSION_OPEN", f"There is no open session to {action}.")
    _check_open_in_sandbox(client, open_path)
    if action == "save":
        client.save_session()
        return _result(client, "save", expect=Path(open_path))
    if close_current == "refuse":
        raise SessionRefused(
            "CLOSE_NEEDS_CHOICE",
            f"'{open_path}' is open. Say close_current='save' or 'discard' to close it.")
    closed = _close_open(client, open_path, close_current)
    return _result(client, "close", expect=None, closed=closed)


def _open(client: "ProToolsClient", path: str | None, close_current: str) -> SessionActionResult:
    if not path:
        raise SessionRefused("INVALID_PATH", "action='open' needs `path` to a .ptx file.")
    ptx = _absolute(path)
    if ptx.suffix.lower() != ".ptx" or not ptx.is_file():
        raise SessionRefused("INVALID_PATH", f"'{ptx}' is not an existing .ptx file.")
    _check_target(client, ptx)
    current = client.session_path()
    if current and _same_path(current, ptx):
        return _result(client, "open", expect=ptx)  # already open: nothing to do
    open_path = _check_open_session(client, close_current)
    closed = _close_open(client, open_path, close_current)
    client.open_session(str(ptx))
    return _result(client, "open", expect=ptx, closed=closed)


def _save_as(client: "ProToolsClient", name: str | None, location: str | None) -> SessionActionResult:
    if not name:
        raise SessionRefused("INVALID_NAME", "action='save_as' needs `name`.")
    folder, ptx = _new_session_paths(client, name, location)
    _check_target(client, ptx)
    open_path = client.session_path()
    if open_path is None:
        raise SessionRefused("NO_SESSION_OPEN", "There is no open session to save.")
    _check_open_in_sandbox(client, open_path)
    folder.mkdir(parents=True)
    try:
        client.save_session_as(name, str(folder.parent))
    except Exception:
        if not any(folder.iterdir()):
            folder.rmdir()  # leave the name free for a retry
        raise
    return _result(client, "save_as", expect=ptx)


def resolve_template(template: str | None, group: str | None, name: str | None) -> tuple[str, str]:
    """A .ptxt path, or group + name, -> (group, name) as Pro Tools knows installed templates."""
    if template:
        file = _absolute(template)
        if file.suffix.lower() != ".ptxt" or not _same_path(file.parent.parent, TEMPLATES_ROOT):
            raise SessionRefused(
                "INVALID_TEMPLATE",
                f"Pro Tools only takes installed templates: '{TEMPLATES_ROOT}\\<group>\\<name>.ptxt'.")
        group, name = file.parent.name, file.stem
    if not group or not name:
        raise SessionRefused("INVALID_TEMPLATE", "Give `template` (a .ptxt path) or group and name.")
    if not (TEMPLATES_ROOT / group / f"{name}.ptxt").is_file():
        raise SessionRefused(
            "INVALID_TEMPLATE", f"No template '{group}/{name}'. Installed: {', '.join(list_templates())}")
    return group, name


def list_templates() -> list[str]:
    return sorted(f"{p.parent.name}/{p.stem}" for p in TEMPLATES_ROOT.glob("*/*.ptxt"))


# ---------------------------------------------------------------- checks

def _absolute(path: str) -> Path:
    p = Path(path)
    if not p.is_absolute():
        raise SessionRefused("INVALID_PATH", f"'{path}' is not an absolute path.")
    return p.resolve()


def _same_path(a: str | Path, b: str | Path) -> bool:
    return os.path.normcase(str(Path(a).resolve())) == os.path.normcase(str(Path(b).resolve()))


def _new_session_paths(client: "ProToolsClient", name: str, location: str | None) -> tuple[Path, Path]:
    """(session folder, .ptx path) for a new session. Refuses to reuse anything that exists."""
    if (not name or name != name.strip() or name.endswith(".")
            or _BAD_NAME_CHARS & set(name) or any(ord(ch) < 32 for ch in name)):
        raise SessionRefused("INVALID_NAME", f"'{name}' is not usable as a session folder name.")
    base = _absolute(location or client.settings.sessions_root)
    folder = base / name
    ptx = folder / f"{name}.ptx"
    if folder.exists():
        raise SessionRefused("ALREADY_EXISTS", f"'{folder}' already exists. Pick another name or location.")
    return folder, ptx


def _check_target(client: "ProToolsClient", target: Path) -> None:
    if client.mode != "live" and not client.in_sandbox(target):
        raise SessionRefused(
            "SANDBOX_VIOLATION",
            f"Test mode: '{target}' is outside the sandbox '{client.settings.sandbox_root}'.")


def _check_open_in_sandbox(client: "ProToolsClient", open_path: str) -> None:
    if client.mode != "live" and not client.in_sandbox(open_path):
        raise SessionRefused(
            "NON_SANDBOX_SESSION_OPEN",
            f"Test mode: '{open_path}' is open and is not a sandbox session. Ask the user to save "
            "and close it. Do not work around this.")


def _check_open_session(client: "ProToolsClient", close_current: str) -> str | None:
    """Before create/open: path of the open session (None if none), or refuse."""
    open_path = client.session_path()
    if open_path is None:
        return None
    _check_open_in_sandbox(client, open_path)
    if close_current == "refuse":
        raise SessionRefused(
            "SESSION_ALREADY_OPEN",
            f"'{open_path}' is open. Say close_current='save' or 'discard', or close it first.")
    return open_path


def _close_open(client: "ProToolsClient", open_path: str | None, close_current: str) -> str | None:
    if open_path is None:
        return None
    client.close_session(save=close_current == "save")
    return open_path


def _result(client: "ProToolsClient", action: str, *, expect: Path | None,
            closed: str | None = None) -> SessionActionResult:
    """Read back what Pro Tools has open and make sure it is what the action should leave."""
    info = client.session_info()
    path = info["path"] if info else None
    ok = path is None if expect is None else path is not None and _same_path(path, expect)
    if not ok:
        raise RuntimeError(f"UNEXPECTED_STATE: after {action}, expected '{expect}' open, found '{path}'.")
    return SessionActionResult(action=action, mode=client.mode, closed_previous=closed,
                               session=SessionInfo(**info) if info else None)


# ---------------------------------------------------------------- tracks (Phase 3)
# Verified on PT 2026.R1.1 (see PTSL_FACTS.md "Tracks"):
#  - CreateNewTracks count>1 names "<name> 1".."<name> N" (numbering continues past existing ones);
#    count 1 uses the name as is, or "<name> 1" if taken. So we create under unique temp names and
#    rename to the final names.
#  - RenameTargetTrack onto an existing name returns OK but does nothing: always read back.
#  - Insertion point TIPoint_Last + a folder track name puts the new track inside that folder.
#  - Output routing is impossible: CreateSignalPath refuses buses ("not yet implemented") and no
#    command lists signal-path ids, so SetTrackMainOutputAssignments has no usable target. Tracks in
#    a routing folder still play to the main output; the result says so.
#  - Set* state commands skip unknown names silently; DeleteTracks deletes the known ones. So every
#    name is checked against GetTrackList first. Undo does not bring deleted tracks back.


TEMP_PREFIX = "ptmcp_tmp_"

DEFAULT_COLORS = {
    "red": "#E0201B", "orange": "#F08020", "yellow": "#E8D020", "green": "#30C030",
    "lime": "#90E020", "teal": "#20A090", "cyan": "#20C0E0", "blue": "#2060F0",
    "navy": "#102080", "purple": "#8030E0", "violet": "#6020F0", "magenta": "#D020C0",
    "pink": "#F060A0", "brown": "#7A4A10", "olive": "#707010", "maroon": "#701010",
}


class TrackRefused(SessionRefused):
    """A track request was refused before anything changed."""

    def __init__(self, code: str, message: str, names: list[str] | None = None):
        self.names = names or []
        super().__init__(code, message)


def _check_track_name(name: str) -> None:
    if not name or name != name.strip() or any(ord(ch) < 32 for ch in name) or len(name) > 128:
        raise TrackRefused("INVALID_NAME", f"'{name}' is not usable as a track name.", [name])


def group_names(group: TrackGroup) -> list[str]:
    """Final names for a group: the name itself for count 1, else '<name> 01'.. (or '<name> 1'..)."""
    if group.count == 1:
        return [group.name]
    width = max(2, len(str(group.count))) if group.zero_pad else 1
    return [f"{group.name} {i:0{width}d}" for i in range(1, group.count + 1)]


def temp_names(index: int, count: int) -> list[str]:
    """Names Pro Tools gives a CreateNewTracks batch made under the temp name for group `index`."""
    base = f"{TEMP_PREFIX}{index}"
    return [base] if count == 1 else [f"{base} {i}" for i in range(1, count + 1)]


def _hex_rgb(color: str) -> tuple[int, int, int]:
    h = color.lstrip("#")[-6:]
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def resolve_color(color: str, color_map: dict | None = None) -> str:
    """Colour name or '#RRGGBB' -> '#RRGGBB'. Names from settings `color_map` override defaults."""
    names = {**DEFAULT_COLORS, **{k.lower(): v for k, v in (color_map or {}).items()}}
    value = names.get(color.strip().lower(), color.strip())
    if not re.fullmatch(r"#[0-9A-Fa-f]{6}", value):
        raise TrackRefused("UNKNOWN_COLOR",
                           f"'{color}' is not a colour name or #RRGGBB. Names: {', '.join(sorted(names))}")
    return value.upper()


def nearest_palette_index(color: str, palette: list[str]) -> int:
    """1-based index (as SetTrackColor wants) of the palette entry closest to `color` ('redmean')."""
    if not palette:
        raise RuntimeError("Pro Tools returned an empty colour palette.")
    r1, g1, b1 = _hex_rgb(color)

    def dist(entry: str) -> float:
        r2, g2, b2 = _hex_rgb(entry)
        rm = (r1 + r2) / 2
        return (2 + rm / 256) * (r1 - r2) ** 2 + 4 * (g1 - g2) ** 2 + (2 + (255 - rm) / 256) * (b1 - b2) ** 2

    return min(range(len(palette)), key=lambda i: (dist(palette[i]), i)) + 1


def plan_layout(groups: list[TrackGroup], existing: list[dict], palette: list[str], *,
                on_conflict: str = "fail", color_map: dict | None = None) -> LayoutResult:
    """Pure planner: the exact PTSL action list for `groups` against the `existing` track list.

    Order: create each group in the given order (a folder must come before tracks that go in it),
    then renames to the final names, then colours. Timebase is set at creation. No routing actions:
    PTSL cannot route outputs (see module notes); warnings say so.
    """
    if not groups:
        raise TrackRefused("EMPTY_LAYOUT", "Give at least one group.")
    taken = {t["name"].casefold(): t for t in existing}
    if any(n.startswith(TEMP_PREFIX) for n in taken):
        raise TrackRefused("TEMP_NAME_IN_USE", f"A track named '{TEMP_PREFIX}...' already exists; rename it first.")

    # 1. final names, duplicates inside the batch, collisions with the session
    finals: list[list[str]] = []
    for g in groups:
        _check_track_name(g.name)
        finals.append(group_names(g))
    flat = [n for names in finals for n in names]
    seen: set[str] = set()
    dupes = sorted({n for n in flat if n.casefold() in seen or seen.add(n.casefold())})
    if dupes:
        raise TrackRefused("DUPLICATE_NAMES", f"The layout repeats these names: {', '.join(dupes)}", dupes)
    conflicts = [n for n in flat if n.casefold() in taken]
    renamed: dict[str, str] = {}
    if conflicts and on_conflict != "suffix":
        raise TrackRefused(
            "NAME_COLLISION",
            f"These tracks already exist: {', '.join(conflicts)}. Nothing was created. Pick other "
            "names or call again with on_conflict='suffix'.", conflicts)
    used = set(taken) | {n.casefold() for n in flat}
    for gi, names in enumerate(finals):
        for i, name in enumerate(names):
            if name.casefold() in taken:
                k = 2
                while f"{name}_{k}".casefold() in used:
                    k += 1
                new = f"{name}_{k}"
                used.add(new.casefold())
                renamed[name] = new
                names[i] = new

    # 2. folders: a group's folder is an earlier folder group of this call, or an existing folder
    batch_folders: dict[str, int] = {}
    warnings: list[str] = []
    routing_members: dict[str, list[str]] = {}
    for gi, g in enumerate(groups):
        if g.folder is not None:
            key = g.folder.casefold()
            if key in batch_folders:
                target_type = groups[batch_folders[key]].type
            elif key in taken and taken[key].get("type") in FOLDER_TYPES:
                target_type = taken[key]["type"]
            else:
                raise TrackRefused(
                    "UNKNOWN_FOLDER",
                    f"Folder '{g.folder}' for '{g.name}' is neither an existing folder track nor a "
                    "routing_folder/basic_folder group listed before it.", [g.folder])
            if target_type == "routing_folder":
                routing_members.setdefault(g.folder, []).extend(finals[gi])
        if g.type in FOLDER_TYPES and g.count == 1:
            batch_folders[g.name.casefold()] = gi

    # 3. actions
    actions: list[LayoutAction] = []
    current: dict[str, str] = {}  # folder name (as the user wrote it) -> name it has at create time
    for gi, g in enumerate(groups):
        tmp = temp_names(gi, g.count)
        fmt = "none" if g.type in FORMATLESS_TYPES else g.format
        tb = g.timebase or ("ticks" if g.type in ("midi", "instrument") else "samples")
        body = {"number_of_tracks": g.count, "track_name": f"{TEMP_PREFIX}{gi}",
                "track_format": TRACK_FORMAT_ARGS[fmt], "track_type": TRACK_TYPE_ARGS[g.type],
                "track_timebase": TIMEBASE_ARGS[tb],
                "insertion_point_position": "TIPoint_Last"}
        if g.folder is not None:
            key = g.folder.casefold()
            body["insertion_point_track_name"] = current.get(key) or taken[key]["name"]
        actions.append(LayoutAction(step="create", command="CreateNewTracks", body=body))
        if g.type in FOLDER_TYPES and g.count == 1:
            current[g.name.casefold()] = tmp[0]
    for gi, g in enumerate(groups):
        for old, new in zip(temp_names(gi, g.count), finals[gi]):
            actions.append(LayoutAction(step="rename", command="RenameTargetTrack",
                                        body={"current_name": old, "new_name": new}))
    for gi, g in enumerate(groups):
        if g.color is not None:
            index = nearest_palette_index(resolve_color(g.color, color_map), palette)
            actions.append(LayoutAction(step="color", command="SetTrackColor",
                                        body={"track_names": finals[gi], "color_index": index}))

    for folder, members in routing_members.items():
        warnings.append(
            f"Routing: {', '.join(members)} {'is' if len(members) == 1 else 'are'} inside routing folder "
            f"'{folder}' but still {'plays' if len(members) == 1 else 'play'} to the main output. Pro Tools "
            "2026 scripting cannot create buses or set outputs. In Pro Tools, set the output to "
            f"'{folder}' (or a bus feeding it).")
    for gi, g in enumerate(groups):
        if g.type == "aux":
            warnings.append(f"Aux '{', '.join(finals[gi])}': input left unassigned (no PTSL command sets inputs).")
    for old, new in renamed.items():
        warnings.append(f"'{old}' already existed; created '{new}' instead.")
    return LayoutResult(mode="test", dry_run=True, created=flat_names(finals),
                        renamed_for_conflict=renamed, actions=actions, warnings=warnings)


def flat_names(finals: list[list[str]]) -> list[str]:
    return [n for names in finals for n in names]


def _open_session_for_tracks(client: "ProToolsClient", mutating: bool) -> str:
    client.connect()
    path = client.session_path()
    if path is None:
        raise TrackRefused("NO_SESSION_OPEN", "Open a session first.")
    if mutating:
        _check_open_in_sandbox(client, path)
    return path


def build_track_layout(client: "ProToolsClient", groups: list[TrackGroup], *, dry_run: bool = False,
                       on_conflict: str = "fail") -> LayoutResult:
    _open_session_for_tracks(client, mutating=not dry_run)
    existing = client.track_list()
    palette = client.color_palette() if any(g.color for g in groups) else []
    plan = plan_layout(groups, existing, palette, on_conflict=on_conflict,
                       color_map=client.settings.color_map)
    plan.mode = client.mode
    if dry_run:
        return plan

    actual: dict[str, str] = {}  # predicted temp name -> name Pro Tools really gave
    done: list[str] = []
    try:
        for action in plan.actions:
            body = dict(action.body)
            if action.step == "create":
                if "insertion_point_track_name" in body:
                    body["insertion_point_track_name"] = actual.get(body["insertion_point_track_name"],
                                                                    body["insertion_point_track_name"])
                gi = int(body["track_name"].removeprefix(TEMP_PREFIX))
                predicted = temp_names(gi, body["number_of_tracks"])
                got = list((client.run(action.command, body) or {}).get("created_track_names") or [])
                if len(got) != len(predicted):
                    raise RuntimeError(f"CreateNewTracks made {got}, expected {len(predicted)} tracks.")
                actual.update(zip(predicted, got))
                done.extend(got)
            elif action.step == "rename":
                body["current_name"] = actual.get(body["current_name"], body["current_name"])
                if body["current_name"] != body["new_name"]:
                    client.run(action.command, body)
            else:
                client.run(action.command, body)
    except Exception as exc:
        raise RuntimeError(
            f"PARTIAL_LAYOUT: {exc}. Tracks made before the failure (may still have temp names): "
            f"{', '.join(done) or 'none'}. Check with get_session_overview.") from exc

    names_now = {t["name"] for t in client.track_list()}
    missing = [n for n in plan.created if n not in names_now]
    if missing:
        plan.warnings.append(f"After the build these names are missing (rename failed?): {', '.join(missing)}")
    plan.dry_run = False
    return plan


# ---------------------------------------------------------------- update / delete

STATE_COMMANDS = {  # applied in this order (inactive last, so other changes land while active)
    "mute": "SetTrackMuteState", "solo": "SetTrackSoloState",
    "record_arm": "SetTrackRecordEnableState", "hidden": "SetTrackHiddenState",
    "inactive": "SetTrackInactiveState",
}
TOKEN_TTL_S = 300


class ConfirmTokens:
    """Single-use delete tokens bound to session path + track names + the track list fingerprint."""

    def __init__(self, ttl: float = TOKEN_TTL_S, clock=time.monotonic):
        self.ttl, self.clock = ttl, clock
        self._tokens: dict[str, tuple[float, str, tuple[str, ...], str]] = {}

    def issue(self, session_path: str, names: list[str], fingerprint: str) -> str:
        now = self.clock()
        self._tokens = {k: v for k, v in self._tokens.items() if v[0] > now}
        token = secrets.token_urlsafe(12)
        self._tokens[token] = (now + self.ttl, os.path.normcase(session_path), tuple(sorted(names)), fingerprint)
        return token

    def redeem(self, token: str, session_path: str, names: list[str], fingerprint: str) -> None:
        entry = self._tokens.pop(token, None)  # single use, even when the check below fails
        if entry is None:
            raise TrackRefused("CONFIRM_TOKEN_REQUIRED", "Unknown or already used confirm_token. Start again without a token.")
        expires, path, bound, fp = entry
        if self.clock() > expires:
            raise TrackRefused("CONFIRM_TOKEN_REQUIRED", "confirm_token expired (5 minutes). Start again without a token.")
        if path != os.path.normcase(session_path) or bound != tuple(sorted(names)):
            raise TrackRefused("CONFIRM_TOKEN_REQUIRED", "confirm_token was issued for another session or other track names.")
        if fp != fingerprint:
            raise TrackRefused("CONFIRM_TOKEN_REQUIRED", "The track list changed since the token was issued. Start again.")


TOKENS = ConfirmTokens()


def track_fingerprint(tracks: list[dict]) -> str:
    return "|".join(f"{t.get('id')}:{t.get('name')}" for t in tracks)


def _states(tracks: list[dict], names: list[str]) -> list[TrackState]:
    by_name = {t["name"]: t for t in tracks}
    return [TrackState(name=n, type=by_name[n].get("type", "unknown"), muted=bool(by_name[n].get("muted")),
                       soloed=bool(by_name[n].get("soloed")), hidden=bool(by_name[n].get("hidden")),
                       inactive=bool(by_name[n].get("inactive")),
                       record_armed=bool(by_name[n].get("record_armed")))
            for n in names if n in by_name]


def update_tracks(client: "ProToolsClient", names: list[str], *, mute: bool | None = None,
                  solo: bool | None = None, hidden: bool | None = None, inactive: bool | None = None,
                  record_arm: bool | None = None, delete: bool = False,
                  confirm_token: str | None = None, dry_run: bool = False,
                  tokens: ConfirmTokens | None = None) -> UpdateResult:
    tokens = tokens or TOKENS
    if not names:
        raise TrackRefused("NO_TRACKS", "Give at least one exact track name.")
    if len(set(names)) != len(names):
        raise TrackRefused("DUPLICATE_NAMES", "A track name is listed twice.")
    path = _open_session_for_tracks(client, mutating=not dry_run)
    tracks = client.track_list()
    by_name = {t["name"]: t for t in tracks}
    unknown = [n for n in names if n not in by_name]
    if unknown:
        raise TrackRefused("UNKNOWN_TRACKS",
                           f"No track with exactly these names (case matters): {', '.join(unknown)}. Nothing changed.",
                           unknown)
    changes = {k: v for k, v in dict(mute=mute, solo=solo, record_arm=record_arm, hidden=hidden,
                                     inactive=inactive).items() if v is not None}

    if delete:
        if changes:
            raise TrackRefused("DELETE_ALONE", "Delete cannot be combined with other changes in one call.")
        fingerprint = track_fingerprint(tracks)
        delete_action = LayoutAction(step="delete", command="DeleteTracks", body={"track_names": list(names)})
        # A dry run never issues or uses up a token.
        if dry_run or confirm_token is None:
            token = None if dry_run else tokens.issue(path, names, fingerprint)
            folders = {n for n in names if by_name[n].get("type") in FOLDER_TYPES}
            kept = [t["name"] for t in tracks if t.get("parent_folder") in folders and t["name"] not in names]
            plan = (f"Delete {len(names)} track(s) from '{Path(path).stem}': {', '.join(names)}. "
                    "This CANNOT be undone (Pro Tools' undo does not bring deleted tracks back). "
                    "Their clips and automation leave the session. ")
            if kept:
                plan += f"These folder members are kept and move out of the folder: {', '.join(kept)}. "
            if dry_run:
                plan += "Dry run: nothing changed and no confirm_token was issued."
            else:
                plan += ("To go ahead, call update_tracks again with the same names, delete=true and this "
                         "confirm_token. It works once, for 5 minutes, and only if the track list is unchanged.")
            return UpdateResult(mode=client.mode, dry_run=dry_run, plan=plan, confirm_token=token,
                                expires_in_s=None if dry_run else TOKEN_TTL_S,
                                actions=[delete_action], tracks=_states(tracks, names))
        tokens.redeem(confirm_token, path, names, fingerprint)
        client.run("DeleteTracks", {"track_names": names})
        left = {t["name"] for t in client.track_list()}
        still = [n for n in names if n in left]
        if still:
            raise RuntimeError(f"DELETE_INCOMPLETE: still present after DeleteTracks: {', '.join(still)}")
        return UpdateResult(mode=client.mode, deleted=list(names), applied=[f"deleted {len(names)} track(s)"])

    if confirm_token is not None:
        raise TrackRefused("TOKEN_WITHOUT_DELETE", "confirm_token is only for delete=true.")
    if not changes:
        raise TrackRefused("NOTHING_TO_DO", "Say what to change: mute, solo, hidden, inactive, record_arm or delete.")
    if "record_arm" in changes:
        bad = [n for n in names if by_name[n].get("type") not in RECORDABLE_TYPES]
        if bad:
            raise TrackRefused("CANNOT_RECORD_ARM",
                               f"Only audio, midi and instrument tracks can be record-armed: {', '.join(bad)}", bad)
    order = list(STATE_COMMANDS)
    if changes.get("inactive") is False:  # reactivate first, so the other changes apply to live tracks
        order = ["inactive"] + order[:-1]
    keys = [k for k in order if k in changes]
    actions = [LayoutAction(step=k, command=STATE_COMMANDS[k], body={"track_names": list(names), "enabled": changes[k]})
               for k in keys]
    planned = [f"{k}={'on' if changes[k] else 'off'}" for k in keys]
    if dry_run:  # `tracks` is the state now, before the planned actions
        return UpdateResult(mode=client.mode, dry_run=True, actions=actions, tracks=_states(tracks, names))
    for action in actions:
        client.run(action.command, action.body)
    return UpdateResult(mode=client.mode, applied=planned, tracks=_states(client.track_list(), names))


# ---------------------------------------------------------------- history (Phase 5)
# Verified on PT 2026.R1.1 (PTSL_FACTS.md "Undo / redo"): Undo/Redo {"levels": N} return the history
# entries they moved. Track create/delete/mute never enter the history, so Undo then reverts the
# previous entry instead. levels=0 undoes one, so steps below 1 are refused here.

MAX_HISTORY_STEPS = 50


def session_history(client: "ProToolsClient", action: str, steps: int = 1) -> HistoryResult:
    if action not in ("undo", "redo"):
        raise SessionRefused("INVALID_ACTION", "action must be undo or redo.")
    if not 1 <= steps <= MAX_HISTORY_STEPS:
        raise SessionRefused("INVALID_STEPS", f"steps must be 1-{MAX_HISTORY_STEPS}.")
    client.connect()
    path = client.session_path()
    if path is None:
        raise SessionRefused("NO_SESSION_OPEN", f"Open a session before {action}.")
    _check_open_in_sandbox(client, path)
    body = client.run(action.capitalize(), {"levels": steps}) or {}
    operations = [e.get("operation", "") for e in body.get("operations") or []]
    warnings = []
    if len(operations) < steps:
        warnings.append(f"Asked for {steps} step(s); Pro Tools had {len(operations)} to {action}.")
    return HistoryResult(mode=client.mode, action=action, steps_done=len(operations),
                         operations=operations, warnings=warnings)

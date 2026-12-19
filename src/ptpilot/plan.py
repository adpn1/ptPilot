"""Tracks + settings -> the new layout. Pure: no Pro Tools, no files.

Tracks come in as plain dicts (see `from_raw`), in session order. The answer is a list of `Row`s in the
new order, folders included, each with the folder it sits in and the colour it gets.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import asdict, dataclass, field

from .rules import Rules, normalize_word, words_of

SORTABLE = {"TT_Audio", "TT_Instrument", "TT_Midi"}
PLAIN_FOLDER = "TT_BasicFolder"
ROUTING_FOLDER = "TT_RoutingFolder"
MIX = "mix"            # returns, buses, masters, VCAs, click, reference
UNSORTED = "unsorted"  # "Other": nothing matched, or the user left it at the bottom
DELETE = "delete"      # the user threw it out: the sorted copy leaves it out, the original keeps it
_LOOSE = (MIX, UNSORTED, DELETE)
_WHOLE_MIX = {"mix", "master", "sum", "premaster", "2bus", "mixbus"}  # a routing folder for everything
# The master, then the print of the mix: last of all, outside any folder.
_MASTER = {normalize_word(w) for w in ("master", "master fader", "master bus", "master buss", "mstr", "mix bus", "mixbus", "mix buss",
                                       "2bus", "2 buss", "two bus", "stereo bus", "main bus", "sum", "premaster", "pre master", "mix master")}
_PRINT = {normalize_word(w) for w in ("print", "prints", "mix print", "print mix", "master print", "printed mix", "print track",
                                      "mixdown", "mix down", "mix bounce", "stereo print")}
_HEX = re.compile(r"#[0-9a-fA-F]{6}")


@dataclass
class Row:
    name: str
    parent: str | None
    type: str
    group: str
    color: str | None            # hex to set, None = keep the track's old colour
    new: bool = False            # a folder ptPilot makes
    slot: str | None = None
    why: str = ""                # plain words: how it was placed
    depth: int = 0
    ask: bool = False
    old_index: int = 0

    def dict(self) -> dict:
        return asdict(self)


@dataclass
class Plan:
    rows: list[Row]
    ask: list[str] = field(default_factory=list)
    removed_folders: list[str] = field(default_factory=list)
    counts: dict[str, int] = field(default_factory=dict)
    deleted: list[str] = field(default_factory=list)

    def dict(self) -> dict:
        return {"rows": [r.dict() for r in self.rows], "ask": self.ask,
                "removed_folders": self.removed_folders, "counts": self.counts, "deleted": self.deleted}


def from_raw(track: dict) -> dict:
    """A GetTrackList entry -> what the planner needs."""
    a = track.get("track_attributes") or {}
    return {"name": track["name"], "type": track["type"], "format": track["format"], "timebase": track["timebase"],
            "color": "#" + (track.get("color") or "").lstrip("#")[-6:] if track.get("color") else None,
            "parent": track.get("parent_folder_name") or None,
            "clips": bool(a.get("contains_clips")), "automation": bool(a.get("contains_automation")),
            "muted": bool(a.get("is_muted") is True), "soloed": bool(a.get("is_soloed") is True),
            "frozen": bool(a.get("is_frozen") is True),
            "hidden": "Explicitly" in str(a.get("is_hidden")), "inactive": "Explicitly" in str(a.get("is_inactive"))}


def is_folder(t: dict) -> bool:
    return t["type"] in (PLAIN_FOLDER, ROUTING_FOLDER)


def tail(t: dict) -> int:
    """Last of all, outside any folder, in signal order: 1 a master bus, 2 the master fader, 3 the print of the mix. 0: anything else."""
    if is_folder(t):
        return 0
    words = words_of(t["name"])
    while len(words) > 1 and words[-1].isdigit():  # "Print 2"
        words.pop()
    w = " ".join(words)
    return 2 if t["type"] == "TT_Master" else 1 if w in _MASTER else 3 if w in _PRINT else 0


def build_plan(tracks: list[dict], settings: dict, overrides: dict[str, dict] | None = None, layout: dict | None = None) -> Plan:
    """`overrides`: {track name: {"group": id, "slot": id} | {"group": "unsorted" | "delete"}} from the user.
    With "guess": true it came from the sound (ear.py) and the list says so.
    `layout`, for this song only: {"groups": [ids, top first], "colors": {id, "unsorted" or "mix": hex}, "order": [track names, top first]}."""
    overrides, layout = overrides or {}, layout or {}
    tints = {k: v.upper() for k, v in (layout.get("colors") or {}).items() if isinstance(v, str) and _HEX.fullmatch(v)}
    rank = {g: i for i, g in enumerate(layout.get("groups") or [])}
    groups = sorted(({**g, "color": tints.get(g["id"], g["color"])} for g in settings["groups"]), key=lambda g: rank.get(g["id"], len(rank)))
    by_id = {g["id"]: g for g in groups}
    loose = {UNSORTED: tints.get(UNSORTED, settings.get("other_color")), MIX: tints.get(MIX, settings.get("mix_color"))}
    pos = {n: i for i, n in enumerate(layout.get("order") or [])}
    rules = Rules(settings.get("words"), settings.get("muted_words"), set(by_id))
    slot_order = {g["id"]: [s["id"] for s in g.get("slots") or []] for g in groups}
    use_colors, use_folders = settings.get("use_colors", True), settings.get("use_folders", True)
    by_name = {t["name"]: t for t in tracks}
    index = {t["name"]: i for i, t in enumerate(tracks)}
    children: dict[str | None, list[dict]] = {}
    for t in tracks:
        children.setdefault(t["parent"] if t["parent"] in by_name else None, []).append(t)

    # ---- where does each track belong on its own
    place: dict[str, tuple[str, str | None, str]] = {}  # name -> (group, slot, why)
    ask: list[str] = []
    for t in tracks:
        n = t["name"]
        if is_folder(t):
            continue
        o = overrides.get(n)
        if o and (o["group"] in by_id or o["group"] in _LOOSE):
            place[n] = (o["group"], o.get("slot"), "my guess" if o.get("guess") else "you chose")
            continue
        if (end := tail(t)):
            place[n] = (MIX, None, "print" if end == 3 else "master")
            continue
        if t["type"] not in SORTABLE:
            place[n] = (MIX, None, "mix track")
            continue
        m = rules.match(n)
        if m.reference:
            place[n] = (MIX, None, "guide track")
        elif m.group:
            place[n] = (m.group, m.slot, f"“{m.word}”")
    for t in tracks:  # names that say nothing: the folder they were in may
        n = t["name"]
        if is_folder(t) or n in place:
            continue
        p, hit = t["parent"], None
        while p in by_name and hit is None:
            m = rules.match(p)
            hit = (m.group, m.slot, f"was in “{p}”") if m.group else None
            p = by_name[p]["parent"]
        if hit:
            place[n] = hit
        else:
            place[n] = (UNSORTED, None, "no match")
            if settings.get("ask_unknown", True):
                ask.append(n)

    # ---- routing folders: audio can run through them, so they always stay
    def inside(folder: str) -> list[dict]:
        out = []
        for c in children.get(folder, []):
            out.append(c)
            if is_folder(c):
                out += inside(c["name"])
        return out

    def routing_parent(t: dict) -> str | None:
        p = t["parent"]
        while p in by_name:
            if by_name[p]["type"] == ROUTING_FOLDER:
                return p
            p = by_name[p]["parent"]
        return None

    routing = [t for t in tracks if t["type"] == ROUTING_FOLDER]
    home: dict[str, str] = {}
    for f in routing:
        n = f["name"]
        if n in overrides and overrides[n]["group"] in by_id:
            home[n] = overrides[n]["group"]
            continue
        if not rules.match(n).group and _WHOLE_MIX & set(words_of(n)):
            home[n] = MIX
            continue
        votes = Counter(place[c["name"]][0] for c in inside(n)
                        if not is_folder(c) and place[c["name"]][0] not in _LOOSE)
        total = sum(votes.values())
        top = votes.most_common(2)
        if total and top[0][1] / total >= 0.6:
            home[n] = top[0][0]
        else:
            home[n] = (rules.match(n).group or MIX) if not total else MIX

    parent: dict[str, str | None] = {}
    for t in tracks:
        n, rp = t["name"], routing_parent(t)
        if t["type"] == PLAIN_FOLDER:
            continue
        if t["type"] == ROUTING_FOLDER:
            parent[n] = rp if rp and home[rp] == home[n] else None
        else:
            g = place[n][0]
            stays = rp and not tail(t) and (g == home[rp] or g in (MIX, UNSORTED))
            parent[n] = rp if stays else None
            if stays and g == UNSORTED and home[rp] in by_id and n not in overrides:
                place[n] = (home[rp], None, f"was in “{rp}”")
                if n in ask:
                    ask.remove(n)

    # ---- plain folders holding nothing but mix tracks are tidy already: keep them (without the master and the print)
    kept_plain = []
    for t in tracks:
        if t["type"] == PLAIN_FOLDER:
            members = [c for c in inside(t["name"]) if is_folder(c) or place[c["name"]][0] != DELETE]
            if members and routing_parent(t) is None and all(not is_folder(c) and place[c["name"]][0] == MIX for c in members):
                stay = [c for c in members if not tail(c)]
                if stay:
                    kept_plain.append(t["name"])
                for c in stay:
                    parent[c["name"]] = t["name"]
    removed = [t["name"] for t in tracks if t["type"] == PLAIN_FOLDER and t["name"] not in kept_plain]

    # ---- build the rows
    kids: dict[str, list[str]] = {}
    for t in tracks:
        p = parent.get(t["name"])
        if p:
            kids.setdefault(p, []).append(t["name"])

    def slot_rank(g: str, n: str) -> int:
        if by_name[n]["type"] == ROUTING_FOLDER:
            return min((slot_rank(g, c) for c in kids.get(n, []) if by_name[c]["type"] == ROUTING_FOLDER or place[c][0] == g), default=99)
        order, s = slot_order.get(g) or [], place[n][1]
        if s is None and (m := rules.match(n)).group == g:  # an aux named "Kick" in a drum bus
            s = m.slot
        return order.index(s) if s in order else 98

    taken = {t["name"].casefold() for t in tracks if t["name"] not in removed}

    def folder_name(label: str) -> str:
        n, i = label, 1
        while n.casefold() in taken:
            n = f"{label} Folder" + (f" {i}" if i > 1 else "")
            i += 1
        taken.add(n.casefold())
        return n

    rows: list[Row] = []

    def paint(g: str) -> str | None:
        return (by_id[g]["color"] if g in by_id else loose.get(g)) if use_colors else None

    def key(g: str, n: str) -> tuple:  # the user's order first, then the slots, then the session
        return pos.get(n, len(pos)), slot_rank(g, n), index[n]

    def add(n: str, par: str | None, g: str, depth: int) -> None:
        t = by_name[n]
        own = place[n] if n in place else (g, None, "routing folder, kept")
        mine = UNSORTED if own[0] == UNSORTED else g
        rows.append(Row(n, par, t["type"], mine, paint(mine), slot=own[1], why=own[2], depth=depth, ask=n in ask, old_index=index[n]))
        for c in sorted(kids.get(n, []), key=lambda c: key(g, c)):
            add(c, n, g, depth + 1)

    roots = [t["name"] for t in tracks if t["type"] != PLAIN_FOLDER and parent.get(t["name"]) is None]
    group_of = {n: home[n] if n in home else place[n][0] for n in roots}
    for g in groups:
        members = sorted((n for n in roots if group_of[n] == g["id"]), key=lambda n: key(g["id"], n))
        if not members:
            continue
        box = None
        if use_folders and g.get("folder", True) and len(members) > 1:
            box = folder_name(g["name"])
            rows.append(Row(box, None, PLAIN_FOLDER, g["id"], paint(g["id"]), new=True, why="new folder", old_index=-1))
        for n in members:
            add(n, box, g["id"], 1 if box else 0)
    for n in sorted((n for n in roots if group_of[n] == UNSORTED), key=lambda n: key(UNSORTED, n)):
        add(n, None, UNSORTED, 0)
    mix = kept_plain + [n for n in roots if group_of[n] == MIX]
    for n in sorted(mix, key=lambda n: (pos.get(n, len(pos)), tail(by_name[n]), index[n])):
        if n in kept_plain:
            rows.append(Row(n, None, PLAIN_FOLDER, MIX, paint(MIX), why="mix folder, kept", old_index=index[n]))
            for c in sorted(kids.get(n, []), key=lambda c: key(MIX, c)):
                add(c, n, MIX, 1)
        else:
            add(n, None, MIX, 0)

    counts = Counter(r.group for r in rows if not r.new and r.type not in (PLAIN_FOLDER, ROUTING_FOLDER))
    return Plan(rows, ask, removed, dict(counts), [n for n, p in place.items() if p[0] == DELETE])


def check_plan(tracks: list[dict], plan: Plan) -> None:
    """Every track exactly once, parents before children. A wrong plan must never reach Pro Tools."""
    want = Counter(t["name"] for t in tracks if t["name"] not in plan.removed_folders and t["name"] not in plan.deleted)
    got = Counter(r.name for r in plan.rows if not r.new)
    if want != got:
        raise AssertionError(f"plan lost or doubled tracks: {list((want - got) + (got - want))[:5]}")
    seen: set[str] = set()
    for r in plan.rows:
        if r.parent is not None and r.parent not in seen:
            raise AssertionError(f"'{r.name}' comes before its folder '{r.parent}'")
        if r.name.casefold() in seen:
            raise AssertionError(f"two tracks named '{r.name}'")
        seen.add(r.name)

"""Local sample catalog: load config/samples.json and search it. No Pro Tools calls."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

from protools_mcp.settings import CONFIG_DIR

CATALOG_PATH = CONFIG_DIR / "samples.json"
MAX_LIMIT = 100
ROW_KEYS = ("id", "filename", "abs_path", "tags", "duration_sec", "sample_rate", "channels")

_TOKEN = re.compile(r"[^\W_]+")
_cache: dict[tuple[str, int, int], dict] = {}


class CatalogMissing(FileNotFoundError):
    code = "CATALOG_MISSING"


def tokenize(text: str) -> list[str]:
    """Lowercased words and numbers. Single characters are dropped as noise."""
    return [t for t in _TOKEN.findall(text.lower()) if len(t) > 1]


def load_catalog(path: Path | str | None = None) -> dict:
    """Read the catalog file. The parsed result is reused until the file changes."""
    path = Path(path or CATALOG_PATH)
    try:
        stat = path.stat()
    except FileNotFoundError:
        raise CatalogMissing(
            f"No sample catalog at {path}. Build it with: uv run python scripts/index_samples.py"
        ) from None
    key = (str(path), stat.st_mtime_ns, stat.st_size)
    if key not in _cache:
        data = json.loads(path.read_text(encoding="utf-8"))
        data["_index"] = [_prepare(s) for s in data["samples"]]
        data["_by_id"] = {s["id"]: s for s in data["samples"]}
        _cache.clear()
        _cache[key] = data
    return _cache[key]


def _prepare(sample: dict) -> tuple[dict, set[str], str, str]:
    """(entry, tags, lowercased file stem, lowercased 'root name/sub/folders')."""
    folder = Path(sample.get("root", "")).name
    parts = sample.get("rel_path", "").replace("\\", "/").split("/")[:-1]
    return (
        sample,
        set(sample["tags"]),
        os.path.splitext(sample["filename"])[0].lower(),
        "/".join([folder, *parts]).lower(),
    )


def _has_tag(term: str, tags: set[str]) -> bool:
    """Exact tag match, tolerating a plural 's' on either side (kick / kicks)."""
    return term in tags or term + "s" in tags or (term.endswith("s") and term[:-1] in tags)


def _row(sample: dict) -> dict:
    row = {k: sample[k] for k in ROW_KEYS}
    row["exists"] = os.path.isfile(sample["abs_path"])
    return row


def search(
    query: str | None = None,
    tags: list[str] | None = None,
    folder: str | None = None,
    min_dur: float | None = None,
    max_dur: float | None = None,
    channels: int | None = None,
    sample_rate: int | None = None,
    limit: int = 20,
    *,
    path: Path | str | None = None,
) -> list[dict]:
    """Best matches first. Every query word and every tag must match.

    A word scores 4 for a tag hit, 2 for a filename hit, 1 for a folder hit, so a
    tag hit always outranks filename and folder hits together. `limit` is capped.
    """
    terms = _TOKEN.findall((query or "").lower())
    if query and query.strip() and not terms:
        return []
    wanted = [t.lower() for t in tags or []]
    folder_part = folder.replace("\\", "/").strip("/").lower() if folder else None

    hits = []
    for sample, sample_tags, stem, folders in load_catalog(path)["_index"]:
        if channels is not None and sample["channels"] != channels:
            continue
        if sample_rate is not None and sample["sample_rate"] != sample_rate:
            continue
        if min_dur is not None and sample["duration_sec"] < min_dur:
            continue
        if max_dur is not None and sample["duration_sec"] > max_dur:
            continue
        if folder_part and folder_part not in folders:
            continue
        if not all(_has_tag(t, sample_tags) for t in wanted):
            continue
        score = 0
        for term in terms:
            points = 4 * _has_tag(term, sample_tags) + 2 * (term in stem) + (term in folders)
            if not points:
                break
            score += points
        else:
            hits.append((-score, len(stem), sample["id"], sample))
    hits.sort(key=lambda h: h[:3])
    return [_row(h[3]) for h in hits[: max(1, min(limit, MAX_LIMIT))]]


def get(sample_id: str, *, path: Path | str | None = None) -> dict | None:
    """One sample by id (for the spotter), or None. Check `exists` before using the file."""
    sample = load_catalog(path)["_by_id"].get(sample_id)
    return _row(sample) if sample else None

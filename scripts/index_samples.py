"""Scan the sample roots and write config/samples.json.

    uv run python scripts/index_samples.py            # incremental
    uv run python scripts/index_samples.py --full     # re-read every header

Only reads the sample folders. Unreadable files are listed in logs/index_samples_report.json.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
import unicodedata
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import soundfile

from protools_mcp.catalog import CATALOG_PATH, tokenize
from protools_mcp.settings import LOGS_DIR, load_settings

INDEXED_EXTS = {".wav", ".aif", ".aiff"}
SKIPPED_AUDIO_EXTS = {".mp3", ".flac", ".ogg", ".m4a", ".aac", ".wma", ".wv", ".caf", ".rex", ".rx2"}
MAX_ID = 96


def slugify(text: str) -> str:
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "_", ascii_text.lower()).strip("_")


def _hash(text: str) -> str:
    return hashlib.sha1(text.lower().encode("utf-8", "surrogatepass")).hexdigest()[:8]


def _key(path: str) -> str:
    return os.path.normcase(path)


def base_id(root: str, rel_path: str) -> str:
    """Slug of root name + relative path. Long paths shorten to root + filename + hash."""
    label = slugify(Path(root).name) or "root"
    rel = os.path.splitext(rel_path.replace("\\", "/"))[0]
    slug = slugify(f"{label}/{rel}")
    if len(slug) <= MAX_ID:
        return slug
    short = slugify(f"{label}/{rel.rsplit('/', 1)[-1]}")[: MAX_ID - 9].rstrip("_")
    return f"{short}_{_hash(label + '/' + rel)}"


def assign_ids(new_entries: list[dict], taken: set[str]) -> None:
    """Give new entries ids. Entries that would share a slug all get a path hash."""
    bases = [base_id(e["root"], e["rel_path"]) for e in new_entries]
    counts = Counter(bases)
    for entry, base in zip(new_entries, bases):
        candidate = base
        if counts[base] > 1 or base in taken:
            candidate = f"{base}_{_hash(entry['root'] + '/' + entry['rel_path'])}"
        unique, n = candidate, 2
        while unique in taken:
            unique, n = f"{candidate}_{n}", n + 1
        entry["id"] = unique
        taken.add(unique)


def make_tags(rel_path: str) -> list[str]:
    stem = os.path.splitext(rel_path.replace("\\", "/"))[0]
    return list(dict.fromkeys(tokenize(stem)))


def scan_root(root: str, exclude: set[str], skipped: Counter, errors: list[dict]):
    """Yield (abs_path, size, mtime) for every indexable file under root."""

    def on_error(exc: OSError) -> None:
        errors.append({"path": str(exc.filename), "error": str(exc)})

    for folder, dirs, files in os.walk(root, onerror=on_error):
        dirs[:] = sorted(d for d in dirs if _key(os.path.join(folder, d)) not in exclude)
        mac_dir = "__MACOSX" in Path(folder).parts
        for name in sorted(files):
            ext = os.path.splitext(name)[1].lower()
            if ext not in INDEXED_EXTS and ext not in SKIPPED_AUDIO_EXTS:
                continue
            if mac_dir or name.startswith("._"):
                skipped["mac metadata"] += 1
                continue
            if ext in SKIPPED_AUDIO_EXTS:
                skipped[ext] += 1
                continue
            path = os.path.join(folder, name)
            try:
                stat = os.stat(path)
            except OSError as exc:
                errors.append({"path": path, "error": str(exc)})
                continue
            yield path, stat.st_size, stat.st_mtime


def read_header(path: str) -> dict:
    info = soundfile.info(path)
    if info.frames <= 0 or info.samplerate <= 0:
        raise ValueError("no audio frames")
    return {
        "sample_rate": info.samplerate,
        "channels": info.channels,
        "duration_sec": round(info.frames / info.samplerate, 4),
    }


def _try_header(entry: dict):
    try:
        return entry, read_header(entry["abs_path"]), None
    except Exception as exc:  # any bad file goes to the report, never a crash
        return entry, None, f"{type(exc).__name__}: {exc}"


def build_index(
    roots: list[str],
    previous: dict | None = None,
    *,
    full: bool = False,
    exclude: tuple[str, ...] = (),
    workers: int = 8,
) -> tuple[dict, dict]:
    """Return (catalog, report). Ids stay with their path across runs."""
    started = time.perf_counter()
    old_samples = (previous or {}).get("samples", [])
    old = {_key(s["abs_path"]): s for s in old_samples}
    excluded = {_key(str(Path(p).resolve())) for p in exclude}
    skipped: Counter = Counter()
    errors: list[dict] = []
    missing_roots: list[str] = []
    done: list[dict] = []
    to_read: list[dict] = []
    seen: set[str] = set()
    reused = 0

    for raw_root in roots:
        root = str(Path(raw_root).resolve())
        if not os.path.isdir(root):
            # An unplugged drive must not wipe its entries from the catalog.
            missing_roots.append(root)
            for sample in old_samples:
                if _key(sample["root"]) == _key(root) and _key(sample["abs_path"]) not in seen:
                    seen.add(_key(sample["abs_path"]))
                    done.append(sample)
            continue
        for path, size, mtime in scan_root(root, excluded, skipped, errors):
            key = _key(path)
            if key in seen:  # overlapping roots
                continue
            seen.add(key)
            rel = os.path.relpath(path, root)
            entry = {
                "id": old[key]["id"] if key in old else None,
                "filename": os.path.basename(path),
                "abs_path": path,
                "root": root,
                "rel_path": rel,
                "tags": make_tags(rel),
                "size": size,
                "mtime": mtime,
            }
            prior = old.get(key)
            if not full and prior and prior["size"] == size and prior["mtime"] == mtime:
                entry.update({k: prior[k] for k in ("sample_rate", "channels", "duration_sec")})
                done.append(entry)
                reused += 1
            else:
                to_read.append(entry)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        for entry, header, error in pool.map(_try_header, to_read):
            if error:
                errors.append({"path": entry["abs_path"], "error": error})
            else:
                entry.update(header)
                done.append(entry)

    assign_ids([e for e in done if not e["id"]], {e["id"] for e in done if e["id"]})
    done.sort(key=lambda e: e["id"])

    catalog = {"indexed_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "samples": done}
    per_root = Counter(e["root"] for e in done)
    report = {
        "total": len(done),
        "per_root": {str(Path(r).resolve()): per_root[str(Path(r).resolve())] for r in roots},
        "reused": reused,
        "headers_read": len(to_read),
        "skipped": dict(skipped),
        "missing_roots": missing_roots,
        "errors": errors,
        "seconds": round(time.perf_counter() - started, 1),
    }
    return catalog, report


def write_json(path: Path, data: dict, **dumps_kwargs) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, **dumps_kwargs), encoding="utf-8")
    os.replace(tmp, path)


def main() -> int:
    parser = argparse.ArgumentParser(description="Index the sample folders into config/samples.json")
    parser.add_argument("--full", action="store_true", help="re-read every file header")
    args = parser.parse_args()
    sys.stdout.reconfigure(errors="replace")

    settings = load_settings()
    previous = None
    if CATALOG_PATH.exists():
        try:
            previous = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
        except ValueError:
            print("Old catalog is unreadable; rebuilding from scratch.")

    catalog, report = build_index(settings.sample_roots, previous, full=args.full, exclude=tuple(settings.sample_excludes))
    write_json(CATALOG_PATH, catalog, separators=(",", ":"))
    report_path = LOGS_DIR / "index_samples_report.json"
    write_json(report_path, report, indent=2)

    print(f"Indexed {report['total']} samples in {report['seconds']} s "
          f"({report['headers_read']} headers read, {report['reused']} unchanged)")
    for root, count in report["per_root"].items():
        note = "  (folder not found; kept previous entries)" if root in report["missing_roots"] else ""
        print(f"  {count:>6}  {root}{note}")
    skipped = ", ".join(f"{k} {v}" for k, v in sorted(report["skipped"].items())) or "none"
    print(f"Skipped: {skipped}")
    print(f"Errors: {len(report['errors'])} (details in {report_path})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

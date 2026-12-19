"""Indexer and catalog search on a tiny generated sample tree."""
from __future__ import annotations

import importlib.util
import os
import shutil
from pathlib import Path

import pytest
import soundfile

from protools_mcp import catalog

_spec = importlib.util.spec_from_file_location(
    "index_samples", Path(__file__).resolve().parents[1] / "scripts" / "index_samples.py"
)
indexer = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(indexer)


def make_audio(path: Path, seconds: float = 0.1, rate: int = 44100, channels: int = 1) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    frames = int(seconds * rate)
    data = [[0.0] * channels for _ in range(frames)]
    fmt = "WAV" if path.suffix.lower() == ".wav" else "AIFF"
    soundfile.write(str(path), data, rate, format=fmt, subtype="PCM_16")
    return path


@pytest.fixture
def root(tmp_path: Path) -> Path:
    root = tmp_path / "Sounds & Drums"
    make_audio(root / "Kicks" / "Kick 808 Dry.wav", 0.2, 48000)
    make_audio(root / "Kicks" / "Boom.wav", 0.3)
    make_audio(root / "Kicks" / "Kick Long.aif", 2.0, 44100, 2)
    make_audio(root / "Snares" / "kickback.wav")
    make_audio(root / "Kickstart Kit" / "Hats" / "Closed.aiff")
    (root / "Kicks" / "broken.wav").write_bytes(b"not audio")
    (root / "Kicks" / "._Kick 808 Dry.wav").write_bytes(b"mac junk")
    (root / "Kicks" / "loop.mp3").write_bytes(b"mp3")
    (root / "Kicks" / "preset.fxp").write_bytes(b"preset")
    return root


def build(root: Path, tmp_path: Path, previous=None, **kwargs):
    data, report = indexer.build_index([str(root)], previous, **kwargs)
    path = tmp_path / "samples.json"
    indexer.write_json(path, data)
    return data, report, path


def names(rows):
    return [r["filename"] for r in rows]


def test_headers_tags_and_report(root, tmp_path):
    data, report, _ = build(root, tmp_path)
    assert report["total"] == 5
    assert report["skipped"] == {"mac metadata": 1, ".mp3": 1}
    assert [Path(e["path"]).name for e in report["errors"]] == ["broken.wav"]
    kick = next(s for s in data["samples"] if s["filename"] == "Kick 808 Dry.wav")
    assert kick["id"] == "sounds_drums_kicks_kick_808_dry"
    assert kick["tags"] == ["kicks", "kick", "808", "dry"]
    assert (kick["sample_rate"], kick["channels"], kick["duration_sec"]) == (48000, 1, 0.2)
    assert kick["rel_path"] == os.path.join("Kicks", "Kick 808 Dry.wav")
    assert kick["root"] == str(root.resolve()) and kick["size"] > 0 and kick["mtime"] > 0


def test_ids_stable_and_incremental_reuse(root, tmp_path, monkeypatch):
    first, _, _ = build(root, tmp_path)
    again, _, _ = build(root, tmp_path)
    assert [s["id"] for s in first["samples"]] == [s["id"] for s in again["samples"]]

    changed = make_audio(root / "Kicks" / "Boom.wav", 0.5)
    read = []
    real = indexer.read_header
    monkeypatch.setattr(indexer, "read_header", lambda p: read.append(Path(p).name) or real(p))
    third, report, _ = build(root, tmp_path, first)
    assert report["reused"] == 4
    assert sorted(read) == ["Boom.wav", "broken.wav"]
    boom = next(s for s in third["samples"] if s["abs_path"] == str(changed.resolve()))
    assert boom["duration_sec"] == 0.5
    assert [s["id"] for s in third["samples"]] == [s["id"] for s in first["samples"]]


def test_collisions_get_unique_deterministic_ids(root, tmp_path):
    first, _, _ = build(root, tmp_path)
    make_audio(root / "Kicks" / "Boom.aif")  # same slug as the existing Boom.wav
    make_audio(root / "Kicks" / "Rim-1.wav")
    make_audio(root / "Kicks" / "Rim 1.wav")
    second, _, _ = build(root, tmp_path, first)
    ids = {s["filename"]: s["id"] for s in second["samples"]}
    assert ids["Boom.wav"] == "sounds_drums_kicks_boom"  # existing id never moves
    assert len(set(ids.values())) == len(ids)
    assert ids["Rim-1.wav"].startswith("sounds_drums_kicks_rim_1_")
    third, _, _ = build(root, tmp_path, second, full=True)
    assert {s["filename"]: s["id"] for s in third["samples"]} == ids


def test_long_paths_give_short_ids():
    long_a = "Libraries\\Pack\\" + "very descriptive words " * 10 + "one.wav"
    long_b = long_a.replace("one.wav", "two.wav")
    a, b = indexer.base_id("E:\\SFX", long_a), indexer.base_id("E:\\SFX", long_b)
    assert len(a) <= indexer.MAX_ID and len(b) <= indexer.MAX_ID and a != b


def test_exclude_and_missing_root(root, tmp_path):
    _, report, _ = build(root, tmp_path, exclude=(str(root / "Kicks"),))
    assert report["total"] == 2

    first, _, _ = build(root, tmp_path)
    shutil.rmtree(root)
    kept, report, _ = build(root, tmp_path, first)
    assert report["missing_roots"] == [str(root.resolve())]
    assert kept["samples"] == first["samples"]


def test_search_ranking(root, tmp_path):
    _, _, path = build(root, tmp_path)
    found = names(catalog.search("kick", path=path))
    # tag + filename + folder, then tag + folder, then filename only, then folder only
    assert found == ["Kick Long.aif", "Kick 808 Dry.wav", "Boom.wav", "kickback.wav", "Closed.aiff"]
    assert names(catalog.search("kick 808", path=path)) == ["Kick 808 Dry.wav"]
    assert catalog.search("cowbell", path=path) == []
    assert catalog.search("!!!", path=path) == []


def test_search_filters_and_limit(root, tmp_path):
    _, _, path = build(root, tmp_path)
    assert "Kick Long.aif" not in names(catalog.search("kick", max_dur=1.0, path=path))
    assert names(catalog.search(min_dur=1.0, path=path)) == ["Kick Long.aif"]
    assert names(catalog.search(channels=2, path=path)) == ["Kick Long.aif"]
    assert names(catalog.search(sample_rate=48000, path=path)) == ["Kick 808 Dry.wav"]
    assert names(catalog.search(tags=["kick", "808"], path=path)) == ["Kick 808 Dry.wav"]
    assert names(catalog.search(folder="Kickstart Kit\\Hats", path=path)) == ["Closed.aiff"]
    assert len(catalog.search(folder="sounds & drums", path=path)) == 5
    assert len(catalog.search("kick", limit=2, path=path)) == 2
    assert len(catalog.search(limit=0, path=path)) == 1
    assert set(catalog.search("boom", path=path)[0]) == {*catalog.ROW_KEYS, "exists"}


def test_get_and_missing_file_flag(root, tmp_path):
    _, _, path = build(root, tmp_path)
    assert catalog.get("sounds_drums_kicks_boom", path=path)["exists"] is True
    (root / "Kicks" / "Boom.wav").unlink()
    assert catalog.get("sounds_drums_kicks_boom", path=path)["exists"] is False
    assert catalog.search("boom", path=path)[0]["exists"] is False
    assert catalog.get("nope", path=path) is None


def test_load_without_catalog_says_how_to_build(tmp_path):
    with pytest.raises(FileNotFoundError, match="index_samples.py"):
        catalog.load_catalog(tmp_path / "absent.json")

"""A track in the open session -> a few seconds of its first audible clip."""
from __future__ import annotations

from pathlib import Path

from . import audio, esi
from .client import PilotClient


class Snippets:
    """Keeps one session's clip text, clip list and file paths, so a second preview is quick."""

    def __init__(self, client: PilotClient):
        self.client, self.key = client, None
        self.clips: dict = {}
        self.sources: dict = {}
        self.files: dict[str, str | None] = {}

    def _load(self, key) -> None:
        if key == self.key:
            return
        self.clips = esi.clips(self.client.info_text(include_markers=False, include_plugin_list=False))
        self.sources = {c.get("clip_full_name", ""): c for c in self.client.clip_list()}
        self.files, self.key = {}, key

    def _file(self, file_id: str) -> str | None:
        if file_id not in self.files:
            info = (self.client._raw("GetMediaFileInfo", {"file_id": file_id}) or {}).get("audio_file_info") or {}
            self.files[file_id] = info.get("file_path")
        return self.files[file_id]

    def get(self, track: str, key) -> dict | None:
        self._load(key)
        rows = sorted((c for c in self.clips.get(track.strip(), []) if c.state != "Muted"), key=lambda c: (c.start, c.channel))
        for first in [c for c in rows if c.channel == 1][:6]:  # skip over silent or missing clips
            parts = []
            for c in (r for r in rows if r.start == first.start):
                src = self.sources.get(c.name)
                path = self._file(src["file_id"]) if src and src.get("file_id") else None
                if path and Path(path).exists():
                    a, b = (int((src.get(k) or {}).get("position") or 0) for k in ("src_start_point", "src_end_point"))
                    parts.append((Path(path), a, b if b > a else None))
            try:
                if parts and (p := audio.preview(parts)):
                    return p
            except Exception:  # noqa: BLE001 - an odd file means "no preview", not an error
                continue
        return None

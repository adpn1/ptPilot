"""Settings and mode: config/settings.json, the PTMCP_MODE switch, repo paths."""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
CONFIG_DIR = REPO_ROOT / "config"
LOGS_DIR = REPO_ROOT / "logs"

MODE_ENV = "PTMCP_MODE"


def parse_mode(value: str | None) -> str:
    """'live' only when the value is exactly live (case and spaces ignored); anything else is 'test'."""
    if value is not None and value.strip().lower() == "live":
        return "live"
    return "test"


def current_mode() -> str:
    return parse_mode(os.environ.get(MODE_ENV))


@dataclass(frozen=True)
class Settings:
    sessions_root: str
    sandbox_root: str
    sample_roots: list[str] = field(default_factory=list)
    sample_excludes: list[str] = field(default_factory=list)  # folders the sample index skips (full paths)
    ptsl_address: str = "localhost:31416"
    company_name: str = "ptPilot"
    application_name: str = "protools-mcp"
    color_map: dict = field(default_factory=dict)


def load_settings(path: Path | None = None) -> Settings:
    """Load config/settings.json, falling back to config/settings.example.json."""
    if path is None:
        path = CONFIG_DIR / "settings.json"
        if not path.exists():
            path = CONFIG_DIR / "settings.example.json"
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    known = {k: v for k, v in data.items() if k in Settings.__dataclass_fields__}
    return Settings(**known)

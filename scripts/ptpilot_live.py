"""Live check of ptPilot on sandbox copies. Pro Tools must be running with no session, or a sandbox one, open.

  uv run python scripts/ptpilot_live.py read <copy.ptx>    open it and show the plan
  uv run python scripts/ptpilot_live.py sort <copy.ptx> [--edits edits.json]    sort it, undo, redo
      edits.json: {"overrides": {...}, "layout": {...}}, as the app sends them
  uv run python scripts/ptpilot_live.py stems <folder>     build a song from audio files
Everything outside Sessions\\_sandbox is refused.
"""
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SANDBOX = ROOT / "Sessions" / "_sandbox"
os.environ["PILOT_SANDBOX"] = str(SANDBOX)
os.environ.setdefault("PILOT_DATA", str(SANDBOX / "pilot_data"))

from ptpilot import dialogs  # noqa: E402
from ptpilot.service import Service  # noqa: E402


def answer(title):
    """Stands in for the user: OK on anything ptPilot would leave to a human. Sandbox copies only."""
    print("    pop-up:", title)
    for window, t in dialogs.open_dialogs():
        dialogs.press_ok(window)


def say(m):
    if m.get("event") == "dialog" and m["title"]:
        answer(m["title"])
    print("   ", m.get("what") or m.get("title"), m.get("part", ""))


def ask(s, do, **kw):
    r = s.handle({"id": 1, "do": do, "with": kw})
    if not r["ok"]:
        sys.exit(f"{do} failed: {json.dumps(r['error'], ensure_ascii=False)}")
    return r["result"]


def show(p):
    for r in p["plan"]["rows"]:
        print("  ", "    " * r["depth"] + r["name"], "|", r["group"], r["slot"] or "", "|", r["why"], "NEW" if r["new"] else "", "ASK" if r["ask"] else "")


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    s = Service(lambda m: say(m) if "-v" in sys.argv or m["event"] == "dialog" else None)
    kind, target = sys.argv[1:3]
    edits = json.loads(Path(sys.argv[sys.argv.index("--edits") + 1]).read_text(encoding="utf-8")) if "--edits" in sys.argv else {}
    if kind in ("sort", "read"):
        with dialogs.Watcher(lambda t: t and answer(t)):
            here = s.client.session_path()
            if here and Path(here) != Path(target):
                s.client.permit("CloseSession", here)
                s.client.close_session(True)
            s.client.permit("OpenSession", target)
            if s.client.session_path() is None:
                s.client.open_session(target)
        p = ask(s, "read")
        show(p)
        print("ask:", p["plan"]["ask"], "warnings:", p["warnings"])
        if kind == "read":
            return
        if edits:
            print("with edits:")
            show(p := {**p, **ask(s, "preview", **edits)})
        for t in [r["name"] for r in p["plan"]["rows"] if r["type"] == "TT_Audio"][:3]:
            x = ask(s, "snippet", track=t)
            print("  snippet", t, x and x["seconds"])
        r = ask(s, "sort", path=p["path"], **edits)
        print(json.dumps(r, indent=1, ensure_ascii=False))
        print("undo ->", ask(s, "switch", to=r["original"])["name"])
        print("redo ->", ask(s, "switch", to=r["copy"])["name"])
    else:
        show(p := ask(s, "scan", paths=[target]))
        here = s.client.session_path()
        if here:
            ask(s, "close_song", path=here)
        print(json.dumps(ask(s, "build", name=p["name"] + " test", location=str(SANDBOX / "tmp_limits")), indent=1, ensure_ascii=False))


main()

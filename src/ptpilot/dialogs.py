"""Pro Tools pop-ups block every script call. This watches for them, without touching the mouse or focus."""
from __future__ import annotations

import ctypes
import subprocess
import sys
import threading
import time
from typing import Callable

if sys.platform == "win32":
    from ctypes import wintypes

# Pop-ups where OK only means "I have read this".
HARMLESS = {"Missing AAX Plugins"}
_ENTER_DOWN, _ENTER_UP = 0x1C0001, 0xC01C0001


def _belongs_to_pro_tools(window: int) -> bool:
    user, kernel = ctypes.windll.user32, ctypes.windll.kernel32
    pid = wintypes.DWORD()
    user.GetWindowThreadProcessId(wintypes.HWND(window), ctypes.byref(pid))
    kernel.OpenProcess.restype = wintypes.HANDLE
    proc = kernel.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not proc:
        return False
    name, size = ctypes.create_unicode_buffer(600), wintypes.DWORD(600)
    ok = kernel.QueryFullProcessImageNameW(wintypes.HANDLE(proc), 0, name, ctypes.byref(size))
    kernel.CloseHandle(wintypes.HANDLE(proc))
    return bool(ok) and name.value.lower().endswith("protools.exe")


def open_dialogs() -> list[tuple[int, str]]:
    """(window, title) of every titled Pro Tools dialog on screen."""
    if sys.platform == "darwin":
        return _mac_dialogs()
    if sys.platform != "win32":
        return []
    user = ctypes.windll.user32
    found: list[tuple[int, str]] = []
    buf = ctypes.create_unicode_buffer(300)

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(h, _):
        if user.IsWindowVisible(h):
            user.GetClassNameW(h, buf, 300)
            if buf.value in ("DigiDialogClass", "#32770"):  # Pro Tools' own, and standard Windows ones
                user.GetWindowTextW(h, buf, 300)
                if buf.value.strip() and _belongs_to_pro_tools(h):
                    found.append((h, buf.value.strip()))
        return True
    user.EnumWindows(each, 0)
    return found


def press_ok(window: int) -> None:
    """Enter, sent to that one window: presses its default button."""
    if sys.platform == "darwin":
        _osascript(_MAC_PRESS, str(window))
        return
    post = ctypes.windll.user32.PostMessageW
    post.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    post(window, 0x100, 13, _ENTER_DOWN)
    post(window, 0x101, 13, _ENTER_UP)


# ---- macOS: the same through Accessibility (System Events). Needs ptPilot allowed under
# System Settings > Privacy & Security > Accessibility; without it nothing is found, as on other systems.
# shortcut: not yet run on a Mac (no Mac here, 2026-12-19). Pro Tools' dialog subroles and sheets are assumed; check live.

_MAC_LIST = """tell application "System Events"
  if not (exists process "Pro Tools") then return ""
  set out to ""
  set i to 0
  repeat with w in (windows of process "Pro Tools")
    set i to i + 1
    try
      if subrole of w is in {"AXDialog", "AXSystemDialog"} and name of w is not missing value then set out to out & i & tab & (name of w) & linefeed
    end try
  end repeat
  return out
end tell"""

# The window's default button, else its OK button. Never a keystroke: that would go to whatever app is in front.
_MAC_PRESS = """on run argv
  tell application "System Events" to tell process "Pro Tools"
    set w to window ((item 1 of argv) as integer)
    try
      click (value of attribute "AXDefaultButton" of w)
    on error
      click (first button of w whose name is "OK")
    end try
  end tell
end run"""


def _osascript(script: str, *args: str) -> str:
    try:
        r = subprocess.run(["osascript", "-e", script, *args], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return r.stdout if r.returncode == 0 else ""


def _mac_dialogs() -> list[tuple[int, str]]:
    found = []
    for line in _osascript(_MAC_LIST).splitlines():
        i, _, title = line.partition("\t")
        if i.strip().isdigit() and title.strip():
            found.append((int(i), title.strip()))
    return found


class Watcher:
    """While active: OKs the harmless pop-ups and reports the rest through `tell(title | None)`."""

    def __init__(self, tell: Callable[[str | None], None]):
        self._tell, self._stop = tell, threading.Event()
        self.dismissed: list[str] = []

    def __enter__(self):
        threading.Thread(target=self._run, daemon=True).start()
        return self

    def __exit__(self, *_):
        self._stop.set()

    def _run(self) -> None:
        first: dict[int, float] = {}
        told = None
        while not self._stop.wait(0.7):
            now, seen = time.monotonic(), open_dialogs()
            first = {h: first.get(h, now) for h, _ in seen}
            asking = None
            for h, title in seen:
                if title in HARMLESS:
                    press_ok(h)
                    self.dismissed.append(title)
                    self._stop.wait(1.5)
                elif now - first[h] > 2.5:
                    asking = title
            if asking != told:
                told = asking
                self._tell(asking)

"""Opens apps installed on this computer, using the names in the Windows Start menu.

It only opens them. The agent can't see or press anything inside an app yet.
"""
import ctypes
import json
import os
import re
import subprocess
import time
from difflib import get_close_matches
from functools import cache

# The Start menu also holds uninstallers, resets, scripts and manuals. Never open those.
NEVER = re.compile(r"\b(uninstall|delete|remove|reset|install|installer|installation|setup|recovery|"
                   r"documentation|manuals?|release notes|website|web site|adapters?)\b", re.I)
NEVER_FILE = re.compile(r"\.(bat|cmd|url|txt|html?|chm|msc|pdf)$|^https?:", re.I)
ALSO_CALLED = {"vs code": "visual studio code", "vscode": "visual studio code", "files": "file explorer",
               "my computer": "file explorer", "whats app": "whatsapp"}


@cache
def installed() -> dict:
    """Name -> the ID Windows opens it by."""
    out = subprocess.run(
        ["powershell", "-NoProfile", "-Command",
         "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-StartApps | Select-Object Name,AppID | ConvertTo-Json"],
        capture_output=True, encoding="utf-8", timeout=30, check=True).stdout
    found = json.loads(out)
    return {a["Name"]: a["AppID"] for a in found
            if not NEVER.search(a["Name"]) and not NEVER_FILE.search(a["AppID"])}


def plain(text: str) -> str:
    return " ".join(re.findall(r"[^\W_]+", text.lower()))


def find(wanted: str, names) -> str:
    """The app the user means. Raises an error naming the choices if that isn't clear."""
    want = plain(wanted)
    want = ALSO_CALLED.get(want, want)
    known = {plain(n): n for n in names}
    if want in known:
        return known[want]
    matches = sorted((k for k in known if want and re.search(rf"\b{re.escape(want)}\b", k)), key=len)
    # "vlc" fits "vlc media player" and "vlc media player skinned": take the plain one.
    if matches and all(m.startswith(matches[0]) for m in matches):
        return known[matches[0]]
    if matches:
        raise ValueError(f"Several apps match {wanted!r}: {', '.join(known[m] for m in matches[:6])}. Ask the user which.")
    close = get_close_matches(want, known, n=1, cutoff=0.85)
    if close:
        return known[close[0]]
    raise ValueError(f"No app called {wanted!r} is installed. If it is a website, use navigate.")


def asked_for(name: str, task: str) -> bool:
    """Did the user name this app? If not, the idea may have come from a web page, so ask first."""
    said = plain(task)
    said = " ".join([said, *(full for short, full in ALSO_CALLED.items() if re.search(rf"\b{short}\b", said))])
    words = [w for w in plain(name).split() if len(w) > 2 and w not in ("microsoft", "windows", "google", "the", "app")]
    return any(w in said.split() or (len(w) > 4 and w in said.replace(" ", "")) for w in words or plain(name).split())


def _windows() -> dict:
    user32, found = ctypes.windll.user32, {}

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def each(handle, _):
        length = user32.GetWindowTextLengthW(ctypes.c_void_p(handle))
        if length and user32.IsWindowVisible(ctypes.c_void_p(handle)):
            title = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(ctypes.c_void_p(handle), title, length + 1)
            found[handle] = title.value
        return True
    user32.EnumWindows(each, None)
    return found


def _in_front():
    get = ctypes.windll.user32.GetForegroundWindow
    get.restype = ctypes.c_void_p
    return get()


def open_app(wanted: str, wait=8) -> dict:
    name = find(wanted, installed())
    before, front = _windows(), _in_front()
    os.startfile(f"shell:AppsFolder\\{installed()[name]}")
    end = time.time() + wait
    while time.time() < end:
        time.sleep(0.3)
        now, now_front = _windows(), _in_front()
        new = [h for h in now if h not in before]
        # An app that was already running just comes to the front.
        shown = new[0] if new else now_front if now_front != front and now_front in now else None
        if shown:
            return {"opened_app": name, "its_window": now[shown][:80]}
    return {"opened_app": name, "its_window": "none seen yet; it may still be starting"}

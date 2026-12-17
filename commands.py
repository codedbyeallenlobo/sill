"""Exact Windows actions the model can choose instead of clicking: open a website, a settings page or a
folder, manage files, read system info, control media and windows, and so on.

Safety rules, enforced here and not left to the model:
- There is no "run any command" action. Each action does one fixed thing, with checked inputs.
- Files are only touched inside your user folder. Hidden folders (.ssh, .venv...), AppData and
  key/password files are refused, for reading too: what is read goes to the model.
- delete_file only moves things to the Recycle Bin. Your main folders (Desktop, Documents...) and
  your user folder itself can't be deleted, moved or overwritten.
- open_file refuses programs and scripts.
- Anything that changes or removes something you'd care about is marked "confirm": Sill asks
  you first (see Spec.confirm and needs_confirm()).
"""
import ctypes
import json
import datetime
import os
import re
import shutil
import socket
import subprocess

import requests

import markets
import office
import pagescript
import paint
import sketch
import time
import uuid
import zipfile
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path
from typing import Callable
from urllib.parse import quote_plus, urlparse

import pyautogui
import pyperclip


class Refused(ValueError):
    """The action isn't allowed or its input is wrong; the model is told why and nothing happens."""


# ---- where things are -------------------------------------------------------------------------
HOME = Path.home()
_KNOWN_FOLDER_IDS = {  # Windows' own IDs, so OneDrive-moved folders resolve correctly
    "desktop": "B4BFCC3A-DB2C-424C-B029-7FE99A87C641",
    "documents": "FDD39AD0-238F-46AF-ADB4-6C85480369C7",
    "downloads": "374DE290-123F-4565-9164-39C4925E467B",
    "pictures": "33E28130-4E1E-4676-835A-98395C3BC3BB",
    "music": "4BD8D571-6D19-48D3-BE97-422220080E43",
    "videos": "18989B1D-99B5-455B-841C-AB7C74E4DDFC",
}


def known_folder(name: str) -> Path:
    name = name.lower()
    try:
        guid = (ctypes.c_byte * 16).from_buffer_copy(uuid.UUID(_KNOWN_FOLDER_IDS[name]).bytes_le)
        out = ctypes.c_wchar_p()
        if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(guid), 0, None, ctypes.byref(out)) == 0:
            path = Path(out.value)
            ctypes.windll.ole32.CoTaskMemFree(out)
            return path
    except Exception:
        pass
    return HOME / name.capitalize()


KNOWN = {n: known_folder(n) for n in _KNOWN_FOLDER_IDS}
KNOWN["home"] = HOME
PROTECTED = {p.resolve() for p in KNOWN.values()} | {HOME.resolve()}

SECRET_NAMES = re.compile(
    r"(^id_(rsa|dsa|ecdsa|ed25519)|\.(pem|key|ppk|pfx|p12|kdbx|keychain)$|^\.env|credential|password|"
    r"secret|token|wallet|\.ovpn$)", re.I)
PROGRAM_TYPES = {".exe", ".bat", ".cmd", ".com", ".ps1", ".psm1", ".vbs", ".vbe", ".js", ".jse", ".wsf",
                 ".wsh", ".msi", ".msp", ".scr", ".pif", ".lnk", ".reg", ".hta", ".cpl", ".jar", ".url",
                 ".appref-ms", ".msc", ".dll", ".sys", ".inf", ".sh", ".py", ".pyw"}


def resolve(path: str) -> Path:
    """'Downloads\\a.txt', '~/Desktop', 'C:\\Users\\me\\x' -> an absolute path. Relative = in your user folder."""
    p = (path or "").strip().strip('"').strip("'")
    if not p:
        raise Refused("this action needs a path")
    p = os.path.expandvars(os.path.expanduser(p))
    first, _, rest = p.replace("/", "\\").partition("\\")
    if first.lower() in KNOWN:
        return (KNOWN[first.lower()] / rest).resolve() if rest else KNOWN[first.lower()].resolve()
    q = Path(p)
    q = (q if q.is_absolute() else HOME / q).resolve()
    try:  # C:\Users\me\Desktop -> the real Desktop, which OneDrive may have moved
        parts = q.relative_to(HOME.resolve()).parts
        if parts and parts[0].lower() in KNOWN and parts[0].lower() != "home":
            return KNOWN[parts[0].lower()].joinpath(*parts[1:]).resolve()
    except ValueError:
        pass
    return q


def check_user_path(path: Path, what: str = "use") -> Path:
    """Only your own files: inside the user folder, not hidden, not AppData, not keys or passwords."""
    try:
        rel = path.resolve().relative_to(HOME.resolve())
    except ValueError:
        raise Refused(f"I can only {what} files inside your user folder ({HOME}), not {path}")
    for part in rel.parts:
        if part.startswith(".") or part.lower() == "appdata":
            raise Refused(f"{path} is hidden or in a system folder ({part}); I don't touch those")
    if SECRET_NAMES.search(path.name):
        raise Refused(f"{path.name} looks like a key or password file; I don't touch those")
    return path


def check_changeable(path: Path) -> Path:
    check_user_path(path, "change")
    if path.resolve() in PROTECTED:
        raise Refused(f"{path} is one of your main folders; I won't move, overwrite or delete it")
    return path


# ---- small helpers --------------------------------------------------------------------------------
NO_WINDOW = 0x08000000  # CREATE_NO_WINDOW: no console flashing up


def _run(args: list[str], timeout: int = 30) -> str:
    """Run one fixed program with fixed arguments (never through a shell) and return its output."""
    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=timeout, creationflags=NO_WINDOW,
                           encoding="utf-8", errors="replace")
    except FileNotFoundError:
        raise Refused(f"{args[0]} isn't available on this PC")
    except subprocess.TimeoutExpired:
        raise Refused(f"{args[0]} took longer than {timeout}s")
    return (r.stdout or "") + (r.stderr or "")


def _short(text: str, n: int = 1500) -> str:
    text = text.strip()
    return text if len(text) <= n else text[:n] + f"... ({len(text) - n} more characters)"


def _startfile(target: str):
    os.startfile(target)  # Windows' own "open" (ShellExecute): the same as double-clicking it


user32 = ctypes.windll.user32


def _windows(match: str = "") -> list:
    """Visible top-level windows whose title contains `match` (all of them if empty), front-most first."""
    import uiautomation as auto
    own = os.getpid()
    found = []
    with auto.UIAutomationInitializerInThread(debug=False):
        for w in auto.GetRootControl().GetChildren():
            try:
                name = w.Name or ""
                if (not name or w.ProcessId == own or w.ClassName in ("Shell_TrayWnd", "Progman", "WorkerW")
                        or not user32.IsWindowVisible(w.NativeWindowHandle)):
                    continue
                if match.lower() in name.lower():
                    found.append((name, w.NativeWindowHandle))
            except Exception:
                continue
    return found


# ---- the actions ------------------------------------------------------------------------------------
@dataclass
class Spec:
    help: str              # one line for the model: what it does and which fields it uses
    run: Callable          # run(act, ctx) -> result text the model sees next step
    confirm: object = False  # True, or a function(act) -> bool, for "ask the user first"
    describe: Callable | None = None  # describe(act) -> what the user is asked to allow


SPECS: dict[str, Spec] = {}


def action(name, help, confirm=False, describe=None):
    def deco(fn):
        SPECS[name] = Spec(help, fn, confirm, describe)
        return fn
    return deco


# -- opening things --
def normalize_url(text: str) -> str:
    u = (text or "").strip().strip('"')
    if not u:
        raise Refused("open_url needs text = the website address")
    if u.lower().startswith("mailto:"):
        return u
    scheme = re.match(r"^([a-z][a-z0-9+.-]*):(?!\d)", u, re.I)  # "localhost:8080" is a port, not a scheme
    if scheme and scheme.group(1).lower() not in ("http", "https"):
        raise Refused(f"{text!r} isn't a website address (only http, https and mailto)")
    if not scheme:
        u = "https://" + u
    p = urlparse(u)
    if p.scheme.lower() not in ("http", "https") or not p.netloc or " " in p.netloc:
        raise Refused(f"{text!r} isn't a website address (only http, https and mailto)")
    return u


@action("open_url", 'text = a website address, e.g. "tradingview.com". Opens it in the default browser '
        "(better than typing in the address bar). mailto: addresses open an email draft.")
def _open_url(act, ctx):
    url = normalize_url(act.text)
    _startfile(url)
    time.sleep(2.5)
    return f"opened {url}"


@action("read_page", "Reads the text of the web page in front (headlines, prices, an article). You see it in "
        "the result. Needs the Sill browser extension.")
def _read_page(act, ctx):
    return ctx.read_page()


@action("copy_page", 'text = "headlines" or "text". Copies the web page\'s headlines (or all its text) to the '
        "clipboard, then paste with hotkey ctrl+v (e.g. into Notepad). Use it to move a lot of text: never type it out.")
def _copy_page(act, ctx):
    return ctx.copy_page(act.text)


@action("web_search", "text = what to search for. Opens a Google search in the default browser.")
def _web_search(act, ctx):
    if not act.text.strip():
        raise Refused("web_search needs text = what to search for")
    _startfile("https://www.google.com/search?q=" + quote_plus(act.text.strip()))
    time.sleep(2.5)
    return f'searched for "{act.text.strip()}"'


SETTINGS = {
    "display": "display", "screen": "display", "brightness": "display", "night light": "nightlight",
    "sound": "sound", "volume": "sound", "notifications": "notifications", "focus": "quiethours",
    "power": "powersleep", "sleep": "powersleep", "battery": "batterysaver", "storage": "storagesense",
    "bluetooth": "bluetooth", "devices": "bluetooth", "printers": "printers", "mouse": "mousetouchpad",
    "touchpad": "devices-touchpad", "keyboard": "keyboard", "wifi": "network-wifi", "wi-fi": "network-wifi",
    "network": "network-status", "internet": "network-status", "vpn": "network-vpn", "airplane": "network-airplanemode",
    "hotspot": "network-mobilehotspot", "proxy": "network-proxy", "personalization": "personalization",
    "background": "personalization-background", "wallpaper": "personalization-background",
    "colors": "personalization-colors", "dark mode": "personalization-colors", "themes": "themes",
    "lock screen": "lockscreen", "start": "personalization-start", "taskbar": "taskbar", "fonts": "fonts",
    "apps": "appsfeatures", "installed apps": "appsfeatures", "default apps": "defaultapps",
    "startup": "startupapps", "accounts": "yourinfo", "sign-in": "signinoptions", "email": "emailandaccounts",
    "time": "dateandtime", "date": "dateandtime", "language": "regionlanguage", "region": "regionformatting",
    "speech": "speech", "gaming": "gaming-gamebar", "game mode": "gaming-gamemode",
    "accessibility": "easeofaccess", "narrator": "easeofaccess-narrator", "magnifier": "easeofaccess-magnifier",
    "text size": "easeofaccess-display", "privacy": "privacy", "camera": "privacy-webcam",
    "microphone": "privacy-microphone", "location": "privacy-location", "windows update": "windowsupdate",
    "update": "windowsupdate", "security": "windowsdefender", "backup": "backup", "recovery": "recovery",
    "activation": "activation", "about": "about", "system": "system", "clipboard": "clipboard",
    "multitasking": "multitasking", "remote desktop": "remotedesktop",
}


@action("open_settings", 'text = which Settings page, e.g. "bluetooth", "display", "wifi", "sound", '
        '"windows update", "default apps", "dark mode", "storage". Opens that page exactly.')
def _open_settings(act, ctx):
    t = act.text.strip().lower().removeprefix("ms-settings:")
    page = SETTINGS.get(t) or next((v for k, v in SETTINGS.items() if k in t), None)
    if page is None and re.fullmatch(r"[a-z][a-z0-9-]*", t):
        page = t
    if page is None:
        raise Refused(f"I don't know a Settings page called {act.text!r}. Try: " + ", ".join(list(SETTINGS)[:25]))
    _startfile(f"ms-settings:{page}")
    time.sleep(2)
    return f"opened Settings > {page}"


@action("open_folder", 'text = a folder: "downloads", "desktop", "documents", "pictures", "music", '
        '"videos", "home" or a path. Opens it in File Explorer.')
def _open_folder(act, ctx):
    p = resolve(act.text or act.path)
    if not p.is_dir():
        raise Refused(f"there is no folder {p}")
    _startfile(str(p))
    time.sleep(1.5)
    return f"opened folder {p}"


@action("open_file", "path = a document, picture, video, PDF... Opens it in its usual app. "
        "Programs and scripts are refused (use open_app for apps).")
def _open_file(act, ctx):
    p = resolve(act.path or act.text)
    if not p.is_file():
        raise Refused(f"there is no file {p}")
    if p.suffix.lower() in PROGRAM_TYPES:
        raise Refused(f"{p.name} is a program or script; I don't open those. Use open_app for apps")
    _startfile(str(p))
    time.sleep(2)
    return f"opened {p}"


# Apps and Windows tools that can be started exactly, without typing in the Start menu.
APPS = {
    "notepad": "notepad", "paint": "mspaint", "calculator": "calc", "calc": "calc",
    "file explorer": "explorer", "explorer": "explorer", "task manager": "taskmgr",
    "control panel": "control", "device manager": "devmgmt.msc", "disk management": "diskmgmt.msc",
    "services": "services.msc", "event viewer": "eventvwr.msc", "programs and features": "appwiz.cpl",
    "network connections": "ncpa.cpl", "sound control panel": "mmsys.cpl", "system properties": "sysdm.cpl",
    "power options": "powercfg.cpl", "command prompt": "cmd", "cmd": "cmd", "powershell": "powershell",
    "terminal": "wt", "windows terminal": "wt", "snipping tool": "snippingtool",
    "character map": "charmap", "on-screen keyboard": "osk", "resource monitor": "resmon",
    "system information": "msinfo32", "settings": "ms-settings:", "microsoft store": "ms-windows-store:",
    "store": "ms-windows-store:", "camera": "microsoft.windows.camera:", "clock": "ms-clock:",
    "alarms": "ms-clock:", "photos": "ms-photos:", "mail": "outlookmail:", "calendar": "outlookcal:",
    "edge": "microsoft-edge:", "microsoft edge": "microsoft-edge:",
}


def exact_app(name: str) -> str | None:
    return APPS.get(name.strip().lower().removesuffix(" app"))


# -- windows and apps --
@action("switch_to_app", 'text = part of the window title, e.g. "Paint", "Chrome", "Excel". Brings that '
        "open window to the front (restores it if minimized).")
def _switch(act, ctx):
    if not act.text.strip():
        raise Refused("switch_to_app needs text = part of the window's title")
    wins = _windows(act.text.strip())
    if not wins:
        raise Refused(f'no open window has "{act.text}" in its title. Open windows: '
                      + "; ".join(n for n, _ in _windows()[:15]))
    name, hwnd = wins[0]
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 9)  # SW_RESTORE
    import uiautomation as auto
    with auto.UIAutomationInitializerInThread(debug=False):
        auto.ControlFromHandle(hwnd).SetActive()
    time.sleep(0.8)
    return f'switched to "{name}"'


WINDOW_OPS = ("maximize", "minimize", "restore", "snap_left", "snap_right", "show_desktop", "close")


@action("window", "text = maximize | minimize | restore | snap_left | snap_right | show_desktop | close. "
        "Acts on the window in front.",
        confirm=lambda act: act.text.strip().lower() == "close",
        describe=lambda act: "close the window in front" if act.text.strip().lower() == "close" else None)
def _window(act, ctx):
    op = act.text.strip().lower().replace(" ", "_")
    if op not in WINDOW_OPS:
        raise Refused(f"window needs text = one of {', '.join(WINDOW_OPS)}")
    hwnd = user32.GetForegroundWindow()
    if op == "maximize":
        user32.ShowWindow(hwnd, 3)
    elif op == "minimize":
        user32.ShowWindow(hwnd, 6)
    elif op == "restore":
        user32.ShowWindow(hwnd, 9)
    elif op == "snap_left":
        pyautogui.hotkey("win", "left")
    elif op == "snap_right":
        pyautogui.hotkey("win", "right")
    elif op == "show_desktop":
        pyautogui.hotkey("win", "d")
    elif op == "close":
        user32.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE: the app can still ask to save
    time.sleep(0.8)
    return f"window: {op}"


@action("close_app", 'text = part of the window title, e.g. "Notepad". Closes its windows normally (the app '
        "can still ask to save).", confirm=True,
        describe=lambda act: f'close the "{act.text.strip()}" windows ({len(_windows(act.text.strip()))} open)')
def _close_app(act, ctx):
    if not act.text.strip():
        raise Refused("close_app needs text = part of the window's title")
    wins = _windows(act.text.strip())
    if not wins:
        raise Refused(f'no open window has "{act.text}" in its title')
    for _, hwnd in wins:
        user32.PostMessageW(hwnd, 0x0010, 0, 0)
    time.sleep(1.5)
    return f"asked {len(wins)} window(s) to close: " + "; ".join(n for n, _ in wins)


MEDIA = {"play_pause": "playpause", "play": "playpause", "pause": "playpause", "next": "nexttrack",
         "previous": "prevtrack", "mute": "volumemute", "unmute": "volumemute",
         "volume_up": "volumeup", "volume_down": "volumedown"}


@action("media", "text = play_pause | next | previous | mute | volume_up | volume_down; amount = how many "
        "volume steps (each is 2%).")
def _media(act, ctx):
    op = act.text.strip().lower().replace(" ", "_")
    if op not in MEDIA:
        raise Refused(f"media needs text = one of {', '.join(sorted(set(MEDIA)))}")
    times = max(1, min(25, abs(act.amount or 1))) if op.startswith("volume") else 1
    pyautogui.press(MEDIA[op], presses=times, interval=0.03)
    return f"media: {op}" + (f" x{times}" if times > 1 else "")


# -- clipboard --
@action("copy_text", "text = the text to put on the clipboard (exact; then paste with hotkey ctrl+v).")
def _copy_text(act, ctx):
    if not act.text:
        raise Refused("copy_text needs text")
    pyperclip.copy(act.text)
    return f"copied {len(act.text)} characters to the clipboard"


@action("read_clipboard", "Reads the text on the clipboard; you see it in the result.")
def _read_clipboard(act, ctx):
    text = pyperclip.paste() or ""
    return f'clipboard: "{_short(text, 1000)}"' if text else "the clipboard has no text"


# -- information (read only) --
class _Power(ctypes.Structure):
    _fields_ = [("ACLineStatus", ctypes.c_byte), ("BatteryFlag", ctypes.c_byte),
                ("BatteryLifePercent", ctypes.c_byte), ("SystemStatusFlag", ctypes.c_byte),
                ("BatteryLifeTime", wintypes.DWORD), ("BatteryFullLifeTime", wintypes.DWORD)]


class _Mem(ctypes.Structure):
    _fields_ = [("dwLength", wintypes.DWORD), ("dwMemoryLoad", wintypes.DWORD),
                ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]


def _info(kind: str) -> str:
    if kind == "time":
        return datetime.datetime.now().strftime("%A %d %B %Y, %I:%M %p")
    if kind == "battery":
        s = _Power()
        ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(s))
        if s.BatteryFlag == -128 or s.BatteryLifePercent == -1:
            return "no battery (desktop PC)"
        return f"{s.BatteryLifePercent & 0xFF}%, {'charging' if s.ACLineStatus == 1 else 'on battery'}"
    if kind == "disk":
        u = shutil.disk_usage(HOME.anchor)
        return f"{HOME.anchor} {u.free / 1e9:.0f} GB free of {u.total / 1e9:.0f} GB"
    if kind == "memory":
        m = _Mem()
        m.dwLength = ctypes.sizeof(_Mem)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
        return f"{m.ullAvailPhys / 1e9:.1f} GB free of {m.ullTotalPhys / 1e9:.1f} GB ({m.dwMemoryLoad}% used)"
    if kind == "ip":
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.connect(("192.0.2.1", 9))  # picks the outgoing interface; sends nothing
                return f"local IP {s.getsockname()[0]}"
        except OSError:
            return "no network connection"
    if kind == "wifi":
        out = _run(["netsh", "wlan", "show", "interfaces"], 10)
        ssid = re.search(r"^\s*SSID\s*:\s*(.+)$", out, re.M)
        sig = re.search(r"^\s*Signal\s*:\s*(.+)$", out, re.M)
        return f"Wi-Fi: {ssid.group(1).strip()} ({sig.group(1).strip() if sig else '?'})" if ssid \
            else "Wi-Fi: not connected"
    if kind == "windows":
        return "open windows: " + "; ".join(n for n, _ in _windows()[:25])
    raise Refused(f"unknown info {kind!r}")


INFO_KINDS = ("time", "battery", "disk", "memory", "ip", "wifi", "windows")


@action("system_info", "text = time | battery | disk | memory | ip | wifi | windows | all. You see the answer "
        "in the result.")
def _system_info(act, ctx):
    kind = act.text.strip().lower() or "all"
    kinds = INFO_KINDS if kind == "all" else (kind,)
    if kind != "all" and kind not in INFO_KINDS:
        raise Refused(f"system_info needs text = one of {', '.join(INFO_KINDS)}, all")
    return "; ".join(f"{k}: {_info(k)}" for k in kinds)


@action("wifi_connect", "text = the name of a Wi-Fi network this PC has joined before. Connects to it.")
def _wifi_connect(act, ctx):
    name = act.text.strip()
    profiles = re.findall(r":\s*(.+)$", _run(["netsh", "wlan", "show", "profiles"], 10), re.M)
    profiles = [p.strip() for p in profiles if p.strip()]
    if name not in profiles:
        raise Refused(f"no saved Wi-Fi network called {name!r}. Saved: {', '.join(profiles[:20]) or 'none'}")
    return _short(_run(["netsh", "wlan", "connect", f"name={name}"], 20), 300)


# -- files (only inside your user folder) --
TEXT_LIMIT = 200_000


@action("list_folder", 'path = a folder (e.g. "downloads"). You see its contents in the result.')
def _list_folder(act, ctx):
    p = check_user_path(resolve(act.path or act.text), "look at")
    if not p.is_dir():
        raise Refused(f"there is no folder {p}")
    items = sorted(p.iterdir(), key=lambda q: (not q.is_dir(), q.name.lower()))
    items = [q for q in items if not q.name.startswith(".")]
    shown = [q.name + ("\\" if q.is_dir() else "") for q in items[:60]]
    more = f" ...and {len(items) - 60} more" if len(items) > 60 else ""
    return f"{p} has {len(items)} items: " + ", ".join(shown) + more


@action("find_files", 'text = a name pattern like "*.pdf" or "*report*"; path = folder to search in '
        "(default: your user folder). You see up to 30 matches.")
def _find_files(act, ctx):
    pattern = act.text.strip() or "*"
    if "*" not in pattern and "?" not in pattern:
        pattern = f"*{pattern}*"
    root = check_user_path(resolve(act.path) if act.path.strip() else HOME, "search")
    found, deadline = [], time.monotonic() + 6
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if not d.startswith(".") and d.lower() != "appdata"
                       and d.lower() not in ("node_modules", "__pycache__")]
        for f in filenames:
            if Path(f).match(pattern) and not SECRET_NAMES.search(f):
                found.append(str(Path(dirpath) / f))
                if len(found) >= 30:
                    break
        if len(found) >= 30 or time.monotonic() > deadline:
            break
    return f"{len(found)} found" + (" (stopped early)" if time.monotonic() > deadline else "") + ": " \
        + "; ".join(found) if found else f"no files matching {pattern} in {root}"


@action("read_file", "path = a text file (.txt, .csv, .md, .json...). You see the start of it in the result.")
def _read_file(act, ctx):
    p = check_user_path(resolve(act.path or act.text), "read")
    if not p.is_file():
        raise Refused(f"there is no file {p}")
    if p.stat().st_size > TEXT_LIMIT:
        raise Refused(f"{p.name} is {p.stat().st_size // 1000} KB; I only read text files up to 200 KB")
    data = p.read_bytes()
    if b"\0" in data[:4000]:
        raise Refused(f"{p.name} isn't a text file")
    text = data.decode("utf-8", errors="replace")
    if not text.strip():  # say so plainly: given "notes.txt: " the model invented a shopping list
        return f"{p.name} is EMPTY: it has no text in it at all"
    return f"{p.name} contains: " + _short(text, 3000)


def _exists_note(act):
    """Ask first only when a file with something in it would be replaced (not an empty one)."""
    try:
        p = resolve(act.path)
        return p.is_file() and p.stat().st_size > 0
    except (Refused, OSError):
        return False


@action("write_file", "path = the file to create, text = its content. Asks the user first if the file "
        "already exists (it would be replaced).", confirm=_exists_note,
        describe=lambda act: f"replace the existing file {resolve(act.path)}")
def _write_file(act, ctx):
    p = check_changeable(resolve(act.path))
    if not act.text:
        raise Refused("write_file needs text = what to put in the file")
    if len(act.text) > TEXT_LIMIT:
        raise Refused("that's too much text for one file")
    if p.is_dir():
        raise Refused(f"{p} is a folder")
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(act.text, encoding="utf-8")
    return f"wrote {len(act.text)} characters to {p}"


@action("new_document", 'text = "word", "excel" or "powerpoint". Opens a NEW blank document and brings it to '
        "the front, ready to paste or type into. Use it instead of open_app or switch_to_app for these apps, "
        "so you never paste into a document that was already open.")
def _new_document(act, ctx):
    app = office.office_app(act.text or act.path or "word")
    if not app:
        raise Refused('new_document works with "word", "excel" or "powerpoint"')
    try:
        return office.new_document(app)
    except OSError as e:
        raise Refused(f"couldn't start {app}: is Microsoft Office installed? ({e})")


@action("word_document", 'Writes a formatted Word file (.docx) and opens it in Word. text = the content, '
        'with "# Title", "## Heading", "- bullet" and **bold** for formatting (or text = "clipboard" to use '
        "what's on the clipboard: its first line becomes the title, numbered lines become headings). "
        "path = where to save it (optional: Documents\\<title>.docx). Never replaces a file. Use this to "
        "make or \"format nicely\" a Word document: don't click around in Word.")
def _word_document(act, ctx):
    text = act.text or ""
    if text.strip().lower() in ("clipboard", "the clipboard", "from clipboard", "paste"):
        text = ctx.clipboard_text() if hasattr(ctx, "clipboard_text") else ""
        if not text.strip():
            raise Refused("the clipboard has no text in it")
    if not text.strip():
        raise Refused('word_document needs text = the content (or "clipboard")')
    if len(text) > TEXT_LIMIT:
        raise Refused("that's too much text for one document")
    first = next((l.strip().lstrip("#").strip() for l in text.splitlines() if l.strip()), "Document")
    name = re.sub(r'[\\/:*?"<>|]+', "", first)[:60].strip() or "Document"
    p = resolve(act.path) if act.path.strip() else known_folder("documents") / f"{name}.docx"
    if p.is_dir():
        p = p / f"{name}.docx"
    if p.suffix.lower() != ".docx":
        p = p.with_suffix(".docx")
    p = office.free_name(check_changeable(p))
    n = office.build_docx(text, p)
    _startfile(str(p))
    return f"wrote a formatted Word document with {n} paragraphs to {p} and opened it in Word"


def _tv_interval(res: str) -> str:
    """TradingView's resolution ("15", "60", "240", "1D", "W") -> "15m", "1h", "4h", "1d", "1w"."""
    r = str(res).strip().upper()
    if r.isdigit():
        n = int(r)
        return f"{n // 60}h" if n % 60 == 0 else f"{n}m"
    m = re.fullmatch(r"(\d*)([DWMS])", r)
    if m:
        return f"{m.group(1) or 1}{ {'D': 'd', 'W': 'w', 'M': 'd', 'S': 's'}[m.group(2)]}"
    return r.lower()


def _same_symbol(a: str, b: str) -> bool:
    """"CLOUSDT" and "MP:CLOUSDT", "BTC/USD" and "BITSTAMP:BTCUSD" name the same market."""
    norm = lambda s: re.sub(r"[^A-Z0-9]", "", str(s).upper().rpartition(":")[2]).removesuffix("PERP")
    return bool(a and b) and norm(a) == norm(b)


def _chart_bars(ctx, sym: str, iv: str):
    """The candles the chart in front has loaded, if it shows this symbol at this interval (else None)."""
    try:
        info = ctx.chart("info")
        if (sym and not _same_symbol(sym, info["symbol"])) or (iv and _tv_interval(info["resolution"]) != iv):
            return None
        bars = [tuple(b) for b in ctx.chart("bars", {"count": 400}).get("bars", [])]
    except (ValueError, OSError, KeyError, TypeError):
        return None
    return (info["symbol"], _tv_interval(info["resolution"]), bars) if len(bars) >= 30 else None


def _levels_for(act, ctx):
    """(symbol, interval, levels, n) for text like "BTCUSD 15m", or for the chart in front. The chart's own
    candles come first: they are exactly what the user sees, and many symbols (an exchange's own futures)
    aren't in any public feed."""
    words = (act.text or "").replace(",", " ").split()
    sym = next((w for w in words if not re.fullmatch(r"\d+[a-zA-Z]*|[a-zA-Z]{1,3}", w) or ":" in w), "")
    iv = next((w for w in words if re.fullmatch(r"\d+\s*(m|min|h|hr|d|w)?|[dDwW]", w)), "")
    iv = _tv_interval(iv) if iv and iv.isdigit() else iv
    own = _chart_bars(ctx, sym, iv)
    if own:
        sym, iv, bars = own
        return sym, iv, markets.find_levels(bars), len(bars)
    if not sym or not iv:
        try:
            info = ctx.chart("info")
        except (ValueError, OSError):
            info = None
        if not sym and not info:
            raise Refused('market_levels needs text = the symbol and timeframe, e.g. "BTCUSD 15m" '
                          "(or a TradingView chart in front)")
        sym = sym or info["symbol"]
        iv = iv or (_tv_interval(info["resolution"]) if info else "15m")
    try:
        bars = markets.candles(sym, iv)
        return sym, iv, markets.find_levels(bars), len(bars)
    except (markets.MarketError, requests.RequestException) as e:
        raise Refused(f"couldn't get prices for {sym}: {e}. If its chart is on screen, open that chart in "
                      "front and use market_levels with empty text (it reads the chart's own candles)")


@action("market_levels", 'text = symbol and timeframe, e.g. "BTCUSD 15m", "NIFTY 1h", "TSLA 1d" (or empty: '
        "the chart in front, on TradingView or any site with a TradingView-style chart, using the chart's "
        "own candles). Works out support and resistance zones from real candle data "
        "and says what they are. Then chart_draw with text \"levels\" draws them on the chart.")
def _market_levels(act, ctx):
    sym, iv, lv, n = _levels_for(act, ctx)
    ctx.last_levels = (sym, iv, lv)
    return markets.describe(sym, iv, lv)


def _zone_label(z):
    return f"{z['kind'].capitalize()} {markets.fmt(z['low'])}–{markets.fmt(z['high'])}"


def _parse_drawing(text: str) -> dict:
    """"support 45180-45260; resistance 47950 - 48050; line 46500" -> zones and lines."""
    zones, lines = [], []
    for part in re.split(r"[;\n]|,\s*(?=[a-zA-Z])", text):
        kind = next((k for k in ("support", "resistance") if k in part.lower()), "level")
        nums = [float(x.replace(",", "")) for x in re.findall(r"\d[\d,]*\.?\d*", part)]
        if len(nums) >= 2:
            lo, hi = sorted(nums[:2])
            zones.append({"low": lo, "high": hi, "kind": kind,
                          "label": f"{kind.capitalize()} {markets.fmt(lo)}–{markets.fmt(hi)}"})
        elif len(nums) == 1:
            lines.append({"price": nums[0], "kind": kind, "label": f"{kind.capitalize()} {markets.fmt(nums[0])}"})
    return {"zones": zones, "lines": lines}


@action("chart_draw", 'Draws on the chart in front at exact prices (no mouse): tradingview.com or any site '
        "with a TradingView-style chart (exchanges, brokers). " 'text = "levels" '
        "(the zones market_levels found for this chart), or zones and lines like "
        '"support 45180-45260; resistance 47950-48050; line 46500", or "clear" (removes only what Sill '
        "drew). Never draw on a chart with click or drag (on exchanges a click can place an order).")
def _chart_draw(act, ctx):
    text = (act.text or "").strip()
    if text.lower() in ("clear", "remove", "erase", "clear drawings"):
        r = ctx.chart("clear")
        return f"removed {r.get('removed', 0)} drawings Sill had made on {r.get('symbol', 'the chart')}"
    info = ctx.chart("info")
    if not text or text.lower() in ("levels", "zones", "support and resistance", "support resistance", "s/r"):
        last = getattr(ctx, "last_levels", None)
        if not last or not _same_symbol(last[0], info["symbol"]) or _tv_interval(info["resolution"]) != last[1]:
            sym, iv, lv, _ = _levels_for(type(act)("market_levels", text=""), ctx)
            ctx.last_levels = last = (sym, iv, lv)
        lv = last[2]
        zones = [{"low": z["low"], "high": z["high"], "kind": z["kind"], "label": _zone_label(z)}
                 for z in lv["support"] + lv["resistance"]]
        args = {"zones": zones, "from": lv["from"], "to": lv["to"]}
    else:
        args = _parse_drawing(text)
        if not args["zones"] and not args["lines"]:
            raise Refused('chart_draw needs prices, e.g. "support 45180-45260; line 46500", or "levels"')
    r = ctx.chart("draw", args)
    what = "; ".join([z["label"] for z in args["zones"]] + [l["label"] for l in args.get("lines", [])])
    return f"drew {r.get('drawn', 0)} on {r.get('symbol')} ({r.get('resolution')}): {what}"


@action("paint_draw", "Draws a whole picture in Windows Paint (in front) in one step, with Paint's own shapes "
        "and colours at exact positions. text = one shape per line in a picture 800 wide and 500 high (x right, "
        "y down): oval|rect|roundrect|triangle|righttriangle|diamond|pentagon|hexagon|star|heart|cloud|lightning|"
        "arrow x y w h (top-left corner, size) | circle cx cy r | line x1 y1 x2 y2 [x3 y3 ...] | "
        'text x y "words" size=24 (letter height). Options: stroke=colour (outline or text colour, default black) fill=colour. Later shapes go on top. '
        "Colours: black, gray, darkred, red, orange, yellow, green, turquoise, blue, purple, white, lightgray, "
        "brown, pink, gold, lightyellow, lime, lightblue, bluegray, lavender. Example: rect 0 380 800 120 "
        "fill=lime stroke=green; rect 450 200 220 180 fill=lightyellow; triangle 430 110 260 90 fill=red; "
        "circle 120 90 45 fill=yellow stroke=orange. Never draw in Paint with click or drag when this works.")
def _paint_draw(act, ctx):
    try:
        return ctx.paint_draw(act.text or "")
    except paint.PaintError as e:
        raise Refused(f"couldn't read the drawing: {e}")


@action("excalidraw_draw", "Draws a whole picture or diagram on the Excalidraw board in front, all at once at "
        "exact positions (no mouse). text = one shape per line, x right and y down in pixels (a picture is "
        "about 600 x 400): rect x y w h | ellipse x y w h | circle cx cy r | diamond x y w h | "
        "triangle x1 y1 x2 y2 x3 y3 | polygon x1 y1 ... | line x1 y1 x2 y2 ... | arrow x1 y1 x2 y2 | "
        'text x y "words". Options: fill=yellow stroke=orange width=1|2|4 style=dashed size=28 round=yes. '
        'A "label" in quotes on a shape is written in its middle. Colours: red, lightred, green, lightgreen, '
        "blue, lightblue, yellow, orange, purple, lavender, brown, gray, black, white, #hex. Example: "
        "rect 100 200 240 160 fill=lightred stroke=red; triangle 80 200 220 100 360 200 fill=red; "
        'circle 480 80 40 fill=yellow stroke=orange; text 120 400 "My house" size=28. '
        "Open https://excalidraw.com first. Never draw on Excalidraw with click or drag.")
def _excalidraw_draw(act, ctx):
    try:
        elements = sketch.parse(act.text or "")
    except sketch.SketchError as e:
        raise Refused(f"couldn't read the drawing: {e}")
    r = ctx.sketch(sketch.clipboard_json(elements))  # tagged, so excalidraw_edit can remove it later
    kinds = {}
    for e in elements:
        kinds[e["type"]] = kinds.get(e["type"], 0) + 1
    return (f"drew {len(elements)} shapes on the Excalidraw board ("
            + ", ".join(f"{n} {k}" for k, n in kinds.items()) + "), in the middle of the board. "
            "Check the screenshot; to change something, draw the fix as another excalidraw_draw")


EDIT_MODES = (
    (re.compile(r"\b(under|underneath|behind|around|overlap\w*|everything else|other|others|old|rest|except|only)\b"), "remove-under-last"),
    (re.compile(r"\b(all|every)\b.*\b(sill|your|you)\b|\b(sill|your)\b.*\bdrawings\b"), "remove-all-sill"),
    (re.compile(r"\b(last|latest|new|newest|that|it|this|undo)\b"), "remove-last"),
)


@action("excalidraw_edit", 'Removes things from the Excalidraw board in front, exactly (Ctrl+Z undoes it). text = '
        '"remove what\'s under the last drawing" (other shapes overlapping Sill\'s latest drawing, e.g. an old '
        'picture it was drawn on: keeps only the new drawing there), "remove the last drawing", or "remove all '
        'Sill drawings". It never removes the rest of the board. To change a drawing: remove the last '
        "drawing, then excalidraw_draw the new version.")
def _excalidraw_edit(act, ctx):
    text = (act.text or "").lower()
    removing = re.search(r"\b(remove|delete|erase|clear|undo|get rid|take away|wipe|only have|keep only)\b", text)
    mode = next((m for rx, m in EDIT_MODES if rx.search(text)), None) if removing else None
    if not mode:
        raise Refused('excalidraw_edit: say "remove what\'s under the last drawing", "remove the last drawing" '
                      'or "remove all Sill drawings"')
    r = ctx.sketch_edit(mode)
    if not r.get("removed"):
        return "nothing to remove: no shapes matched (" + mode.replace("-", " ") + ")"
    kinds = ", ".join(f"{n} {k}" for k, n in r.get("kinds", {}).items())
    return (f"removed {r['removed']} shapes ({kinds}) from the board; {r.get('left', '?')} shapes are left. "
            "Ctrl+Z on the board would undo it")


@action("page_script", "Runs a short JavaScript in the web page in front (the page's own world, so it can use "
        "the site's own objects and APIs) and gives back what it returns. text = the code; end with "
        "return <what you want back>; await works. Use it to inspect a page you can't handle by clicking "
        "(find a site's API, a canvas app's internals, hidden data), or to do something exactly. Not allowed: "
        "cookies, browser storage, password fields, network requests, eval, leaving the page. It asks the "
        "user first on banking/payment/email/account pages and for scripts that submit or remove things.",
        confirm=lambda act: True, describe=lambda act: pagescript.describe(act.text, getattr(act, "page_url", "")))
def _page_script(act, ctx):
    try:
        code = pagescript.check(act.text)
    except pagescript.ScriptRefused as e:
        raise Refused(str(e))
    r = ctx.page_script(code)
    value = r.get("value")
    shown = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    if shown is None or shown == "null":
        shown = "(nothing: end the script with return ...)"
    if len(shown) > 3000:
        shown = shown[:3000] + f"... ({len(shown) - 3000} more characters)"
    return f"the script returned: {shown}"


@action("save_recipe", 'Saves what worked on a site so next time you can do it straight away. text = "title :: '
        'how (the steps, or the page_script code that worked)", path = the site (e.g. tradingview.com; '
        "empty = the page in front). Save one after you found a non-obvious way that worked. The user "
        "approves each recipe.", confirm=True,
        describe=lambda act: f"save a recipe for {pagescript.host(act.path) or 'this site'}: {(act.text or '')[:200]}")
def _save_recipe(act, ctx):
    title, _, how = (act.text or "").partition("::")
    site = act.path or getattr(ctx, "page_url", "") or ""
    try:
        r = pagescript.save_recipe(site, title, how)
    except pagescript.ScriptRefused as e:
        raise Refused(str(e))
    return f"saved the recipe \"{r['title']}\" for {r['site']}; it will be shown on that site from now on"


@action("create_folder", "path = the new folder.")
def _create_folder(act, ctx):
    p = check_changeable(resolve(act.path or act.text))
    if p.exists():
        return f"{p} already exists"
    p.mkdir(parents=True)
    return f"created folder {p}"


def _dest(act, src: Path) -> Path | None:
    """to_path (or text, as older replies did). A bare name like "backup.txt" means: next to the source."""
    to = (act.to_path or act.text).strip().strip('"')
    if not to:
        return None
    if not any(ch in to for ch in "\\/:~%") and to.lower() not in KNOWN:
        return (src.parent / to).resolve()
    return resolve(to)


def _src_dst(act, what):
    src = check_changeable(resolve(act.path))
    if not src.exists():
        raise Refused(f"there is no {src}")
    dst = _dest(act, src)
    if dst is None:
        raise Refused(f"{what} needs to_path = where to (a folder, a new name, or a full path)")
    if dst.is_dir():
        dst = dst / src.name
    check_changeable(dst)
    if dst.exists():
        raise Refused(f"{dst} already exists; I won't overwrite it")
    return src, dst


@action("copy_file", "path = file or folder to copy, to_path = destination folder, new name or full path. Never overwrites.")
def _copy(act, ctx):
    src, dst = _src_dst(act, "copy_file")
    (shutil.copytree if src.is_dir() else shutil.copy2)(src, dst)
    return f"copied {src} to {dst}"


def _moves_elsewhere(act) -> bool:
    """A rename in the same folder is easy to undo, so it doesn't ask; moving somewhere else does."""
    try:
        src = resolve(act.path)
        dst = _dest(act, src)
        return dst is None or dst.parent != src.parent
    except Refused:
        return True


@action("move_file", "path = file or folder, to_path = destination folder, new name or full path. Use it to "
        "rename (to_path = the new name). Never overwrites.",
        confirm=_moves_elsewhere,
        describe=lambda act: f"move {resolve(act.path)} to {_dest(act, resolve(act.path))}")
def _move(act, ctx):
    src, dst = _src_dst(act, "move_file")
    shutil.move(str(src), str(dst))
    return f"moved {src} to {dst}"


class _SHFILEOP(ctypes.Structure):
    _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT), ("pFrom", wintypes.LPCWSTR),
                ("pTo", wintypes.LPCWSTR), ("fFlags", ctypes.c_ushort), ("fAnyOperationsAborted", wintypes.BOOL),
                ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", wintypes.LPCWSTR)]


def recycle(path: Path):
    """Move to the Recycle Bin (Windows' own delete with undo). Never deletes permanently."""
    op = _SHFILEOP()
    op.wFunc = 3  # FO_DELETE
    op.pFrom = str(path) + "\0"  # the list ends with a second NUL; ctypes adds one
    op.fFlags = 0x0040 | 0x0010 | 0x0004 | 0x0400  # ALLOWUNDO | NOCONFIRMATION | SILENT | NOERRORUI
    if ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op)) != 0 or op.fAnyOperationsAborted:
        raise Refused(f"Windows couldn't move {path} to the Recycle Bin")
    if path.exists():
        raise Refused(f"{path} is still there; it may be in use")


def _delete_desc(act):
    p = resolve(act.path or act.text)
    if p.is_dir():
        n = sum(1 for _ in p.rglob("*"))
        return f"move the folder {p} and the {n} items in it to the Recycle Bin"
    return f"move {p} to the Recycle Bin"


@action("delete_file", "path = file or folder. Moves it to the Recycle Bin (it can be restored). "
        "Always asks the user first.", confirm=True, describe=_delete_desc)
def _delete(act, ctx):
    p = check_changeable(resolve(act.path or act.text))
    if not p.exists():
        raise Refused(f"there is no {p}")
    recycle(p)
    return f"moved {p} to the Recycle Bin"


@action("zip", "path = file or folder, to_path = the .zip file to create (\"\" = next to it).")
def _zip(act, ctx):
    src = check_user_path(resolve(act.path), "zip")
    if not src.exists():
        raise Refused(f"there is no {src}")
    dst = _dest(act, src) or src.with_suffix(".zip")
    if dst.suffix.lower() != ".zip":
        dst = dst.with_suffix(".zip")
    check_changeable(dst)
    if dst.exists():
        raise Refused(f"{dst} already exists; I won't overwrite it")
    with zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as z:
        if src.is_dir():
            for f in src.rglob("*"):
                if f.is_file():
                    z.write(f, f.relative_to(src.parent))
        else:
            z.write(src, src.name)
    return f"created {dst}"


@action("unzip", "path = a .zip file, to_path = a NEW folder to extract into (\"\" = next to it).")
def _unzip(act, ctx):
    src = check_user_path(resolve(act.path), "unzip")
    if not zipfile.is_zipfile(src):
        raise Refused(f"{src} isn't a zip file")
    dst = _dest(act, src) or src.with_suffix("")
    check_changeable(dst)
    if dst.exists():
        raise Refused(f"{dst} already exists; pick a new folder name")
    with zipfile.ZipFile(src) as z:
        for n in z.namelist():  # refuse "zip slip" entries that would land outside the folder
            if not (dst / n).resolve().is_relative_to(dst.resolve()):
                raise Refused("that zip has unsafe paths in it; not extracting")
        z.extractall(dst)
    return f"extracted {src.name} into {dst}"


@action("print_file", "path = a document to print on the default printer.", confirm=True,
        describe=lambda act: f"print {resolve(act.path or act.text)} on the default printer")
def _print(act, ctx):
    p = check_user_path(resolve(act.path or act.text), "print")
    if not p.is_file() or p.suffix.lower() in PROGRAM_TYPES:
        raise Refused(f"{p} isn't a document I can print")
    os.startfile(str(p), "print")
    return f"sent {p.name} to the printer"


@action("save_screenshot", "path = a folder or .png file to save to (\"\" = Pictures\\Sill). Saves the whole screen.")
def _screenshot(act, ctx):
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    where = (act.path or act.to_path or act.text).strip()  # the model puts the folder in any of these
    p = resolve(where) if where else KNOWN["pictures"] / "Sill"
    if not where or p.is_dir():  # a folder: a new file in it
        p = p / f"screenshot-{stamp}.png"
    if p.suffix.lower() != ".png":
        p = p.with_suffix(".png")
    check_changeable(p)
    if p.exists():
        raise Refused(f"{p} already exists")
    p.parent.mkdir(parents=True, exist_ok=True)
    ctx.save_screenshot(p)
    return f"saved a screenshot to {p}"


# -- system (always asks) --
@action("set_theme", "text = dark | light. Switches Windows and apps to dark or light mode.",
        confirm=True, describe=lambda act: f"switch Windows to {act.text.strip().lower()} mode")
def _theme(act, ctx):
    mode = act.text.strip().lower()
    if mode not in ("dark", "light"):
        raise Refused("set_theme needs text = dark or light")
    import winreg
    key = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                         r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize", 0, winreg.KEY_SET_VALUE)
    for name in ("AppsUseLightTheme", "SystemUsesLightTheme"):
        winreg.SetValueEx(key, name, 0, winreg.REG_DWORD, 1 if mode == "light" else 0)
    winreg.CloseKey(key)
    return f"switched to {mode} mode"


@action("lock_pc", "Locks the PC (back to the sign-in screen).", confirm=True,
        describe=lambda act: "lock the PC")
def _lock(act, ctx):
    user32.LockWorkStation()
    return "locked the PC"


POWER = {"sleep": ["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"],
         "restart": ["shutdown", "/r", "/t", "30"], "shutdown": ["shutdown", "/s", "/t", "30"],
         "sign_out": ["shutdown", "/l"]}


@action("power", "text = sleep | restart | shutdown | sign_out. Restart and shutdown "
        "wait 30 seconds (cancel with: shutdown /a).", confirm=True,
        describe=lambda act: f"{act.text.strip().lower().replace('_', ' ')} the PC")
def _power(act, ctx):
    op = act.text.strip().lower().replace(" ", "_")
    if op not in POWER:
        raise Refused(f"power needs text = one of {', '.join(POWER)}")
    subprocess.Popen(POWER[op], creationflags=NO_WINDOW)
    return f"power: {op}" + (" in 30 seconds" if op in ("restart", "shutdown") else "")


# -- apps via winget --
WINGET_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.+_-]{1,100}$")


@action("search_app", 'text = app name, e.g. "vlc". Searches winget; you see app names and IDs in the result.')
def _search_app(act, ctx):
    if not act.text.strip():
        raise Refused("search_app needs text = the app's name")
    out = _run(["winget", "search", act.text.strip(), "--accept-source-agreements", "--count", "8"], 60)
    return _short(out, 1500)


@action("install_app", "text = the exact winget ID from search_app (e.g. VideoLAN.VLC). Downloads and installs "
        "it and accepts its license.", confirm=True,
        describe=lambda act: f"install {act.text.strip()} with winget (downloads it and accepts its license terms)")
def _install(act, ctx):
    app_id = act.text.strip()
    if not WINGET_ID.match(app_id):
        raise Refused("install_app needs text = an exact winget ID like VideoLAN.VLC (use search_app first)")
    out = _run(["winget", "install", "--exact", "--id", app_id, "--accept-package-agreements",
                "--accept-source-agreements", "--disable-interactivity"], 900)
    return _short(out, 800)


@action("uninstall_app", "text = the exact winget ID of an installed app. Asks the user first.", confirm=True,
        describe=lambda act: f"uninstall {act.text.strip()}")
def _uninstall(act, ctx):
    app_id = act.text.strip()
    if not WINGET_ID.match(app_id):
        raise Refused("uninstall_app needs text = an exact winget ID")
    out = _run(["winget", "uninstall", "--exact", "--id", app_id, "--disable-interactivity"], 600)
    return _short(out, 800)


# ---- used by agent.py ---------------------------------------------------------------------------------
NAMES = list(SPECS)


# Asked in every mode: these delete things or could damage Windows. Everything else marked
# "confirm" above is only asked with SILL_ASK=careful.
ALWAYS_ASK = {"delete_file", "write_file", "uninstall_app", "page_script", "save_recipe"}  # write_file: only when replacing content


def needs_confirm(act, careful: bool = False) -> bool:
    spec = SPECS.get(act.action)
    if spec is None or (not careful and act.action not in ALWAYS_ASK):
        return False
    c = spec.confirm
    return bool(c(act) if callable(c) else c)


def describe(act) -> str:
    spec = SPECS[act.action]
    if spec.describe and needs_confirm(act):
        try:
            d = spec.describe(act)
            if d:
                return d
        except Exception:
            pass
    bits = [act.action.replace("_", " ")]
    if act.path:
        bits.append(act.path)
    if act.text:
        t = act.text if len(act.text) <= 50 else act.text[:47] + "..."
        bits.append(f"-> {t}" if act.path else t)
    return " ".join(bits)


def run(act, ctx) -> str:
    return SPECS[act.action].run(act, ctx)


def prompt_lines() -> str:
    return "\n".join(f"- {n}: {s.help}" for n, s in SPECS.items())

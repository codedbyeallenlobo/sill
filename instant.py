"""Instant commands: short everyday requests that Sill does at once, with no model call.

"scroll down", "next tab", "zoom in", "go back", "undo", "press ctrl+s", "open notepad", "open downloads",
"go to youtube.com", "google weather in Mumbai", "volume up 5", "mute", "minimize", "snap left",
"switch to Chrome", "dark mode", "what time is it", "battery", "take a screenshot", "type hello"...

A match becomes ordinary Sill actions (the same JSON the model writes), so they go through the same safety
rules, confirmations, dry run and log as everything else. Anything longer or less clear ("open Paint and
draw a cat", "type a reply to Anna", "scroll to the comments") returns None and goes to the model as before.
"again" or "a little more" right after a scroll repeats it.
"""
from __future__ import annotations

import re
import time

# Words that make a request a task for the model rather than an instant command.
TASKY = re.compile(r"\b(and|then|in|into|on|onto|to|with|for|from|at|about|after|before|until|so|that|which|if|"
                   r"where|when|while|my|all|every)\b|[,;:!?]", re.I)
POLITE = re.compile(r"^(?:(?:please|hey sill|ok sill|sill|can you|could you|would you|just|now)[,\s]+)+", re.I)
TRAILING = re.compile(r"(?:[,\s]+(?:please|now|for me))+[.!]*$|[.!]+$", re.I)

# Keys Windows apps share. Browser ones (tabs, back, reload) also work in File Explorer and most editors.
KEYS = {
    "next tab": "ctrl+tab", "previous tab": "ctrl+shift+tab", "prev tab": "ctrl+shift+tab",
    "last tab": "ctrl+shift+tab", "new tab": "ctrl+t", "close tab": "ctrl+w", "close this tab": "ctrl+w",
    "reopen tab": "ctrl+shift+t", "reopen closed tab": "ctrl+shift+t", "reopen the closed tab": "ctrl+shift+t",
    "new window": "ctrl+n", "go back": "alt+left", "back": "alt+left", "go forward": "alt+right",
    "forward": "alt+right", "reload": "f5", "refresh": "f5", "reload the page": "f5", "refresh the page": "f5",
    "zoom in": "ctrl+=", "zoom out": "ctrl+-", "reset zoom": "ctrl+0", "zoom reset": "ctrl+0",
    "undo": "ctrl+z", "undo that": "ctrl+z", "redo": "ctrl+y", "copy": "ctrl+c", "copy that": "ctrl+c",
    "paste": "ctrl+v", "paste it": "ctrl+v", "cut": "ctrl+x", "select all": "ctrl+a", "save": "ctrl+s",
    "save it": "ctrl+s", "save this": "ctrl+s", "find": "ctrl+f", "find on page": "ctrl+f", "print": "ctrl+p",
    "full screen": "f11", "fullscreen": "f11", "exit full screen": "f11", "go to top": "ctrl+home",
    "top of the page": "ctrl+home", "go to bottom": "ctrl+end", "bottom of the page": "ctrl+end",
    "enter": "enter", "escape": "esc", "esc": "esc", "tab": "tab", "start menu": "win",
    "open start": "win", "task view": "win+tab", "show all windows": "win+tab", "switch window": "alt+tab",
    "next window": "alt+tab", "task manager": "ctrl+shift+esc", "open task manager": "ctrl+shift+esc",
    "emoji": "win+.", "open emoji panel": "win+.", "clipboard history": "win+v", "action center": "win+a",
    "quick settings": "win+a", "notifications": "win+n", "search": "win+s", "new desktop": "win+ctrl+d",
    "next desktop": "win+ctrl+right", "previous desktop": "win+ctrl+left",
}
WINDOW = {
    "minimize": "minimize", "minimise": "minimize", "minimize this": "minimize", "minimize window": "minimize",
    "maximize": "maximize", "maximise": "maximize", "maximize this": "maximize", "maximize window": "maximize",
    "restore": "restore", "restore window": "restore", "snap left": "snap_left", "snap right": "snap_right",
    "show desktop": "show_desktop", "show the desktop": "show_desktop", "go to desktop": "show_desktop",
    "minimize everything": "show_desktop", "minimize all": "show_desktop", "close this window": "close",
    "close window": "close", "close the window": "close",
}
MEDIA = {
    "play": "play_pause", "pause": "play_pause", "play pause": "play_pause", "resume": "play_pause",
    "next track": "next", "next song": "next", "skip": "next", "skip song": "next", "previous track": "previous",
    "previous song": "previous", "last song": "previous", "mute": "mute", "unmute": "mute",
    "mute sound": "mute", "mute the sound": "mute",
}
INFO = {
    "what time is it": "time", "what's the time": "time", "whats the time": "time", "time": "time",
    "what's the date": "time", "whats the date": "time", "what day is it": "time", "date": "time",
    "battery": "battery", "battery level": "battery", "how much battery": "battery",
    "how much battery is left": "battery", "disk space": "disk", "free space": "disk",
    "how much space is left": "disk", "memory": "memory", "ram": "memory", "ip address": "ip",
    "what's my ip": "ip", "whats my ip": "ip", "my ip": "ip", "wifi": "wifi", "which wifi": "wifi",
    "open windows": "windows", "what windows are open": "windows", "system info": "all",
}
THEME = {"dark mode": "dark", "turn on dark mode": "dark", "switch to dark mode": "dark", "light mode": "light",
         "turn on light mode": "light", "switch to light mode": "light", "turn off dark mode": "light"}
FOLDERS = ("downloads", "documents", "desktop", "pictures", "photos", "music", "videos", "home")
SCREENSHOT = re.compile(r"(?:take|save) (?:a )?screenshot|screenshot|screen ?shot", re.I)

SCROLL = re.compile(r"scroll (up|down)(?: (?:by )?(\d{1,2})(?: times| notches| steps| lines)?|"
                    r" (a (?:little )?bit|a little|a lot|more|a page|one page|a full page|half a page))?", re.I)
PAGE_KEY = re.compile(r"page (up|down)", re.I)
VOLUME = re.compile(r"(?:turn (?:the )?)?volume (up|down)(?: (?:by )?(\d{1,2}))?|(?:turn it|turn the sound) (up|down)|"
                    r"(louder|quieter)", re.I)
PRESS = re.compile(r"(?:press|hit|push) (?:the )?([a-z0-9+=\-. ]{1,40}?)(?: key| keys)?", re.I)
TYPE = re.compile(r"type (.+)", re.I | re.S)
OPEN = re.compile(r"(?:open|launch|start|run) (?:up )?(?:the )?(.+?)(?: app| application| program)?", re.I)
SWITCH = re.compile(r"(?:switch|go|change) (?:back )?to (?:the )?(.+?)(?: window| app)?", re.I)
CLOSE = re.compile(r"(?:close|quit|exit) (?:the )?(.+?)(?: window| app| application)?", re.I)
VISIT = re.compile(r"(?:go to|visit|open|browse to|navigate to) (\S+\.[a-z]{2,}(?:/\S*)?)", re.I)
SEARCH = re.compile(r"(?:google|search google for|search the web for|look up online|search online for|"
                    r"web search) (.+)", re.I)
SETTINGS_PAGE = re.compile(r"(?:open )?(?:the )?(?!open\b)(.+?) settings(?: page)?|open (?:the )?settings (?:for |page )?(.+)", re.I)
AGAIN = re.compile(r"(?:again|once more|one more time|do it again|more|a little more|a bit more|keep going|"
                   r"another page|one more page)", re.I)
NAME = re.compile(r"[\w .'&+-]{1,40}")
DOMAIN = re.compile(r"(?:https?://)?(?:www\.)?[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,}(?:/\S*)?", re.I)

FILEISH = re.compile(r"\.(exe|bat|cmd|ps1|txt|pdf|docx?|xlsx?|pptx?|csv|png|jpe?g|gif|zip|mp3|mp4|py|json|md)$", re.I)

REPEAT_WINDOW_S = 20.0
_last: tuple[float, list[dict]] | None = None  # the last scroll, for "again"


def _clean(task: str) -> str:
    t = " ".join(task.strip().split())
    t = POLITE.sub("", t)
    t = TRAILING.sub("", t)
    return t.strip()


def _scroll(direction: str, amount: str | None, size: str | None) -> list[dict]:
    notches = 5
    if amount:
        notches = max(1, min(10, int(amount)))
    elif size:
        s = size.lower()
        notches = 2 if "little" in s or "bit" in s else 3 if "half" in s else 10 if "lot" in s else 7
    sign = 1 if direction.lower() == "up" else -1
    return [{"action": "scroll", "amount": sign * notches, "goal": f"scroll {direction.lower()}"}]


def _remember(actions: list[dict]) -> list[dict]:
    global _last
    if actions and actions[0]["action"] == "scroll":
        _last = (time.monotonic(), actions)
    return actions


def match(task: str) -> list[dict] | None:
    """The actions for an instant command, or None when the model should handle the task."""
    t = _clean(task)
    if not t or len(t) > 80:
        return None
    low = t.lower()
    found = _match(t, low)
    return _remember(found) if found else None


def is_instant(task: str) -> bool:
    """Would match() handle it? (Doesn't count as a use, so "again" still repeats the right thing.)"""
    t = _clean(task)
    return bool(t) and len(t) <= 80 and bool(_match(t, t.lower()))


def _match(t: str, low: str) -> list[dict] | None:
    global _last
    if AGAIN.fullmatch(low):
        if _last and time.monotonic() - _last[0] <= REPEAT_WINDOW_S:
            acts = [dict(a) for a in _last[1]]
            if "little" in low or "bit" in low:
                for a in acts:
                    a["amount"] = max(1, abs(a["amount"]) // 2) * (1 if a["amount"] > 0 else -1)
            return acts
        if "page" in low:
            return _scroll("down", None, "a page")
        return None
    m = SCROLL.fullmatch(low)
    if m:
        return _scroll(m.group(1), m.group(2), m.group(3))
    m = PAGE_KEY.fullmatch(low)
    if m:
        return [{"action": "hotkey", "keys": f"page{m.group(1)}", "goal": low}]
    if low in KEYS:
        return [{"action": "hotkey", "keys": KEYS[low], "goal": low}]
    if low in WINDOW:
        return [{"action": "window", "text": WINDOW[low], "goal": low}]
    if low in MEDIA:
        return [{"action": "media", "text": MEDIA[low], "goal": low}]
    m = VOLUME.fullmatch(low)
    if m:
        way = (m.group(1) or m.group(3) or ("up" if m.group(4) == "louder" else "down")).lower()
        return [{"action": "media", "text": f"volume_{way}", "amount": int(m.group(2) or 5), "goal": low}]
    if low.rstrip("?") in INFO:
        return [{"action": "system_info", "text": INFO[low.rstrip("?")], "goal": low}]
    if low in THEME:
        return [{"action": "set_theme", "text": THEME[low], "goal": low}]
    if SCREENSHOT.fullmatch(low):
        return [{"action": "save_screenshot", "goal": "take a screenshot"}]
    if low in ("lock", "lock the pc", "lock my pc", "lock the computer", "lock my computer", "lock pc", "lock screen"):
        return [{"action": "lock_pc", "goal": "lock the PC"}]

    m = PRESS.fullmatch(t)
    if m:
        keys = m.group(1).strip().lower().replace(" + ", "+").replace(" plus ", "+")
        keys = re.sub(r"\s+", "+", keys) if "+" not in keys and len(keys.split()) > 1 else keys.replace(" ", "")
        if re.fullmatch(r"[a-z0-9=.\-]+(?:\+[a-z0-9=.\-]+){0,3}", keys):
            return [{"action": "hotkey", "keys": keys, "goal": f"press {keys}"}]
        return None
    m = TYPE.fullmatch(t)
    if m:
        text = m.group(1).strip()
        quoted = re.fullmatch(r"""["'“](.+)["'”]""", text, re.S)
        if quoted:
            return [{"action": "type", "text": quoted.group(1), "goal": "type the text"}]
        # "type a reply to Anna" is a task to write something, not text to type
        if re.match(r"(a|an|the|some|my|this|that|out|up)\b", text, re.I) or TASKY.search(text):
            return None
        return [{"action": "type", "text": text, "goal": "type the text"}]

    m = SEARCH.fullmatch(t)
    if m and len(m.group(1)) <= 70:
        return [{"action": "web_search", "text": m.group(1).strip(), "goal": "search the web"}]

    # Below, the request names one thing (an app, a site, a folder, a Settings page). "open Paint and draw
    # a cat" or "open the file from my email" have more in them: those go to the model.
    def one_thing(name: str) -> bool:
        return bool(NAME.fullmatch(name)) and not TASKY.search(name)

    m = VISIT.fullmatch(t)
    if m and DOMAIN.fullmatch(m.group(1)) and not FILEISH.search(m.group(1)):
        return [{"action": "open_url", "text": m.group(1), "goal": f"open {m.group(1)}"}]
    if DOMAIN.fullmatch(t) and not FILEISH.search(low):
        return [{"action": "open_url", "text": t, "goal": f"open {t}"}]
    if low in ("settings", "open settings", "open the settings", "windows settings", "open windows settings"):
        return [{"action": "open_app", "text": "Settings", "goal": "open Settings"}]
    m = SETTINGS_PAGE.fullmatch(low)
    if m:
        page = (m.group(1) or m.group(2)).strip()
        if one_thing(page):
            return [{"action": "open_settings", "text": page, "goal": f"open {page} settings"}]
        return None
    m = OPEN.fullmatch(t)
    if m:
        name = m.group(1).strip()
        key = name.lower().removeprefix("my ").removesuffix(" folder")
        if key in FOLDERS:
            return [{"action": "open_folder", "text": "pictures" if key == "photos" else key, "goal": f"open {key}"}]
        if (one_thing(name) and not re.match(r"(a|an|new|some|this|that|it)\b", name, re.I)
                and not re.search(r"\.\w{2,4}$", name)):  # "open report.pdf" is a file: the model finds it
            return [{"action": "open_app", "text": name, "goal": f"open {name}"}]
        return None
    m = SWITCH.fullmatch(t)
    if m and one_thing(m.group(1)) and m.group(1).lower() not in THEME:
        return [{"action": "switch_to_app", "text": m.group(1).strip(), "goal": f"switch to {m.group(1).strip()}"}]
    m = CLOSE.fullmatch(t)
    if m and one_thing(m.group(1)) and m.group(1).lower() not in ("this", "it", "this tab", "tab", "window", "everything"):
        return [{"action": "close_app", "text": m.group(1).strip(), "goal": f"close {m.group(1).strip()}"}]
    return None

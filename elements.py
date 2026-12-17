"""List the clickable things on screen, using Windows UI Automation (the same system screen readers use).

The model then picks an element by number, and we click the exact centre Windows reports,
instead of the model guessing pixel positions from the screenshot.

Try it:  python elements.py
"""
import ctypes
import os
import re
import time
from dataclasses import dataclass

import uiautomation as auto

CT = auto.ControlType
KINDS = {
    CT.ButtonControl: "Button", CT.SplitButtonControl: "Button", CT.MenuItemControl: "MenuItem",
    CT.EditControl: "TextBox", CT.ComboBoxControl: "ComboBox", CT.CheckBoxControl: "CheckBox",
    CT.RadioButtonControl: "Radio", CT.ListItemControl: "ListItem", CT.TabItemControl: "Tab",
    CT.HyperlinkControl: "Link", CT.TreeItemControl: "TreeItem", CT.DataItemControl: "Item",
    CT.DocumentControl: "TextArea",  # e.g. Notepad's "Text editor", where you type
}
_INVISIBLE = dict.fromkeys(map(ord, "‎‏‪‫‬‭‮​"))
NAMELESS_OK = {CT.EditControl, CT.ComboBoxControl, CT.DocumentControl}  # a text box is useful even without a label
SKIP_NAMES = {"empty"}  # e.g. Paint's ten blank custom-colour slots: noise that pushes real items out

# Drawing areas (Paint reports a Group "Using Oval tool on Canvas"). Models can't judge pixel
# positions well, so we cover the area with numbered points and let the model pick numbers.
AREA_TYPES = {CT.GroupControl, CT.ImageControl, CT.CustomControl, CT.PaneControl}
AREA_NAMES = re.compile(r"canvas|drawing|whiteboard|sketch", re.I)
GRID_COLS, GRID_ROWS = 10, 6


@dataclass
class Element:
    id: int
    kind: str
    name: str
    x: int  # centre, in screen pixels
    y: int
    where: str  # "window", "taskbar" or "canvas" (a grid point)
    box: tuple | None = None  # (left, top, right, bottom) in screen pixels; for canvas points, the canvas's
    ref: int | None = None  # for "web" items: the extension's number for it in the page

    def label(self) -> str:
        if self.kind == "Point":
            return f"[{self.id}] point on the canvas ({self.name})"
        return f'[{self.id}] {self.kind} "{self.name}"' if self.name else f"[{self.id}] {self.kind}"


@dataclass
class Area:
    """A drawing area, in screen pixels."""
    name: str
    left: int
    top: int
    right: int
    bottom: int


WRAPPED_LINK_PX = 60  # a link taller than this wraps onto more than one line (one line is ~40px)


def click_point(kind: str, left: int, top: int, right: int, bottom: int) -> tuple[int, int]:
    """Where to click. Normally the centre. A link that wraps onto two lines has a box around both, and
    its centre is on the plain text between the halves; its last line starts at the box's left edge,
    so click there."""
    w, h = right - left, bottom - top
    if kind == "Link" and h > WRAPPED_LINK_PX:
        return left + min(20, w // 4), bottom - min(20, h // 4)
    return left + w // 2, top + h // 2


def grid_points(area: Area, first_id: int, cols: int = GRID_COLS, rows: int = GRID_ROWS) -> list[Element]:
    """Numbered points spread over the area, row by row from the top-left, kept off its edges."""
    pts = []
    w, h = area.right - area.left, area.bottom - area.top
    for r in range(rows):
        for c in range(cols):
            x = area.left + round(w * (c + 0.5) / cols)
            y = area.top + round(h * (r + 0.5) / rows)
            pts.append(Element(first_id + len(pts), "Point", f"row {r + 1}, column {c + 1}", x, y, "canvas",
                               (area.left, area.top, area.right, area.bottom)))
    return pts


def _maybe_area(ctrl, ct, mon, areas):
    """Remember big named drawing areas such as Paint's canvas."""
    if ct not in AREA_TYPES:
        return
    name = " ".join((ctrl.Name or "").split())
    if not AREA_NAMES.search(name):
        return
    r = ctrl.BoundingRectangle
    if r.width() * r.height() < 0.05 * mon["width"] * mon["height"]:
        return
    # only the part that is actually on screen
    left, top = max(r.left, mon["left"]), max(r.top, mon["top"])
    right = min(r.right, mon["left"] + mon["width"])
    bottom = min(r.bottom, mon["top"] + mon["height"])
    if right - left > 50 and bottom - top > 50:
        areas.append(Area(name, left, top, right, bottom))


def _walk(root, where, mon, out, seen, limit, deadline, areas=None):
    own_pid = os.getpid()
    for ctrl, _depth in auto.WalkControl(root, includeTop=False, maxDepth=40):
        if time.monotonic() > deadline:
            return
        full = len(out) >= limit
        if full and areas is None:
            return
        try:
            ct = ctrl.ControlType
            if areas is not None and ct in AREA_TYPES:
                _maybe_area(ctrl, ct, mon, areas)
            if full or ct not in KINDS:  # past the limit we only look for drawing areas
                continue
            name = " ".join((ctrl.Name or "").translate(_INVISIBLE).split())
            if (not name and ct not in NAMELESS_OK) or name.lower() in SKIP_NAMES:
                continue
            if ctrl.IsOffscreen or ctrl.ProcessId == own_pid:
                continue
            r = ctrl.BoundingRectangle
        except Exception:  # elements can vanish while we look at them
            continue
        if r.width() < 4 or r.height() < 4:
            continue
        cx, cy = click_point(KINDS[ct], r.left, r.top, r.right, r.bottom)
        if not (mon["left"] <= cx < mon["left"] + mon["width"] and
                mon["top"] <= cy < mon["top"] + mon["height"]):
            continue
        key = (cx // 6, cy // 6, name)
        if key in seen:
            continue
        seen.add(key)
        if len(name) > 40:
            name = name[:37] + "..."
        out.append(Element(len(out) + 1, KINDS[ct], name, cx, cy, where,
                           box=(r.left, r.top, r.right, r.bottom)))


def collect(mon: dict, max_window: int = 45, max_taskbar: int = 20, seconds: float = 3.0,
            grid: bool = True) -> list[Element]:
    """Clickable elements in the front window, then the taskbar, then numbered points on a
    drawing area if the front window has one. Works from any thread."""
    found: list[Element] = []
    seen: set = set()
    areas: list[Area] = []
    deadline = time.monotonic() + seconds
    with auto.UIAutomationInitializerInThread(debug=False):
        hwnd = ctypes.windll.user32.GetForegroundWindow()
        if hwnd:
            try:
                front = auto.ControlFromHandle(hwnd)
                if front and front.ClassName != "Shell_TrayWnd":
                    _walk(front, "window", mon, found, seen, max_window, deadline,
                          areas if grid else None)
            except Exception:
                pass
        try:
            tray = auto.PaneControl(searchDepth=1, ClassName="Shell_TrayWnd")
            if tray.Exists(0, 0):
                _walk(tray, "taskbar", mon, found, seen, len(found) + max_taskbar,
                      max(deadline, time.monotonic() + 1.0))
        except Exception:
            pass
    if areas:
        biggest = max(areas, key=lambda a: (a.right - a.left) * (a.bottom - a.top))
        found += grid_points(biggest, len(found) + 1)
    return found


def as_text(elements: list[Element]) -> str:
    if not elements:
        return "(no list available: use x and y)"
    lines, last = [], None
    for e in elements:
        if e.where == "canvas":
            continue
        if e.where != last:
            lines.append({"window": "In the front window:", "taskbar": "On the taskbar:",
                          "web": "On the web page (exact: Sill clicks and types in these inside the page):"
                          }.get(e.where, f"{e.where}:"))
            last = e.where
        lines.append(e.label())
    points = [e for e in elements if e.where == "canvas"]
    if points:  # compact: one line per row instead of 60 lines
        lines.append("Points on the drawing canvas (the magenta numbered dots are Sill's markers on the "
                     "screenshot only, not part of the picture). Click or drag "
                     "between these numbers to draw; they are exact. Rows go top to bottom, "
                     "columns left to right:")
        rows: dict[str, list[str]] = {}
        for p in points:
            rows.setdefault(p.name.split(",")[0], []).append(str(p.id))
        lines += [f"{row}: {' '.join(ids)}" for row, ids in rows.items()]
    return "\n".join(lines)


if __name__ == "__main__":
    import mss
    with getattr(mss, "MSS", mss.mss)() as s:
        m = dict(s.monitors[1])
    t = time.monotonic()
    els = collect(m)
    print(as_text(els))
    print(f"\n{len(els)} elements in {time.monotonic() - t:.1f}s")

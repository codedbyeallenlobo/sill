"""A simple shape list -> Excalidraw elements, so the model only says WHAT to draw and Sill pastes the
whole picture at once (exact positions and colours, no mouse).

One shape per line (x right, y down, in pixels; a picture is usually about 600 x 400):
  rect x y w h            ellipse x y w h         circle cx cy r          diamond x y w h
  triangle x1 y1 x2 y2 x3 y3                      polygon x1 y1 x2 y2 ... (closed, can be filled)
  line x1 y1 x2 y2 ...    arrow x1 y1 x2 y2 ...   text x y "words"
Options after the numbers: fill=yellow stroke=orange width=1|2|4 style=solid|dashed|dotted
  fillstyle=solid|hachure|cross-hatch rough=0|1|2 size=20 opacity=100 round=yes
A quoted "label" on a rect/ellipse/diamond/circle is written in its middle."""
import json
import random
import re
import time

COLOURS = {
    "black": "#1e1e1e", "white": "#ffffff", "gray": "#868e96", "grey": "#868e96", "lightgray": "#e9ecef",
    "lightgrey": "#e9ecef", "red": "#e03131", "lightred": "#ffc9c9", "pink": "#ffc9c9", "green": "#2f9e44",
    "lightgreen": "#b2f2bb", "darkgreen": "#2b8a3e", "blue": "#1971c2", "lightblue": "#a5d8ff",
    "skyblue": "#a5d8ff", "navy": "#1c3d6e", "yellow": "#ffec99", "gold": "#fcc419", "orange": "#f08c00",
    "lightorange": "#ffd8a8", "purple": "#9c36b5", "violet": "#9c36b5", "lavender": "#d0bfff",
    "lightpurple": "#d0bfff", "brown": "#8b4513", "lightbrown": "#d2a679", "tan": "#d2a679", "teal": "#0c8599",
    "cyan": "#99e9f2", "none": "transparent", "transparent": "transparent",
}
SHAPES = {"rect": "rectangle", "rectangle": "rectangle", "box": "rectangle", "square": "rectangle",
          "ellipse": "ellipse", "oval": "ellipse", "circle": "circle", "diamond": "diamond",
          "triangle": "polygon", "polygon": "polygon", "line": "line", "arrow": "arrow", "text": "text",
          "label": "text"}
MAX_SHAPES = 300


class SketchError(ValueError):
    pass


def colour(v: str, default: str) -> str:
    if not v:
        return default
    v = v.strip().lower().replace(" ", "").replace("_", "").replace("-", "")
    if re.fullmatch(r"#?[0-9a-f]{6}|#?[0-9a-f]{3}", v):
        return v if v.startswith("#") else "#" + v
    return COLOURS.get(v, default)


def _base(kind: str, x: float, y: float, w: float, h: float, o: dict) -> dict:
    stroke_w = {"1": 1, "thin": 1, "2": 2, "4": 4, "thick": 4, "bold": 4}.get(o.get("width", "2"), 2)
    rough = o.get("rough", "1")
    return {
        "id": "ff" + "".join(random.choices("abcdefghijklmnopqrstuvwxyz0123456789", k=12)),
        "type": kind, "x": x, "y": y, "width": w, "height": h, "angle": 0,
        "strokeColor": colour(o.get("stroke") or o.get("color") or o.get("colour"), "#1e1e1e"),
        "backgroundColor": colour(o.get("fill") or o.get("bg"), "transparent"),
        "fillStyle": o.get("fillstyle", "solid") if o.get("fillstyle") in ("solid", "hachure", "cross-hatch") else "solid",
        "strokeWidth": stroke_w,
        "strokeStyle": o.get("style") if o.get("style") in ("solid", "dashed", "dotted") else "solid",
        "roughness": int(rough) if rough in ("0", "1", "2") else 1,
        "opacity": max(10, min(100, int(o.get("opacity", "100")))) if str(o.get("opacity", "100")).isdigit() else 100,
        "groupIds": [], "frameId": None,
        "roundness": {"type": 3} if o.get("round") in ("yes", "true", "1") and kind == "rectangle" else None,
        "seed": random.randint(1, 2 ** 31), "version": 1, "versionNonce": random.randint(1, 2 ** 31),
        "isDeleted": False, "boundElements": None, "updated": int(time.time() * 1000), "link": None, "locked": False,
    }


def _text(x: float, y: float, words: str, o: dict, centre: bool = False) -> dict:
    size = int(o.get("size", "20")) if str(o.get("size", "20")).isdigit() else 20
    size = max(8, min(120, size))
    lines = words.split("\\n")
    w = max(len(l) for l in lines) * size * 0.55
    h = len(lines) * size * 1.25
    if centre:
        x, y = x - w / 2, y - h / 2
    e = _base("text", x, y, w, h, {**o, "fill": "none", "stroke": o.get("color") or o.get("stroke") or o.get("textcolor")})
    e.update({"text": "\n".join(lines), "originalText": "\n".join(lines), "fontSize": size, "fontFamily": 1,
              "textAlign": "center" if centre else "left", "verticalAlign": "top", "containerId": None,
              "lineHeight": 1.25, "autoResize": True})
    return e


def _points(kind: str, nums: list[float], o: dict, closed: bool) -> dict:
    pts = list(zip(nums[0::2], nums[1::2]))
    if closed and pts[0] != pts[-1]:
        pts.append(pts[0])
    x0, y0 = pts[0]
    rel = [[px - x0, py - y0] for px, py in pts]
    xs, ys = [p[0] for p in rel], [p[1] for p in rel]
    e = _base(kind, x0, y0, max(xs) - min(xs), max(ys) - min(ys), o)
    e.update({"points": rel, "lastCommittedPoint": None, "startBinding": None, "endBinding": None,
              "startArrowhead": None, "endArrowhead": "arrow" if kind == "arrow" else None})
    if kind == "line" and not closed:
        e["backgroundColor"] = "transparent"
    return e


def parse(spec: str) -> list[dict]:
    """The shape list -> Excalidraw elements. Unreadable lines raise SketchError naming the line."""
    out = []
    for n, raw in enumerate(spec.replace("\r", "").replace(";", "\n").split("\n"), 1):
        line = raw.strip().lstrip("-*•").strip()
        if not line or line.startswith("#"):
            continue
        quoted = re.findall(r'"([^"]*)"|“([^”]*)”', line)
        words = " ".join(a or b for a, b in quoted)
        rest = re.sub(r'"[^"]*"|“[^”]*”', " ", line)
        opts = {k.lower(): v.strip("'").lower() if k.lower() != "text" else v
                for k, v in re.findall(r"(\w+)\s*=\s*(#?[\w.-]+)", rest)}
        rest = re.sub(r"\w+\s*=\s*#?[\w.-]+", " ", rest)
        head, *tail = rest.replace(",", " ").replace("(", " ").replace(")", " ").split() or [""]
        kind = SHAPES.get(head.lower())
        if not kind:
            raise SketchError(f"line {n} ({raw.strip()[:40]!r}): start with rect, ellipse, circle, diamond, "
                              "triangle, polygon, line, arrow or text")
        try:
            nums = [float(t) for t in tail]
        except ValueError:
            raise SketchError(f"line {n} ({raw.strip()[:40]!r}): after {head} put only numbers, "
                              "options like fill=red, and \"text\" in quotes")
        need = {"rectangle": 4, "ellipse": 4, "diamond": 4, "circle": 3, "text": 2, "line": 4, "arrow": 4,
                "polygon": 6}[kind]
        if len(nums) < need or (kind in ("line", "arrow", "polygon") and len(nums) % 2):
            raise SketchError(f"line {n} ({raw.strip()[:40]!r}): {head} needs {need} numbers"
                              + (" (pairs of x y)" if kind in ("line", "arrow", "polygon") else ""))
        if kind == "text":
            if not words:
                raise SketchError(f'line {n}: text needs the words in quotes, e.g. text 10 20 "Hello"')
            out.append(_text(nums[0], nums[1], words, opts))
            continue
        if kind in ("line", "arrow", "polygon"):
            out.append(_points("line" if kind == "polygon" else kind, nums, opts, closed=kind == "polygon"))
        else:
            if kind == "circle":
                cx, cy, r = nums[:3]
                x, y, w, h, etype = cx - r, cy - r, 2 * r, 2 * r, "ellipse"
            else:
                x, y, w, h = nums[:4]
                etype = kind
            if w <= 0 or h <= 0:
                raise SketchError(f"line {n}: width and height must be more than 0")
            out.append(_base(etype, x, y, w, h, opts))
            if words:  # a label in the middle of the shape
                out.append(_text(x + w / 2, y + h / 2, words, {**opts, "color": opts.get("textcolor") or opts.get("stroke")}, centre=True))
        if len(out) > MAX_SHAPES:
            raise SketchError(f"that's more than {MAX_SHAPES} shapes")
    if not out:
        raise SketchError("no shapes to draw")
    return out


def clipboard_json(elements: list[dict], drawing: int | None = None) -> str:
    """Excalidraw's clipboard format. Every shape is tagged with the drawing's number (customData), so
    Sill can later remove exactly its own drawing or what lies under it, and grouped, so you can
    move the drawing as one piece."""
    drawing = drawing or int(time.time() * 1000)
    group = f"sill-{drawing}"
    for e in elements:
        e["customData"] = {"sill": drawing}
        e["groupIds"] = [group]
    return json.dumps({"type": "excalidraw/clipboard", "elements": elements, "files": {}})

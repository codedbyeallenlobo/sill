"""paint_draw: a whole picture in Windows Paint from one list of shapes.

The model writes one shape per line in a picture 800 wide and 500 high (x right, y down); Sill turns
it into exact clicks and drags on Paint's own tools, shapes and colours (found by name), much faster and
more exactly than one model step per click:

    oval 300 150 200 160 fill=orange          (x y width height; also rect, roundrect, triangle, diamond...)
    circle 400 100 40 fill=yellow stroke=orange  (centre x, centre y, radius)
    line 100 400 700 400 stroke=green          (x1 y1 x2 y2 [x3 y3 ...]: joined lines)
    text 320 460 "My cat"

Each shape is drawn with its outline colour (stroke=, default black), then filled with the paint bucket
(fill=) before the next shape, so later shapes sit on top of earlier ones.

What we learned testing Windows 11 Paint with pyautogui:
- the first press on the canvas after a toolbar click only gives the canvas focus, so every drag, fill
  and text click starts with a focus click and a pause (the executor does this);
- a new shape stays "live" (a colour click recolours it, a drag inside it moves it) until you click outside
  the canvas; clicking a tool button does NOT finish it. So each shape is followed by ("finish",).
"""
import re
import shlex
from dataclasses import dataclass

W, H = 800, 500
MAX_SHAPES = 120

SHAPES = {  # our word -> Paint's button name
    "line": "Line", "lines": "Line", "oval": "Oval", "ellipse": "Oval", "circle": "Oval",
    "rect": "Rectangle", "rectangle": "Rectangle", "square": "Rectangle",
    "roundrect": "Rounded rectangle", "rounded": "Rounded rectangle",
    "triangle": "Triangle", "righttriangle": "Right triangle", "diamond": "Diamond",
    "pentagon": "Pentagon", "hexagon": "Hexagon", "star": "Five-point star", "star4": "Four-point star",
    "star6": "Six-point star", "heart": "Heart", "cloud": "Cloud callout", "lightning": "Lightning",
    "arrow": "Right arrow", "rightarrow": "Right arrow", "leftarrow": "Left arrow", "uparrow": "Up arrow",
    "downarrow": "Down arrow", "text": "Text",
}
COLOURS = {  # our word -> Paint's palette name
    "black": "Black", "gray": "Gray", "grey": "Gray", "darkgray": "Gray", "darkgrey": "Gray",
    "darkred": "Dark red", "maroon": "Dark red", "red": "Red", "orange": "Orange", "yellow": "Yellow",
    "green": "Green", "darkgreen": "Green", "turquoise": "Turquoise", "cyan": "Turquoise", "teal": "Turquoise",
    "blue": "Indigo", "indigo": "Indigo", "navy": "Indigo", "darkblue": "Indigo",
    "purple": "Purple", "violet": "Purple", "white": "White", "lightgray": "Light gray",
    "lightgrey": "Light gray", "silver": "Light gray", "brown": "Brown", "tan": "Brown",
    "pink": "Rose", "rose": "Rose", "lightred": "Rose", "gold": "Gold", "amber": "Gold",
    "lightyellow": "Light yellow", "cream": "Light yellow", "beige": "Light yellow",
    "lime": "Lime", "lightgreen": "Lime", "lightblue": "Light turquoise", "skyblue": "Light turquoise",
    "sky": "Light turquoise", "lightturquoise": "Light turquoise", "bluegray": "Blue-gray",
    "steelblue": "Blue-gray", "lavender": "Lavender", "lilac": "Lavender",
}

PALETTE = set(COLOURS.values())


class PaintError(ValueError):
    pass


@dataclass
class Shape:
    kind: str  # a key of SHAPES
    box: tuple[float, float, float, float] = (0, 0, 0, 0)  # x, y, w, h (picture units)
    points: tuple = ()  # for lines: (x, y) pairs
    stroke: str = "Black"
    fill: str = ""
    text: str = ""
    size: float = 24  # text: letter height in picture units


def _colour(word: str, line_no: int) -> str:
    key = re.sub(r"[\s_-]", "", word.lower())
    if key in COLOURS:
        return COLOURS[key]
    raise PaintError(f"line {line_no}: Paint has no colour \"{word}\" (use one of: "
                     "black, gray, darkred, red, orange, yellow, green, turquoise, blue, purple, white, "
                     "lightgray, brown, pink, gold, lightyellow, lime, lightblue, bluegray, lavender)")


def parse(text: str) -> list[Shape]:
    shapes = []
    lines = [l for part in (text or "").split("\n") for l in part.split(";")]
    for n, raw in enumerate(lines, 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        try:
            words = shlex.split(line)
        except ValueError:
            raise PaintError(f"line {n}: unmatched quote in: {line}")
        kind = words[0].lower().replace("-", "").replace("_", "")
        if kind not in SHAPES:
            raise PaintError(f"line {n}: unknown shape \"{words[0]}\" (use: " + ", ".join(sorted(
                {"oval", "circle", "rect", "roundrect", "triangle", "righttriangle", "diamond", "pentagon",
                 "hexagon", "star", "heart", "cloud", "lightning", "arrow", "line", "text"})) + ")")
        nums, opts, label = [], {}, ""
        for w in words[1:]:
            if "=" in w:
                k, _, v = w.partition("=")
                opts[k.lower()] = v
            else:
                try:
                    nums.append(float(w))
                except ValueError:
                    label = (label + " " + w).strip()
        stroke = _colour(opts.get("stroke") or opts.get("color") or opts.get("colour") or "black", n)
        fill = _colour(opts["fill"], n) if opts.get("fill") else ""
        if kind == "text":
            if len(nums) < 2 or not label:
                raise PaintError(f'line {n}: text needs x y "words" (and size=24 for the letter height)')
            try:
                size = float(opts.get("size", 24))
            except ValueError:
                raise PaintError(f"line {n}: size must be a number")
            shapes.append(Shape("text", (nums[0], nums[1], 0, 0), stroke=stroke, text=label,
                                size=max(6.0, min(150.0, size))))
        elif kind in ("line", "lines"):
            if len(nums) < 4 or len(nums) % 2:
                raise PaintError(f"line {n}: line needs x1 y1 x2 y2 (and more x y pairs to keep going)")
            shapes.append(Shape("line", points=tuple(zip(nums[0::2], nums[1::2])), stroke=stroke))
        elif kind == "circle":
            if len(nums) != 3:
                raise PaintError(f"line {n}: circle needs centre x, centre y and radius")
            cx, cy, r = nums
            shapes.append(Shape("circle", (cx - r, cy - r, 2 * r, 2 * r), stroke=stroke, fill=fill))
        else:
            if len(nums) == 3 and kind == "square":
                nums = nums + [nums[2]]
            if len(nums) != 4:
                raise PaintError(f"line {n}: {words[0]} needs x y width height (top-left corner and size)")
            x, y, w, h = nums
            if w < 0:
                x, w = x + w, -w
            if h < 0:
                y, h = y + h, -h
            if w < 3 or h < 3:
                raise PaintError(f"line {n}: {words[0]} is too small to see ({w:g} x {h:g})")
            shapes.append(Shape(kind, (x, y, w, h), stroke=stroke, fill=fill))
        if len(shapes) > MAX_SHAPES:
            raise PaintError(f"too many shapes (over {MAX_SHAPES}): keep the picture simpler")
    if not shapes:
        raise PaintError("paint_draw needs text = shapes, one per line, e.g. oval 300 150 200 160 fill=orange")
    return shapes


def _inside(s: Shape) -> tuple[float, float]:
    """A point inside the shape, where the paint bucket fills it."""
    x, y, w, h = s.box
    if s.kind == "triangle":
        return x + w / 2, y + h * 0.7
    if s.kind == "righttriangle":
        return x + w * 0.3, y + h * 0.7
    if s.kind == "heart":
        return x + w / 2, y + h * 0.55
    if s.kind == "cloud":
        return x + w / 2, y + h * 0.4
    if s.kind == "lightning":
        return x + w * 0.45, y + h * 0.45
    return x + w / 2, y + h / 2


def plan(shapes: list[Shape], canvas: tuple[int, int, int, int]) -> list[tuple]:
    """Steps on the screen: ("pick", button name), ("drag", x1, y1, x2, y2), ("fill", x, y), ("click", x, y),
    ("type", text), ("finish",) = click outside the canvas, which finishes a live shape or text box.
    The picture (800 x 500) is scaled to fit the canvas (left, top, right, bottom in screen pixels)."""
    left, top, right, bottom = canvas
    margin = 6
    cw, ch = right - left - 2 * margin, bottom - top - 2 * margin
    if cw < 50 or ch < 50:
        raise PaintError("Paint's canvas is too small on screen (zoom out or make the window bigger)")
    k = min(cw / W, ch / H)
    ox, oy = left + margin + (cw - W * k) / 2, top + margin + (ch - H * k) / 2

    def at(x, y):
        return round(ox + max(0, min(W, x)) * k), round(oy + max(0, min(H, y)) * k)

    steps, colour = [("pick", "Color 1")], None

    def use(c):
        nonlocal colour
        if c != colour:
            steps.append(("pick", c))
            colour = c

    for s in shapes:
        tool = SHAPES[s.kind]
        if s.kind == "text":
            steps.append(("pick", tool))
            use(s.stroke)
            x1, y1 = at(s.box[0], s.box[1])
            px = s.size * k  # letter height on screen
            x2 = min(right - margin, round(x1 + len(s.text) * px * 0.62 + 40))
            y2 = min(bottom - margin, round(y1 + px * 1.6 + 16))
            if x2 - x1 < 30 or y2 - y1 < 20:
                raise PaintError(f'text "{s.text}" starts too close to the edge of the picture')
            pt = max(8, min(144, round(px * 0.75)))  # Paint's font size, in points
            steps += [("textbox", x1, y1, x2, y2), ("type", s.text), ("fontsize", pt), ("finish",)]
            continue
        use(s.stroke)
        if s.kind == "line":
            for (x1, y1), (x2, y2) in zip(s.points, s.points[1:]):
                a, b = at(x1, y1), at(x2, y2)
                if a == b:
                    continue
                steps += [("pick", tool), ("drag", *a, *b), ("finish",)]
            continue
        x, y, w, h = s.box
        steps += [("pick", tool), ("drag", *at(x, y), *at(x + w, y + h)), ("finish",)]
        if s.fill:
            steps.append(("pick", "Fill"))
            use(s.fill)
            steps.append(("fill", *at(*_inside(s))))
    return steps


def summary(shapes: list[Shape]) -> str:
    kinds = {}
    for s in shapes:
        kinds[s.kind] = kinds.get(s.kind, 0) + 1
    return ", ".join(f"{n} {k}{'s' if n > 1 else ''}" for k, n in kinds.items())

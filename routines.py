"""Saved routines: the exact steps of tasks that worked, so next time Sill can do them again.

When a task finishes (whichever model did it: your local or GPU model, a cloud model or Claude Code), Sill keeps
the steps that succeeded and changed something, in routines.json in this folder (not shared on GitHub).

  - The same task again ("draw a cat in paint" twice): Sill repeats the steps itself, with no model, and finds
    buttons again by their kind and name (not by number, which changes). If a step can't be done (the button
    isn't there, an action fails), the model takes over from that point, with the routine as its plan.
  - A similar task ("draw a dog in paint"): the model gets the routine as "a plan that worked before" and
    adapts it, which is far easier for a small model than working it out from scratch.

Every repeated step still goes through Sill's ask-first rules. Tasks about money or orders are never saved.
A routine that fails twice when repeated is dropped. "show routines" lists them, "forget routine 2" or
"forget routines" removes them.
"""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

FILE = Path(__file__).resolve().with_name("routines.json")
MAX_ROUTINES = 60
MAX_STEPS = 200   # longer than this: kept only as a plan (its start), never repeated cut short
PLAN_STEPS = 40   # at most this many steps shown to the model as a plan
FAILS_ALLOWED = 2  # a routine that fails this many times when repeated is dropped
SIMILAR = 0.5      # word overlap for "a plan that worked before"

# Never kept as steps: they don't change anything, or only make sense at that moment.
SKIP = {"done", "ask_user", "wait", "save_recipe"}
# Steps that read something the answer depends on ("what's the weather"): such a routine is only a plan,
# never repeated blindly, or Sill would "finish" without the fresh answer.
READS = {"read_page", "read_clipboard", "read_file", "list_folder", "find_files", "system_info", "market_levels",
         "search_app", "copy_page"}
# Tasks that ask something ("what's...", "find out...", "research...", "compare..."): the answer must be fresh
# each time, so their routine is only a plan.
QUESTION = re.compile(r"\?|^(whats|whos|hows|wheres|whens|whys|what|which|who|whom|whose|when|where|why|how|is|are|was|were|do|does|did|can|could|should|"
                      r"will|would)\b|\b(find out|research|look up|look into|search for|tell me|explain|summari[sz]e|"
                      r"compare|check (?:if|whether|what|how)|figure out|work out|learn about|read)\b", re.I)
FIELDS = ("text", "path", "to_path", "keys", "goal")
POLITE = re.compile(r"^(?:(?:please|hey sill|ok sill|sill|can you|could you|would you|now|just)[,\s]+)+")
STOP_WORDS = {"a", "an", "the", "to", "in", "on", "of", "for", "and", "it", "my", "me", "with", "at", "is", "this",
              "that", "please", "can", "you", "then", "into", "some", "i", "want", "would", "like", "could"}


def normalize(task: str) -> str:
    t = " ".join(task.lower().split())
    t = POLITE.sub("", t)
    t = re.sub(r"[^\w\s.:/+-]", "", t)
    return " ".join(t.strip(" .").split())


def words(task: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+(?:\.[a-z]{2,})?", normalize(task)) if w not in STOP_WORDS}


def similarity(a: str, b: str) -> float:
    wa, wb = words(a), words(b)
    return len(wa & wb) / len(wa | wb) if wa and wb else 0.0


# ---- steps ------------------------------------------------------------------------------------
def _element(el) -> dict | None:
    if el is None:
        return None
    return {"kind": el.kind, "name": el.name, "where": el.where}


def step_from(act) -> dict | None:
    """What to keep of an action that worked: the action itself, and the element it used by kind and name."""
    if act.action in SKIP:
        return None
    s = {"action": act.action}
    for f in FIELDS:
        v = getattr(act, f, "")
        if v:
            s[f] = v
    if act.action in ("scroll", "media"):
        s["amount"] = act.amount
    if act.target is not None:
        s["target"] = _element(act.target)
    elif act.x is not None and act.y is not None:
        s["x"], s["y"] = act.x, act.y
    if act.to_target is not None:
        s["to_target"] = _element(act.to_target)
    elif act.to_x is not None and act.to_y is not None:
        s["to_x"], s["to_y"] = act.to_x, act.to_y
    return s


def find_element(els: list, want: dict | None):
    """The element on screen now with the same kind and name (and place) as when the routine was saved."""
    if not want or not want.get("name"):
        return None  # an unnamed element can't be found again reliably
    same = [e for e in els if e.kind == want["kind"] and e.name == want["name"]]
    if len(same) > 1:
        same = [e for e in same if e.where == want.get("where")] or same
    return same[0] if same else None


def describe(step: dict) -> str:
    """One line of a plan, e.g. 'click Button "Save" (in the window)'."""
    a = step["action"]
    bits = [a]
    t = step.get("target")
    if t:
        bits.append(f'{t["kind"]} "{t["name"]}"' + (" (taskbar)" if t.get("where") == "taskbar" else ""))
    elif "x" in step:
        bits.append(f'at ({step["x"]:.0f}, {step["y"]:.0f})')
    for f in ("text", "keys", "path", "to_path"):
        if step.get(f):
            v = step[f] if len(step[f]) <= 300 else step[f][:300] + "..."
            bits.append(f'{f}="{v}"')
    if step.get("to_target"):
        bits.append(f'to {step["to_target"]["kind"]} "{step["to_target"]["name"]}"')
    if a in ("scroll", "media") and "amount" in step:
        bits.append(f'amount={step["amount"]}')
    return " ".join(bits)


# ---- the file -----------------------------------------------------------------------------------
def load() -> list[dict]:
    try:
        data = json.loads(FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def _write(items: list[dict]):
    tmp = FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(items[-MAX_ROUTINES:], indent=1, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, FILE)


def save(task: str, steps: list[dict], made_by: str) -> bool:
    """Keep the steps of a task that worked. A new run of the same task replaces the old routine."""
    steps = [{k: v for k, v in s.items() if not k.startswith("_")} for s in steps if s]
    if not steps:
        return False
    too_long = len(steps) > MAX_STEPS
    steps = steps[:MAX_STEPS]
    key = normalize(task)
    items = load()
    old = next((r for r in items if r["key"] == key), None)
    items = [r for r in items if r["key"] != key]
    items.append({
        "key": key, "task": task.strip(), "steps": steps, "made_by": made_by,
        "repeat": not (too_long or QUESTION.search(normalize(task)) or any(s["action"] in READS for s in steps)),
        "saved": time.strftime("%Y-%m-%d %H:%M"),
        "uses": (old or {}).get("uses", 0) + (1 if old else 0),
        "fails": 0,
    })
    _write(items)
    return True


def exact(task: str) -> dict | None:
    """A routine for this very task that can be repeated as it is."""
    key = normalize(task)
    return next((r for r in load() if r["key"] == key and r.get("repeat")), None)


def similar(task: str) -> dict | None:
    """The routine for the most similar task, if it's similar enough to be a useful plan."""
    best, score = None, 0.0
    for r in load():
        s = similarity(task, r["task"])
        if s > score:
            best, score = r, s
    return best if score >= SIMILAR else None


def failed(task: str) -> bool:
    """Count a failed repeat; True when the routine was dropped."""
    key = normalize(task)
    items = load()
    for r in items:
        if r["key"] == key:
            r["fails"] = r.get("fails", 0) + 1
            if r["fails"] >= FAILS_ALLOWED:
                _write([x for x in items if x["key"] != key])
                return True
            _write(items)
    return False


def plan_text(r: dict) -> str:
    lines = [f'A routine that worked before on this PC, for the task "{r["task"]}" (made by {r["made_by"]}). '
             "Follow it where it fits the task now, adapt the parts that differ (for example what to draw or "
             "type), and check the screen as you go:"]
    lines += [f"  {i}. {describe(s)}" for i, s in enumerate(r["steps"][:PLAN_STEPS], 1)]
    if len(r["steps"]) > PLAN_STEPS:
        lines.append(f"  ... and {len(r['steps']) - PLAN_STEPS} more steps like these")
    return "\n".join(lines) + "\n\n"


def list_text() -> str:
    items = load()
    if not items:
        return "No saved routines yet. When a task works, Sill keeps its steps here."
    lines = [f'{i}. "{r["task"]}": {len(r["steps"])} steps, made by {r["made_by"]}'
             + ("" if r.get("repeat") else " (a plan only, not repeated as it is)")
             for i, r in enumerate(items, 1)]
    return "Saved routines:\n" + "\n".join(lines) + "\n(\"forget routine 2\" or \"forget routines\" removes them)"


def forget(which: str) -> str:
    items = load()
    if which in ("all", ""):
        _write([])
        return f"Forgot all {len(items)} routines."
    try:
        n = int(which)
        gone = items.pop(n - 1)
    except (ValueError, IndexError):
        return f"There's no routine {which}. Say \"show routines\" to see them."
    _write(items)
    return f'Forgot the routine for "{gone["task"]}".'

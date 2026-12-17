"""Saved routines (routines.py): kept when a task works, repeated with no model, given as a plan for similar tasks.
Uses a temporary routines file and fake models; touches nothing on screen: python test_routines.py"""
import json
import tempfile
from pathlib import Path

import agent
import elements
import routines
import takeover

agent.log.disabled = True  # keep test runs out of sill.log
agent.frontier.MODE = "off"
agent.takeover.HELPER = "off"  # never start Claude Code from a test
agent.set_backend("ollama")  # tests ignore the ⚙ choice saved in settings.json
agent.config.MOUSE_OVERRIDE_PX = 10**9
agent.config.INSTANT = True
agent.config.ROUTINES = True
routines.FILE = Path(tempfile.mkdtemp()) / "routines.json"  # never the real one

SAVE = elements.Element(7, "Button", "Save", 300, 40, "window")
NOTE = elements.Element(9, "Document", "Text editor", 600, 500, "window")


class Fake(agent.Agent):
    """Canned model replies; records actions instead of doing them; the screen has the given elements."""
    def __init__(self, replies=(), els=(SAVE, NOTE), fail_on=None, dry_run=False):
        super().__init__(agent.Hooks(), dry_run=dry_run)
        self.replies, self.els, self.fail_on = list(replies), list(els), fail_on
        self.did, self.prompts = [], []
        self.hooks.status = lambda m: None
        self.hooks.confirm = lambda d: True
        self.remember = lambda *x: None
    def capture(self):
        return None, {"left": 0, "top": 0, "width": 1000, "height": 1000}
    def collect_elements(self, mon):
        return list(self.els)
    def ask_model(self, task, history, img, els=None):
        self.prompts.append(self._plan)
        if not self.replies:
            raise AssertionError("the model was asked but has no reply left")
        return agent.parse_action(self.replies.pop(0))
    def execute(self, act, mon):
        if self.fail_on and self.fail_on in act.describe():
            raise agent.commands.Refused("that didn't work")
        self.did.append(act.describe())
        return None


def reply(**a):
    a.setdefault("thought", "")
    return json.dumps(a)


OPEN = reply(action="open_app", text="Notepad", goal="open notepad")
TYPE = reply(action="type", element=9, text="hello there", goal="type the greeting")
SAVEKEY = reply(action="hotkey", keys="ctrl+s", goal="save")
DONE = reply(action="done", text="Typed it.")
TASK = "open notepad and type hello there"

# ---- 1. a task that works is kept as a routine (elements by kind and name, not number) ----------------------
f = Fake([OPEN, TYPE, SAVEKEY, DONE])
assert f.run(TASK) == "Typed it."
saved = routines.load()
assert len(saved) == 1 and saved[0]["task"] == TASK and saved[0]["repeat"] and saved[0]["fails"] == 0
steps = saved[0]["steps"]
assert [s["action"] for s in steps] == ["open_app", "type", "hotkey"]
assert steps[1]["target"] == {"kind": "Document", "name": "Text editor", "where": "window"}
assert "element" not in steps[1] and not any(k.startswith("_") for s in steps for k in s)
assert saved[0]["made_by"] == agent.model_label()

# ---- 2. the same task again: repeated with no model, the element found again at its new place ------------------
moved = elements.Element(3, "Document", "Text editor", 100, 900, "window")  # another number and place now
f = Fake([], els=(moved,))
result = f.run("Please open Notepad and type hello there.")  # same task, said a little differently
assert result == "Done: repeated the routine that worked before (3 steps, no model)."
assert f.did == ['open app Notepad', 'type "hello there" into [3] Document "Text editor"', "press ctrl+s"]
assert routines.load()[0]["uses"] == 1  # saved again after the repeat

# ---- 3. a step that can't be done: the model carries on from there, with the routine as its plan ------------------
class FailsOnce(Fake):
    def execute(self, act, mon):
        if act.action == "hotkey" and not getattr(self, "failed_once", False):
            self.failed_once = True
            raise agent.commands.Refused("the window wasn't ready")
        return super().execute(act, mon)


f = FailsOnce([SAVEKEY, DONE])
assert f.run(TASK) == "Typed it."
assert f.did == ["open app Notepad", 'type "hello there" into [9] Document "Text editor"', "press ctrl+s"]
assert len(f.prompts) == 2 and "A routine that worked before" in f.prompts[0]
assert '1. open_app text="Notepad"' in f.prompts[0] and 'type Document "Text editor" text="hello there"' in f.prompts[0]
assert any("repeating a saved routine stopped here: the window wasn't ready" in h for h in f._history)
assert routines.load()[0]["fails"] == 0  # it worked in the end, so the routine was saved fresh

# a button that isn't on screen any more also hands over to the model
f = Fake([TYPE, SAVEKEY, DONE], els=())
# the replay looks for "Text editor" before the model is ever asked: it isn't there, so the model takes over
calls = {"n": 0}
def collect(mon):
    calls["n"] += 1
    return [SAVE] if calls["n"] == 1 else [SAVE, NOTE]
f.collect_elements = collect
assert f.run(TASK) == "Typed it."
assert any('Document "Text editor" isn\'t on screen now' in h for h in f._history)

# ---- 4. a routine that keeps failing when repeated is dropped --------------------------------------------------
class AlwaysFails(Fake):
    def execute(self, act, mon):
        if act.action == "hotkey":
            raise agent.commands.Refused("no")
        return super().execute(act, mon)


for n in range(2):
    assert routines.exact(TASK) is not None
    f = AlwaysFails([reply(action="ask_user", text="Which file?")])
    f.hooks.ask = lambda q: None  # the user doesn't answer: the task stops unfinished
    try:
        f.run(TASK)
        raise AssertionError("should stop")
    except agent.StopRequested:
        pass
assert routines.exact(TASK) is None and routines.load() == []  # failed twice: dropped

# ---- 5. a similar task: the model gets the routine as a plan, nothing is repeated blindly --------------------------
Fake([OPEN, TYPE, DONE]).run("open notepad and type good morning")
f = Fake([OPEN, reply(action="type", element=9, text="good night"), DONE])
f.run("open notepad and type good night")
assert f.did[0] == "open app Notepad" and "good night" in f.did[1]  # the model's steps, not the routine's
assert 'A routine that worked before on this PC, for the task "open notepad and type good morning"' in f.prompts[0]
assert 'text="hello there"' in f.prompts[0]  # what that routine typed
f = Fake([reply(action="open_app", text="Paint"), DONE])
f.run("draw a cat in paint")
assert f.prompts[0] == ""  # nothing similar: no plan

# ---- 6. what is never kept, or never repeated blindly ------------------------------------------------------------
routines._write([])
Fake([reply(action="open_url", text="shop.example.com"), DONE]).run("buy the blue shoes on shop.example.com")
assert routines.load() == []  # money and orders: never
f = Fake([reply(action="read_page"), reply(action="done", text="It's 30 degrees.")])
f.run("what's the weather on weather.com")
r = routines.load()[0]
assert r["repeat"] is False  # it reads something fresh each time: a plan only
f = Fake([reply(action="read_page"), reply(action="done", text="It's 25 degrees.")])
assert f.run("what's the weather on weather.com") == "It's 25 degrees."  # asked the model, didn't replay
f = Fake([reply(action="type", element=9, text="x"), reply(action="ask_user", text="?")])
f.hooks.ask = lambda q: None
try:
    f.run("type x somewhere")
except agent.StopRequested:
    pass
assert all(r["task"] != "type x somewhere" for r in routines.load())  # it didn't finish: not kept
agent.config.ROUTINES = False
Fake([OPEN, DONE]).run("open notepad please and wait")
assert all("wait" not in r["task"] for r in routines.load())  # SILL_ROUTINES=0: nothing kept
agent.config.ROUTINES = True
f = Fake([OPEN, DONE], dry_run=True)
f.run("open notepad for a dry run")
assert all("dry run" not in r["task"] for r in routines.load())

# a step that changed nothing on screen isn't part of the routine
routines._write([])
from PIL import Image
f = Fake([reply(action="click", element=7, goal="save"), reply(action="click", element=7, goal="save"), DONE])
shots = iter(["black", "black", "white"])  # the first click changed nothing, the second did
f.capture = lambda: (Image.new("RGB", (64, 40), next(shots)), {"left": 0, "top": 0, "width": 1000, "height": 1000})
f.run("click save")
assert routines.load()[0]["steps"] == [{"action": "click", "goal": "save",
                                       "target": {"kind": "Button", "name": "Save", "where": "window"}}]

# ---- 7. Claude Code: its steps are kept, and only when it says the task is [done] -----------------------------------
routines._write([])
f = Fake([])
tk = takeover.Takeover(f, "draw a cat", [], takeover.DIRECT)
assert tk.finished("[done] Drew a cat in Paint.") == "Drew a cat in Paint." and f._task_ok
f._task_ok = False
assert tk.finished("[not done] Paint wouldn't open.") == "Paint wouldn't open." and not f._task_ok
assert tk.finished("Drew it.") == "Drew it." and not f._task_ok
tk.els = [SAVE]
tk.mon = {"left": 0, "top": 0, "width": 1000, "height": 1000}
assert tk.do({"action": "click", "element": 7, "goal": "save"})["ok"]
assert f._steps[-1]["target"]["name"] == "Save" and f._made_by == "Claude Code"
assert "{plan}" not in tk.build_prompt()
f._plan = routines.plan_text({"task": "draw a dog", "made_by": "Claude Code", "steps": [{"action": "open_app",
                                                                                       "text": "Paint"}]})
assert 'for the task "draw a dog"' in tk.build_prompt() and "[done]" in tk.build_prompt()

# ---- 8. show and forget them --------------------------------------------------------------------------------------
routines._write([])
Fake([OPEN, DONE]).run("open notepad now and then")
Fake([reply(action="open_app", text="Paint"), DONE]).run("open paint and leave it")
f = Fake([])
listing = f.run("show my routines")
assert '1. "open notepad now and then": 1 steps' in listing and '2. "open paint and leave it"' in listing
assert f.run("forget routine 1") == 'Forgot the routine for "open notepad now and then".'
assert [r["task"] for r in routines.load()] == ["open paint and leave it"]
assert f.run("forget routine 9").startswith("There's no routine 9")
assert f.run("forget routines") == "Forgot all 1 routines." and routines.load() == []

# ---- long tasks and questions: kept only as a plan ----------------------------------------------------------------
routines._write([])
drag = {"action": "drag", "x": 1, "y": 2, "to_x": 3, "to_y": 4}
assert routines.save("draw a rabbit with the pencil", [dict(drag)] * 250, "Claude Code")
r = routines.load()[0]
assert len(r["steps"]) == routines.MAX_STEPS and r["repeat"] is False  # never repeated cut short
assert routines.exact("draw a rabbit with the pencil") is None
plan = routines.plan_text(r)
assert "  40. drag" in plan and "  41." not in plan and "... and 160 more steps like these" in plan
assert routines.save("draw a cat with the pencil", [dict(drag)] * 132, "Claude Code")
assert routines.exact("draw a cat with the pencil")["steps"].__len__() == 132  # long, but whole: repeated
for question in ("research how to make money quickly", "what's on my calendar today",
                 "find out the price of gold", "is notepad open?", "compare these two laptops"):
    routines.save(question, [{"action": "open_url", "text": "example.com"}], "Claude Code")
    assert routines.exact(question) is None, question  # the answer must be fresh: a plan only
routines.save("open example.com", [{"action": "open_url", "text": "example.com"}], "Claude Code")
assert routines.exact("open example.com") is not None
routines._write([])

# ---- 9. matching ---------------------------------------------------------------------------------------------------
assert routines.normalize("Please, Open Notepad!") == "open notepad"
assert routines.similarity("draw a cat in paint", "draw a dog in paint") == 0.5
assert routines.similarity("draw a cat in paint", "open youtube") == 0.0

print("all routine checks passed")

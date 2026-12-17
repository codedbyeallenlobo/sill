"""Checks for takeover.py and ctl.py: lessons, the hand-over, and the control server. No real clicks and no
real Claude Code: the agent and the `claude` command are stand-ins."""
import json
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

import agent
agent.log.disabled = True
agent.frontier.MODE = "off"
import takeover
agent.config.INSTANT = False  # these tests drive the model loop; test_instant.py covers instant commands
agent.config.ROUTINES = False  # no routines.json from tests; test_routines.py covers routines
agent.set_backend("ollama")  # tests ignore the ⚙ choice saved in settings.json

tmp = Path(tempfile.mkdtemp())
takeover.LESSONS = tmp / "lessons.json"
takeover.IDEAS = tmp / "ideas.md"

# ---- lessons ----
assert takeover.place("https://www.tradingview.com/chart/x", "") == "tradingview.com"
assert takeover.place("", "Untitled - Paint") == "paint"
assert takeover.place("", "Document1 - Word") == "word"
print(takeover.save_lesson("Paint", "Use  paint_draw for any picture"))
takeover.save_lesson("paint", "Use paint_draw for any picture")  # a duplicate is kept once
takeover.save_lesson("general", "Check the screen after typing")
data = json.loads(takeover.LESSONS.read_text(encoding="utf-8"))
assert data["paint"] == ["Use paint_draw for any picture"], data
txt = takeover.lessons_text("", "cat.png - Paint")
assert "[paint] Use paint_draw" in txt and "[general] Check the screen" in txt, txt
assert "paint_draw" not in takeover.lessons_text("https://example.com", "Example - Google Chrome")
for i in range(20):
    takeover.save_lesson("x.com", f"lesson {i}")
assert len(json.loads(takeover.LESSONS.read_text(encoding="utf-8"))["x.com"]) == takeover.MAX_LESSONS
try:
    takeover.save_lesson("paint", "   ")
    raise AssertionError("an empty lesson was saved")
except ValueError:
    pass

# ---- the hand-over: _take_over raises HandedOver when Claude Code is on, once per task ----
a = agent.Agent(dry_run=False)
takeover.HELPER = "claude"
takeover.claude_exe = lambda: "claude.exe"
try:
    a._take_over([], 3, "testing")
    raise AssertionError("no hand-over")
except takeover.HandedOver as h:
    assert h.why == "testing"
assert a._take_over([], 4, "again") is False  # only once per task
b = agent.Agent(dry_run=True)
assert b._take_over([], 3, "dry run") is False

# run() hands the task to take_over() with the history so far
seen = {}
def fake_take_over(ag, task, history, why):
    seen.update(task=task, why=why, history=list(history))
    return "Claude Code did it"
real_take_over, takeover.take_over = takeover.take_over, fake_take_over
c = agent.Agent(dry_run=False)
c._run = lambda task, max_steps=None: (_ for _ in ()).throw(takeover.HandedOver("2 steps failed"))
c.remember = lambda *x: None
assert c.run("draw a horse") == "Claude Code did it" and seen["why"] == "2 steps failed"
takeover.take_over = real_take_over
takeover.HELPER = "off"
assert not takeover.available() and "off" in takeover.status()


# ---- the control server, driven through ctl.py, with a stand-in agent ----
class FakeHooks(agent.Hooks):
    def __init__(self):
        self.asked, self.confirmed = [], []
    def status(self, msg): pass
    def confirm(self, desc):
        self.confirmed.append(desc); return "Recycle Bin" not in desc
    def ask(self, q):
        self.asked.append(q); return "blue please"


class FakeAgent:
    def __init__(self):
        self.hooks = FakeHooks()
        self.stop_event = threading.Event()
        self.page_url = ""
        self.done = []
        self._expected_mouse = None
    def _check_stop(self):
        if self.stop_event.is_set():
            raise agent.StopRequested("Stopped.")
        return False
    def capture(self):
        from PIL import Image
        return Image.new("RGB", (160, 100), "white"), {"left": 0, "top": 0, "width": 1600, "height": 1000}
    def collect_elements(self, mon):
        return [agent.ui_elements.Element(1, "Button", "Save", 100, 50, "front")]
    def needs_confirm(self, act):
        return act.action == "delete_file"
    def execute(self, act, mon):
        if act.action == "type" and act.text == "boom":
            raise ValueError("the box is read-only")
        self.done.append((act.action, act.target.name if act.target else act.text))
        return "typed" if act.action == "type" else None


takeover.DIR = tmp / "takeover"
takeover.SESSION = takeover.DIR / "session.json"
takeover.SCREEN = takeover.DIR / "screen.jpg"
fa = FakeAgent()
tk = takeover.Takeover(fa, "save the file", ["1. clicked File"], "testing")
import http.server
srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), takeover._handler(tk))
threading.Thread(target=srv.serve_forever, daemon=True).start()
takeover.DIR.mkdir(exist_ok=True)
takeover.SESSION.write_text(json.dumps({"port": srv.server_address[1], "token": tk.token}))

import ctl
ctl.SESSION = takeover.SESSION
here = Path(__file__).parent


def run(*args):
    """Run ctl.py as Claude Code would."""
    env = dict(__import__("os").environ, PYTHONIOENCODING="utf-8")
    code = (f"import ctl, sys; from pathlib import Path; ctl.SESSION = Path({str(takeover.SESSION)!r}); "
            "sys.exit(ctl.main(sys.argv[1:]))")
    p = subprocess.run([sys.executable, "-c", code, *args], cwd=here, capture_output=True, text=True,
                       encoding="utf-8", env=env, timeout=60)
    return p.returncode, p.stdout.strip()


code, out = run("do", '{"action": "click", "element": 1}')
assert code == 1 and "no element 1" in out, out  # must look first
code, out = run("look")
assert code == 0 and "Elements:" in out and "Save" in out and takeover.SCREEN.exists(), out
code, out = run("do", '{"action": "click", "element": 1, "goal": "save"}')
assert code == 0 and fa.done[-1] == ("click", "Save") and "Look again" in out, out
code, out = run("do", '{"action": "type", "text": "boom"}')
assert code == 1 and "read-only" in out, out
code, out = run("do", '{"action": "delete_file", "path": "C:/x.txt"}')
assert code == 1 and "did NOT allow" in out and fa.hooks.confirmed, out
code, out = run("do", "not json")
assert code == 2 and "not valid JSON" in out, out
code, out = run("ask", "Which colour?")
assert code == 0 and "blue please" in out and fa.hooks.asked == ["Which colour?"], out
code, out = run("learn", "paint", "Pick colours before drawing")
assert code == 0 and "saved a lesson for paint" in out, out
code, out = run("idea", "an action to set Paint's brush size")
assert code == 0 and "brush size" in takeover.IDEAS.read_text(encoding="utf-8")
code, out = run("actions")
assert code == 0 and "paint_draw" in out
assert any("REFUSED" in h for h in tk.history) and any("FAILED" in h for h in tk.history)
r = tk.handle({"token": "wrong", "cmd": "look"})
assert not r["ok"] and r["text"] == "wrong token"
fa.stop_event.set()
code, out = run("do", '{"action": "click", "element": 1}')
assert code == 1 and "STOP" in out, out
code, out = run("look")
assert code == 1 and "STOP" in out, out  # once stopped, every command says stop
srv.shutdown()

# without a session file ctl.py says Sill isn't waiting
takeover.SESSION.unlink()
code, out = run("look")
assert code != 0
print("all takeover checks passed")

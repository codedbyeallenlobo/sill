"""Quick checks that need no model and touch nothing on screen: python test_agent.py"""
import agent
import elements
from PIL import Image as _Img
import app  # noqa: F401  (makes sure the UI module imports)

agent.log.disabled = True  # keep test runs out of sill.log
agent.frontier.MODE = "off"
agent.takeover.HELPER = "off"  # never start Claude Code from a test  # no real Gemini calls in tests (a test turns it on itself)
agent.set_backend("ollama")  # tests ignore the ⚙ choice saved in settings.json
agent.config.ROUTINES = False  # no routines.json from tests; test_routines.py covers routines
agent.config.INSTANT = False  # these tests drive the model loop; test_instant.py covers instant commands
a = agent.Agent()

click = agent.parse_action('{"thought":"open it","action":"click","x":500,"y":250,"risky":false}')
assert click.describe() == "click at (500, 250)"
assert not a.needs_confirm(click)
assert a._to_px(click, {"left": 0, "top": 0, "width": 1921, "height": 1081}) == (960, 270)

nopos = agent.parse_action('{"thought":"click it","action":"click","risky":false}')
assert nopos.describe() == "click (no position given)"
try:
    a.execute(nopos, {"left": 0, "top": 0, "width": 100, "height": 100})
    raise AssertionError("click without x/y should fail")
except ValueError:
    pass  # run() records this as a failed step and asks the model again

assert agent._only_opens("open notepad", "Notepad")
assert agent._only_opens("Please launch the Paint app.", "paint")
assert not agent._only_opens("open notepad and type hello", "notepad")


class FakeModelAgent(agent.Agent):
    """Replays canned model replies and records actions instead of doing them."""
    def __init__(self, replies):
        super().__init__(agent.Hooks())
        self.replies = list(replies)
        self.done_actions = []
        self.hooks.status = lambda msg: None
        self.seen_history = []
    def capture(self):
        return None, {"left": 0, "top": 0, "width": 100, "height": 100}
    def collect_elements(self, mon):
        return [elements.Element(1, "Button", "Start", 1440, 1760, "taskbar"),
                elements.Element(2, "TextBox", "Search", 900, 1760, "taskbar")]
    def ask_model(self, task, history, img, els=None):
        self.seen_history = list(history)
        return agent.parse_action(self.replies.pop(0))
    def execute(self, act, mon):
        self.done_actions.append(act.describe())
        if act.target:
            self.done_actions.append(self._to_px(act, mon))


agent.config.MOUSE_OVERRIDE_PX = 10**9  # the real mouse moving mustn't stop these tests
OPEN = '{"thought":"open it","action":"open_app","text":"Notepad","risky":false}'
TYPE = '{"thought":"type","action":"type","text":"hello","risky":false}'

# "open notepad": finishes right after opening, no second open
f = FakeModelAgent([OPEN, OPEN, OPEN])
assert f.run("open notepad") == "Opened Notepad."
assert f.done_actions == ["open app Notepad"]

# longer task: a repeated open is skipped, then it carries on
f = FakeModelAgent([OPEN, OPEN, TYPE, '{"thought":"ok","action":"done","text":"typed hello","risky":false}'])
assert f.run("open notepad and type hello") == "typed hello"
assert f.done_actions == ["open app Notepad", 'type "hello"']

# same action three times in a row -> stop
f = FakeModelAgent([TYPE, TYPE, TYPE])
assert f.run("type hello somewhere").startswith("Stopped: I was repeating")

# clicking by element number uses the exact centre Windows reported
DONE = '{"thought":"ok","action":"done","text":"ok","risky":false}'
f = FakeModelAgent(['{"thought":"start","action":"click","element":1,"risky":false}', DONE])
assert f.run("click start") == "ok"
assert f.done_actions == ['click [1] Button "Start"', (1440, 1760)], f.done_actions

# typing into an element
f = FakeModelAgent(['{"thought":"s","action":"type","element":2,"text":"cats","risky":false}', DONE])
f.run("search cats")
assert f.done_actions[0] == 'type "cats" into [2] TextBox "Search"', f.done_actions

# number only in the thought (what gemma4 actually did) is still used; element 0 means none
p = agent.parse_action('{"thought":"Element [47] is the Start button.","action":"click","risky":false}')
assert p.element == 47
assert agent.parse_action('{"thought":"open","action":"open_app","element":0,"text":"Paint","risky":false}').element is None

# a number that isn't in the list is refused and the model is told why
f = FakeModelAgent(['{"thought":"?","action":"click","element":99,"risky":false}', DONE])
f.run("click something")
assert f.done_actions == [] and "no element 99" in f.seen_history[-1]

# --- drag: press, move, release (pyautogui swapped for a recorder; nothing moves) ----
assert "drag" in agent.ACTIONS and "to_x" in agent.ACTION_SCHEMA["properties"]
calls = []
_real = {n: getattr(agent.pyautogui, n) for n in ("moveTo", "mouseDown", "mouseUp")}
agent.pyautogui.moveTo = lambda x, y, duration=0: calls.append(("move", x, y, duration))
agent.pyautogui.mouseDown = lambda *a, **k: calls.append(("down",))
agent.pyautogui.mouseUp = lambda *a, **k: calls.append(("up",))
try:
    MON = {"left": 0, "top": 0, "width": 1001, "height": 1001}
    d = agent.parse_action('{"thought":"sun","action":"drag","element":0,"x":200,"y":300,'
                           '"to_x":300,"to_y":450,"risky":false}')
    assert d.describe() == "drag from (200, 300) to (300, 450)", d.describe()
    assert not a.needs_confirm(d)
    a.execute(d, MON)
    assert calls == [("move", 200, 300, 0), ("down",), ("move", 300, 450, 0.5), ("up",)], calls

    # a drag into the very corner stays 1px inside it, so the emergency stop doesn't fire
    calls.clear()
    a.execute(agent.parse_action('{"thought":"c","action":"drag","x":500,"y":500,"to_x":1000,'
                                 '"to_y":1000,"risky":false}'), MON)
    assert calls[2] == ("move", 999, 999, 0.5), calls

    # missing end, or start == end, is refused before the button goes down
    for bad in ('{"thought":"b","action":"drag","x":1,"y":1,"risky":false}',
                '{"thought":"b","action":"drag","x":500,"y":500,"to_x":500,"to_y":500,"risky":false}'):
        calls.clear()
        try:
            a.execute(agent.parse_action(bad), MON)
            raise AssertionError("bad drag should fail")
        except ValueError:
            pass
        assert ("down",) not in calls, calls
    assert agent.parse_action('{"thought":"b","action":"drag","x":1,"y":1,"risky":false}').describe() \
        == "drag from (1, 1) to (no end given)"

    # the button is released even if the move fails
    calls.clear()
    def _boom(x, y, duration=0):
        if duration:
            raise RuntimeError("move failed")
        calls.append(("move", x, y, duration))
    agent.pyautogui.moveTo = _boom
    try:
        a.execute(d, MON)
    except RuntimeError:
        pass
    assert calls[-1] == ("up",), calls
finally:
    for n, fn in _real.items():
        setattr(agent.pyautogui, n, fn)

# --- step memory: each history line says what the step was for ---------------------
assert "goal" in agent.ACTION_SCHEMA["required"]
g = agent.parse_action('{"thought":"t","goal":"  draw   the sun ","action":"wait","risky":false}')
assert g.goal == "draw the sun"
assert agent.history_line(5, "drag from (1, 1) to (2, 2)", "draw the sun") == \
    "5. drag from (1, 1) to (2, 2)  [for: draw the sun]"
assert agent.history_line(6, "click at (1, 1)", "", "FAILED: x") == "6. click at (1, 1) FAILED: x"
SUN = '{"thought":"t","goal":"draw the sun","action":"drag","x":10,"y":10,"to_x":20,"to_y":20,"risky":false}'
f = FakeModelAgent([SUN, DONE])
f.run("draw a sun")
assert f.seen_history == ["1. drag from (10, 10) to (20, 20)  [for: draw the sun]"], f.seen_history


# the model sees up to HISTORY_SHOWN earlier steps, and is told when older ones are hidden
class PromptAgent(agent.Agent):
    def _ask_ollama(self, prompt, image_b64):
        self.prompt = prompt
        return agent.parse_action(DONE)


pa = PromptAgent(agent.Hooks())
pa.ask_model("t", [f"{i}. wait" for i in range(1, 26)], _Img.new("RGB", (8, 8)), [])
assert "(5 earlier steps not shown)" in pa.prompt and "6. wait" in pa.prompt and "\n5. wait" not in pa.prompt

# --- canvas points: the model picks numbers instead of guessing pixels ---------------
area = elements.Area("Using Oval tool on Canvas", 657, 631, 2223, 1340)  # Paint's real canvas
pts = elements.grid_points(area, 50)
assert len(pts) == elements.GRID_COLS * elements.GRID_ROWS
assert pts[0].id == 50 and pts[-1].id == 50 + len(pts) - 1
assert all(area.left < p.x < area.right and area.top < p.y < area.bottom for p in pts)  # never on the edge
assert pts[0].x < pts[1].x and pts[0].y == pts[1].y                    # a row runs left to right
assert pts[elements.GRID_COLS].y > pts[0].y                             # the next row is lower
assert pts[0].label() == "[50] point on the canvas (row 1, column 1)"
listing = elements.as_text([elements.Element(1, "ListItem", "Oval", 10, 10, "window")] + pts)
assert '[1] ListItem "Oval"' in listing and "row 1: 50 51 52" in listing and "[50]" not in listing
assert listing.count("\n") < 12  # 60 points take 6 short lines, not 60

assert "to_element" in agent.ACTION_SCHEMA["required"]
assert agent.parse_action('{"thought":"t","action":"drag","element":50,"to_element":61,"risky":false}').to_element == 61
assert agent.parse_action('{"thought":"t","action":"click","element":1,"to_element":0,"risky":false}').to_element is None


class CanvasAgent(FakeModelAgent):
    def collect_elements(self, mon):
        return super().collect_elements(mon) + elements.grid_points(area, 3)


f = CanvasAgent(['{"thought":"sun","goal":"draw the sun","action":"drag","element":4,"to_element":15,'
                 '"risky":false}', DONE])
f.run("draw a sun")
assert f.done_actions[0] == "drag from [4] point on the canvas (row 1, column 2) to [15] point on the canvas (row 2, column 3)", f.done_actions
f = CanvasAgent(['{"thought":"x","action":"drag","element":4,"to_element":999,"risky":false}', DONE])
f.run("draw")
assert f.done_actions == [] and "no element 999" in f.seen_history[-1]

# a real drag between points uses both points' exact pixels
calls.clear()
_real = {n: getattr(agent.pyautogui, n) for n in ("moveTo", "mouseDown", "mouseUp", "click")}
_real_sleep = agent.time.sleep
agent.pyautogui.moveTo = lambda x, y, duration=0: calls.append(("move", x, y, duration))
agent.pyautogui.mouseDown = lambda *a, **k: calls.append(("down",))
agent.pyautogui.mouseUp = lambda *a, **k: calls.append(("up",))
agent.pyautogui.click = lambda x, y: calls.append(("click", x, y))
agent.time.sleep = lambda s: calls.append(("sleep", s)) if s == agent.DOUBLE_CLICK_S + 0.15 else None
try:
    # Paint swallows the first press after a toolbar click, and keeps a new shape "live" until
    # you click elsewhere. So: focus click, wait past double-click time, drag, click below the canvas.
    d = agent.parse_action('{"thought":"t","action":"drag","element":4,"to_element":15,"risky":false}')
    d.target, d.to_target = pts[1], pts[12]
    a.execute(d, {"left": 0, "top": 0, "width": 2880, "height": 1800})
    below = (area.left + (area.right - area.left) // 4, area.bottom + 40)
    assert calls == [("click", pts[1].x, pts[1].y), ("sleep", agent.DOUBLE_CLICK_S + 0.15),
                     ("move", pts[1].x, pts[1].y, 0), ("down",), ("move", pts[12].x, pts[12].y, 0.5), ("up",),
                     ("click", *below)], calls
    assert area.top < pts[1].y < area.bottom and below[1] > area.bottom  # the finishing click is off the canvas

    # no room below the canvas: finish above it instead
    calls.clear()
    agent.Agent._finish_shape((100, 200, 900, 1790), {"left": 0, "top": 0, "width": 2880, "height": 1800})
    assert calls == [("click", 300, 160)], calls

    # a click on a canvas point (e.g. with the Fill tool) also gets the focus click first
    calls.clear()
    c = agent.parse_action('{"thought":"t","action":"click","element":4,"risky":false}')
    c.target = pts[1]
    agent.pyautogui.click = lambda x, y: calls.append(("click", x, y))
    a.execute(c, {"left": 0, "top": 0, "width": 2880, "height": 1800})
    assert [x for x in calls if x[0] != "sleep"] == [("click", pts[1].x, pts[1].y)] * 2, calls

    # an ordinary drag (not on a canvas point) gets no extra clicks
    calls.clear()
    a.execute(agent.parse_action('{"thought":"t","action":"drag","x":100,"y":100,"to_x":200,"to_y":200,'
                                 '"risky":false}'), {"left": 0, "top": 0, "width": 1001, "height": 1001})
    assert not [x for x in calls if x[0] == "click"], calls
finally:
    for n, fn in _real.items():
        setattr(agent.pyautogui, n, fn)
    agent.time.sleep = _real_sleep

# a shape between two points of one row is flat and invisible: refused, and the model is told why
f = CanvasAgent(['{"thought":"sun","goal":"draw the sun","action":"drag","element":4,"to_element":6,"risky":false}', DONE])
f.run("draw a sun")
assert f.done_actions == [] and "REFUSED" in f.seen_history[-1] and "same row" in f.seen_history[-1], f.seen_history
assert "Try 4 to 16 instead." in f.seen_history[-1], f.seen_history  # one row down, still reaching column 4
f = CanvasAgent(['{"thought":"s","goal":"draw the sun","action":"drag","element":4,"to_element":25,"risky":false}', DONE])
f.run("draw a sun")
assert f.done_actions and "REFUSED" not in " ".join(f.seen_history)  # 4 -> 25: two rows down, one across
f = CanvasAgent(['{"thought":"s","goal":"draw the sun","action":"drag","element":4,"to_element":14,"risky":false}', DONE])
f.run("draw a sun")
assert "same column" in f.seen_history[-1] and "Try 4 to 15 instead." in f.seen_history[-1], f.seen_history
# at the bottom row it suggests going up instead
bottom = elements.grid_points(area, 3)[-10]  # row 6, column 1
f = CanvasAgent([f'{{"thought":"g","goal":"draw grass","action":"drag","element":{bottom.id},'
                 f'"to_element":{bottom.id + 3},"risky":false}}', DONE])
f.run("draw grass")
assert f"Try {bottom.id} to {bottom.id - 10 + 3} instead." in f.seen_history[-1], f.seen_history
# a line along a row is fine, and "gray" doesn't count as a ray
f = CanvasAgent(['{"thought":"t","goal":"draw a sun ray","action":"drag","element":4,"to_element":6,"risky":false}', DONE])
f.run("draw a ray")
assert f.done_actions, f.seen_history
f = CanvasAgent(['{"thought":"in blue-gray","goal":"draw a cloud","action":"drag","element":4,"to_element":6,"risky":false}', DONE])
f.run("draw a cloud")
assert f.done_actions == []

# "press esc" with the key put in text instead of keys still works
assert agent.parse_action('{"thought":"t","action":"hotkey","text":"esc","risky":false}').keys == "esc"
assert agent.parse_action('{"thought":"t","action":"type","text":"hi","risky":false}').keys == ""

# the word "format" in the model's reasoning isn't a reason to ask; formatting a drive is
fmt = agent.parse_action('{"thought":"The last try failed because the hotkey format was wrong.",'
                         '"action":"hotkey","keys":"esc","risky":false}')
assert not a.needs_confirm(fmt)
assert a.needs_confirm(agent.parse_action('{"thought":"Format the drive D.","action":"click","x":1,"y":1,"risky":false}'))

# the point numbers are drawn onto the screenshot (and only when there are points)
shot = _Img.new("RGB", (1600, 1000), "white")
MON2880 = {"left": 0, "top": 0, "width": 2880, "height": 1800}
marked = agent.mark_points(shot, MON2880, pts)
assert marked.size == shot.size and marked is not shot and shot.getpixel((10, 10)) == (255, 255, 255)
p0 = pts[0]
assert marked.getpixel((round(p0.x * 1600 / 2880), round(p0.y * 1000 / 1800))) == (255, 0, 255)
assert agent.mark_points(shot, MON2880, []) is shot

# drag can start on a listed element
f = FakeModelAgent(['{"thought":"move","action":"drag","element":1,"to_x":10,"to_y":10,"risky":false}', DONE])
f.run("drag start")
assert f.done_actions == ['drag from [1] Button "Start" to (10, 10)', (1440, 1760)], f.done_actions

print("element list:\n" + elements.as_text(FakeModelAgent([]).collect_elements(None)))

# --- cloud backend: talk to a fake llama-server on this PC ---------------------------
import json as _json
import threading as _threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from PIL import Image as _Image

seen_requests = []

class FakeLlamaServer(BaseHTTPRequestHandler):
    def log_message(self, *args): pass
    def _send(self, obj):
        raw = _json.dumps(obj).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)
    def do_GET(self):
        self._send({"data": [{"id": "qwen4"}]})
    def do_POST(self):
        seen_requests.append(_json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
        self._send({"choices": [{"message": {"content":
                    '{"thought":"Start is [1].","action":"click","element":1,"risky":false}'}}],
                    "timings": {"prompt_ms": 900, "prompt_n": 1500, "predicted_ms": 300, "predicted_n": 30}})

srv = HTTPServer(("127.0.0.1", 0), FakeLlamaServer)
_threading.Thread(target=srv.serve_forever, daemon=True).start()
saved = (agent.config.BACKEND, agent.config.SERVER_URL)
agent.config.BACKEND, agent.config.SERVER_URL = "server", f"http://127.0.0.1:{srv.server_port}"
try:
    assert agent.check_ollama() is None, "fake server should count as ready"
    act = a.ask_model("click start", [], _Image.new("RGB", (64, 40)), [])
    assert act.action == "click" and act.element == 1
    req = seen_requests[-1]
    parts = req["messages"][1]["content"]
    assert parts[0]["image_url"]["url"].startswith("data:image/jpeg;base64,")
    assert "click start" in parts[1]["text"]
    assert "element" in req["response_format"]["json_schema"]["schema"]["required"]
    assert req["chat_template_kwargs"] == {"enable_thinking": False}
finally:
    srv.shutdown()
    agent.config.BACKEND, agent.config.SERVER_URL = saved
agent.config.BACKEND, agent.config.SERVER_URL = "server", "http://127.0.0.1:9"  # nothing listens here
assert "Can't reach the model server" in agent.check_ollama()
agent.config.BACKEND, agent.config.SERVER_URL = saved

import numpy as np
import voice
quiet_room = np.full(16000, 0.002, dtype=np.float32)
assert voice.is_silent(quiet_room) and not voice.is_blocked(quiet_room)
assert voice.is_blocked(np.zeros(16000, dtype=np.float32))
assert not voice.is_silent(np.full(16000, 0.05, dtype=np.float32))

noname = agent.parse_action('{"thought":"open it","action":"open_app","risky":false}')
try:
    a.execute(noname, {})
    raise AssertionError("open_app without a name should fail")
except ValueError:
    pass

send = agent.parse_action('junk {"thought":"send the email","action":"hotkey","keys":"ctrl+enter","risky":false} junk')
flagged = agent.parse_action('{"thought":"x","action":"type","text":"hi","risky":true}')
_fg = (agent.foreground_title, agent.foreground_class)
agent.foreground_title, agent.foreground_class = (lambda: "Inbox - Mail"), (lambda: "Chrome_WidgetWin_1")
try:
    # default (SILL_ASK=deletes): sending and the model's own risky flag don't ask
    assert agent.config.ASK == "deletes"
    assert not a.needs_confirm(send) and not a.needs_confirm(flagged)
    agent.config.ASK = "careful"  # the stricter mode still asks for them
    assert a.needs_confirm(send), "keyword 'send' should need confirmation when careful"
    assert a.needs_confirm(flagged)
finally:
    agent.config.ASK = "deletes"
    agent.foreground_title, agent.foreground_class = _fg

try:
    agent.parse_action('{"action":"explode"}')
    raise AssertionError("bad action accepted")
except ValueError:
    pass

# a link that wraps onto two lines: click the start of its last line, not the box centre
# (real numbers from Google's AI Overview, where the centre was plain text and 3 clicks did nothing)
assert elements.click_point("Link", 325, 1064, 1567, 1148) == (345, 1128)
assert elements.click_point("Link", 100, 100, 300, 140) == (200, 120)  # one line: centre
assert elements.click_point("Button", 0, 0, 400, 400) == (200, 200)  # only links get this

# when a click changes nothing on screen, the model is told so next step
plain = _Img.new("RGB", (200, 120), "white")
changed = plain.copy(); changed.paste((0, 0, 0), (0, 0, 120, 120))
assert agent.screen_unchanged(agent.thumb(plain), agent.thumb(plain.copy()))
assert not agent.screen_unchanged(agent.thumb(plain), agent.thumb(changed))


class ScreenAgent(FakeModelAgent):
    def __init__(self, replies, screens):
        super().__init__(replies)
        self.screens = list(screens)
    def capture(self):
        return self.screens.pop(0), {"left": 0, "top": 0, "width": 100, "height": 100}


CLICK = '{"thought":"open the link","goal":"open Google News","action":"click","element":1,"risky":false}'
f = ScreenAgent([CLICK, CLICK, DONE], [plain, plain.copy(), changed])
f.run("open google news")
assert agent.UNCHANGED_NOTE in f.seen_history[0], f.seen_history  # 1st click missed
assert agent.UNCHANGED_NOTE not in f.seen_history[1], f.seen_history  # 2nd one worked

# follow-up memory: a task remembers the earlier ones (task, how it ended, results, window in front)
_fg_title = agent.foreground_title
agent.foreground_title = lambda: "Google News.txt - Notepad"
try:
    COPY = ('{"thought":"copy","goal":"copy the headlines","action":"copy_page","element":0,"text":"headlines",'
            '"risky":false}')
    m = FakeModelAgent([COPY, '{"thought":"ok","action":"done","text":"Saved the headlines in Google News.txt",'
                              '"risky":false}'])
    m.execute = lambda act, mon: "copied 67 headlines to the clipboard"
    assert m.run("get Google News India headlines into Notepad") == "Saved the headlines in Google News.txt"
    assert len(m.memory) == 1 and m.memory[0]["front"] == "Google News.txt - Notepad"
    assert any("copied 67 headlines" in r for r in m.memory[0]["results"])
    mem = m.memory_text()
    assert mem.startswith("Earlier tasks this session") and "1. Task: get Google News India headlines" in mem
    assert "How it ended: Saved the headlines in Google News.txt" in mem and "Window in front afterwards" in mem
    # the next task's prompt starts with that memory
    prompts = []
    m2 = agent.Agent(dry_run=True)
    m2.memory = m.memory
    m2._ask_server = m2._ask_ollama = lambda prompt, img: prompts.append(prompt) or agent.Action("wait")
    m2.ask_model("now copy that text from Notepad into a Word file", [], _Img.new("RGB", (8, 8)), [])
    assert prompts[0].startswith("Earlier tasks this session") and "Task: now copy that text" in prompts[0]
    # a stopped task is remembered too, and only the last 3 tasks are kept
    s_ = FakeModelAgent([])
    s_.ask_model = lambda *a_, **k: (_ for _ in ()).throw(agent.StopRequested("You moved the mouse, so I stopped."))
    try:
        s_.run("task that gets stopped")
    except agent.StopRequested:
        pass
    assert s_.memory[0]["outcome"].startswith("stopped: You moved the mouse")
    for i in range(5):
        m.remember(f"task {i}", "done")
    assert [x["task"] for x in m.memory] == ["task 2", "task 3", "task 4"]
    # "new topic" forgets, without asking the model anything
    assert m.run("New topic") == "OK, new topic: I've forgotten the earlier tasks." and m.memory == []
    assert m.memory_text() == ""
    for t_ in ("start over", "forget everything.", "clear memory"):
        assert agent.FORGET.fullmatch(t_), t_
    assert not agent.FORGET.fullmatch("start over the download in Chrome")
finally:
    agent.foreground_title = _fg_title

# moving the mouse pauses the task; it carries on once you leave the PC alone, and Esc twice still stops it
import time as _t, threading as _th
_idle, _resume, _ovr = agent.idle_seconds, agent.config.RESUME_AFTER_IDLE, agent.config.MOUSE_OVERRIDE_PX
try:
    agent.config.MOUSE_OVERRIDE_PX = 40
    agent.config.RESUME_AFTER_IDLE = 1.0
    p_ = agent.Agent(dry_run=True); msgs = []; p_.hooks.status = msgs.append
    t0 = _t.monotonic()
    agent.idle_seconds = lambda: max(0.0, _t.monotonic() - t0 - 1.0)
    p_._expected_mouse = (-10000, -10000)
    assert p_._check_stop() is True and msgs[0].startswith("Paused") and msgs[-1] == "Carrying on..."
    assert p_._check_stop() is False
    agent.idle_seconds = lambda: 0.0
    p_._expected_mouse = (-10000, -10000)
    _th.Timer(0.3, p_.stop).start()
    try:
        p_._check_stop(); raise AssertionError("Esc twice didn't stop a paused task")
    except agent.StopRequested as e:
        assert str(e) == "Stopped."
    p_.stop_event.clear(); agent.config.ON_MOUSE = "stop"; p_._expected_mouse = (-10000, -10000)
    try:
        p_._check_stop(); raise AssertionError
    except agent.StopRequested as e:
        assert "moved the mouse" in str(e)
finally:
    agent.config.ON_MOUSE = "pause"
    agent.idle_seconds, agent.config.RESUME_AFTER_IDLE, agent.config.MOUSE_OVERRIDE_PX = _idle, _resume, _ovr
# a pause after the model decided: that action is dropped and the model looks again
q_ = FakeModelAgent(['{"thought":"copy","goal":"copy","action":"hotkey","element":0,"text":"ctrl+c","risky":false}',
                     '{"thought":"ok","action":"done","text":"ok","risky":false}'])
_n = {"n": 0}
def _chk():
    _n["n"] += 1
    return _n["n"] == 2
q_._check_stop = _chk
assert q_.run("copy it") == "ok"
assert any("didn't do \"press ctrl+c\"" in h for h in q_._history), q_._history

# clicking into text or copying isn't "nothing changed"; other clicks still are
from elements import Element as _El
def _a(js, kind=None):
    x = agent.parse_action(js)
    x.target = _El(1, kind, "x", 5, 5, "window") if kind else None
    return x
assert not agent.expects_visible_change(_a('{"action":"click","element":1,"risky":false}', "TextArea"))
assert not agent.expects_visible_change(_a('{"action":"click","element":1,"risky":false}', "TextBox"))
assert agent.expects_visible_change(_a('{"action":"click","element":1,"risky":false}', "Button"))
assert not agent.expects_visible_change(_a('{"action":"hotkey","text":"ctrl+c","risky":false}'))
assert not agent.expects_visible_change(_a('{"action":"hotkey","text":"ctrl + a","risky":false}'))
assert agent.expects_visible_change(_a('{"action":"hotkey","text":"ctrl+v","risky":false}'))
# a copy reports what the clipboard now holds (or that nothing was copied)
import pyperclip as _pc
_clip = _pc.paste()
_hk = agent.pyautogui.hotkey
try:
    c_ = agent.Agent(dry_run=True)
    agent.pyautogui.hotkey = lambda *k: _pc.copy("AI NEWS SUMMARIES - compiled from TechCrunch")
    r_ = c_.execute(_a('{"action":"hotkey","text":"ctrl+c","risky":false}'), None)
    assert r_.startswith("copied: the clipboard now holds 44 characters") and "AI NEWS" in r_, r_
    _pc.copy("old text")
    agent.pyautogui.hotkey = lambda *k: None  # nothing selected: nothing copied
    r_ = c_.execute(_a('{"action":"hotkey","text":"ctrl+c","risky":false}'), None)
    assert r_.startswith("nothing was copied") and _pc.paste() == "old text", r_
finally:
    agent.pyautogui.hotkey = _hk
    _pc.copy(_clip)

# an empty reply after thinking is asked again without thinking
import requests as _rq
_post, _think = agent.requests.post, agent.config.THINK
bodies = []
class _R:
    def __init__(self, content): self._c = content
    def raise_for_status(self): pass
    def json(self): return {"choices": [{"message": {"content": self._c}}], "usage": {"completion_tokens": 3000}}
def _fake_post(url, json=None, headers=None, timeout=None):
    bodies.append(dict(json))
    return _R("" if len(bodies) == 1 else '{"thought":"t","goal":"g","action":"wait","element":0,"risky":false}')
try:
    agent.config.THINK = True
    agent.requests.post = _fake_post
    e_ag = agent.Agent(dry_run=True); e_ag.hooks.status = lambda m: None
    got = e_ag._ask_server("prompt", "aGk=")
    assert got.action == "wait" and len(bodies) == 2
    assert bodies[1]["chat_template_kwargs"] == {"enable_thinking": False} and bodies[1]["max_tokens"] == 1500
finally:
    agent.requests.post, agent.config.THINK = _post, _think

img, mon = a.capture()
assert img.width <= 1280 and mon["width"] > 0
print("all checks passed; screen", mon["width"], "x", mon["height"], "->", img.size)
print(agent.check_ollama() or "Ollama is running and the model is installed")

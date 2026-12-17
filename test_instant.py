"""Instant commands (instant.py): matched with no model call and run through the same safety rules.
Touches nothing on screen: python test_instant.py"""
import agent
import instant

agent.log.disabled = True  # keep test runs out of sill.log
agent.frontier.MODE = "off"
agent.takeover.HELPER = "off"  # never start Claude Code from a test
agent.set_backend("ollama")  # tests ignore the ⚙ choice saved in settings.json
agent.config.ROUTINES = False  # no routines.json from tests; test_routines.py covers routines
agent.config.MOUSE_OVERRIDE_PX = 10**9  # the real mouse moving mustn't stop these tests


def one(task):
    found = instant.match(task)
    assert found is not None and len(found) == 1, (task, found)
    return found[0]


# ---- the grammar -----------------------------------------------------------------------------
assert one("scroll down") == {"action": "scroll", "amount": -5, "goal": "scroll down"}
assert one("please scroll up 3")["amount"] == 3
assert one("Scroll down a little.")["amount"] == -2
assert one("scroll down a lot")["amount"] == -10
assert one("page down") == {"action": "hotkey", "keys": "pagedown", "goal": "page down"}
for said, keys in (("next tab", "ctrl+tab"), ("Zoom in.", "ctrl+="), ("go back", "alt+left"), ("undo", "ctrl+z"),
                   ("refresh", "f5"), ("new tab", "ctrl+t"), ("reopen closed tab", "ctrl+shift+t"),
                   ("task manager", "ctrl+shift+esc"), ("select all", "ctrl+a"), ("Sill, copy that", "ctrl+c")):
    assert one(said)["keys"] == keys, said
assert one("press ctrl+s")["keys"] == "ctrl+s"
assert one("press control shift t")["keys"] == "control+shift+t"  # agent.KEY_ALIASES turns control into ctrl
assert one("hit the enter key")["keys"] == "enter"
assert one("open notepad") == {"action": "open_app", "text": "notepad", "goal": "open notepad"}
assert one("can you launch the calculator app please")["text"] == "calculator"
assert one("Open Downloads") == {"action": "open_folder", "text": "downloads", "goal": "open downloads"}
assert one("open my photos folder")["text"] == "pictures"
assert one("go to youtube.com")["action"] == "open_url" and one("youtube.com")["text"] == "youtube.com"
assert one("open https://example.com/a/b")["text"] == "https://example.com/a/b"
assert one("google weather in Mumbai") == {"action": "web_search", "text": "weather in Mumbai", "goal": "search the web"}
assert one("volume up 10") == {"action": "media", "text": "volume_up", "amount": 10, "goal": "volume up 10"}
assert one("quieter")["text"] == "volume_down" and one("mute")["text"] == "mute" and one("next song")["text"] == "next"
assert one("minimize")["text"] == "minimize" and one("snap left")["text"] == "snap_left"
assert one("show desktop")["text"] == "show_desktop"
assert one("switch to Chrome") == {"action": "switch_to_app", "text": "Chrome", "goal": "switch to Chrome"}
assert one("dark mode") == {"action": "set_theme", "text": "dark", "goal": "dark mode"}
assert one("what time is it?")["text"] == "time" and one("battery")["text"] == "battery"
assert one("take a screenshot")["action"] == "save_screenshot"
assert one("lock the pc")["action"] == "lock_pc"
assert one("type hello world")["text"] == "hello world"
assert one('type "Dear Anna, see you at 5"')["text"] == "Dear Anna, see you at 5"  # quoted: typed exactly
assert one("bluetooth settings") == {"action": "open_settings", "text": "bluetooth", "goal": "open bluetooth settings"}
assert one("open display settings")["text"] == "display"
assert one("open settings") == {"action": "open_app", "text": "Settings", "goal": "open Settings"}
assert one("close notepad") == {"action": "close_app", "text": "notepad", "goal": "close notepad"}

# anything longer or less clear goes to the model
for task in ("open paint and draw a cat", "type a reply to Anna", "scroll to the comments",
             "open the file from my email", "switch to the window with the report", "close everything",
             "draw a dog", "open a new word document", "what is on my screen", "search for flights to goa",
             "open youtube and play music", "close this", "open notepad, then type hi", "make the text bold",
             "go to the settings and turn on bluetooth", "open report.pdf", "type out the headlines",
             "x" * 90, "", "   "):
    assert instant.match(task) is None, task
assert instant.is_instant("next tab") and not instant.is_instant("open paint and draw a cat")

# "again" repeats the last scroll for a short while; "a little more" does half of it
instant._last = None
assert instant.match("again") is None  # nothing to repeat
instant.match("scroll down 6")
assert instant.is_instant("again")
assert instant.match("again") == [{"action": "scroll", "amount": -6, "goal": "scroll down"}]
assert instant.match("a little more")[0]["amount"] == -3
instant._last = (instant._last[0] - 60, instant._last[1])  # a minute later it no longer repeats
assert instant.match("again") is None
assert instant.match("one more page")[0]["amount"] == -7  # without a recent scroll: a page down


# ---- in the agent: no model call, same safety rules ----------------------------------------------
class NoModelAgent(agent.Agent):
    def __init__(self, answer=True, dry_run=False):
        super().__init__(agent.Hooks(), dry_run=dry_run)
        self.done_actions, self.asked = [], []
        self.hooks.status = lambda msg: None
        self.hooks.confirm = lambda desc: self.asked.append(desc) or answer
        self.remember = lambda *x: None
    def ask_model(self, *a, **k):
        raise AssertionError("an instant command must not call the model")
    def capture(self):
        raise AssertionError("an instant command doesn't need a screenshot")
    def execute(self, act, mon):
        self.done_actions.append(act.describe())
        return "battery: 81%" if act.action == "system_info" else None


points = []
agent._point_at_front_window = lambda: points.append(1)
agent.config.INSTANT = True
n = NoModelAgent()
assert n.run("next tab") == "Done: press ctrl+tab (instant, no model)"
assert n.done_actions == ["press ctrl+tab"] and not n.asked and not points
n = NoModelAgent()
assert n.run("battery") == "Battery: 81% (instant, no model)"
n = NoModelAgent()
n.run("scroll down")
assert n.done_actions == ["scroll down 5"] and points == [1]  # scrolls the window in front
assert n._history and "scroll down 5" in n._history[0]  # kept for follow-ups

# the same ask-first rules as the model's actions: by default (SILL_ASK=deletes) locking doesn't ask...
n = NoModelAgent(answer=False)
n.run("lock the pc")
assert n.asked == [] and n.done_actions == ["lock pc"]
# ...with SILL_ASK=careful it asks, and saying no stops it with nothing done
agent.config.ASK = "careful"
n = NoModelAgent(answer=False)
try:
    n.run("lock the pc")
    raise AssertionError("refusing should stop it")
except agent.StopRequested as e:
    assert "didn't allow" in str(e)
assert n.asked == ["lock pc"] and n.done_actions == []
n = NoModelAgent(answer=True)
n.run("lock my computer")
assert n.done_actions == ["lock pc"]
agent.config.ASK = "deletes"

# dry run: described, not done
n = NoModelAgent(dry_run=True)
assert n.run("open notepad").startswith("(dry run) open app notepad")
assert n.done_actions == []

# a refused action is reported, not hidden
class Refusing(NoModelAgent):
    def execute(self, act, mon):
        raise agent.commands.Refused('no open window has "zzz" in its title')
assert Refusing().run("switch to zzz").startswith("Couldn't switch to")

# SILL_INSTANT=0: everything goes to the model
agent.config.INSTANT = False
try:
    NoModelAgent().run("next tab")
    raise AssertionError("with instant commands off, the model should be asked")
except AssertionError as e:
    assert "must not call the model" in str(e) or "screenshot" in str(e)
agent.config.INSTANT = True

print("all instant command checks passed")

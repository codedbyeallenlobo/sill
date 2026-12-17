"""Checks for browser.py and the agent's use of web elements, with a fake extension (no browser needed).
python test_browser.py"""
import threading
import time

import requests

import agent
agent.log.disabled = True  # keep test runs out of sill.log
agent.frontier.MODE = "off"
agent.takeover.HELPER = "off"  # never start Claude Code from a test  # no real Gemini calls in tests (a test turns it on itself)
agent.set_backend("ollama")  # tests ignore the ⚙ choice saved in settings.json
agent.config.ROUTINES = False  # no routines.json from tests; test_routines.py covers routines
agent.config.INSTANT = False  # these tests drive the model loop; test_instant.py covers instant commands
import browser
import elements

PORT = 8799
b = browser.Bridge(PORT)
assert b.start()
URL = f"http://127.0.0.1:{PORT}"
H = {"X-Sill": "1"}

# ---- who may talk to it ----
assert requests.get(URL + "/poll", timeout=5).status_code == 403, "no header: refused"
assert requests.get(URL + "/poll", headers={**H, "Origin": "https://evil.example"}, timeout=5).status_code == 403, \
    "a web page: refused"
assert requests.options(URL + "/poll", timeout=5).status_code == 403, "no CORS for pages"
assert requests.post(URL + "/result", json={"id": 1, "result": {}}, timeout=5).status_code == 403
assert not b.connected()
try:
    b.call({"cmd": "look"}, timeout=1)
    raise AssertionError("should need the extension")
except browser.BrowserError as e:
    assert "isn't connected" in str(e)

# ---- a fake extension: answers look / act / read like the real one ----
browser.POLL_WAIT = 1
seen_cmds = []
stop = threading.Event()


def fake_extension(origin=None):
    hdr = {**H, **({"Origin": origin} if origin else {})}
    while not stop.is_set():
        r = requests.get(URL + "/poll", headers=hdr, timeout=10)
        if r.status_code == 204:
            continue
        cmd = r.json()
        seen_cmds.append(cmd)
        if cmd["cmd"] == "look":
            res = {"title": "Google News", "url": "https://news.google.com/", "viewport": {"w": 1000, "h": 500},
                   "elements": [{"ref": 1, "kind": "link", "label": "India", "x": 100, "y": 50, "onScreen": True},
                                {"ref": 2, "kind": "searchbox", "label": "Search", "value": "old", "x": 500, "y": 20},
                                {"ref": 3, "kind": "button", "label": "Delete account", "x": 10, "y": 900,
                                 "onScreen": False}]}
        elif cmd["cmd"] == "read":
            res = {"title": "Google News", "url": "https://news.google.com/", "text": "Top stories " * 1000,
                   "headlines": ["Modi and Trump unveil a trade deal", "Coal mine rescue continues in Asansol",
                                 "Sensex closes higher on IT stocks"]}
        elif cmd["cmd"] == "act" and cmd["ref"] == 99:
            res = {"error": "that item isn't on the page any more: look at the new list"}
        elif cmd["cmd"] == "act" and cmd["action"] == "click":
            res = {"href": "https://news.google.com/india", "newTab": False, "clicked": "India"}
        elif cmd["cmd"] == "act":
            res = {"typed": cmd["text"]}
        else:
            res = {"error": "unknown"}
        requests.post(URL + "/result", headers=hdr, json={"id": cmd["id"], "result": res}, timeout=5)


t = threading.Thread(target=fake_extension, args=("chrome-extension://abc",), daemon=True)
t.start()
for _ in range(50):
    if b.connected():
        break
    time.sleep(0.05)
assert b.connected()
page = b.call({"cmd": "look"})
assert page["title"] == "Google News" and len(page["elements"]) == 3

# ---- matching the window and merging lists ----
assert browser.page_matches("Google News - Comet", "Google News")
assert not browser.page_matches("Untitled - Notepad", "Google News")
assert not browser.page_matches("Google News - Comet", "")
E = elements.Element
els = [E(1, "Tab", "Google News", 300, 20, "window"),          # the browser's own tab strip: kept
       E(2, "TextBox", "Address and search bar", 500, 70, "window"),
       E(3, "Link", "India", 400, 300, "window"),              # Windows' view of the page: replaced
       E(4, "Button", "Start", 1440, 1760, "taskbar")]
view = (200, 150, 2200, 1150)  # the page area on screen: 2000px wide for a 1000px-wide page, so scale 2
merged = browser.merge(els, page, view)
assert [e.id for e in merged] == list(range(1, len(merged) + 1))
assert [(e.where, e.name) for e in merged][:2] == [("window", "Google News"), ("window", "Address and search bar")]
web = [e for e in merged if e.where == "web"]
assert [(e.kind, e.ref) for e in web] == [("Web link", 1), ("Web searchbox", 2), ("Web button", 3)]
assert (web[0].x, web[0].y) == (200 + 100 * 2, 150 + 50 * 2)
assert 'Search (now: old)' == web[1].name and "further down the page" in web[2].name
assert merged[-1].where == "taskbar" and not any(e.name == "India" and e.where == "window" for e in merged)
listing = elements.as_text(merged)
assert "On the web page (exact" in listing and '[3] Web link "India"' in listing, listing

# ---- the agent acting on web elements ----
a = agent.Agent()
a.browser = b
marks = []
a.hooks.mark = lambda x, y: marks.append((x, y))
real_sleep = agent.time.sleep
agent.time.sleep = lambda s: None
real_click = agent.pyautogui.click
agent.pyautogui.click = lambda *a_, **k: (_ for _ in ()).throw(AssertionError("must not use the mouse"))
try:
    click = agent.parse_action('{"thought":"open India","action":"click","element":4,"risky":false}')
    click.target = web[0]
    assert a.execute(click, {}) == "opened https://news.google.com/india"
    assert seen_cmds[-1]["action"] == "click" and seen_cmds[-1]["ref"] == 1 and marks[-1] == (400, 250)
    typ = agent.parse_action('{"thought":"search","action":"type","element":5,"text":"cricket","risky":false}')
    typ.target = web[1]
    assert a.execute(typ, {}) == 'typed "cricket" into it'
    assert seen_cmds[-1]["action"] == "type" and seen_cmds[-1]["opts"] == {"enter": False}
    gone = agent.parse_action('{"thought":"x","action":"click","element":4,"risky":false}')
    gone.target = elements.Element(9, "Web link", "Old", 1, 1, "web", ref=99)
    try:
        a.execute(gone, {})
        raise AssertionError("a vanished item should fail")
    except ValueError as e:
        assert "isn't on the page any more" in str(e)
    dd = agent.parse_action('{"thought":"x","action":"type","element":4,"text":"Hindi","risky":false}')
    dd.target = elements.Element(9, "Web dropdown", "Language", 1, 1, "web", ref=7)
    a.execute(dd, {})
    assert seen_cmds[-1]["action"] == "select" and seen_cmds[-1]["text"] == "Hindi"
    # read_page: the page's text, cut to a size the model can take
    text = commands_result = a.read_page()
    assert text.startswith('page "Google News"') and text.endswith("...(more below)")
    assert len(text) < agent.PAGE_TEXT_CHARS + 200
    # copy_page: headlines go to the clipboard, not through the model's reply
    import pyperclip
    clip_before = pyperclip.paste()
    try:
        got = a.copy_page("headlines")
        assert got.startswith("copied 3 headlines") and "ctrl+v" in got
        assert pyperclip.paste() == ("Google News\nhttps://news.google.com/\n\nModi and Trump unveil a trade deal\n"
                                     "Coal mine rescue continues in Asansol\nSensex closes higher on IT stocks\n")
        assert "the page's text" in a.copy_page("text")
    finally:
        pyperclip.copy(clip_before)
    assert "copy_page" in agent.ACTIONS
    # a reply cut off for being too long says so, and points to copy_page
    try:
        agent.parse_action('{"thought": "type them", "action": "type", "text": "Modi and Trump unveil a trade')
        raise AssertionError("cut-off reply accepted")
    except ValueError as e:
        assert "cut off" in str(e) and "copy_page" in str(e)
finally:
    agent.time.sleep = real_sleep
    agent.pyautogui.click = real_click

# a web button named "Delete account" asks first, whatever the model wrote
_fg = (agent.foreground_title, agent.foreground_class)
agent.foreground_title, agent.foreground_class = (lambda: "Google News - Comet"), (lambda: "Chrome_WidgetWin_1")
try:
    del_click = agent.parse_action('{"thought":"click the button","action":"click","element":6,"risky":false}')
    del_click.target = web[2]
    assert a.needs_confirm(del_click)
    assert not a.needs_confirm(click), "opening a link doesn't ask"
finally:
    agent.foreground_title, agent.foreground_class = _fg

# ---- a command nobody picks up in time is dropped, never done late ----
stop.set()
t.join(timeout=5)
time.sleep(4.5)  # its last poll ends (1 s), then "connected" lasts 3 s more
assert not b.connected()
b.last_seen = time.monotonic()  # pretend it was just here, then went away
try:
    b.call({"cmd": "act", "action": "click", "ref": 1}, timeout=4)
    raise AssertionError("no answer should time out")
except browser.BrowserError as e:
    assert "didn't answer" in str(e)
assert b.pending == [], "the unanswered click was dropped"

# read_page without the extension tells the model to use the screenshot
a.browser = None
try:
    a.read_page()
    raise AssertionError("should be refused")
except agent.commands.Refused as e:
    assert "isn't connected" in str(e)
print("all browser checks passed")

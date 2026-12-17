"""Checks for commands.py: the safety rules first. Nothing is opened, closed, installed or switched off;
the only real changes are in a temporary folder in your user folder (removed at the end) and one
small test file sent to the Recycle Bin.   python test_commands.py"""
import json
import shutil
import zipfile
from pathlib import Path

import pyperclip

import agent
agent.log.disabled = True  # keep test runs out of sill.log
agent.frontier.MODE = "off"
agent.takeover.HELPER = "off"  # never start Claude Code from a test  # no real Gemini calls in tests (a test turns it on itself)
agent.set_backend("ollama")  # tests ignore the ⚙ choice saved in settings.json
agent.config.ROUTINES = False  # no routines.json from tests; test_routines.py covers routines
agent.config.INSTANT = False  # these tests drive the model loop; test_instant.py covers instant commands
import commands as C


def refused(fn, *args, contains=""):
    try:
        fn(*args)
    except C.Refused as e:
        assert contains.lower() in str(e).lower(), f"wrong reason: {e}"
        return str(e)
    raise AssertionError(f"{fn.__name__}{args} should have been refused")


def act(name, text="", path="", amount=None, thought="", to_path="", goal=""):
    raw = {"action": name, "thought": thought, "goal": goal, "element": 0, "to_element": 0, "risky": False,
           "text": text, "path": path, "to_path": to_path}
    if amount is not None:
        raw["amount"] = amount
    import json
    return agent.parse_action(json.dumps(raw))


def run(a):
    return C.run(a, ctx)


opened = []
C._startfile = opened.append  # record what would be opened instead of opening it
C.time.sleep = lambda s: None


class Ctx:
    def save_screenshot(self, path):
        Path(path).write_bytes(b"png")


ctx = Ctx()
HOME = C.HOME
T = HOME / "sill_selftest_tmp"
shutil.rmtree(T, ignore_errors=True)
T.mkdir()
clip_before = pyperclip.paste()
try:
    # ---- paths: only your own, visible, non-secret files ----
    assert C.resolve("downloads") == C.KNOWN["downloads"].resolve()
    assert C.resolve("desktop\\a.txt") == (C.KNOWN["desktop"] / "a.txt").resolve()
    assert C.resolve("sill_selftest_tmp") == T.resolve()
    assert C.resolve(str(HOME / "Desktop" / "x.txt")) == (C.KNOWN["desktop"] / "x.txt").resolve()
    assert C.resolve(str(HOME / "documents")) == C.KNOWN["documents"].resolve()
    refused(C.check_user_path, Path("C:/Windows/win.ini"), contains="inside your user folder")
    refused(C.check_user_path, HOME / ".ssh" / "id_ed25519", contains="hidden")
    refused(C.check_user_path, HOME / "AppData" / "Roaming" / "x.txt", contains="appdata")
    refused(C.check_user_path, T / ".env", contains="hidden")
    for secret in ("id_ed25519", "id_rsa.pub", "my passwords.txt", "server.pem", "vault.kdbx",
                   "api_token.json"):
        refused(C.check_user_path, T / secret, contains="key or password")
    C.check_user_path(T / "notes.txt")  # fine
    for main in ("desktop", "documents", "downloads", "home"):
        refused(C.check_changeable, C.resolve(main), contains="main folders")
    refused(run, act("read_file", path=str(HOME / ".ssh" / "id_ed25519")))
    refused(run, act("read_file", path="..\\..\\Windows\\win.ini"), contains="inside your user folder")
    refused(run, act("write_file", path="C:\\Windows\\evil.txt", text="x"), contains="inside your user folder")
    refused(run, act("delete_file", path="documents"), contains="main folders")
    refused(run, act("delete_file", path=str(HOME)), contains="main folders")
    refused(run, act("delete_file", path="C:\\Windows\\System32"), contains="inside your user folder")

    # ---- writing, reading, copying (never overwrites silently) ----
    f = T / "notes.txt"
    w = act("write_file", path=str(f), text="hello\nworld")
    assert not C.needs_confirm(w), "a new file needs no confirmation"
    assert "wrote" in run(w) and f.read_text() == "hello\nworld"
    assert C.needs_confirm(w) and "replace the existing file" in C.describe(w)
    assert "hello" in run(act("read_file", path=str(f)))
    (T / "blob.bin").write_bytes(b"\0\1\2" * 100)
    refused(run, act("read_file", path=str(T / "blob.bin")), contains="isn't a text file")
    (T / "big.txt").write_text("x" * (C.TEXT_LIMIT + 1))
    refused(run, act("read_file", path=str(T / "big.txt")), contains="200 KB")
    assert "copied" in run(act("copy_file", path=str(f), to_path=str(T / "copy.txt")))
    # a bare name means "next to it" (the model asked for shopping-backup.txt "in the same folder")
    assert str(T / "notes-backup.txt") in run(act("copy_file", path=str(f), to_path="notes-backup.txt"))
    refused(run, act("copy_file", path=str(f)), contains="needs to_path")
    refused(run, act("write_file", path=str(T / "empty.txt")), contains="needs text")
    (T / "empty.txt").write_text("")
    assert not C.needs_confirm(act("write_file", path=str(T / "empty.txt"), text="x")), "empty file: nothing to lose"
    refused(run, act("copy_file", path=str(f), text=str(T / "copy.txt")), contains="won't overwrite")
    run(act("create_folder", path=str(T / "sub")))
    assert "copied" in run(act("copy_file", path=str(f), text=str(T / "sub")))  # into a folder
    assert (T / "sub" / "notes.txt").exists()
    mv = act("move_file", path=str(T / "copy.txt"), text=str(T / "renamed.txt"))
    assert not C.needs_confirm(mv), "a rename in the same folder doesn't ask"
    assert C.needs_confirm(act("move_file", path=str(f), to_path="desktop"), careful=True), "careful: moving asks"
    assert not C.needs_confirm(act("move_file", path=str(f), to_path="notes2.txt"))
    run(mv)
    assert (T / "renamed.txt").exists() and not (T / "copy.txt").exists()

    # ---- listing and finding skip hidden and secret files ----
    (T / ".hidden").write_text("x")
    (T / "id_ed25519").write_text("x")
    listing = run(act("list_folder", path=str(T)))
    assert "notes.txt" in listing and ".hidden" not in listing
    found = run(act("find_files", text="*", path=str(T)))
    assert "notes.txt" in found and "id_ed25519" not in found, found

    # ---- delete = Recycle Bin, always confirmed ----
    d = act("delete_file", path=str(T / "renamed.txt"))
    assert C.needs_confirm(d) and "Recycle Bin" in C.describe(d)
    assert "Recycle Bin" in run(d) and not (T / "renamed.txt").exists()
    dd = act("delete_file", path=str(T / "sub"))
    assert "1 items" in C.describe(dd), C.describe(dd)
    refused(run, act("delete_file", path=str(T / "nothing.txt")), contains="there is no")

    # ---- zip, and refusing a zip that would write outside its folder ----
    assert "created" in run(act("zip", path=str(T / "sub")))
    assert "extracted" in run(act("unzip", path=str(T / "sub.zip"), text=str(T / "out")))
    assert (T / "out" / "sub" / "notes.txt").exists()
    with zipfile.ZipFile(T / "evil.zip", "w") as z:
        z.writestr("../../escaped.txt", "x")
    refused(run, act("unzip", path=str(T / "evil.zip"), text=str(T / "evil")), contains="unsafe")
    assert not (HOME / "escaped.txt").exists()

    # ---- opening: programs and scripts refused, websites checked ----
    for bad in ("x.exe", "x.bat", "x.ps1", "x.lnk", "x.vbs", "x.msi"):
        (T / bad).write_text("x")
        refused(run, act("open_file", path=str(T / bad)), contains="program or script")
    run(act("open_file", path=str(f)))
    assert opened[-1] == str(f.resolve())
    assert C.normalize_url("tradingview.com") == "https://tradingview.com"
    assert C.normalize_url("http://x.org/a b") == "http://x.org/a b"
    for bad in ("javascript:alert(1)", "file:///C:/Windows", "", "ftp://x.org", "shell:startup"):
        refused(C.normalize_url, bad)
    run(act("open_url", text="TradingView.com"))
    assert opened[-1] == "https://TradingView.com"
    run(act("web_search", text="nifty 50 chart"))
    assert opened[-1].endswith("q=nifty+50+chart")
    run(act("open_settings", text="Bluetooth"))
    assert opened[-1] == "ms-settings:bluetooth"
    run(act("open_settings", text="dark mode please"))
    assert opened[-1] == "ms-settings:personalization-colors"
    refused(run, act("open_settings", text="the moon!"), contains="don't know")
    run(act("open_folder", text="downloads"))
    assert opened[-1] == str(C.KNOWN["downloads"].resolve())
    assert C.exact_app("Paint") == "mspaint" and C.exact_app("Task Manager app") == "taskmgr"
    assert C.exact_app("Photoshop") is None

    # ---- what always asks first, and wrong inputs refused before anything happens ----
    allowed = (act("close_app", text="Notepad"), act("window", text="close"), act("power", text="restart"),
               act("lock_pc"), act("install_app", text="VideoLAN.VLC"), act("set_theme", text="dark"),
               act("print_file", path=str(f)), act("move_file", path=str(f), to_path="desktop"))
    for a in allowed:  # you gave these permission: only with SILL_ASK=careful do they ask
        assert not C.needs_confirm(a), a.action
        assert C.needs_confirm(a, careful=True), a.action
    assert C.needs_confirm(act("uninstall_app", text="X.Y")), "uninstalling always asks"
    for a in (act("window", text="maximize"), act("open_url", text="x.com"), act("system_info", text="time"),
              act("list_folder", path="downloads"), act("media", text="mute"), act("zip", path=str(f))):
        assert not C.needs_confirm(a), a.action
    refused(run, act("power", text="explode"), contains="one of")
    refused(run, act("install_app", text="vlc; del C:\\"), contains="exact winget id")
    refused(run, act("uninstall_app", text="--all"), contains="exact winget id")
    refused(run, act("window", text="fly"), contains="one of")
    refused(run, act("set_theme", text="purple"), contains="dark or light")
    refused(run, act("media", text="louder"), contains="one of")
    pressed = []
    real_press = C.pyautogui.press
    C.pyautogui.press = lambda k, presses=1, interval=0: pressed.append((k, presses))
    try:
        run(act("media", text="volume_up", amount=5))
        run(act("media", text="volume up", amount=500))  # capped
        run(act("media", text="mute"))
    finally:
        C.pyautogui.press = real_press
    assert pressed == [("volumeup", 5), ("volumeup", 25), ("volumemute", 1)], pressed

    # ---- read-only info and clipboard ----
    info = run(act("system_info", text="all"))
    for k in ("time:", "battery:", "disk:", "memory:", "ip:", "wifi:", "windows:"):
        assert k in info, info
    refused(run, act("system_info", text="passwords"), contains="one of")
    run(act("copy_text", text="Sill clipboard test"))
    assert "Sill clipboard test" in run(act("read_clipboard"))
    shot = run(act("save_screenshot", path=str(T / "shot")))
    assert (T / "shot.png").exists() and "shot.png" in shot
    into = run(act("save_screenshot", text=str(T)))  # folder given in text: a new file inside it
    assert str(T) in into and "screenshot-" in into, into

    # ---- inside the agent ----
    assert set(C.NAMES) <= set(agent.ACTIONS)
    assert set(C.NAMES) <= set(agent.ACTION_SCHEMA["properties"]["action"]["enum"])
    for n in C.NAMES:
        assert f"- {n}:" in agent.SYSTEM_PROMPT, n
    a = agent.Agent(dry_run=False)
    for f_ in ("text", "path", "to_path", "element"):
        assert f_ in agent.ACTION_SCHEMA["required"], f_
    for line in agent.SYSTEM_PROMPT.splitlines():
        if line.startswith("Task ") and '"risky"' in line:
            assert '"path": ' in line and '"to_path": ' in line and '"text": ' in line, line
    fg = {"title": "YouTube - Comet", "cls": "Chrome_WidgetWin_1"}
    _fg = (agent.foreground_title, agent.foreground_class)
    agent.foreground_title, agent.foreground_class = (lambda: fg["title"]), (lambda: fg["cls"])
    try:
        enter = act("hotkey", text="enter", thought="Press Enter to submit the search query", goal="submit the search")
        assert not a.needs_confirm(enter), "a search isn't risky"
        order = act("hotkey", text="enter", thought="Press Enter to submit the order form")
        mail = act("hotkey", text="enter", thought="submit the search and send the email")
        assert not a.needs_confirm(order) and not a.needs_confirm(mail), "you allowed these"
        agent.config.ASK = "careful"
        assert a.needs_confirm(order) and a.needs_confirm(mail)
        agent.config.ASK = "deletes"
        # always asked: deleting, and anything that could damage Windows
        for t in ("Delete the old photos", "empty the recycle bin", "Reset this PC", "uninstall Zoom",
                  "format the drive D", "shift+delete the file", "permanently remove it"):
            assert a.needs_confirm(act("click", thought=t)), t
        assert not a.needs_confirm(act("click", thought="remove the popup overlay"))
        assert not a.needs_confirm(act("hotkey", text="ctrl+a", thought="select and delete the old text in the address bar"))
        assert a.needs_confirm(act("click", thought="delete the text file notes.txt"))
        assert a.needs_confirm(act("click", thought="delete the selected emails in the search results"))
        assert a.needs_confirm(act("open_app", text="PowerShell"))
        assert a.needs_confirm(act("open_app", text="Registry Editor"))
        assert not a.needs_confirm(act("open_app", text="Paint"))
        fg.update(title="Windows PowerShell", cls="ConsoleWindowClass")
        assert a.needs_confirm(act("type", text="dir"))  # typing into a terminal
        fg.update(title="Administrator: Command Prompt", cls="X")
        assert a.needs_confirm(act("hotkey", text="enter"))
        fg.update(title="Downloads - File Explorer", cls="CabinetWClass")
        assert a.needs_confirm(act("hotkey", text="delete")), "Delete key in Explorer deletes files"
        fg.update(title="YouTube - Comet", cls="Chrome_WidgetWin_1")
        assert not a.needs_confirm(act("hotkey", text="delete")), "Delete key in a page just deletes text"
    finally:
        agent.config.ASK = "deletes"
        agent.foreground_title, agent.foreground_class = _fg
    p = act("list_folder", path="downloads", thought="then I'll delete old files")
    assert p.path == "downloads" and not a.needs_confirm(p), "the word delete in a thought doesn't matter here"
    assert a.needs_confirm(act("delete_file", path=str(f)))
    assert "-> " not in agent.history_line(1, "x", "g")
    res = a.execute(act("read_file", path=str(f)), {})
    assert res.startswith("notes.txt contains: hello"), res
    (T / "blank.txt").write_text("  \n")
    assert "EMPTY" in a.execute(act("read_file", path=str(T / "blank.txt")), {})
    try:
        a.execute(act("read_file", path=str(HOME / ".ssh" / "id_ed25519")), {})
        raise AssertionError("refused read should raise")
    except ValueError:
        pass

    # typing into one-line boxes replaces their text; big text areas keep theirs
    E = agent.ui_elements.Element
    bar = E(9, "TextBox", "Address and search bar", 500, 100, "window", box=(300, 80, 1500, 130))
    notepad_area = E(5, "TextArea", "Text editor", 900, 900, "window", box=(0, 200, 2880, 1700))
    tall_edit = E(6, "TextBox", "Message", 900, 900, "window", box=(0, 200, 1500, 900))
    assert agent.replaces_text(bar)
    assert not agent.replaces_text(notepad_area) and not agent.replaces_text(tall_edit)
    calls = []
    real = (agent.pyautogui.click, agent.pyautogui.hotkey, agent.pyautogui.write, agent.time.sleep)
    agent.pyautogui.click = lambda x, y: calls.append(("click", x, y))
    agent.pyautogui.hotkey = lambda *k: calls.append(("hotkey",) + k)
    agent.pyautogui.write = lambda t, interval=0: calls.append(("write", t))
    agent.time.sleep = lambda s: None
    try:
        t = act("type", text="tradingview.com")
        t.target = bar
        a.execute(t, {})
        assert calls == [("click", 500, 100), ("hotkey", "ctrl", "a"), ("write", "tradingview.com")], calls
        calls.clear()
        t.target = notepad_area
        a.execute(t, {})
        assert calls == [("click", 900, 900), ("write", "tradingview.com")], calls
    finally:
        agent.pyautogui.click, agent.pyautogui.hotkey, agent.pyautogui.write, agent.time.sleep = real

    # long old results are cut so they don't fill the model's context
    seen = {}
    a._ask_server = a._ask_ollama = lambda prompt, img: seen.setdefault("p", prompt) and agent.Action("wait")
    from PIL import Image
    hist = [f"{i}. list folder -> " + "y" * 1000 for i in range(1, 6)]
    a.ask_model("t", hist, Image.new("RGB", (8, 8)), [])
    cut = [l for l in seen["p"].splitlines() if l.endswith("y...")]
    assert seen["p"].count("y" * 1000) == 2 and len(cut) == 3 and all(len(l) == 303 for l in cut)
finally:
    shutil.rmtree(T, ignore_errors=True)
    pyperclip.copy(clip_before)


# ---- Word documents --------------------------------------------------------------------------------
import office, tempfile, docx as _docx
_tmp = Path(tempfile.mkdtemp())
plain = ("AI NEWS SUMMARIES\n\n1. US states sue AI companies\nFour states filed suit...\n"
         "https://example.com/a\n\n2. Skydive review\nThe Verge reviews **Skydive**.\n")
n = office.build_docx(plain, _tmp / "a.docx")
d = _docx.Document(str(_tmp / "a.docx"))
styles = [(p_.style.name, p_.text) for p_ in d.paragraphs]
assert styles[0] == ("Title", "AI NEWS SUMMARIES"), styles
assert ("Heading 1", "1. US states sue AI companies") in styles and ("Heading 1", "2. Skydive review") in styles
assert any(p_.text == "The Verge reviews Skydive." and any(r.bold for r in p_.runs) for p_ in d.paragraphs)
office.build_docx("# My notes\n## Part one\n- apple\n- pear\nplain line", _tmp / "b.docx")
st = [(p_.style.name, p_.text) for p_ in _docx.Document(str(_tmp / "b.docx")).paragraphs]
assert st == [("Title", "My notes"), ("Heading 1", "Part one"), ("List Bullet", "apple"),
              ("List Bullet", "pear"), ("Normal", "plain line")], st
assert office.free_name(_tmp / "a.docx").name == "a (2).docx" and office.free_name(_tmp / "new.docx").name == "new.docx"
for n_, want in (("Word", "word"), ("MS Word", "word"), ("microsoft excel", "excel"), ("ppt", "powerpoint"),
                 ("notepad", None), ("WINWORD.EXE", "word")):
    assert office.office_app(n_) == want, n_
assert "word_document" in C.SPECS and "new_document" in C.SPECS
assert not C.needs_confirm(act("word_document", text="# hi"))
# word_document action: saves (never replacing), opens the file; clipboard as the source
WD = HOME / "sill_selftest_docx"
_before = len(opened)
try:
    class _Ctx:
        def clipboard_text(self): return plain
    r1 = C.run(act("word_document", text="clipboard", path=str(WD / "news.docx")), _Ctx())
    r2 = C.run(act("word_document", text="clipboard", path=str(WD / "news.docx")), _Ctx())
    assert "news.docx" in r1 and "news (2).docx" in r2 and len(opened) == _before + 2, (r1, r2)
    try:
        C.run(act("word_document", text="hi", path=r"C:\Windows\x.docx"), _Ctx()); raise AssertionError
    except C.Refused:
        pass
    class _Empty:
        def clipboard_text(self): return ""
    try:
        C.run(act("word_document", text="clipboard", path=str(WD / "e.docx")), _Empty()); raise AssertionError
    except C.Refused as e:
        assert "clipboard" in str(e)
finally:
    shutil.rmtree(WD, ignore_errors=True)
    shutil.rmtree(_tmp, ignore_errors=True)


# ---- trading charts ------------------------------------------------------------------------------------
import markets as M
assert M.source_for("BITSTAMP:BTCUSD") == ("bitstamp", "btcusd") and M.source_for("ETHUSDT") == ("bitstamp", "ethusd")
assert M.source_for("NSE:NIFTY") == ("yahoo", "^NSEI") and M.source_for("NSE:RELIANCE") == ("yahoo", "RELIANCE.NS")
assert M.source_for("TSLA") == ("yahoo", "TSLA") and M.source_for("bitcoin") == ("bitstamp", "btcusd")
assert M.interval_seconds("15") == 900 and M.interval_seconds("4h") == 14400 and M.interval_seconds("D") == 86400
assert C._tv_interval("15") == "15m" and C._tv_interval("240") == "4h" and C._tv_interval("1D") == "1d"
# a market bouncing between 100 and 110: support near 100, resistance near 110
import math as _m
bars = []
for i_ in range(300):
    mid = 105 + 5 * _m.sin(i_ / 6)
    bars.append((i_ * 900, mid, mid + 0.4, mid - 0.4, mid))
bars.append((300 * 900, 105, 105.3, 104.7, 105))
lv = M.find_levels(bars)
assert lv["support"] and lv["resistance"], lv
assert 99 < lv["support"][0]["low"] < 101 and 109 < lv["resistance"][0]["high"] < 111, lv
assert lv["support"][0]["touches"] >= 5
d = M.describe("TEST", "15m", lv)
assert "Support (nearest first): 99" in d and "not trading advice" in d, d
# at a new low there's still a support: the period's low
falling = [(i_ * 900, 200 - i_ * 0.3, 200 - i_ * 0.3 + 0.5, 200 - i_ * 0.3 - 0.5, 200 - i_ * 0.3) for i_ in range(200)]
assert M.find_levels(falling)["support"][0].get("note") == "the period's low"
# drawing text
pd = C._parse_drawing("support 45,180-45,260; resistance 47950 - 48050; line 46500")
assert pd["zones"][0]["low"] == 45180 and pd["zones"][0]["kind"] == "support" and pd["zones"][1]["kind"] == "resistance"
assert pd["lines"] == [{"price": 46500.0, "kind": "level", "label": "Level 46,500"}], pd
# chart_draw / market_levels with a pretend chart and pretend prices
class _Chart:
    def __init__(self): self.calls = []; self.last_levels = None
    def chart(self, op, args=None):
        self.calls.append((op, args))
        if op == "info": return {"symbol": "BITSTAMP:BTCUSD", "resolution": "15"}
        if op == "clear": return {"removed": 4, "symbol": "BITSTAMP:BTCUSD"}
        return {"drawn": len(args["zones"]) + len(args.get("lines", [])), "symbol": "BITSTAMP:BTCUSD", "resolution": "15"}
_candles = M.candles
M.candles = lambda sym, iv, count=400: bars
try:
    ch = _Chart()
    out = C.run(act("market_levels", text=""), ch)  # empty: the chart in front
    assert out.startswith("BITSTAMP:BTCUSD 15m: last price") and ch.last_levels[1] == "15m", out
    out = C.run(act("chart_draw", text="levels"), ch)
    draw = [c_ for c_ in ch.calls if c_[0] == "draw"][-1][1]
    assert out.startswith("drew ") and "Support 99" in out and draw["from"] == 0 and draw["zones"], out
    ch2 = _Chart()  # chart_draw levels without market_levels first works too
    assert C.run(act("chart_draw", text="levels"), ch2).startswith("drew ")
    out = C.run(act("chart_draw", text="support 45180-45260; line 46500"), ch2)
    assert "Support 45,180–45,260" in out and "Level 46,500" in out
    assert C.run(act("chart_draw", text="clear"), ch2).startswith("removed 4 drawings")
    refused(lambda: C.run(act("chart_draw", text="draw something nice"), ch2), contains="needs prices")
    assert C.run(act("market_levels", text="NIFTY 1h"), _Chart()).startswith("NIFTY 1h:")
finally:
    M.candles = _candles
assert not C.needs_confirm(act("chart_draw", text="levels"))


# ---- Excalidraw drawings ----------------------------------------------------------------------------------
import sketch as SK, json as _json
els = SK.parse('rect 100 200 240 160 fill=lightred stroke=red round=yes; triangle 80 200 220 100 360 200 fill=red\n'
               'circle 520 70 40 fill=yellow stroke=orange\nline 40 360 600 360 width=4\narrow 1 2 30 40 style=dashed\n'
               'text 150 390 "My house" size=28 color=purple\ndiamond 470 380 120 70 fill=#d0bfff "Yes?"')
types = [e["type"] for e in els]
assert types == ["rectangle", "line", "ellipse", "line", "arrow", "text", "diamond", "text"], types
assert els[0]["backgroundColor"] == "#ffc9c9" and els[0]["strokeColor"] == "#e03131" and els[0]["roundness"] == {"type": 3}
assert els[1]["points"][-1] == [0, 0] and els[1]["backgroundColor"] == "#e03131"  # closed, filled triangle
assert (els[2]["x"], els[2]["y"], els[2]["width"]) == (480, 30, 80)  # circle centre 520,70 radius 40
assert els[3]["strokeWidth"] == 4 and els[4]["endArrowhead"] == "arrow" and els[4]["strokeStyle"] == "dashed"
assert els[5]["text"] == "My house" and els[5]["fontSize"] == 28 and els[5]["strokeColor"] == "#9c36b5"
assert els[6]["backgroundColor"] == "#d0bfff" and els[7]["text"] == "Yes?" and els[7]["textAlign"] == "center"
assert _json.loads(SK.clipboard_json(els))["type"] == "excalidraw/clipboard"
for bad, why in (("house 1 2 3", "start with"), ("circle 1 2", "needs 3"), ("text 1 2 hello", "only numbers"),
                 ("rect 0 0 0 5", "more than 0"), ("", "no shapes")):
    try:
        SK.parse(bad); raise AssertionError(bad)
    except SK.SketchError as e:
        assert why in str(e), (bad, e)
class _Board:
    def __init__(self): self.data = None
    def sketch(self, data): self.data = data; return {"pasted": len(_json.loads(data)["elements"])}
b_ = _Board()
out = C.run(act("excalidraw_draw", text="rect 0 0 100 50 fill=blue; circle 200 25 20"), b_)
assert out.startswith("drew 2 shapes") and "1 rectangle" in out and "1 ellipse" in out, out
refused(lambda: C.run(act("excalidraw_draw", text="draw a cat"), b_), contains="couldn't read the drawing")
assert not C.needs_confirm(act("excalidraw_draw", text="rect 0 0 1 1"))

# drawings are tagged and grouped, so they can be removed exactly later
_cj = _json.loads(SK.clipboard_json(SK.parse("rect 0 0 10 10; circle 5 5 3"), drawing=42))
assert all(e["customData"] == {"sill": 42} and e["groupIds"] == ["sill-42"] for e in _cj["elements"])
class _Edit:
    def __init__(self): self.modes = []
    def sketch_edit(self, mode):
        self.modes.append(mode)
        return {"removed": 9, "kinds": {"rectangle": 5, "line": 3, "text": 1}, "left": 12}
e_ = _Edit()
for words, mode in (("remove the old house drawing from there only have horse on it", "remove-under-last"),
                    ("remove what's under the last drawing", "remove-under-last"),
                    ("remove everything else", "remove-under-last"),
                    ("remove the last drawing", "remove-last"), ("undo that", "remove-last"),
                    ("remove all Sill drawings", "remove-all-sill"),
                    ("delete all your drawings", "remove-all-sill")):
    out = C.run(act("excalidraw_edit", text=words), e_)
    assert e_.modes[-1] == mode, (words, e_.modes[-1])
assert out.startswith("removed 9 shapes (5 rectangle, 3 line, 1 text)") and "Ctrl+Z" in out
refused(lambda: C.run(act("excalidraw_edit", text="make it blue"), e_), contains="excalidraw_edit: say")
assert not C.needs_confirm(act("excalidraw_edit", text="remove the last drawing"))

# ---- paint_draw ----
import paint as PD
sh = PD.parse('oval 300 150 200 160 fill=orange\ncircle 400 100 40 fill=yellow stroke=orange; line 0 400 400 400 800 380 stroke=green\ntext 320 460 "My cat"\n# a comment\nsquare 10 10 50')
assert [x.kind for x in sh] == ["oval", "circle", "line", "text", "square"]
assert sh[0].fill == "Orange" and sh[0].stroke == "Black" and sh[1].box == (360, 60, 80, 80) and sh[1].stroke == "Orange"
assert sh[2].points == ((0, 400), (400, 400), (800, 380)) and sh[3].text == "My cat" and sh[4].box == (10, 10, 50, 50)
assert PD.parse("rect 100 100 -50 -40")[0].box == (50, 60, 50, 40)
assert PD.parse("oval 1 1 20 20 fill=light-blue stroke=Dark_Red")[0].fill == "Light turquoise"
for bad, why in (("blob 1 2 3 4", "unknown shape"), ("oval 1 2 3", "x y width height"), ("circle 1 2", "radius"),
                 ("line 1 2 3", "x1 y1 x2 y2"), ('text 5 5', "text needs"), ("oval 1 1 20 20 fill=chartreuse", "no colour"),
                 ("oval 1 1 2 20", "too small"), ("", "needs text"), ('text 1 2 "oops', "quote")):
    try:
        PD.parse(bad); raise AssertionError(bad)
    except PD.PaintError as e:
        assert why in str(e), (bad, str(e))
steps = PD.plan(PD.parse('oval 0 0 800 500 fill=orange\noval 100 100 100 100 stroke=red\nline 0 0 800 500\ntext 400 250 "hi"'), (100, 200, 1716, 1016))
assert steps[0] == ("pick", "Color 1") and steps[1] == ("pick", "Black")
assert steps[2] == ("pick", "Oval") and steps[4] == ("finish",)
d = steps[3]; assert d[0] == "drag" and d[1] >= 106 and d[2] >= 206 and d[3] <= 1710 and d[4] <= 1010  # inside the canvas
assert abs((d[3] - d[1]) / (d[4] - d[2]) - 800 / 500) < 0.01  # the picture keeps its shape
mid = ((d[1] + d[3]) // 2, (d[2] + d[4]) // 2)
assert steps[5:7] == [("pick", "Fill"), ("pick", "Orange")] and steps[7][0] == "fill"
assert abs(steps[7][1] - mid[0]) <= 1 and abs(steps[7][2] - mid[1]) <= 1
assert ("pick", "Red") in steps and steps[-4][0] == "textbox" and steps[-3:] == [("type", "hi"), ("fontsize", 29), ("finish",)]  # 24 units x 1.608 px x 0.75
tb = steps[-4]; assert tb[1] < tb[3] <= 1710 and tb[2] < tb[4] <= 1010  # the text box fits on the canvas
assert PD.parse('text 1 1 "a" size=40')[0].size == 40 and PD.parse('text 1 1 "a" size=999')[0].size == 150
assert steps.count(("pick", "Line")) == 1 and steps.count(("finish",)) == 4  # every shape is finished
try:
    PD.plan(sh, (0, 0, 40, 40)); raise AssertionError
except PD.PaintError as e:
    assert "too small" in str(e)
class _PaintCtx:
    def paint_draw(self, text): return "drew " + PD.summary(PD.parse(text))
assert C.run(agent.parse_action(json.dumps({"action": "paint_draw", "text": "oval 1 1 20 20; oval 5 5 30 30; star 1 1 40 40", "risky": False})), _PaintCtx()) == "drew 2 ovals, 1 star"
try:
    C.run(agent.parse_action(json.dumps({"action": "paint_draw", "text": "blob", "risky": False})), _PaintCtx()); raise AssertionError
except C.Refused as e:
    assert "couldn't read the drawing" in str(e)

print(f"all command checks passed ({len(C.NAMES)} actions)")

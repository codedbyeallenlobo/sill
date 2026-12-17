"""The four ways to run Sill (API key, Claude Code, GPU server, local model) and the ⚙ menu that switches them.
Nothing is sent anywhere, no key is saved and Claude Code isn't started: python test_backends.py"""
import tempfile
from pathlib import Path

import agent
import cloud_models
import config
import takeover

agent.log.disabled = True  # keep test runs out of sill.log
agent.frontier.MODE = "off"
agent.takeover.HELPER = "off"  # never start Claude Code from a test
agent.config.ROUTINES = False  # no routines.json from tests; test_routines.py covers routines
agent.config.MOUSE_OVERRIDE_PX = 10**9
start = (config.BACKEND, config.CLOUD_MODEL, config.SERVER_URL, config.MODEL)
real_key = cloud_models.key

# ---- names ------------------------------------------------------------------------------------
for said, name in (("openai", "openai"), ("Claude", "anthropic"), ("google", "gemini"), ("cc", "claude-code"),
                   ("claude_code", "claude-code"), ("GPU", "server"), ("local", "ollama"), ("nonsense", "ollama"),
                   ("", "ollama")):
    assert config.backend_name(said) == name, said

# ---- switching while running: model, screenshot size and element count follow ----------------------
agent.set_backend("anthropic", "claude-haiku-5-5")
assert cloud_models.ON and cloud_models.PROVIDER == "anthropic" and agent.model_label() == "claude-haiku-5-5 (Claude)"
assert config.REMOTE and config.MAX_ELEMENTS == 100
agent.set_backend("claude-code")
assert not cloud_models.ON and agent.model_label() == "Claude Code (your Claude plan)"
real_exe = takeover.claude_exe
takeover.claude_exe = lambda: None
assert "isn't installed" in agent.check_ollama()
takeover.claude_exe = lambda: r"C:\fake\claude.exe"
assert agent.check_ollama() is None
agent.set_backend("server", server_url="http://127.0.0.1:9999")
assert config.SERVER_URL == "http://127.0.0.1:9999" and "on http://127.0.0.1:9999" in agent.model_label()
agent.set_backend("ollama", ollama_model="qwen3-vl:4b")
assert not config.REMOTE and config.MAX_ELEMENTS == 45 and agent.model_label() == "qwen3-vl:4b on this PC"

# ---- the choice is kept in settings.json, with no key in it ---------------------------------------
tmp = Path(tempfile.mkdtemp())
config.SETTINGS_FILE = tmp / "settings.json"
config._picked.clear()
config.save_choice(backend="gemini", cloud_model="", server_url="http://127.0.0.1:8080", ollama_model="gemma4:latest",
                   api_key="must-not-be-saved")
saved = config.SETTINGS_FILE.read_text(encoding="utf-8")
assert '"backend": "gemini"' in saved and "must-not-be-saved" not in saved and "api_key" not in saved
config._picked.clear()
config._picked.update({"backend": "claude-code"})
assert config._get("backend", "SILL_BACKEND_NOT_SET", "ollama") == "claude-code"  # the ⚙ choice wins

# ---- Claude Code mode: every task goes to Claude Code; instant commands still don't need it --------------
agent.set_backend("claude-code")
agent.config.INSTANT = True
calls = []
real_take_over = takeover.take_over
takeover.take_over = lambda ag, task, history, why: calls.append((task, why)) or "Claude Code drew the cat"


class NoModel(agent.Agent):
    def __init__(self):
        super().__init__(agent.Hooks())
        self.hooks.status = lambda m: None
        self.remember = lambda *x: None
        self.did = []
    def ask_model(self, *a, **k):
        raise AssertionError("with Claude Code picked, Sill's own model isn't asked")
    def execute(self, act, mon):
        self.did.append(act.describe())


n = NoModel()
assert n.run("open paint and draw a cat") == "Claude Code drew the cat"
assert calls == [("open paint and draw a cat", takeover.DIRECT)]
assert n.run("next tab") == "Done: press ctrl+tab (instant, no model)" and len(calls) == 1
takeover.take_over = real_take_over

# its prompt: a direct task (not a rescue), with the earlier tasks for follow-ups
n = NoModel()
n.memory_text = lambda: "Earlier tasks this session: 1. opened Notepad\n\n"
direct = takeover.Takeover(n, "now type hello in it", [], takeover.DIRECT).build_prompt()
assert direct.startswith(takeover.DIRECT_INTRO) and "Why Sill handed it over" not in direct
assert "Earlier tasks this session: 1. opened Notepad" in direct and "The task: now type hello in it" in direct
assert "python ctl.py look" in direct and "never delete files" in direct  # same tools and the user's rules
stuck = takeover.Takeover(n, "draw a cat", ["1. clicked Brushes"], "2 steps failed").build_prompt()
assert stuck.startswith(takeover.STUCK_INTRO) and "Why Sill handed it over: 2 steps failed" in stuck
assert "1. clicked Brushes" in stuck and "Earlier tasks" not in stuck

# ---- the ⚙ menu ------------------------------------------------------------------------------------
import tkinter as tk
import picker

saved_keys, statuses = [], []
real_save_key, real_save_choice = cloud_models.save_key, config.save_choice
cloud_models.save_key = lambda provider, value: saved_keys.append((provider, value))  # never touch the registry
choices = []
config.save_choice = lambda **c: choices.append(c)


class App:
    running = False
    def __init__(self):
        self.root = tk.Tk()
        self.root.withdraw()
    def set_status(self, m): statuses.append(m)
    def call(self, fn, *a, wait=True): fn(*a)
    def show_ready(self, problem=None): statuses.append(problem or "ready")


app = App()
agent.set_backend("ollama")
p = picker.Picker(app)
p.win.withdraw()
assert p.mode.get() == "ollama"

# cloud with no key: refused with a note, nothing changes
cloud_models.key = lambda provider=None: ""
p.mode.set("cloud")
p.provider.set("OpenAI")
p.save()
assert "Paste an API key" in p.note.cget("text") and config.BACKEND == "ollama" and not choices

# a key typed in: saved for the user (not in settings.json), the field emptied, switched right away
p.key.set("  sk-test-abc  ")
p.cloud_model.set("gpt-test")
p.save()
assert saved_keys == [("openai", "sk-test-abc")]
assert config.BACKEND == "openai" and config.CLOUD_MODEL == "gpt-test" and cloud_models.ON
assert choices[-1]["backend"] == "openai" and "sk-test" not in str(choices[-1])

# Claude Code, GPU server and local model
for mode, backend in (("claude-code", "claude-code"), ("server", "server"), ("ollama", "ollama")):
    p = picker.Picker(app)
    p.win.withdraw()
    p.mode.set(mode)
    p.save()
    assert config.BACKEND == backend and choices[-1]["backend"] == backend, mode
takeover.claude_exe = lambda: None
p = picker.Picker(app)
p.win.withdraw()
p.mode.set("claude-code")
p.save()
assert "isn't installed" in p.note.cget("text") and config.BACKEND == "ollama"
p.win.destroy()
app.root.destroy()

# ---- put everything back ----------------------------------------------------------------------------
cloud_models.save_key, config.save_choice, takeover.claude_exe = real_save_key, real_save_choice, real_exe
cloud_models.key = real_key
agent.set_backend(start[0], start[1], start[2], start[3])
print("all backend and settings menu checks passed")

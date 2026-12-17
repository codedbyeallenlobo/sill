"""Settings for Sill. Change these here, with environment variables, or (how Sill runs tasks) in the bar's ⚙ menu."""
import json
import os
from pathlib import Path

# What you picked in the bar's ⚙ menu: how Sill runs tasks. It wins over the environment variables below.
SETTINGS_FILE = Path(__file__).resolve().with_name("settings.json")
try:
    _picked = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
    if not isinstance(_picked, dict):
        _picked = {}
except (OSError, ValueError):
    _picked = {}


def _get(name: str, env: str, default: str) -> str:
    return str(_picked.get(name) or os.environ.get(env) or default)


# Local Ollama vision model. gemma4 was the fastest and most accurate in our tests
# (about 35 s to read a screenshot on CPU, against 99 s for qwen3-vl:4b-instruct).
MODEL = _get("ollama_model", "SILL_MODEL", "gemma4:latest")
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://localhost:11434")

# Where the model runs:
#   "ollama" = Ollama on this PC (private, slow on a CPU)
#   "server" = a llama.cpp server, e.g. Qwen4 on a cloud GPU reached through an SSH tunnel.
#              Screenshots and the on-screen element list are sent to that server.
#   "openai", "anthropic" (or "claude"), "gemini", "openrouter" = a cloud model with your API key
#              (see cloud_models.py). Screenshots, the element list and the task go to that provider.
#   "claude-code" = Claude Code (the claude command, signed in with your Claude plan) does each whole
#              task through Sill's actions (see takeover.py). No API key; it uses your plan's usage.
BACKENDS = ("openai", "anthropic", "gemini", "openrouter", "claude-code", "server", "ollama")
ALIASES = {"claude": "anthropic", "google": "gemini", "claudecode": "claude-code", "claude_code": "claude-code",
           "cc": "claude-code", "gpu": "server", "llama.cpp": "server", "local": "ollama"}


def backend_name(name: str) -> str:
    n = (name or "").strip().lower()
    n = ALIASES.get(n, n)
    return n if n in BACKENDS else "ollama"


BACKEND = backend_name(_get("backend", "SILL_BACKEND", "ollama"))
CLOUD_MODEL = _get("cloud_model", "SILL_CLOUD_MODEL", "").strip()  # empty = a good default for that provider
REMOTE = BACKEND != "ollama"  # a big model somewhere else: sharper screenshots and a longer element list
SERVER_URL = _get("server_url", "SILL_SERVER_URL", "http://127.0.0.1:8080")
SERVER_MODEL = os.environ.get("SILL_SERVER_MODEL", "qwen4")  # llama-server mostly ignores this
SERVER_API_KEY = os.environ.get("SILL_SERVER_API_KEY", "")   # only if the server uses --api-key

# How long to wait for one model reply (seconds). CPU-only PCs can be slow.
MODEL_TIMEOUT = int(os.environ.get("SILL_TIMEOUT", "300"))

# Stop after this many actions in one task.
MAX_STEPS = int(os.environ.get("SILL_MAX_STEPS", "25"))

# Screenshots are shrunk to this width before going to the model (smaller = faster). The cloud
# GPU gets a sharper one: at 1024 px, Paint's thin outlines on a 2880 px screen all but vanish.
IMAGE_MAX_WIDTH = int(os.environ.get("SILL_IMAGE_WIDTH", "1600" if REMOTE else "1024"))

# Instant commands ("scroll down", "next tab", "open notepad", "volume up"...) run at once with no model call.
INSTANT = os.environ.get("SILL_INSTANT", "1") != "0"

# Saved routines (routines.py): the steps of tasks that worked, repeated for the same task and given as a
# plan for similar ones.
ROUTINES = os.environ.get("SILL_ROUTINES", "1") != "0"

# Shortcut that shows or hides the command bar (pynput format).
HOTKEY = os.environ.get("SILL_HOTKEY", "<ctrl>+<alt>+<space>")

# When Sill asks you first:
#   "deletes" (default): only before deleting files (or replacing a file's content) and before
#                        anything that could damage Windows (terminals, registry, disks, reset, uninstall)
#   "careful": also before sending, buying, posting, closing apps, moving files, power, installs...
#   "all":     before every action
ASK = os.environ.get("SILL_ASK", "deletes").strip().lower()
if os.environ.get("SILL_CONFIRM_ALL", "0") == "1":  # older setting, same as SILL_ASK=all
    ASK = "all"
CONFIRM_ALL = ASK == "all"

# The Sill browser extension (extension/): exact links, buttons and boxes in the tab in front.
BROWSER_EXTENSION = os.environ.get("SILL_BROWSER", "1") != "0"
BROWSER_PORT = int(os.environ.get("SILL_BROWSER_PORT", "8766"))

# If you move the mouse further than this (pixels) while a task runs, Sill pauses (or stops).
MOUSE_OVERRIDE_PX = 40
# "pause": wait until you leave the mouse and keyboard alone, then look at the screen again and carry on.
# "stop": end the task.
ON_MOUSE = os.environ.get("SILL_ON_MOUSE", "pause")
RESUME_AFTER_IDLE = float(os.environ.get("SILL_RESUME_AFTER", "4"))  # seconds without input
PAUSE_MAX = 600  # give up if you keep using the PC this long

# Print how long each part of a model call took.
DEBUG_TIMING = os.environ.get("SILL_DEBUG", "0") == "1"

# Give the model a numbered list of on-screen buttons and boxes from Windows, so it can
# click by number (exact) instead of guessing x/y from the screenshot.
USE_ELEMENTS = os.environ.get("SILL_ELEMENTS", "1") == "1"
# Most elements listed from the front window. The cloud GPU reads a long list in seconds, so it
# gets room for apps with big toolbars (Paint's colours come after ~60 tools); a PC keeps it short.
MAX_ELEMENTS = int(os.environ.get("SILL_MAX_ELEMENTS", "100" if REMOTE else "45"))

# Voice input (push to talk). Whisper model size: tiny, base, small (bigger = more accurate, slower).
VOICE = os.environ.get("SILL_VOICE", "1") == "1"
VOICE_MODEL = os.environ.get("SILL_VOICE_MODEL", "base")
VOICE_LANGUAGE = os.environ.get("SILL_VOICE_LANGUAGE", "en")  # empty = detect the language
VOICE_HINT = os.environ.get("SILL_VOICE_HINT", "")  # extra words/names it should recognise
VOICE_HOTKEY = os.environ.get("SILL_VOICE_HOTKEY", "<ctrl>+<alt>+v")
VOICE_MAX_SECONDS = 20       # recording stops by itself after this
VOICE_AUTORUN_SECONDS = 2.5  # after you speak, the task runs this long later unless you edit it

# Let models that can "think" (qwen4, gemma4) reason before answering. On with the cloud server: Qwen's
# own advice is that low reasoning effort causes more failures and retries in multi-step tasks. Off with
# Ollama on this PC, where thinking makes every step much slower.
THINK = os.environ.get("SILL_THINK", "1" if BACKEND == "server" else "0") == "1"


def apply(backend: str, cloud_model: str = "", server_url: str = "", ollama_model: str = ""):
    """Switch how Sill runs tasks while it's running (the ⚙ menu). Settings you fixed with environment
    variables (SILL_IMAGE_WIDTH, SILL_MAX_ELEMENTS, SILL_THINK) stay as you set them."""
    global BACKEND, CLOUD_MODEL, REMOTE, SERVER_URL, MODEL, IMAGE_MAX_WIDTH, MAX_ELEMENTS, THINK
    BACKEND = backend_name(backend)
    CLOUD_MODEL = cloud_model.strip()
    SERVER_URL = server_url.strip() or SERVER_URL
    MODEL = ollama_model.strip() or MODEL
    REMOTE = BACKEND != "ollama"
    if "SILL_IMAGE_WIDTH" not in os.environ:
        IMAGE_MAX_WIDTH = 1600 if REMOTE else 1024
    if "SILL_MAX_ELEMENTS" not in os.environ:
        MAX_ELEMENTS = 100 if REMOTE else 45
    if "SILL_THINK" not in os.environ:
        THINK = BACKEND == "server"


def save_choice(**choice):
    """Remember the ⚙ menu's choice in settings.json (in this folder, not shared on GitHub). No keys in it."""
    _picked.update({k: v for k, v in choice.items() if k in ("backend", "cloud_model", "server_url", "ollama_model")})
    tmp = SETTINGS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(_picked, indent=2), encoding="utf-8")
    os.replace(tmp, SETTINGS_FILE)

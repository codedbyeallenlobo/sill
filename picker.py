"""The bar's ⚙ menu: pick how Sill runs tasks, and switch right away (no restart).

  - a cloud model with your API key (OpenAI, Claude, Gemini, OpenRouter)
  - Claude Code, with your Claude plan (no key)
  - your own GPU server (llama.cpp, e.g. Qwen4 on Vultr, through the SSH tunnel)
  - a local model on this PC (Ollama)

The choice is kept in settings.json in this folder. An API key typed here is saved for your Windows user
(like setx) and is never shown again, logged or put in settings.json.
"""
from __future__ import annotations

import json
import os
import threading
import tkinter as tk
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests

import cloud_models
import config
import takeover

BG, FG, DIM, ACCENT, FIELD = "#1e1f24", "#f2f2f2", "#9a9ca5", "#ff4d4d", "#2b2d34"
PROVIDER_NAMES = {"OpenAI": "openai", "Claude": "anthropic", "Gemini": "gemini", "OpenRouter": "openrouter"}
MODES = (
    ("cloud", "A cloud model with your API key",
     "Fast, no GPU needed. Each step's screenshot goes to the provider, which charges your key per step."),
    ("claude-code", "Claude Code, with your Claude plan",
     "No API key: uses your Claude subscription. Very capable but slower; it also leaves lessons for the other models."),
    ("server", "My GPU server (llama.cpp, e.g. Qwen4)",
     "Your own model on a rented GPU. Start the tunnel first: cloud\\connect.ps1."),
    ("ollama", "A local model on this PC (Ollama)",
     "Private: nothing leaves this PC. Slow without a graphics card."),
)


# What each installed Ollama model can do, kept between runs: asking Ollama takes about 2 s a model.
CAPS_FILE = Path(__file__).resolve().with_name("ollama_models.json")


def ollama_installed() -> list[dict] | None:
    """Every model in Ollama ([{"name", "digest"}]), or None when Ollama isn't running."""
    try:
        r = requests.get(f"{config.OLLAMA_URL}/api/tags", timeout=3)
        r.raise_for_status()
    except requests.RequestException:
        return None
    return sorted(({"name": m["name"], "digest": m.get("digest", "")} for m in r.json().get("models", [])),
                  key=lambda m: m["name"].lower())


def _load_caps() -> dict:
    try:
        data = json.loads(CAPS_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def ollama_capabilities(models: list[dict]) -> dict[str, list[str]]:
    """{name: ["completion", "vision", ...]} for these models: remembered ones at once, the rest asked from
    Ollama several at a time. A model that was re-downloaded (new digest) is asked again."""
    cache = _load_caps()
    known = {m["name"]: cache[m["digest"]] for m in models if m["digest"] and m["digest"] in cache}
    missing = [m for m in models if m["name"] not in known]

    def ask(m):
        try:
            r = requests.post(f"{config.OLLAMA_URL}/api/show", json={"model": m["name"]}, timeout=60)
            return m, r.json().get("capabilities", []) if r.ok else None
        except (requests.RequestException, ValueError):
            return m, None
    if missing:
        with ThreadPoolExecutor(6) as pool:
            for m, caps in pool.map(ask, missing):
                if caps is not None:
                    known[m["name"]] = caps
                    if m["digest"]:
                        cache[m["digest"]] = caps
        try:
            tmp = CAPS_FILE.with_suffix(".tmp")
            tmp.write_text(json.dumps(cache, indent=1), encoding="utf-8")
            os.replace(tmp, CAPS_FILE)
        except OSError:
            pass
    return known


def model_note(caps: list[str] | None, checked: bool = False) -> str:
    if caps is None:
        return "couldn't check: may not work" if checked else "checking..."
    if "vision" in caps:
        return "sees the screen ✓"
    if "completion" not in caps:
        return "not a chat model"
    return "text only: can't see the screen"


def current_mode() -> str:
    return "cloud" if config.BACKEND in cloud_models.PROVIDERS else config.BACKEND


class Picker:
    background = True  # look for Ollama models on another thread (tests turn this off)

    def __init__(self, app):
        self.app = app
        w = self.win = tk.Toplevel(app.root)
        w.title("Sill: how to run tasks")
        w.configure(bg=BG)
        w.attributes("-topmost", True)
        w.resizable(False, False)
        font, small = ("Segoe UI", 11), ("Segoe UI", 9)
        wrap = int(620 * w.winfo_fpixels("1i") / 96)  # 1240 px on a 200% display

        tk.Label(w, text="How should Sill do your tasks?", fg=FG, bg=BG, font=("Segoe UI", 13, "bold")) \
            .grid(row=0, column=0, columnspan=3, sticky="w", padx=16, pady=(14, 6))
        self.mode = tk.StringVar(value=current_mode())
        provider = next((n for n, p in PROVIDER_NAMES.items() if p == config.BACKEND), "Claude")
        self.provider = tk.StringVar(value=provider)
        self.key = tk.StringVar()
        self.cloud_model = tk.StringVar(value=config.CLOUD_MODEL)
        self.server_url = tk.StringVar(value=config.SERVER_URL)
        self.ollama_model = tk.StringVar(value=config.MODEL)

        row = 1
        for mode, title, note in MODES:
            tk.Radiobutton(w, text=title, value=mode, variable=self.mode, fg=FG, bg=BG, selectcolor=FIELD,
                           activebackground=BG, activeforeground=FG, font=font, anchor="w",
                           command=self._refresh).grid(row=row, column=0, columnspan=3, sticky="w", padx=12,
                                                       pady=(8, 0))
            tk.Label(w, text=note, fg=DIM, bg=BG, font=small, wraplength=wrap, justify="left") \
                .grid(row=row + 1, column=0, columnspan=3, sticky="w", padx=40)
            row += 2
            if mode == "cloud":
                row = self._cloud_fields(row, font, small)
            elif mode == "claude-code":
                ok = takeover.claude_exe() is not None
                tk.Label(w, text="Installed and ready." if ok else "Not installed: see claude.com/claude-code",
                         fg=FG if ok else ACCENT, bg=BG, font=small).grid(row=row, column=0, columnspan=3,
                                                                          sticky="w", padx=40)
                row += 1
            elif mode == "server":
                self._field(row, "Server address", self.server_url, font)
                row += 1
            else:
                row = self._ollama_fields(row, font, small)

        self.note = tk.Label(w, text="", fg=ACCENT, bg=BG, font=small, wraplength=wrap, justify="left")
        self.note.grid(row=row, column=0, columnspan=3, sticky="w", padx=16, pady=(10, 0))
        buttons = tk.Frame(w, bg=BG)
        buttons.grid(row=row + 1, column=0, columnspan=3, sticky="e", padx=16, pady=14)
        for text, cmd, colour in (("Cancel", w.destroy, FIELD), ("Use this", self.save, ACCENT)):
            tk.Button(buttons, text=text, command=cmd, fg=FG, bg=colour, activebackground=colour,
                      activeforeground=FG, relief="flat", font=font, padx=14, pady=2).pack(side="left", padx=(8, 0))
        w.bind("<Escape>", lambda e: w.destroy())
        self._refresh()
        w.update_idletasks()
        x = app.root.winfo_x() + max(0, (app.root.winfo_width() - w.winfo_reqwidth()) // 2)
        w.geometry(f"+{x}+{app.root.winfo_y() + app.root.winfo_height() + 8}")
        w.focus_force()

    def _field(self, row, label, var, font, show=None):
        tk.Label(self.win, text=label, fg=DIM, bg=BG, font=font).grid(row=row, column=0, sticky="w", padx=(40, 8),
                                                                     pady=2)
        e = tk.Entry(self.win, textvariable=var, fg=FG, bg=FIELD, insertbackground=FG, relief="flat", font=font,
                     width=34, show=show or "")
        e.grid(row=row, column=1, sticky="w", pady=2)
        return e

    def _cloud_fields(self, row, font, small):
        tk.Label(self.win, text="Provider", fg=DIM, bg=BG, font=font).grid(row=row, column=0, sticky="w",
                                                                          padx=(40, 8), pady=2)
        menu = tk.OptionMenu(self.win, self.provider, *PROVIDER_NAMES, command=lambda _: self._refresh())
        menu.configure(fg=FG, bg=FIELD, activebackground=FIELD, activeforeground=FG, relief="flat",
                       highlightthickness=0, font=font)
        menu["menu"].configure(fg=FG, bg=FIELD, font=font)
        menu.grid(row=row, column=1, sticky="w", pady=2)
        self._field(row + 1, "API key", self.key, font, show="•")
        self.key_state = tk.Label(self.win, text="", fg=DIM, bg=BG, font=small)
        self.key_state.grid(row=row + 1, column=2, sticky="w", padx=(8, 16))
        self._field(row + 2, "Model (optional)", self.cloud_model, font)
        self.model_hint = tk.Label(self.win, text="", fg=DIM, bg=BG, font=small)
        self.model_hint.grid(row=row + 2, column=2, sticky="w", padx=(8, 16))
        return row + 3

    def _ollama_fields(self, row, font, small):
        tk.Label(self.win, text="Ollama model", fg=DIM, bg=BG, font=font).grid(row=row, column=0, sticky="w",
                                                                              padx=(40, 8), pady=2)
        self.caps: dict[str, list[str]] = {}
        self.models: list[dict] = []
        self.model_menu = tk.Menubutton(self.win, textvariable=self.ollama_model, fg=FG, bg=FIELD,
                                        activebackground=FIELD, activeforeground=FG, relief="flat", font=font,
                                        anchor="w", width=34, indicatoron=True)
        self.menu = tk.Menu(self.model_menu, tearoff=False, fg=FG, bg=FIELD, font=font,
                            activebackground=ACCENT, activeforeground=FG)
        self.model_menu["menu"] = self.menu
        self.model_menu.grid(row=row, column=1, sticky="w", pady=2)
        self.model_state = tk.Label(self.win, text="looking for your models...", fg=DIM, bg=BG, font=small)
        self.model_state.grid(row=row, column=2, sticky="w", padx=(8, 16))
        self.ollama_model.trace_add("write", lambda *a: self._show_model_state())
        if self.background:
            threading.Thread(target=self._find_models, daemon=True).start()
        else:  # tests: no thread
            self._find_models()
        return row + 1

    def _find_models(self):
        """In the background: every installed model at once, then what each can do."""
        models = ollama_installed()
        self.app.call(self._fill_models, models, None, wait=False)
        if models:
            self.app.call(self._fill_models, models, ollama_capabilities(models), wait=False)

    def _fill_models(self, models, caps):
        try:
            if not self.win.winfo_exists():
                return
        except tk.TclError:
            return
        menu = self.menu
        menu.delete(0, "end")
        if models is None:
            self.model_state.configure(text="Ollama isn't running: start it to see your models")
            return
        if not models:
            self.model_state.configure(text="no models yet: run ollama pull gemma4")
            return
        self.models, self.caps = models, caps or {}
        seeing = lambda m: 0 if "vision" in self.caps.get(m["name"], []) else 1 if m["name"] in self.caps else 2
        for m in sorted(models, key=lambda m: (seeing(m) if caps else 0, m["name"].lower())):
            note = model_note(self.caps.get(m["name"]), checked=True) if caps else ""
            menu.add_command(label=f'{m["name"]}   {note}'.rstrip(),
                             command=lambda n=m["name"]: self.ollama_model.set(n))
        self._show_model_state()

    def _show_model_state(self):
        name = self.ollama_model.get()
        if not self.models:
            return
        if name not in {m["name"] for m in self.models}:
            text = "not installed"
        elif not self.caps:
            text = f"{len(self.models)} models: checking which can see the screen..."
        else:
            text = model_note(self.caps.get(name), checked=True)
        self.model_state.configure(text=text)

    def _refresh(self):
        p = PROVIDER_NAMES[self.provider.get()]
        self.key_state.configure(text="saved ✓" if cloud_models.key(p) else f"get one: {cloud_models.KEY_PAGES[p]}")
        default = cloud_models.DEFAULTS.get(p) or ("newest Flash" if p == "gemini" else "newest GPT")
        self.model_hint.configure(text=f"empty = {default}")

    def choice(self) -> dict:
        mode = self.mode.get()
        backend = PROVIDER_NAMES[self.provider.get()] if mode == "cloud" else mode
        return {"backend": backend, "cloud_model": self.cloud_model.get().strip() if mode == "cloud" else "",
                "server_url": self.server_url.get().strip(), "ollama_model": self.ollama_model.get().strip()}

    def save(self):
        c = self.choice()
        typed = self.key.get().strip()
        if c["backend"] in cloud_models.PROVIDERS:
            if typed:
                cloud_models.save_key(c["backend"], typed)
                self.key.set("")
            elif not cloud_models.key(c["backend"]):
                self.note.configure(text="Paste an API key first (or pick another option).")
                return
        if c["backend"] == "ollama" and self.caps.get(c["ollama_model"]) is not None \
                and "vision" not in self.caps[c["ollama_model"]]:
            model = c["ollama_model"]
            self.note.configure(text=f"{model} can't see images, and Sill sends a screenshot every step. "
                                     "Pick one marked \"sees the screen\".")
            return
        if c["backend"] == "claude-code" and takeover.claude_exe() is None:
            self.note.configure(text=takeover.check_installed())
            return
        apply_choice(c)
        self.win.destroy()
        self.app.set_status("Checking the new choice...")
        import agent
        # the check can take a few seconds (a GPU server is asked if it answers): not on the window's thread
        threading.Thread(target=lambda: self.app.call(self.app.show_ready, agent.check_ollama(), wait=False),
                         daemon=True).start()


def apply_choice(c: dict):
    """Use it now and keep it for next time."""
    import agent
    agent.set_backend(c["backend"], c.get("cloud_model", ""), c.get("server_url", ""), c.get("ollama_model", ""))
    config.save_choice(**c)

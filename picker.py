"""The bar's ⚙ menu: pick how Sill runs tasks, and switch right away (no restart).

  - a cloud model with your API key (OpenAI, Claude, Gemini, OpenRouter)
  - Claude Code, with your Claude plan (no key)
  - your own GPU server (llama.cpp, e.g. Qwen4 on Vultr, through the SSH tunnel)
  - a local model on this PC (Ollama)

The choice is kept in settings.json in this folder. An API key typed here is saved for your Windows user
(like setx) and is never shown again, logged or put in settings.json.
"""
from __future__ import annotations

import threading
import tkinter as tk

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


def current_mode() -> str:
    return "cloud" if config.BACKEND in cloud_models.PROVIDERS else config.BACKEND


class Picker:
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
                self._field(row, "Ollama model", self.ollama_model, font)
                row += 1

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

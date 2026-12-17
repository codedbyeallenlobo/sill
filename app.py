"""Sill: a floating command bar that lets a local AI model operate your Windows PC.

    python app.py

Ctrl+Alt+Space  show or hide the bar
Ctrl+Alt+V      start / stop talking (or click the 🎤); the task runs 2.5 s later unless you edit it
Enter           run the task you typed
Esc Esc         (pressed twice quickly) stop a running task
Moving the mouse while it works also stops it.
"""
import ctypes

try:  # use real pixels so screenshots, clicks and windows line up on scaled displays
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    pass

import queue
import threading
import time
import tkinter as tk
from tkinter import messagebox, simpledialog

import pyautogui
import requests
from pynput import keyboard

import config
import frontier
import takeover
import voice
from agent import Agent, Hooks, StopRequested, check_ollama, model_label
import instant
import picker

BG, FG, DIM, ACCENT = "#1e1f24", "#f2f2f2", "#9a9ca5", "#ff4d4d"
PLACEHOLDER = "What should I do? (e.g. open Notepad and type hello)"


class UiHooks(Hooks):
    """Runs every UI call on the Tk thread and waits for the result."""

    def __init__(self, app: "App"):
        self.app = app

    def status(self, msg):
        self.app.call(self.app.set_status, msg, wait=False)

    def hide(self):
        self.app.call(self.app.hide_for_action)

    def show(self):
        self.app.call(self.app.show_after_action)

    def mark(self, px, py):
        self.app.call(self.app.show_marker, px, py)
        time.sleep(0.45)
        self.app.call(self.app.clear_marker)

    def confirm(self, desc):
        return bool(self.app.call(self.app.ask_yes_no, desc))

    def ask(self, question):
        return self.app.call(self.app.ask_text, question)


class App:
    def __init__(self):
        self.root = tk.Tk()
        self.q: queue.Queue = queue.Queue()
        self.agent = Agent(UiHooks(self))
        self.running = False
        self.visible = True
        self.marker = None
        self._last_esc = 0.0
        self.recorder = voice.Recorder()
        self.voice_ready = False
        self._autorun_id = None
        self._autostop_id = None
        self.past_tasks: list[str] = []  # this session's tasks, for ↻ and Up/Down
        self._recall_at = None
        self._build()
        self.root.after(30, self._pump)
        if config.VOICE:
            threading.Thread(target=self._preload_voice, daemon=True).start()

    # ---- window --------------------------------------------------------
    def _build(self):
        r = self.root
        r.title("Sill")
        r.overrideredirect(True)
        r.attributes("-topmost", True)
        r.configure(bg=BG)

        scale = r.winfo_fpixels("1i") / 96  # 2.0 on a 200% display
        w = int(680 * scale)
        self._width = w

        top = tk.Frame(r, bg=BG)
        top.pack(fill="x", padx=14, pady=(12, 4))
        tk.Label(top, text="◉", fg=ACCENT, bg=BG, font=("Segoe UI", 14)).pack(side="left")
        self.entry = tk.Entry(top, bg=BG, fg=FG, insertbackground=FG, relief="flat",
                              font=("Segoe UI", 14))
        self.entry.pack(side="left", fill="x", expand=True, padx=(8, 0))
        close = tk.Label(top, text="✕", fg=DIM, bg=BG, font=("Segoe UI", 12), cursor="hand2")
        close.pack(side="right")
        close.bind("<Button-1>", lambda e: self.quit())
        # ⚙ picks how tasks run: API key, Claude Code, GPU server or a local model
        self.gear = tk.Label(top, text="⚙", fg=DIM, bg=BG, font=("Segoe UI Symbol", 13), cursor="hand2")
        self.gear.pack(side="right", padx=(0, 10))
        self.gear.bind("<Button-1>", lambda e: self.open_settings())
        self.gear.bind("<Enter>", lambda e: self.gear.configure(fg=FG))
        self.gear.bind("<Leave>", lambda e: self.gear.configure(fg=DIM))
        self.mic = tk.Label(top, text="🎤", fg=DIM, bg=BG, font=("Segoe UI Emoji", 13), cursor="hand2")
        if config.VOICE:
            self.mic.pack(side="right", padx=(0, 10))
            self.mic.bind("<Button-1>", lambda e: self.toggle_voice())
        # ↻ runs the last task again (shown once a task has run)
        self.again = tk.Label(top, text="↻", fg=DIM, bg=BG, font=("Segoe UI Symbol", 14), cursor="hand2")
        self.again.bind("<Button-1>", lambda e: self.resend())
        self.again.bind("<Enter>", lambda e: self.again.configure(fg=FG))
        self.again.bind("<Leave>", lambda e: self.again.configure(fg=DIM))

        self.status = tk.Label(r, text="", fg=DIM, bg=BG, anchor="w",
                               font=("Segoe UI", 10), wraplength=w - int(40 * scale), justify="left")
        self.status.pack(fill="x", padx=16, pady=(0, 10))

        self._set_placeholder()
        self.entry.bind("<Key>", self._on_entry_input)  # hint stays until you type
        self.entry.bind("<Button-1>", self._on_entry_input)
        self.entry.bind("<Return>", lambda e: self.submit())
        self.entry.bind("<Escape>", lambda e: self.toggle())
        self.entry.bind("<Up>", lambda e: self._recall(-1))  # earlier tasks, like a terminal
        self.entry.bind("<Down>", lambda e: self._recall(1))
        # drag the bar by its background
        for widget in (r, top, self.status):
            widget.bind("<ButtonPress-1>", self._drag_start)
            widget.bind("<B1-Motion>", self._drag_move)

        problem = check_ollama()
        self.show_ready(problem)
        if not problem:
            r.after(6000, self._note_browser)  # the extension connects a few seconds after we start
        r.update_idletasks()
        x = (r.winfo_screenwidth() - w) // 2
        y = int(r.winfo_screenheight() * 0.12)
        r.geometry(f"{w}x{r.winfo_reqheight()}+{x}+{y}")
        self.focus_entry()

    def _fit_height(self):
        """Grow or shrink the bar so the status text always fits."""
        self.root.update_idletasks()
        self.root.geometry(f"{self._width}x{self.root.winfo_reqheight()}"
                           f"+{self.root.winfo_x()}+{self.root.winfo_y()}")

    def _set_placeholder(self):
        self.entry.delete(0, "end")
        self.entry.insert(0, PLACEHOLDER)
        self.entry.configure(fg=DIM)

    def _clear_placeholder(self, _=None):
        if self.entry.get() == PLACEHOLDER:
            self.entry.delete(0, "end")
            self.entry.configure(fg=FG)

    def _on_entry_input(self, e=None):
        if self._autorun_id is not None and getattr(e, "keysym", "") != "Return":
            self._cancel_autorun()
        self._clear_placeholder()

    # ---- voice ---------------------------------------------------------
    def _preload_voice(self):
        """Load the speech model in the background so the first use isn't slow."""
        try:
            voice.load_model()
            self.voice_ready = True
        except Exception as e:
            self.call(self.set_status, f"Voice is unavailable: couldn't load the speech model ({e}).",
                      wait=False)

    def toggle_voice(self):
        if self.running or not config.VOICE:
            return
        if not self.visible:
            self.toggle()
        if self.recorder.recording:
            self._stop_listening()
            return
        self._cancel_autorun(quiet=True)
        try:
            self.recorder.start()
        except Exception as e:
            self.set_status(f"Couldn't open the microphone: {e}")
            return
        self.mic.configure(fg=ACCENT)
        self.set_status("Listening... click 🎤 or press Ctrl+Alt+V again when you're done.")
        self._autostop_id = self.root.after(config.VOICE_MAX_SECONDS * 1000, self._stop_listening)

    def _stop_listening(self):
        if self._autostop_id is not None:
            self.root.after_cancel(self._autostop_id)
            self._autostop_id = None
        if not self.recorder.recording:
            return
        audio = self.recorder.stop()
        self.mic.configure(fg=DIM)
        if voice.is_blocked(audio):
            self.set_status("The microphone gave no sound at all. Check it isn't muted, and that Windows allows "
                            "desktop apps to use it (Settings > Privacy & security > Microphone).")
            return
        if voice.is_silent(audio):
            self.set_status("I didn't hear anything. Speak a little louder or closer, then try again.")
            return
        self.set_status("Turning speech into text..." if self.voice_ready else
                        "Loading the speech model (the first time downloads about 150 MB)...")
        threading.Thread(target=self._transcribe, args=(audio,), daemon=True).start()

    def _transcribe(self, audio):
        try:
            text = voice.transcribe(audio)
        except Exception as e:
            self.call(self.set_status, f"Couldn't understand the audio: {e}", wait=False)
            return
        self.call(self._heard, text, wait=False)

    def _heard(self, text):
        if not text:
            self.set_status("Sorry, I didn't catch that. Try again.")
            return
        self.entry.delete(0, "end")
        self.entry.insert(0, text)
        self.entry.configure(fg=FG)
        self.focus_entry()
        secs = config.VOICE_AUTORUN_SECONDS
        if secs > 0:
            self.set_status(f'Heard: "{text}". Running in {secs:g} s. Type or click the box to edit it instead.')
            self._autorun_id = self.root.after(int(secs * 1000), self._autorun)
        else:
            self.set_status(f'Heard: "{text}". Press Enter to run it.')

    def _autorun(self):
        self._autorun_id = None
        self.submit()

    def _cancel_autorun(self, quiet=False):
        if self._autorun_id is not None:
            self.root.after_cancel(self._autorun_id)
            self._autorun_id = None
            if not quiet:
                self.set_status("OK, edit the task, then press Enter.")

    def _drag_start(self, e):
        self._dx, self._dy = e.x_root - self.root.winfo_x(), e.y_root - self.root.winfo_y()

    def _drag_move(self, e):
        self.root.geometry(f"+{e.x_root - self._dx}+{e.y_root - self._dy}")

    def ready_text(self) -> str:
        where = (f"Qwen4 on your cloud server ({config.SERVER_URL})" if config.BACKEND == "server"
                 else model_label())
        helper = ("" if config.BACKEND == "claude-code" else
                  f" ({takeover.status() if takeover.available() else frontier.status()})")
        return (f"Ready. Using {where}{helper}. ⚙ changes it. Ctrl+Alt+Space shows/hides me; Esc twice stops a task."
                + (" Ctrl+Alt+V or 🎤 to talk." if config.VOICE else ""))

    def show_ready(self, problem: str | None = None):
        self.set_status(problem or self.ready_text())

    def open_settings(self):
        if self.running:
            self.set_status("You can change how Sill runs tasks once this task has finished.")
            return
        if getattr(self, "_picker", None) and self._picker.win.winfo_exists():
            self._picker.win.lift()
            return
        self._picker = picker.Picker(self)

    def focus_entry(self):
        self.root.lift()
        self.root.focus_force()
        self.entry.focus_set()

    def _note_browser(self):
        """Add to the Ready message whether the browser extension is connected."""
        text = self.status.cget("text")
        if not text.startswith("Ready.") or "extension" in text:
            return
        b = self.agent.browser
        note = (" Browser extension connected." if b and b.connected() else
                " Browser extension not connected (see extension/README.md)." if b else
                " Browser extension off: another Sill is running." if config.BROWSER_EXTENSION else "")
        self.set_status(text + note)

    def set_status(self, msg):
        self.status.configure(text=msg)
        if hasattr(self, "_width"):
            self._fit_height()

    def toggle(self):
        if self.running:
            return
        if self.visible:
            self.root.withdraw()
        else:
            self.root.deiconify()
            self.focus_entry()
        self.visible = not self.visible

    # hidden while it takes a screenshot or clicks, so it never gets in the way
    # While a task runs, the bar must never take the keyboard: anything the model types
    # has to land in the app it is working in. So during a task we hide/show it with
    # Windows calls that don't activate it, and mark it "no-activate".
    def _hwnd(self):
        return int(self.root.wm_frame(), 16)

    def _set_noactivate(self, on: bool):
        user32 = ctypes.windll.user32
        GWL_EXSTYLE, WS_EX_NOACTIVATE = -20, 0x08000000
        hwnd = self._hwnd()
        style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        style = style | WS_EX_NOACTIVATE if on else style & ~WS_EX_NOACTIVATE
        user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style)

    def hide_for_action(self):
        if self.running:
            ctypes.windll.user32.ShowWindow(self._hwnd(), 0)  # SW_HIDE
        else:
            self.root.withdraw()
        self.root.update()

    def show_after_action(self):
        if self.running:
            ctypes.windll.user32.ShowWindow(self._hwnd(), 4)  # SW_SHOWNOACTIVATE
        else:
            self.root.deiconify()
        self.root.attributes("-topmost", True)
        self.root.update()

    # ---- on-screen marker ----------------------------------------------
    def show_marker(self, px, py):
        self.clear_marker()
        size = 64
        m = tk.Toplevel(self.root)
        m.overrideredirect(True)
        m.attributes("-topmost", True)
        m.configure(bg="magenta")
        m.attributes("-transparentcolor", "magenta")  # see-through except the ring
        m.geometry(f"{size}x{size}+{px - size // 2}+{py - size // 2}")
        c = tk.Canvas(m, width=size, height=size, bg="magenta", highlightthickness=0)
        c.pack()
        c.create_oval(4, 4, size - 4, size - 4, outline=ACCENT, width=4)
        m.update()
        self.marker = m

    def clear_marker(self):
        if self.marker is not None:
            self.marker.destroy()
            self.marker = None
            self.root.update()

    # ---- prompts -------------------------------------------------------
    def ask_yes_no(self, desc):
        return messagebox.askyesno("Sill: allow this?",
                                   f"Sill wants to:\n\n{desc}\n\nAllow it?",
                                   icon="warning", parent=self.root)

    def ask_text(self, question):
        return simpledialog.askstring("Sill has a question", question, parent=self.root)

    # ---- running a task ------------------------------------------------
    def resend(self):
        """Run the last task again, e.g. after the mouse check stopped it."""
        if self.running or not self.past_tasks:
            return
        self._clear_placeholder()
        self.entry.delete(0, "end")
        self.entry.insert(0, self.past_tasks[-1])
        self.entry.configure(fg=FG)
        self.submit()

    def _recall(self, step):
        """Up/Down in the box steps through the tasks you gave this session, so you can resend or edit one."""
        if self.running or not self.past_tasks:
            return "break"
        n = len(self.past_tasks)
        self._recall_at = max(0, min(n, (n if self._recall_at is None else self._recall_at) + step))
        self.entry.delete(0, "end")
        if self._recall_at < n:
            self.entry.insert(0, self.past_tasks[self._recall_at])
            self.entry.configure(fg=FG)
        return "break"

    def submit(self):
        task = self.entry.get().strip()
        if self.running or not task or task == PLACEHOLDER:
            return
        if not self.past_tasks or self.past_tasks[-1] != task:
            self.past_tasks.append(task)
            del self.past_tasks[:-20]
        self._recall_at = None
        if not self.again.winfo_ismapped():
            self.again.pack(side="right", padx=(0, 10))
        problem = None if config.INSTANT and instant.is_instant(task) else check_ollama()  # instant: no model needed
        if problem:
            self.set_status(problem)
            return
        self.running = True
        self.entry.configure(state="disabled")
        self._set_noactivate(True)
        threading.Thread(target=self._run_task, args=(task,), daemon=True).start()

    def _run_task(self, task):
        try:
            result = self.agent.run(task)
        except StopRequested as e:
            result = str(e)
        except pyautogui.FailSafeException:
            result = "Stopped: the mouse hit a screen corner."
        except requests.Timeout:
            result = "Stopped: the model took too long to answer. Try a shorter task or a smaller screenshot."
        except requests.RequestException as e:
            result = f"Stopped: couldn't reach the model ({type(e).__name__})."
        except Exception as e:  # keep the bar alive whatever happens
            result = f"Stopped: {type(e).__name__}: {e}"
        self.call(self._finish, result, wait=False)

    def _finish(self, result):
        ctypes.windll.user32.ShowWindow(self._hwnd(), 4)  # make sure it's visible again
        self._set_noactivate(False)
        self.running = False
        self.entry.configure(state="normal")
        self.show_after_action()
        self._set_placeholder()
        if "stopped" in result.lower() or "couldn't" in result.lower():
            result += "  Click ↻ (or press ↑ then Enter) to run it again."
        self.set_status(result)
        self.focus_entry()

    # ---- keyboard ------------------------------------------------------
    def _on_key(self, key):
        if key == keyboard.Key.esc and self.running:
            now = time.monotonic()
            if now - self._last_esc < 0.8:
                self.agent.stop()
                self.call(self.set_status, "Stopping...", wait=False)
            self._last_esc = now

    def start_keyboard(self):
        keys = {config.HOTKEY: lambda: self.call(self.toggle, wait=False)}
        if config.VOICE:
            keys[config.VOICE_HOTKEY] = lambda: self.call(self.toggle_voice, wait=False)
        hot = keyboard.GlobalHotKeys(keys)
        hot.daemon = True
        hot.start()
        esc = keyboard.Listener(on_press=self._on_key)
        esc.daemon = True
        esc.start()

    # ---- threading helper ----------------------------------------------
    def call(self, fn, *args, wait=True):
        """Run fn on the Tk thread. From another thread, optionally wait for its result."""
        if threading.current_thread() is threading.main_thread():
            return fn(*args)
        done, box = threading.Event(), {}

        def job():
            try:
                box["value"] = fn(*args)
            except Exception as e:
                box["error"] = e
            finally:
                done.set()

        self.q.put(job)
        if not wait:
            return None
        done.wait()
        if "error" in box:
            raise box["error"]
        return box.get("value")

    def _pump(self):
        while True:
            try:
                job = self.q.get_nowait()
            except queue.Empty:
                break
            job()
        self.root.after(30, self._pump)

    def quit(self):
        if self.recorder.recording:
            self.recorder.stop()
        self.agent.stop()
        self.root.destroy()

    def run(self):
        self.start_keyboard()
        self.root.mainloop()


if __name__ == "__main__":
    App().run()

"""The other end of the Sill browser extension (extension/): a tiny web server on your own computer.

The extension keeps asking "anything for me?" (GET /poll). When Sill wants something done in the
browser, the extension gets the command, does it in the tab in front, and posts the answer (POST /result).
Only requests that carry the extension's header and don't come from a web page are accepted.
"""
import itertools
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import config
from elements import Element

POLL_WAIT = 20  # seconds the extension's request is held open when there's nothing to do


class BrowserError(Exception):
    pass


class Bridge:
    def __init__(self, port: int):
        self.port = port
        self.pending: list[dict] = []  # commands waiting for the extension
        self.results: dict[int, dict] = {}
        self.cv = threading.Condition()
        self.ids = itertools.count(1)
        self.last_seen = 0.0  # when the extension last asked
        self.waiting = 0  # its requests open right now
        self.server = None
        self.problem = ""

    # ---- server ------------------------------------------------------------------------------
    def start(self) -> bool:
        bridge = self

        class Handler(BaseHTTPRequestHandler):
            def _allowed(self) -> bool:
                origin = self.headers.get("Origin", "")
                # a web page can't send this header to us without a CORS check we never pass, and
                # requests from pages carry their own Origin
                return self.headers.get("X-Sill") == "1" and (not origin or origin.startswith("chrome-extension://"))

            def _reply(self, code: int, body: dict | None = None):
                data = json.dumps(body).encode() if body is not None else b""
                self.send_response(code)
                if data:
                    self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                if data:
                    self.wfile.write(data)

            def do_GET(self):
                if self.path != "/poll" or not self._allowed():
                    return self._reply(403)
                cmd = bridge._next_command()
                return self._reply(200, cmd) if cmd else self._reply(204)

            def do_POST(self):
                if self.path != "/result" or not self._allowed():
                    return self._reply(403)
                try:
                    n = int(self.headers.get("Content-Length", "0"))
                    data = json.loads(self.rfile.read(min(n, 5_000_000)) or b"{}")
                    bridge._deliver(int(data["id"]), data.get("result") or {})
                except Exception:
                    return self._reply(400)
                return self._reply(204)

            def do_OPTIONS(self):  # no CORS: web pages can't talk to us
                return self._reply(403)

            def log_message(self, *args):
                pass

        try:
            self.server = ThreadingHTTPServer(("127.0.0.1", self.port), Handler)
        except OSError as e:  # another Sill already has the port
            self.problem = f"port {self.port} is in use ({e})"
            return False
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return True

    def _next_command(self):
        with self.cv:
            self.waiting += 1
            self.last_seen = time.monotonic()
            try:
                end = time.monotonic() + POLL_WAIT
                while True:
                    now = time.monotonic()
                    # a command nobody picked up in time is dropped: a late, stale click is worse than none
                    self.pending = [c for c in self.pending if c["_deadline"] > now]
                    if self.pending:
                        cmd = self.pending.pop(0)
                        return {k: v for k, v in cmd.items() if not k.startswith("_")}
                    if now >= end:
                        return None
                    self.cv.wait(end - now)
            finally:
                self.waiting -= 1
                self.last_seen = time.monotonic()

    def _deliver(self, cmd_id: int, result: dict):
        with self.cv:
            self.results[cmd_id] = result
            self.cv.notify_all()

    # ---- used by Sill ---------------------------------------------------------------------
    def connected(self) -> bool:
        return self.server is not None and (self.waiting > 0 or time.monotonic() - self.last_seen < 3)

    def call(self, cmd: dict, timeout: float = 15) -> dict:
        if not self.connected():
            raise BrowserError("the Sill browser extension isn't connected")
        with self.cv:
            cmd_id = next(self.ids)
            self.pending.append({**cmd, "id": cmd_id, "_deadline": time.monotonic() + 3})
            self.cv.notify_all()
            end = time.monotonic() + timeout
            while cmd_id not in self.results:
                left = end - time.monotonic()
                if left <= 0:
                    self.pending = [c for c in self.pending if c["id"] != cmd_id]
                    raise BrowserError("the browser didn't answer in time")
                self.cv.wait(left)
            result = self.results.pop(cmd_id)
        if "error" in result:
            raise BrowserError(result["error"])
        return result


_bridge: Bridge | None = None


def get_bridge() -> Bridge | None:
    """The one bridge of this program, started on first use (None if turned off or the port is taken)."""
    global _bridge
    if not config.BROWSER_EXTENSION:
        return None
    if _bridge is None:
        _bridge = Bridge(config.BROWSER_PORT)
        _bridge.start()
    return _bridge if _bridge.server else None


# ---- joining the page's elements with Windows' list -------------------------------------------------
def page_matches(window_title: str, page_title: str) -> bool:
    """The browser window in front shows this tab (its title starts with the tab's title)."""
    page_title = (page_title or "").strip()
    return bool(page_title) and window_title.strip().startswith(page_title[:60])


def viewport_rect(hwnd: int):
    """Where the browser draws the page, in screen pixels: Chromium's page area as Windows reports it."""
    import uiautomation as auto
    best = None
    with auto.UIAutomationInitializerInThread(debug=False):
        try:
            root = auto.ControlFromHandle(hwnd)
            for ctrl, _ in auto.WalkControl(root, maxDepth=14):
                if ctrl.ControlType == auto.ControlType.DocumentControl and \
                        ctrl.ClassName == "Chrome_RenderWidgetHostHWND":
                    r = ctrl.BoundingRectangle
                    area = r.width() * r.height()
                    if area > 0 and (best is None or area > best[0]):
                        best = (area, (r.left, r.top, r.right, r.bottom))
        except Exception:
            return None
    return best[1] if best else None


def merge(els: list[Element], page: dict, view: tuple) -> list[Element]:
    """Replace Windows' guesses about the page with the page's own elements; keep the browser's own
    buttons (tabs, address bar), the taskbar and canvas points. Everything is numbered again."""
    left, top, right, bottom = view
    width = (page.get("viewport") or {}).get("w") or 0
    scale = (right - left) / width if width else 1.0
    inside = lambda e: e.where == "window" and left <= e.x < right and top <= e.y < bottom  # noqa: E731
    kept = [e for e in els if not inside(e)]
    window = [e for e in kept if e.where == "window"]
    rest = [e for e in kept if e.where != "window"]
    web = []
    for w in page.get("elements", []):
        name = w.get("label") or ""
        if w.get("value"):
            name += f' (now: {w["value"]})'
        if not w.get("onScreen", True):
            name += " (further down the page)"
        x = int(left + w.get("x", 0) * scale)
        y = int(top + w.get("y", 0) * scale)
        web.append(Element(0, f"Web {w.get('kind', 'item')}", name[:110], x, y, "web", ref=w.get("ref")))
    out = window + web + rest
    for i, e in enumerate(out, 1):
        e.id = i
    return out

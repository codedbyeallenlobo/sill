"""Claude Code's remote control for Sill while it has taken over a task (see takeover.py).

    python ctl.py look                     screenshot (a file to Read) + window, page and numbered elements
    python ctl.py do '{"action": "click", "element": 12, "goal": "open the menu"}'
    python ctl.py ask "Which file did you mean?"   ask the user in Sill's bar
    python ctl.py actions                  Sill's actions and how to write them
    python ctl.py learn paint "Use paint_draw for any picture"   a lesson for the usual model
    python ctl.py idea "an action to ..."  a missing feature, for the developer

Every action goes through Sill itself: its ask-first rules and the user's confirmations still apply.
Only the standard library, so any Python can run it.
"""
import json
import sys
import urllib.request
from pathlib import Path

SESSION = Path(__file__).with_name("takeover") / "session.json"


def call(cmd: str, **kw) -> dict:
    try:
        s = json.loads(SESSION.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        sys.exit("Sill isn't waiting for a takeover right now (no takeover/session.json)")
    body = json.dumps({"token": s["token"], "cmd": cmd, **kw}).encode()
    req = urllib.request.Request(f"http://127.0.0.1:{s['port']}/", data=body,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=900) as r:
        return json.loads(r.read().decode("utf-8"))


def main(argv: list[str]) -> int:
    if not argv or argv[0] not in ("look", "do", "ask", "actions", "learn", "idea"):
        print(__doc__)
        return 2
    cmd = argv[0]
    if cmd == "do":
        raw = " ".join(argv[1:]).strip() or sys.stdin.read()
        try:
            action = json.loads(raw)
        except ValueError as e:
            print(f"not valid JSON ({e}): {raw[:200]}")
            return 2
        r = call("do", action=action)
    elif cmd == "learn":
        if len(argv) < 3:
            print('usage: python ctl.py learn <site-or-app> "lesson"')
            return 2
        r = call("learn", where=argv[1], text=" ".join(argv[2:]))
    elif cmd == "idea":
        r = call("idea", text=" ".join(argv[1:]))
    elif cmd == "ask":
        r = call("ask", question=" ".join(argv[1:]))
    else:
        r = call(cmd)
    out = r.get("text", "")
    sys.stdout.buffer.write((out + "\n").encode("utf-8"))
    return 0 if r.get("ok", True) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

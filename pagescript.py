"""Safety rules for page_script (short scripts the model writes and the extension runs in the tab in
front), and the recipes Sill learns for sites.

Scripts are checked before they run:
- never: reading cookies, browser storage or password fields; sending or loading data (fetch, XMLHttpRequest,
  WebSocket...); building code from text (eval); opening windows or leaving the page (use open_url).
  The extension also switches the network off while a script runs.
- ask you first: on banking, payment, trading, email and account pages, and for scripts that submit forms or
  remove things.
"""
import json
import re
import time
from pathlib import Path
from urllib.parse import urlparse

MAX_CODE = 6000
NEVER = [
    (r"document\s*\.\s*cookie|cookieStore", "read cookies"),
    (r"\b(localStorage|sessionStorage|indexedDB|caches)\b", "read the browser's stored data"),
    (r"type\s*=\s*['\"]?password|\.password\b|autocomplete\s*=\s*['\"]?(current|new)-password|credentials",
     "touch password fields or saved logins"),
    (r"\bfetch\s*\(|XMLHttpRequest|sendBeacon|WebSocket|EventSource|RTCPeerConnection|\bimport\s*\(",
     "send or load data over the network"),
    (r"\beval\s*\(|new\s+Function|\bFunction\s*\(|setTimeout\s*\(\s*['\"`]|setInterval\s*\(\s*['\"`]",
     "build code from text"),
    (r"window\s*\.\s*open|location\s*(\.\s*href\s*=(?!=)|\.\s*(assign|replace)\s*\(|\s*=(?!=))|document\s*\.\s*domain",
     "open windows or leave the page (use open_url)"),
    (r"\bchrome\s*\.\s*(runtime|storage|tabs|scripting|debugger)", "use the browser's own APIs"),
    (r"\.src\s*=|new\s+Image\s*\(|<img|<script|<iframe|innerHTML\s*=\s*[^;]*<(script|img|iframe)",
     "load outside images or scripts"),
]
ASK_CODE = re.compile(r"\.submit\s*\(|requestSubmit|\bremove\w*\s*\(|removeChild|\bdelete\b|isDeleted|"
                      r"\bclear\w*\s*\(|\b(send|buy|sell|order|pay|transfer|unsubscribe|purchase)\w*\s*\(",
                      re.I)
SENSITIVE_HOSTS = re.compile(
    r"bank|pay|wallet|upi|razorpay|stripe|paypal|billing|checkout|invest|trade|broker|zerodha|kite\.|groww|"
    r"upstox|angelone|binance|coinbase|kraken|wazirx|mail\.|outlook|accounts\.|myaccount|login|signin|auth|"
    r"password|settings|admin|console\.cloud|portal\.azure|aws\.amazon|github\.com/settings", re.I)


class ScriptRefused(ValueError):
    pass


def check(code: str) -> str:
    """The code, or ScriptRefused saying what it may not do."""
    code = (code or "").strip()
    if code.startswith("```"):
        code = re.sub(r"^```\w*\n?|\n?```$", "", code).strip()
    if not code:
        raise ScriptRefused("page_script needs text = the JavaScript to run (end it with return <what you want back>)")
    if len(code) > MAX_CODE:
        raise ScriptRefused(f"that script is too long (over {MAX_CODE} characters): keep it short")
    for pattern, what in NEVER:
        if re.search(pattern, code, re.I):
            raise ScriptRefused(f"page scripts may not {what}")
    return code


def host(url: str) -> str:
    try:
        h = urlparse(url if "//" in url else "https://" + url).hostname or ""
    except ValueError:
        return ""
    return h.lower().removeprefix("www.")


def needs_confirm(code: str, url: str) -> bool:
    if ASK_CODE.search(code or ""):
        return True
    return bool(SENSITIVE_HOSTS.search(url or "")) or not url


def describe(code: str, url: str) -> str:
    first = " ".join((code or "").split())[:160]
    return f"run a script on {host(url) or 'this page'}: {first}"


# ---- recipes: what worked on a site, kept for next time ---------------------------------------------
RECIPES = Path(__file__).with_name("recipes.json")
MAX_RECIPES_SHOWN = 6


def load() -> list[dict]:
    try:
        return json.loads(RECIPES.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


def save_recipe(site: str, title: str, how: str) -> dict:
    site = host(site)
    if not site:
        raise ScriptRefused("save_recipe needs the site, e.g. path = tradingview.com")
    if not title.strip() or not how.strip():
        raise ScriptRefused('save_recipe needs text = "title :: how to do it (steps, or the page_script code)"')
    if len(how) > MAX_CODE:
        raise ScriptRefused("that recipe is too long: keep it short")
    for pattern, what in NEVER:  # a recipe's code will run again: hold it to the same rules
        if re.search(pattern, how, re.I):
            raise ScriptRefused(f"a recipe may not {what}")
    recipes = [r for r in load() if not (r["site"] == site and r["title"].lower() == title.strip().lower())]
    r = {"site": site, "title": title.strip(), "how": how.strip(), "saved": time.strftime("%Y-%m-%d %H:%M")}
    recipes.append(r)
    RECIPES.write_text(json.dumps(recipes, indent=2, ensure_ascii=False), encoding="utf-8")
    return r


def for_site(url: str) -> list[dict]:
    h = host(url)
    if not h:
        return []
    return [r for r in load() if h == r["site"] or h.endswith("." + r["site"])][-MAX_RECIPES_SHOWN:]


def prompt_text(url: str) -> str:
    rs = for_site(url)
    if not rs:
        return ""
    lines = [f"Saved recipes for {host(url)} (they worked before; the user approved them; use them):"]
    for r in rs:
        lines.append(f"- {r['title']}: {r['how']}")
    return "\n".join(lines) + "\n\n"

"""A frontier model (Google Gemini) that takes over when the small model gets stuck, works out how to do
it (often with page_script), and saves a recipe so the small model can do it next time.

Set your key once (it's read from the environment, never written to the log):
    setx GEMINI_API_KEY "your key from https://aistudio.google.com/apikey"
SILL_FRONTIER = "stuck" (default: only when the small model is stuck), "always", or "off".
SILL_GEMINI_MODEL picks a model; otherwise the newest strong one your key can use is chosen.
When it's used, the screenshot, the task and the step history go to Google."""
import logging
import os
import re

import requests

log = logging.getLogger("sill")
API = "https://generativelanguage.googleapis.com/v1beta"
MODE = os.environ.get("SILL_FRONTIER", "stuck").lower()
STEPS = int(os.environ.get("SILL_FRONTIER_STEPS", "12"))  # extra steps it gets after taking over
# How hard Gemini thinks per step: low (~13 s), medium (~30 s), high. Without a level it can spend the whole
# reply on thinking and answer nothing (seen with gemini-4-neon: 6000 thought tokens, empty answer).
THINKING = os.environ.get("SILL_GEMINI_THINKING", "medium").lower()
MAX_OUTPUT = 24000
SKIP = re.compile(r"embed|tts|image|audio|live|aqa|lite|nano|learnlm|gemma|robotics|computer-use|veo|imagen|"
                  r"native|thinking-exp|vision", re.I)
_model: str | None = None
_fast_model: str | None = None


class FrontierError(RuntimeError):
    pass


def _saved_key(name: str) -> str:
    """A key saved with setx after this terminal opened isn't in os.environ: read it from Windows' settings."""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
            return str(winreg.QueryValueEx(k, name)[0] or "")
    except (OSError, ImportError):
        return ""


def key() -> str:
    for name in ("GEMINI_API_KEY", "GOOGLE_API_KEY"):
        v = os.environ.get(name) or _saved_key(name)
        if v:
            return v.strip()
    return ""


def status() -> str:
    """For the log and the bar: is Gemini ready?"""
    if MODE == "off":
        return "Gemini off"
    if not key():
        return "Gemini: no key"
    return f"Gemini: {'every step' if MODE == 'always' else 'when stuck'}"


def available() -> bool:
    return MODE != "off" and bool(key())


def always() -> bool:
    return MODE == "always" and bool(key())


def _score(name: str) -> tuple:
    m = re.search(r"gemini-(\d+(?:\.\d+)?)", name)
    version = float(m.group(1)) if m else 0.0
    return (version, "pro" in name, not re.search(r"preview|exp", name), "flash" in name, name)


def _fast_score(name: str) -> tuple:
    m = re.search(r"gemini-(\d+(?:\.\d+)?)", name)
    return (float(m.group(1)) if m else 0.0, "flash" in name, not re.search(r"preview|exp", name), name)


def model(fast: bool = False) -> str:
    """SILL_GEMINI_MODEL, or the newest strong Gemini model this key can use (asked once per run).
    fast=True: the newest Flash model instead, for running every step (Sill's SILL_BACKEND=gemini)."""
    global _model, _fast_model
    if fast and _fast_model:
        return _fast_model
    if not fast and _model:
        return _model
    chosen = "" if fast else os.environ.get("SILL_GEMINI_MODEL", "").strip()
    if not chosen:
        try:
            r = requests.get(f"{API}/models", params={"pageSize": 1000}, headers={"x-goog-api-key": key()}, timeout=20)
        except requests.RequestException as e:
            raise FrontierError(f"couldn't reach Gemini: {e}")
        if r.status_code in (400, 401, 403):
            raise FrontierError("Gemini refused the API key (check GEMINI_API_KEY)")
        r.raise_for_status()
        names = [m["name"].removeprefix("models/") for m in r.json().get("models", [])
                 if "generateContent" in m.get("supportedGenerationMethods", [])]
        names = [n for n in names if n.startswith("gemini-") and not SKIP.search(n)]
        if not names:
            raise FrontierError("this Gemini key can't use any suitable model")
        chosen = max(names, key=_fast_score if fast else _score)
    if fast:
        _fast_model = chosen
    else:
        _model = chosen
        log.info("frontier model: %s", chosen)
    return chosen


def ask(system: str, prompt: str, image_b64: str, model_name: str | None = None, thinking: str | None = None) -> str:
    """One step: the reply's text (it should be the action JSON). An empty answer (all thinking, no reply)
    is asked again with less thinking."""
    thinking = thinking or THINKING
    text = _ask(system, prompt, image_b64, thinking, model_name)
    if not text.strip() and thinking != "low":
        log.info("Gemini gave an empty answer; asking again with less thinking")
        text = _ask(system, prompt, image_b64, "low", model_name)
    if not text.strip():
        raise FrontierError("Gemini gave an empty answer twice")
    return text


def _ask(system: str, prompt: str, image_b64: str, thinking: str, model_name: str | None = None) -> str:
    body = {
        "systemInstruction": {"parts": [{"text": system}]},
        "contents": [{"role": "user", "parts": [
            {"inline_data": {"mime_type": "image/jpeg", "data": image_b64}},
            {"text": prompt},
        ]}],
        "generationConfig": {"temperature": 0, "responseMimeType": "application/json", "maxOutputTokens": MAX_OUTPUT,
                             "thinkingConfig": {"thinkingLevel": thinking}},
    }
    name = model_name or model()
    try:
        r = requests.post(f"{API}/models/{name}:generateContent", json=body,
                          headers={"x-goog-api-key": key()}, timeout=180)
    except requests.RequestException as e:
        raise FrontierError(f"couldn't reach Gemini: {e}")
    if r.status_code == 429:
        raise FrontierError("Gemini says the key is over its limit or quota right now")
    if r.status_code in (400, 401, 403):
        msg = ""
        try:
            msg = r.json().get("error", {}).get("message", "")
        except ValueError:
            pass
        raise FrontierError(f"Gemini refused the request ({r.status_code}): {msg[:200]}")
    r.raise_for_status()
    data = r.json()
    cands = data.get("candidates") or []
    if not cands:
        reason = data.get("promptFeedback", {}).get("blockReason", "no answer")
        raise FrontierError(f"Gemini gave no answer ({reason})")
    parts = cands[0].get("content", {}).get("parts", [])
    text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
    if not text.strip():
        log.info("Gemini empty answer: finish %s, %s thought tokens", cands[0].get("finishReason"),
                 data.get("usageMetadata", {}).get("thoughtsTokenCount"))
    return text


TAKEOVER_NOTE = (
    "You are the stronger model, taking over because the small model got stuck on this task. Work out a "
    "reliable way to do it. On web pages you can use page_script to look inside the page (the site's own "
    "objects and APIs, canvas apps' internals, hidden data) and to act exactly instead of clicking around. "
    "When you find a way that works on this site and isn't obvious, save it with save_recipe (text = "
    "\"title :: how, with the code\", path = the site) so the small model can do it next time. Reply with the "
    "same JSON action format.\n\n")

"""Cloud vision models: OpenAI, Anthropic (Claude), Google Gemini or OpenRouter, so Sill runs with just an API key,
no GPU and no local model.

    setx SILL_BACKEND openai        (or anthropic, gemini, openrouter)
    setx OPENAI_API_KEY "..."       (or ANTHROPIC_API_KEY, GEMINI_API_KEY, OPENROUTER_API_KEY)
    setx SILL_CLOUD_MODEL "..."     optional: a model name; otherwise a good default is used

Keys are read from the environment (or from Windows' saved settings after setx), sent only to that provider,
and never written to the log. Every step's screenshot, the on-screen element list and the task go to the
provider you pick. Plain HTTP calls, no vendor SDKs.
"""
from __future__ import annotations

import logging
import os
import re

import requests

import config
import frontier

log = logging.getLogger("sill")

PROVIDERS = ("openai", "anthropic", "gemini", "openrouter")
NAMES = {"openai": "OpenAI", "anthropic": "Claude", "gemini": "Gemini", "openrouter": "OpenRouter"}
KEYS = {"openai": ("OPENAI_API_KEY",), "anthropic": ("ANTHROPIC_API_KEY",),
        "gemini": ("GEMINI_API_KEY", "GOOGLE_API_KEY"), "openrouter": ("OPENROUTER_API_KEY",)}
DEFAULTS = {"anthropic": "claude-sonnet-5-5", "openrouter": "anthropic/claude-sonnet-5.5"}
KEY_PAGES = {"openai": "https://platform.openai.com/api-keys", "anthropic": "https://console.anthropic.com/settings/keys",
             "gemini": "https://aistudio.google.com/apikey", "openrouter": "https://openrouter.ai/keys"}
URLS = {"openai": "https://api.openai.com/v1", "openrouter": "https://openrouter.ai/api/v1",
        "anthropic": "https://api.anthropic.com/v1"}
MAX_TOKENS = 4000  # room for models that reason before answering; a normal reply is ~150 tokens
# Request settings some models refuse (reasoning models take no temperature, older ones no reasoning_effort):
# when the provider names one of these in a 400 error, Sill drops it and asks again.
OPTIONAL = ("temperature", "reasoning_effort", "response_format")
SKIP_OPENAI = re.compile(r"audio|realtime|transcribe|tts|image|search|codex|instruct|nano|mini|oss|pro|"
                         r"latest|preview|embedding|moderation|deep-research", re.I)

PROVIDER = ""
ON = False
_model: str | None = None


def refresh():
    """Follow config.BACKEND (it can change while Sill runs, from the bar's ⚙ menu)."""
    global PROVIDER, ON, _model
    PROVIDER = config.BACKEND if config.BACKEND in PROVIDERS else ""
    ON = bool(PROVIDER)
    _model = None


refresh()


class CloudError(Exception):
    """The provider refused or failed: shown to the user as it is."""


def save_key(provider: str, value: str):
    """Save an API key for this Windows user (like setx: in HKCU\\Environment), and use it right away.
    Never written to the log, settings.json or the project folder."""
    import winreg
    name = KEYS[provider][0]
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_SET_VALUE) as k:
        winreg.SetValueEx(k, name, 0, winreg.REG_SZ, value.strip())
    os.environ[name] = value.strip()


def key(provider: str | None = None) -> str:
    for name in KEYS[provider or PROVIDER]:
        v = os.environ.get(name) or frontier._saved_key(name)
        if v:
            return v.strip()
    return ""


def check() -> str | None:
    """None when a key is there, else what to do (no network call, so nothing is charged)."""
    if key():
        return None
    var = KEYS[PROVIDER][0]
    return (f"No {NAMES[PROVIDER]} API key. Get one at {KEY_PAGES[PROVIDER]}, run "
            f'setx {var} "your key" in PowerShell, then restart Sill.')


def label() -> str:
    m = config.CLOUD_MODEL or _model or DEFAULTS.get(PROVIDER) or "its best model"
    return f"{m} ({NAMES[PROVIDER]})"


def _error_text(r: requests.Response) -> str:
    try:
        err = r.json().get("error", {})
        return str(err.get("message") if isinstance(err, dict) else err)[:300]
    except ValueError:
        return r.text[:300]


def _post(url: str, body: dict, headers: dict) -> dict:
    """POST, dropping settings this model refuses (see OPTIONAL), with clear errors."""
    for _ in range(len(OPTIONAL) + 1):
        try:
            r = requests.post(url, json=body, headers=headers, timeout=config.MODEL_TIMEOUT)
        except requests.Timeout:
            raise CloudError(f"{NAMES[PROVIDER]} took longer than {config.MODEL_TIMEOUT} s to answer")
        except requests.RequestException as e:
            raise CloudError(f"couldn't reach {NAMES[PROVIDER]}: {type(e).__name__}")
        if r.status_code == 400:
            msg = _error_text(r)
            dropped = [p for p in OPTIONAL if p in body and p in msg]
            if dropped:
                log.info("%s refused %s; asking again without it", body.get("model"), ", ".join(dropped))
                for p in dropped:
                    body.pop(p)
                continue
            raise CloudError(f"{NAMES[PROVIDER]} refused the request: {msg}")
        if r.status_code in (401, 403):
            raise CloudError(f"{NAMES[PROVIDER]} refused the API key ({KEYS[PROVIDER][0]}): {_error_text(r)}")
        if r.status_code == 404:
            raise CloudError(f"{NAMES[PROVIDER]} doesn't know the model {body.get('model')!r} "
                             "(set SILL_CLOUD_MODEL to one your key can use)")
        if r.status_code == 429:
            raise CloudError(f"{NAMES[PROVIDER]} says the key is over its rate limit or out of credit right now")
        if r.status_code >= 400:
            raise CloudError(f"{NAMES[PROVIDER]} failed ({r.status_code}): {_error_text(r)}")
        return r.json()
    raise CloudError(f"{NAMES[PROVIDER]} kept refusing the request settings")


def _openai_pick(headers: dict) -> str:
    """The newest full GPT model this key can use (asked once per run)."""
    try:
        r = requests.get(f"{URLS['openai']}/models", headers=headers, timeout=20)
    except requests.RequestException as e:
        raise CloudError(f"couldn't reach OpenAI: {type(e).__name__}")
    if r.status_code in (401, 403):
        raise CloudError("OpenAI refused the API key (OPENAI_API_KEY)")
    r.raise_for_status()
    ids = [m["id"] for m in r.json().get("data", [])]
    good = [i for i in ids if re.match(r"gpt-\d", i) and not SKIP_OPENAI.search(i)]
    if not good:
        raise CloudError("this OpenAI key can't use a suitable GPT model: set SILL_CLOUD_MODEL")

    def score(name):
        v = re.match(r"gpt-(\d+(?:\.\d+)?)", name)
        return (float(v.group(1)) if v else 0, not re.search(r"-\d{4}-\d\d-\d\d$", name), -len(name))
    return max(good, key=score)


def model() -> str:
    global _model
    if _model:
        return _model
    if config.CLOUD_MODEL:
        _model = config.CLOUD_MODEL
    elif PROVIDER == "openai":
        _model = _openai_pick({"Authorization": f"Bearer {key()}"})
    elif PROVIDER == "gemini":
        try:
            _model = frontier.model(fast=True)
        except frontier.FrontierError as e:
            raise CloudError(str(e))
    else:
        _model = DEFAULTS[PROVIDER]
    log.info("cloud model: %s on %s", _model, NAMES[PROVIDER])
    return _model


def request_body(system: str, prompt: str, image_b64: str) -> tuple[str, dict, dict]:
    """(url, body, headers) for one step: the screenshot as an image, the reply asked for as JSON."""
    name = model()
    if PROVIDER == "anthropic":
        return (f"{URLS['anthropic']}/messages", {
            "model": name, "max_tokens": MAX_TOKENS, "temperature": 0, "system": system,
            "messages": [{"role": "user", "content": [
                {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": image_b64}},
                {"type": "text", "text": prompt},
            ]}],
        }, {"x-api-key": key(), "anthropic-version": "2023-06-01"})
    body = {
        "model": name,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": [
                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{image_b64}"}},
                {"type": "text", "text": prompt},
            ]},
        ],
        "response_format": {"type": "json_object"},
    }
    headers = {"Authorization": f"Bearer {key()}"}
    if PROVIDER == "openai":
        body.update(max_completion_tokens=MAX_TOKENS, reasoning_effort="low", temperature=0)
    else:
        body.update(max_tokens=MAX_TOKENS, temperature=0)
        headers["X-Title"] = "Sill"
    return f"{URLS[PROVIDER]}/chat/completions", body, headers


def reply_text(data: dict) -> str:
    if PROVIDER == "anthropic":
        return "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
    choices = data.get("choices") or []
    return (choices[0].get("message", {}).get("content") or "") if choices else ""


def ask(system: str, prompt: str, image_b64: str) -> str:
    """One step: the model's reply text (the action JSON)."""
    if PROVIDER == "gemini":
        try:
            return frontier.ask(system, prompt, image_b64, model_name=model(), thinking="low")
        except frontier.FrontierError as e:
            raise CloudError(str(e))
    url, body, headers = request_body(system, prompt, image_b64)
    text = reply_text(_post(url, body, headers))
    if not text.strip():
        raise CloudError(f"{NAMES[PROVIDER]} gave an empty answer")
    if config.DEBUG_TIMING:
        print(f"  [{PROVIDER}] reply: {text}", flush=True)
    return text

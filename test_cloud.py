"""Cloud models (cloud_models.py) with fake HTTP answers: nothing is sent anywhere and nothing is charged.
python test_cloud.py"""
import json

import agent
import cloud_models as cm

agent.log.disabled = True  # keep test runs out of sill.log
agent.frontier.MODE = "off"
agent.takeover.HELPER = "off"  # never start Claude Code from a test
agent.set_backend("ollama")  # tests ignore the ⚙ choice saved in settings.json
agent.config.ROUTINES = False  # no routines.json from tests; test_routines.py covers routines
agent.config.INSTANT = False

ACTION = '{"thought":"open it","action":"open_app","text":"Notepad","goal":"open notepad","risky":false}'
sent = []


class Reply:
    def __init__(self, status, data):
        self.status_code, self._data = status, data
        self.text = json.dumps(data)
    def json(self):
        return self._data
    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(self.status_code)


def fake_post(answers):
    answers = list(answers)
    def post(url, json=None, headers=None, timeout=None):
        sent.append({"url": url, "body": dict(json), "headers": dict(headers)})
        return answers.pop(0)
    return post


def use(provider, key="test-key-123", model=""):
    cm.PROVIDER, cm.ON, cm._model = provider, True, None
    cm.config.CLOUD_MODEL = model
    cm.key = lambda p=None: key
    sent.clear()


real_key = cm.key

# ---- OpenAI: picks the newest full GPT model, sends the screenshot, reads the JSON reply --------------
use("openai")
cm.requests.get = lambda url, headers=None, timeout=None: Reply(200, {"data": [{"id": i} for i in (
    "gpt-4o", "gpt-6.2", "gpt-6.2-mini", "gpt-6.2-pro", "gpt-6.2-2026-11-20", "gpt-6.2-audio", "gpt-5.5",
    "gpt-image-2", "o4", "gpt-6.2-chat-latest")]})
assert cm.model() == "gpt-6.2"
cm.requests.post = fake_post([Reply(200, {"choices": [{"message": {"content": ACTION}}]})])
assert cm.ask("SYSTEM", "Task: open notepad", "QUJD") == ACTION
s = sent[0]
assert s["url"] == "https://api.openai.com/v1/chat/completions"
assert s["headers"]["Authorization"] == "Bearer test-key-123"
assert s["body"]["model"] == "gpt-6.2" and s["body"]["response_format"] == {"type": "json_object"}
assert s["body"]["messages"][0] == {"role": "system", "content": "SYSTEM"}
user = s["body"]["messages"][1]["content"]
assert user[0] == {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,QUJD"}}
assert user[1]["text"] == "Task: open notepad" and "max_completion_tokens" in s["body"]

# a model that refuses a setting (reasoning models take no temperature): dropped, asked again
use("openai", model="gpt-6.2")
cm.requests.post = fake_post([
    Reply(400, {"error": {"message": "Unsupported value: 'temperature' does not support 0 with this model."}}),
    Reply(400, {"error": {"message": "Unrecognized request argument supplied: reasoning_effort"}}),
    Reply(200, {"choices": [{"message": {"content": ACTION}}]})])
assert cm.ask("S", "P", "I") == ACTION
assert "temperature" in sent[0]["body"] and "temperature" not in sent[1]["body"]
assert "reasoning_effort" not in sent[2]["body"] and len(sent) == 3

# clear errors that stop the task (a bad key won't fix itself)
for status, data, words in ((401, {"error": {"message": "Incorrect API key"}}, "refused the API key"),
                            (429, {"error": {"message": "quota"}}, "rate limit or out of credit"),
                            (404, {"error": {"message": "no such model"}}, "doesn't know the model"),
                            (400, {"error": {"message": "image too large"}}, "refused the request: image too large")):
    use("openai", model="gpt-6.2")
    cm.requests.post = fake_post([Reply(status, data)])
    try:
        cm.ask("S", "P", "I")
        raise AssertionError("should fail")
    except cm.CloudError as e:
        assert words in str(e), (words, str(e))
        assert "test-key-123" not in str(e)  # never shows the key

# ---- Claude (Anthropic): its own message format -------------------------------------------------------
use("anthropic")
assert cm.model() == "claude-sonnet-5-5"
cm.requests.post = fake_post([Reply(200, {"content": [{"type": "text", "text": ACTION}]})])
assert cm.ask("SYSTEM", "P", "QUJD") == ACTION
s = sent[0]
assert s["url"] == "https://api.anthropic.com/v1/messages"
assert s["headers"] == {"x-api-key": "test-key-123", "anthropic-version": "2023-06-01"}
assert s["body"]["system"] == "SYSTEM" and s["body"]["model"] == "claude-sonnet-5-5"
img = s["body"]["messages"][0]["content"][0]
assert img == {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": "QUJD"}}
use("anthropic", model="claude-haiku-5-5")
assert cm.model() == "claude-haiku-5-5" and "claude-haiku-5-5" in cm.label()

# ---- OpenRouter: OpenAI-style, its own address ---------------------------------------------------------
use("openrouter")
cm.requests.post = fake_post([Reply(200, {"choices": [{"message": {"content": ACTION}}]})])
cm.ask("S", "P", "I")
assert sent[0]["url"] == "https://openrouter.ai/api/v1/chat/completions"
assert sent[0]["body"]["model"] == "anthropic/claude-sonnet-5.5" and "max_tokens" in sent[0]["body"]

# ---- Gemini: reuses frontier.py, with a fast model and little thinking ---------------------------------
use("gemini")
seen = {}
real_model, real_ask = cm.frontier.model, cm.frontier.ask
cm.frontier.model = lambda fast=False: seen.setdefault("fast", fast) and "gemini-4-flash"
cm.frontier.ask = lambda system, prompt, img, model_name=None, thinking=None: (
    seen.update(model=model_name, thinking=thinking) or ACTION)
assert cm.ask("S", "P", "I") == ACTION
assert seen == {"fast": True, "model": "gemini-4-flash", "thinking": "low"}
cm.frontier.model, cm.frontier.ask = real_model, real_ask
assert cm.frontier._fast_score("gemini-4-flash") > cm.frontier._fast_score("gemini-4-pro")
assert cm.frontier._fast_score("gemini-4-flash") > cm.frontier._fast_score("gemini-3.5-flash")

# ---- no key: a clear message, before anything is sent -----------------------------------------------
use("openai", key="")
msg = cm.check()
assert "No OpenAI API key" in msg and "setx OPENAI_API_KEY" in msg and "platform.openai.com" in msg
use("anthropic", key="sk-ant-x")
assert cm.check() is None

# ---- in the agent: every step goes to the cloud model; a provider error stops the task clearly ----------
use("anthropic")
assert agent.check_ollama() is None and "Claude" in agent.model_label()
cm.requests.post = fake_post([Reply(200, {"content": [{"type": "text", "text": ACTION}]})])
a = agent.Agent()
from PIL import Image
act = a.ask_model("open notepad", [], Image.new("RGB", (64, 40)), [])
assert act.action == "open_app" and act.text == "Notepad"
assert "Task: open notepad" in sent[0]["body"]["messages"][0]["content"][1]["text"]
cm.requests.post = fake_post([Reply(401, {"error": {"message": "invalid x-api-key"}})])
try:
    a.ask_model("open notepad", [], Image.new("RGB", (64, 40)), [])
    raise AssertionError("a refused key should stop the task")
except agent.StopRequested as e:
    assert str(e).startswith("Stopped: Claude refused the API key")

# back to the local model
cm.PROVIDER, cm.ON, cm.key = "", False, real_key
assert "on this PC" in agent.model_label() or "on http" in agent.model_label()

print("all cloud model checks passed")

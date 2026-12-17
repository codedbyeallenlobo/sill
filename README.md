# Sill

**A computer-use agent for Windows 11, inspired by OpenAI's [Skydive](https://openai.com/index/meet-skydive/).** You type or say a task in a small floating bar ("open Paint and draw a dog", "turn today's Google News into a Word document", "mark support and resistance on this chart"), and Sill looks at the screen, decides on an action, does it, checks the result and repeats until the task is done.

I built it from scratch in Python: the agent loop, the Windows integration, a Chrome extension, the safety layer, the cloud model server and the test suite.

<p align="center">
  <img src="docs/images/paint-garden.png" width="48%" alt="A woman in a garden, drawn in Paint by Sill">
  <img src="docs/images/paint-dog.png" width="48%" alt="A dog, drawn in Paint by Sill">
</p>
<p align="center"><sub>Pictures Sill drew in Microsoft Paint from a one-line request: each is a single <code>paint_draw</code> action that Sill turns into exact clicks with Paint's own tools.</sub></p>

## Highlights

- **Sees the screen two ways.** Every step combines a screenshot with Windows' UI Automation tree (the same data screen readers use), so the model clicks a numbered button such as `[47] Button "Save"` at its exact centre instead of guessing pixels.
- **42 exact actions instead of mouse guessing.** Opening apps, sites and settings, file operations, Office documents, window control, Paint and Excalidraw drawings, and chart annotations are done directly through Windows APIs, COM and the browser extension.
- **Safety enforced in code, not left to the model.** There is no "run any command" action. Deletes only go to the Recycle Bin and always ask first, files are limited to the user's folders, key and password files are refused even for reading, page scripts can't touch cookies, storage or the network, and money or order steps are never done automatically.
- **Gets smarter over time.** When the small model gets stuck (failed steps, repeats, money-related tasks), Claude Code takes over through a local control API, finishes the task within the same safety rules, and writes lessons per app or site that the small model reads next time. After one takeover in Paint, the small model drew the next picture on its own in 4 steps.
- **Saved routines.** When any model finishes a task, Sill keeps the steps that worked. Ask the same thing again and Sill repeats them itself, with no model, finding each button again by its kind and name; if the screen has changed, the model carries on from that step. For a similar task, the model gets the routine as a plan to adapt, which is far easier for a small local model than working it out from scratch.
- **Instant commands, no model.** Everyday requests such as "scroll down", "next tab", "zoom in", "open notepad", "go to youtube.com", "volume up 5", "snap left" or "what time is it" are matched by a small grammar and done in milliseconds, with no model call, through the same safety rules. Anything longer goes to the model.
- **Four ways to run it, switched from the bar's ⚙ menu.** A cloud model with an API key (OpenAI, Claude, Gemini or OpenRouter, no GPU); Claude Code with a Claude subscription (no key); your own 35B vision model (Qwen4-35B-A3B, GGUF) served by llama.cpp on a GPU server through an SSH tunnel; or a local model with Ollama. Plain HTTP calls, no vendor SDKs.
- **Tested.** Nine test suites with about 550 checks cover the action parser, every safety rule, instant commands, saved routines, each cloud provider's requests and errors, switching between the four ways to run it, the browser bridge, the drawing planner and the takeover protocol, without touching the real screen or calling any paid API.

## Sill and Skydive

Skydive showed what a computer-use assistant can feel like on the Mac. Sill is my own take on the idea for Windows, built independently and with different design choices:

| | Skydive | Sill |
|---|---|---|
| Platform | macOS, inside the ChatGPT desktop app | Windows 11, a standalone app |
| Model | OpenAI's | your choice: OpenAI, Claude, Gemini or OpenRouter with an API key, Claude Code with a Claude plan, an open model you host yourself (Qwen4 on your own GPU server), or Ollama on the PC |
| How it sees | a live screen feed | screenshots plus Windows' accessibility tree, and the page itself in the browser |
| How it acts | clicks, typing and navigation | the same, plus exact actions through Windows APIs, Office and the browser extension |

Sill also hands a task it is stuck on to Claude Code, which finishes it and saves lessons so the small model does better next time, and it enforces its safety rules in its own code.

Sill is an independent project and is not affiliated with OpenAI.

## How it works

```mermaid
flowchart LR
    U["Task from the bar<br/>(typed or spoken)"] --> I{"Instant command?<br/>instant.py"}
    I -->|"yes: no model"| S
    I -->|"no"| L
    subgraph PC["Windows PC"]
        L["Agent loop<br/>agent.py"] -->|"screenshot +<br/>UI Automation elements"| M
        L --> S{"Safety checks<br/>commands.py"}
        S -->|"allowed"| A["Exact actions<br/>Windows APIs, Office COM,<br/>Paint, mouse and keyboard"]
        S -->|"risky"| C["Ask the user first"]
        L <-->|"page elements,<br/>page scripts"| E["Chrome extension"]
        L -->|"stuck"| T["Claude Code takeover<br/>takeover.py + ctl.py"]
        T -->|"lessons, recipes"| K[("lessons.json<br/>recipes.json<br/>routines.json")]
        L -->|"steps that worked"| K
        K --> L
    end
    M["Vision model: OpenAI, Claude, Gemini,<br/>OpenRouter, Qwen4 on your GPU<br/>or Ollama"] -->|"one JSON action"| L
    U -.->|"Claude Code mode"| T
```

0. Short everyday requests ("next tab", "open notepad", "volume up") are recognised at once and done without a model.
1. Otherwise Sill takes a screenshot and asks Windows for the numbered list of buttons, boxes and menus on screen. In the browser, the extension supplies the page's own links and fields instead.
2. The model gets the task, the screenshot, the element list, the steps so far, and any lessons for this app or site. It answers with one action as JSON.
3. Sill checks the action against the safety rules, asks the user when needed, carries it out, and records the result for the next step.
4. If the model fails, repeats itself or the task involves money, Claude Code takes over and leaves lessons behind.
5. When the task is done, its successful steps are saved as a routine: repeated with no model next time, or given to the model as a plan for a similar task.

## Tech stack

Python 3.13 · OpenAI, Anthropic, Gemini and OpenRouter APIs · llama.cpp · Qwen4-35B-A3B (vision) · Ollama · Windows UI Automation · Win32 and Office COM · Chrome extension (Manifest V3, Chrome DevTools Protocol) · Claude Code · Gemini API · Tkinter · Whisper (voice) · Vultr GPU servers

## Project layout

| Path | What it does |
|---|---|
| `agent.py` | The agent loop: screen capture, prompts, model calls, takeover triggers |
| `instant.py` | Instant commands: everyday requests done with no model call |
| `cloud_models.py` | OpenAI, Claude, Gemini and OpenRouter as the model, with just an API key |
| `routines.py` | Saved routines: the steps of tasks that worked, repeated or used as a plan |
| `picker.py` | The ⚙ menu: API key, Claude Code, GPU server or local model, switched without a restart |
| `commands.py` | The 42 exact actions and their safety checks |
| `elements.py` | Windows UI Automation element list and canvas grid |
| `app.py`, `voice.py` | The floating command bar and push-to-talk voice |
| `takeover.py`, `ctl.py` | Claude Code taking over a stuck task, and the commands it uses |
| `paint.py`, `sketch.py`, `markets.py` | Paint drawings, Excalidraw drawings, chart levels |
| `extension/` | The Sill Chrome extension |
| `cloud/` | One-script setup of the model on a GPU server, and the SSH tunnel |
| `test_*.py` | The test suites |

<p align="center">
  <img src="docs/images/paint-woman-takeover.png" width="48%" alt="A woman drawn by the Claude Code takeover">
  <img src="docs/images/paint-woman-qwen.png" width="22%" alt="A woman drawn by the small model after the lessons">
</p>
<p align="center"><sub>Left: Claude Code took over when the small model failed, and saved lessons. Right: the next run, the small model alone, following those lessons.</sub></p>

---

# Setup and usage

## How a step works

1. It takes a screenshot of your main screen (the bar hides itself first).
2. It asks Windows for a numbered list of the buttons, boxes and menus on screen, such as `[47] Button "Start"`. These come from the front window and the taskbar, through UI Automation, the system screen readers use.
3. It sends the screenshot, the list, your task and the steps so far to the model (Qwen4 on a GPU server, or `gemma4:latest` in Ollama on this PC).
4. The model replies with **one** action as JSON, for example `click`, `type`, `hotkey`, `scroll`, `open_app`, `ask_user` or `done`. To click, it picks a number from the list, and Sill clicks the exact centre Windows reports. It only guesses x/y positions for things missing from the list.
5. Sill shows a red ring where it is about to click, then does the action.
6. It repeats until the model says `done` or the 25-step limit is reached.

**Follow-ups:** Sill remembers the last 3 tasks of this session (what was asked, how it ended, key results such as files saved or text copied, and the window left in front), so you can say "now put that in a Word file". Say **"new topic"** to make it forget; restarting Sill also clears it.

**If you move the mouse** while a task runs, Sill pauses and waits. Once you've left the mouse and keyboard alone for 4 seconds, it looks at the screen again and carries on (Esc twice still stops it). `SILL_ON_MOUSE=stop` brings back the old behaviour; `SILL_RESUME_AFTER` sets the wait.

**Resend:** after a task, a **↻** button appears in the bar: click it to run the last task again (handy when the mouse check stopped it). In the box, **↑/↓** step through this session's earlier tasks so you can edit one and press Enter.

### Browser extension (exact web pages)

Install the Sill extension in Comet or Chrome once (`chrome://extensions` → Developer mode → Load unpacked → the `extension` folder; see [extension/README.md](extension/README.md)). Then, when the browser is in front, the page's links, buttons and boxes come from the page itself (`Web link`, `Web searchbox`…). Sill clicks and types in them inside the page, so wrapped links, popups and odd layouts don't matter, and `read_page` gives the model the page's text. Without the extension, Sill clicks web pages by screen position as before. `SILL_BROWSER=0` turns it off.

### Word, Excel and PowerPoint

- `word_document` writes a nicely formatted Word file directly (title, a heading per item, paragraphs, bullets, bold) and opens it. It can take its text from the clipboard, so "put the summaries from Notepad in a Word document" is: Ctrl+A, Ctrl+C, `word_document`. It saves to Documents and never replaces an existing file.
- `new_document` (and "open Word/Excel/PowerPoint") always starts a **new blank** document, so Sill never pastes into a document that was already open, such as a recovered one.

### Trading charts (TradingView)

- `market_levels` works out support and resistance zones from real candle data: Bitstamp (Coinbase as a fallback) for crypto, Yahoo Finance for stocks and indices such as NIFTY, SPX or TSLA. It finds swing highs and lows that cluster together; more touches mean a stronger zone. This is a technical calculation, not trading advice.
- `chart_draw` draws on the TradingView chart in front through the browser extension, using TradingView's own chart API, so zones land at exact prices with no mouse drawing. `levels` draws the zones from `market_levels`; you can also give prices ("support 45180-45260; line 46500"); `clear` removes only what Sill drew (its labels end in "· Sill").

### Drawings (Excalidraw)

`excalidraw_draw` draws a whole picture or diagram on the Excalidraw board in front, all at once. The model writes a simple shape list (`rect`, `ellipse`, `circle`, `diamond`, `triangle`, `polygon`, `line`, `arrow`, `text`, with colours like `fill=yellow stroke=orange`), and `sketch.py` turns it into Excalidraw's own format. The extension then pastes it in the middle of the board: every shape lands exactly where planned, and your mouse isn't used. Ctrl+Z on the board undoes a drawing.

`excalidraw_edit` removes things exactly, through the board's own drawing (Ctrl+Z still undoes it): Sill's last drawing, all of its drawings, or the other shapes that overlap its latest drawing ("remove the old house, only keep the horse"). Each Sill drawing is tagged and grouped, so it can be moved as one piece and removed later. It never clears the rest of a board.

### Claude Code takes over when Sill gets stuck

When the usual model gets stuck (two failed steps, 8 steps without finishing, the same action twice, a money or order task), Sill hands the task to Claude Code, the `claude` command on this PC, signed in as you. Claude Code can only run `python ctl.py ...` and read files: it looks at the screen and does Sill's own actions one at a time, so Sill's ask-first rules and your confirmations still apply. It never places trades or payments; it tells you to do that step.

Before it finishes, it makes Sill smarter: it saves lessons per site or app in `lessons.json` (the usual model sees them next time it's on that site or app), recipes for web pages in `recipes.json`, and ideas for new Sill actions in `ideas.md`. You can read and edit all three.

Settings: `SILL_HELPER` = `claude` (default), `gemini` (the older Gemini takeover) or `off`; `SILL_CLAUDE_MODEL` (e.g. `sonnet`); `SILL_CLAUDE_MINUTES` (default 15). A takeover uses your Claude Code plan's usage.

### Saved routines

When a task finishes, whichever model did it, Sill keeps the steps that worked and changed something in `routines.json` (on this PC only, not on GitHub). Failed steps, steps that changed nothing, and tasks about money or orders are never kept.

- **The same task again** ("open notepad and type hello there", in any wording that means the same): Sill repeats the steps itself, with no model, so it's quick even with a slow local model. Buttons and boxes are found again by their kind and name ("Document 'Text editor'"), not by number, since the numbers change. Each step still goes through the ask-first rules. If a step can't be done (the button isn't there, an action fails), the model carries on from that point with the routine as its plan.
- **A similar task** ("open notepad and type good night"): the model gets "a routine that worked before" in its prompt and adapts it.
- **Questions and tasks that read something fresh** ("what's the weather on weather.com", "research...", "find out...") are kept only as a plan, never repeated blindly, so the answer is always new. So are tasks longer than 200 steps: a routine is never repeated cut short.
- A routine that fails twice when repeated is dropped. A new successful run of the same task replaces the old routine.
- Say **"show routines"** to list them, **"forget routine 2"** or **"forget routines"** to remove them. `SILL_ROUTINES=0` turns routines off.

Routines and lessons work together: Claude Code's steps become routines too, so a task it did once can be repeated by your local or GPU model, quickly and without Claude.

### Drawing in Paint

`paint_draw` draws a whole picture in Windows Paint in one step: the model writes one shape per line in an 800 x 500 picture (`oval 300 150 200 160 fill=orange`, `circle 690 75 45 fill=yellow stroke=orange`, `line ...`, `text 300 445 "A cat" size=32`), and Sill clicks Paint's own shapes, colours and paint bucket at exact positions. It stops at once if another window comes in front of Paint, so it never clicks into the wrong window.

### Figuring out new sites: page scripts, recipes and Gemini

- `page_script` runs a short JavaScript the model writes in the tab in front, in the page's own world, so it can use a site's own objects (a chart API, a whiteboard's scene) instead of clicking around. It runs through Chrome's debugger, so Chrome shows a "Sill started debugging this browser" bar while it runs. Safety:
  - **never allowed:** cookies, browser storage, password fields, network requests (the network is also switched off while a script runs), building code from text, opening windows or leaving the page;
  - **asks you first:** on banking, payment, trading, email and account pages, and for scripts that submit forms or remove things.
- `save_recipe` keeps what worked on a site in `recipes.json`; you approve each one. Recipes for the site in front are shown to the model, so next time it starts from what worked.
- **Gemini takes over at the first sign of trouble:** the same action twice in a row, 2 failed steps or actions that changed nothing, 3 page scripts in a row, 8 steps without finishing, and from the start for tasks or pages involving money or orders (buy, sell, pay, transfer, banking and trading sites). It gets the same screenshot, element list and history, has up to 12 more steps, and is told to use `page_script` to work things out and `save_recipe` to record the way. It takes over at most once per task; if it fails, Sill stops as before. When it's used, the screenshot, task and history are sent to Google.
  Set your key once in PowerShell: `setx GEMINI_API_KEY "your key"` (from https://aistudio.google.com/apikey), then restart Sill (it also reads a key saved with setx, so an old terminal is fine). The bar's Ready message and each task's log line say whether Gemini is ready. The newest strong model your key can use is picked automatically (`SILL_GEMINI_MODEL` to choose one). `SILL_FRONTIER=always` uses Gemini for every step, `off` never.

### Exact actions (no mouse)

Where Windows has a direct way to do something, the model can choose it instead of clicking. These always do exactly the same thing, and their result (a file list, the battery level…) goes back to the model. They're all in `commands.py`:

| Kind | Actions |
|---|---|
| Opening | `open_url`, `web_search`, `open_settings` (about 80 pages by name), `open_folder`, `open_file`, and `open_app` starts Windows' own tools directly |
| Windows and apps | `switch_to_app`, `window` (maximize, minimize, restore, snap, show desktop, close), `close_app` |
| Files (your user folder only) | `list_folder`, `find_files`, `read_file`, `write_file`, `create_folder`, `copy_file`, `move_file`, `delete_file`, `zip`, `unzip`, `print_file`, `save_screenshot` |
| System | `system_info` (time, battery, disk, memory, IP, Wi-Fi, open windows), `wifi_connect`, `media` (play/pause, tracks, volume, mute), `copy_text`, `read_clipboard`, `set_theme`, `lock_pc`, `power` |
| Apps | `search_app`, `install_app`, `uninstall_app` (winget) |

Typing into a one-line box (address bar, search box) now replaces what's in it; big text areas like Notepad keep their text.

## Safety

- **Esc twice** (quickly) stops a running task.
- **Move the mouse** while it works and it stops, so you take over.
- **Mouse into a screen corner** is an emergency stop (pyautogui failsafe).
- **It asks you first only before deleting, or anything that could damage Windows:**
  - deleting files (Recycle Bin only), replacing a file that has content, uninstalling apps;
  - pressing Delete in File Explorer; the model mentioning delete, erase, wipe, format a drive, empty the Recycle Bin, reset the PC or "permanently";
  - opening or typing into terminals, the Registry Editor, disk, services and other system tools.
  Everything else (sending, buying, closing apps, moving files, power, installing, settings) runs without asking.
  Set `SILL_ASK=careful` to also be asked about those, or `SILL_ASK=all` to approve every action.
- The model is told never to type passwords or card numbers. It asks you instead.
- **There is no "run any command" action.** The model can only pick from the fixed actions above, and each one checks its input.
- **Files:** only inside your user folder. Hidden folders (`.ssh`, `.venv`…), `AppData`, and files that look like keys or passwords (`id_ed25519`, `.pem`, `.env`, anything named password, token, secret…) are refused, even for reading, since what's read goes to the model.
- **Delete only moves to the Recycle Bin**, and always asks first. Your main folders (Desktop, Documents, Downloads…) can't be deleted, moved or overwritten. Copy, move, zip and unzip never overwrite.
- Restart and shutdown wait 30 s; cancel with `shutdown /a`. With `SILL_ASK=careful`, moving, closing, printing, theme, lock, power and installs ask too.
- `open_file` refuses programs and scripts; `open_url` only opens http, https and mailto (a mailto only opens a draft).

## Setup

You need Python 3.11+, then:

```powershell
python -m venv .venv
```

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

### Four ways to run it

Click **⚙** in the bar and pick one. It switches at once (no restart) and is remembered in `settings.json`:

| Option | What you need | Good for |
|---|---|---|
| **A cloud model with your API key**: OpenAI, Claude, Gemini or OpenRouter | an API key, pasted once in the ⚙ menu | speed (a few seconds a step), no GPU |
| **Claude Code, with your Claude plan** | [Claude Code](https://claude.com/claude-code) installed and signed in | hard tasks, no API key; it also leaves lessons for the other models |
| **My GPU server**: llama.cpp, e.g. Qwen4 | a GPU server ([setup below](#running-the-model-on-a-cloud-gpu-vultr)) and its SSH tunnel | your own open model, nothing sent to an AI company |
| **A local model on this PC**: Ollama | [Ollama](https://ollama.com) and `ollama pull gemma4` | privacy: nothing leaves the PC (slow without a graphics card) |

For a local model, the ⚙ menu lists every model installed in Ollama, with the ones that can see the screen first. Sill sends a screenshot every step, so text-only models are marked and can't be picked. What each model can do is checked once and remembered in `ollama_models.json`.

- **API keys:** a key typed in the ⚙ menu is saved for your Windows user (the same place `setx` uses). It is never shown again, written to the log, or put in `settings.json`.
- **Cloud models:** every step's screenshot, the on-screen element list and the task go to that provider, and it charges your key per step. Leave the model empty for a good default (Claude Sonnet 5.5, the newest full GPT model your key can use, the newest Gemini Flash, or Claude Sonnet 5.5 through OpenRouter), or type one, for example `claude-haiku-5-5` (faster and cheaper).
- **Claude Code** does each whole task through Sill's own actions and safety rules (the same way it takes over when another model is stuck). It uses your Claude plan's usage, not an API key.

You can also choose without the menu, for example:

```powershell
setx SILL_BACKEND anthropic
```

```powershell
setx ANTHROPIC_API_KEY "your key"
```

`SILL_BACKEND` takes `openai`, `anthropic`, `gemini`, `openrouter`, `claude-code`, `server` or `ollama`. A choice made in the ⚙ menu wins over it.

### Instant commands

These run at once, with no model and no key, through the same ask-first rules:

| Say or type | It does |
|---|---|
| scroll down, scroll up 3, scroll down a little, page down, then "again" or "a little more" | scrolls the window in front |
| next tab, previous tab, new tab, close tab, reopen closed tab, go back, go forward, refresh | browser and app tabs |
| zoom in, zoom out, reset zoom, full screen | zoom |
| undo, redo, copy, paste, cut, select all, save, find, print | the usual Ctrl shortcuts |
| press ctrl+s, press control shift t, hit enter | any key combination |
| type hello, type "Dear Anna, see you at 5" | types into the box in front (quotes: exactly that text) |
| open notepad, open downloads, open bluetooth settings, go to youtube.com, google weather in Mumbai | apps, folders, Settings pages, sites, a web search |
| switch to Chrome, close notepad, minimize, maximize, snap left, show desktop, task manager | windows |
| volume up 5, louder, mute, play, pause, next song | sound and media |
| what time is it, battery, disk space, what's my ip, dark mode, take a screenshot, lock the pc | quick system tasks |

"please", "can you" and "Sill," are ignored. Anything longer or less clear ("open Paint and draw a cat", "type a reply to Anna", "scroll to the comments") goes to the model as usual. `SILL_INSTANT=0` turns this off.

## Run it

```powershell
.\.venv\Scripts\python.exe app.py
```

- **Ctrl+Alt+Space** shows or hides the bar.
- Type a task and press **Enter**.
- Drag the bar by its edge; **✕** quits.

### Talking to it

Click **🎤** or press **Ctrl+Alt+V**, say the task, then click 🎤 or press Ctrl+Alt+V again (recording stops by itself after 20 seconds). Your words appear in the box and the task runs 2.5 seconds later. To fix a mistake first, click the box or start typing, which cancels the countdown, then press Enter.

Speech is turned into text on your PC by `faster-whisper` (the `base` Whisper model, downloaded once, about 150 MB). It takes about 2–3 seconds, and audio is never saved or sent anywhere.

Test the microphone on its own (records 5 seconds and prints what it heard):

```powershell
.\.venv\Scripts\python.exe voice.py
```

To test the model without anything being clicked (it proposes one action and stops):

```powershell
.\.venv\Scripts\python.exe agent.py "open Notepad" --dry-run
```

Offline checks (no model needed):

```powershell
.\.venv\Scripts\python.exe test_agent.py
```

## Settings

Set these as environment variables, or edit `config.py`:

| Variable | Default | What it does |
|---|---|---|
| `SILL_BACKEND` | `ollama` | `openai`, `anthropic` (or `claude`), `gemini` or `openrouter` = a cloud model with your API key; `claude-code` = Claude Code with your Claude plan; `server` = a llama.cpp server (e.g. Qwen4 on Vultr); `ollama` = Ollama on this PC. The ⚙ menu's choice wins over this |
| `SILL_CLOUD_MODEL` | *(a good default)* | The cloud model to use, e.g. `claude-haiku-5-5`, or `anthropic/claude-haiku-5.5` on OpenRouter |
| `SILL_INSTANT` | `1` | `0` = send everything to the model, even "scroll down" |
| `SILL_ROUTINES` | `1` | `0` = don't keep or repeat saved routines |
| `SILL_SERVER_URL` | `http://127.0.0.1:8080` | Where that server is (the SSH tunnel's end on this PC) |
| `SILL_MODEL` | `gemma4:latest` | Ollama vision model to use |
| `SILL_IMAGE_WIDTH` | `1024` (`1600` with a cloud model or server) | Screenshot width sent to the model |
| `SILL_MAX_STEPS` | `25` | Most actions per task |
| `SILL_TIMEOUT` | `300` | Seconds to wait for one model reply |
| `SILL_HOTKEY` | `<ctrl>+<alt>+<space>` | Show/hide shortcut |
| `SILL_VOICE` | `1` | `0` = no voice input (no 🎤, no model download) |
| `SILL_VOICE_HOTKEY` | `<ctrl>+<alt>+v` | Start/stop talking |
| `SILL_VOICE_MODEL` | `base` | Whisper size: `tiny` (fastest), `base`, `small` (most accurate) |
| `SILL_VOICE_LANGUAGE` | `en` | Spoken language code (e.g. `hi`); empty = detect it |
| `SILL_VOICE_HINT` | *(empty)* | Extra words or names voice should recognise, e.g. `Nishant` |
| `SILL_ASK` | `deletes` | When it asks first: `deletes` (deleting and Windows-damaging actions), `careful` (also sending, buying, closing, moving, power, installs), `all` (every action) |
| `SILL_DEBUG` | `0` | `1` = print Ollama timings and raw replies |
| `SILL_ELEMENTS` | `1` | `0` = don't send the Windows element list (x/y guessing only) |
| `SILL_MAX_ELEMENTS` | `45` (`100` with a cloud model or server) | Most elements listed from the front window |
| `SILL_THINK` | `1` with the cloud server, `0` with Ollama | `1` = the model reasons before each step (fewer mistakes and loops, a little slower) |

## Running the model on a cloud GPU (Vultr)

Instead of Ollama on this PC, Sill can use **Qwen4-35B-A3B** (the QUASAR-QAT `Q4_K_M` GGUF, with vision) on a rented GPU. That's much faster, but **every screenshot and the on-screen element list goes to that server**, so close private things first.

1. **Check your credits cover GPU servers** (promo terms in the Vultr console). GPU servers bill by the hour, and **a stopped server is still billed: destroy it when you're done.** An L40S was about $1.67/hour at the time of writing.
2. **Make an SSH key** on this PC, if you don't have one, and add the contents of `~\.ssh\id_ed25519.pub` in Vultr under *Account > SSH Keys*:
   ```powershell
   ssh-keygen -t ed25519
   ```
3. **Deploy a Cloud GPU server** in Vultr: *NVIDIA L40S, 48 GB* (1 GPU), an Ubuntu 22.04 or 24.04 image with NVIDIA drivers, your SSH key, and a region near you. Note its IP address.
4. **Set it up** (copies [cloud/setup_server.sh](cloud/setup_server.sh), builds llama.cpp, downloads ~34 GB; about 20–30 minutes), then it opens the tunnel:
   ```powershell
   .\cloud\connect.ps1 -Server YOUR.SERVER.IP -Setup
   ```
   On a 32 GB server (2× A16, used when Vultr's monthly fee limit blocks the 48 GB GPUs) add `-Quant IQ3_XXS`.
   If `~\.ssh\sill_vultr` (or another `~\.ssh\*_vultr` key) exists, a passphrase-free key added to the server only, the script logs in with it.
   Later sessions only need the tunnel: `.\cloud\connect.ps1 -Server YOUR.SERVER.IP`. Leave that window open.
5. **Start Sill pointed at it**, in a second PowerShell window:
   ```powershell
   $env:SILL_BACKEND = "server"; .\.venv\Scripts\python.exe app.py
   ```

The model server only listens inside the server (`127.0.0.1:8080`); your PC reaches it through the SSH tunnel, so it isn't exposed to the internet. To go back to the local model, open a new window (or set `SILL_BACKEND` to `ollama`).

## When a task goes wrong

Every step is written to `sill.log` in this folder: what the model chose, its reasoning, how many on-screen elements it saw, and anything that failed.

## Known limits

- **Speed.** Instant commands take milliseconds; a cloud model takes a few seconds a step. On a PC with no supported graphics card, each step takes about **1 minute** with `gemma4` (about 3 minutes with `qwen3-vl:4b-instruct`). Almost all of that is the model reading the screenshot and element list. Fewer elements (`SILL_MAX_ELEMENTS`) means a shorter prompt and a faster step. A computer with an NVIDIA GPU, or Ollama's Vulkan support for AMD graphics, can make this many times faster.
- **Accuracy.** Small local models often pick the wrong action, for example typing before they click into a field. In a test on this PC, `gemma4` read a screenshot in about 35 s and answered correctly; `qwen3-vl:4b-instruct` took 99 s and `qwen3.5:2b` 64 s, and both answered wrongly. Guessing x/y positions, `gemma4` missed the Start button, clock and search box; picking from the element list, it hit all three.
- Some apps (often games and some Electron apps) report few or no elements to Windows. There, Sill falls back to x/y guessing, which is much less accurate.
- Only the main screen is used.
- Voice is push-to-talk: it doesn't listen all the time and has no wake word, and you can't talk to it while a task is running.

## Files

- `app.py`: the floating bar, hotkeys, confirmations and the click marker
- `elements.py`: the numbered list of on-screen elements (run it alone to see the list)
- `agent.py`: screenshot, model call and action loop (can also run from the command line)
- `instant.py`: instant commands, done with no model call
- `cloud_models.py`: OpenAI, Claude, Gemini and OpenRouter as the model
- `picker.py`: the ⚙ menu that picks how tasks run
- `routines.py`: saved routines (the steps of tasks that worked)
- `voice.py`: microphone recording and local speech-to-text
- `cloud/setup_server.sh`, `cloud/connect.ps1`: set up Qwen4 on a Vultr GPU and tunnel to it
- `config.py`: settings
- `commands.py`: the exact actions and their safety rules
- `office.py`: new blank Office documents and formatted Word files
- `markets.py`: candle data and support/resistance zones
- `sketch.py`: shape lists to Excalidraw drawings
- `takeover.py` and `ctl.py`: Claude Code taking over a stuck task, and the commands it uses
- `paint.py`: paint_draw's shape language and the steps it turns into
- `pagescript.py`: page script safety rules and saved recipes
- `frontier.py`: Gemini, for when the small model is stuck
- `browser.py`, `extension/`: the browser extension and the local server it talks to (port 8766)
- `test_agent.py`, `test_commands.py`, `test_browser.py`, `test_frontier.py`, `test_takeover.py`, `test_instant.py`, `test_cloud.py`, `test_backends.py`, `test_routines.py`: quick checks that need no model and call no paid API

## License

MIT: see [LICENSE](LICENSE).

# Sill browser extension

With this, Sill sees the links, buttons and boxes of the tab you're on exactly, and clicks and types in
them inside the page, so it no longer depends on where things are on screen (wrapped links, popups, pages
Windows can't describe).

## Install (one time)

1. In Comet or Chrome, go to `chrome://extensions`.
2. Turn on **Developer mode** (top right).
3. Click **Load unpacked** and pick this `extension` folder.
4. Start Sill. Within a few seconds the extension connects (the bar says "browser extension connected").
   To connect right away, click the Sill icon in the toolbar (under the puzzle piece).

It sits next to the Brain Agent extension; they don't interfere (Brain Agent uses port 8765, Sill 8766).

## What it does and doesn't do

- It only talks to Sill on your own computer (`http://127.0.0.1:8766`).
- It works on the tab in front: it lists that page's links, buttons and boxes, clicks or types in the one Sill
  picks, and can read the page's text. It does nothing on its own.
- Password, card, one-time code and CAPTCHA fields are never listed, so they're never typed into or clicked.
- Whether to ask you first is decided by Sill (see `SILL_ASK` in the main README).
- Pages see your normal browser, with your logins. A page can contain text written to trick an AI; Sill
  treats page text as information, not instructions, and still asks before deleting anything.

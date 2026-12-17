// Sill bridge. Sill (python, on this computer) asks for things; this extension does them in the tab
// you're looking at: list its links, buttons and boxes, click or type in one, read the page.
//
// Adapted from the Brain Agent extension (brain-agent/extension). Differences: it works on the ACTIVE tab of
// the front window (not tabs it opened), talks to port 8766, and leaves "should I ask first?" to Sill.
// Password, card, one-time code and CAPTCHA fields are never listed, so they're never typed into or clicked.

const SERVER = "http://127.0.0.1:8766";
const HDR = { "X-Sill": "1" };
let running = false;

// ---- connection loop: ask Sill "anything for me?" --------------------------------------
async function loop() {
  if (running) return;
  running = true;
  try {
    while (true) {
      const r = await fetch(SERVER + "/poll", { headers: HDR });
      if (r.status === 204) continue; // nothing to do yet, ask again
      if (!r.ok) { console.warn("Sill: refused, status", r.status); break; }
      const cmd = await r.json();
      let result;
      try {
        result = await handle(cmd);
      } catch (e) {
        result = { error: String(e && e.message ? e.message : e) };
      }
      await fetch(SERVER + "/result", {
        method: "POST",
        headers: { ...HDR, "Content-Type": "application/json" },
        body: JSON.stringify({ id: cmd.id, result }),
      });
    }
  } catch (e) {
    console.info("Sill: not running yet:", String(e));
  } finally {
    running = false;
  }
  retrySoon();
}

// An idle extension is put to sleep after ~30 s, and its timer can only wake it every 30 s. While Sill
// isn't running, try again every 3 s; the small Chrome call counts as activity and keeps us awake.
let retryTimer = null;
function retrySoon() {
  if (retryTimer) return;
  retryTimer = setTimeout(() => {
    retryTimer = null;
    chrome.runtime.getPlatformInfo(() => loop());
  }, 3000);
}

chrome.alarms.create("sill-connect", { periodInMinutes: 0.5 });
chrome.alarms.onAlarm.addListener(loop);
chrome.runtime.onStartup.addListener(loop);
chrome.runtime.onInstalled.addListener(loop);
chrome.action.onClicked.addListener(loop);
loop();

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function activeTab() {
  const [tab] = await chrome.tabs.query({ active: true, lastFocusedWindow: true });
  if (!tab) throw new Error("no browser tab is open");
  if (!/^(https?|file):/.test(tab.url || "")) throw new Error("this tab is a browser page (" + (tab.url || "").slice(0, 40) + "), not a web page");
  return tab;
}

async function waitForLoad(tabId, timeoutMs) {
  const end = Date.now() + timeoutMs;
  while (Date.now() < end) {
    try { if ((await chrome.tabs.get(tabId)).status === "complete") return; } catch (e) { return; }
    await sleep(250);
  }
}

async function handle(cmd) {
  if (cmd.cmd === "ping") return { ok: true, version: chrome.runtime.getManifest().version };
  if (cmd.cmd === "look") return await look();
  if (cmd.cmd === "act") return await act(cmd.action, cmd.ref, cmd.text, cmd.opts || {});
  if (cmd.cmd === "read") return await read();
  if (cmd.cmd === "chart") return await chart(cmd.op, cmd.args || {});
  if (cmd.cmd === "sketch") return await sketch(cmd.data);
  if (cmd.cmd === "sketchEdit") return await sketchEdit(cmd.mode);
  if (cmd.cmd === "script") return await runScript(cmd.code, cmd.timeoutMs || 10000);
  throw new Error("unknown command " + cmd.cmd);
}

async function look() {
  const tab = await activeTab();
  const [{ result }] = await chrome.scripting.executeScript({ target: { tabId: tab.id }, func: listElements });
  if (!result) throw new Error("couldn't read this page");
  return { ...result, title: tab.title || result.title, url: tab.url || result.url, tabId: tab.id };
}

// TradingView charts: draw with the chart's own API (exact prices and times, no mouse). On tradingview.com,
// and on any site that embeds TradingView's charting library (exchanges, brokers). It lives in the page, so
// this runs in the page's own world. It only draws and reads candles; it never touches orders.
async function chart(op, args) {
  const tab = await activeTab();
  const [{ result }] = await chrome.scripting.executeScript({
    target: { tabId: tab.id }, world: "MAIN", func: tvChart, args: [op, args],
  });
  if (result && result.error) throw new Error(result.error);
  return result;
}

async function tvChart(op, args) {
  const MARK = " · Sill";  // ends every label, so "clear" removes only Sill's drawings
  const isApi = (v) => { try { return !!v && typeof v === "object" && typeof v.activeChart === "function"; } catch (e) { return false; } };
  let api = [window.TradingViewApi, window.__tvActiveWidget, window.tvWidget, window.widget].find(isApi);
  if (!api) {  // some sites keep the chart widget under their own name
    for (const k of Object.keys(window)) { try { if (isApi(window[k])) { api = window[k]; break; } } catch (e) {} }
  }
  if (!api) return { error: "no TradingView chart on this page (or it hasn't loaded yet)" };
  let c;
  try { c = api.activeChart(); } catch (e) { return { error: "the chart isn't ready yet: " + e.message }; }
  const info = () => ({ symbol: c.symbol(), resolution: c.resolution(), range: c.getVisibleRange(),
                        shapes: c.getAllShapes().length, site: location.hostname });
  if (op === "bars") {  // the candles the chart has loaded, for working out levels
    if (typeof c.exportData !== "function") return { error: "this chart doesn't share its candles" };
    let d;
    try { d = await c.exportData({ includeTime: true, includeSeries: true, includedStudies: [] }); }
    catch (e) { return { error: "this chart doesn't share its candles (" + e.message + ")" }; }
    const col = (name) => d.schema.findIndex((s) => s.plotTitle === name);
    const [o, h, l, cl] = ["open", "high", "low", "close"].map(col);
    if ([o, h, l, cl].includes(-1)) return { error: "this chart's data has no open/high/low/close" };
    const bars = Array.from(d.data).slice(-(args.count || 400)).map((r) => [r[0], r[o], r[h], r[l], r[cl]])
      .filter((r) => r.every((x) => typeof x === "number" && isFinite(x)));
    return { bars, ...info() };
  }
  const ours = () => c.getAllShapes().filter((s) => {
    try { return String(c.getShapeById(s.id).getProperties().text || "").endsWith(MARK); } catch (e) { return false; }
  });
  if (op === "info") return info();
  if (op === "clear") {
    const list = ours();
    for (const s of list) c.removeEntity(s.id);
    return { removed: list.length, ...info() };
  }
  if (op !== "draw") return { error: "unknown chart op " + op };
  if (args.from && args.to) {  // show the period the levels came from, with a little room on the right
    try { await c.setVisibleRange({ from: args.from, to: args.to + (args.to - args.from) * 0.08 }); } catch (e) {}
  }
  const r = c.getVisibleRange();
  const span = r.to - r.from;
  const made = [];
  const colours = { support: [38, 166, 154], resistance: [239, 83, 80], level: [41, 98, 255] };
  for (const z of args.zones || []) {
    const [R, G, B] = colours[z.kind] || colours.level;
    const lo = Math.min(z.low, z.high), hi = Math.max(z.low, z.high);
    const start = Math.min(args.from || z.from || r.from + span * 0.2, r.to - span * 0.1);
    const id = await c.createMultipointShape([{ time: start, price: hi }, { time: r.to, price: lo }], {
      shape: "rectangle", text: `${z.label || z.kind || "zone"}${MARK}`, lock: false, disableUndo: false,
      overrides: { backgroundColor: `rgba(${R},${G},${B},0.18)`, color: `rgba(${R},${G},${B},0.9)`, linewidth: 1,
                   extendRight: true, showLabel: true, textColor: `rgba(${R},${G},${B},1)`, fontSize: 12,
                   horzLabelsAlign: "right", vertLabelsAlign: "middle" },
    });
    made.push(id);
  }
  for (const l of args.lines || []) {
    const [R, G, B] = colours[l.kind] || colours.level;
    const id = await c.createShape({ time: r.to, price: l.price }, {
      shape: "horizontal_line", text: `${l.label || l.kind || "level"}${MARK}`,
      overrides: { linecolor: `rgba(${R},${G},${B},1)`, linewidth: 2, showLabel: true, textcolor: `rgba(${R},${G},${B},1)` },
    });
    made.push(id);
  }
  return { drawn: made.filter(Boolean).length, ...info() };
}

// Excalidraw: paste a whole drawing at once, in the middle of the visible board (no mouse).
async function sketch(data) {
  const tab = await activeTab();
  const [{ result }] = await chrome.scripting.executeScript({ target: { tabId: tab.id }, func: pasteSketch, args: [data] });
  if (result && result.error) throw new Error(result.error);
  return result;
}

async function pasteSketch(data) {
  const canvas = document.querySelector("canvas.excalidraw__canvas.interactive") || document.querySelector(".excalidraw canvas");
  if (!canvas) return { error: "the tab in front isn't an Excalidraw board (open https://excalidraw.com first)" };
  const r = canvas.getBoundingClientRect();
  const panel = document.querySelector(".App-menu__left, .properties-content");
  const left = panel ? Math.max(r.left, panel.getBoundingClientRect().right) : r.left;
  const x = Math.round((left + r.right) / 2), y = Math.round(r.top + r.height * 0.52);
  // Excalidraw pastes where the pointer last was: tell it the pointer is in the middle of the board
  canvas.dispatchEvent(new PointerEvent("pointermove", { clientX: x, clientY: y, bubbles: true, pointerId: 1, pointerType: "mouse" }));
  const dt = new DataTransfer();
  dt.setData("text/plain", data);
  const ev = new ClipboardEvent("paste", { clipboardData: dt, bubbles: true, cancelable: true });
  document.dispatchEvent(ev);
  await new Promise((res) => setTimeout(res, 400));
  if (!ev.defaultPrevented) return { error: "Excalidraw didn't take the drawing (click on the board once and try again)" };
  let n = 0;
  try { n = JSON.parse(data).elements.length; } catch (e) {}
  return { pasted: n, at: [x, y] };
}

// Excalidraw: remove shapes exactly, through the board's own scene (so Ctrl+Z still undoes it).
// Sill only ever removes its own drawings, or what overlaps its latest drawing, never a whole board.
async function sketchEdit(mode) {
  const tab = await activeTab();
  const [{ result }] = await chrome.scripting.executeScript({
    target: { tabId: tab.id }, world: "MAIN", func: editSketch, args: [mode],
  });
  if (result && result.error) throw new Error(result.error);
  return result;
}

function editSketch(mode) {
  const root = document.querySelector(".excalidraw");
  if (!root) return { error: "the tab in front isn't an Excalidraw board" };
  const fk = Object.keys(root).find((k) => k.startsWith("__reactFiber$"));
  let app = null, f = fk && root[fk];
  while (f && !app) { const s = f.stateNode; if (s && typeof s.updateScene === "function" && s.scene) app = s; f = f.return; }
  if (!app) return { error: "couldn't reach this Excalidraw board's drawing" };
  const live = app.scene.getNonDeletedElements();
  const tag = (e) => (e.customData && e.customData.sill) || 0;
  const drawings = [...new Set(live.map(tag).filter(Boolean))].sort((a, b) => a - b);
  const latest = drawings[drawings.length - 1];
  // drawings made before Sill tagged them: the shapes added together most recently
  const newest = Math.max(0, ...live.map((e) => e.updated || 0));
  const inLatest = latest ? (e) => tag(e) === latest : (e) => (e.updated || 0) >= newest - 2000;
  const box = (els) => {
    const xs = [], ys = [];
    for (const e of els) { xs.push(e.x, e.x + e.width); ys.push(e.y, e.y + e.height);
      for (const [px, py] of e.points || []) { xs.push(e.x + px); ys.push(e.y + py); } }
    return [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)];
  };
  let doomed = [];
  if (mode === "info") {
    return { shapes: live.length, sillDrawings: drawings.length, latestShapes: live.filter(inLatest).length };
  } else if (mode === "remove-last") {
    if (!live.length) return { error: "the board is empty" };
    doomed = live.filter(inLatest);
  } else if (mode === "remove-all-sill") {
    doomed = live.filter((e) => tag(e));
  } else if (mode === "remove-under-last") {
    const last = live.filter(inLatest);
    if (!last.length) return { error: "there's no drawing on this board yet" };
    const [x1, y1, x2, y2] = box(last);
    const m = 40;  // a little margin around the drawing
    doomed = live.filter((e) => {
      if (inLatest(e)) return false;
      const [a1, b1, a2, b2] = box([e]);
      return a1 < x2 + m && a2 > x1 - m && b1 < y2 + m && b2 > y1 - m;
    });
  } else {
    return { error: "unknown edit " + mode };
  }
  const ids = new Set(doomed.map((e) => e.id));
  // a shape's text label goes with it
  for (const e of live) if (e.containerId && ids.has(e.containerId)) ids.add(e.id);
  if (ids.size) {
    app.updateScene({
      elements: app.scene.getElementsIncludingDeleted().map((e) => ids.has(e.id)
        ? { ...e, isDeleted: true, version: e.version + 1, versionNonce: Math.floor(Math.random() * 2 ** 31), updated: Date.now() }
        : e),
      captureUpdate: "IMMEDIATELY",
    });
  }
  const kinds = {};
  for (const e of live) if (ids.has(e.id)) kinds[e.type] = (kinds[e.type] || 0) + 1;
  return { removed: ids.size, kinds, left: live.length - ids.size };
}

// page_script: run a short script the model wrote, in the page's own world (so it can use the site's own
// APIs). Through Chrome's debugger, because many sites' security policy blocks scripts made from text.
// Sill checks the code before sending it; here the network is also switched off while it runs.
const SCRIPT_WRAPPER = (code) => `(async () => {
  const blocked = () => { throw new Error("blocked by Sill: page scripts can't send or load data"); };
  const saved = { fetch: window.fetch, xhr: XMLHttpRequest.prototype.open, beacon: navigator.sendBeacon,
                  ws: window.WebSocket, es: window.EventSource, open: window.open };
  window.fetch = blocked; XMLHttpRequest.prototype.open = blocked; navigator.sendBeacon = blocked;
  window.WebSocket = blocked; window.EventSource = blocked; window.open = blocked;
  const show = (v, depth = 0) => {
    if (v instanceof Element) return "<" + v.tagName.toLowerCase() + (v.id ? "#" + v.id : "") + "> " + (v.innerText || v.value || "").slice(0, 200);
    if (v instanceof NodeList || v instanceof HTMLCollection) v = Array.from(v);
    if (Array.isArray(v)) return depth > 2 ? "[...]" : v.slice(0, 50).map((x) => show(x, depth + 1));
    if (v && typeof v === "object") {
      if (depth > 2) return "{...}";
      const o = {}; for (const k of Object.keys(v).slice(0, 50)) { try { o[k] = show(v[k], depth + 1); } catch (e) {} } return o;
    }
    if (typeof v === "function") return "function " + (v.name || "");
    return v;
  };
  try {
    const value = await (async () => {\n${code}\n})();
    return JSON.stringify({ ok: true, value: show(value) === undefined ? null : show(value) });
  } catch (e) {
    return JSON.stringify({ ok: false, error: String(e && e.message || e) });
  } finally {
    window.fetch = saved.fetch; XMLHttpRequest.prototype.open = saved.xhr; navigator.sendBeacon = saved.beacon;
    window.WebSocket = saved.ws; window.EventSource = saved.es; window.open = saved.open;
  }
})()`;

async function runScript(code, timeoutMs) {
  const tab = await activeTab();
  const target = { tabId: tab.id };
  try {
    await chrome.debugger.attach(target, "1.3");
  } catch (e) {
    throw new Error("couldn't run a script in this tab (" + e.message + "); close its DevTools if they're open");
  }
  try {
    const res = await Promise.race([
      chrome.debugger.sendCommand(target, "Runtime.evaluate", {
        expression: SCRIPT_WRAPPER(code), awaitPromise: true, returnByValue: true, userGesture: true,
      }),
      sleep(timeoutMs).then(() => { throw new Error("the script took longer than " + timeoutMs / 1000 + " s"); }),
    ]);
    if (res.exceptionDetails) {
      const d = res.exceptionDetails;
      throw new Error((d.exception && d.exception.description || d.text || "script error").split("\n")[0]);
    }
    const out = JSON.parse(res.result.value || "{}");
    if (!out.ok) throw new Error(out.error);
    return { value: out.value, url: tab.url, title: tab.title };
  } finally {
    try { await chrome.debugger.detach(target); } catch (e) {}
  }
}

async function read() {
  const tab = await activeTab();
  const [{ result }] = await chrome.scripting.executeScript({ target: { tabId: tab.id }, func: readPage });
  return { ...result, title: tab.title || result.title, url: tab.url || result.url };
}

async function act(action, ref, text, opts) {
  const tab = await activeTab();
  if (action === "scroll") {
    const dy = opts.up ? -0.85 : 0.85;
    await chrome.scripting.executeScript({ target: { tabId: tab.id }, func: (d) => window.scrollBy(0, window.innerHeight * d), args: [dy] });
    await sleep(800);
    return { scrolled: opts.up ? "up" : "down" };
  }
  if (!["click", "type", "select", "key"].includes(action)) throw new Error("unknown action " + action);
  const func = { click: clickRef, type: typeRef, select: selectRef, key: keyRef }[action];
  let result = null;
  try {
    [{ result }] = await chrome.scripting.executeScript({
      target: { tabId: tab.id }, func, args: [String(ref ?? ""), text ?? "", !!opts.enter],
    });
  } catch (e) {
    // the click (or Enter) took the page to a new address while it was finishing: that's it working
    if (!/frame .*(was )?removed|no frame|navigat|context invalidated/i.test(String(e && e.message || e))) throw e;
    result = { navigated: true };
  }
  if (!result || result.error) throw new Error((result && result.error) || "couldn't do that");
  if (result.href) {
    // links are opened here rather than clicked: a click from an extension can be blocked as a pop-up
    if (result.newTab) {
      const t = await chrome.tabs.create({ url: result.href, openerTabId: tab.id, index: tab.index + 1, active: true });
      await waitForLoad(t.id, 15000);
    } else {
      await chrome.tabs.update(tab.id, { url: result.href });
      await sleep(300);
      await waitForLoad(tab.id, 15000);
    }
  } else {
    await sleep(400);
    await waitForLoad(tab.id, 8000);
  }
  return result;
}

// ---- these run INSIDE the web page (copied from Brain Agent, with screen positions added) -------------------
function listElements() {
  const SECRET = /password|passcode|passwd|\bpin\b|otp|one.?time|verification code|security code|\bcvv\b|\bcvc\b|card ?number|credit card|debit card|expiry|expiration|\bssn\b|social security|aadhaar|\bpan\b|iban|routing|account number|captcha|not a robot/i;
  const visible = (el) => {
    const r = el.getBoundingClientRect();
    const s = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && s.visibility !== "hidden" && s.display !== "none" && s.opacity !== "0";
  };
  const clean = (s) => (s || "").replace(/\s+/g, " ").trim();
  const roots = [document];
  for (let i = 0; i < roots.length && i < 400; i++) {
    for (const n of roots[i].querySelectorAll("*")) if (n.shadowRoot) roots.push(n.shadowRoot);
  }
  const deepAll = (sel) => roots.flatMap((r) => [...r.querySelectorAll(sel)]);
  const byId = (id) => { for (const r of roots) { const x = r.getElementById ? r.getElementById(id) : r.querySelector("#" + CSS.escape(id)); if (x) return x; } return null; };
  const fieldLabel = (el) => {
    let t = el.getAttribute("aria-label") || el.getAttribute("placeholder") || "";
    if (!t && el.id) { const l = document.querySelector(`label[for="${CSS.escape(el.id)}"]`); if (l) t = l.innerText; }
    if (!t) { const l = el.closest("label"); if (l) t = l.innerText; }
    return clean(t || el.getAttribute("title") || el.getAttribute("name") || el.type || "field");
  };
  const ICONS = [["play", /\bplay(?!list|er)|play-?button|big-?play|vjs-big-play/], ["pause", /pause/], ["mute", /\bmute|volume/],
                 ["full screen", /full-?screen/], ["next", /\bnext\b|skip-?next/], ["previous", /\bprev(ious)?\b/],
                 ["close", /\bclose\b|dismiss/], ["menu", /hamburger|\bmenu\b/], ["search", /\bsearch\b/], ["settings", /\bsettings\b|\bgear\b/]];
  const iconName = (el) => {
    const hint = [el.className && el.className.baseVal !== undefined ? el.className.baseVal : el.className, el.id,
                  el.getAttribute("data-testid"), el.getAttribute("data-icon"), el.getAttribute("data-tooltip-target-id"),
                  ...[...el.querySelectorAll("[class], use, [data-icon]")].slice(0, 6).map((c) =>
                    (c.getAttribute("class") || "") + " " + (c.getAttribute("href") || c.getAttribute("xlink:href") || "") + " " + (c.getAttribute("data-icon") || ""))]
      .join(" ").toLowerCase().replace(/[_]/g, "-");
    for (const [name, re] of ICONS) if (re.test(hint)) return name + " (icon)";
    return "";
  };
  const cardTitle = (el) => {
    const card = el.closest("article, li, figure, [class*=card i], [class*=tile i], [class*=item i], [class*=video i], [class*=thumb i]");
    if (!card || card === document.body) return "";
    const h = card.querySelector("h1, h2, h3, h4, h5, [class*=title i], [id*=title i], [aria-label]");
    return h ? clean(h.getAttribute("aria-label") && h !== el ? h.getAttribute("aria-label") : h.innerText) : "";
  };
  const label = (el) => {
    const by = el.getAttribute("aria-labelledby");
    const named = clean(el.getAttribute("aria-label") || (by && by.split(/\s+/).map((id) => byId(id)?.innerText || "").join(" ")) ||
                        el.innerText || el.value || el.getAttribute("title") || el.getAttribute("data-title") ||
                        el.getAttribute("data-tooltip") || el.getAttribute("alt") || "");
    if (named) return named;
    const img = el.querySelector("img[alt]:not([alt='']), [aria-label], [title]");
    const fromImg = img ? clean(img.getAttribute("alt") || img.getAttribute("aria-label") || img.getAttribute("title")) : "";
    const svgTitle = clean(el.querySelector("svg title")?.textContent || "");
    return fromImg || svgTitle || cardTitle(el) || iconName(el) ||
      (el.tagName === "A" && el.href ? "link to " + decodeURIComponent((el.pathname || "").split("/").filter(Boolean).slice(-2).join("/")).slice(0, 60) : "");
  };
  // where to click: the biggest piece of the element (a link wrapped onto two lines has two pieces)
  const spot = (el) => {
    const rs = [...el.getClientRects()].filter((r) => r.width > 0 && r.height > 0);
    const r = rs.length ? rs.reduce((a, b) => (b.width * b.height > a.width * a.height ? b : a)) : el.getBoundingClientRect();
    const x = r.left + r.width / 2, y = r.top + r.height / 2;
    return { x: Math.round(x), y: Math.round(y), onScreen: x >= 0 && y >= 0 && x <= innerWidth && y <= innerHeight };
  };
  for (const n of deepAll("[data-sill-ref]")) n.removeAttribute("data-sill-ref");
  const SUGGEST = "[role=listbox] > *, [data-role=list-item], [data-role=option], [class*=suggestion i] li, " +
                  "[class*=autocomplete i] li, [class*=autocomplete i] [class*=item i], [id*=suggest i] li";
  const VIDEOISH = "video, [data-video-id], [data-videoid], [data-video], [class*=video-card i], [class*=videocard i], " +
                   "[class*=thumbnail i][role], [class*=thumbnail i][tabindex], [class*=play-button i], [class*=playbutton i], " +
                   "[class*=big-play i], [aria-label*=play i], [title*=play i], [onclick]";
  const suggestions = new Set(deepAll(SUGGEST));
  const els = deepAll(
    "a[href], button, [role=button], [role=tab], [role=link], [role=menuitem], [role=option], [role=checkbox], [role=switch], " +
    "summary, [aria-expanded], input, textarea, select, [role=searchbox], [role=textbox], [role=combobox], [contenteditable=true], " +
    SUGGEST + ", " + VIDEOISH);
  const onScreen = [], below = [];
  const taken = [];
  const seen = new Set();
  for (const el of els) {
    if (!visible(el)) continue;
    if (taken.some((t) => t.contains(el))) continue;
    const isVideo = el.tagName === "VIDEO";
    const isField = !isVideo && el.matches("input, textarea, select, [role=searchbox], [role=textbox], [role=combobox], [contenteditable=true]");
    const type = (el.getAttribute("type") || "").toLowerCase();
    if (isField && ["hidden", "file", "image", "color", "range"].includes(type)) continue;
    const auto = (el.getAttribute("autocomplete") || "").toLowerCase();
    let text, kind, value = "";
    if (isVideo) {
      const r = el.getBoundingClientRect();
      if (r.width < 120 || r.height < 70) continue;
      kind = "video";
      text = "video player" + (cardTitle(el) ? ": " + cardTitle(el).slice(0, 60) : "");
      value = !el.paused && !el.ended && el.currentTime > 0 ? "playing" : "not playing";
    } else if (isField && !["submit", "button", "reset"].includes(type)) {
      text = fieldLabel(el);
      if (type === "password" || /cc-|one-time-code|current-password|new-password/.test(auto) ||
          SECRET.test(text + " " + (el.getAttribute("name") || "") + " " + (el.id || ""))) continue;
      const search = type === "search" || el.matches("[role=searchbox]") || /search|\bq\b|query|find/i.test(
        text + " " + (el.getAttribute("name") || "") + " " + (el.id || "")) || !!el.closest("form[role=search], [role=search]");
      kind = el.tagName === "SELECT" ? "dropdown" : type === "checkbox" || el.matches("[role=checkbox], [role=switch]") ? "checkbox"
           : type === "radio" ? "option" : search ? "searchbox" : "textbox";
      if (el.tagName === "SELECT") value = clean(el.options[el.selectedIndex]?.text || "");
      else if (kind === "checkbox" || kind === "option") value = el.checked ? "checked" : "not checked";
      else value = clean(el.value || el.innerText || "").slice(0, 40);
      if (kind === "dropdown") text += " [options: " + [...el.options].slice(0, 10).map((o) => clean(o.text)).join(" / ") + "]";
    } else {
      text = label(el);
      const heading = el.tagName === "A" && el.querySelector("h1, h2, h3, h4, [role=heading]");
      if (heading && text.length > 80) text = clean(heading.innerText);
      if (text.length > 80 && el.matches(VIDEOISH)) text = cardTitle(el) || text.slice(0, 80);
      if (!text || text.length > 100 || SECRET.test(text)) continue;
      if (/\b\d+\s*(hours?|minutes?|seconds?)\b.*\bof\b/i.test(text) || /^-?\d{1,2}:\d{2}(:\d{2})?\s*\/\s*\d{1,2}:\d{2}/.test(text) ||
          el.matches("[role=slider], [role=progressbar]")) continue;
      if (el.matches("[onclick]") && !el.matches("a, button, [role]") && !/play|video|watch/i.test(text + " " + el.className)) continue;
      const submits = el.closest("form") && el.matches("button:not([type=button]):not([type=reset]), input[type=submit]");
      kind = suggestions.has(el) ? "suggestion" : submits ? "submit" : el.matches("[role=tab]") ? "tab"
           : el.matches("summary, [aria-expanded]") ? "expand" : el.tagName === "A" ? "link"
           : /^play\b|play video|play \(icon\)/i.test(text) ? "play button" : el.matches(VIDEOISH) && !el.matches("button, [role=button]") ? "video" : "button";
    }
    const href = el.tagName === "A" ? el.href : "";
    const key = kind + "|" + text + "|" + href;
    if (seen.has(key)) continue;
    seen.add(key);
    taken.push(el);
    const s = spot(el);
    // what you can see comes first (it matches the screenshot), then what's further down the page
    (s.onScreen ? onScreen : below).push({ el, text, kind, value, ...s });
  }
  const picked = [...onScreen.slice(0, 70), ...below].slice(0, 80);
  const elements = picked.map((p, i) => {
    p.el.setAttribute("data-sill-ref", String(i + 1));
    return { ref: i + 1, kind: p.kind, label: p.text.slice(0, 100), value: p.value, x: p.x, y: p.y, onScreen: p.onScreen };
  });
  return {
    title: document.title,
    url: location.href,
    viewport: { w: innerWidth, h: innerHeight, dpr: devicePixelRatio },
    elements,
  };
}

async function clickRef(ref) {
  const find = (sel) => { const rs = [document]; for (let i = 0; i < rs.length && i < 400; i++) { const x = rs[i].querySelector(sel); if (x) return x; for (const n of rs[i].querySelectorAll("*")) if (n.shadowRoot) rs.push(n.shadowRoot); } return null; };
  const el = find(`[data-sill-ref="${ref}"]`);
  if (!el) return { error: "that item isn't on the page any more: look at the new list" };
  if (el.tagName === "VIDEO") {
    el.scrollIntoView({ block: "center" });
    const attempt = (v) => Promise.race([v.play().then(() => "ok", (e) => String(e && e.message || e)),
                                         new Promise((r) => setTimeout(() => r("timeout"), 3000))]);
    let got = await attempt(el);
    if (got !== "ok" && got !== "timeout") { el.muted = true; got = await attempt(el); }
    await new Promise((r) => setTimeout(r, 800));
    if (got !== "ok" && el.paused) return { error: "the video won't start" };
    return { clicked: "video", playing: !el.paused, muted: el.muted };
  }
  const label = (el.innerText || el.getAttribute("aria-label") || el.value || "").trim().replace(/\s+/g, " ").slice(0, 70);
  if (el.tagName === "A" && /^https?:/.test(el.href)) {
    const opensNew = el.getAttribute("target") === "_blank";
    if (opensNew || el.href.split("#")[0] !== location.href.split("#")[0]) return { href: el.href, newTab: opensNew, clicked: label };
  }
  el.scrollIntoView({ block: "center" });
  const press = () => {
    const r = el.getBoundingClientRect();
    const o = { bubbles: true, cancelable: true, composed: true, view: window, clientX: r.left + r.width / 2, clientY: r.top + r.height / 2,
                button: 0, buttons: 1, pointerId: 1, pointerType: "mouse", isPrimary: true };
    try {
      el.dispatchEvent(new PointerEvent("pointerdown", o)); el.dispatchEvent(new MouseEvent("mousedown", o));
      el.dispatchEvent(new PointerEvent("pointerup", { ...o, buttons: 0 })); el.dispatchEvent(new MouseEvent("mouseup", { ...o, buttons: 0 }));
    } catch (e) {}
    if (typeof el.click === "function") el.click(); else el.dispatchEvent(new MouseEvent("click", { ...o, buttons: 0 }));
  };
  // a click that changes NOTHING (a site still loading the feature behind the button) is tried once more
  let changes = 0;
  const watch = new MutationObserver((m) => { changes += m.length; });
  watch.observe(document.documentElement, { childList: true, subtree: true, attributes: true, characterData: true });
  const where = location.href;
  press();
  await new Promise((r) => setTimeout(r, 1500));
  const toggles = /play|pause|mute|sound|volume/i.test((el.getAttribute("aria-label") || "") + " " + (el.getAttribute("title") || "") + " " +
                                                      (el.className || "").toString() + " " + (el.innerText || ""));
  let again = false;
  if (!changes && location.href === where && el.isConnected && !toggles && el.getRootNode() === document) { again = true; press(); }
  watch.disconnect();
  return { clicked: label, again };
}

async function typeRef(ref, text, enter) {
  const find = (sel) => { const rs = [document]; for (let i = 0; i < rs.length && i < 400; i++) { const x = rs[i].querySelector(sel); if (x) return x; for (const n of rs[i].querySelectorAll("*")) if (n.shadowRoot) rs.push(n.shadowRoot); } return null; };
  const el = find(`[data-sill-ref="${ref}"]`);
  if (!el) return { error: "that item isn't on the page any more: look at the new list" };
  if (el.matches("input[type=password]")) return { error: "never types into a password field" };
  if (el.tagName === "SELECT") return { error: "that's a dropdown: use select" };
  el.scrollIntoView({ block: "center" });
  el.focus();
  if (el.isContentEditable) {
    document.execCommand("selectAll", false, null);
    document.execCommand("insertText", false, text);
  } else if ("value" in el) {
    // set the value the way a framework (React, Vue...) notices it, then tell the page it changed
    const proto = el.tagName === "TEXTAREA" ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
    const setter = Object.getOwnPropertyDescriptor(proto, "value")?.set;
    if (setter) setter.call(el, text); else el.value = text;
    el.dispatchEvent(new Event("input", { bubbles: true, composed: true }));
    el.dispatchEvent(new Event("change", { bubbles: true, composed: true }));
  } else {
    return { error: "that item doesn't take text: click it first" };
  }
  await new Promise((r) => setTimeout(r, 400));
  if (enter) {
    const opts = { key: "Enter", code: "Enter", keyCode: 13, which: 13, bubbles: true, cancelable: true, composed: true };
    const notPrevented = el.dispatchEvent(new KeyboardEvent("keydown", opts));
    el.dispatchEvent(new KeyboardEvent("keypress", opts));
    el.dispatchEvent(new KeyboardEvent("keyup", opts));
    if (notPrevented && el.form) {
      await new Promise((r) => setTimeout(r, 300));
      if (el.isConnected) { try { el.form.requestSubmit(); } catch (e) { el.form.submit(); } }
    }
  }
  return { typed: text.slice(0, 60) };
}

function selectRef(ref, text) {
  const find = (sel) => { const rs = [document]; for (let i = 0; i < rs.length && i < 400; i++) { const x = rs[i].querySelector(sel); if (x) return x; for (const n of rs[i].querySelectorAll("*")) if (n.shadowRoot) rs.push(n.shadowRoot); } return null; };
  const el = find(`[data-sill-ref="${ref}"]`);
  if (!el) return { error: "that item isn't on the page any more: look at the new list" };
  if (el.tagName !== "SELECT") return { error: "that isn't a dropdown" };
  const want = text.toLowerCase().trim();
  const opt = [...el.options].find((o) => o.text.toLowerCase().trim() === want) ||
              [...el.options].find((o) => o.text.toLowerCase().includes(want));
  if (!opt) return { error: "no option like that: " + [...el.options].slice(0, 12).map((o) => o.text.trim()).join(" / ") };
  el.value = opt.value;
  el.dispatchEvent(new Event("input", { bubbles: true }));
  el.dispatchEvent(new Event("change", { bubbles: true }));
  return { selected: opt.text.trim() };
}

function keyRef(ref, key) {
  const allowed = ["Escape", "ArrowDown", "ArrowUp", "ArrowLeft", "ArrowRight", "Tab", "PageDown", "PageUp", "Home", "End", "Enter", " ", "k"];
  if (!allowed.includes(key)) return { error: "keys allowed: " + allowed.join(", ") };
  const find = (sel) => { const rs = [document]; for (let i = 0; i < rs.length && i < 400; i++) { const x = rs[i].querySelector(sel); if (x) return x; for (const n of rs[i].querySelectorAll("*")) if (n.shadowRoot) rs.push(n.shadowRoot); } return null; };
  const el = (ref && find(`[data-sill-ref="${ref}"]`)) || document.activeElement || document.body;
  const opts = { key, code: key === " " ? "Space" : key, bubbles: true, cancelable: true, composed: true };
  el.dispatchEvent(new KeyboardEvent("keydown", opts));
  el.dispatchEvent(new KeyboardEvent("keyup", opts));
  return { pressed: key === " " ? "Space" : key };
}

function readPage() {
  const clean = (s) => (s || "").replace(/\s+/g, " ").trim();
  const shown = (el) => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  const root = document.querySelector("main") || document.querySelector("[role=main]") || document.body;
  // the page's text, line by line, without the bits of styling code some sites leave in it
  // bits of CSS some sites leave in their text ("#i9 {color: #1867DC;}"), anywhere in a line
  const css = /[#.][A-Za-z_-][\w-]*(?:[\s>+~,]*[#.][A-Za-z_-][\w-]*)*\s*\{[^{}]*:[^{}]*\}/g;
  const icons = /^(chevron_right|chevron_left|more_vert|more_horiz|share|bookmark_border|expand_more|close)$/i;
  const lines = (root.innerText || "").split("\n").map((l) => clean(l.replace(css, " ")))
    .filter((l) => l && !icons.test(l));
  const text = lines.join("\n");
  // headlines: headings and the titles of article links (news sites, blogs, search results), in page order
  const seen = new Set();
  const headlines = [];
  for (const el of root.querySelectorAll("h1, h2, h3, h4, [role=heading], article a, a[href*='/read/'], a[href*='/articles/']")) {
    const t = clean(el.innerText || el.getAttribute("aria-label") || "");
    if (t.length < 20 || t.length > 220 || seen.has(t.toLowerCase()) || !shown(el)) continue;
    if (/^(top stories|for you|following|more|see more|full coverage|local news|your briefing)$/i.test(t)) continue;
    seen.add(t.toLowerCase());
    headlines.push(t);
  }
  return { title: document.title, url: location.href, text: text.slice(0, 20000), more: text.length > 20000,
           headlines: headlines.slice(0, 200) };
}

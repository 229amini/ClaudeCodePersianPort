/* ============================================================================
   The app lock (wiki/app-lock.md, server.py AppLock, servers.py).

   A password on one tab of the window: «این رایانه», or one Linux server.
   The SERVER enforces it — while locked it answers 423 to every data route
   and holds its event stream — so nothing here is the defence; this file is
   the lock screen, the settings sheet, and the page telling its server
   "someone is here" (/api/lock/alive) while the window has the focus, the
   tab is the one in front and a key or a click came recently. When it stops
   saying so for the set seconds, the server locks itself.

   On lock, a server's page (embedded in a tab or a window of its own)
   reloads, so nothing of the conversation is left in the page's memory; it
   comes back up at the gate below. «این رایانه» cannot reload while it holds
   server tabs (they would reload with it), so it covers itself, hides every
   child of <body> that is not the tab strip, makes them inert and takes the
   keys. Its transcripts are plain files on this disk anyway (the wiki says
   what that means).

   The curtain: the moment the window loses the focus, a cover goes over
   everything (Alt+Tab and taskbar previews show nothing), before the lock
   itself, which waits for the set seconds.

   ONE FILE, BOTH EDITIONS: static/js/lock.js and static-terminal/js/lock.js
   are byte-identical. It imports only api.js.
   ========================================================================= */
"use strict";

import { api, token, remote } from "./api.js";

const FA = window.STRINGS;
const ALIVE_MS = 2000;
const HOST_STALE_MS = 6000;

const embedded = (() => {
  try {
    return window.top !== window;
  } catch (e) {
    return true;
  }
})();

let state = { enabled: false, locked: false, focus: 30, idle: 0, recovery: false, min: 4 };
let booted = false;
let release = null;          // the gate's resolve, while the page waits at it
let screen = null;
let curtain = null;
let stream = null;
let lastInput = Date.now();
let host = { present: false, idle: 0, at: 0 };   // what the window holding this tab says
let localFront = true;       // hosts.js: is «این رایانه» the tab in front?
let savedTitle = "";
const hidden = [];           // the <body> children made inert by a soft lock

function el(tag, props = {}, ...kids) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...kids.filter((k) => k != null));
  return node;
}

function fa(n) {
  return Number(n).toLocaleString("fa-IR");
}

/* One sentence for a refusal from /api/lock/* or /api/servers/lock/*. */
export function lockWhy(r) {
  if (!r) return FA.lockErr.other;
  if (r.wait > 0) return FA.lockErr.wait.replace("{n}", fa(r.wait));
  if (r.error === "short") return FA.lockErr.short.replace("{n}", fa(r.min ?? state.min));
  return FA.lockErr[r.error] ?? FA.srvErrors?.[r.error] ?? FA.lockErr.badpass;
}

const LOCK_ICON = '<svg viewBox="0 0 24 24" width="28" height="28" fill="none" stroke="currentColor" '
  + 'stroke-width="1.6" stroke-linecap="round" aria-hidden="true"><rect x="5" y="10.5" width="14" '
  + 'height="9.5" rx="2"/><path d="M8.5 10.5V7.8a3.5 3.5 0 017 0v2.7"/></svg>';

function icon() {
  const span = el("span", { className: "lock-icon" });
  span.innerHTML = LOCK_ICON;
  return span;
}

function passwordInput(label, autocomplete = "current-password") {
  const input = el("input", { type: "password", className: "login-code", dir: "auto",
                              autocomplete, spellcheck: false });
  input.setAttribute("aria-label", label);
  return input;
}

function countdown(button, line, seconds, label) {
  let left = seconds;
  button.disabled = true;
  const tick = () => {
    if (left <= 0) {
      button.disabled = false;
      button.textContent = label;
      line.hidden = true;
      return;
    }
    line.textContent = FA.lockErr.wait.replace("{n}", fa(left));
    line.hidden = false;
    left -= 1;
    setTimeout(tick, 1000);
  };
  tick();
}

/* --- the lock screen ----------------------------------------------------------
   Also hosts.js's, over a locked server's tab. UNLOCK(password) resolves to
   the server's reply; RECOVER, when given, is «این رایانه»'s recovery code
   path; NOTE is a line under the form. */
export function lockForm({ title, unlock, recover = null, note = "" }) {
  const box = el("div", { className: "lock-box" });
  const root = el("div", { className: "lock-screen", dir: "rtl" }, box);
  const showUnlock = () => {
    const pw = passwordInput(FA.lockPassword);
    const err = el("p", { className: "login-error", role: "alert", hidden: true });
    const go = el("button", { type: "submit", textContent: FA.lockOpen });
    const form = el("form", { className: "login-row" }, pw, go);
    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      if (!pw.value) return pw.focus();
      go.disabled = pw.disabled = true;
      go.textContent = FA.lockChecking;
      err.hidden = true;
      let r;
      try {
        r = await unlock(pw.value);
      } catch (x) {
        r = { ok: false, error: "other" };
      }
      pw.value = "";
      pw.disabled = false;
      go.textContent = FA.lockOpen;
      go.disabled = false;
      if (r?.ok) return;
      err.textContent = lockWhy(r);
      err.hidden = false;
      if (r?.wait > 0) countdown(go, err, r.wait, FA.lockOpen);
      pw.focus();
    });
    const kids = [icon(), el("h2", { textContent: title }),
                  el("p", { className: "meta", textContent: FA.lockAsk }), form, err];
    if (recover) {
      kids.push(el("button", { type: "button", className: "link", textContent: FA.lockForgot,
                               onclick: showRecover }));
    }
    if (note) kids.push(el("p", { className: "meta lock-note", textContent: note }));
    box.replaceChildren(...kids);
    root.focusInput = () => pw.focus();
  };
  const showRecover = () => {
    const code = el("input", { type: "text", className: "login-code", dir: "ltr",
                               autocomplete: "off", spellcheck: false,
                               placeholder: "XXXX-XXXX-XXXX-XXXX-XXXX" });
    code.setAttribute("aria-label", FA.lockCode);
    const pw = passwordInput(FA.lockNew, "new-password");
    const again = passwordInput(FA.lockAgain, "new-password");
    const err = el("p", { className: "login-error", role: "alert", hidden: true });
    const go = el("button", { type: "submit", textContent: FA.lockRecoverGo });
    const form = el("form", { className: "lock-fields" },
                    field(FA.lockCode, code), field(FA.lockNew, pw), field(FA.lockAgain, again),
                    err, el("menu", {},
                            el("button", { type: "button", className: "ghost",
                                           textContent: FA.lockBack, onclick: showUnlock }), go));
    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      if (pw.value !== again.value) {
        err.textContent = FA.lockErr.mismatch;
        err.hidden = false;
        return again.focus();
      }
      if (pw.value.length < state.min) {
        err.textContent = FA.lockErr.short.replace("{n}", fa(state.min));
        err.hidden = false;
        return pw.focus();
      }
      go.disabled = true;
      let r;
      try {
        r = await recover(code.value, pw.value);
      } catch (x) {
        r = { ok: false, error: "other" };
      }
      go.disabled = false;
      pw.value = again.value = "";
      if (!r?.ok) {
        err.textContent = r?.wait > 0 || (r?.error && r.error !== "badpass")
          ? lockWhy(r) : FA.lockErr.badcode;
        err.hidden = false;
        if (r?.wait > 0) countdown(go, err, r.wait, FA.lockRecoverGo);
        return code.focus();
      }
      showCode(box, r.recovery, () => r.done?.());
    });
    box.replaceChildren(icon(), el("h2", { textContent: FA.lockRecoverTitle }),
                        el("p", { className: "meta", textContent: FA.lockRecoverWhy }), form);
    code.focus();
  };
  showUnlock();
  return root;
}

function field(label, input) {
  return el("label", { className: "server-field" }, el("span", { textContent: label }), input);
}

/* The recovery code, once. */
function showCode(box, code, done) {
  const ok = el("button", { type: "button", textContent: FA.lockCodeDone, onclick: done });
  box.replaceChildren(
    icon(),
    el("h2", { textContent: FA.lockCodeTitle }),
    el("p", { textContent: FA.lockCodeWhy }),
    el("bdi", { className: "lock-code", dir: "ltr", textContent: code }),
    el("p", { className: "meta", textContent: FA.lockCodeOnce }),
    el("menu", {}, ok),
  );
  ok.focus();
}

/* --- this page's own lock ------------------------------------------------- */

function localNote() {
  return remote ? FA.lockRemoteForgot : "";
}

function buildScreen() {
  if (screen) return screen;
  const recover = !remote && state.recovery ? async (code, password) => {
    const r = await api("/api/lock/recover", { code, password });
    if (r.ok) {
      // Unlocked already; the stream says so a moment later. The new code
      // stays on screen until the person says they wrote it down.
      holdForCode = true;
      r.done = () => {
        holdForCode = false;
        applyLock(false);
      };
    }
    return r;
  } : null;
  screen = lockForm({
    title: remote ? FA.lockTitleServer : FA.lockTitleLocal,
    unlock: async (password) => {
      const r = await api("/api/lock/unlock", { password });
      if (r.ok) {
        await refresh();
        applyLock(false);                  // the stream says so too; this does not wait for it
      }
      return r;
    },
    recover,
    note: localNote(),
  });
  screen.id = "lock-screen";
  document.body.append(screen);
  return screen;
}

let holdForCode = false;

/* Inside a tab, the window holding it covers this with its own form when it
   has this server's key (hosts.js); a lock set from another PC is opened here. */
function showScreen() {
  buildScreen();
  if (localFront && document.hasFocus()) screen.focusInput?.();
}

function hideScreen() {
  if (!screen) return;
  screen.remove();
  screen = null;
}

/* Everything in <body> but the tab strip, its frames and the lock's own. */
function coverPage(on) {
  if (on) {
    for (const node of document.body.children) {
      if (node.id === "hosts" || node.id === "host-frames" || node.id === "lock-screen"
          || node.id === "lock-curtain" || node.inert) continue;
      node.inert = true;
      hidden.push(node);
    }
    for (const pop of document.querySelectorAll(":popover-open")) {
      if (pop.id !== "lock-curtain") pop.hidePopover();
    }
    for (const dialog of document.querySelectorAll("dialog[open]")) dialog.close();
    savedTitle = document.title;
    document.title = FA.appName;
  } else {
    for (const node of hidden.splice(0)) node.inert = false;
    if (savedTitle) document.title = savedTitle;
    savedTitle = "";
  }
  document.body.classList.toggle("pcg-locked", on);
}

function applyLock(locked) {
  if (locked && holdForCode) holdForCode = false;
  if (!locked && holdForCode) return;    // the code is still on screen
  state.locked = locked;
  if (locked && (screen || document.body.classList.contains("pcg-locked"))) {
    showScreen();                          // already locked: the stream and a click both said so
    return;
  }
  if (locked) {
    if (booted && remote) {
      // A server's page: start again at the gate, with nothing in memory.
      location.reload();
      return;
    }
    if (booted && !document.body.classList.contains("hosted")) {
      location.reload();                   // nothing else lives in this page
      return;
    }
    if (booted) coverPage(true);
    if (embedded) tellHost("locked");
    showScreen();
    return;
  }
  hideScreen();
  if (document.body.classList.contains("pcg-locked")) coverPage(false);
  if (!booted) {
    booted = true;
    release?.();
    release = null;
  }
}

function tellHost(kind) {
  const origin = location.ancestorOrigins?.[0] ?? "";
  if (/^http:\/\/127\.0\.0\.1:\d+$/.test(origin)) window.parent.postMessage({ pcg: kind }, origin);
}

function openStream() {
  if (stream) return;
  stream = new EventSource("/api/events?lock=1&t=" + encodeURIComponent(token));
  stream.onmessage = (e) => {
    let data;
    try {
      data = JSON.parse(e.data);
    } catch (x) {
      return;
    }
    if (typeof data.locked !== "boolean") return;
    refresh().then(() => applyLock(data.locked));
  };
}

async function refresh() {
  try {
    state = { ...state, ...(await api("/api/lock")) };
  } catch (e) {
    // the stream's word stands
  }
  document.body.dataset.lock = state.enabled ? "1" : "";
}

/* --- someone is here ------------------------------------------------------ */

function idleOk(now) {
  if (!state.idle) return true;
  const last = embedded ? Math.max(lastInput, now - host.idle) : lastInput;
  return now - last < state.idle * 60_000;
}

function present(now) {
  if (document.visibilityState !== "visible") return false;
  if (embedded) return host.present && now - host.at < HOST_STALE_MS;
  return document.hasFocus() && localFront;
}

function tick() {
  if (!state.enabled || state.locked) return;
  const now = Date.now();
  if (!idleOk(now)) {
    lockLocalNow();
    return;
  }
  if (present(now)) api("/api/lock/alive", {}).catch(() => {});
}

/* hosts.js, inside a tab: what the window holding it says, every 2 s. */
export function hostPresence(data) {
  host = { present: !!data.present, idle: Number(data.idle) || 0, at: Date.now() };
}

/* hosts.js, in the window: is «این رایانه» the tab in front? */
export function setLocalFront(front) {
  localFront = front;
  if (front && screen) screen.focusInput?.();
}

export function localLock() {
  return { ...state };
}

/* The tab was left, or nobody touched anything for the set minutes. */
export async function lockLocalNow() {
  if (!state.enabled || state.locked || !token) return;
  // Covered at once when the page stays (it holds server tabs); a page that
  // reloads waits for the server first, or it would come back unlocked.
  if (booted && document.body.classList.contains("hosted") && !remote) applyLock(true);
  try {
    await api("/api/lock/now", {});
  } catch (e) {
    // the server locks itself when nobody says "here"
  }
  applyLock(true);
}

/* --- the curtain ---------------------------------------------------------- */

function anyLock() {
  return state.enabled || document.body.dataset.tabLocks === "1";
}

function initCurtain() {
  if (embedded) return;
  curtain = el("div", { id: "lock-curtain", popover: "manual" }, icon());
  document.body.append(curtain);
  window.addEventListener("blur", () => {
    setTimeout(() => {
      if (!document.hasFocus() && anyLock() && !curtain.matches(":popover-open")) {
        curtain.showPopover();
      }
    }, 60);
  });
  window.addEventListener("focus", () => {
    if (curtain.matches(":popover-open")) curtain.hidePopover();
  });
}

/* --- keys while locked ----------------------------------------------------- */

function guardKeys(e) {
  if (!document.body.classList.contains("pcg-locked") && !(screen && !booted)) return;
  if (e.target?.closest?.("#lock-screen, #hosts, #lock-sheet")) return;
  if (e.ctrlKey && (e.key === "PageUp" || e.key === "PageDown")) return;
  e.stopImmediatePropagation();
  if (e.key !== "Tab") e.preventDefault();
}

/* --- the gate ---------------------------------------------------------------
   app.js awaits this before it builds anything: a locked page loads no
   conversation at all until the password is given. */
export async function lockGate(gated = true) {
  if (!token || document.body.hasAttribute("data-render-only")) return;
  try {
    state = { ...state, ...(await api("/api/lock")) };
  } catch (e) {
    return;                                // a server with no lock routes
  }
  document.body.dataset.lock = state.enabled ? "1" : "";
  for (const type of ["keydown", "pointerdown", "wheel"]) {
    window.addEventListener(type, () => { lastInput = Date.now(); }, { capture: true, passive: true });
  }
  let moved = 0;
  window.addEventListener("pointermove", () => {
    const now = Date.now();
    if (now - moved > 1000) lastInput = moved = now;
  }, { passive: true });
  window.addEventListener("keydown", guardKeys, true);
  window.addEventListener("pcg-locked", () => {
    refresh().then(() => { if (state.locked) applyLock(true); });
  });
  initCurtain();
  openStream();
  setInterval(tick, ALIVE_MS);
  if (!state.locked) {
    booted = true;
    return;
  }
  if (!gated) {                            // locked since the page was served
    location.reload();
    return;
  }
  if (embedded) tellHost("locked");
  showScreen();
  await new Promise((resolve) => { release = resolve; });
}

/* --- the settings sheet ------------------------------------------------------
   «قفل» in the sidebar foot («این رایانه») and on a server's row
   (servers.js). TARGET null is this machine. */

let sheet = null;

function getSheet() {
  if (sheet) return sheet;
  sheet = el("dialog", { id: "lock-sheet" });
  sheet.setAttribute("aria-labelledby", "lock-sheet-title");
  document.body.append(sheet);
  return sheet;
}

function paint(title, body, buttons) {
  const d = getSheet();
  d.replaceChildren(
    el("h2", { id: "lock-sheet-title", textContent: title }),
    el("div", { className: "servers-body" }, ...body),
    el("menu", {}, ...buttons),
  );
  if (!d.open) d.showModal();
}

function button(text, onClick, cls = "") {
  return el("button", { type: "button", className: cls, textContent: text, onclick: onClick });
}

function errorLine() {
  return el("p", { className: "login-error", role: "alert", hidden: true });
}

function say(line, text) {
  line.textContent = text;
  line.hidden = !text;
}

function numberInput(value, min, max) {
  const input = el("input", { type: "number", className: "login-code", dir: "ltr",
                              value: String(value) });
  input.min = min;
  input.max = max;
  return input;
}

/* The scope's calls, so one sheet serves both. */
function scopeOf(target, name) {
  if (!target) {
    return {
      title: FA.lockSheetLocal, min: () => state.min,
      read: async () => ({ ...(await api("/api/lock")), unlocked: true }),
      set: (b) => api("/api/lock/set", b),
      change: (b) => api("/api/lock/change", b),
      settings: (b) => api("/api/lock/settings", b),
      remove: (b) => api("/api/lock/remove", b),
      now: () => lockLocalNow(),
      intro: FA.lockIntroLocal,
      limit: FA.lockLimitLocal,
    };
  }
  const call = (verb, b) => api("/api/servers/lock/" + verb, { target, ...b });
  return {
    title: FA.lockSheetServer.replace("{n}", name || target), min: () => 8,
    read: async () => {
      const data = await api("/api/servers");
      const row = (data.servers ?? []).find((s) => s.target === target);
      return { enabled: !!row?.lock, focus: row?.lock?.focus ?? 30, idle: row?.lock?.idle ?? 5,
               unlocked: !!row?.unlocked };
    },
    set: (b) => call("set", b),
    change: (b) => call("change", b),
    settings: (b) => call("settings", b),
    remove: (b) => call("remove", b),
    now: () => call("now", {}).then(() => window.dispatchEvent(
      new CustomEvent("pcg-tab-locked", { detail: target }))),
    intro: FA.lockIntroServer,
    limit: FA.lockLimitServer,
  };
}

export async function openLockSheet(target = null, name = "") {
  if (!token) return;
  const scope = scopeOf(target, name);
  paint(scope.title, [el("p", { className: "meta", textContent: FA.lockChecking })],
        [button(FA.loginClose, () => sheet.close(), "ghost")]);
  let now;
  try {
    now = await scope.read();
  } catch (e) {
    now = { enabled: false };
  }
  if (now.enabled) showSettings(scope, now);
  else showSet(scope);
}

function showSet(scope) {
  const pw = passwordInput(FA.lockPassword, "new-password");
  const again = passwordInput(FA.lockAgain, "new-password");
  const focus = numberInput(30, 5, 3600);
  const idle = numberInput(5, 0, 1440);
  const err = errorLine();
  const go = button(FA.lockSetGo, async () => {
    if (pw.value.length < scope.min()) {
      say(err, FA.lockErr.short.replace("{n}", fa(scope.min())));
      return pw.focus();
    }
    if (pw.value !== again.value) {
      say(err, FA.lockErr.mismatch);
      return again.focus();
    }
    go.disabled = true;
    go.textContent = FA.lockWorking;
    say(err, "");
    let r;
    try {
      r = await scope.set({ password: pw.value, focus: Number(focus.value), idle: Number(idle.value) });
    } catch (e) {
      r = { ok: false, error: "numbers" };
    }
    go.disabled = false;
    go.textContent = FA.lockSetGo;
    if (!r.ok) return say(err, lockWhy(r));
    pw.value = again.value = "";
    await refresh();
    if (r.recovery) {
      const d = getSheet();
      const box = el("div", { className: "lock-box" });
      d.replaceChildren(box);
      showCode(box, r.recovery, () => sheet.close());
      return;
    }
    sheet.close();
  });
  paint(scope.title, [
    el("p", { textContent: scope.intro }),
    field(FA.lockPassword, pw), field(FA.lockAgain, again),
    el("p", { className: "meta", textContent: FA.lockMin.replace("{n}", fa(scope.min())) }),
    field(FA.lockFocus, focus), field(FA.lockIdle, idle),
    el("p", { className: "meta lock-note", textContent: scope.limit }),
    err,
  ], [button(FA.loginCancel, () => sheet.close(), "ghost"), go]);
  pw.focus();
}

function showSettings(scope, now) {
  const body = [el("p", { textContent: FA.lockIsOn
    .replace("{f}", fa(now.focus))
    .replace("{i}", now.idle ? FA.lockIdleMin.replace("{n}", fa(now.idle)) : FA.lockNever) })];
  if (!now.unlocked) body.push(el("p", { className: "meta", textContent: FA.lockErr.locked }));
  body.push(el("p", { className: "meta lock-note", textContent: scope.limit }));
  const acts = [button(FA.loginClose, () => sheet.close(), "ghost"),
                button(FA.lockRemove, () => showRemove(scope), "ghost")];
  if (now.unlocked) {
    acts.push(button(FA.lockTimes, () => showTimes(scope, now), "ghost"),
              button(FA.lockChange, () => showChange(scope), "ghost"),
              button(FA.lockNow, () => { sheet.close(); scope.now(); }));
  }
  paint(scope.title, body, acts);
}

function showTimes(scope, now) {
  const focus = numberInput(now.focus, 5, 3600);
  const idle = numberInput(now.idle, 0, 1440);
  const err = errorLine();
  const go = button(FA.srvSave, async () => {
    let r;
    try {
      r = await scope.settings({ focus: Number(focus.value), idle: Number(idle.value) });
    } catch (e) {
      r = { ok: false, error: "numbers" };
    }
    if (!r.ok) return say(err, lockWhy(r));
    await refresh();
    sheet.close();
  });
  paint(scope.title, [field(FA.lockFocus, focus), field(FA.lockIdle, idle), err],
        [button(FA.loginCancel, () => openAgain(scope), "ghost"), go]);
  focus.focus();
}

function showChange(scope) {
  const old = passwordInput(FA.lockOld);
  const pw = passwordInput(FA.lockNew, "new-password");
  const again = passwordInput(FA.lockAgain, "new-password");
  const err = errorLine();
  const go = button(FA.lockChange, async () => {
    if (pw.value.length < scope.min()) {
      say(err, FA.lockErr.short.replace("{n}", fa(scope.min())));
      return pw.focus();
    }
    if (pw.value !== again.value) {
      say(err, FA.lockErr.mismatch);
      return again.focus();
    }
    go.disabled = true;
    let r;
    try {
      r = await scope.change({ old: old.value, new: pw.value });
    } catch (e) {
      r = { ok: false, error: "other" };
    }
    go.disabled = false;
    old.value = pw.value = again.value = "";
    if (!r.ok) return say(err, lockWhy(r));
    sheet.close();
  });
  paint(scope.title, [field(FA.lockOld, old), field(FA.lockNew, pw), field(FA.lockAgain, again), err],
        [button(FA.loginCancel, () => openAgain(scope), "ghost"), go]);
  old.focus();
}

function showRemove(scope) {
  const pw = passwordInput(FA.lockPassword);
  const err = errorLine();
  const go = button(FA.lockRemove, async () => {
    go.disabled = true;
    go.textContent = FA.lockWorking;
    let r;
    try {
      r = await scope.remove({ password: pw.value });
    } catch (e) {
      r = { ok: false, error: "other" };
    }
    go.disabled = false;
    go.textContent = FA.lockRemove;
    pw.value = "";
    if (!r.ok) return say(err, lockWhy(r));
    await refresh();
    sheet.close();
  });
  paint(scope.title, [el("p", { textContent: FA.lockRemoveWhy }), field(FA.lockPassword, pw), err],
        [button(FA.loginCancel, () => openAgain(scope), "ghost"), go]);
  pw.focus();
}

function openAgain(scope) {
  scope.read().then((now) => showSettings(scope, now)).catch(() => sheet.close());
}

/* The sidebar's «قفل» entry: this machine's lock. */
export function initLockEntry() {
  const entry = document.getElementById("btn-lock");
  if (!entry) return;
  document.getElementById("btn-lock-label").textContent = FA.sideLock;
  entry.title = FA.sideLock;
  entry.hidden = !token || remote;
  entry.addEventListener("click", () => openLockSheet(null));
}

/* ============================================================================
   «نسخهٔ تازه»: the app's own update, offered and installed from the window
   (server.py UPDATER, updater.py, wiki/updater.md).

   The server looks for a release by itself and this module only asks IT. A
   corner card says what is new; nothing is downloaded before «نصب کن». The
   install then: download, wait for running conversations to finish, swap, and
   the same window reloads into the new version. If the new version does not
   start, the helper has put the old one back and the card says so.

   Imports api.js and hosts.js (the link to the release notes) only.
   ========================================================================= */
"use strict";

import { api, token } from "./api.js";
import { openLink } from "./hosts.js";

const FA = window.STRINGS;
const faNum = (n) => Number(n).toLocaleString("fa-IR", { useGrouping: false });
const faVersion = (v) => String(v).split(".").map(faNum).join(".");
const FIRST_LOOK = 25000;          // the server's own first check is at 20 s
const LOOK_EVERY = 30 * 60 * 1000;
const RESTART_WAIT = 120000;
const MEMO = "pcg-update";         // survives the reload, dies with the window

let box = null;
let later = "";                    // «بعداً»: this version, until the next launch
let watching = false;
const listeners = new Set();       // the settings page's row

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function el(tag, cls, text) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text !== undefined) node.textContent = text;
  return node;
}

function card(...children) {
  if (!box) {
    box = el("section", "hb-notice up-notice");
    box.dir = "rtl";
    box.setAttribute("role", "status");
  }
  box.replaceChildren(...children);
  if (!box.isConnected) document.body.append(box);
}

function drop() {
  box?.remove();
}

function actions(...pairs) {
  const row = el("div", "hb-actions");
  for (const [text, run, ghost] of pairs) {
    const b = el("button", ghost ? "ghost" : "", text);
    b.type = "button";
    b.addEventListener("click", run);
    row.append(b);
  }
  return row;
}

function offer(state) {
  const parts = [el("p", "up-title", FA.upTitle.replace("{v}", faVersion(state.available)))];
  if (state.notes?.length) {
    const list = el("ul", "up-notes");
    for (const note of state.notes) {
      const item = el("li", "", note);
      item.dir = "auto";
      list.append(item);
    }
    parts.push(list);
  }
  parts.push(el("p", "up-hint", state.setup ? FA.upNeedsSetup : FA.upHint));
  const notNow = [FA.upLater, () => { later = state.available; drop(); }, true];
  const notes = [FA.upNotes, () => openLink(state.page), true];
  parts.push(state.setup
    ? actions([FA.upOpenPage, () => openLink(state.page)], notNow)
    : actions([FA.upInstall, install], notNow, notes));
  card(...parts);
}

function failed(state, text) {
  card(el("p", "up-title", FA.upFailedTitle), el("p", "", text),
       actions([FA.upRetry, install], [FA.upOpenPage, () => openLink(state.page), true],
               [FA.upLater, () => { later = state.available; drop(); }, true]));
}

async function install() {
  let state;
  try {
    state = await api("/api/update/install", {});
  } catch (err) {
    return;
  }
  watch(state);
}

/* Follow one install to its end. */
async function watch(state) {
  if (watching) return;
  watching = true;
  try {
    while (state.phase === "downloading" || state.phase === "waiting") {
      if (state.phase === "waiting") {
        card(el("p", "up-title", FA.upWaiting), el("p", "up-hint", FA.upWaitingHint),
             actions([FA.upCancel, () => api("/api/update/cancel", {}).catch(() => {}), true]));
      } else {
        const bar = el("progress", "up-bar");
        bar.max = 100;
        bar.value = state.progress;
        card(el("p", "up-title", FA.upDownloading.replace("{n}", faNum(state.progress))), bar);
      }
      await sleep(700);
      state = await api("/api/update");
    }
    if (state.phase === "restarting") return await restart(state);
    if (state.error) failed(state, FA.upErrors[state.error] ?? FA.upErrors.download);
    else if (state.available && state.available !== later) offer(state);
    else drop();
  } catch (err) {
    // The server went between two looks: that is what a restart looks like.
    await restart(state);
  } finally {
    watching = false;
  }
}

/* The server is being replaced. The new one takes the same port and token, so
   a reload of this very page is the whole reconnection. */
async function restart(state) {
  card(el("p", "up-title", FA.upRestarting), el("p", "up-hint", FA.upRestartingHint));
  try {
    sessionStorage.setItem(MEMO, JSON.stringify({ from: state.current, to: state.available }));
  } catch (err) { /* no storage: the reload just says nothing */ }
  const until = Date.now() + RESTART_WAIT;
  let gone = false;
  while (Date.now() < until) {
    await sleep(500);
    try {
      const res = await fetch("/api/update?t=" + encodeURIComponent(token));
      // 423: the new server is up and locked, which is up.
      if (res.status === 423) return location.reload();
      const now = await res.json();
      if (gone || now.current !== state.current) return location.reload();
      if (now.phase === "idle") {
        drop();
        return void failed(now, FA.upErrors[now.error] ?? FA.upErrors.start);
      }
    } catch (err) {
      gone = true;
    }
  }
  card(el("p", "up-title", FA.upLost), el("p", "", FA.upLostHint));
}

/* After the reload: did it take? */
function report(state) {
  let memo = null;
  try {
    memo = JSON.parse(sessionStorage.getItem(MEMO) ?? "null");
    sessionStorage.removeItem(MEMO);
  } catch (err) { /* nothing to report */ }
  if (!memo) return false;
  if (state.current === memo.to) {
    card(el("p", "up-title", FA.upDone.replace("{v}", faVersion(memo.to))),
         actions([FA.upOk, drop], [FA.upNotes, () => openLink(state.page), true]));
  } else {
    later = memo.to;
    card(el("p", "up-title", FA.upFailedTitle),
         el("p", "", FA.upRolledBack.replace("{v}", faVersion(state.current))),
         actions([FA.upOk, drop], [FA.upOpenPage, () => openLink(state.page), true]));
  }
  return true;
}

function tell(state) {
  for (const fn of listeners) fn(state);
}

async function look(first = false) {
  let state;
  try {
    state = await api("/api/update");
  } catch (err) {
    return;
  }
  if (!state?.supported) return;
  tell(state);
  if (first && report(state)) return;
  if (state.phase !== "idle" && state.phase !== "checking") return void watch(state);
  if (state.available && state.available !== later && !watching) offer(state);
}

export function initUpdate() {
  if (!token || document.body.hasAttribute("data-render-only")) return;
  look(true);
  setTimeout(look, FIRST_LOOK);
  setInterval(look, LOOK_EVERY);
}

/* The settings page's «الان بررسی کن» and the line beside it. */
export function updateRow() {
  const row = el("div", "up-row");
  row.hidden = true;               // a dev run and a remote server have no updater
  const b = el("button", "ch-back set-open", FA.upCheckNow);
  b.type = "button";
  const say = el("span", "set-hint");
  say.setAttribute("role", "status");
  row.append(b, say);
  const paint = (state) => {
    row.hidden = !state.supported;
    say.textContent = state.error === "check" ? FA.upCheckFailed
      : state.available ? FA.upFound.replace("{v}", faVersion(state.available))
      : state.checkedAt ? FA.upNewest.replace("{v}", faVersion(state.current))
      : FA.upCurrent.replace("{v}", faVersion(state.current));
  };
  listeners.add(paint);
  b.addEventListener("click", async () => {
    b.disabled = true;
    say.textContent = FA.upChecking;
    try {
      const state = await api("/api/update/check", {});
      later = "";
      tell(state);
      if (state.available && !watching) offer(state);
    } catch (err) {
      say.textContent = FA.upCheckFailed;
    } finally {
      b.disabled = false;
    }
  });
  return row;
}

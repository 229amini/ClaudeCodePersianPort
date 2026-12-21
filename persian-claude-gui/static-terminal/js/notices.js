/* ============================================================================
   The notification centre: the bell, and the sidebar's «اولویت» view.

   With up to six conversations running, "which one needs me?" is the question
   the window has to answer without being asked. A notice is made when a turn
   ends, fails, or stops to ask permission in a conversation the reader is NOT
   looking at; the bell counts the unread ones.

   The bell does not open a floating panel. As in Codex's Activity view
   (CODEX-REFERENCE.md §1, user decision 2026-12-21) it turns the sidebar's
   list into ONE list of the conversations that want something, most urgent
   first: waiting on you, failed, answered while you were elsewhere, working.
   One row per conversation, never a notice and a state row saying the same
   thing twice. The bell again (or Esc, or Alt+B) gives the list back.

   Window memory only (cap 50): a notice is about something that happened
   while this window was open. A reload does not bring them back, and a
   replayed event never makes one (wiki/frontend-modules.md, "A reload
   RE-RENDERS every finished turn").

   Everything it needs from the grid comes through the bridge app.js hands in:
   app.js is the entry module and nothing may import it. The open
   conversations' states come from chrome.js, which says when they change with
   a `pcg:tabs` event on document.
   ========================================================================= */

import { relWhen, openTabStates, kebabMenu, nextWaiting } from "./chrome.js";

const FA = window.STRINGS;
const CAP = 50;
// Most urgent first; also the filter menu's order after «همه».
const ORDER = ["waiting", "error", "ready", "running"];
const KIND_STATE = { needs: "waiting", failed: "error", done: "ready" };
const ICON_FILTER = '<svg viewBox="0 0 24 24" width="16" height="16" fill="none" '
  + 'stroke="currentColor" stroke-width="1.8" stroke-linecap="round" aria-hidden="true">'
  + '<path d="M4 7h9M17 7h3M4 17h3M11 17h9"/><circle cx="15" cy="7" r="2"/>'
  + '<circle cx="9" cy="17" r="2"/></svg>';
const ICON_CALM = '<svg viewBox="0 0 24 24" width="16" height="16" fill="none" '
  + 'stroke="currentColor" stroke-width="2.2" stroke-linecap="round" '
  + 'stroke-linejoin="round" aria-hidden="true"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg>';

let bridge = null;
let bell = null;
let count = null;
let sidebar = null;
let view = null;
let list = null;
let allRead = null;
let chip = null;
let next = null;
let filter = "all";
let railed = false;          // the bell widened a collapsed sidebar to show this
let ticker = 0;
let notices = [];            // newest first
let seq = 0;

const el = (tag, cls, text) => {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text != null) n.textContent = text;
  return n;
};
const fa = (n) => n.toLocaleString("fa-IR");

export function initNotices(b) {
  bridge = b;
  bell = document.getElementById("btn-bell");
  sidebar = document.getElementById("sidebar");
  const scroll = sidebar?.querySelector(".side-scroll");
  if (!bell || !scroll) return;          // spec-test.html has no sidebar
  count = bell.querySelector(".bell-count");

  view = el("section", "act-view");
  view.id = "side-activity";
  view.hidden = true;
  view.setAttribute("aria-labelledby", "act-heading");

  const head = el("div", "act-head");
  const heading = el("h2", "act-heading", FA.activityTitle);
  heading.id = "act-heading";
  heading.tabIndex = -1;
  // The filter in force, said beside the heading so an emptier list is never
  // a mystery; pressing it goes back to «همه».
  chip = el("button", "act-chip");
  chip.type = "button";
  chip.hidden = true;
  chip.addEventListener("click", () => setFilter("all"));
  allRead = el("button", "act-allread", FA.noticesAllRead);
  allRead.type = "button";
  allRead.addEventListener("click", () => {
    for (const n of notices) n.read = true;
    paint();
  });
  const filterBtn = el("button", "act-filter");
  filterBtn.type = "button";
  filterBtn.innerHTML = ICON_FILTER;
  filterBtn.title = FA.activityFilterTitle;
  filterBtn.setAttribute("aria-label", FA.activityFilterTitle);
  const menu = kebabMenu(filterItems, filterBtn)[1];
  head.append(heading, chip, allRead, filterBtn, menu);

  list = el("div", "act-list");
  // The key that does this from anywhere, as a button that does it here.
  next = el("button", "act-next");
  next.type = "button";
  const kbd = el("kbd", null, FA.activityNextKey);
  kbd.dir = "ltr";
  next.append(FA.activityNext + " ", kbd);
  next.addEventListener("click", () => nextWaiting());
  view.append(head, list, next);
  scroll.append(view);

  view.addEventListener("keydown", (e) => {
    if (e.key !== "Escape" || e.defaultPrevented) return;
    e.preventDefault();
    closeView();
    bell.focus();
  });
  bell.setAttribute("aria-controls", view.id);
  bell.setAttribute("aria-pressed", "false");
  bell.addEventListener("click", togglePanel);
  document.addEventListener("pcg:tabs", () => { if (isOpen()) paint(); });
  paint();
}

function isOpen() {
  return !!view && !view.hidden;
}

/* The bell, and Alt+B. Named for what it used to open; app.js binds it. */
export function togglePanel() {
  if (!view) return;
  if (isOpen()) {
    closeView();
    return;
  }
  // The 48px rail has no room for a title: widen it, and put it back after.
  if (document.body.classList.contains("rail")) {
    document.getElementById("btn-rail")?.click();
    railed = true;
  }
  sidebar.dataset.view = "activity";
  view.hidden = false;
  bell.setAttribute("aria-pressed", "true");
  paint();
  ticker = setInterval(paint, 30_000);   // «۴ دقیقه پیش» keeps up
  (list.querySelector("button:not(:disabled)") ?? view.querySelector("#act-heading")).focus();
}

function closeView() {
  delete sidebar.dataset.view;
  view.hidden = true;
  bell.setAttribute("aria-pressed", "false");
  clearInterval(ticker);
  if (railed && !document.body.classList.contains("rail")) {
    document.getElementById("btn-rail")?.click();
  }
  railed = false;
  paint();
}

function setFilter(key) {
  filter = key;
  paint();
}

function filterItems() {
  const keys = ["all", ...ORDER];
  return keys.map((key) => ({
    icon: key === filter
      ? '<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" '
        + 'stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
        + '<path d="M5 12.5l4.5 4.5L19 7.5"/></svg>'
      : '<svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true"></svg>',
    text: FA.activityFilter[key],
    checked: key === filter,
    run: () => setFilter(key),
  }));
}

/* `kind`: "done" | "needs" | "failed". Called by app.js, which has already
   decided the reader is not looking at this conversation. */
export function pushNotice(tab, kind, title) {
  // One live "needs" per conversation: a second permission request while the
  // first notice is unread is the same news.
  if (kind === "needs" && notices.some((n) => n.tab === tab && n.kind === "needs" && !n.read)) {
    return;
  }
  notices.unshift({ id: ++seq, tab, kind, title, at: Date.now() / 1000, read: false });
  notices.length = Math.min(notices.length, CAP);
  paint();
}

/* The reader is looking at this conversation now. */
export function markRead(tab) {
  let changed = false;
  for (const n of notices) {
    if (n.tab === tab && !n.read) {
      n.read = true;
      changed = true;
    }
  }
  if (changed) paint();
}

export function unreadNotices() {
  return notices.filter((n) => !n.read).length;
}

/* One item per conversation that wants something. An open conversation's
   state is what chrome.js says it is now; one that is quiet now but answered
   or failed while you were elsewhere is «ready» / «error» until read. A closed
   conversation's unread notice stays, drawn disabled. */
function items() {
  const out = [];
  const seen = new Set();
  const latest = (tab) => notices.find((n) => n.tab === tab && !n.read);
  for (const t of openTabStates()) {
    seen.add(t.tab);
    const n = latest(t.tab);
    let state = t.status === "idle" ? "" : t.status;
    if (!state && n && n.kind !== "needs") state = KIND_STATE[n.kind];
    if (!state) continue;
    out.push({ tab: t.tab, state, title: bridge.title(t.tab) || n?.title || FA.tabFresh,
               project: t.project, path: t.cwd, at: n?.at ?? 0, unread: !!n, alive: true });
  }
  for (const n of notices) {
    if (n.read || seen.has(n.tab)) continue;
    seen.add(n.tab);
    const alive = bridge.alive(n.tab);
    out.push({ tab: n.tab, state: KIND_STATE[n.kind], title: (alive && bridge.title(n.tab)) || n.title,
               project: "", path: "", at: n.at, unread: true, alive });
  }
  return out;
}

function paint() {
  if (!bell) return;
  const unread = notices.filter((n) => !n.read);
  count.hidden = !unread.length;
  count.textContent = fa(unread.length);
  bell.classList.toggle("needs", unread.some((n) => n.kind === "needs"));
  const word = isOpen() ? FA.activityBack
    : unread.length ? FA.bellUnread.replace("{n}", fa(unread.length)) : FA.bellTitle;
  bell.title = word;
  bell.setAttribute("aria-label", word);
  if (!isOpen()) return;

  const all = items();
  allRead.hidden = !unread.length;
  chip.hidden = filter === "all";
  chip.textContent = filter === "all" ? "" : FA.activityFilter[filter] + " ×";
  chip.title = FA.activityShowAll;
  next.hidden = !all.some((i) => i.state === "waiting" && i.alive);

  const shown = filter === "all" ? all : all.filter((i) => i.state === filter);
  // Keep the keyboard where it was across a repaint.
  const had = view.contains(document.activeElement) && document.activeElement.dataset.tab;
  list.replaceChildren();
  if (!shown.length) {
    list.append(empty(all.length > 0));
    return;
  }
  for (const state of ORDER) {
    const group = shown.filter((i) => i.state === state).sort((a, b) => b.at - a.at);
    if (!group.length) continue;
    const h = el("h3", "act-group", FA.activityFilter[state]);
    h.dataset.state = state;
    h.append(el("span", "count-pill", fa(group.length)));
    const ul = el("ul", "act-rows");
    for (const it of group) ul.append(row(it));
    list.append(h, ul);
  }
  if (had) list.querySelector(`button[data-tab="${CSS.escape(had)}"]`)?.focus();
}

function row(it) {
  const li = el("li");
  const b = el("button", "act-item" + (it.unread ? " unread" : ""));
  b.type = "button";
  b.dataset.state = it.state;
  b.dataset.tab = it.tab;
  const dot = el("span", "act-dot");
  dot.dataset.state = it.state;
  dot.setAttribute("role", "img");
  dot.setAttribute("aria-label", FA.activityFilter[it.state]);
  const title = el("bdi", "act-title", it.title);
  title.setAttribute("dir", "auto");
  const when = el("span", "act-when", it.at ? relWhen(it.at) : "");
  // A display name, not a path (chrome.js projectChip): Persian as often as
  // not, so it takes its own direction; the path is the tooltip.
  // The line keeps the row's direction (so a Latin name still starts under
  // the title); the name inside is isolated in its own.
  const meta = el("span", "act-meta");
  const name = el("bdi", null, it.alive ? it.project : FA.noticeClosed);
  name.setAttribute("dir", "auto");
  if (name.textContent) meta.append(name);
  b.append(dot, title, when, meta);
  if (it.path) b.title = it.path;
  // A conversation that was closed is still news, but there is nowhere to go.
  b.disabled = !it.alive;
  b.addEventListener("click", () => {
    for (const n of notices) if (n.tab === it.tab) n.read = true;
    bridge.jump(it.tab);
    paint();
  });
  li.append(b);
  return li;
}

function empty(filtered) {
  const box = el("div", "act-empty");
  const icon = el("span", "act-empty-icon");
  icon.innerHTML = ICON_CALM;
  if (filtered) {
    const p = el("p", "act-empty-line", FA.activityFilterEmpty);
    const all = el("button", "act-showall", FA.activityShowAll);
    all.type = "button";
    all.addEventListener("click", () => setFilter("all"));
    box.append(icon, p, all);
    return box;
  }
  box.append(icon, el("p", "act-empty-line", FA.activityEmpty),
             el("p", "act-empty-why", FA.activityEmptyWhy));
  return box;
}

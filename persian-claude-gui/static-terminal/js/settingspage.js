/* ============================================================================
   THE SETTINGS PAGE and its keyboard-shortcuts list (CLAUDE-2-REFERENCE.md §0
   and §3 items 4-6: the Desktop app's Settings → Code / Appearance /
   Notifications, and its Ctrl+/ shortcuts page). A full-stage view over the
   grid, the new-session page's shape: the conversations keep running under it.

   Every control writes a setting (settings.js → server.py ui-settings.json),
   so a choice survives a relaunch, and every control is drawn FROM the setting
   so it can never show a value that is not in force.

   The shortcuts list is the window's own keys, in Persian. It lists; it does
   not rebind (CLAUDE-2-REFERENCE.md §3 item 5 leaves rebinding for later), so
   there is no «changed» filter - nothing can be changed yet.

   Imported by app.js only; its body does no work at evaluation time.
   ========================================================================= */
"use strict";

import { updateRow } from "./update.js";
import { setSetting, onSetting } from "./settings.js";

const FA = window.STRINGS;

/* [group, [[keys, what]...]]. Keys are drawn LTR in <kbd>; `what` is Persian.
   The source of truth for each chord is wiki/tui-keys.md; this is the list a
   person reads, so it says what a key does, not which binding it mirrors. */
function shortcutGroups() {
  const K = FA.keysList;
  return [
    [K.general, [
      ["Ctrl+K", K.palette],
      ["Ctrl+/", K.shortcuts],
      ["Ctrl+,", K.settings],
      ["Alt+N", K.newSession],
      ["Alt+J", K.nextWaiting],
      ["Ctrl+1 … Ctrl+9", K.jumpN],
      ["Alt+Shift+T", K.reopen],
      ["Alt+B", K.bell],
      ["Alt+A", K.activity],
      ["Alt+.", K.sidePanel],
      ["Ctrl+= / Ctrl+- / Ctrl+0", K.zoom],
    ]],
    [K.panes, [
      ["Alt+1 … Alt+4", K.focusN],
      ["Alt+← → ↑ ↓", K.nearest],
      ["Alt+] / Alt+[", K.nextPane],
      ["Alt+Enter", K.zoomPane],
      ["Alt+=", K.equalize],
    ]],
    [K.composer, [
      ["Enter", K.send],
      ["Shift+Enter", K.newline],
      ["Ctrl+Enter", K.sendLater],
      ["Shift+Space", K.zwnj],
      ["↑ / ↓", K.history],
      ["Ctrl+R", K.historySearch],
      ["Ctrl+L", K.clearInput],
      ["Ctrl+G", K.editor],
      ["/", K.slash],
      ["@", K.mention],
      ["!", K.shell],
      ["?", K.help],
    ]],
    [K.conversation, [
      ["Esc", K.stop],
      ["Shift+Tab", K.mode],
      ["Alt+P", K.model],
      ["Ctrl+O", K.expand],
      ["Alt+T", K.thinking],
      ["Ctrl+T", K.todos],
      ["Ctrl+Alt+F", K.focus],
    ]],
    [K.approval, [
      ["1 / 2 / 3", K.pickN],
      ["Enter", K.pickRow],
      ["Esc", K.deny],
      ["Shift+Tab", K.approveNote],
    ]],
    [K.menus, [
      ["P / U / R / C / M", K.rowKeys],
      ["↑ / ↓", K.menuWalk],
    ]],
  ];
}

const fold = (s) => String(s ?? "").toLowerCase()
  .replace(/ي/g, "ی").replace(/ك/g, "ک").replace(/‌/g, "");

let root = null;
let shortcutsBox = null;
let searchField = null;
let returnFocus = null;

export function settingsOpen() {
  return !!root && !root.hidden;
}

export function closeSettings() {
  if (!settingsOpen()) return;
  root.hidden = true;
  document.getElementById("stage")?.classList.remove("settings-open");
  returnFocus?.focus?.();
}

/* `at`: "shortcuts" opens the page at the list with its search field focused
   (Ctrl+/); anything else at the top (Ctrl+, and the sidebar's button). */
export function openSettings(at = "") {
  if (!root) return;
  if (!settingsOpen()) returnFocus = document.activeElement;
  root.hidden = false;
  document.getElementById("stage")?.classList.add("settings-open");
  // The access rows follow their sidebar entries' `hidden` (no lock on a
  // remote server, no servers on one) as it is NOW.
  for (const row of root.querySelectorAll("[data-entry]")) {
    row.hidden = !!document.getElementById(row.dataset.entry)?.hidden;
  }
  if (at === "shortcuts") {
    showCat("keys");
    searchField.value = "";
    paintShortcuts();
    searchField.focus();
  } else {
    if (CATS.includes(at)) showCat(at);
    root.scrollTop = 0;
    nav.querySelector('[aria-current="true"]')?.focus();
  }
}

/* A segmented control bound to one setting: the pressed cell is the value in
   force, and pressing another one writes it. */
function seg(key, options) {
  const box = document.createElement("div");
  box.className = "ns-seg";
  box.setAttribute("role", "group");
  const cells = options.map(([value, text]) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "ns-opt";
    btn.textContent = text;
    btn.addEventListener("click", () => setSetting(key, value));
    box.append(btn);
    return [value, btn];
  });
  onSetting(key, (now) => {
    for (const [value, btn] of cells) btn.setAttribute("aria-pressed", String(value === now));
  });
  return box;
}

/* A switch: one checkbox, its sentence beside it. */
function toggle(key, text) {
  const row = document.createElement("label");
  row.className = "set-switch";
  const box = document.createElement("input");
  box.type = "checkbox";
  box.addEventListener("change", () => setSetting(key, box.checked));
  onSetting(key, (now) => { box.checked = !!now; });
  const words = document.createElement("span");
  words.setAttribute("dir", "auto");
  words.textContent = text;
  row.append(box, words);
  return row;
}

function field(name, control, hint = "") {
  const row = document.createElement("div");
  row.className = "ns-field";
  const label = document.createElement("span");
  label.className = "ns-label";
  label.textContent = name;
  const right = document.createElement("div");
  right.className = "set-control";
  right.append(control);
  if (hint) {
    const p = document.createElement("p");
    p.className = "set-hint";
    p.setAttribute("dir", "auto");
    p.textContent = hint;
    right.append(p);
  }
  row.append(label, right);
  return row;
}

function heading(text, id = "") {
  const h = document.createElement("h3");
  h.className = "set-head";
  if (id) h.id = id;
  h.textContent = text;
  return h;
}

function paintShortcuts() {
  const q = fold(searchField.value.trim());
  const list = shortcutsBox.querySelector(".set-keys");
  list.replaceChildren();
  let shown = 0;
  for (const [group, rows] of shortcutGroups()) {
    const hits = rows.filter(([keys, what]) => !q || fold(keys).includes(q)
                                               || fold(what).includes(q) || fold(group).includes(q));
    if (!hits.length) continue;
    const h = document.createElement("h4");
    h.className = "set-keys-group";
    h.textContent = group;
    list.append(h);
    for (const [keys, what] of hits) {
      const row = document.createElement("div");
      row.className = "set-key-row";
      const words = document.createElement("span");
      words.setAttribute("dir", "auto");
      words.textContent = what;
      const kbd = document.createElement("kbd");
      kbd.setAttribute("dir", "ltr");
      kbd.textContent = keys;
      row.append(words, kbd);
      list.append(row);
      shown += 1;
    }
  }
  if (!shown) {
    const p = document.createElement("p");
    p.className = "set-hint";
    p.textContent = FA.keysNoMatch;
    list.append(p);
  }
}

/* The page's categories (Claude Desktop's and Codex's Settings: one list of
   categories at the start side, one category's controls beside it). `cat` is
   the one on screen; a reopen comes back to it. */
const CATS = ["general", "look", "notify", "keys", "access"];
let cat = "general";
let nav = null;
const panes = new Map();

function showCat(key) {
  cat = CATS.includes(key) ? key : "general";
  for (const [k, pane] of panes) pane.hidden = k !== cat;
  for (const b of nav.children) b.setAttribute("aria-current", String(b.dataset.cat === cat));
}

/* «حساب و دسترسی»: the accounts, servers and lock sheets are their own
   modules' (login.js, servers.js, lock.js). A row here presses the account
   menu's entry for it, so it opens exactly what that entry opens, and it is
   drawn only while that entry would be (its `hidden` is the module's rule). */
function sheetRow(entryId, text, hint) {
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = "ch-back set-open";
  btn.textContent = text;
  btn.addEventListener("click", () => {
    closeSettings();
    document.getElementById(entryId)?.click();
  });
  const row = field(text, btn, hint);
  row.dataset.entry = entryId;
  return row;
}

export function initSettingsPage() {
  root = document.getElementById("settings-page");
  if (!root) return;
  const card = document.createElement("div");
  card.className = "ns-card set-card";
  const top = document.createElement("div");
  top.className = "set-top";
  const title = document.createElement("h2");
  title.className = "ns-title";
  title.textContent = FA.settingsTitle;
  const close = document.createElement("button");
  close.type = "button";
  close.className = "ch-back";
  close.textContent = FA.settingsClose;
  close.addEventListener("click", closeSettings);
  top.append(title, close);
  card.append(top);

  const body = document.createElement("div");
  body.className = "set-body";
  nav = document.createElement("nav");
  nav.className = "set-nav";
  nav.setAttribute("aria-label", FA.settingsTitle);
  const content = document.createElement("div");
  content.className = "set-content";
  for (const key of CATS) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "set-cat";
    b.dataset.cat = key;
    b.textContent = FA.setCats[key];
    b.addEventListener("click", () => showCat(key));
    nav.append(b);
    const pane = document.createElement("section");
    pane.className = "set-pane";
    pane.dataset.cat = key;
    pane.setAttribute("aria-label", FA.setCats[key]);
    panes.set(key, pane);
    content.append(pane);
  }
  // Up/Down walk the categories and show each, the way a list of tabs does.
  nav.addEventListener("keydown", (e) => {
    const list = [...nav.children];
    const at = list.indexOf(document.activeElement);
    const to = { ArrowDown: at + 1, ArrowUp: at - 1 }[e.key];
    if (to === undefined || at < 0) return;
    e.preventDefault();
    const next = list[(to + list.length) % list.length];
    next.focus();
    showCat(next.dataset.cat);
  });
  body.append(nav, content);
  card.append(body);
  const P = (key) => panes.get(key);

  P("look").append(heading(FA.setView));
  P("look").append(field(FA.setViewMode, seg("view.mode", [
    ["normal", FA.viewModes.normal], ["focus", FA.viewModes.focus],
    ["thinking", FA.viewModes.thinking], ["verbose", FA.viewModes.verbose],
  ]), FA.setViewModeHint));
  P("look").append(field(FA.setLook, seg("view.look", [
    ["desktop", FA.looks.desktop], ["classic", FA.looks.classic],
  ]), FA.setLookHint));
  P("look").append(field(FA.setWidth, seg("view.width", [
    ["narrow", FA.widths.narrow], ["medium", FA.widths.medium],
    ["wide", FA.widths.wide], ["full", FA.widths.full],
  ])));

  P("general").append(heading(FA.setSidebar));
  P("general").append(field(FA.groupByTitle, seg("sidebar.group", [
    ["folder", FA.groupByFolder], ["none", FA.groupByNone],
  ])));
  P("general").append(field(FA.sortByTitle, seg("sidebar.sort", [
    ["recent", FA.sortRecent], ["name", FA.sortName],
  ])));

  P("general").append(heading(FA.setKeyboard));
  P("general").append(field(FA.setEnter, seg("keys.enterNewline", [
    [false, FA.enterSends], [true, FA.enterNewline],
  ]), FA.setEnterHint));
  P("general").append(field(FA.setSuggest, toggle("composer.suggest", FA.suggestSwitch),
                            FA.setSuggestHint));

  P("notify").append(heading(FA.setNotify));
  const notify = document.createElement("div");
  notify.className = "set-switches";
  notify.append(
    toggle("notify.done", FA.notifyDone),
    toggle("notify.needs", FA.notifyNeeds),
    toggle("notify.failed", FA.notifyFailed),
    toggle("notify.flash", FA.notifyFlash),
  );
  P("notify").append(field(FA.setNotifyWhat, notify));

  P("general").append(heading(FA.setStop));
  P("general").append(field(FA.setStopWhat, toggle("stop.background", FA.stopBackground)));

  // Claude Desktop's «Auto-continue when limits reset» (server.py wall.autoContinue).
  P("general").append(heading(FA.setWall));
  P("general").append(field(FA.setWallWhat, toggle("wall.autoContinue", FA.wallAutoContinue)));

  // The usage heartbeat (server.py heartbeat_loop, js/heartbeat.js).
  P("general").append(heading(FA.setPrivacy));
  P("general").append(field(FA.setPrivacyWhat, toggle("telemetry.heartbeat", FA.hbSwitch)));
  P("general").append(field(FA.setBroadcast, toggle("privacy.broadcast", FA.broadcastSwitch),
                            FA.setBroadcastHint));

  // The app's own updates (js/update.js). The row hides itself where there is
  // no updater: a dev run, a remote server.
  P("general").append(heading(FA.setUpdate));
  const update = document.createElement("div");
  update.className = "set-switches";
  update.append(toggle("update.check", FA.updateSwitch), updateRow());
  P("general").append(field(FA.setUpdateWhat, update));

  P("access").append(heading(FA.setCats.access));
  P("access").append(
    sheetRow("btn-accounts", FA.setOpenAccounts, FA.setOpenAccountsHint),
    sheetRow("btn-servers", FA.setOpenServers, FA.setOpenServersHint),
    sheetRow("btn-lock", FA.setOpenLock, FA.setOpenLockHint),
  );

  shortcutsBox = document.createElement("section");
  shortcutsBox.className = "set-shortcuts";
  shortcutsBox.append(heading(FA.setShortcuts, "set-shortcuts"));
  searchField = document.createElement("input");
  searchField.type = "search";
  searchField.className = "side-search set-search";
  searchField.setAttribute("dir", "auto");
  searchField.placeholder = FA.keysSearch;
  searchField.setAttribute("aria-label", FA.keysSearch);
  searchField.addEventListener("input", paintShortcuts);
  const list = document.createElement("div");
  list.className = "set-keys";
  shortcutsBox.append(searchField, list);
  P("keys").append(shortcutsBox);
  root.append(card);
  paintShortcuts();
  showCat(cat);

  root.addEventListener("keydown", (e) => {
    if (e.key !== "Escape" || e.defaultPrevented) return;
    e.preventDefault();
    e.stopPropagation();
    // Esc in a search field with text clears it first, the field's own habit.
    if (e.target === searchField && searchField.value) {
      searchField.value = "";
      paintShortcuts();
      return;
    }
    closeSettings();
  });
}


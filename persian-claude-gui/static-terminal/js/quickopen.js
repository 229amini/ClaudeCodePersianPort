/* ============================================================================
   Ctrl+K: search or start (CLAUDE-2-REFERENCE.md §0, the Desktop app's
   palette). One field over every conversation the sidebar knows and the
   window's own actions; arrows move, Enter opens, Esc closes.

   A `[popover]`, so it is in the top layer with light dismiss for free, like
   every other floating panel in this window. Everything it opens goes through
   the bridge app.js hands in - app.js is the entry and nothing may import it.
   ========================================================================= */
"use strict";

import { knownSessions, openSession, relWhen } from "./chrome.js";

const FA = window.STRINGS;
const LIMIT = 30;

const fold = (s) => String(s ?? "").toLowerCase()
  .replace(/ي/g, "ی").replace(/ك/g, "ک").replace(/‌/g, "");

let bridge = null;
let panel = null;
let field = null;
let list = null;
let rows = [];          // what is on screen: [{text, sub, run}]
let at = 0;

export function initQuickOpen(b) {
  bridge = b;
  panel = document.createElement("div");
  panel.id = "quick-open";
  panel.className = "qo";
  panel.popover = "auto";
  panel.setAttribute("role", "dialog");
  panel.setAttribute("aria-label", FA.qoTitle);
  field = document.createElement("input");
  field.type = "search";
  field.className = "qo-field";
  field.setAttribute("dir", "auto");
  field.placeholder = FA.qoPlaceholder;
  field.setAttribute("aria-label", FA.qoPlaceholder);
  field.setAttribute("role", "combobox");
  field.setAttribute("aria-controls", "qo-list");
  list = document.createElement("ul");
  list.id = "qo-list";
  list.className = "qo-list";
  list.setAttribute("role", "listbox");
  panel.append(field, list);
  document.body.append(panel);
  field.addEventListener("input", () => { at = 0; paint(); });
  field.addEventListener("keydown", (e) => {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      if (!rows.length) return;
      at = (at + (e.key === "ArrowDown" ? 1 : -1) + rows.length) % rows.length;
      mark();
    } else if (e.key === "Enter") {
      e.preventDefault();
      choose(rows[at]);
    }
  });
}

function actions() {
  return [
    { text: FA.qoNew, run: () => bridge.newSession() },
    { text: FA.qoNextWaiting, run: () => bridge.nextWaiting() },
    { text: FA.qoSettings, run: () => bridge.settings("") },
    { text: FA.qoShortcuts, run: () => bridge.settings("shortcuts") },
    { text: FA.qoActivity, run: () => bridge.activity() },
    { text: FA.qoSidePanel, run: () => bridge.sidePanel() },
  ];
}

function paint() {
  const q = fold(field.value.trim());
  const acts = actions().filter((a) => !q || fold(a.text).includes(q))
    .map((a) => ({ ...a, kind: "action" }));
  const convs = knownSessions()
    .filter((s) => !q || fold(s.title).includes(q) || fold(s.preview).includes(q)
                  || fold(s.project).includes(q))
    .slice(0, LIMIT)
    .map((s) => ({
      text: s.title,
      sub: s.project,
      when: s.modified ? relWhen(s.modified) : "",
      kind: "session",
      run: () => openSession(s.id, s.path, s.worktree),
    }));
  // With a query the conversations lead (that is what is being looked for);
  // empty, the actions come first and the recent conversations follow.
  rows = q ? [...convs, ...acts] : [...acts, ...convs];
  list.replaceChildren();
  rows.forEach((row, i) => {
    const li = document.createElement("li");
    li.className = "qo-row";
    li.id = "qo-row-" + i;
    li.setAttribute("role", "option");
    li.dataset.kind = row.kind;
    const name = document.createElement("bdi");
    name.className = "qo-text";
    name.setAttribute("dir", "auto");
    name.textContent = row.text;
    li.append(name);
    if (row.sub) {
      const sub = document.createElement("bdi");
      sub.className = "tab-proj";
      sub.setAttribute("dir", "auto");
      sub.textContent = row.sub;
      li.append(sub);
    }
    if (row.when) {
      const when = document.createElement("span");
      when.className = "sess-when";
      when.textContent = row.when;
      li.append(when);
    }
    li.addEventListener("pointerdown", (e) => e.preventDefault());   // keep focus in the field
    li.addEventListener("click", () => choose(row));
    list.append(li);
  });
  if (!rows.length) {
    const li = document.createElement("li");
    li.className = "qo-empty";
    li.textContent = FA.qoNone;
    list.append(li);
  }
  mark();
}

function mark() {
  for (const [i, li] of [...list.querySelectorAll(".qo-row")].entries()) {
    const on = i === at;
    li.setAttribute("aria-selected", String(on));
    if (on) {
      field.setAttribute("aria-activedescendant", li.id);
      li.scrollIntoView({ block: "nearest" });
    }
  }
}

function choose(row) {
  if (!row) return;
  panel.hidePopover();
  row.run();
}

export function toggleQuickOpen() {
  if (!panel) return;
  if (panel.matches(":popover-open")) {
    panel.hidePopover();
    return;
  }
  field.value = "";
  at = 0;
  paint();
  panel.showPopover();
  field.focus();
}

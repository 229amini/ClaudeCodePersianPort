/* ============================================================================
   Chrome around the conversation: sidebar (projects -> sessions), home/empty
   state, replay banner, and the permission dialog.

   Windows PATHS in chrome — statusline cwd, folder picker, session previews,
   tool-card params — must all use pathEl() (LTR + isolate + <bdi>). Plan §B-10
   item 2; the spec's message-shaped test cases cannot catch a regression here.
   A project's display NAME is not a path (it is renameable, and Persian as
   often as not): projectChip() below is what those sites use instead.
   ========================================================================= */
"use strict";

import { api, token } from "./api.js";
/* Cyclic with render.js on purpose (see the note there): the sidebar replays
   old transcripts through the shipping renderer — plan §B-4's "one renderer,
   two sources". Nothing below runs at module-evaluation time; initChrome() is
   called from app.js once every module is live. */
import {
  bubble, bulkAppend, label, renderEvent, resetTurn, state, setStatus, endReplayMarks,
} from "./render.js";
/* The permission dialog moved out of this file at MA4-T1: it is per cell, and
   the sidebar is not. Same cycle rules — nothing crosses at evaluation time. */
import { permAsking, permSeenTab } from "./perm.js";
import { pathEl } from "./bidi.js";

const FA = window.STRINGS;

// Window-level chrome: one of each, whatever the split is.
const ui = {
  projects: document.getElementById("projects"),
  openTabs: document.getElementById("open-tabs"),
  tabsTitle: document.getElementById("tabs-title"),
  btnNew: document.getElementById("btn-new"),
};

/* THE CELL-LOCAL HALF (MA4-T2). The topbar, the home state and its folder line,
   the folder chip and the replay banner belong to ONE column, and there are up
   to four of them — so they are looked up inside the cell that owns them rather
   than once at load, where every lookup would have found cell 1. Cached on the
   cell itself, which is the only object whose lifetime they share.
   spec-test.html carries some of this markup and none of the rest: every field
   comes back null or not, and every caller below degrades rather than throws. */
function cui(cell) {
  if (!cell) return {};
  if (!cell.chromeUI) {
    const q = (cls) => cell.root.querySelector("." + cls);
    cell.chromeUI = {
      topbarName: q("topbar-name"), topbarCwd: q("topbar-cwd"),
      projChip: q("proj-chip"), projChipName: q("proj-chip-name"),
      home: q("home"), greeting: q("greeting-text"), banner: q("replay-banner"),
      hwName: q("hw-name"), hwFolder: q("hw-folder"),
      recent: q("home-recent"), recentList: q("hr-list"),
    };
  }
  return cell.chromeUI;
}

/* Which column a piece of chrome belongs to when the caller did not say: the
   one being rendered into (render.js `state.cell`), and failing that the one
   the keyboard is in. */
function chromeCell(cell) {
  return cell ?? state.cell ?? tabBridge?.focused?.() ?? null;
}

function focusedRef() {
  return tabBridge?.focused?.() ?? null;
}

let currentCwd = "";
let currentSession = null;
let recentHere = [];      // newest sessions of the window's folder, for the home list
const RECENT_MAX = 5;
const expanded = new Set();   // lowercased project paths open in the sidebar
let autoExpanded = null;      // the project `expanded` was last auto-opened for
let lastProjects = [];        // what /api/projects last answered, for a repaint
let searchQuery = "";        // the sidebar's search field (renderSearch)
const TITLE_MAX = 60;         // server.py TITLE_MAX

/* The renderer owns the session id as of every system/init, but the sidebar
   owns the highlight, so the value lives here. `undefined` keeps the old value
   (the `ev.session_id ?? currentSession` semantics this replaces); an explicit
   `null` CLEARS it, which is what switching to a tab whose CLI has not spoken
   yet has to do — its session id genuinely is not known. */
export function setCurrentSession(sessionId) {
  if (sessionId !== undefined) currentSession = sessionId;
}

/* --- open conversations (tabs) ---------------------------------------------

   app.js owns the tab registry; this module only draws it and asks to switch.
   The arrow is one-way on purpose: chrome.js is already in an import cycle with
   render.js, and importing the ENTRY module (whose body runs last) is the one
   shape that guarantees a temporal-dead-zone crash — see the load-order note in
   app.js. So app.js hands its two verbs in at init instead. */
let openTabs = [];        // [{tab, session_id, cwd, busy, pending_permission}]
let openActive = "";
let tabBridge = null;     // {switchTo(tab), close(tab)}
let lastTabsKey = "";     // identity of the last painted set, see setOpenTabs
/* tab -> {running, error, unread}: what app.js reads off each conversation's
   own render scope, which is the only place those three facts exist. Kept
   between paints, because setOpenTabs is also called by callers that have no
   opinion about them (the spec harness, a title arriving late). */
let liveFacts = {};
const sessionTitles = new Map();   // session_id -> the title the sidebar shows

/* The bridge's switch, for anything outside this module that opens a tab and
   then has to show it (composer.js `/branch`). Exported rather than handing the
   bridge out, so app.js stays the only owner of the registry. */
export function switchToTab(tab) {
  return tabBridge?.switchTo?.(tab);
}

export function setTabBridge(bridge) {
  tabBridge = bridge;
}

export function setOpenTabs(list, active, facts) {
  openTabs = Array.isArray(list) ? list : [];
  openActive = active || "";
  // Omitted means "no news", not "none": the harness and the title-arrived
  // repaint below both call this with two arguments.
  if (facts) liveFacts = facts;
  repaintTabs();
}

/* Every paint of the open-conversations group, and of the session rows whose
   dot mirrors it. Separate from setOpenTabs() because the permission queue
   changes a tab's status without the tab LIST changing at all. */
export function repaintTabs() {
  paintOpenTabs();
  // A session row's live dot and its click behaviour both depend on the tab
  // list, so the project tree repaints too — from what /api/projects already
  // answered, not by asking again. Only when the SET changed, though: this runs
  // a few times per turn, and a redraw cancels an open ⋯ menu or a rename
  // in progress by construction (startRename). The status is part of the key
  // because it is painted on those rows too — a dot that goes red in the
  // sidebar with the tree untouched would otherwise never repaint.
  const key = openTabs.map((t) => t.tab + ":" + (t.session_id || "")
                                 + ":" + tabStatus(t.tab)).join(",")
            + "|" + openActive;
  if (key === lastTabsKey) return;
  lastTabsKey = key;
  if (ui.projects) renderProjects(lastProjects);
}

/* THE ONE PLACE A CONVERSATION'S STATE IS DECIDED. Four values, painted as
   `data-status` on the tab's dot and on the matching session row's:

     waiting  a `can_use_tool` / AskUserQuestion is sitting on a human. First,
              because it is the only one that will not resolve itself.
     running  the uuid ledger for that tab is not empty (render.js state).
     error    its last turn failed — a real failure, never a stop, and never
              the aborted `result` a stop produces (render.js state.error).
     idle     nothing to say.

   Everything it reads is already kept somewhere else: `perm` below, and the
   facts app.js hands in. No second bookkeeping path, and no polling. */
function tabStatus(tab) {
  if (isWaiting(tab)) return "waiting";
  const facts = liveFacts[tab];
  if (facts?.running) return "running";
  if (facts?.error) return "error";
  return "idle";
}

function isWaiting(tab) {
  if (!tab) return false;
  if (permAsking(tab)) return true;
  return !permSeenTab(tab)
    && !!openTabEntry(tab)?.pending_permission;
}

/* The two questions the permission dialogs ask of the sidebar: which
   conversation is on screen, and what this window knows about a given tab.
   Exported rather than handing `openTabs` out, so this module stays the only
   owner of the list. */
export function activeTabId() {
  return openActive;
}

export function openTabEntry(tab) {
  return openTabs.find((t) => t.tab === tab) ?? null;
}

/* «۲ منتظر تأیید» / «۳ در حال کار» over the whole list: what is happening in
   the conversations that are NOT on screen is the only thing this header can
   usefully add. Waiting wins and there is only ever ONE chip — a header
   carrying two numbers is read as neither, and the one that needs a person is
   the one worth reading. */
function tabsBadge() {
  let running = 0;
  let waiting = 0;
  for (const entry of openTabs) {
    const status = tabStatus(entry.tab);
    if (status === "waiting") waiting += 1;
    else if (status === "running") running += 1;
  }
  const count = waiting || running;
  if (!count) return null;
  const chip = label(
    FA[waiting ? "tabsWaiting" : "tabsRunning"]
      .replace("{n}", count.toLocaleString("fa-IR")), "tabs-badge");
  chip.dataset.status = waiting ? "waiting" : "running";
  return chip;
}

export function tabTitle(entry) {
  return (entry.session_id && sessionTitles.get(entry.session_id)) || FA.tabFresh;
}

function paintOpenTabs() {
  if (!ui.openTabs) return;   // spec-test.html has no sidebar
  ui.openTabs.replaceChildren();
  const any = openTabs.length > 0;
  ui.openTabs.hidden = !any;
  if (ui.tabsTitle) {
    ui.tabsTitle.hidden = !any;
    ui.tabsTitle.replaceChildren(document.createTextNode(FA.openSessions));
    const badge = tabsBadge();
    if (badge) ui.tabsTitle.append(badge);
  }
  if (!any) return;

  for (const entry of openTabs) {
    const status = tabStatus(entry.tab);
    const row = document.createElement("div");
    row.className = "tab-row";
    row.dataset.tab = entry.tab;
    row.dataset.current = String(entry.tab === openActive);
    row.dataset.busy = String(!!entry.busy);
    row.dataset.status = status;

    const open = document.createElement("button");
    open.type = "button";
    open.className = "tab-open";
    // Not aria-hidden: the colour IS the message, so the word behind it has to
    // reach anyone who cannot see the colour. `role=img` + a label is what
    // gives a bare <span> an accessible name; `title` is the same word again,
    // for the pointer.
    const dot = label("", "tab-dot");
    dot.dataset.status = status;
    dot.setAttribute("role", "img");
    dot.setAttribute("aria-label", FA.tabStatus[status]);
    dot.title = FA.tabStatus[status];
    const name = document.createElement("span");
    name.className = "tab-name";
    name.setAttribute("dir", "auto");   // the user's own words, either script
    name.textContent = tabTitle(entry);
    open.append(dot);
    // Turns that finished while this conversation was parked. Next to the dot,
    // because the pair is one sentence: what it is doing, and what it did while
    // you were elsewhere. fa-IR digits like every other count in this window.
    const unread = liveFacts[entry.tab]?.unread ?? 0;
    if (unread) {
      const digits = unread.toLocaleString("fa-IR");
      const count = label(digits, "tab-unread");
      count.title = FA.tabUnread.replace("{n}", digits);
      open.append(count);
    }
    open.append(name);
    // Which project it is running in. A display NAME, not a path: it is
    // whatever the user renamed the project to and is Persian as often as not,
    // so pathEl's forced LTR would misorder it and seat it on the wrong side of
    // an RTL row. The full path stays in the tooltip, which is the thing that
    // actually disambiguates two folders (plan §B-10 item 2 is about paths, and
    // this stopped being one).
    if (entry.cwd) {
      open.append(projectChip(entry.cwd));
    }
    if (entry.worktree) open.append(worktreeChip(entry.worktree));
    open.title = entry.cwd || tabTitle(entry);
    open.addEventListener("click", () => tabBridge?.switchTo(entry.tab));

    const close = actionButton("×", FA.closeSession);
    close.classList.add("tab-close");
    close.addEventListener("click", (e) => {
      e.stopPropagation();
      tabBridge?.close(entry.tab);
    });

    row.append(open, close);
    ui.openTabs.append(row);
  }
}

/* Static markup only — never user data — so innerHTML is safe here. */
const SVG = {
  caret: '<svg class="caret" viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M14 6l-6 6 6 6"/></svg>',
  folder: '<svg class="folder" viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 7a2 2 0 012-2h4l2 2h8a2 2 0 012 2v8a2 2 0 01-2 2H5a2 2 0 01-2-2z"/></svg>',
  plus: '<svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="M12 5v14M5 12h14"/></svg>',
  eye: '<svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M2 12s3.5-6.5 10-6.5S22 12 22 12s-3.5 6.5-10 6.5S2 12 2 12z"/><circle cx="12" cy="12" r="2.6"/></svg>',
  archive: '<svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 5h18v4H3zM5 9v10h14V9M10 13h4"/></svg>',
  unarchive: '<svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 5h18v4H3zM5 9v10h14V9M12 18v-5M9.5 15.5L12 13l2.5 2.5"/></svg>',
  trash: '<svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3"/></svg>',
  dots: '<svg viewBox="0 0 24 24" width="14" height="14" fill="currentColor" aria-hidden="true"><circle cx="12" cy="5" r="1.7"/><circle cx="12" cy="12" r="1.7"/><circle cx="12" cy="19" r="1.7"/></svg>',
  pin: '<svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 17v5M9 3h6l-1 6 3 3v2H7v-2l3-3z"/></svg>',
  unpin: '<svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 17v5M9 3h6l-1 6 3 3v2H7v-2l3-3z"/><path d="M4 4l16 16"/></svg>',
  explorer: '<svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 7a2 2 0 012-2h4l2 2h8a2 2 0 012 2v8a2 2 0 01-2 2H5a2 2 0 01-2-2z"/><path d="M14 11h4v4"/><path d="M18 11l-5 5"/></svg>',
  rename: '<svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 20h16"/><path d="M14.5 4.5l3 3L8 17l-4 1 1-4z"/></svg>',
  // Two commits and a branch leaving the trunk — the ⎇ chip in icon form.
  branch: '<svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M7 4v16"/><circle cx="7" cy="5" r="1.8"/><circle cx="17" cy="9" r="1.8"/><path d="M17 11v1a4 4 0 01-4 4H7"/></svg>',
  copy: '<svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="9" y="9" width="11" height="11" rx="2"/><path d="M5 15V6a2 2 0 012-2h9"/></svg>',
};

/* «کپی شناسه‌ی گفتگو» (pcg-q1v): a terminal's `claude --resume` picker never
   lists this app's sessions (they are `-p` = entrypoint sdk-cli, which the
   picker filters out - wiki/sessions-and-history.md), but resuming by id does
   not go through the picker. So the id is copied, and the row it leaves says
   the whole command - LTR, isolated - so it can be read or selected even when
   the clipboard refuses. */
export function copySessionId(id) {
  if (!id) return;
  const show = (text) => {
    const el = bubble("meta", "");
    el.append(label(text + " "), pathEl("claude --resume " + id));
  };
  (navigator.clipboard?.writeText(id) ?? Promise.reject())
    .then(() => show(FA.sessionIdCopied))
    .catch(() => show(FA.sessionIdCopyFailed));
}

function basename(p) {
  return (p || "").replace(/[\\/]+$/, "").split(/[\\/]/).pop() || p || "";
}

/* Display-name overrides, lowercased path -> name (server: names.json). Filled
   from the /api/projects payload the sidebar already fetches; the folder's own
   name is the fallback, so a project with no override needs no entry. */
const projNames = new Map();
const NAME_MAX = 64;   // server.py NAME_MAX — the field stops where it stops

function displayName(path) {
  return projNames.get((path || "").toLowerCase()) || basename(path);
}

/* The project a conversation belongs to, as a chrome chip. Built the same way
   the sidebar builds its own project label: a <bdi dir="auto">, so a Persian
   name reads right-to-left, a Latin one still resolves LTR, and either is
   isolated from the Persian around it (spec rule 2). The tooltip keeps the real
   path — that, not the label, is what tells two same-named folders apart. */
export function projectChip(cwd) {
  const chip = document.createElement("bdi");
  chip.className = "tab-proj";
  chip.setAttribute("dir", "auto");
  chip.textContent = displayName(cwd);
  chip.title = cwd;
  return chip;
}

/* The git worktree a conversation is editing in, as `⎇ agent-2`. UNLIKE the
   project chip this IS a technical value — the name is ASCII by construction
   (server.py WORKTREE_NAME_RE) and it names a folder — so it takes .path's
   LTR + isolate, the same discipline every path site in this window uses
   (plan §B-10 item 2). The Persian sentence explaining it is the tooltip. */
/* A folded session's row knows the REPO path and the worktree name; its
   transcript is under the worktree. The server joins the two (server.py
   _cwd_for) rather than the window building a path out of a separator it
   cannot know. */
function worktreeQuery(name) {
  return name ? "&worktree=" + encodeURIComponent(name) : "";
}

function worktreeChip(name) {
  const chip = document.createElement("bdi");
  chip.className = "wt-chip path";
  chip.textContent = "⎇ " + name;
  chip.title = FA.worktreeOf.replace("{name}", name);
  return chip;
}

/* Jalali calendar and Persian digits, from the platform: `fa-IR` implies the
   Persian calendar, so «۱۴ مرداد ۱۴:۰۵» comes out of one formatter with no
   conversion table to get wrong. This is prose chrome, not a technical value,
   which is what spec rule 5 draws the line at — the statusline's cost, context
   and session id stay Latin. Built once: constructing an Intl formatter per
   row is the expensive part. */
const WHEN_FORMAT = new Intl.DateTimeFormat("fa-IR", {
  month: "short", day: "numeric", hour: "2-digit", minute: "2-digit",
});

function whenLabel(epochSeconds) {
  return WHEN_FORMAT.format(new Date(epochSeconds * 1000));
}

/* Project name and cwd in ONE column's chrome: its topbar and its folder chip.
   The tab title stays the constant «کلاد فارسی» (an OS titlebar cannot carry
   <bdi>). `cell` is explicit only where the caller knows better than
   `state.cell` does (app.js, on a focus change); everything else lets
   chromeCell() decide. */
export function setChrome(cwd, cell = null) {
  const target = chromeCell(cell);
  if (cwd) {
    if (target) target.cwd = cwd;
    else currentCwd = cwd;     // spec harness: no cells, one folder
  }
  const path = target ? target.cwd || "" : currentCwd;
  // `currentCwd` is what the WINDOW is working in — the folder «گفتگوی جدید»
  // opens and the one a replay falls back to — so it follows the focused
  // column, never whichever conversation happened to speak last. A column with
  // no conversation has no folder of its own and keeps the window's: it used to
  // wipe it, and the home page then had no folder to name or to open one in.
  if (path && (!target || target === focusedRef())) currentCwd = path;
  // render.js calls this on system/init with a bare cwd, before any projects
  // fetch, so the folder name is what shows for a moment; the debounced
  // refreshProjects() that follows corrects it to the override.
  const u = cui(target);
  const name = displayName(path);
  if (u.topbarName) u.topbarName.textContent = name;
  if (u.topbarCwd) u.topbarCwd.textContent = path;
  if (u.projChipName) {
    u.projChipName.textContent = name || FA.chooseProject;
    u.projChip.title = path;
  }
  syncHome(target);
}

/* --- home / empty state ---------------------------------------------------- */

function greetingText() {
  const h = new Date().getHours();
  if (h >= 5 && h < 12) return FA.greetMorning;
  if (h >= 12 && h < 17) return FA.greetDay;
  if (h >= 17 && h < 22) return FA.greetEvening;
  return FA.greetNight;
}

/* The home state is PER COLUMN: four of them can be empty at once, and
   `body.home` could only ever have described one. */
function syncHome(cell) {
  const u = cui(cell);
  if (!cell || !u.home) return;   // spec-test.html has no home section
  const empty = cell.log.childElementCount === 0;
  if (empty) {
    u.greeting.textContent = greetingText();
    syncWhere(cell);
    syncRecent(cell);
  }
  cell.root.classList.toggle("home", empty);
}

/* Every column's home state at once: the recent list is a fact about the
   WINDOW's current folder, and each empty column offers it. */
function syncHomeAll() {
  for (const cell of tabBridge?.cells?.() ?? []) syncHome(cell);
}

/* The folder the first message will run in: this column's conversation's own
   folder, and in a column with none, the window's (openHere below). */
function homeFolder(cell) {
  return (cell?.tab && cell.cwd) || currentCwd;
}

function syncWhere(cell) {
  const u = cui(cell);
  if (!u.hwName) return;
  const path = homeFolder(cell);
  u.hwName.textContent = path ? displayName(path) : FA.homeNoFolder;
  u.hwFolder.title = path ? path + "\n" + FA.homeChangeFolder : FA.homeChangeFolder;
}

/* This folder's newest conversations. A row open in a tab already switches
   to it, as the sidebar's does — resuming it twice would be two CLIs writing
   one transcript. Hidden when there is nothing, never a dead heading. */
function syncRecent(cell) {
  const u = cui(cell);
  if (!u.recent) return;
  u.recent.hidden = !recentHere.length;
  u.recentList.replaceChildren(...recentHere.map((sess) => {
    const li = document.createElement("li");
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "hr-row";
    const title = label(sess.title || sess.preview || sess.session_id.slice(0, 8), "hr-name");
    title.setAttribute("dir", "auto");   // user text: either script
    btn.title = sess.preview || "";
    btn.append(title, label(whenLabel(sess.modified), "hr-when"));
    btn.addEventListener("click", () => {
      const liveTab = openTabs.find((t) => t.session_id === sess.session_id)?.tab;
      if (liveTab) tabBridge?.switchTo(liveTab);
      else resumeSession(sess.session_id, sess.path);
    });
    li.append(btn);
    return li;
  }));
}

/* Sending from a column with no conversation in it (js/composer.js): open one
   in the folder the home page names and put it in THIS column, then hand back
   its tab for the message. Null when it could not be opened; the reason has
   already been said. */
export async function openHere(cell) {
  const folder = homeFolder(cell);
  if (!folder) {
    // No folder at all yet: the picker is the only honest first step.
    cui(cell).projChip?.click();
    return null;
  }
  try {
    const data = await api("/api/project/open", { path: folder });
    await tabBridge?.switchTo(data.tab);
    if (cell.tab !== data.tab) return null;
    setStatus({ cwd: data.cwd });
    setCurrentSession(null);
    setChrome(data.cwd, cell);
    refreshProjects();
    return data.tab;
  } catch (err) {
    reportOpenFailure(err);
    return null;
  }
}

/* --- sidebar data ---------------------------------------------------------- */

let projTimer = 0;
export function refreshProjects() {
  if (!ui.projects) return;
  clearTimeout(projTimer);
  projTimer = setTimeout(loadProjects, 400);
}

async function loadProjects() {
  let data;
  try {
    data = await api("/api/projects");
  } catch (err) {
    return;   // sidebar refresh is best-effort; the next event retries
  }
  currentCwd = data.current_cwd || currentCwd;
  currentSession = data.current_session ?? currentSession;
  // Rebuilt, not merged: a name deleted on the server must disappear here too.
  projNames.clear();
  sessionTitles.clear();
  for (const proj of data.projects ?? []) {
    if (proj.name) projNames.set(proj.path.toLowerCase(), proj.name);
    for (const sess of proj.sessions ?? []) {
      // The open-conversations group names a tab by what the sidebar already
      // calls that session — one source of truth for a title, and a tab whose
      // CLI has not answered yet has no session id and says «گفتگوی تازه».
      sessionTitles.set(sess.session_id,
        sess.title || sess.preview || sess.session_id.slice(0, 8));
    }
  }
  setChrome();
  lastProjects = data.projects ?? [];
  renderProjects(lastProjects);
  paintOpenTabs();   // titles may have only just arrived

  const here = (data.projects ?? []).find(
    (p) => p.path.toLowerCase() === currentCwd.toLowerCase());
  // Newest first, as the sidebar lists them (server.py list_projects). A worktree
  // session is left to the sidebar, whose chip is what says where it ran.
  recentHere = (here?.sessions ?? []).filter((s) => !s.worktree)
    .slice(0, RECENT_MAX).map((s) => ({ ...s, path: here.path }));
  // Every empty column offers the same list: it is a fact about the folder the
  // window is working in, not about one conversation.
  syncHomeAll();
}

let archOpen = false;   // the «بایگانی» section, collapsed by default

function renderProjects(projects) {
  ui.projects.replaceChildren();
  if (searchQuery.trim()) return void renderSearch(projects);
  // Open the active project when you ARRIVE at it, not on every refresh. Any
  // event redraws the sidebar, so the unconditional add used to undo the user's
  // collapse a moment after they clicked — the active project could never be
  // shut. Re-arming on change keeps the original "switching opens it" feel.
  const activeKey = currentCwd.toLowerCase();
  if (autoExpanded !== activeKey) {
    expanded.add(activeKey);
    autoExpanded = activeKey;
  }

  // The open project always renders as active, even if its archived flag is
  // still set (opened via the picker while archived).
  const active = projects.filter((p) =>
    !p.archived || p.path.toLowerCase() === currentCwd.toLowerCase());
  const archived = projects.filter((p) => !active.includes(p));

  for (const proj of active) ui.projects.append(projEl(proj, projects));

  if (archived.length) {
    const head = document.createElement("button");
    head.type = "button";
    head.className = "proj-head arch-head";
    head.setAttribute("aria-expanded", String(archOpen));
    head.innerHTML = SVG.caret;
    head.append(label(`${FA.archiveSection} (${archived.length})`));
    head.addEventListener("click", () => {
      archOpen = !archOpen;
      renderProjects(projects);
    });
    ui.projects.append(head);
    if (archOpen) for (const proj of archived) ui.projects.append(projEl(proj, projects));
  }
}

function projEl(proj, projects) {
  const key = proj.path.toLowerCase();
  const isCurrent = key === currentCwd.toLowerCase();

  const wrap = document.createElement("div");
  wrap.className = "proj";
  wrap.dataset.current = String(isCurrent);

  const top = document.createElement("div");
  top.className = "proj-top";

  const head = document.createElement("button");
  head.type = "button";
  head.className = "proj-head";
  head.setAttribute("aria-expanded", String(expanded.has(key)));
  head.innerHTML = SVG.caret + SVG.folder;
  const name = document.createElement("bdi");
  name.className = "proj-name";
  name.textContent = displayName(proj.path);
  // The tooltip stays the real path even when the label does not: it is the
  // only thing that tells two folders with the same name apart.
  name.title = proj.path;
  head.append(name);
  // Why this project is at the top. Without it the sort looks like a bug the
  // first time a pinned project outranks one used five minutes ago.
  if (proj.pinned) {
    const mark = label("", "proj-pin");
    mark.innerHTML = SVG.pin;
    mark.title = FA.pinnedProject;
    head.append(mark);
  }
  head.addEventListener("click", () => {
    if (expanded.has(key)) expanded.delete(key); else expanded.add(key);
    renderProjects(projects);
  });

  // New chat in THIS project (restarts the CLI there) — an explicit action,
  // so browsing the list can never kill the live session by accident. It stays
  // outside the menu because it is the one thing you come to a project row to
  // do; everything rarer moved into the ⋯.
  const open = actionButton(SVG.plus, FA.newChat);
  open.addEventListener("click", () => switchProject(proj.path));

  top.append(head, open);

  // Archive keeps the transcripts; remove deletes them. Neither ever touches
  // the folder on disk. The OPEN project keeps its menu — hiding the ⋯ entirely
  // made a working action (archive) look missing — but not the delete: the CLI
  // is writing into that folder's transcript right now and the server refuses
  // it with a 409. The menu says which one it is instead of going quiet.
  top.append(...kebabMenu([
    // The «گفتگوی جدید» beside it, but in a git worktree of its own, so two
    // conversations can edit this repo at the same time without overwriting
    // each other. Offered only where git can actually do it — the server
    // refuses it anyway (400), but a menu item that always fails is worse than
    // no menu item. The name is the server's to pick ("auto"): a worktree is
    // not a thing this audience should have to name.
    ...(proj.git ? [{
      icon: SVG.branch,
      text: FA.newChatWorktree,
      run: () => switchProject(proj.path, "auto"),
    }] : []),
    {
      // Renames the label only — see startRename().
      icon: SVG.rename,
      text: FA.renameProject,
      run: () => startRename(top, head, proj),
    },
    {
      icon: proj.pinned ? SVG.unpin : SVG.pin,
      text: proj.pinned ? FA.unpinProject : FA.pinProject,
      run: async () => {
        await api("/api/project/pin", { path: proj.path, pinned: !proj.pinned });
        loadProjects();
      },
    },
    {
      // The one action here that is about the FOLDER rather than about the
      // conversation. The server opens it through the shell, so whatever the
      // user has set as their file manager is what appears.
      icon: SVG.explorer,
      text: FA.openInExplorer,
      run: () => api("/api/project/reveal", { path: proj.path }),
    },
    null,
    {
      icon: proj.archived ? SVG.unarchive : SVG.archive,
      text: proj.archived ? FA.unarchiveProject : FA.archiveProject,
      run: async () => {
        await api("/api/project/archive",
          { path: proj.path, archived: !proj.archived });
        loadProjects();
      },
    },
    null,
    isCurrent ? { note: FA.projectOpenNote } : {
      icon: SVG.trash,
      text: FA.removeProject,
      danger: true,
      run: async () => {
        await api("/api/project/remove", { path: proj.path });
        loadProjects();
      },
    },
  ]));
  wrap.append(top);

  if (expanded.has(key)) {
    const ul = document.createElement("ul");
    ul.className = "proj-sessions";
    if (!(proj.sessions ?? []).length) {
      const li = document.createElement("li");
      li.className = "empty";
      li.setAttribute("dir", "auto");
      li.textContent = FA.sessionsEmpty;
      ul.append(li);
    }
    for (const sess of proj.sessions ?? []) {
      ul.append(sessionRow(sess, proj.path,
        isCurrent && sess.session_id === currentSession));
    }
    wrap.append(ul);
  }
  return wrap;
}

/* Rename in place: the row itself becomes the field, so the thing being named
   is the thing being looked at. Only the LABEL changes — no folder on disk is
   touched and the CLI is never told, which is why the tooltip and the
   statusline keep showing the real path.

   The field REPLACES the head button rather than living inside it: an <input>
   nested in a <button> is invalid content, and every click in it would also
   activate the button and collapse the row underneath.

   All of the edit state is this one element. Nothing is stashed at module
   level, so a sidebar redraw (which replaces every row) ends the edit by
   construction — the "armed delete survived the menu reopen" defect cannot
   have a rename-shaped sibling. */
function startRename(top, head, proj) {
  if (top.querySelector(".proj-rename")) return;
  const field = document.createElement("input");
  field.type = "text";
  field.className = "proj-rename";
  field.setAttribute("dir", "auto");   // the name can be either script
  field.maxLength = NAME_MAX;
  field.value = displayName(proj.path);
  field.title = proj.path;
  head.hidden = true;
  top.prepend(field);
  field.focus();
  field.select();

  let closed = false;
  const close = () => {
    if (closed) return;   // remove() below fires blur, which calls this again
    closed = true;
    field.remove();
    head.hidden = false;
  };
  // Walking away cancels: blur is a decision not to answer, not an answer.
  field.addEventListener("blur", close);
  field.addEventListener("keydown", async (e) => {
    if (e.key === "Escape") {
      e.preventDefault();
      close();
      return;
    }
    if (e.key !== "Enter") return;
    e.preventDefault();
    const value = field.value.trim();   // empty resets to the folder's name
    close();
    try {
      await api("/api/project/rename", { path: proj.path, name: value });
    } catch (err) {
      return;   // the label is unchanged, which is the truth
    }
    loadProjects();
  });
}

function sessionRow(sess, projPath, isCurrent) {
  const li = document.createElement("li");
  li.dataset.current = String(isCurrent);
  // Open in a tab right now — in ANY project, not just this one. Clicking it
  // must switch to that conversation rather than resume it a second time: two
  // CLI processes appending to one transcript is corruption, and the server
  // refuses it anyway (it adopts the tab instead).
  const liveTab = openTabs.find((t) => t.session_id === sess.session_id)?.tab;
  li.dataset.live = String(!!liveTab);
  li.dataset.session = sess.session_id;

  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = "sess";
  if (liveTab) {
    // The same four states the tab strip paints, on the history row for the
    // same conversation — this list is where a project with six open sessions
    // is actually read.
    const status = tabStatus(liveTab);
    const dot = label("", "sess-dot");
    dot.dataset.status = status;
    dot.setAttribute("role", "img");
    dot.setAttribute("aria-label", FA.tabStatus[status]);
    dot.title = status === "idle" ? FA.sessionLive : FA.tabStatus[status];
    btn.append(dot);
  }
  const preview = document.createElement("span");
  preview.className = "sess-preview";
  preview.setAttribute("dir", "auto");   // user text: could be either script
  // A real title if the session has one (the wrapper names each new session
  // after its first prompt via rename_session, and the CLI stores it in the
  // transcript). The 160-char first-prompt preview is the fallback.
  preview.textContent = sess.title || sess.preview || sess.session_id.slice(0, 8);
  preview.title = sess.preview || "";
  btn.append(preview);
  // Folded in from a worktree of this project (server.py list_projects): the
  // row lives under the repo, so the chip is the only thing that says the
  // conversation was not editing the repo's own checkout.
  if (sess.worktree) btn.append(worktreeChip(sess.worktree));
  btn.append(label(whenLabel(sess.modified), "sess-when"));
  btn.addEventListener("click", () => {
    if (liveTab) tabBridge?.switchTo(liveTab);
    else resumeSession(sess.session_id, projPath, sess.worktree);
  });

  // One truncated line cannot tell two sessions apart; the card can.
  btn.addEventListener("mouseenter", () => schedulePreview(btn, sess, projPath));
  btn.addEventListener("focus", () => schedulePreview(btn, sess, projPath));
  btn.addEventListener("mouseleave", hidePreview);
  btn.addEventListener("blur", hidePreview);

  // The live process keeps writing its own transcript, so the current session
  // cannot be deleted; the server refuses it too.
  li.append(btn, ...kebabMenu([
    {
      icon: SVG.eye,
      text: FA.viewSession,
      run: () => replaySession(sess.session_id, projPath, sess.worktree),
    },
    {
      icon: SVG.rename,
      text: FA.renameSession,
      run: () => startSessionRename(li, btn, sess, projPath),
    },
    {
      icon: SVG.copy,
      text: FA.copySessionId,
      run: () => copySessionId(sess.session_id),
    },
    ...(isCurrent ? [] : [null, {
      icon: SVG.trash,
      text: FA.deleteSession,
      danger: true,
      run: async () => {
        await api("/api/session/delete",
          { session_id: sess.session_id, path: projPath,
            worktree: sess.worktree });
        loadProjects();
      },
    }]),
  ]));
  return li;
}

/* A conversation's name, edited where it is read (pcg-ahh.1, the VS Code
   extension's Rename; the terminal edition's chrome.js has the same function).
   The field stands in for the row's button; blur and Esc cancel. The server
   writes the CLI's own custom-title record, through the CLI itself when the
   conversation is running, so `claude --resume` shows the same name. */
function startSessionRename(li, btn, sess, projPath) {
  if (li.querySelector(".sess-rename")) return;
  const field = document.createElement("input");
  field.type = "text";
  field.className = "proj-rename sess-rename";
  field.setAttribute("dir", "auto");
  field.maxLength = TITLE_MAX;
  field.value = sess.title || sess.preview || "";
  field.setAttribute("aria-label", FA.renameSession);
  btn.hidden = true;
  li.prepend(field);
  field.focus();
  field.select();
  let closed = false;
  const close = () => {
    if (closed) return;
    closed = true;
    field.remove();
    btn.hidden = false;
  };
  field.addEventListener("blur", close);
  field.addEventListener("keydown", async (e) => {
    if (e.key === "Escape") {
      e.preventDefault();
      e.stopPropagation();
      close();
      return;
    }
    if (e.key !== "Enter") return;
    e.preventDefault();
    const title = field.value.trim();
    close();
    if (!title || title === (sess.title || sess.preview)) return;
    try {
      await api("/api/session/rename", { session_id: sess.session_id, title,
                                         path: projPath, worktree: sess.worktree });
    } catch {
      return;   // the old name stays, which is the truth
    }
    loadProjects();
  });
}

/* --- searching the conversations --------------------------------

   One field above the lists. While it holds text the sidebar is ONE flat list
   of the conversations whose name or first prompt contains it, in every
   project (archived ones too), newest first. ي/ی, ك/ک, the half-space and
   case fold, so a name typed on an Arabic layout still finds itself. */
function foldText(s) {
  return String(s ?? "").toLowerCase()
    .replace(/[\u200c\u200d\u200e\u200f]/g, "")
    .replace(/\u064a/g, "\u06cc").replace(/\u0643/g, "\u06a9");
}

export function sessionMatches(sess, query) {
  const q = foldText(query).trim();
  if (!q) return true;
  return foldText(sess.title).includes(q) || foldText(sess.preview).includes(q);
}

function searchHead(text, n) {
  const head = document.createElement("h3");
  head.className = "side-title";
  head.textContent = `${text} (${n.toLocaleString("fa-IR")})`;
  ui.projects.append(head);
}

/* What the server found in the conversations' own words (server.py
   search_transcripts): `query` is what it was asked, so an answer to an older
   query is never drawn under a newer one. */
let textHits = { query: "", hits: [] };
let textTimer = 0;

function projectMatches(proj, query) {
  const q = foldText(query).trim();
  if (!q) return false;
  const base = String(proj.path).split(/[\\/]/).filter(Boolean).pop() ?? "";
  return foldText(displayName(proj.path)).includes(q) || foldText(base).includes(q);
}

/* Three sections, in the order the user chose (pcg-1eo): the projects whose
   name matches, the conversations whose name or first prompt does, then the
   ones that only SAID it — each with the words around the hit. */
function renderSearch(projects) {
  const projHits = projects.filter((p) => projectMatches(p, searchQuery));
  if (projHits.length) {
    searchHead(FA.searchProjects, projHits.length);
    for (const proj of projHits) ui.projects.append(projEl(proj, projects));
  }

  const hits = [];
  const byId = new Map();
  for (const proj of projects) {
    for (const sess of proj.sessions ?? []) {
      byId.set(sess.session_id, [sess, proj.path]);
      if (sessionMatches(sess, searchQuery)) hits.push([sess, proj.path]);
    }
  }
  hits.sort((a, b) => (b[0].modified ?? 0) - (a[0].modified ?? 0));
  const named = new Set(hits.map(([sess]) => sess.session_id));
  const said = textHits.query === searchQuery.trim()
    ? textHits.hits.filter((h) => !named.has(h.session_id) && byId.has(h.session_id))
    : [];

  // An empty «نتیجه‌ها ۰» under a project that matched says nothing; the
  // section stays only to say «پیدا نشد» when nothing else did.
  const nothing = !hits.length && !projHits.length && !said.length;
  if (hits.length || nothing) {
    searchHead(FA.searchResults, hits.length);
    const ul = document.createElement("ul");
    ul.className = "proj-sessions search-hits";
    if (nothing) {
      const li = document.createElement("li");
      li.className = "empty";
      li.setAttribute("dir", "auto");
      li.textContent = FA.searchEmpty;
      ul.append(li);
    }
    for (const [sess, path] of hits) ul.append(hitRow(sess, path));
    ui.projects.append(ul);
  }

  if (said.length) {
    searchHead(FA.searchInText, said.length);
    const more = document.createElement("ul");
    more.className = "proj-sessions search-hits";
    for (const hit of said) {
      const [sess, path] = byId.get(hit.session_id);
      const row = hitRow(sess, path);
      // The words around the hit, so the row says WHY it is here.
      const snip = document.createElement("div");
      snip.className = "sess-snippet";
      snip.setAttribute("dir", "auto");
      snip.textContent = hit.snippet;
      row.append(snip);
      more.append(row);
    }
    ui.projects.append(more);
  }
}

function hitRow(sess, path) {
  const row = sessionRow(sess, path,
    path.toLowerCase() === currentCwd.toLowerCase() && sess.session_id === currentSession);
  // Which project it is in: the flat list has no project row above it.
  const where = document.createElement("bdi");
  where.className = "sess-proj";
  where.textContent = displayName(path);
  where.title = path;
  row.querySelector(".sess")?.append(where);
  return row;
}

/* Debounced: a transcript scan is cheap once warm (~0.4 s over 589 of them)
   but not per keystroke. Two characters at least — one matches everything. */
function askText(query) {
  clearTimeout(textTimer);
  const q = query.trim();
  if ([...foldText(q)].length < 2) {
    textHits = { query: q, hits: [] };
    return;
  }
  textTimer = setTimeout(async () => {
    try {
      const data = await api("/api/search?q=" + encodeURIComponent(q));
      if (searchQuery.trim() !== q) return;   // typed on meanwhile
      textHits = { query: q, hits: data.hits ?? [] };
      renderProjects(lastProjects);
    } catch (err) {
      // Best effort: the name matches are already on screen.
    }
  }, 250);
}

function wireSearch() {
  const field = document.getElementById("side-search");
  if (!field) return;
  field.placeholder = FA.searchSessions;
  field.setAttribute("aria-label", FA.searchSessions);
  // The first scan reads every transcript (~2.5 s cold): start it when the
  // field is entered, so the first query is answered from the warm cache.
  field.addEventListener("focus", () => {
    api("/api/search?q=").catch(() => {});
  }, { once: true });
  field.addEventListener("input", () => {
    searchQuery = field.value;
    askText(searchQuery);
    renderProjects(lastProjects);
  });
  field.addEventListener("keydown", (e) => {
    if (e.key !== "Escape" || !field.value) return;
    e.preventDefault();
    e.stopPropagation();
    field.value = "";
    searchQuery = "";
    askText("");
    renderProjects(lastProjects);
  });
}
wireSearch();

/* --- session hover preview -------------------------------------------------- */

/* Lazy: nothing is fetched until the pointer rests on a row for 300 ms, and the
   answer is cached, so browsing the sidebar does not read a transcript per
   pixel. `/api/session` already exists — no server code was added for this. */
const previewCache = new Map();   // session_id -> [{role, text}]
let hoverTimer = 0;
let previewCard = null;

/* Built here rather than in index.html: it is pure chrome, and spec-test.html
   would otherwise need a copy of markup it never exercises. */
function previewEl() {
  if (!previewCard) {
    previewCard = document.createElement("div");
    previewCard.id = "sess-card";
    previewCard.hidden = true;
    document.body.append(previewCard);
  }
  return previewCard;
}

function hidePreview() {
  clearTimeout(hoverTimer);
  if (previewCard) previewCard.hidden = true;
}

/* The first few things said, as plain text. Tool calls and their output are
   skipped on purpose — this answers "which conversation was that?", and a
   Bash invocation answers it worse than the sentence around it. */
function exchanges(events) {
  const out = [];
  for (const ev of events) {
    const text = (ev.message?.content ?? [])
      .filter((part) => part?.type === "text")
      .map((part) => part.text ?? "")
      .join("\n")
      .trim();
    if (!text) continue;
    out.push({ role: ev.type, text: text.slice(0, 200) });
    if (out.length === 3) break;
  }
  return out;
}

function schedulePreview(row, sess, projPath) {
  clearTimeout(hoverTimer);
  hoverTimer = setTimeout(async () => {
    let items = previewCache.get(sess.session_id);
    if (!items) {
      try {
        const data = await api("/api/session?id=" + encodeURIComponent(sess.session_id)
                               + "&cwd=" + encodeURIComponent(projPath || currentCwd)
                               + worktreeQuery(sess.worktree)
                               + "&preview=3");   // the first lines, not the file
        items = exchanges(data.events ?? []);
      } catch (err) {
        return;   // best-effort chrome; never interrupts the conversation
      }
      // The live session keeps growing, so caching it would freeze the preview
      // at whatever the transcript held the first time it was hovered.
      if (sess.session_id !== currentSession) previewCache.set(sess.session_id, items);
    }
    // The sidebar re-renders on every result event, so the row we were asked
    // about may already be detached — or the pointer simply moved on.
    if (!row.isConnected || !row.matches(":hover, :focus")) return;
    showPreview(row, sess, items);
  }, 300);
}

function showPreview(row, sess, items) {
  const card = previewEl();
  card.replaceChildren();

  const head = document.createElement("div");
  head.className = "sc-head";
  head.append(label(whenLabel(sess.modified)), label(sess.session_id.slice(0, 8), "mono"));
  card.append(head);

  if (!items.length) {
    card.append(block("sc-line meta", FA.previewEmpty));
  }
  for (const item of items) {
    card.append(block("sc-line " + item.role, item.text));
  }

  card.hidden = false;
  // Fixed positioning in px, deliberately not logical properties: the anchor is
  // a measured rect, and the sidebar sits on the RTL start edge (right), so the
  // card opens inward — clamped so a row near the bottom never opens offscreen.
  const anchor = row.getBoundingClientRect();
  const top = Math.min(Math.max(anchor.top - 6, 8),
                       window.innerHeight - card.offsetHeight - 8);
  card.style.top = Math.max(top, 8) + "px";
  // Horizontally the anchor is the whole SIDEBAR, not the row: a session row
  // stops short of the pane edge (the view/delete actions sit beside it), so
  // anchoring on the row leaves the card half-overlapping the list it explains.
  const pane = document.getElementById("sidebar")?.getBoundingClientRect();
  const edge = Math.min(anchor.left, pane ? pane.left : anchor.left);
  card.style.left = Math.max(edge - card.offsetWidth - 10, 8) + "px";
}

function block(cls, text) {
  const el = document.createElement("div");
  el.className = cls;
  el.setAttribute("dir", "auto");   // either script, one line box per turn
  el.textContent = text;
  return el;
}

function actionButton(svg, title) {
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = "sess-act";
  btn.innerHTML = svg;
  btn.title = title;
  btn.setAttribute("aria-label", title);
  return btn;
}

/* The row's overflow menu. One `⋯` replaces the three-to-four hover buttons a
   row used to carry — the same actions, the same endpoints, just not all
   shouting at once.

   `popover` does the hard parts natively: top layer (so the sidebar's
   overflow cannot clip it), light dismiss on an outside click, and Escape.
   Position is assigned on open rather than with CSS anchor positioning, which
   is newer than the Edge we are guaranteed on the target machine.

   `items` is `[{icon, text, danger?, run}]`; a `null` entry is a separator. */
export function kebabMenu(items) {
  const btn = actionButton(SVG.dots, FA.moreActions);
  const menu = document.createElement("div");
  menu.className = "kebab-menu";
  menu.popover = "auto";
  const disarmers = [];

  for (const item of items) {
    if (!item) {
      menu.append(document.createElement("hr"));
      continue;
    }
    // A line of explanation where an action cannot be offered. Not a disabled
    // button: a control you can press and nothing happens is worse than a
    // sentence saying why it is not there.
    if (item.note) {
      const note = label(item.note, "kebab-note");
      note.setAttribute("dir", "auto");
      menu.append(note);
      continue;
    }
    const row = document.createElement("button");
    row.type = "button";
    row.className = "kebab-item" + (item.danger ? " danger" : "");
    row.innerHTML = item.icon;
    const text = label(item.text);
    row.append(text);

    // Arming swaps the LABEL and keeps the row: a rebuilt row loses its icon,
    // and — the actual defect — nothing ever put it back, so a menu reopened
    // an hour later still showed a red «مطمئنید؟» waiting to be answered by
    // the first click that landed on it. Disarmed on every open, below.
    disarmers.push(() => {
      delete row.dataset.armed;
      text.textContent = item.text;
    });

    row.addEventListener("click", async () => {
      // Destructive actions arm on the first click and fire on the second.
      // A confirm() would be an LTR browser modal, outside this app's RTL
      // discipline, and it would put the question away from the eye.
      if (item.danger && row.dataset.armed !== "true") {
        row.dataset.armed = "true";
        text.textContent = FA.confirmDelete;
        return;
      }
      menu.hidePopover();
      try {
        await item.run();
      } catch (err) {
        return;   // the list reloads on the next event either way
      }
    });
    menu.append(row);
  }

  btn.addEventListener("click", (e) => {
    e.stopPropagation();   // the row underneath must not also activate
    const rect = btn.getBoundingClientRect();
    for (const disarm of disarmers) disarm();
    menu.showPopover();
    // Measured only once it is in the top layer, so a menu near the bottom
    // of a long sidebar flips above its button instead of off-screen.
    const height = menu.offsetHeight;
    const below = rect.bottom + 4;
    menu.style.top = (below + height > innerHeight ? rect.top - height - 4 : below) + "px";
    // The UA [popover] sheet sets inset:0, so left+right+width are all
    // definite — over-constrained — and under dir="rtl" the browser drops
    // `left`, pinning every menu to the window's right edge no matter what
    // we write here. `right: auto` frees `left` to actually apply.
    menu.style.insetInlineStart = "";
    menu.style.right = "auto";
    // Anchored by its RIGHT edge to the button's right edge, not by its left
    // to the button's left: a `⋯` is ~28px and a menu ~200, so left-anchoring
    // threw the whole panel across the row and, near a window edge, the clamp
    // below then pinned it to the window instead of to the control that
    // opened it. Still clamped, so a menu wider than the room to its start
    // side lands 8px in rather than off-screen.
    menu.style.left = Math.max(8, Math.min(rect.right - menu.offsetWidth,
                                           innerWidth - menu.offsetWidth - 8)) + "px";
  });

  return [btn, menu];
}

/* Read-only view of an old conversation. Goes through renderEvent exactly as
   the live stream does — plan §B-4's "one renderer, two sources". */
async function replaySession(sessionId, projPath, worktree) {
  // WHOSE view this replaces, pinned before the fetch and resolved again after
  // it: the user can switch conversations while a transcript is in the air, and
  // rendering it into whatever is on screen then would hand one conversation
  // another one's history — permanently, at the next park (app.js).
  const tab = tabBridge?.active?.();
  let data;
  try {
    data = await api("/api/session?id=" + encodeURIComponent(sessionId)
                     + "&cwd=" + encodeURIComponent(projPath || currentCwd)
                     + worktreeQuery(worktree));
  } catch (err) {
    bubble("error", FA.sendFailed);
    return;
  }
  renderInto(tab, data.events);
  showReplayBanner(sessionId, projPath, worktree);
}

/* An old transcript, into the tab it was asked for. Nothing here paints window
   chrome: for a parked tab the renderer is pointed at its buffer and `state` IS
   that tab's scope for the length of the call, so the cards, the tool-card map
   and the cleared view all belong to the conversation being filled. A tab that
   was closed while the fetch was out gets nothing at all (app.js renderInTab).
   Shared by replay and by a resumed session's backfill — the two differ only in
   whether the closing «گفتگو از سر گرفته شد» line is added. */
function renderInto(tab, events, resumedNote = false) {
  tabBridge?.renderIn(tab, (node) => {
    node.replaceChildren();
    resetTurn();
    state.toolCards.clear();
    state.turnEdits = new Map();   // this render's own turns only
    // A finished transcript in one synchronous loop: every append() would ask
    // "is the reader at the bottom?" and force a layout to answer, hundreds of
    // times, about a view that is not on screen yet. The answer is only needed
    // once, below.
    bulkAppend(() => {
      for (const event of events ?? []) renderEvent(event);
      endReplayMarks();   // the last turn's change card: a replay has no settle
      if (resumedNote) bubble("assistant", FA.resumed).classList.add("meta");
    });
    // Unhide the column FIRST (pcg-256): an empty one is `.cell.home`, whose
    // log is display:none, and a scroll written into a hidden box is dropped.
    // The observer that would unhide it runs only after this returns, so the
    // transcript showed at its first message.
    const cell = tabBridge?.cells?.().find((c) => c.log === node);
    if (cell) syncHome(cell);
    node.scrollTop = node.scrollHeight;   // a replay opens at its newest message
  });
}

/* A RELOADED WINDOW REPAINTS ITS TRANSCRIPT.

   A conversation's rows have two sources and only one of them survives a
   reload. Live events are published to the hub, which replays its whole
   per-tab backlog to a fresh window; a resumed session's history is fetched
   HERE (renderInto above) and published nowhere, and the resumed CLI never
   re-emits it either — that fetch is why this function exists at all. So a
   window reloaded onto a resumed conversation subscribed, got the status line
   and the usage and nothing that draws a message row, and showed the greeting
   over a transcript sitting on disk.

   Fetching it again is the whole fix, and it belongs at the one moment a tab
   is put on screen (app.js placeIn) rather than in any caller: boot, `/split`,
   a switch and the sidebar all route through that point, and the already-open
   short-circuit in resumeSession() below is correct as it stands.

   Best-effort chrome the user did not ask for: a fetch that fails, or a
   conversation with nothing said in it yet, leaves the column showing exactly
   what it shows today. */
const backfilled = new Set();

/* ONCE per tab per page load. Parking and replacing a tab calls placeIn()
   again and again, and re-fetching a transcript this window already has would
   clear the live rows that arrived since. */
export function backfillTab(tab) {
  const entry = openTabEntry(tab);
  if (!entry?.session_id || backfilled.has(tab)) return;
  backfilled.add(tab);
  (async () => {
    let history;
    try {
      history = await api("/api/session?id=" + encodeURIComponent(entry.session_id)
                          + "&cwd=" + encodeURIComponent(entry.cwd || "")
                          + worktreeQuery(entry.worktree));
    } catch (err) {
      return;
    }
    if (!history.events?.length) return;
    // resumedNote false: the reader was already looking at this conversation,
    // so «گفتگو از سر گرفته شد» on every reload would be a lie about what just
    // happened. renderInTab (through renderInto) resolves the destination
    // AFTER the await, so a tab parked or closed while this was in the air
    // paints into its own buffer, or into nothing.
    renderInto(tab, history.events);
  })();
}

/* Every column's, not just the focused one's: a replay banner left standing in
   a column whose conversation has moved on is an offer to resume something the
   reader is already looking at. */
function hideBanner() {
  for (const cell of tabBridge?.cells?.() ?? []) {
    const banner = cui(cell).banner;
    if (banner) banner.hidden = true;
  }
}

function showReplayBanner(sessionId, projPath, worktree) {
  // The banner belongs to the column the replay was rendered into, which is
  // the one the keyboard is in (tabBridge.active() is the focused cell's tab).
  const banner = cui(focusedRef()).banner;
  if (!banner) return;
  banner.replaceChildren();
  const text = document.createElement("span");
  text.setAttribute("dir", "auto");
  text.textContent = FA.replaying;
  const cont = document.createElement("button");
  cont.type = "button";
  cont.textContent = FA.continueSession;
  cont.addEventListener("click", () => resumeSession(sessionId, projPath, worktree));
  banner.append(text, cont);
  banner.hidden = false;
}

/* Resuming is a SPAWN now: the conversation opens in a tab of its own and
   everything already running keeps running. The server answers `adopted: true`
   when that session was live all along, and then there is nothing to resume —
   only a tab to switch to. */
async function resumeSession(sessionId, projPath, worktree) {
  const live = openTabs.find((t) => t.session_id === sessionId)?.tab;
  if (live) {
    await tabBridge?.switchTo(live);
    return;
  }
  hideBanner();
  let data;
  try {
    // `worktree` carries the session back into the tree it was started in:
    // --resume + --worktree reuses it rather than making a second one.
    data = await api("/api/session/resume",
                     { session_id: sessionId, path: projPath, worktree });
  } catch (err) {
    reportOpenFailure(err);
    return;
  }
  // The history below is this tab's backfill: without the mark, putting the
  // tab on screen fetched the same transcript a second time (backfillTab).
  if (!data.adopted) backfilled.add(data.tab);
  await tabBridge?.switchTo(data.tab);
  if (data.adopted) return;   // it was already on screen in that tab
  // The switch can be refused (that tab is gone) or overtaken by the user, and
  // it swallows the failure — so the window-level facts are only true if the
  // resumed conversation is the one actually being looked at.
  if (tabBridge?.active?.() === data.tab) {
    currentSession = sessionId;
    if (projPath) setChrome(projPath);
  }
  // A resumed CLI does not re-emit the conversation, so the new tab's view
  // would be empty: replay the transcript into it, through the one renderer.
  let history;
  try {
    history = await api("/api/session?id=" + encodeURIComponent(sessionId)
                        + "&cwd=" + encodeURIComponent(projPath || currentCwd)
                        + worktreeQuery(worktree));
  } catch (err) {
    return;   // the session IS resumed; only its backfill failed to arrive
  }
  renderInto(data.tab, history.events, true);
  refreshProjects();
}

/* «گفتگوی جدید» and the folder picker both land here, and both now OPEN one
   more conversation instead of killing the one that was running. */
async function switchProject(folder, worktree) {
  if (!folder) return;
  hideBanner();
  try {
    // `worktree: "auto"` asks the server to open this one in a git worktree of
    // its own and to name it; anything else here is the ordinary new chat.
    const data = await api("/api/project/open", { path: folder, worktree });
    await tabBridge?.switchTo(data.tab);
    // The new tab's CLI has not said anything yet, so its own scope is empty:
    // seed the folder it was opened in rather than leaving the previous
    // conversation's name in the topbar for a second.
    setStatus({ cwd: data.cwd });
    setCurrentSession(null);
    setChrome(data.cwd);
    refreshProjects();
  } catch (err) {
    reportOpenFailure(err);
  }
}

/* The one failure a user can actually cause here: six conversations already
   open. The server answers 409 with `max_tabs`; api() throws with the status in
   its message, which is the same shape agents.js reads a 404 out of. */
/* A new conversation from one message (pcg-ahh.4, the VS Code extension's
   «Fork conversation from here»; the terminal edition's chrome.js has the
   same function). The server spawns the copy with the CLI's own
   --resume-session-at; the conversation it came from is never cut. A forked
   CLI does not re-emit what it kept, so the new conversation is drawn from the
   source transcript, cut at the same message: through it for an answer,
   before it for something the person said — whose words then go back into
   the new prompt to be changed and sent again. */
export async function forkFrom({ el, uuid, before = false, text = "" }) {
  // The pane the message is drawn in names the conversation it belongs to.
  const tab = tabBridge?.cells?.().find((c) => c.root?.contains(el))?.tab;
  const entry = tab ? openTabEntry(tab) : null;
  if (!entry?.session_id || !uuid) return void bubble("error", FA.forkFailed);
  let data;
  try {
    data = await api("/api/session/fork", { tab, at: uuid, before });
  } catch (err) {
    return void bubble("error", /-> 409$/.test(err?.message ?? "") ? FA.maxTabs : FA.forkFailed);
  }
  let events = [];
  if (data.at) {
    try {
      const history = await api("/api/session?id=" + encodeURIComponent(entry.session_id)
                                + "&cwd=" + encodeURIComponent(entry.cwd || "")
                                + worktreeQuery(entry.worktree));
      const all = history.events ?? [];
      const at = all.findIndex((ev) => ev.uuid === uuid);
      events = at < 0 ? [] : all.slice(0, before ? at : at + 1);
    } catch (err) {
      events = [];   // the copy exists; only its picture of the past is missing
    }
  }
  backfilled.add(data.tab);   // drawn right here, from the source transcript
  await switchToTab(data.tab);
  renderInto(data.tab, events);
  if (tabBridge?.active?.() === data.tab) {
    bubble("assistant", FA.forkDone).classList.add("meta");
    tabBridge?.cells?.().find((c) => c.tab === data.tab)?.composer
      ?.restoreDraft(text, data.attachments ?? []);
  }
  refreshProjects();
}

/* /rewind (composer.js): THIS conversation cut back to before one of the
   person's messages, in place — the TUI's /rewind, where forkFrom above makes
   a copy instead. The CLI makes the cut (server.py rewind_session); the column
   is then drawn again from the transcript, which the server reads with the cut
   applied, so what is on screen is exactly what a reload shows. The message's
   words (and images) go back into the prompt. The terminal edition's chrome.js
   has the same function. */
export async function rewindTo(tab, uuid) {
  const entry = tab ? openTabEntry(tab) : null;
  if (!entry?.session_id || !uuid) return void bubble("error", FA.rewindFailed);
  let data;
  try {
    data = await api("/api/session/rewind", { tab, uuid });
  } catch (err) {
    return void bubble("error", FA.rewindFailed);
  }
  // Turns came off the tail even when it stopped short: draw what is left.
  if (data.steps) {
    try {
      const history = await api("/api/session?id=" + encodeURIComponent(entry.session_id)
                                + "&cwd=" + encodeURIComponent(entry.cwd || "")
                                + worktreeQuery(entry.worktree));
      renderInto(tab, history.events);
    } catch (err) {
      // The cut is made; the next reload draws it.
    }
  }
  if (tabBridge?.active?.() !== tab) return;
  if (!data.ok) {
    return void bubble("error", data.reason === "turn_running" ? FA.rewindBusy : FA.rewindFailed);
  }
  bubble("assistant", FA.rewindDone).classList.add("meta");
  tabBridge?.cells?.().find((c) => c.tab === tab)?.composer
    ?.restoreDraft(data.text ?? "", data.attachments ?? []);
}

function reportOpenFailure(err) {
  const message = err?.message ?? "";
  // 400 reaches here from one place only: a worktree was asked for in a folder
  // that is not a git repository (server.py resolve_worktree).
  if (/-> 400$/.test(message)) return void bubble("error", FA.notGitRepo);
  bubble("error", /-> 409$/.test(message) ? FA.maxTabs : FA.sendFailed);
}

/* --- init ------------------------------------------------------------------ */

/* Every side effect this module used to run at load time. app.js calls it once,
   in the same order the single-file version ran in. The WINDOW half only — the
   per-column half is initCellChrome() below, which app.js runs once per cell
   (and again for a cell `/split 4` adds). */
export function initChrome() {
  if (ui.projects) {
    document.getElementById("brand").textContent = FA.appName;
    document.getElementById("btn-new-label").textContent = FA.newChat;
    document.getElementById("projects-title").textContent = FA.projects;
    document.getElementById("btn-help-label").textContent = FA.help;
    // The help page is served, so it needs the token like every other request.
    document.getElementById("btn-help").href =
      "/static/help.html?t=" + encodeURIComponent(token);

    ui.btnNew.addEventListener("click", () => switchProject(currentCwd));

    loadProjects();
  }
}

/* The per-column half, run once per cell as app.js stamps it. Everything here
   is cell-local, which is why it cannot live in initChrome(): there are N of
   each, and a `document.querySelector` would have found column 1 every time. */
export function initCellChrome(cell) {
  const u = cui(cell);
  if (!u.home) return;      // spec-test.html carries no home markup
  new MutationObserver(() => syncHome(cell)).observe(cell.log, { childList: true });
  u.home.hidden = false;    // visibility is class-driven from here on

  /* The home state presses controls that already exist — the folder picker,
     the composer's own send, the help button — so there is no second
     implementation to keep in sync. Each presses THIS column's control: the
     folder chip and the composer are the ones beside it, not cell 1's. */
  cell.root.querySelector(".hw-label").textContent = FA.homeWhere;
  u.hwFolder?.addEventListener("click", () => u.projChip.click());
  cell.root.querySelector(".hr-title").textContent = FA.homeRecent;
  const suggest = cell.root.querySelector(".home-suggest");
  for (const text of FA.homeSuggest) {
    const chip = document.createElement("button");
    chip.type = "button";
    chip.className = "hs-chip";
    chip.textContent = text;
    chip.addEventListener("click", () => {
      // The chip's own label goes into the composer verbatim, so the user
      // sees exactly what is being sent — no hidden prompt.
      cell.composer.input.value = text;
      cell.root.querySelector(".composer").requestSubmit();
    });
    suggest.append(chip);
  }
  const help = document.createElement("button");
  help.type = "button";
  help.className = "hs-help";
  help.textContent = FA.homeHelp;
  help.addEventListener("click", () => document.getElementById("btn-help").click());
  suggest.append(help);

  u.projChip?.addEventListener("click", async () => {
    // Blocks in a child process while the native dialog is up.
    try {
      const { path } = await api("/api/project/pick", {});
      if (path) await switchProject(path);
    } catch (err) {
      bubble("error", FA.sendFailed);
    }
  });

  syncHome(cell);
}

/* `/split 1|2|4` and the window bar's segmented control (js/app.js owns the
   grid, because it owns the cells). This is the one-way bridge js/composer.js
   already uses for switchToTab — it cannot import the entry module. */
export function splitView(n) {
  return tabBridge?.split?.(n) ?? false;
}

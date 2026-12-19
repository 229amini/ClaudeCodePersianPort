/* ============================================================================
   Window-local commands — V2-PLAN §3.5.

   The TUI has these and the pipe does not, so the window answers them itself.
   Sending one to the CLI as text buys nothing: measured (§5.7), an unknown
   command is refused locally, for free, with a full uuid lifecycle — which is
   a refusal row in the transcript where the user asked for an action.

   NOT here, on purpose:
     /model /effort /output-style /permissions /clear   composer.js
        LIFECYCLE_VERBS — they change wrapper state and v2.4 built them.
     /bash                                              composer.js runBash()
        it IS the `!` path (§3.2); a second copy would drift from it.
     /theme                                             neither, deliberately —
        see V2-PLAN §8.12. It falls through to the CLI, which refuses it
        locally and free.

   `/help` WAS in that list until v2.6, which is the phase that owns its text
   (§8.11A). It is here now, and it is generated from the tables below.

   Every entry is SYNCHRONOUS and answers true/false: false means "not mine",
   and the caller then sends the line to the CLI as ordinary text, exactly as
   a lifecycle verb with nothing to offer does. Work that needs the network is
   started and left to finish on its own — a command that awaited its own
   answer would hold the composer shut while the CLI thinks.

   Imports: this module is imported BY composer.js and imports nothing that
   imports it back, so it adds no edge to the render↔chrome↔composer cycle
   app.js documents.
   ========================================================================= */
"use strict";

import { api, remote } from "./api.js";
import { pathEl } from "./bidi.js";
import { bubble, label, glyph, state, postureText } from "./render.js";
import { focusSessions, chooseProject, switchToTab, splitView, rewindTo } from "./chrome.js";
import { effortLabel, styleLabel } from "./controls.js";
import { unfoldAgents } from "./agents.js";
import { toggleFocus } from "./focus.js";
import { openLogin } from "./login.js";
import { pickServerFolder } from "./folders.js";

const FA = window.STRINGS;

/* Every command here reads or writes ONE conversation, so each one takes the
   `cell` it was typed in: its column (`cell.log`), its picker
   (`cell.controls`) and its tab, which every session-scoped POST below now
   carries explicitly (MA3 §2). Nothing in this module is per-cell state, so it
   stayed a plain table rather than becoming a third factory. */

/* A local answer is a `meta` row: the same shape «متوقف شد» and the permission
   notes already use. It is not an assistant message and must never look like
   one — nothing here reached the model. */
function note(text) {
  return bubble("meta", text);
}

function notePath(text, path) {
  const el = bubble("meta", "");
  el.append(label(text + " "), pathEl(String(path ?? "")));
  return el;
}

/* --- /copy, /export --------------------------------------------------------

   Both read the column. The window already HAS the conversation as text (it
   drew it), so neither command reads a transcript file: a second reader would
   be a second answer to "what was said", and the two would disagree the first
   time the renderer changed. */

function lastAnswer(cell) {
  const rows = [...cell.log.querySelectorAll(".msg.assistant:not(.meta)")];
  return rows[rows.length - 1] ?? null;
}

/* innerText is deliberately what is read — it is the text as the reader saw it,
   line breaks and all — but it omits the body of a CLOSED <details>, and every
   tool, diff and shell card is closed by default. So an export of a real
   session was the sentences with all the work missing. Opened and put straight
   back: no frame is painted between the two, because nothing here awaits. */
function textOf(el) {
  const shut = [...el.querySelectorAll("details:not([open])")];
  if (el.tagName === "DETAILS" && !el.open) shut.push(el);
  for (const card of shut) card.open = true;
  try {
    return (el.innerText || el.textContent || "").trim();
  } finally {
    for (const card of shut) card.open = false;
  }
}

function copyLast(arg, cell) {
  const el = lastAnswer(cell);
  if (!el) { note(FA.cmdCopyEmpty); return true; }
  // Secure context: the window is served from 127.0.0.1, which counts as one.
  // It can still be refused (no user gesture, no focus), and a silent failure
  // on a copy is the worst kind — the user pastes the previous clipboard.
  navigator.clipboard?.writeText(textOf(el))
    .then(() => note(FA.cmdCopied))
    .catch(() => bubble("error", FA.cmdCopyFailed));
  return true;
}

/* Plain text, in the order it was said. Tool cards go in whole — a card is
   what the window showed, and an export that silently dropped the work is not
   a record of the session. */
function transcriptText(cell) {
  const out = [];
  for (const node of cell.log.children) {
    // The «earlier messages» row of a long history is a control, not a turn.
    if (node.hidden || node.classList.contains("history-earlier")) continue;
    const text = textOf(node);
    if (!text) continue;
    if (node.classList.contains("msg") && node.classList.contains("user")) {
      out.push(FA.exportYou + "\n" + text);
    } else if (node.classList.contains("msg")
               && node.classList.contains("assistant")
               && !node.classList.contains("meta")) {
      out.push(FA.exportClaude + "\n" + text);
    } else {
      out.push(text);
    }
  }
  return out.join("\n\n");
}

function exportTranscript(arg, cell) {
  const text = transcriptText(cell);
  if (!text) { note(FA.cmdExportEmpty); return true; }
  if (remote) {
    // A file on the server is not one the person can open from here: the
    // browser saves it on THIS machine instead (api.js `remote`).
    const stamp = new Date().toISOString().slice(0, 19).replace(/[-:]/g, "").replace("T", "-");
    const name = `export-${stamp}.md`;
    const link = Object.assign(document.createElement("a"), {
      href: URL.createObjectURL(new Blob([text], { type: "text/markdown;charset=utf-8" })),
      download: name,
    });
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 0);
    notePath(FA.cmdExportedDownload, name);
    return true;
  }
  api("/api/export", { text })
    .then((data) => notePath(FA.cmdExported, data.path))
    .catch(() => bubble("error", FA.cmdExportFailed));
  return true;
}

/* --- /status ---------------------------------------------------------------

   The TUI's status block (§3.3). Every value on it is already in this tab's
   own status object — the status line under the prompt paints from the same
   place — so this asks nothing of the CLI and works while a turn is running.
   The version comes off the welcome box, which the server stamped. */
function statusBlock(arg, cell) {
  const s = state.status;
  const version = cell.root.querySelector(".wel-ver")?.textContent?.trim();
  const rows = [
    [FA.statusVersion, version],
    [FA.slModel, s.model],
    [FA.slFolder, s.cwd],
    [FA.slSession, s.sessionId],
    [FA.slMode, postureText(s.posture ?? s.mode)],
    [FA.slEffort, s.effort && effortLabel(s.effort)],
    [FA.slStyle, s.style && styleLabel(s.style)],
    // What left the status line for this block.
    [FA.slContext, typeof s.context === "number" && Math.round(s.context) + "%"],
    [FA.slCost, typeof s.cost === "number" && "$" + s.cost.toFixed(4)],
    [FA.slQuota, typeof s.quota === "number" && Math.round(s.quota) + "%"],
  ].filter(([, value]) => value);
  return cell.controls.openPicker("status", FA.statusTitle,
                                  rows.map(([name, value]) => ({ key: "", title: name,
                                                                 note: String(value) })),
                                  null);
}

/* --- /resume ---------------------------------------------------------------

   §3.3's one row that does not render into the column: the sidebar already
   lists every session, so the command moves the KEYBOARD there rather than
   building a second list beside it. */
function resumeList() {
  if (!focusSessions()) return false;   // nothing to resume: not our command
  note(FA.cmdResumeHint);
  return true;
}

/* --- /cd ---------------------------------------------------------------------

   One conversation has exactly one cwd (server.py spawns the CLI in it): open
   the folder, which spawns a tab the way the sidebar's own folder button does.
   With no argument the native picker asks. */
function changeFolder(arg) {
  chooseProject(arg);
  return true;
}

/* --- /add-dir -----------------------------------------------------------------

   The TUI's /add-dir: one more folder THIS conversation's file tools may use.
   The server relaunches the same conversation with --add-dir (server.py
   ClaudeSession.add_dir) and puts the model, effort and posture back. Not
   while a turn runs — the relaunch would end it. With no argument the picker
   asks. */
async function addDir(arg, cell) {
  let folder = (arg ?? "").trim().replace(/^"(.*)"$/, "$1");
  if (!folder) {
    try {
      folder = remote ? (await pickServerFolder())?.path
                      : (await api("/api/project/pick", {})).path;
    } catch {
      bubble("error", FA.sendFailed);
      return;
    }
    if (!folder) return;
  }
  try {
    const data = await api("/api/add-dir", { tab: cell.tab, path: folder });
    notePath(data.already ? FA.addDirAlready : FA.addDirDone, data.path);
  } catch (err) {
    const status = String(err?.message ?? "");
    bubble("error", status.endsWith("409") ? FA.addDirBusy
                  : status.endsWith("400") ? FA.addDirBad : FA.addDirFailed);
  }
}

function addDirVerb(arg, cell) {
  addDir(arg, cell);
  return true;
}

/* --- /branch ---------------------------------------------------------------

   `--fork-session`: a copy of this conversation in its own session, measured
   in §5.5. The original keeps running in its own tab — that is the whole
   point of a branch — and the sidebar lists both with no new code. */
function branch(arg, cell) {
  api("/api/session/fork", { tab: cell.tab })
    .then(async (data) => {
      // The note goes in AFTER the switch, so it lands in the branch's own
      // column: switching tabs swaps the render target, and a line written
      // before it would be left behind in the conversation that was forked.
      await switchToTab(data.tab);
      note(FA.cmdBranchDone);
    })
    .catch(() => bubble("error", FA.cmdBranchFailed));
  return true;
}

/* --- /rewind ----------------------------------------------------------------

   The TUI's /rewind: pick one of your messages and the conversation goes back
   to just before it, in place, with its words back in the prompt. -p refuses
   the command as text; the server drives the control subtype
   (server.py rewind_session) and chrome.js draws the column again. Files are
   not put back here; that is the change card's «برگرداندن تغییرها» (rewind_files).

   The list is the person's messages this column has drawn, newest first (the
   TUI's order). A turn in flight cannot be cut — the CLI says turn_running —
   so that is said here instead of opening a list that would only fail. */
function previewOf(msg) {
  const copy = msg.cloneNode(true);
  copy.querySelectorAll(".msg-acts, button").forEach((n) => n.remove());
  const text = (copy.textContent ?? "").replace(/\s+/g, " ").trim();
  return text.length > 90 ? text.slice(0, 90) + "…" : text;
}

function rewindPicker(arg, cell) {
  if (state.outstanding?.size) { note(FA.rewindBusy); return true; }
  const rows = [...cell.log.querySelectorAll(".msg.user[data-uuid]:not(.side)")].reverse()
    .map((msg) => ({ key: msg.dataset.uuid, title: previewOf(msg) || FA.rewindImageOnly }));
  if (!rows.length) { note(FA.rewindEmpty); return true; }
  return cell.controls.openPicker("rewind", FA.rewindTitle, rows,
                                  (row) => row?.key && rewindTo(cell.tab, row.key));
}

/* --- /btw ------------------------------------------------------------------

   `side_question` (§5.4): routed, answered out of band, and it COSTS A TURN.
   The window says so before it sends — a question that looks free and is not
   is the one thing this row must not do. The answer is not a turn in the
   conversation either, so it renders as a side row (`※`) rather than as an
   assistant message. */
function sideRow(kind, text) {
  const el = bubble(kind, "");
  el.classList.add("side");
  el.append(glyph("※", { cls: "side-mark" }), label(text));
  return el;
}

function sideQuestion(text, cell) {
  // `/btw` alone is not a question -- and falling through sent it to the CLI
  // as text, which answers it with nothing: «sent», then silence.
  if (!text) { note(FA.cmdBtwUsage); return true; }
  // The side panel (js/sidepanel.js) keeps side questions as saved side chats.
  // It claims the question by cancelling this event; a page without the panel
  // (the spec harness) leaves it unclaimed and the answer lands inline below.
  const claimed = !window.dispatchEvent(new CustomEvent("pcg:btw", {
    cancelable: true, detail: { text, tab: cell.tab } }));
  if (claimed) return true;
  sideRow("user", text);
  note(FA.cmdBtwCost);
  api("/api/control", { subtype: "side_question", params: { question: text },
                        tab: cell.tab })
    .then((data) => {
      // `response` is null when the model refused and a fallback model
      // answered instead (§5.4): that answer is in `refusal_fallback.content`.
      const reply = data.response ?? {};
      const answer = data.ok && (reply.response ?? reply.refusal_fallback?.content ?? "");
      if (answer) sideRow("assistant", String(answer));
      else bubble("error", FA.cmdBtwFailed);
    })
    .catch(() => bubble("error", FA.cmdBtwFailed));
  return true;
}

/* --- /config, /hooks, /memory, /keybindings --------------------------------

   The CLI edits these in a terminal editor it owns; the window opens the real
   file in whatever this machine edits text with. `what` is a KEY into a fixed
   map on the server (server.py known_files) — never a path from the page. */
function openFile(what, cell) {
  // `tab` explicit, like every other session-scoped POST here (MA3 §2): the
  // server resolves the project file off `session.cwd` for `tab or self.active`,
  // and the active tab is not necessarily the column this was typed in.
  api("/api/open-file", { what, tab: cell?.tab })
    // `opened: false`: no desktop on the server -- the file is there, named.
    .then((data) => notePath(data.opened === false ? FA.cmdOpenRemote : FA.cmdOpened, data.path))
    .catch(() => bubble("error", FA.cmdOpenFailed));
  return true;
}

/* Two memory files, and the CLI asks which one too. */
function memoryPicker(arg, cell) {
  return cell.controls.openPicker("memory", FA.memoryTitle, [
    { key: "memory", title: FA.memoryUser, note: FA.memoryUserNote },
    { key: "project-memory", title: FA.memoryProject, note: FA.memoryProjectNote },
  ], (row) => openFile(row.key, cell));
}

/* --- /split ------------------------------------------------------------------

   How many conversations are on screen at once (MA3): 1, 2 or a 2x2. The grid
   itself is app.js's — it owns the cells — so this goes through chrome.js's
   one-way bridge, the same arrow /branch already uses for switchToTab.

   A bad argument does NOT fall through to the CLI: `/split 3` is unmistakably
   aimed at this window, and a refusal row from the model is a worse answer than
   the one line saying which numbers exist. */
const SPLITS = new Set([1, 2, 3, 4]);   // split view, up to 4 (wiki/codex-blend-redesign.md)

/* Persian and Arabic-Indic digits both reach the box — the composer is where a
   Persian keyboard types. `choice.js` has the same trap for `e.key`. */
function latinDigits(text) {
  return text.replace(/[۰-۹٠-٩]/g,
                      (d) => String((d.charCodeAt(0) & 0xF)));
}

function splitGrid(arg) {
  const n = Number(latinDigits(String(arg ?? "").trim()));
  if (!SPLITS.has(n)) {
    note(FA.cmdSplitUsage);
    return true;
  }
  if (!splitView(n)) return false;   // no grid here (the spec harness): not ours
  // «قاب», not «ستون»: since the grid fits N (§D6) most layouts are rows of
  // panes, and a sentence counting columns would be wrong more often than not.
  note(FA.cmdSplitDone.replace("{n}", n.toLocaleString("fa-IR")));
  return true;
}

/* --- /tasks ----------------------------------------------------------------

   Background helpers already have a strip above the composer (agents.js), and
   it hides finished rows by default. `/tasks` is the TUI's name for "show me
   what is running", so it unfolds that strip rather than building a second
   list of the same registry. */
function tasks() {
  if (!unfoldAgents()) note(FA.cmdTasksEmpty);
  return true;
}

/* --- /help -----------------------------------------------------------------

   §3.3 asks for «the TUI's help text, translated». The TUI's help SCREEN is a
   page about a terminal program — how to launch it, which flags it takes,
   where its docs are — and a window that is already open answers none of those
   questions. What translates is the screen's job: what can I ask this window
   to do, and with which key.

   So the list is GENERATED from the command tables, not written out. A verb
   the window answers and this list does not name would be a command nobody
   could find; a row here with nothing behind it would be a promise the window
   cannot keep. test_strings.py fails on either, which is the same discipline
   the `?` sheet already lives by (v2.3 decision 12).

   `LIFECYCLE_VERBS` and `ARG_VERBS` live in composer.js, which imports THIS
   module — so they cannot be imported back without closing a cycle. They are
   named here and the gate compares the two files instead: one arrow, checked. */
const COMPOSER_VERBS = ["bash", "model", "effort", "output-style",
                        "permissions", "clear"];

/* The order the rows are drawn in: what the window does for the CONVERSATION
   first, then what it opens on the machine, then the settings. Object key
   order would work and would also silently reorder the help the next time
   someone alphabetised a table. */
const HELP_ORDER = ["help", "resume", "status", "copy", "export", "rewind", "branch",
                    "btw", "bash", "tasks", "focus", "split", "cd", "add-dir", "memory",
                    "config", "hooks", "keybindings", "model", "effort",
                    "output-style", "permissions", "clear", "login", "logout"];

function helpRows() {
  const rows = HELP_ORDER.map((verb) => ({
    key: "",
    // The verb is Latin in an RTL row; `dir="auto"` on the title element
    // isolates it, which is why it can be written as plain text here.
    title: "/" + verb,
    note: FA.cmdHelp?.[verb] ?? "",
  }));
  // The two keys that open the other two lists — the CLI's own commands and
  // the key sheet — and then the guide, which is the only row that acts.
  rows.push({ key: "", title: "/", note: FA.helpSlash },
            { key: "", title: "?", note: FA.helpKeys },
            { key: "guide", title: FA.helpGuide, note: FA.helpGuideNote });
  return rows;
}

function helpBlock(arg, cell) {
  return cell.controls.openPicker("help", FA.helpTitle, helpRows(), (row) => {
    if (row?.key === "guide") window.open("/static/help.html", "_blank", "noopener");
  });
}

/* --- /focus -----------------------------------------------------------------

   Focus view (focus.js): every turn's steps behind one row. The same switch as
   Ctrl+Alt+F; the line says which way it went, since the change is the
   absence of rows and is easy to miss. */
function focusView() {
  note(toggleFocus() ? FA.focusOn : FA.focusOff);
  return true;
}

/* --- the table -------------------------------------------------------------

   `arg` is whatever followed the verb, trimmed. A verb that ignores its
   argument still receives it: `/status now` is not `/status`, and the caller
   decides what to do with a command that answers false. */
export const WINDOW_COMMANDS = {
  help: helpBlock,
  resume: resumeList,
  status: statusBlock,
  copy: copyLast,
  export: exportTranscript,
  cd: changeFolder,
  "add-dir": addDirVerb,
  rewind: rewindPicker,
  branch,
  btw: sideQuestion,
  config: (arg, cell) => openFile("settings", cell),
  hooks: (arg, cell) => openFile("settings", cell),
  keybindings: (arg, cell) => openFile("keybindings", cell),
  memory: memoryPicker,
  tasks,
  focus: focusView,
  split: splitGrid,
  // -p answers "/login isn't available"; js/login.js runs `claude auth login`.
  login: openLogin,
  logout: openLogin,
};

/* Returns false when the verb is not one of ours, or when the one it names had
   nothing to do — both mean "send it to the CLI as text". */
export function runWindowCommand(verb, arg, cell) {
  const run = WINDOW_COMMANDS[verb];
  if (!run) return false;
  return run(arg, cell) !== false;
}

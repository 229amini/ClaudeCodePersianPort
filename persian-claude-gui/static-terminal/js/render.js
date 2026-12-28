/* ============================================================================
   The renderer: stream events -> DOM.

   ONE RENDERER, TWO SOURCES (plan §B-4). renderEvent() is fed by the live SSE
   stream (app.js) and by replayed ~/.claude/projects/<cwd>/*.jsonl history
   (chrome.js). Do not fork a second history path.

   Anything that renders model or user text goes through renderMarkdown() so the
   two BiDi passes in bidi.js run on it.
   ========================================================================= */
"use strict";

import { renderMarkdown, pathEl, linesAuto, fillInline, autoDir } from "./bidi.js";
/* Cyclic on purpose: the renderer drives the sidebar, and the sidebar replays
   through the renderer. Only hoisted function declarations cross this edge, and
   only at event time — never while the modules are still evaluating. */
import {
  setChrome, refreshProjects, setCurrentSession, forkFrom,
} from "./chrome.js";
/* The permission dialog moved out of chrome.js at MA3-T1: it is per cell, and
   the sidebar is not. Same cycle rules — nothing crosses at evaluation time. */
import { showPermission, dismissPermission } from "./perm.js";
import { isAway } from "./composer.js";
import { api, token } from "./api.js";
import { getSetting } from "./settings.js";
import { cliUpdateRow } from "./cliupdate.js";
import { tellHost } from "./hosts.js";
/* A leaf (it imports only api.js): the usage wall's account buttons. */
import { wallAccounts, withMail } from "./login.js";
import { paintRing, noteCache, paintCache, liveContext } from "./bar.js";
import { scheduleFocus } from "./focus.js";
import { decorate, setPinned, paintRail, jumpTo, changeCard, pinLabel, markTurnEnd, thumbs,
         foldLong, openDiff, closeDiff } from "./marks.js";
/* Only the two label helpers are still module-level in controls.js; everything
   that PAINTS is per cell now and is reached through `state.cell.controls`
   (the APPLY table below). */
import { effortLabel, styleLabel } from "./controls.js";
/* Cyclic for the same reason chrome.js is: the agents drawer replays a
   background agent's transcript back through this renderer. Same invariant —
   nothing crosses the edge until event time. */
import { refreshAgents, resetAgents, noteTaskProgress } from "./agents.js";

const FA = window.STRINGS;

/* `let`, not `const`: withRenderTarget() below points it somewhere else for the
   length of one replay. Every append in this file goes through it.

   NOT resolved at module-evaluation time any more (MA3-T2): the columns are
   stamped from a <template> by app.js, which runs last, so there is no `.log`
   in the document while this module is evaluating. setFocusedCell() below is
   what points these two at the column the keyboard is in — which is exactly
   what "the default render target" has meant since the grid existed. */
let log = null;
/* `let` for the same reason `log` is: withRenderTarget() points it at the cell
   the scope belongs to. A background scope has no cell, so it points at nothing
   and setStatus() below returns before it is touched. */
let statusline = null;

/* WHICH CELL THE KEYBOARD IS IN (MA3-T2). app.js owns focus and tells this
   module; nothing here decides it. Two jobs in one call:

     - the DEFAULT render target. `state` mirrors the focused column's scope
       (app.js routeEvent), so an event for the focused tab is rendered with no
       withRenderTarget around it — and `log`/`statusline` have to be that
       column's, or it would paint into the one beside it.
     - the WINDOW-level gate below. A placed but unfocused column paints its own
       topbar and status line (that is `state.cell`), but it must not repaint the
       one sidebar, project list or agents strip: four conversations answering at
       once would each claim them. */
let focusedRef = null;

export function setFocusedCell(cell) {
  focusedRef = cell;
  log = cell?.log ?? null;
  statusline = cell?.statusline ?? null;
}

function onFocused() {
  return !!state.cell && state.cell === focusedRef;
}

/* The CLI's own wording for a turn the user stopped, seen in both live events
   and replayed transcripts: "[Request interrupted by user]" and
   "[Request interrupted by user for tool use]". */
const INTERRUPT_NOTE = /^\s*\[Request interrupted by user/;

/* A STOP IS DRAWN ONCE, from whichever of its two witnesses comes first. Live,
   the note above arrives and then the result: aborted_streaming, or
   aborted_tools when a permission was pending (measured 2026-10-07,
   probe_stop_records.py). A transcript keeps only the note - results are never
   written to disk - so a row drawn off the result alone vanished on every
   reload that repainted from the transcript (pcg-mkd). */
const STOP_REASONS = new Set(["aborted_streaming", "aborted_tools"]);

export function isStop(ev) {
  return STOP_REASONS.has(ev?.terminal_reason);
}

function stopRow() {
  const row = bubble("assistant", FA.stopped);
  row.classList.add("meta", "stopped");
  if (row.previousElementSibling?.classList.contains("stopped")) row.remove();
}

/* THE FIVE-HOUR WALL (pcg-k02, wiki/usage-limit-wall.md). The CLI says it in
   English twice - a synthetic reply «You've hit your limit · resets …» and an
   is_error result with api_error_status 429 - and then stops; the SERVER waits
   for the reset (server.py AUTO_RESUME_*) and sends the TUI's own hidden
   continuation prompt, which a replayed transcript shows as a user turn. One
   Persian row per wall says all of it, updated in place as the wait moves on:
   armed (with the reset time and «ادامه نده»), then fired, cancelled, or
   stale (with «ادامه بده»: the PC slept through the reset). */
const USAGE_WALL = /^You've hit your (?:\w+ )?limit/;
const AUTO_RESUME = /^Your claude\.ai usage limit has reset\. Continue the task/;
const RESUME_TIME = new Intl.DateTimeFormat("fa-IR", { hour: "2-digit", minute: "2-digit" });

function resumeRow(phase, at = null, account = null) {
  let row = [...log.querySelectorAll(".auto-resume")].at(-1);
  // A new row per wall (armed, or off); every later phase updates that row.
  const reuse = row && (phase === "armed" ? row.dataset.phase === "off"
    : phase !== "off" && row.dataset.phase === "armed");
  if (!reuse) {
    row = bubble("assistant");
    row.classList.add("meta", "auto-resume");
  }
  row.dataset.phase = phase;
  // "off": the settings page's «ادامهٔ خودکار» is off (Claude Desktop's
  // «Auto-continue when limits reset»), so nothing waits; one click waits out
  // this wall anyway, and that row then becomes the armed one in place.
  const when = at ? RESUME_TIME.format(new Date(at * 1000)) : "";
  const text = phase === "armed" ? FA.autoResumeArmed.replace("{t}", when)
    : phase === "off" ? FA.autoResumeOff.replace("{t}", when)
    : { fired: FA.autoResumeFired, cancelled: FA.autoResumeCancelled,
        stale: FA.autoResumeStale }[phase] ?? "";
  row.replaceChildren(phase === "fired" && account
    ? withMail(FA.autoResumeSwitched, account) : label(text, ""));
  const action = { armed: ["cancel", FA.autoResumeCancel], stale: ["now", FA.autoResumeNow],
                   off: ["arm", FA.autoResumeArm] }[phase];
  if (action) {
    const tab = state.tab;
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "resume-act";
    btn.textContent = action[1];
    btn.addEventListener("click", () => {
      btn.disabled = true;
      api("/api/auto_resume", { tab, action: action[0] }).catch(() => { btn.disabled = false; });
    });
    row.append(" ", btn);
  }
  return row;
}

/* A finished background agent reports itself as a <task-notification> block
   that the CLI then auto-submits as an ordinary `user` message — so left alone
   it renders as the USER pasting forty lines of XML at themselves, in both the
   live stream and history replay. The launch ack is the mirror image: its text
   is internal metadata (agentId, output_file) and it says so itself.
   Both measured — wiki/background-agents.md. */
const TASK_NOTE = /^\s*<task-notification>/;
// The CLI talking to itself on the live stream: `/compact` answers as a user
// turn reading «<local-command-stdout>Compacted </local-command-stdout>», with
// no isSynthetic. Replay already drops these (server.py CLI_ENVELOPE_RE).
const CLI_SELF = /^\s*<(local-command-[a-z]+|command-(name|message|args)|system-reminder)>/;
const ASYNC_LAUNCH = /^\s*Async agent launched/;
const BG_TASK_CHANGE = /^\s*(Command running in background with ID:|Command did not complete within .* moved to the background|Monitor started \(task|\{"message":"Successfully stopped task|\{"success":true,"message":"Resuming agent)/;

/* Plain text out of a tool_result's own `content` — either a bare string or
   the usual [{"type": "text", ...}] block array. Measured: 36 of 38 real
   launch acks on this machine arrive as the block-array shape, so testing
   ASYNC_LAUNCH against JSON.stringify(content) (an array, so it starts with
   "[") never matched and the ack fell through to the raw-output branch.
   Mirrors server.py's _tool_result_text — same shape, same fallback. */
function toolResultText(content) {
  if (typeof content === "string") return content;
  if (Array.isArray(content)) {
    return content.filter((p) => p?.type === "text").map((p) => p.text ?? "").join(" ");
  }
  return "";
}

/* The CLI's own phrasings for "this conversation will not fit any more".
   Matched loosely on purpose — the numbers in the real message are interpolated
   and the wording drifts across versions — but FATAL-ONLY, which is the part
   that had to be measured rather than guessed.
   Read out of the shipped bundle 2026-08-18. Fatal:

     "Context exceeds the {n}-token limit by {m} tokens — run /compact or
      /clear to continue."                                    (hard_limit)
     "Context limit reached · /compact or /clear to continue"  (the CLI's own
      context_limit → cleared_context_limit error, which CLEARS the session)
     "prompt is too long" / "input is too long for requested model"
      (the API's, and the pair the bundle's own overflow detector tests for)

   Deliberately NOT matched — these are warnings the CLI redraws and takes back
   by itself, and a notice that appears mid-work and vanishes reads as a
   malfunction to a non-technical user:

     "Context low ({n}% remaining) · Run /compact to compact & continue"
     "Context is {n} tokens past the {m}-token compaction window — run /compact
      to continue."

   Note both warnings say "/compact", never "/compact or /clear" — that phrase
   only appears in the two fatal messages, which is what makes it safe to keep
   as the drift catch-all. The percentage-driven notice (composer.js noteContext)
   is what covers the warning half; this door is only for the turn that failed
   outright, where no percentage ever arrives. */
const CONTEXT_EXHAUSTED =
  /context (exceeds|limit reached)|\/compact or \/clear|(prompt|input) is too long/i;

/* --- DOM builders --------------------------------------------------------- */

function atBottom() {
  return log.scrollHeight - log.scrollTop - log.clientHeight < 80;
}

/* A replay is N appends of a transcript that is already finished, so every one
   of its atBottom() reads is a forced layout for an answer nobody can act on —
   the view only has to end up at the bottom once. chrome.js renderInto() wraps
   its loop in this and scrolls itself afterwards. */
let bulk = 0;

export function bulkAppend(fn) {
  bulk++;
  try { fn(); } finally { bulk--; }
}

/* A synchronous subagent's own steps belong UNDER the Task row that dispatched
   them, not beside it (V2-PLAN §3.1, "render child tool rows indented under
   it"). Every such event names its parent (`parent_tool_use_id`), so the seam
   is the same one withRenderTarget() uses one level up: point the destination
   somewhere else for the length of a synchronous render and give it back.

   Non-null only inside withParent(), which is only ever called with a body
   this renderer built — an unknown parent falls through to the column, which
   is where those rows landed before this existed. */
let nest = null;

function withParent(body, fn) {
  if (!body) return fn();
  const saved = nest;
  nest = body;
  try { fn(); } finally { nest = saved; }
}

function append(el, { stick = true } = {}) {
  const wasAtBottom = stick && !bulk && atBottom();
  // Nested rows never ask toolHome(): they are not part of the column's run of
  // consecutive calls, and asking would end that run every time a helper
  // reported a step of its own.
  (nest ?? toolHome(el)).append(el);
  if (wasAtBottom) stickSoon(log);
  scheduleFocus(log);   // Focus view folds the new row too (focus.js)
  return el;
}

/* STAY PINNED TO WHAT THE ROW BECOMES, NOT TO WHAT IT WAS WHEN IT LANDED.
   Most rows are appended EMPTY and filled right after -- bubble() then the
   rendered markdown, userRow() then its text -- so a stick written at append
   time scrolled to the bottom of a blank row. The row then grew under the
   fold, the next append's atBottom() read "not at the bottom", and the
   transcript stopped following for good: the user saw the answer run off
   the bottom of the pane with the scrollbar already at its end. The write
   is repeated once the synchronous render is over, on the same box (`log`
   is swapped per render target, so it is captured, not re-read). */
const sticking = new Set();

function stickSoon(box) {
  box.scrollTop = box.scrollHeight;
  if (sticking.has(box)) return;
  sticking.add(box);
  queueMicrotask(() => {
    sticking.delete(box);
    box.scrollTop = box.scrollHeight;
  });
}

/* ONE DOM WRITE PER FRAME for the streaming bubble.
   A text delta used to rewrite the whole bubble (`textContent = state.
   streamText`) and then read the scroll offset back — an O(n) write plus a
   forced layout per TOKEN, so an answer of n tokens cost O(n²) relayouts while
   the user was reading it. The text still accumulates per delta; only the paint
   is coalesced onto the next frame, which is the rate the screen updates at
   anyway.

   The queue is keyed by the BUBBLE and carries its own target because
   withRenderTarget() swaps `log` and `state` for the length of a SYNCHRONOUS
   replay (a background tab, the agents drawer) — the rAF callback runs long
   after that swap is undone, so it must read neither. */
const paintQueue = new Map();   // bubble -> { target, text }
let paintFrame = 0;
/* How much of a streaming answer the per-frame direction measurement reads.
   See the call below — this is a cost bound, not a correctness one. */
const STREAM_DIR_SAMPLE = 2000;

function queueStreamText(el, target, text) {
  paintQueue.set(el, { target, text });
  if (paintFrame) return;
  paintFrame = requestAnimationFrame(() => {
    paintFrame = 0;
    for (const [node, { target: t, text: s }] of paintQueue) {
      // NOT `node.isConnected`: a parked tab's transcript lives in a DETACHED
      // buffer node (app.js), where every node reports disconnected and the
      // whole background conversation would stop painting. `contains` answers
      // the question that is actually being asked — is this still the bubble's
      // scroller — for an attached and a buffered target alike. The text lands
      // either way (it is one idempotent write, and a bubble that moved between
      // the queue and the frame must not lose a chunk); only the scroll needs
      // a box that really holds it.
      const live = t.contains(node);
      const stick = live && t.scrollHeight - t.scrollTop - t.clientHeight < 80;
      paintStream(node, s);
      // `.msg` is unicode-bidi:plaintext, which re-decides direction from the
      // paragraph's own FIRST strong character and ignores `dir` — so a
      // majority-Persian answer opening with a Latin term streams left-to-right
      // until the markdown render corrects it. Measure the accumulated text
      // instead, once per frame (`.streaming` in style.css is what lets the
      // attribute win). Same helper the settled blocks use — never a second
      // direction algorithm.
      //
      // BOUNDED, and only here: unbounded this is a regex scan of the whole
      // answer allocating an array of every matched character, ~60x/s for the
      // length of the stream — the O(n)-per-frame cost the coalescing above
      // exists to remove, put straight back beside it. The verdict is stable
      // long before this many characters, and when the message closes
      // applyDirection() re-measures the finished markdown exactly.
      autoDir(node, STREAM_DIR_SAMPLE);
      if (stick) t.scrollTop = t.scrollHeight;
    }
    paintQueue.clear();
  });
}

/* PROGRESSIVE MARKDOWN WHILE STREAMING.
   Text up to the last blank line OUTSIDE a code fence is a run of finished
   blocks: each is rendered once through renderMarkdown() - so it gets
   applyDirection and token isolation like any settled answer - and frozen.
   Only the block still being written stays plain text. Until the first block
   finishes the bubble is exactly what it always was, one text node.
   The final `assistant` render still replaces the whole bubble: it is the
   authority, and a construct that spans a blank line (a loose list) may
   reflow once there. */
const streamed = new WeakMap();   // bubble -> { done, frozen, tail }

function lastBlockEnd(s, from) {
  let at = from;
  let fence = false;
  let cut = from;
  while (at < s.length) {
    const nl = s.indexOf("\n", at);
    if (nl < 0) break;                       // an unfinished line decides nothing
    const line = s.slice(at, nl);
    if (/^\s{0,3}(```|~~~)/.test(line)) fence = !fence;
    else if (!fence && !line.trim() && at > from) cut = nl + 1;
    at = nl + 1;
  }
  return cut;
}

function paintStream(node, s) {
  let st = streamed.get(node);
  if (st && (s.length < st.done || !node.contains(st.tail))) {
    streamed.delete(node);                   // the text was replaced, not grown
    st = null;
  }
  const cut = lastBlockEnd(s, st?.done ?? 0);
  if (!st && !cut) {
    node.textContent = s;
    return;
  }
  if (!st) {
    const frozen = document.createElement("div");
    frozen.className = "stream-done";
    const tail = document.createElement("div");
    tail.className = "stream-tail";
    node.replaceChildren(frozen, tail);
    st = { done: 0, frozen, tail };
    streamed.set(node, st);
  }
  if (cut > st.done) {
    st.frozen.append(...renderMarkdown(s.slice(st.done, cut)).childNodes);
    st.done = cut;
  }
  st.tail.textContent = s.slice(st.done);
  autoDir(st.tail, STREAM_DIR_SAMPLE);
}

/* The queued paint is plain text and would land AFTER the markdown that
   replaces it, wiping a finished answer back to its own source. Both halves of
   ending a stream live here so neither can be forgotten: drop the pending
   paint, and take the bubble out of the live-stream direction rule. Must run
   immediately before the replaceChildren() that settles the bubble. */
function endStreamPaint(el) {
  if (!el) return;
  paintQueue.delete(el);
  streamed.delete(el);
  el.classList.remove("streaming");
}

/* A RUN IS ONE LINE. Every step between two
   sentences joins one run, and the run is ONE shut row that says what happened
   the way claude.ai/code says it — «یک فرمان اجرا شد، 5.png خوانده شد ‹». A
   lone call is a run too: the site draws «Used …: read documentation ›» for
   one call, and a single step drawn as a tool card among one-line runs was
   the scattered row the user reported. Opening the row lists the steps, each
   still its own card, so nothing is further than it was.

   What joins:
   - a tool card (`.tool`), counted by kind;
   - a thought WITH text (`.thinking`), not counted: the line says what
     HAPPENED. An empty thought never reaches here — no card is built for one
     (620 of 755 blocks in a real session were signature-only, and the CLI
     draws nothing for them either, read out of the 2.1.284 bundle);
   - a background task's completion notice (`.agent-note`), counted: the
     site's «finished a background command».
   `.ask` stays out: a question the user must answer is never folded shut. */
function isRunnable(el) {
  if (!el.classList) return false;
  if (el.classList.contains("thinking") || el.classList.contains("agent-note")) return true;
  return el.classList.contains("tool") && !el.classList.contains("ask")
         && !el.classList.contains("group");
}

const ACT_KIND = {
  Bash: "shell", PowerShell: "shell", BashOutput: "shell", KillShell: "shell",
  Read: "read", Edit: "edit", MultiEdit: "edit", NotebookEdit: "edit", Write: "write",
  Glob: "search", Grep: "search", WebFetch: "fetch", WebSearch: "websearch",
  Agent: "agent", Task: "agent",
};

/* The site's vocabulary, measured (wiki/claude-ai-code-reference.md §"Tool line
   vocabulary"): one part per KIND, in the order each kind was first used,
   past tense, comma-joined — «Ran a command, read F», «Read N files»,
   «Edited F +A −D», «used N tools». One file is named, several are counted.
   An unknown tool is «used a tool». A lone shell step that carries its own
   `description` (Bash's input field, what the site shows as «Committed P1»)
   says that instead. Returns {nodes, added, removed, failed}. */
function activity(steps) {
  const kinds = new Map();
  let thought = false, added = 0, removed = 0, failed = 0;
  for (const el of steps) {
    if (el.classList.contains("thinking")) { thought = true; continue; }
    const kind = el.classList.contains("agent-note") ? "bgdone"
      : ACT_KIND[el.dataset.tool || ""] ?? "other";
    const k = kinds.get(kind) ?? kinds.set(kind, { n: 0, targets: [] }).get(kind);
    k.n += 1;
    const target = el.dataset.target;
    if (target && !k.targets.includes(target)) k.targets.push(target);
    added += Number(el.dataset.added || 0);
    removed += Number(el.dataset.removed || 0);
    if (el.dataset.failed) failed += 1;
  }
  const bdi = (t) => {
    const node = document.createElement("bdi");
    node.className = "run-name";
    node.dir = "auto";
    node.textContent = t;
    return node;
  };
  // A template with {name} becomes [text, <bdi>name</bdi>, text]: a file name
  // inside Persian prose is an LTR island (spec rule 2).
  const named = (template, name) => {
    const [before, after = ""] = template.split("{name}");
    return [document.createTextNode(before), bdi(name), document.createTextNode(after)];
  };
  const text = (t) => [document.createTextNode(t)];
  const count = (template, n) => text(template.replace("{n}", faNum(n)));
  const files = (k, one, many) => (k.targets.length === 1 ? named(one, k.targets[0])
                                   : count(many, k.targets.length || k.n));
  const only = steps.filter((el) => !el.classList.contains("thinking"));
  const parts = [];
  if (only.length === 1 && only[0].dataset.title) {
    parts.push([bdi(only[0].dataset.title)]);
  } else {
    for (const [kind, k] of kinds) {
      switch (kind) {
        case "shell": parts.push(k.n === 1 ? text(FA.actShellOne) : count(FA.actShellMany, k.n)); break;
        case "read": parts.push(files(k, FA.actReadOne, FA.actReadMany)); break;
        case "edit": parts.push(files(k, FA.actEditOne, FA.actEditMany)); break;
        case "write": parts.push(files(k, FA.actWriteOne, FA.actWriteMany)); break;
        case "search": parts.push(k.n === 1 ? text(FA.actSearchOne) : count(FA.actSearchMany, k.n)); break;
        case "fetch": parts.push(k.n === 1 ? text(FA.actFetchOne) : count(FA.actFetchMany, k.n)); break;
        case "websearch": parts.push(k.n === 1 ? text(FA.actWebSearchOne) : count(FA.actWebSearchMany, k.n)); break;
        case "agent": parts.push(k.n === 1 ? text(FA.actAgentOne) : count(FA.actAgentMany, k.n)); break;
        case "bgdone": parts.push(k.n === 1 ? text(FA.actBgDoneOne) : count(FA.actBgDoneMany, k.n)); break;
        default: parts.push(k.n === 1 ? text(FA.actOtherOne) : count(FA.actOtherMany, k.n));
      }
    }
  }
  if (!parts.length && thought) parts.push(text(FA.actThought));
  const nodes = [];
  parts.forEach((p, i) => {
    if (i) nodes.push(document.createTextNode(FA.actJoin));
    nodes.push(...p);
  });
  return { nodes, added, removed, failed };
}

/* Built by hand, not through card(): card() appends, append() asks toolHome(),
   and a `.card.tool` run would route itself straight back in. The classes
   `card tool group` stay so every reader that skips a run by them still does
   (a run is not a tool call). */
function openRun() {
  const details = document.createElement("details");
  details.className = "card tool group run";
  const summary = document.createElement("summary");
  const text = label("", "run-text");
  const stat = label("", "run-stat");
  stat.dir = "ltr";
  const err = label("", "run-err");
  summary.append(text, stat, err);
  const body = document.createElement("div");
  body.className = "card-body";
  details.append(summary, body);
  log.append(details);
  return { details, body, text, stat, err, steps: [] };
}

function paintRun(run) {
  const a = activity(run.steps);
  run.text.replaceChildren(...a.nodes);
  run.stat.replaceChildren();
  if (a.added || a.removed) {
    run.stat.append(label("+" + a.added, "d-add"), label("−" + a.removed, "d-del"));
  }
  run.err.textContent = a.failed ? FA.actFailed.replace("{n}", faNum(a.failed)) : "";
  run.details.classList.toggle("has-failed", a.failed > 0);
}

function toolHome(el) {
  if (!isRunnable(el)) {
    state.run = null;
    return log;
  }
  let run = state.run;
  if (!run || !log.contains(run.details)) run = state.run = openRun();
  run.steps.push(el);
  paintRun(run);
  return run.body;
}

/* A failed step says so on its run's own line, so a shut run is not a green
   light over a red step. Found through the DOM, not state.run: a result can
   land after the run has closed. */
/* A refused or failed edit changed nothing, so it leaves the turn's change
   card (marks.js changeCard): a denied Write was listed there as
   «۱ فایل ویرایش شد … b.txt» (found 2026-10-07, flow audit). Edits are
   recorded at tool_use time, before anyone has answered for them. */
function dropFailedEdit(step) {
  if (!step) return;
  for (const [file, v] of state.turnEdits ?? []) {
    const kept = (v.edits ?? []).filter((e) => e.card !== step);
    if (kept.length === (v.edits ?? []).length) continue;
    if (!kept.length) { state.turnEdits.delete(file); continue; }
    state.turnEdits.set(file, {
      edits: kept, card: kept[kept.length - 1].card,
      added: kept.reduce((n, e) => n + e.added, 0),
      removed: kept.reduce((n, e) => n + e.removed, 0) });
  }
}

function noteRunError(body) {
  const step = body?.closest?.("details.card");
  dropFailedEdit(step);
  const row = step?.parentElement?.closest?.("details.run");
  if (!step || !row || step.dataset.failed) return;
  step.dataset.failed = "1";
  const steps = [...row.querySelectorAll(":scope > .card-body > *")];
  paintRun({ details: row, text: row.querySelector(".run-text"),
             stat: row.querySelector(".run-stat"), err: row.querySelector(".run-err"),
             steps });
}

/* --- a polling loop is one pair, not sixteen rows ---------------------------

   A model waiting on something writes the same sentence and makes the same call
   over and over — «منتظر می‌مانم.» then «خوانده شد b7j0iksrd.output», eight
   times — and the transcript becomes sixteen rows that say one thing. Three or
   more CONSECUTIVE identical pairs collapse into ONE, with the count on the row.

   THREE, not two. A pair that happens twice is a retry as often as it is a
   loop, and folding something the reader can still see both halves of costs
   more than it saves — so pair two stays on screen and is removed only once
   pair three proves it was a loop.

   IDENTICAL is decided on the assistant text's SOURCE markdown and the tool
   row's own summary text, never on rendered DOM: two cycles of the same loop
   differ by a tool_use id, an elapsed counter and a diff stat, and none of
   those is what the reader is seeing twice.

   ponytail: the pair is [sentence][ONE tool card], adjacent, both at the top
   level of the log. Two shapes therefore never fold, and both fail SAFE — the
   adjacency test simply does not match, nothing is removed and the transcript
   renders exactly as it did before this existed:
     - a cycle that makes two calls, which toolHome() folds into a `.group`
       first, so the card's parent is the group body rather than the log;
     - a loop with INTERLEAVED THINKING, which is the same thing by another
       route: a thinking card is runnable, so it wraps the pair's card into a
       group and the chain resets every cycle. A thinking-heavy polling loop
       therefore keeps all sixteen rows.
   The upgrade path for both, when a real one shows up: detect the pair on the
   EVENT stream inside renderEvent(), where a thinking delta and a tool_use are
   distinguishable, instead of on the DOM the events produced. Not worth it for
   the loop that was reported, which polls once per cycle with no thinking. */
const CYCLE_MIN = 3;

/* A sentence. Its other half, if it has one, is the next tool card. */
function openCycle(el, src) {
  state.cycle = { el, src };
}

/* The call arrived. Everything here is read from the DOM as it stands, which is
   what makes the adjacency test mean anything: whatever else landed between the
   two halves — a thought, a todo list, a second call, another turn — is sitting
   between them, and that ends the chain. */
function closeCycle(card, summary, id) {
  const open = state.cycle;
  state.cycle = null;
  const rep = state.repeat;
  // Every call lives in a run now, so the pair's
  // second half is the RUN — and only a run holding exactly this one step:
  // a cycle that made two calls, or thought between them, is not the loop
  // this folds and fails safe by not matching.
  const details = card.parentElement?.closest?.("details.run");
  if (!open || !details || details.parentElement !== log
      || details.querySelector(":scope > .card-body").childElementCount !== 1
      || open.el.nextElementSibling !== details) {
    state.repeat = null;
    return;
  }
  const pair = { el: open.el, details, id };
  // The two halves are compared as two FIELDS, never joined into one key:
  // any separator is a character one of them could legitimately contain.
  // And consecutive means consecutive — the run so far has to end exactly
  // where this pair starts, or something the reader saw in between is
  // being skipped over.
  if (!rep || rep.src !== open.src || rep.summary !== summary
      || rep.pairs.at(-1).details.nextElementSibling !== open.el) {
    state.repeat = { src: open.src, summary, count: 1, pairs: [pair] };
    return;
  }
  rep.count += 1;
  rep.pairs.push(pair);
  // `count`, not `pairs.length`: after the first fold there is one pair left on
  // screen and the threshold would never be reached again.
  if (rep.count < CYCLE_MIN) return;   // still on screen; still might be a retry

  /* THE NEWEST PAIR SURVIVES, not the first. Two reasons, and the second is a
     data-loss bug rather than a preference:
     - what a reader wants out of a folded polling loop is the LAST poll — the
       one that finally said something — so that is the output the row opens to;
     - the surviving pair's `tool_result` has NOT arrived yet, and it is routed
       by state.toolCards. Keeping the first pair instead left every later
       cycle's id mapped to a body that had just been detached, so each new
       result was appended into nothing: the folded row kept cycle 1's output
       and the loop's terminal output existed nowhere, live and in replay both.
     The ids of the pairs being dropped go with them — their bodies are gone and
     nothing may append to them again. */
  for (const old of rep.pairs.splice(0, rep.pairs.length - 1)) {
    old.el.remove();
    old.details.remove();
    state.toolCards.delete(old.id);
  }
  // The open run is the surviving pair's, never a removed one — but a run
  // that left the log must not be appended to again.
  if (state.run && !log.contains(state.run.details)) state.run = null;
  // Persian digits: this is prose chrome, not a technical value (spec rule 5).
  // Built fresh on the surviving row — the previous badge left with its card.
  details.querySelector(":scope > summary")
    ?.append(label(FA.cycleRepeat.replace("{n}", faNum(rep.count)), "tool-repeat"));
}

/* A tool_result whose card is gone: a replay that lost the tool_use, another
   tab's id, a cycle the fold above dropped. It belongs in the log itself — but
   it has to arrive there through append(), which is the ONE seam that asks
   toolHome() where a node goes. A bare `log.append()` skips that, so an open
   run group survives the orphan output and the next tool card lands INSIDE the
   group — rendered visually before output that actually came first. Transcript
   order inverted, and only on the truncated transcripts this fallback exists
   for, which is the last place anyone would look. */
/* The `⎿` branch. In the TUI it is a line under the tool row carrying the first
   few lines of the output and «… +N lines (ctrl+o to expand)»; here the card is
   shut by default so there are no lines on screen to be "+N
   more" than — the count is the whole output, and the key that opens it is in
   the tooltip and in the composer hint.

   It goes on the SUMMARY, not in the body, for the one reason the body cannot
   serve: a shut <details> renders nothing but its summary, and the whole point
   of the branch is to say how much is behind the row before you open it. It is
   also why it must stay one flex item on a one-line row — spec-test.html
   measures that row's height and its overflow, twice. */
function markResult(body, text, isError) {
  const summary = body?.parentElement?.querySelector(":scope > summary");
  if (!summary || summary.querySelector(".tool-branch")) return;
  const chip = label("", "tool-branch" + (isError ? " is-error" : ""));
  chip.append(glyph("⎿", { mirror: true }),
              label(FA.toolResultLines.replace(
                "{n}", faNum(text ? text.split("\n").length : 0)), "branch-count"));
  chip.title = FA.expandHint;
  summary.append(chip);
  if (isError) noteRunError(body);
}

function intoCard(body, el) {
  if (body) body.append(el);
  else append(el);
  return el;
}

/* One user row, from every place one is drawn (the echo, a promoted queued
   message, a replayed turn). A long one is folded (marks.js foldLong, ~15
   lines). `images` is a count, or the images themselves: data: URLs
   from a replayed transcript, /api/image URLs from a live send, drawn as the
   site's thumbnail row above the bubble. A bare count keeps the old label. */
function userRow(text, images = 0, meta = {}) {
  // A new turn: the last one's edits become its card first. The
  // same boundary live and in replay, so both draw the card in one place.
  flushEdits();
  if (Array.isArray(images) && images.length) append(thumbs(images));
  const el = bubble("user");
  el.append(...renderMarkdown(text ?? "").childNodes);
  if (typeof images === "number" && images) el.append(label(`[${images} image]`, "meta"));
  const t = text ?? "";
  foldLong(el, t);
  markMessage(el, meta.uuid, meta.ts, t);
  return el;
}

/* --- message marks (pcg-8ip, js/marks.js) -------------------------------------

   Pins are keyed by the message's own uuid — the same id live and in replay
   (server.py set_pin) — so they live here, per MESSAGE, rather than in a
   render scope: an answer from the pins route can arrive after the scope that
   asked has been swapped out. Each transcript is stamped with its session id
   (setStatus), which is how a click finds its conversation. */
const pinned = new Map();          // uuid -> label, every conversation loaded
const railFor = new Map();         // session id -> [{uuid, label}]
const marked = new Map();          // uuid -> the message element
const pinsAsked = new Set();       // session ids already fetched

function markMessage(el, uuid, ts, text) {
  // A fork from an answer keeps it; from something the person said it keeps
  // what came BEFORE, and the words go back into the new prompt (the CLI's
  // /rewind, as a new conversation: this one is never cut). The tab is read
  // at click time — a message can be parked and placed in another pane.
  const mine = el.classList.contains("user");
  // When this row reached the window: a live event carries no timestamp, and
  // the turn fold (foldTurn) times a turn from its user row to its answer.
  // Off the DOM: a second render of the same events must draw the same rows.
  if (!seenAt.has(el)) seenAt.set(el, Date.now());
  decorate(el, { uuid, ts, text, pinned: !!uuid && pinned.has(uuid),
                 onPin: uuid ? (on) => togglePin(el, uuid, text, on) : null,
                 onFork: uuid ? () => forkFrom({ el, uuid, before: mine, text: mine ? text : "" })
                   : null,
                 forkTitle: mine ? FA.markForkBefore : FA.markFork });
  if (uuid) marked.set(uuid, el);
}

async function togglePin(el, uuid, text, on) {
  const sid = el.closest(".log")?.dataset.sid;
  if (!sid) return;
  try {
    const res = await api("/api/pins", { session: sid, uuid, label: pinLabel(text), pinned: on });
    applyPins(sid, res.pins ?? []);
  } catch (err) {
    // The pin stays as it was; nothing on screen claims otherwise.
  }
}

function applyPins(sid, list) {
  for (const p of railFor.get(sid) ?? []) pinned.delete(p.uuid);
  for (const p of list) pinned.set(p.uuid, p.label);
  railFor.set(sid, list);
  for (const [uuid, el] of marked) setPinned(el, pinned.has(uuid));
  for (const logEl of document.querySelectorAll(".log")) {
    if (logEl.dataset.sid === sid) paintPinRail(logEl, sid);
  }
}

function paintPinRail(logEl, sid) {
  paintRail(logEl, railFor.get(sid) ?? [], { onJump: (uuid) => jumpTo(logEl, uuid) });
}

function loadPins(sid) {
  if (!sid || pinsAsked.has(sid)) return;
  pinsAsked.add(sid);
  api("/api/pins?session=" + encodeURIComponent(sid))
    .then((res) => applyPins(sid, res.pins ?? []))
    .catch(() => pinsAsked.delete(sid));
}

/* A SETTLED TURN FOLDS TO ONE LINE (Codex, CODEX-REFERENCE.md §0.6).
   Everything between the person's message and the turn's answer — the
   narration, the tool runs, the thinking — goes under «۸ دقیقه و ۱۸ ثانیه کار
   کرد ›», shut; the answer, the change card and any stop or error row after it
   stay open. Same boundary as the action row (flushEdits), so a live settle
   and a replayed history fold alike. Nothing is removed: the rows are moved,
   and a pin or a search that lands inside opens the fold (jumpTo). */
const seenAt = new WeakMap();      // row -> when it reached the window

function stamp(row) {
  const v = row?.dataset.ts || seenAt.get(row);
  if (!v) return NaN;
  const n = Number(v);
  if (isFinite(n)) return n < 1e12 ? n * 1000 : n;
  return Date.parse(v);
}

function foldTurn(box) {
  if (!box) return;
  const said = [...box.querySelectorAll(":scope > .msg.user")].pop();
  const answer = said && [...box.querySelectorAll(":scope > .msg.assistant.turn-last")].pop();
  if (!answer || !(said.compareDocumentPosition(answer) & Node.DOCUMENT_POSITION_FOLLOWING)) return;
  const steps = [];
  for (let el = said.nextElementSibling; el && el !== answer; el = el.nextElementSibling) {
    if (el.matches(".pin-rail, .pulse, details.turn-fold")) continue;
    steps.push(el);
  }
  if (!steps.length) return;
  const fold = document.createElement("details");
  fold.className = "turn-fold";
  const head = document.createElement("summary");
  head.className = "turn-fold-head";
  const ms = stamp(answer) - stamp(said);
  const secs = Math.round(ms / 1000);
  // «۳ دقیقه», not «۳ دقیقه و ۰ ثانیه»: this line is read once, not watched.
  const took = secs >= 60 && secs % 60 === 0
    ? FA.elapsedMinutes.replace("{n}", faNum(secs / 60)) : fmtDuration(ms);
  head.textContent = isFinite(ms) && ms >= 1000
    ? FA.foldWorked.replace("{t}", took)
    : FA.foldSteps.replace("{n}", faNum(steps.length));
  head.title = FA.foldTitle;
  const body = document.createElement("div");
  body.className = "turn-fold-body";
  fold.append(head, body);
  said.after(fold);
  body.append(...steps);
  // The run a later tool would join is inside the fold now: start a new one.
  state.run = null;
}

/* The turn's edits, summed per file from the tool calls themselves, as one
   card: «N فایل ویرایش شد  +A −D» (claude.ai/code's end-of-turn card). A row
   opens that file's edits in the side panel, drawn from the same
   calls by the tool card's own renderer. This is also the turn's END for the
   always-on action row, which is why that mark comes before the early return. */
function flushEdits() {
  // The diff alone: the panel's head already names the file.
  const editNode = (e) => {
    const d = diffOf(e.name, e.input);
    return d ? renderDiff(d) : renderToolDetail(e.name, e.input);
  };
  markTurnEnd(log);
  foldTurn(log);
  if (!state.turnEdits?.size) return;
  const files = [...state.turnEdits].map(([path, v]) => ({
    path, added: v.added, removed: v.removed,
    open: () => openDiff(v.card.closest(".log") ?? log, {
      path, added: v.added, removed: v.removed,
      nodes: () => v.edits.map(editNode),
    }),
    // «مرور»: every edit on its own, in the order it was made.
    steps: v.edits.map((e) => () => editNode(e)),
    log: () => v.card.closest(".log") ?? log,
  }));
  state.turnEdits = new Map();
  // «برگرداندن»: this turn's message, as the CLI knows it, and this tab.
  const said = log ? [...log.querySelectorAll(":scope > .msg.user[data-uuid]:not(.side)")].pop() : null;
  const uuid = said?.dataset.uuid, tab = state.tab;
  const undo = uuid && tab
    ? (dry) => api("/api/changes/undo", { tab, uuid, dry_run: dry })
    : null;
  append(changeCard(files, undo));
}

/* The end of a replayed history: its last turn has no settle to flush it. */
export function endReplayMarks() {
  flushEdits();
  // The render cleared the transcript, rail included.
  if (log?.dataset.sid) paintPinRail(log, log.dataset.sid);
}

export function bubble(kind, text) {
  const el = document.createElement("div");
  el.className = "msg " + kind;
  el.setAttribute("dir", "auto");
  if (text !== undefined) el.textContent = text;
  return append(el);
}

function card(kind, summaryNodes, { open = false, tool = "", data = null } = {}) {
  const details = document.createElement("details");
  details.className = "card " + kind;
  details.open = open;
  // Read by toolHome() below, so it has to be set before append() runs.
  if (tool) details.dataset.tool = tool;
  for (const [k, v] of Object.entries(data ?? {})) {
    if (v !== undefined && v !== null && v !== "") details.dataset[k] = String(v);
  }

  const summary = document.createElement("summary");
  summary.append(...summaryNodes);
  details.append(summary);

  const body = document.createElement("div");
  body.className = "card-body";
  details.append(body);

  append(details);
  return { details, body };
}

export function label(text, cls) {
  const span = document.createElement("span");
  if (cls) span.className = cls;
  span.textContent = text;
  return span;
}

function block(cls, text) {
  const el = document.createElement("div");
  el.className = cls;
  el.textContent = text;
  return el;
}

/* --- renderer state ------------------------------------------------------- */

export const state = {
  streamBubble: null,    // assistant bubble currently receiving text deltas
  streamText: "",        // raw markdown accumulated during streaming
  thinkingBody: null,
  thinkingPeek: null,    // the collapsed row's one-line preview of that thought
  thinkingText: "",      // raw thought accumulated during streaming
  pulse: null,           // the live "still working" line for the turn in flight
  // The command_uuid of every message sent from this window that the CLI has
  // not reported finished — the same ledger the server keeps (server.py
  // _outstanding), fed by wrapper/user_echo and emptied by command_lifecycle.
  // NOT a count: the CLI folds a mid-turn send into the running turn and
  // merges a queued batch into one, so N sends can produce ONE `result` and a
  // counter leaks upward forever (the reported "it still says it is
  // thinking"). A Set is also what makes an SSE backlog replay harmless — the
  // same events twice add and remove the same ids.
  outstanding: new Set(),
  // Messages the CLI has taken but not STARTED: command_uuid -> {text, images}.
  // Keyed by uuid so a re-delivered event (an SSE backlog replay) repaints the
  // same row instead of adding a second one, and insertion-ordered, which is
  // the order the CLI will run them in. See the queue strip below.
  queued: new Map(),
  // Text from a queued message that will never run, waiting to be handed back
  // to the composer. A list rather than a direct write because this scope may
  // belong to a conversation the user is not looking at, and there is one box:
  // it is drained by the next paint that happens while this scope is visible.
  returned: [],
  // Did this conversation's LAST turn fail? Read by app.js to colour the tab's
  // status dot, so a failure in a conversation nobody is looking at is visible
  // from the sidebar. A user-pressed stop is not a failure (it arrives as
  // is_error + aborted_streaming), and the next send clears it.
  error: false,
  // Was the last result worth a recap? Carried rather than acted on, because
  // the turn is not over at the result: on a fresh turn the CLI reports the
  // command finished microseconds AFTER it (measured, 2.1.241).
  recapWorthy: false,
  // Did the LAST settle allow a recap? Written by endBatch() and read by
  // nothing else here: the request itself is gated on `token`, which the free
  // spec gate deliberately does not have, so this is the only observable of the
  // rule that a backstop settle may never buy one.
  recapEligible: false,
  toolCards: new Map(),  // tool_use_id -> body element
  // Files this conversation's own edit tools named (§D12): the Changes panel
  // lists them first. Filled from tool_use inputs, so a replay fills it too.
  touched: new Set(),
  run: null,             // the consecutive-tool-call group being filled
  cycle: null,           // the [sentence][call] pair being assembled
  repeat: null,          // the run of identical pairs being counted
  status: {},
  // True only while rendering a conversation the user is NOT looking at (a
  // background tab, app.js).
  background: false,
  // The CELL this scope is on screen in, or null while it is in the background.
  // Everything below toChrome() reads it: with more than one cell there is no
  // longer a single window to repaint, only the one this conversation owns.
  cell: null,
  // Which conversation this scope IS. Read at POST time by the two
  // session-scoped requests this module makes (recap, queue cancel) -- a
  // tab-less body routes by the server's active tab, which is not necessarily
  // this one (MA3 §2).
  tab: "",
  // Where a background tab's chrome-shaped facts wait for their turn: posture,
  // effort, model, busy… app.js drains this when the tab is switched to.
  chrome: {},
};

/* THE WINDOW BELONGS TO ONE CONVERSATION AT A TIME.
   The transcript is per tab (see withRenderTarget below) but the statusline,
   the chips, the pill and the busy flag are single elements shared by all of
   them — so a background tab's event must not touch them, or six sessions
   repaint one window and the user reads another conversation's model, cost and
   permission level. The value is parked in that tab's own scope instead and
   applied when the user switches to it (app.js applyChrome()).

   Last-write-wins per key is the whole storage model, and it is enough because
   every one of these is a scalar the CLI re-announces: nothing accumulates
   except the auto-approval list, which says so at its own call site. */
function toChrome(key, value) {
  if (state.cell) APPLY[key](state.cell, value);
  else state.chrome[key] = value;
}

/* THE ONE TABLE. Every chrome-shaped fact, and the single way to apply it to a
   cell -- whether it arrived live (toChrome above, on screen) or was parked in
   `scope.chrome` while the tab was in the background and is being drained at
   switch time (applyChrome below). It used to be written twice, once here and
   once in app.js, and the two drifted: a key added to one was silently dropped
   by the other for the tab that was not being watched.

   The keys are the parked-delta names, in the order they are applied. */
const APPLY = {
  // The conversation was cleared while we were away: its snapshot describes a
  // session that no longer exists.
  reset:       (cell) => { cell.controls.restore(null); cell.composer.restore(null); },
  initInfo:    (cell, info) => cell.controls.applyInitInfo(info),
  slash:       (cell, list) => cell.composer.setSlashCommands(list),
  agents:      (cell, map) => setAgents(map),
  model:       (cell, id) => cell.controls.setModelResolved(id),
  outputStyle: (cell, name) => cell.controls.setOutputStyle(name),
  effort:      (cell, level) => cell.controls.setEffortState(level),
  ultracode:   (cell, on) => cell.controls.setUltracodeAvailable(on),
  perTurnEffort: (cell, on) => cell.controls.setPerTurnEffort(on),
  // One value, because the pill and its counter are set together and a partial
  // restore is this project's oldest defect family.
  posture:     (cell, p) => cell.controls.setPostureState(p?.name, p?.autoCount ?? 0),
  cliMode:     (cell, mode) => cell.controls.setCliMode?.(mode),
  autoActions: (cell, list) => {
    for (const a of list ?? []) cell.controls.noteAutoAction(a.tool, a.why, a.target, a.at);
  },
  autoCount:   (cell, n) => cell.controls.setAutoCount(n),
  context:     (cell, pct) => cell.composer.noteContext(pct),
  contextFull: (cell) => cell.composer.contextFull(),
  busy:        (cell, running) => cell.composer.setBusy(running),
  // After `busy`: a turn that starts takes the last suggestion with it.
  suggestion:  (cell, text) => cell.composer.setSuggestion(text),
};

/* The chrome-shaped facts a background tab collected. Applied by app.js after
   the snapshot restore, because they are newer than it. A key is applied when
   it is PRESENT, not when it is truthy: it was recorded because the live path
   would have applied it, and every setter already ignores a value it cannot
   use. */
export function applyChrome(cell, deltas) {
  const d = deltas ?? {};
  for (const key of Object.keys(APPLY)) {
    if (key in d) APPLY[key](cell, d[key]);
  }
}

/* keepPulse: a boundary INSIDE a queued batch (turn 2 of 3 starting) clears the
   stream state like any turn boundary, but the one status line spans the whole
   batch and must survive it. */
export function resetTurn(keepPulse = false) {
  // Both halves of ending a stream, always together: without endStreamPaint the
  // bubble keeps `.streaming` (so its unicode-bidi stays `isolate` instead of
  // settling) and keeps its queued paint, which lands one more frame later.
  // Every teardown that is NOT an assistant close comes through here — a
  // stopped turn, idle_sync, a dead CLI — so pairing it here pairs all of them.
  endStreamPaint(state.streamBubble);
  state.streamBubble = null;
  state.streamText = "";
  state.thinkingBody = null;
  state.thinkingPeek = null;
  state.thinkingText = "";
  state.run = null;
  // A turn boundary is not the middle of a polling loop. `repeat` goes too: it
  // holds DOM nodes, and a chain surviving into the next session is this
  // project's oldest defect family.
  state.cycle = null;
  state.repeat = null;
  if (!keepPulse) clearPulse();
}

/* --- the turn's pulse -------------------------------------------------------

   "Is it still working?" had exactly one answer in this window: the stop button
   appeared. Four minutes of a subagent reading files looked identical to a
   hung process. The CLI answers it with one live line — a turning glyph, a word
   for what it is doing, how long it has been at it, how much it has written —
   and this is that line.

   While the turn runs `order: 1` pins it last (a flex reorder, so nothing
   appended after it can race it and no DOM move is needed). When the turn ends
   it is REMOVED: claude.ai/code leaves nothing there,
   and the CLI's own «✻ Worked for 1m 45s» record was the one line per turn
   the user read as noise.

   THE FRAMES ARE THE BINARY'S (V2-PLAN §3.6, "lift the defaults from the
   binary, not from memory"). Read out of 2.1.261 at the construction site:

     it = ["·","✢","✳","✶","✻","✻"]      // TERM=xterm-ghostty
     st = ["·","✢","*","✶","✻","✽"]      // every other terminal
     Ar = [...it, ...it.toReversed()]

   `st` differs from `it` in exactly one cell — an ASCII `*` where `it` has
   `✳` — because a terminal that cannot be trusted with the glyph gets the
   asterisk. The DOM has no such limit, so this takes `it`, mirrored the way
   the bundle mirrors it: the sequence breathes out and back rather than
   snapping from ✻ to ·. wiki/tui-strings.md's glyph table names four
   asterisk codepoints by occurrence count and guesses at their role; this is
   the array itself. */
const PULSE_GLYPHS = ["·", "✢", "✳", "✶", "✻", "✻",
                      "✻", "✻", "✶", "✳", "✢", "·"];

/* The frame the closing line keeps. A settled turn is a record, not a
   heartbeat, and the dot the sequence opens on says "barely started" — the
   full star is what the TUI leaves behind on a finished row. */
const PULSE_SETTLED = "✻";

const STILL = matchMedia("(prefers-reduced-motion: reduce)");

function faNum(n) {
  return n.toLocaleString("fa-IR");
}

/* «۳۲ ثانیه» / «۵ دقیقه و ۳۲ ثانیه». The existing elapsed strings round a turn
   to whole minutes, which is the one thing this line must not do — a counter
   that sits on «۵ دقیقه» for sixty seconds reads as frozen. */
function fmtDuration(ms) {
  const s = Math.max(0, Math.round(ms / 1000));
  if (s < 60) return FA.elapsedSeconds.replace("{n}", faNum(s));
  return FA.elapsedMinSec.replace("{m}", faNum(Math.floor(s / 60)))
                         .replace("{s}", faNum(s % 60));
}

function fmtTokens(n) {
  const value = n < 1000 ? faNum(n)
    : FA.thousands.replace("{n}", faNum(Math.round(n / 100) / 10));
  return FA.pulseTokens.replace("{n}", value);
}

function paintPulse(p) {
  // Under reduced motion the glyph holds still; the counters below are
  // information, not animation, so they keep ticking.
  if (!STILL.matches) p.glyph.textContent = PULSE_GLYPHS[p.frame++ % PULSE_GLYPHS.length];
  const parts = [fmtDuration(Date.now() - p.started)];
  const tokens = p.base + p.live;
  if (tokens) parts.push(fmtTokens(tokens));
  p.meta.textContent = parts.join(" · ");
}

/* «۱ کار در حال اجرا» on the working line, the site's «1 running task» chip:
   the background helpers still going. agents.js owns the registry and calls
   this on every paint; the chip opens the Background tasks panel (P3) through
   an event, because this module cannot import agents.js at evaluation time. */
let runningTasks = 0;

export function setRunningTasks(n) {
  runningTasks = Number(n) || 0;
  paintTasksChip(state.pulse);
}

function paintTasksChip(p) {
  if (!p?.tasks) return;
  p.tasks.hidden = !runningTasks;
  p.tasks.textContent = FA.pulseTasks.replace("{n}", faNum(runningTasks));
}

/* Defaults to the scope currently being rendered into. The argument exists for
   ONE caller: app.js dropping a tab, whose 500 ms interval lives in that tab's
   scope and would otherwise keep painting a detached node for the life of the
   window — the tab is not the one on screen, so `state` is not its scope and
   resetTurn() cannot reach it. */
export function clearPulse(scope = state) {
  const pulse = scope.pulse;
  if (!pulse) return;
  clearInterval(pulse.timer);
  // Settled or abandoned (a `reset`, a dead CLI, a resetTurn() that did not
  // ask to keep it), the line goes: a finished turn leaves no line behind.
  pulse.el.remove();
  scope.pulse = null;
}

/* WHAT the turn is doing (pcg-els, after claude.ai/code's «Almost done
   thinking…»): thinking, writing, running a tool, or waiting on the person.
   Called from the events that mark each one; a change rewrites the line,
   which happens a few times a turn, not twice a second. */
function pulsePhase(phase, tool = null) {
  const p = state.pulse;
  if (!p) return;
  if (tool) p.tool = tool;
  else if (p.phase === phase) return;
  p.phase = phase;
  if (phase === "tools" && p.tool) p.text.replaceChildren(...toolLine(p.tool));
  else p.text.textContent = FA.pulsePhases[phase] ?? FA.pulseStart;
}

/* WHICH tool (pcg-r82). «در حال اجرای ابزار…» named nothing: a turn that sat
   four minutes in one shell command, called an MCP server or loaded a skill
   all read the same. The CLI's spinner row names the step, so this does: a
   present-tense verb for the tool, then the one parameter that identifies the
   call — the same one its transcript row shows (toolSummary), LTR-isolated.
   An MCP tool has no verb and can never have one (the server set is
   per-machine): its own name, then the server as a chip. */
/* A shell call's own one-line account of itself. Bash (and PowerShell on
   Windows) take a `description` the model writes — «List files in Downloads» —
   which says what the step is FOR; the command says how, in a language the
   colleague does not read. Codex draws only this line (CODEX-REFERENCE.md §0.6).
   The command stays in the row's tooltip and in the open card's parameters. */
const INTENT_TOOLS = new Set(["Bash", "PowerShell"]);
function toolIntent(name, input) {
  const d = INTENT_TOOLS.has(name) && input?.description;
  return typeof d === "string" && d.trim() ? d.trim() : "";
}

function intentEl(text, cls, command) {
  // Model prose, often English inside an RTL row: isolate it, but by its own
  // content (dir="auto") — a Persian description must still read RTL (rule 2).
  const el = document.createElement("bdi");
  el.className = cls + " tool-intent";
  el.setAttribute("dir", "auto");
  el.textContent = text;
  if (command) el.title = String(command);
  return el;
}

function toolLine({ name, input }) {
  const mcp = mcpName(name);
  const nodes = [document.createTextNode(
    mcp ? FA.pulseTools.mcp : FA.pulseTools[name] ?? FA.pulsePhases.tools)];
  const intent = !mcp && toolIntent(name, input);
  if (intent) {
    nodes.push(intentEl(intent, "pulse-target", input?.command));
    return nodes;
  }
  const hint = mcp ? mcp.tool
    : input?.skill ?? input?.subagent_type ?? input?.command ?? input?.file_path
      ?? input?.path ?? input?.pattern ?? input?.url ?? input?.query;
  if (hint) {
    const target = pathEl(targetText(hint));
    target.classList.add("pulse-target");
    target.title = String(hint);
    nodes.push(target);
  }
  if (mcp) {
    const srv = pathEl(mcp.server);
    srv.classList.add("tool-server");
    nodes.push(srv);
  }
  return nodes;
}

function startPulse(seed) {
  clearPulse();
  // The site's working line, measured (wiki/claude-ai-code-reference.md and
  // the user's screenshots): the spark, «۳ دقیقه و ۵۱ ثانیه · ۱۱۷٫۶ هزار توکن»,
  // the running-task chip, then what it is doing. Nothing is left behind when
  // the turn ends — the site draws no closing line (settlePulse()).
  const el = document.createElement("div");
  el.className = "pulse live";
  el.title = FA.spinnerInterrupt;
  const glyph = label(PULSE_GLYPHS[0], "pulse-glyph");
  glyph.setAttribute("aria-hidden", "true");
  // The counters abut Persian prose and are written in Persian digits, so they
  // are prose too — dir="auto" resolves them against their own content rather
  // than being forced LTR, which is the spec's first trap (rule 1).
  const meta = label("", "pulse-meta");
  meta.setAttribute("dir", "auto");
  const tasks = document.createElement("button");
  tasks.type = "button";
  tasks.className = "pulse-tasks";
  tasks.hidden = true;
  // The pane the chip sits in rides along: the panel opens inside it, not over
  // whichever pane happens to be at the window's edge (agents.js placePanel).
  tasks.addEventListener("click", () =>
    window.dispatchEvent(new CustomEvent("pcg:tasks", { detail: tasks.closest(".cell") })));
  const text = label(FA.pulseStart, "pulse-verb");
  el.append(glyph, meta, tasks, text);
  // A screen reader should hear the outcome, not sixty ticks of a stopwatch.
  el.setAttribute("aria-live", "off");
  append(el);
  const p = state.pulse =
    { el, glyph, text, meta, tasks, seed, started: Date.now(),
      base: 0, live: 0, cliMs: 0, frame: 0 };
  p.timer = setInterval(() => paintPulse(p), 500);
  paintPulse(p);
  paintTasksChip(p);
}

function settlePulse() {
  const p = state.pulse;
  if (!p) return;
  // The turn is over and the site leaves nothing where the working line was —
  // the message's own hover row carries when it was said (marks.js). Dropping
  // `live` first is what lets clearPulse() tell this apart from nothing: it
  // removes the node either way now, and stops the timer.
  p.el.classList.remove("live");
  p.el.remove();
  clearPulse();
  flushEdits();          // the turn's change card
}

/* Everything the window sent has been reported finished (or something emptied
   the ledger: a stop, a dead CLI, the wrapper's idle_sync). The pulse SETTLES
   rather than being cleared — the turn happened, and its closing line is the
   record of it. Idempotent by construction, which is what a `result` arriving
   after the last terminal state, a second idle_sync, and an SSE backlog replay
   all rely on: a settled pulse is already null, busy is already false.

   `settled` is false when a BACKSTOP emptied the ledger rather than the CLI's
   own terminal states, and it gates one thing: the recap. A backstop settle is
   a guess — idle_sync fires on five seconds of CLI silence, which a model can
   produce mid-turn — and a /recap bought on a wrong guess is not a wasted API
   call but a lost answer: it reaches a server whose ledger was cleared by the
   same event, so `request_recap`'s busy-guard passes, `/recap` goes down the
   stdin pipe of a CLI that is still working, and `_recap_wanted` then swallows
   the running turn's real reply (wiki/parity-chrome.md "The session recap"). */
/* «The turn is over, or it is waiting on you, and you are not looking»
   (V2-PLAN §3.4, last row).
   The TASKBAR BUTTON flashes, no sound: this window is a terminal replacement
   and a terminal does not chime. It was a desktop Notification until the
   target PC measured that Edge app mode never shows the permission prompt --
   requestPermission() resolves "default" silently, so it never fired
   (wiki/grid.md, M2). A page cannot flash its own taskbar button, so the
   server does it (server.py flash_window), finding the window by the title
   this page gave it.

   Two callers: a settled turn (endBatch) and a permission request, which is
   a turn BLOCKED on the person -- the one moment a flash is worth most. Only
   a real ask reaches here: an auto-approved or remembered tool is published
   as permission_resolved and never as a request.

   Two guards, and each one is a defect it prevents. Neither caller may flash
   for a replay: the SSE backlog a reloading window replays runs every
   finished turn and every old request through here again, and without it a
   refresh would flash once per turn ever taken. And not looking is
   `document.hidden` (minimised) OR no focus (another program in front),
   checked here: something that happened while the person was watching needs
   no announcement. The flash stops by itself when the window comes to the
   front, so there is nothing to clear. */
function flashTaskbar() {
  // Inside a server tab (hosts.js) the window holding it decides: a dot on
  // the tab, a flash of ITS taskbar button. This server has no screen.
  if (tellHost("news")) return;
  if (!document.hidden && document.hasFocus()) return;
  if (!getSetting("notify.flash")) return;   // the settings page's switch
  api("/api/attention", { title: document.title }).catch(() => {});
}

/* `live` is false when this settle is replaying history rather than watching
   it happen — an SSE backlog, a reconnect. Nothing that ANNOUNCES anything may
   run on a replay (see the closing line's own rule above: a transcript entry
   is a function of the events, not of the clock). */
function endBatch(settled = true, live = true) {
  settlePulse();
  resetTurn();
  toChrome("busy", false);
  if (live && settled && state.cell) flashTaskbar();
  const recap = settled && state.recapWorthy;
  state.recapWorthy = false;
  // The CLI writes its own «※ recap: …» when you come back to a turn you were
  // not there to watch. It cannot write it here -- that path is remote-only
  // (measured) -- so the window asks for it, on the same condition and for the
  // same reason: the line costs an API call, and it is worth one only when
  // nobody was reading. At most ONE per batch, whatever the CLI merged into
  // it. Failure is silence; a recap that does not arrive is a missing nicety,
  // not an error. `token` is the guard that keeps the free gate free:
  // spec-test.html drives this renderer with no token at all, and a recap is
  // the one thing here that would reach a real CLI and spend a real turn.
  //
  // Which is also why the settle's own half of the decision is RECORDED: the
  // request cannot fire on the free gate, so `recapEligible` is the only
  // observable of the rule this line exists for.
  state.recapEligible = !!recap;
  if (recap && token && state.cell && isAway()) {
    api("/api/recap", { tab: state.tab }).catch(() => {});
  }
}

/* --- the queue -------------------------------------------------------------

   A message sent while the CLI is still answering is NOT delivered. The CLI
   puts it in a command queue where it may sit, be folded into the running turn,
   be merged with the rest of the queue, or be dropped outright — and it says so
   itself on the `command_lifecycle` channel: queued -> started -> one of
   completed / cancelled / discarded / refused (wiki/cli-stream-json-findings.md
   "The message queue"). Drawing it as an ordinary user bubble was the window
   claiming a delivery that had not happened, which is why a message that never
   ran looked exactly like one that did.

   So it waits in a strip above the composer instead, and the CLI's own events
   move it:

     started                        -> the row becomes a user bubble, where the
                                       CLI itself puts it (the folded prompt's
                                       transcript line replays as a user event,
                                       so live and replay converge)
     completed with no `started`    -> same: it ran. A CLI with no lifecycle
                                       channel closes one arbitrary entry per
                                       result (server.py _close_one_command),
                                       so this is the only report that arrives
     cancelled/discarded/refused    -> the row leaves and its TEXT GOES BACK
                                       INTO THE COMPOSER. Nothing the user
                                       typed may be lost by a queue they did
                                       not know existed.

   Everything is keyed by uuid and driven only by the event order, so the strip
   a fresh window rebuilds out of the SSE backlog is the same one it had — a
   message still genuinely queued at refresh time belongs back in it. */

/* Built here rather than in index.html, exactly like the background-agents
   strip (agents.js): it is pure chrome, and it has to exist on the spec
   harness too, which carries the composer markup and none of the rest of the
   shell. It sits directly above the composer — closer in than the context
   notice, because it is about the message just sent rather than about the
   conversation. */
function queueStripEl(cell) {
  if (cell.queueStrip?.isConnected) return cell.queueStrip;
  const box = document.createElement("div");
  box.className = "queue-strip";
  box.hidden = true;
  const anchor = cell.root.querySelector(".composer");
  if (anchor) anchor.before(box);
  else document.body.append(box);
  cell.queueStrip = box;
  return box;
}

/* One dim row per queued message: what it says, that it is waiting, and a way
   out. No counter, no animation, no colour of its own — the queue is a fact
   about the CLI, not an event in the conversation. */
function queueRowEl(uuid, entry) {
  const row = document.createElement("div");
  row.className = "queued-row";
  row.dataset.uuid = uuid;
  row.append(label(FA.queuedTag, "queued-tag"));

  // User content, so it decides its own direction by the same counting rule
  // every block in the transcript uses (spec rule 1 and its 2026-08-18
  // amendment) — never a hardcoded one, and never reimplemented here. <bdi>
  // isolates it from the «در صف» chip beside it, which is chrome and stays RTL
  // (spec rule 2).
  const text = document.createElement("bdi");
  text.className = "queued-text";
  text.textContent = entry.text;
  text.title = entry.text;
  autoDir(text);
  row.append(text);

  /* The four actions claude.ai/code puts under a queued message:
     copy it, take it back into the prompt to edit (↺ - what ✕ used to do
     here), delete it, and send it now. «الان بفرست» is Stop: since
     2026-08-31 an interrupt keeps the queue, so the running turn ends and
     the queue runs at once, in order. */
  const act = (cls, text, title, run) => {
    const b = document.createElement("button");
    b.type = "button";
    b.className = cls;
    b.textContent = text;
    b.title = title;
    b.setAttribute("aria-label", title);
    b.addEventListener("click", () => run(b));
    row.append(b);
    return b;
  };
  act("queued-act queued-copy", "⧉", FA.queuedCopy, (b) => copyQueued(entry.text, b));
  act("queued-act queued-edit", "↺", FA.queuedEdit, (b) => cancelQueued(uuid, b, entry, true));
  act("queued-act queued-x", "✕", FA.queuedCancel, (b) => cancelQueued(uuid, b, entry, false));
  act("queued-now", FA.queuedSendNow, FA.queuedSendNowTitle, sendQueuedNow);
  return row;
}

async function copyQueued(text, button) {
  try {
    await navigator.clipboard.writeText(text);
    button.title = FA.queuedCopied;
    button.setAttribute("aria-label", FA.queuedCopied);
    setTimeout(() => {
      button.title = FA.queuedCopy;
      button.setAttribute("aria-label", FA.queuedCopy);
    }, 1500);
  } catch (err) {
    // No clipboard (blocked, or no focus): the text is still in the row.
  }
}

/* «الان بفرست» without the button: stop the running turn, and the queue — which
   an interrupt keeps — runs at once, in order. composer.js's ctrl+x ctrl+s
   (the TUI's chat:sendNow) queues its draft and then calls this same thing. */
export async function runQueueNow(tab = state.tab) {
  try {
    await api("/api/interrupt", { tab });
  } catch (err) {
    // The turn was already over; the queue runs on its own.
  }
}

async function sendQueuedNow(button) {
  button.disabled = true;
  try {
    await runQueueNow();
  } finally {
    button.disabled = false;
  }
}

/* The CLI is the only side that can answer "is it still in the queue?", and it
   answers honestly: `cancel_async_message` is a documented no-op for a message
   already dequeued for execution, and says `cancelled: false` for it. A false
   is therefore NOT a failure — that message is running, its `started` is on its
   way, and the row it would promote must stay where it is. */
async function cancelQueued(uuid, button, entry, keepText = true) {
  // A plain delete keeps the text OUT of the prompt, however the drop arrives:
  // the CLI's own `cancelled` event may beat this reply, and it gives back.
  // The row's OWN entry, not state.queued's: `state` is whichever
  // conversation has focus, and a click need not be in it.
  entry.discard = !keepText;
  button.disabled = true;
  try {
    const { cancelled } = await api("/api/queue/cancel", { uuid, tab: state.tab });
    // Idempotent with the server's own `cancelled` lifecycle event, which
    // arrives over SSE for the same uuid: whichever gets here first empties the
    // row, and the second finds nothing to do. Acting on the answer as well as
    // on the event is what keeps the ✕ working if that publish is ever lost.
    if (cancelled) dropQueued(uuid);
    else {
      button.disabled = false;
      entry.discard = false;   // it is running: nothing was deleted
    }
  } catch (err) {
    button.disabled = false;
    entry.discard = false;
  }
}

/* Repaints the strip from `state.queued`, and hands back anything the queue
   lost. GATED ON `state.cell` for the same reason setStatus() is: the model is
   per conversation (it lives in the render scope) but the strip and the composer
   belong to a CELL, so a background tab records and paints nothing. Its rows
   appear the moment the user switches to it — the composer's restore() calls
   this after the scope swap, which is where every other piece of
   per-conversation composer chrome is restored. */
export function paintQueued() {
  const cell = state.cell;
  if (!cell) return;
  for (const text of state.returned.splice(0)) cell.composer.restoreDraft(text);
  // Nothing queued and no strip ever built: do not create one to hide it.
  if (!state.queued.size && !cell.queueStrip?.isConnected) return;
  // The strip is in flow, so showing or growing it shortens the transcript
  // from below: a reader at the bottom lost the working line under it
  // (flow audit 2026-10-07). Keep them at the bottom.
  const stuck = atBottom();
  const box = queueStripEl(cell);
  box.replaceChildren();
  for (const [uuid, entry] of state.queued) box.append(queueRowEl(uuid, entry));
  box.hidden = !state.queued.size;
  if (stuck) stickSoon(log);
}

function queueSend(uuid, text, images, ts) {
  state.queued.set(uuid, { text, images, ts });
  paintQueued();
}

/* The CLI started it: it is a real turn now, and it belongs in the transcript
   at the point the CLI actually reached it. resetTurn KEEPS the pulse — this is
   a boundary INSIDE the batch, exactly like the `user` case below, and the one
   status line spans the whole queue. */
function promoteQueued(uuid) {
  const entry = state.queued.get(uuid);
  if (!entry) return;
  state.queued.delete(uuid);
  paintQueued();
  resetTurn(true);
  userRow(entry.text, entry.images, { uuid, ts: entry.ts });
}

/* It will never run. The row goes, and the text goes back to the person who
   typed it — see restoreDraft() in composer.js for why appending is the only
   safe way to do that.

   `giveBack` is false for a REPLAYED event. A fresh window is handed the whole
   SSE backlog (the server marks it, parity-chrome.md "The third way"), so a
   message cancelled an hour ago is delivered again on every reload — and the
   hand-back is the one half of this that must not repeat, or the composer grows
   a zombie draft per refresh. The row still drops: replay has to converge on
   the same end state a live window reached. */
function dropQueued(uuid, giveBack = true) {
  const entry = state.queued.get(uuid);
  if (!entry) return;
  state.queued.delete(uuid);
  if (giveBack && entry.text && !entry.discard) state.returned.push(entry.text);
  paintQueued();
}

/* Every row at once. `giveBack` whenever nothing in the strip can have run: a
   dead process, and the silence watchdog — a row still SITTING in the strip has
   emitted no lifecycle event at all, and anything the CLI actually reached was
   promoted out of it by its own `started` long before five seconds of total
   silence could elapse. A fresh session (`reset`/`resumed`) hands nothing back
   here because the server does it explicitly instead, one synthetic `discarded`
   per open uuid (server.py start()). */
function clearQueued(giveBack = false) {
  if (giveBack) {
    for (const entry of state.queued.values()) {
      if (entry.text) state.returned.push(entry.text);
    }
  }
  state.queued.clear();
  paintQueued();
}

/* --- rendering somewhere other than the transcript --------------------------

   The agents drawer shows one background agent's own transcript, and plan §B-4
   forbids a second history path for it — it has to be THIS renderer. Everything
   here writes to exactly two module-level things: `log` and `state`. So the
   seam is to swap both for the length of a replay and give them back after.

   The caller owns the scope, which is the point: a drawer that polls keeps its
   own tool cards across chunks, and they can never collide with the main
   transcript's state.toolCards (a tool_use id is only unique within one
   transcript, and both sides are streaming).

   Concurrent tabs (app.js) reuse the same seam with `background: true` scopes:
   N buffered conversations rendering into detached nodes, one of them visible.

   The statusline is deliberately NOT swapped: /api/agent returns the same
   user+assistant filtered event shape /api/session does, so nothing a replay
   can carry reaches setStatus in the first place. */
/* `cell` defaults to whichever one is on screen, because that is what a
   FOREGROUND scope means: this conversation is the one being watched. Only a
   background tab (app.js) and the blank view name theirs explicitly. */
export function newRenderScope(background = false,
                               cell = background ? null : state.cell,
                               tab = "") {
  return { streamBubble: null, streamText: "", thinkingBody: null,
           thinkingPeek: null, thinkingText: "", pulse: null, outstanding: new Set(),
           queued: new Map(), returned: [], error: false,
           recapWorthy: false, recapEligible: false, toolCards: new Map(),
           run: null, cycle: null, repeat: null, touched: new Set(),
           turnEdits: new Map(),
           status: {}, background, cell, tab, chrome: {} };
}

/* How many withRenderTargets are on the stack. The swap below is only sound
   if nothing re-points `state`/`log` while fn() runs, and a render CAN move
   focus: showPermission() focuses the dialog it opens, `focusin` fires
   synchronously, and app.js focusCell() would stash and adopt scopes in the
   middle of the swap - which the finally below then undoes under the new
   focus. focusCell() reads this and waits until the swap is over. */
let targetDepth = 0;

export function inRenderTarget() {
  return targetDepth > 0;
}

export function withRenderTarget(target, scope, fn) {
  const savedLog = log;
  const savedStatusline = statusline;
  const savedState = { ...state };
  log = target;
  // Beside `log`, and for the same reason: the status line belongs to the CELL
  // the scope is on screen in. A background scope names no cell, so nothing here
  // has a status line to paint — which is what setStatus() already checks.
  statusline = scope.cell?.statusline ?? null;
  Object.assign(state, scope);
  targetDepth += 1;
  try {
    fn();
  } finally {
    targetDepth -= 1;
    Object.assign(scope, state);   // what the replay built stays with the scope
    log = savedLog;
    statusline = savedStatusline;
    Object.assign(state, savedState);
  }
}

/* One-line stroke icons, keyed by what the tool DOES rather than by its name,
   so an unlisted tool still lands on a sensible glyph. */
const ICON_PATHS = {
  edit: "M12 20h9M16.5 3.5a2.1 2.1 0 1 1 3 3L7 19l-4 1 1-4Z",
  read: "M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9zM14 3v6h6",
  run: "M4 17l6-5-6-5M12 19h8",
  find: "M11 19a8 8 0 1 1 0-16 8 8 0 0 1 0 16ZM21 21l-4.3-4.3",
  web: "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18ZM3 12h18M12 3c2.5 2.5 2.5 15.5 0 18M12 3c-2.5 2.5-2.5 15.5 0 18",
  task: "M9 11l3 3L20 6M21 12v7a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11",
  // `think` used to live here as a stroke approximation of ✻. v2.2 draws that
  // row with the terminal's own character instead — glyph() above — and the
  // gutter is shared, so the rail is unbroken either way.
};

const TOOL_ICONS = {
  Read: "read", Write: "edit", Edit: "edit", MultiEdit: "edit", NotebookEdit: "edit",
  Bash: "run", BashOutput: "run", KillShell: "run",
  Glob: "find", Grep: "find",
  WebFetch: "web", WebSearch: "web",
  Task: "task", Skill: "task", AskUserQuestion: "task", ExitPlanMode: "task",
  Agent: "task",
};

/* A TUI glyph standing in the same gutter the stroke icons use, so the column
   keeps ONE rail whether a row is drawn with an icon or with the terminal's own
   character. `mirror` marks the directional ones —
   `⎿` and `▸` carry no Unicode mirroring property and will not flip on their
   own in an RTL column, so the flip is a class the shell can switch off
   (V2-PLAN §8.9, still open). */
export function glyph(ch, { mirror = false, cls = "", hidden = true } = {}) {
  const el = label(ch, "tool-icon glyph" + (mirror ? " mirror" : "") +
                       (cls ? " " + cls : ""));
  // Decoration on a row that already says what it is (the tool verb, the
  // thought) is hidden from a screen reader; a checklist mark is the ONLY
  // thing carrying "done" or "running", so that one stays readable.
  if (hidden) el.setAttribute("aria-hidden", "true");
  return el;
}

function icon(kind) {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("class", "tool-icon");
  svg.setAttribute("aria-hidden", "true");
  const path = document.createElementNS(ns, "path");
  path.setAttribute("d", ICON_PATHS[kind] ?? ICON_PATHS.run);
  svg.append(path);
  return svg;
}

/* A tool row names the file, not the path to it — `MainActivity.kt`, not forty
   characters of `D:\…`. The full value is one click away in the params below
   and in the tooltip, which is where someone who needs it will look. A command
   keeps its head instead: `git status` identifies the call, `git` does not. */
function targetText(hint) {
  const value = String(hint);
  if (!/[\\/]/.test(value)) return value.slice(0, 60);
  if (/\s/.test(value)) return value.slice(0, 60);   // a command line, not a path
  return value.split(/[\\/]/).filter(Boolean).pop() || value;
}

/* An MCP tool arrives as `mcp__<server>__<tool>` and will never have a verb:
   the server set is per-machine, so strings.fa.js cannot enumerate it. Split
   the identifier instead of dumping all forty characters into the rail — the
   tool names the action, the server says where it came from. Fallback only. */
function mcpName(name) {
  const m = /^mcp__(.+?)__(.+)$/.exec(name);
  return m && { server: m[1], tool: m[2] };
}

/* Subagents, from `initialize.agents` — [{name, description, model?}]. Like the
   MCP servers the set is per-machine (project agents, plugins), so it can never
   live in strings.fa.js. There is no control subtype that PICKS one — the model
   dispatches them itself — so this is a label, not a picker: it lets a Task row
   say which agent ran instead of only «کار فرعی». */
const agents = new Map();   // name -> description

export function setAgents(list) {
  agents.clear();
  for (const agent of Array.isArray(list) ? list : []) {
    if (agent?.name) agents.set(agent.name, agent.description || "");
  }
}

function toolSummary(name, toolInput) {
  /* `Agent` dispatches a background helper, and its NAME says nothing — five
     helpers would be five identical «Agent» rows. What tells them apart is the
     one line the model wrote about the work (input.description); the subagent
     type, or the model it runs on, is where it came from — the same split as
     the MCP row below. */
  if (name === "Agent") {
    const nodes = [icon("task")];
    // The model usually writes it in English, and it is sitting in an RTL row:
    // isolate it (spec rule 2). <bdi dir="auto"> rather than a forced LTR,
    // because the same field in Persian must still read right-to-left.
    const desc = document.createElement("bdi");
    desc.className = "tool-name";
    desc.setAttribute("dir", "auto");
    desc.textContent = toolInput?.description || FA.toolVerbs.Agent;
    nodes.push(desc);
    const origin = toolInput?.subagent_type || toolInput?.model;
    if (origin) {
      const chip = pathEl(String(origin));
      chip.classList.add("tool-server");
      chip.title = agents.get(origin) || String(origin);
      nodes.push(chip);
    }
    return nodes;
  }
  const verb = FA.toolVerbs?.[name];
  const mcp = verb ? null : mcpName(name);
  const nodes = [icon(TOOL_ICONS[name]),
                 label(mcp ? mcp.tool : (verb ?? name),
                       verb ? "tool-verb" : "tool-name")];
  if (mcp) {
    // Latin identifier in an RTL row: isolate it, same as any path (rule 2).
    const srv = pathEl(mcp.server);
    srv.classList.add("tool-server");
    nodes.push(srv);
  }
  const intent = !mcp && toolIntent(name, toolInput);
  if (intent) {
    nodes.push(intentEl(intent, "tool-target", toolInput?.command));
    return nodes;
  }
  // The one parameter that identifies the call, LTR-isolated. Task and Skill
  // name no file at all, so the agent or skill they dispatch is what tells the
  // rows apart — without it every subagent is the same «کار فرعی» line.
  const hint = toolInput?.file_path ?? toolInput?.path ?? toolInput?.command
            ?? toolInput?.pattern ?? toolInput?.url
            ?? toolInput?.subagent_type ?? toolInput?.skill;
  if (hint) {
    const target = pathEl(targetText(hint));
    target.classList.add("tool-target");
    // What an agent IS, when the CLI told us — otherwise the value itself.
    target.title = agents.get(hint) || String(hint);
    nodes.push(target);
  }
  // «+12 −3» on the collapsed row: the size of the change, without opening it.
  // Latin digits — this abuts a technical value (spec rule 5).
  const diff = diffOf(name, toolInput);
  if (diff && (diff.added || diff.removed)) {
    const stat = label("", "diff-stat");
    if (diff.added) stat.append(label("+" + diff.added, "d-add"));
    if (diff.removed) stat.append(label("−" + diff.removed, "d-del"));
    nodes.push(stat);
  }
  if (!hint && Array.isArray(toolInput?.questions)) {
    // A question has no path to name, so the row carries its header. NOT
    // through pathEl: the header is prose the model wrote and may be Persian,
    // and forcing it LTR is the spec's first trap.
    const heads = toolInput.questions.map((q) => q.header).filter(Boolean);
    if (heads.length) {
      const el = label(heads.join("، "), "tool-target");
      el.setAttribute("dir", "auto");
      nodes.push(el);
    }
  }
  return nodes;
}

/* Tool parameters, key by key. Used by BOTH the tool card and the permission
   dialog (chrome.js) so the user sees the same thing when a call is announced
   and when they are asked to approve it — spec rule 8.

   Not JSON.stringify: it escapes every backslash, so a Windows path arrives as
   C:\\Users\\... and Persian content arrives as \u06cc\u0627. The person
   approving this is non-technical and must see the real text they are trusting. */
export function renderParamRows(toolInput) {
  const frag = document.createDocumentFragment();
  for (const [key, value] of Object.entries(toolInput ?? {})) {
    const row = document.createElement("div");
    row.className = "param-row";
    row.append(label(key, "param-key"));
    const box = document.createElement("div");
    box.className = "tool-output";   // LTR container; linesAuto restores per-line direction
    box.append(linesAuto(typeof value === "string"
      ? value
      : JSON.stringify(value, null, 2)));
    row.append(box);
    frag.append(row);
  }
  return frag;
}

/* --- diffs -----------------------------------------------------------------

   An Edit carries old_string/new_string, a Write carries content. Rendering
   those as two param blobs makes the reader diff them by eye, which is exactly
   the job a computer should do — and the person doing it here is the one being
   asked to APPROVE the change.

   The line numbers count within the hunk, not within the file: an Edit's
   old_string is a fragment and the CLI never says where it sits. Numbering it
   from the file's start would be a confident lie.

   `.diff` already exists in the spec's base CSS (LTR + isolate + monospace +
   its own scroll box) — this fills it rather than inventing a container. */

const DIFF_MAX_ROWS = 400;      // beyond this the box is scrolled, not read
const DIFF_MAX_CELLS = 250000;  // the LCS table is O(n·m); a big Write skips it

/* Which input keys the diff already speaks for, so they are not ALSO printed
   underneath it as raw parameters. */
const DIFF_KEYS = {
  Write: ["content"],
  Edit: ["old_string", "new_string"],
  MultiEdit: ["edits"],
};

function lineDiff(beforeText, afterText) {
  const a = beforeText ? beforeText.split("\n") : [];
  const b = afterText ? afterText.split("\n") : [];
  if (!a.length || !b.length || a.length * b.length > DIFF_MAX_CELLS) {
    // Nothing to align — one side is empty (a Write) or the pair is big enough
    // that the table costs more than the alignment is worth.
    return [...a.map((text) => ({ type: "del", text })),
            ...b.map((text) => ({ type: "add", text }))];
  }

  // Standard LCS length table, filled from the end so the walk below is
  // forward — which keeps the output in file order without a reverse.
  const n = a.length, m = b.length, w = m + 1;
  const dp = new Uint32Array((n + 1) * w);
  for (let i = n - 1; i >= 0; i--) {
    for (let j = m - 1; j >= 0; j--) {
      dp[i * w + j] = a[i] === b[j]
        ? dp[(i + 1) * w + j + 1] + 1
        : Math.max(dp[(i + 1) * w + j], dp[i * w + j + 1]);
    }
  }

  const rows = [];
  let i = 0, j = 0;
  while (i < n && j < m) {
    if (a[i] === b[j]) rows.push({ type: "same", text: a[i++] }), j++;
    else if (dp[(i + 1) * w + j] >= dp[i * w + j + 1]) rows.push({ type: "del", text: a[i++] });
    else rows.push({ type: "add", text: b[j++] });
  }
  while (i < n) rows.push({ type: "del", text: a[i++] });
  while (j < m) rows.push({ type: "add", text: b[j++] });
  return rows;
}

/* The before/after pairs a tool call implies, or null when it implies none.
   Unlisted tools fall through to plain parameters — never guess a shape. */
function diffPairs(name, input) {
  if (!input) return null;
  if (name === "Write" && typeof input.content === "string") {
    return [{ before: "", after: input.content }];
  }
  if (name === "Edit"
      && typeof input.old_string === "string" && typeof input.new_string === "string") {
    return [{ before: input.old_string, after: input.new_string }];
  }
  if (name === "MultiEdit" && Array.isArray(input.edits)) {
    return input.edits
      .filter((e) => typeof e?.old_string === "string")
      .map((e) => ({ before: e.old_string, after: e.new_string ?? "" }));
  }
  return null;
}

export function diffOf(name, input) {
  const pairs = diffPairs(name, input);
  if (!pairs?.length) return null;
  const rows = [];
  for (const pair of pairs) {
    if (rows.length) rows.push({ type: "gap" });
    rows.push(...lineDiff(pair.before, pair.after));
  }
  return {
    rows,
    added: rows.filter((r) => r.type === "add").length,
    removed: rows.filter((r) => r.type === "del").length,
  };
}

const EDIT_TOOLS = new Set(["Edit", "Write", "MultiEdit", "NotebookEdit"]);

/* One row of a diff box. Shared by renderDiff() and renderUnifiedDiff() so a
   tool's diff and git's diff are the same rows, and spec rule 8 covers both. */
function diffLine(type, oldNo, newNo, text) {
  const line = document.createElement("div");
  line.className = "dl " + type;
  if (type === "gap") return line;
  line.append(label(type === "add" ? "" : String(oldNo), "dn"),
              label(type === "del" ? "" : String(newNo), "dn"),
              label(type === "add" ? "+" : type === "del" ? "−" : " ", "dm"));
  // Per LINE, not per box: an Edit whose content is Persian must read
  // right-to-left inside an LTR diff (spec rule 8, same as tool output).
  const dt = label(text, "dt");
  dt.setAttribute("dir", "auto");
  line.append(dt);
  return line;
}

function renderDiff(diff) {
  const box = document.createElement("div");
  box.className = "diff";
  let oldNo = 0, newNo = 0;
  for (const row of diff.rows.slice(0, DIFF_MAX_ROWS)) {
    if (row.type === "gap") { box.append(diffLine("gap")); continue; }
    if (row.type !== "add") oldNo++;
    if (row.type !== "del") newNo++;
    box.append(diffLine(row.type, oldNo, newNo, row.text));
  }
  if (diff.rows.length > DIFF_MAX_ROWS) {
    box.append(label(FA.diffTruncated.replace("{n}", diff.rows.length - DIFF_MAX_ROWS),
                     "dl meta"));
  }
  return box;
}

/* git's unified diff as the same rows (§D12). Hunk headers set the line
   numbers and become a gap between hunks; the file headers are dropped. */
export function renderUnifiedDiff(text) {
  const box = document.createElement("div");
  box.className = "diff";
  let oldNo = 0, newNo = 0, rows = 0, hunks = 0;
  for (const raw of String(text ?? "").split("\n")) {
    const hunk = /^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@/.exec(raw);
    if (hunk) {
      if (hunks++) box.append(diffLine("gap"));
      oldNo = Number(hunk[1]) - 1;
      newNo = Number(hunk[2]) - 1;
      continue;
    }
    // Headers before the first hunk, git's "\ No newline", and the empty
    // string after the last newline - a blank CONTEXT line is " ", never "".
    if (!hunks || !raw || raw.startsWith("\\")) continue;
    if (rows++ >= DIFF_MAX_ROWS) continue;
    const type = raw[0] === "+" ? "add" : raw[0] === "-" ? "del" : "same";
    if (type !== "add") oldNo++;
    if (type !== "del") newNo++;
    box.append(diffLine(type, oldNo, newNo, raw.slice(1)));
  }
  if (rows > DIFF_MAX_ROWS) {
    box.append(label(FA.diffTruncated.replace("{n}", rows - DIFF_MAX_ROWS), "dl meta"));
  }
  return box;
}

/* What a tool call shows once opened, and in the permission dialog. ONE
   function for both so the thing being approved is the thing being shown —
   the two used to differ, and the dialog's version was the worse one. */
export function renderToolDetail(name, toolInput) {
  const frag = document.createDocumentFragment();
  // The plan is the whole point of plan mode: it is what the person is being
  // asked to consent to, and it is written as markdown for a human to read.
  // Through renderParamRows it would arrive as a monospace `plan:` blob in an
  // LTR box — technically correct and nobody reads it.
  if (name === "ExitPlanMode" && typeof toolInput?.plan === "string") {
    const wrap = document.createElement("div");
    wrap.className = "msg assistant plan-body";
    wrap.append(renderMarkdown(toolInput.plan));
    frag.append(wrap);
    return frag;
  }
  const diff = diffOf(name, toolInput);
  if (diff) {
    frag.append(renderDiff(diff));
    const rest = { ...toolInput };
    for (const key of DIFF_KEYS[name] ?? []) delete rest[key];
    frag.append(renderParamRows(rest));
  } else {
    frag.append(renderParamRows(toolInput));
  }
  return frag;
}

/* AskUserQuestion, in the transcript. The dialog (chrome.js) is what the user
   ANSWERS; this is the record of it, and in history replay it is the only thing
   there is — so it has to read as a question rather than as a JSON dump.
   Both halves live here because both are fed by the one renderer. */
/* --- AskUserQuestion prose: ONE implementation, two chromes -----------------

   The tool is rendered twice — as the dialog the user answers in (chrome.js
   renderQuestions) and as the card the transcript keeps (renderQuestionBody
   below) — and every word of it is markdown the model wrote. The two differ in
   chrome (a fieldset with radio inputs, versus a list) and must not differ in
   anything else, because they already did: when the dialog's question and
   legend were moved onto the inline pipeline, the transcript's header stayed
   raw textContent, so the same header read scrambled in one of the two places
   and nothing said so. The callers own their elements; these own what goes in.

   Two functions and not one, because they are two different operations: a
   header or a question MEASURES ITSELF, while an option row measures its
   CONTAINER after both of its parts are in. */

/* Header and question. Inline markdown first — as textContent an inline `code`
   span keeps its backticks and its neutral characters reorder against the
   Persian around them — then the block measures its own direction, because
   these open with a Latin technical term often enough that first-strong alone
   flips them. */
export function questionProse(el, markdown) {
  return autoDir(fillInline(el, markdown));
}

/* One option, into a container the caller made. The label is a <bdi>, not a
   span: "Sparkling water" would otherwise decide dir="auto" for the whole row
   and drag its Persian description left with it. dir="auto" skips descendants
   carrying their own direction, so isolating the label hands the decision to
   the prose (spec rule 2) — which is why the container is measured AFTER both
   parts are in, never before. A label with no description inherits the shell. */
export function questionOption(stack, option, labelCls, descCls) {
  const name = document.createElement("bdi");
  name.className = labelCls;
  fillInline(name, option.label);
  stack.append(name);
  if (option.description) {
    stack.append(fillInline(label("", descCls), option.description));
    // A short pane cuts the note to one line (style.css, pcg-rf8.11); the
    // whole of it stays one hover away.
    stack.title = option.description;
  }
  // A description with no letters («-», «42») leaves dir="auto" nothing to
  // read past the isolated label, and the row fell LTR (flow audit
  // 2026-10-07). The label decides then, as it would on its own.
  if (!/\p{L}/u.test(option.description ?? "")) {
    stack.setAttribute("dir", autoDir(name).getAttribute("dir"));
    return stack;
  }
  return autoDir(stack);
}

export function renderQuestionBody(questions) {
  const frag = document.createDocumentFragment();
  for (const q of questions ?? []) {
    const wrap = document.createElement("div");
    wrap.className = "q-block";
    if (q.header) wrap.append(questionProse(label("", "q-header"), q.header));
    const text = document.createElement("p");
    text.className = "q-text";
    wrap.append(questionProse(text, q.question));
    const ul = document.createElement("ul");
    ul.className = "q-options";
    for (const option of q.options ?? []) {
      ul.append(questionOption(document.createElement("li"), option,
                               "q-label", "q-desc"));
    }
    if (ul.children.length) wrap.append(ul);
    frag.append(wrap);
  }
  return frag;
}

/* The Questions row (pcg-ahh.2, after the VS Code extension): an answered
   question's card shuts — its options are history now — and one row stays in
   the open under it, saying what was asked and what was picked. The same
   prose builders as the dialog and the card, so a header opening with a Latin
   term reads the same in all three. Live and replayed alike: both carry the
   structured result (server.py passes the transcript's toolUseResult on). */
function questionsRow(body, questions, answers) {
  const row = document.createElement("div");
  row.className = "q-row";
  row.setAttribute("role", "group");
  row.setAttribute("aria-label", FA.questionsRow);
  row.append(label(FA.questionsRow, "q-row-head"));
  const asked = (questions ?? []).length ? questions : Object.keys(answers).map(
    (question) => ({ question }));
  for (const q of asked) {
    const value = answers[q.question];
    const line = document.createElement("div");
    line.className = "q-answer";
    const asked = questionProse(label("", "q-asked"), q.header || q.question || "");
    const picked = document.createElement("bdi");
    picked.className = "q-picked";
    picked.textContent = Array.isArray(value) ? value.join("، ") : (value || FA.askNoAnswer);
    line.append(asked, picked);
    // The question decides the line, and the pick is isolated inside it: both
    // children carry their own direction, so dir="auto" here would read
    // nothing and fall to LTR (spec rule 2).
    line.setAttribute("dir", asked.getAttribute("dir") === "rtl" ? "rtl" : "ltr");
    row.append(line);
  }
  if (!Object.keys(answers).length) row.append(label(FA.askSkipped, "meta"));
  const details = body?.closest("details");
  if (details) {
    details.open = false;
    details.after(row);
  } else {
    append(row);
  }
  return row;
}

/* --- a background agent reporting back ------------------------------------- */

/* The block is XML-escaped by the CLI, so unescape after extracting — and `&`
   LAST, or a literal "&amp;lt;" in the agent's own output turns into "<". */
function xmlText(source, tag) {
  const match = new RegExp(`<${tag}>([\\s\\S]*?)</${tag}>`).exec(source);
  return match
    ? match[1].trim()
        .replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&amp;/g, "&")
    : "";
}

/* What the user actually wants to know: that the helper finished, which one,
   and what it came back with. The task-id, tool-use-id, output-file and note
   are plumbing — the CLI writes them for itself. */
function renderTaskNote(text) {
  // Counted on the run's line as «(N ناموفق)», the site's «(N failed)».
  const failed = xmlText(text, "status") === "failed";
  const summary = xmlText(text, "summary");
  const result = xmlText(text, "result");
  const nodes = [icon("task"),
                 label(xmlText(text, "status") === "completed"
                       ? FA.agentDone : FA.agentEnded, "tool-verb")];
  if (summary) {
    // The CLI writes the summary in English: isolate it rather than letting it
    // flip the Persian row around it (spec rule 2).
    const el = document.createElement("bdi");
    el.className = "tool-target";
    el.setAttribute("dir", "auto");
    el.textContent = summary;
    nodes.push(el);
  }
  if (!result) {
    // A backgrounded shell command notifies the same way and has no transcript
    // and no result — the line IS the event, and a card that opens onto
    // nothing is worse than no card.
    const row = document.createElement("div");
    row.className = "msg assistant meta agent-note";
    if (failed) row.dataset.failed = "1";
    row.append(...nodes);
    append(row);
    return;
  }
  // Not a `.tool` card: it is a report, not a step, so it never joins a run of
  // tool calls. The body is the agent's final text, written as markdown for a
  // human — through renderMarkdown like every other message (spec rules 1-2).
  const { body } = card("agent-note", nodes, { data: { failed: failed ? "1" : "" } });
  const wrap = document.createElement("div");
  // `nested`: this assistant body sits INSIDE a card, so it is not a row of
  // the column and must not wear the column's ⏺ (style.css).
  wrap.className = "msg assistant nested";
  wrap.append(renderMarkdown(result));
  body.append(wrap);
}

function renderTodos(items) {
  const { body } = card("todos", [label(FA.todos, "tool-name")], { open: true });
  const ul = document.createElement("ul");
  for (const item of items ?? []) {
    const li = document.createElement("li");
    li.dataset.status = item.status ?? "pending";
    li.setAttribute("dir", "auto");
    // The TUI's own checklist marks, counted in the binary
    //: ☐ pending, ☑ done, ▸ running. V2-PLAN §3.1
    // writes the done box as ☒; the build has ☑ and §3.6's rule is that the
    // binary wins. `▸` is directional and mirrors with the rest of them.
    const done = item.status === "completed";
    const running = item.status === "in_progress";
    li.append(glyph(done ? "☑" : running ? "▸" : "☐",
                    { mirror: running, cls: "todo-mark", hidden: false }),
              document.createTextNode(item.content ?? ""));
    ul.append(li);
  }
  body.append(ul);
}

/* «گفتگو فشرده شد» — the CLI made room by summarising everything before this
   point, and the transcript above the line is no longer what the model can
   see. The TUI draws a divider and says so; this is that divider, built from
   the event's own `compact_metadata` rather than from scraped text
   (wiki/cli-stream-json-findings.md §5.9: only `trigger` and `pre_tokens` are
   always present, everything after is spread conditionally). */
function renderCompactBoundary(meta) {
  const el = document.createElement("div");
  el.className = "divider compacted";
  el.append(label(FA.compacted, "divider-text"));
  const before = meta?.pre_tokens, after = meta?.post_tokens;
  if (typeof before === "number") {
    // Latin-free: these abut Persian prose on the same line (spec rule 5's
    // other half — a number in a sentence is prose, not a technical value).
    const note = label(FA.compactedTokens
      .replace("{before}", faNum(before))
      .replace("{after}", typeof after === "number" ? faNum(after) : "…"),
      "divider-note");
    note.setAttribute("dir", "auto");
    el.append(note);
  }
  append(el);
}

function renderRaw(event) {
  const { body } = card("raw", [label(FA.rawEvent, "tool-name"),
                                label(event.type ?? "?", "meta")]);
  body.append(block("tool-output", JSON.stringify(event, null, 2)));
}

/* --- statusline ----------------------------------------------------------- */

/* Percent of the five-hour window at which the CLI itself starts saying so.
   `var Obo=0.95` in the 2.1.261 bundle, the default branch of the per-plan
   table beside it. Lifted, not chosen, and gated. */
const QUOTA_WARN_AT = 95;

/* Everything in the statusline except the folder belongs to ONE conversation:
   the session id, what it cost, how full its context is, and the machine's own
   statusLine output. Carrying them into the next session is a lie that looks
   like data — a fresh chat showing the previous one's cost. Called from the
   `reset` event, which is the single place a session is swapped (project
   switch, new chat and resume all restart the CLI through it). */
export function resetStatus() {
  state.status = { cwd: state.status.cwd };
  setStatus({});
  // The «context is filling up» notice is the same number in another shape. A
  // new session starts empty, so it has to go with the meter that raised it.
  toChrome("context", 0);
}

/* The TUI's own posture row — `⏵⏵ accept edits on (shift+tab to cycle)`,
   translated. v2.5 draws it INSTEAD of the pill the
   composer row used to carry, which is why it also carries the
   key: the affordance left with the chip and the sentence has to replace it.

   Driven by the WRAPPER's posture, with the CLI's own `permissionMode` as the
   fallback. The CLI cannot tell the two apart on its own — «محتاط» and
   «تأیید همه» are both `default` down the pipe, and the difference is the
   wrapper's auto-approve flag (server.py POSTURES) — while a mode nobody here
   set (`bypassPermissions`, `auto`) only ever arrives as a mode. §8.4: a mode
   the window can receive but not set still needs a name on screen. */
const POSTURE_ROW = {
  plan:              { text: () => FA.slPosturePlan,        arrows: 1 },
  ask:               { text: () => FA.slPostureAsk,         arrows: 1 },
  default:           { text: () => FA.slPostureAsk,         arrows: 1 },
  acceptEdits:       { text: () => FA.slPostureAcceptEdits, arrows: 2 },
  // The wrapper's own approve-all, named apart from the CLI's `auto` below:
  // calling both «حالت خودکار» is the confusion pcg-ahh.3 removed.
  autoApprove:       { text: () => FA.slPostureAutoApprove, arrows: 2 },
  auto:              { text: () => FA.slPostureAuto,        arrows: 2 },
  bypassPermissions: { text: () => FA.slPostureBypass,      arrows: 2, danger: true },
};

/* The same sentence without the row, for `/status` (js/commands.js): the
   status block names the posture in the words the status line uses, so the two
   surfaces cannot describe the same mode differently. */
export function postureText(name) {
  return POSTURE_ROW[name]?.text() ?? "";
}

/* A main-loop reply's own prompt size, between two get_context_usage answers
   (bar.js liveContext). The notice above the composer hears of a FALL only (a
   compaction clears it): mid-turn, near the limit, the CLI compacts by itself,
   and a card asking for it would be noise. */
function noteLiveContext(message) {
  const patch = liveContext(state.status.contextDetail, message?.usage, message?.model);
  if (!patch) return;
  setStatus(patch, { quiet: patch.context >= (state.status.context ?? 0) });
}

export function setStatus(patch, { quiet = false } = {}) {
  Object.assign(state.status, patch);
  // One number, two readers: the meter below and the notice above the composer.
  // Driving the notice from here means every source of a context figure (the
  // CLI's own get_context_usage, and the `result` fallback) feeds it for free.
  if (typeof patch.context === "number" && !quiet) toChrome("context", patch.context);
  // state.status IS the tab's own statusline data (the scope carries it), so a
  // background tab has already recorded everything above; only the paint belongs
  // to a cell, and app.js repaints from the scope at switch time.
  if (!state.cell || !statusline) return;
  statusline.replaceChildren();
  const s = state.status;
  // The composer bar's ◔: the same figure, as a ring.
  const ring = state.cell.root?.querySelector(".bar-ring");
  if (ring) paintRing(ring, s.context);
  paintCache(state.cell.root?.querySelector(".bar-cache"), s.cache);
  // Which conversation this transcript is, for the pins. A cell's
  // log shows one conversation after another (app.js placeIn), so the stamp
  // follows whatever is in it now — a fresh one with no id yet included.
  const sid = s.sessionId || "";
  if (log && log.dataset.sid !== sid) {
    log.dataset.sid = sid;
    loadPins(sid);
    paintPinRail(log, sid);
  }

  // NO line for the machine's own statusLine output any more (user decision,
  // 2026-09-29). It was drawn first, as the TUI does, but
  // in this window everything it said is already on screen, better drawn: the
  // folder is the pane header, the model, effort and context are the composer
  // bar, the quota is the bar's ◔ panel. A row repeating all of it in mono was
  // the noise the user asked to be rid of. state.status.custom still records
  // what the script printed; nothing paints it.

  /* THE STATE LINE, since CLAUDE-AI-PARITY.md P1: only what the composer bar
     cannot say. The posture, the model and the context used to open this line
    and the bar under the prompt now says all three
     — two rows naming the same mode and model was the duplication the user
     reported. What is left is news: the quota nearly spent, files changed. The
     line is absent when it has nothing to say. */
  const row = document.createElement("div");
  row.className = "sl-line sl-state";
  const add = (el) => {
    if (row.childElementCount) row.append(label("·", "sl-sep"));
    row.append(el);
  };
  // The five-hour window nearly spent - the binary's own 0.95 default,
  // re-derived by test_tui_vocab.py §10. A warning, so it is a word in the
  // line rather than a fourth row.
  if (s.quota !== undefined && s.quota >= QUOTA_WARN_AT) add(label(FA.slQuotaWarn, "sl-warn"));
  // WHAT IS IN USE (user decision, 2026-10-06): the statusLine script's own
  // [BADGES] and nothing else of it. The row that repeated the folder, the
  // model and the context stays gone; a bracketed word is the one thing that
  // script says which this window cannot say itself — a mode a hook switched
  // on ([PONYTAIL], [CAVEMAN:lite]), a worktree. A badge opens with a letter,
  // which is what keeps a `[███░░]` meter out.
  for (const seg of s.custom ?? []) {
    for (const m of String(seg.text ?? "").matchAll(/\[([A-Za-z][\w:.\- ]{0,23})\]/g)) {
      const badge = pathEl(m[1]);
      badge.classList.add("sl-badge");
      add(badge);
    }
  }
  // Files changed in this folder (§D12), counted by git after each turn. A
  // button: it is the way into the Changes panel.
  if (s.changes > 0) {
    const cell = state.cell;
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "sl-changes";
    btn.textContent = FA.slChanges.replace("{n}", faNum(s.changes));
    btn.addEventListener("click", () => cell.changes?.open());
    add(btn);
  }
  if (row.childElementCount) statusline.append(row);
  // The sidebar's own five-hour meter is gone too (same decision): the bar's
  // ◔ panel shows the same limit with its reset time, and a third copy of one
  // number is not information.
}

/* «Opus 5.5» for `claude-opus-5-5`, the way the TUI names a model in its own
   status line; the full id stays in the tooltip. A name that does not look like
   a Claude model id is shown as it came. */
export function shortModel(id) {
  if (!/^claude-[a-z]+(-|$)/.test(String(id))) return String(id);
  const bare = String(id).replace(/^claude-/, "");
  const suffix = (bare.match(/\[[^\]]*\]$/) || [""])[0];
  const parts = bare.replace(/\[[^\]]*\]$/, "").split("-").filter((x) => !/^\d{8}$/.test(x));
  const family = parts.shift() || bare;
  if (!/^[a-z]+$/.test(family)) return String(id);
  const version = parts.filter((x) => /^\d+$/.test(x)).join(".");
  return family[0].toUpperCase() + family.slice(1) + (version ? " " + version : "")
    + (suffix ? " " + suffix : "");
}

/* --- ctrl+o: the TUI's transcript mode --------------------------------------

   `app:toggleTranscript`, Global context, wiki/tui-keys.md. The TUI opens a
   separate transcript screen where every tool result is shown in full; the
   window has no second screen — the column IS the transcript — so the key does
   there what that screen does: open every tool result in the column at once,
   and shut them again. The TUI's own hint string says «(ctrl+o to expand)»,
   which is why this key and not `ctrl+e` (wiki/tui-keys.md, deviation 4).

   ponytail: it acts on the cards that are in the column when it is pressed.
   A card appended afterwards arrives shut like every other one — this is a
   view action, not a mode, and a mode would have to be per tab, restored on
   switch, and reconciled with every card the user opened by hand. */
export function toggleTranscript(logEl = log) {
  const cards = [...logEl.querySelectorAll("details.card")];
  if (!cards.length) return false;
  const opening = cards.some((card) => !card.open);
  for (const card of cards) card.open = opening;
  return true;
}

/* A `!` line and what it printed (V2-PLAN §3.1, last row). The same card shape
   a tool row uses, deliberately: it IS one — the wrapper ran a command in the
   project folder and its output is going into the conversation with the next
   message (server.py park_context). So it collapses like one, counts its lines
   like one, and opens with the same ctrl+o.

   The command and its output are a shell transcript: mono and LTR as a block,
   with each line free to resolve its own direction (spec rule 8) because a
   Persian filename in an `ls` is still Persian. */
function renderShell(ev) {
  const command = String(ev.command ?? "");
  const stdout = String(ev.stdout ?? "");
  const stderr = String(ev.stderr ?? "");
  const failed = ev.code !== 0;
  const line = label(command, "shell-cmd");
  line.setAttribute("dir", "ltr");
  const { body } = card("shell", [glyph("$", { cls: "shell-mark" }), line]);
  if (failed) {
    // The exit code only when it is news: `0` on every successful line would
    // be noise on a row that is already saying it worked by saying nothing.
    body.parentElement.querySelector(":scope > summary")
      ?.append(label(FA.shellExit.replace(
        "{n}", ev.code === null || ev.code === undefined ? "—" : faNum(ev.code)),
        "tool-repeat"));
  }
  const text = [stdout, stderr].filter(Boolean).join("\n");
  const out = block("tool-output", "");
  out.append(linesAuto(text || FA.shellNoOutput));
  if (stderr && !stdout) out.style.color = "var(--danger)";
  body.append(out);
  markResult(body, text, failed);
}

/* A `!` line is not in the event stream at all: the wrapper parks its tagged
   output and it rides in FRONT of the next message as its own text block
   (server.py bash_message / park_context), which is the TUI's own tagging and
   the shape the CLI writes for its own `!` lines too. So a REPLAYED transcript
   delivers the command and its output as prose inside the user's bubble, tags
   and all. Measured 2026-09-05 in ~/.claude/projects: `<bash-input>CMD
   </bash-input>` followed by an optional `<bash-stdout>…</bash-stdout>` and an
   optional `<bash-stderr>…</bash-stderr>`, in that order.

   The exit code is nowhere in the transcript, so a replayed row reports none —
   `code: 0` is "say nothing about it", which is what renderShell already does
   for a command that worked. */
function splitBashBlocks(text) {
  // Built per call: a /g regex carries lastIndex, and one shared between two
  // messages skips the second one's first block.
  const re = /<bash-input>([\s\S]*?)<\/bash-input>(?:\s*<bash-stdout>([\s\S]*?)<\/bash-stdout>)?(?:\s*<bash-stderr>([\s\S]*?)<\/bash-stderr>)?/g;
  const shells = [];
  const rest = text.replace(re, (_all, command, stdout, stderr) => {
    shells.push({ command: command.trim(), stdout: stdout ?? "",
                  stderr: stderr ?? "", code: 0 });
    return "";
  }).trim();
  return { shells, rest };
}

/* The same view action, aimed at one KIND of card. `ctrl+t` is the TUI's
   `app:toggleTodos` and `alt+t` its `chat:thinkingToggle`; both are "show me
   the thing I collapsed", and neither is a mode — see the note above. */
function toggleKind(logEl, selector) {
  const cards = [...logEl.querySelectorAll(selector)];
  if (!cards.length) return false;
  const opening = cards.some((card) => !card.open);
  for (const card of cards) card.open = opening;
  return true;
}

export function toggleTodos(logEl = log) {
  return toggleKind(logEl, "details.card.todos");
}

export function toggleThinking(logEl = log) {
  return toggleKind(logEl, "details.card.thinking");
}

/* `getFocused` hands back the cell the keyboard belongs to right now. The key is
   bound on the DOCUMENT — it means the same thing wherever focus happens to be —
   so with more than one column on screen the binding cannot know which one it
   acts on until it fires. */
export function initTranscript(getFocused) {
  document.addEventListener("keydown", (e) => {
    if (!e.ctrlKey || e.altKey || e.metaKey || e.shiftKey) return;
    if (e.defaultPrevented) return;
    // Edge would open its file picker (ctrl+o) or a new tab (ctrl+t) over the
    // window, and there is no way back to the conversation from either that a
    // non-technical user will find. Edge --app intercepts ctrl+t before the
    // page ever sees it, which is why the checklist toggle is only reachable
    // in a normal tab — the browser's key wins, as wiki/tui-keys.md says.
    const logEl = getFocused?.()?.log ?? log;
    if (e.key === "o") {
      e.preventDefault();
      toggleTranscript(logEl);
    } else if (e.key === "t") {
      e.preventDefault();
      toggleTodos(logEl);
    }
  });
}

/* --- the renderer --------------------------------------------------------- */

const HANDLED = new Set([
  "system", "assistant", "user", "result", "stream_event",
  "rate_limit_event", "wrapper", "raw", "prompt_suggestion",
]);

/* The four command_lifecycle states that CLOSE a message. `cancelled` is also
   what a user-requested removal looks like, so it is not by itself a failure —
   all four mean the same thing here: that command will not report again. */
const TERMINAL_COMMAND = new Set(["completed", "cancelled", "discarded",
                                  "refused"]);

export function renderEvent(ev) {
  switch (ev.type) {
    case "system":
      if (ev.subtype === "init") {
        setStatus({
          model: ev.model,
          cwd: ev.cwd,
          mode: ev.permissionMode,
          sessionId: ev.session_id,
        });
        if (ev.permissionMode) toChrome("cliMode", ev.permissionMode);
        // The topbar name follows the column this conversation is IN; the
        // sidebar highlight, the project list and the agents strip follow the
        // column the keyboard is in, because there is one of each per window.
        // A background tab's own cwd and session id are in its scope's status
        // above, which is what app.js repaints from at switch.
        if (state.cell) setChrome(ev.cwd);
        if (onFocused()) {
          setCurrentSession(ev.session_id);
          refreshProjects();
          // session_id is genuinely known only from here — agents.js's own
          // reset (below, wrapper/reset) fires this too early: it runs right
          // after resetStatus() clears state.status.sessionId, and the server
          // hard-requires `id` on /api/agents, so that refresh was provably
          // always a 400. A resumed session may already have helpers out; this
          // is what picks them up.
          refreshAgents();
        }
        // The CLI is authoritative about what commands exist on this machine
        // (custom skills, plugins) — never scan skill directories ourselves.
        if (Array.isArray(ev.slash_commands)) {
          toChrome("slash", ev.slash_commands);
        }
        // The model this turn actually ran on: the only real confirmation that
        // a set_model took effect (its own ack is empty).
        toChrome("model", ev.model);
        // Whether an effort change keeps the prompt cache (true: the CLI sends
        // the effort inside the conversation) or rewrites it (false). The
        // effort track asks before a costly change only (controls.js).
        if (typeof ev.per_turn_effort_active === "boolean") {
          toChrome("perTurnEffort", ev.per_turn_effort_active);
        }
        // Same class of evidence for the output style: this is the CLI naming
        // what the turn ran under, not us reading back our own write.
        toChrome("outputStyle", ev.output_style);
        // …and into the status line, which is where the style chip's text went
        // setStatus writes the TAB's own status object, so a
        // background conversation records its style without painting it.
        if (ev.output_style) setStatus({ style: ev.output_style });
      } else if (ev.subtype === "per_turn_effort_changed") {
        // The API refused the effort inside the conversation: from here to the
        // next init a level change rewrites the cached prefix. The CLI reports
        // only this direction (its own schema, 2.1.355).
        toChrome("perTurnEffort", false);
      } else if (ev.subtype === "compact_boundary") {
        renderCompactBoundary(ev.compact_metadata);
        if (state.status.cache) setStatus({ cache: { ...state.status.cache, compacted: true } });
      } else if (ev.subtype === "task_progress" || ev.subtype === "task_started") {
        // A background helper's own running report — tokens, tool uses, the
        // tool it is on. Chrome for
        // the tasks panel (agents.js), never a transcript row.
        noteTaskProgress(ev);
      } else if (ev.subtype === "status" && ev.permissionMode) {
        // The CLI's echo of a permission-mode change. The statusline shows the
        // raw mode; the pill has its own wrapper-level event.
        setStatus({ mode: ev.permissionMode });
        toChrome("cliMode", ev.permissionMode);
      }
      // hook_started / hook_response are noise for the user.
      return;

    case "stream_event": {
      const inner = ev.event;
      // The API's own running total for the message being written — the only
      // LIVE token source there is. The `assistant` event below carries the
      // settled figure, and neither alone is right: this one resets to zero at
      // every message boundary, that one arrives only after the message ends.
      if (inner?.type === "message_start") {
        // The first word after a compaction, seconds before the reply closes.
        if (!ev.parent_tool_use_id) noteLiveContext(inner.message);
        return;
      }
      if (inner?.type === "message_delta") {
        if (state.pulse && typeof inner.usage?.output_tokens === "number") {
          state.pulse.live = inner.usage.output_tokens;
        }
        return;
      }
      if (inner?.type !== "content_block_delta") return;
      const delta = inner.delta ?? {};
      if (typeof delta.text === "string") {
        // Stream as plain text; markdown is rendered once the message closes,
        // so half-written fences never reach marked.
        if (!state.streamBubble) {
          pulsePhase("writing");
          state.streamBubble = bubble("assistant", "");
          // Plain text under `.msg`'s unicode-bidi:plaintext ignores `dir`;
          // the class is what lets the measured direction apply while the
          // bubble is still text. endStreamPaint() takes it off again.
          state.streamBubble.classList.add("streaming");
        }
        state.streamText += delta.text;
        // The paint, the direction and the stick all happen once on the next
        // frame — see queueStreamText().
        queueStreamText(state.streamBubble, log, state.streamText);
      } else if (typeof delta.thinking === "string") {
        pulsePhase("thinking");
        state.thinkingText += delta.thinking;
        // Most thoughts carry no text at all — signature only (620 of 755 in a
        // real session) — and neither the CLI nor claude.ai draws anything for
        // one. No card until there is a word.
        if (!state.thinkingBody && !state.thinkingText.trim()) return;
        if (!state.thinkingBody) {
          state.thinkingPeek = label("", "tool-target");
          // The thought is the model's own prose — usually English, sometimes
          // not. Never pathEl(): forcing LTR on prose is the spec's first trap.
          state.thinkingPeek.setAttribute("dir", "auto");
          // «✻ Thinking…» — the TUI's own glyph, not a stroke icon: this is
          // the one row whose mark the terminal actually draws with a
          // character, and the pulse beside it is already made of them.
          state.thinkingBody = card("thinking",
            [glyph(PULSE_SETTLED), label(FA.thinking, "tool-verb"),
             state.thinkingPeek]).body;
          state.thinkingBody.setAttribute("dir", "auto");
        }
        // Same accumulate-then-coalesce shape as the text branch above:
        // `textContent +=` is a full read AND a full write per delta — O(n²)
        // over the thought — and the queue already carries the detached-buffer
        // and direction rules this body needs. (The text itself accumulated
        // above, before the empty-thought check.)
        queueStreamText(state.thinkingBody, log, state.thinkingText);
        // Shut, the row used to carry nothing but the word «فکر» — the same
        // label on every one of them. Its opening clause says what THIS thought
        // is about, which is the only thing that tells two of them apart. The
        // preview shows at most 100 collapsed characters, so a bounded prefix
        // is all the regex may read — never the whole thought per delta.
        state.thinkingPeek.textContent =
          state.thinkingText.slice(0, 400).replace(/\s+/g, " ").trim().slice(0, 100);
      }
      return;
    }

    case "assistant": {
      // A synchronous subagent's steps arrive on this same stream, tagged with
      // the Task tool_use they belong to. They render INSIDE that row's card.
      withParent(ev.parent_tool_use_id
                 && state.toolCards.get(ev.parent_tool_use_id), () => {
      // The LAST call of the message is the one the turn is now waiting on. A
      // subagent's own steps are its card's business, not the line's.
      const calling = (ev.message?.content ?? []).filter((part) => part.type === "tool_use").at(-1);
      if (calling) {
        pulsePhase("tools", ev.parent_tool_use_id ? null : { name: calling.name, input: calling.input });
      }
      for (const part of ev.message?.content ?? []) {
        if (part.type === "text" && ev.message?.model === "<synthetic>"
            && USAGE_WALL.test(part.text ?? "")) {
          const wall = bubble("assistant", FA.usageWall);
          wall.classList.add("meta");
          // Another account carries on now (pcg-6ml); a replayed wall is over.
          if (!bulk) wallAccounts(wall, state.tab);
          continue;
        }
        if (part.type === "text") {
          const rendered = renderMarkdown(part.text ?? "");
          let settled;
          if (state.streamBubble) {
            // Read BEFORE the swap, like append() does: plain text becoming
            // rendered markdown (headings, code blocks, a table) can change
            // this bubble's height by hundreds of pixels, and a stick decided
            // after that measures the wrong box.
            const wasAtBottom = atBottom();
            // Before replaceChildren, always: a queued plain-text paint landing
            // after it would wipe the finished answer back to its source.
            settled = state.streamBubble;
            endStreamPaint(settled);
            settled.replaceChildren(...rendered.childNodes);
            state.streamBubble = null;
            state.streamText = "";
            if (wasAtBottom) log.scrollTop = log.scrollHeight;
          } else {
            settled = bubble("assistant");
            settled.append(...rendered.childNodes);
          }
          // Both paths converge here on purpose: a sentence opens a cycle
          // whether it streamed in or arrived whole out of a replay, and it is
          // the SOURCE markdown — never the bubble's rendered text — that a
          // repeat is compared on.
          openCycle(settled, part.text ?? "");
          if (!ev.parent_tool_use_id) markMessage(settled, ev.uuid, ev.timestamp, part.text ?? "");
        } else if (part.type === "thinking") {
          // A replayed thought (the transcript keeps its text) draws what the
          // live stream drew for it: a step in the run, only if it has words.
          // Live, the deltas already built that card; this is its close.
          const thought = String(part.thinking ?? "").trim();
          if (!state.thinkingBody && thought) {
            const peek = label(thought.replace(/\s+/g, " ").slice(0, 100), "tool-target");
            peek.setAttribute("dir", "auto");
            const { body } = card("thinking", [glyph(PULSE_SETTLED), label(FA.thinking, "tool-verb"), peek]);
            body.setAttribute("dir", "auto");
            body.textContent = thought;
          }
        } else if (part.type === "tool_use") {
          if (part.name === "TodoWrite") {
            renderTodos(part.input?.todos);
          } else if (part.name === "AskUserQuestion"
                     && Array.isArray(part.input?.questions)) {
            // Open: a question the user is being asked must not start collapsed.
            const { body } = card("tool ask", toolSummary(part.name, part.input),
                                  { open: true });
            body.append(renderQuestionBody(part.input.questions));
            state.toolCards.set(part.id, body);
          } else {
            const file = EDIT_TOOLS.has(part.name)
              ? part.input?.file_path ?? part.input?.notebook_path : null;
            if (typeof file === "string" && file) state.touched.add(file);
            // What the run's one line says about this step (activity()): the
            // file it touched by name, the lines it changed, and a shell
            // step's own description. Set before append, which is when the
            // run reads them.
            const readFile = part.name === "Read" ? part.input?.file_path : null;
            const d = file ? diffOf(part.name, part.input) ?? { added: 0, removed: 0 } : null;
            const named = file || readFile;
            const { details, body } = card("tool", toolSummary(part.name, part.input), {
              tool: part.name,
              data: {
                target: typeof named === "string" ? named.split(/[\\/]/).pop() : "",
                added: d?.added, removed: d?.removed,
                title: /^(Bash|PowerShell)$/.test(part.name) ? part.input?.description : "",
              },
            });
            // The turn's change card: this conversation's own edits,
            // not a helper's (those render inside its Agent card).
            if (typeof file === "string" && file && !ev.parent_tool_use_id) {
              state.turnEdits ??= new Map();   // any scope shape, harness ones too
              const was = state.turnEdits.get(file) ?? { added: 0, removed: 0 };
              state.turnEdits.set(file, { added: was.added + (d.added || 0),
                                          removed: was.removed + (d.removed || 0),
                                          card: details,
                                          edits: [...(was.edits ?? []),
                                                  { name: part.name, input: part.input, card: details,
                                                    added: d.added || 0, removed: d.removed || 0 }] });
            }
            body.append(renderToolDetail(part.name, part.input));
            state.toolCards.set(part.id, body);
            // The call half of a [sentence][call] pair. Read off the summary
            // AFTER the body is filled and before any tool_progress elapsed
            // counter can land on it, so two cycles of one loop compare equal.
            // The id travels too: a folded cycle's card is detached, and its
            // state.toolCards entry has to go with it.
            closeCycle(details,
                       details.querySelector(":scope > summary")?.textContent ?? "",
                       part.id);
          }
        }
      }
      });
      state.thinkingBody = null;
      state.thinkingPeek = null;
      state.thinkingText = "";
      // This message is closed, so its count is final: bank it and let the next
      // message's message_delta start from zero again. Falling back to the live
      // figure keeps the total honest on a build that sends no usage here.
      if (state.pulse) {
        state.pulse.base += ev.message?.usage?.output_tokens ?? state.pulse.live;
        state.pulse.live = 0;
        paintPulse(state.pulse);   // the banked figure now, not on the next tick
      }
      // The prompt-cache clock on the bar (bar.js noteCache): this reply's
      // usage says which cache it wrote and when the prefix goes cold. A
      // helper's reply runs on its own cache and is not this conversation's.
      if (ev.message?.usage && !ev.parent_tool_use_id) {
        const at = ev.timestamp ? Date.parse(ev.timestamp) : Date.now();
        // Not setStatus: a replay passes hundreds of replies through here, and
        // each would rebuild the whole status line for one chip.
        state.status.cache = noteCache(state.status.cache, ev.message.usage, at);
        paintCache(state.cell?.root?.querySelector(".bar-cache"), state.status.cache);
        noteLiveContext(ev.message);
      }
      return;
    }

    case "user": {
      // The CLI addresses itself through `user` messages too — an injected
      // skill body, a hook's output — and flags every one of them. Its own UI
      // never shows them, and neither does this one.
      //
      // TWO NAMES FOR ONE FLAG, and only the transcript uses `isMeta`. Read out
      // of the 2.1.223 bundle, every stream-json `user` event is built as
      // `isSynthetic: isMeta || isVisibleInTranscriptOnly || isCompactSummary`
      // and carries no isMeta key at all — so the live stream sailed straight
      // past this guard and a `/skill` invocation rendered the whole SKILL.md
      // as a user bubble the length of a document. Replay was fixed server-side
      // (read_session, bead pcg-e5q); this is the live half of the same defect.
      // `<task-notification>`, the one injected message that MUST render, sets
      // none of the three (measured across real transcripts).
      if (ev.isMeta || ev.isSynthetic) return;
      // A sidechain echo: when a turn spawns a synchronous subagent, the CLI
      // repeats the AGENT's prompt as a live `user` event carrying
      // parent_tool_use_id (+ subagent_type) — measured on 2.1.240, probe
      // recording in pcg-9dj. Rendered, it is a phantom English user bubble
      // mid-turn, and the resetTurn below would tear down the running stream.
      // Replay never sees these (read_session drops isSidechain); this is the
      // live half. The real tool_result arrives with parent_tool_use_id null.
      //
      // v2.2 narrowed this from "drop the event" to "drop everything except a
      // result we built a card for". The helper's own steps are now rendered
      // INSIDE the Task row (see withParent above), so their results are not
      // phantoms — they belong to rows that are on screen. An id this renderer
      // never registered still renders nothing, which is exactly what the
      // blanket return guaranteed before.
      const sidechain = !!ev.parent_tool_use_id;
      // Replay is always block-shaped: a transcript's bare-string prompt is
      // normalised (and envelope-filtered) by read_session before it gets
      // here — but that guarantee is replay-only. Whether a live
      // <task-notification> can ever arrive on stdout as a bare string is
      // unmeasured; if it ever does, wrap it the
      // same way server.py's _normalize_transcript_event does so the loop
      // below iterates block parts, never the string's own characters.
      const content = typeof ev.message?.content === "string"
        ? [{ type: "text", text: ev.message.content }]
        : (ev.message?.content ?? []);
      // The person's own images ride in the same message as base64 blocks
      // (replay only — live they arrive on the echo): the first bubble of the
      // message takes them as thumbnails.
      let images = sidechain ? [] : content
        .filter((p) => p.type === "image" && p.source?.type === "base64" && p.source.data)
        .map((p) => `data:${p.source.media_type || "image/png"};base64,${p.source.data}`);
      for (const part of content) {
        if (sidechain && (part.type !== "tool_result"
                          || !state.toolCards.has(part.tool_use_id))) continue;
        // Replayed history carries the user's own turns here. Live it does not
        // (we do not pass --replay-user-messages), so the composer echoes them
        // via wrapper/user_echo instead — hence both paths exist.
        if (part.type === "text") {
          // A background agent's completion report, auto-submitted by the CLI
          // as if the user had typed it. It is news about the conversation,
          // not a turn in it.
          if (TASK_NOTE.test(part.text ?? "")) {
            renderTaskNote(part.text);
            if (onFocused()) refreshAgents();
            continue;
          }
          // The CLI narrates an interrupt as a `user` turn whose text is
          // "[Request interrupted by user]" (or "...for tool use"). Rendered as
          // written it looks like the user typed an English sentence, so it is
          // the Persian «متوقف شد» instead - the one witness of a stop a
          // replayed transcript has (stopRow above).
          if (INTERRUPT_NOTE.test(part.text ?? "")) {
            stopRow();
            continue;
          }
          // The server's continuation prompt, replayed: nobody typed it.
          if (AUTO_RESUME.test(part.text ?? "")) {
            resumeRow("fired");
            continue;
          }
          if (CLI_SELF.test(part.text ?? "")) continue;
          // `!` output riding in front of this message (splitBashBlocks above).
          // Each block becomes the same card the live wrapper/shell event
          // draws, and no resetTurn goes with it — the live path does not do
          // one either, which is what makes the two views converge.
          const bash = splitBashBlocks(part.text ?? "");
          for (const shell of bash.shells) renderShell(shell);
          // Whatever was NOT a bash block is still the person's message; a
          // block that carried nothing else leaves no bubble at all.
          const said = bash.shells.length ? bash.rest : (part.text ?? "");
          if (bash.shells.length && !said) continue;
          // A user turn materializing mid-batch (the CLI injecting a queued
          // message) is a boundary INSIDE the batch: the status line survives.
          resetTurn(state.outstanding.size > 0);
          userRow(said, images, { uuid: ev.uuid, ts: ev.timestamp });
          images = [];
          continue;
        }
        if (part.type !== "tool_result") continue;
        const body = state.toolCards.get(part.tool_use_id);
        // AskUserQuestion's structured result rides on the EVENT, not the part:
        // {questions, answers}. Rendering `content` instead would show the
        // model-facing English sentence ("The user answered: …").
        const structured = ev.tool_use_result;
        if (structured && Array.isArray(structured.questions)
            && structured.answers && typeof structured.answers === "object") {
          questionsRow(body, structured.questions, structured.answers);
          continue;
        }
        // The launch ack for a background agent. Its text is the CLI talking to
        // itself — an agentId, a temp-file path, and a line telling the model
        // never to quote it — so the card says the one thing it means. Tested
        // against the extracted plain text, not the raw `content`: a real ack
        // is usually a block ARRAY (see toolResultText above), and matching
        // JSON.stringify(content) against an anchored ^-regex never fires.
        if (ASYNC_LAUNCH.test(toolResultText(part.content))) {
          intoCard(body, label(FA.agentLaunched, "meta"));
          if (onFocused()) refreshAgents();
          continue;
        }
        const text = typeof part.content === "string"
          ? part.content
          : JSON.stringify(part.content, null, 2);
        // A background command started, or a task was stopped: the panel
        // learns of both from the transcript (server.py), so ask it now
        // rather than at the end of the turn (pcg-1p3).
        if (onFocused() && BG_TASK_CHANGE.test(toolResultText(part.content))) refreshAgents();
        // Tool output is often Persian (a file the model just read back, an
        // error message in Persian). The box stays LTR; the lines decide for
        // themselves — spec rule 8.
        const out = block("tool-output", "");
        out.append(linesAuto(text));
        if (part.is_error) out.style.color = "var(--danger)";
        // The `⎿` branch on the row above it, so a shut card still says how
        // much came back and which key opens it.
        markResult(body, text, part.is_error);
        // intoCard(), exactly like the two branches above — see its own note
        // for why the orphan case may not simply `log.append()`. An earlier
        // fallback here was `bubble("assistant").parentElement`, a way of
        // writing `log` that leaves an empty .msg.assistant in the transcript
        // first (bubble() APPENDS) and then hangs the output off its parent.
        intoCard(body, out);
      }
      // Images sent with no words: the echo draws an empty bubble under its
      // thumbnails, so the replay does too.
      if (images.length) {
        resetTurn(state.outstanding.size > 0);
        userRow("", images, { uuid: ev.uuid, ts: ev.timestamp });
      }
      return;
    }

    case "result": {
      // No context estimate here on purpose. The per-model usage
      // map this event carries is cumulative across the WHOLE session (main
      // loop, subagents, sidechains, compaction) and keyed in insertion
      // order, not by which model is actually running the turn — picking an
      // arbitrary entry's window as the denominator against a numerator
      // summed over every model read 100%+ on a session that ever touched a
      // smaller-window model. The only honest number is what get_context_usage
      // reports, published later via wrapper/usage (control-protocol.md
      // §9–§10) — setStatus merges patches, so the meter just keeps its last
      // real value between turns instead of being repainted with a wrong one.
      setStatus({
        cost: ev.total_cost_usd ?? 0,
      });
      // A user-pressed stop lands here as error_during_execution /
      // aborted_streaming (B-9.10). That is not a failure — do not alarm.
      // The usage wall's own row already said it, in Persian (USAGE_WALL).
      const wall = ev.api_error_status === 429;
      if (isStop(ev)) {
        stopRow();
      } else if (ev.is_error && !wall) {
        bubble("error", ev.result ?? String(ev.subtype ?? "error"));
        // Too old a CLI for the model: the button that updates it. Live only
        // -- a replayed one was answered (or not) when it happened.
        const tooOld = !ev.replayed && cliUpdateRow(ev.result);
        if (tooOld) append(tooOld);
        // The hard limit. The CLI's own wording for it, in English, in a turn
        // that produced nothing: "Context exceeds the N-token limit by M tokens
        // — run /compact or /clear to continue." No percentage arrives with it,
        // so the meter-driven warning above cannot catch this case.
        if (CONTEXT_EXHAUSTED.test(String(ev.result ?? ""))) {
          toChrome("contextFull", true);
        }
      }
      // A result is a TURN boundary, and a turn is not the batch: a mid-turn
      // send is folded into the running turn and never gets a result of its
      // own, so N sends can end in one of these. Only the ledger below knows
      // when the batch is over (case "command_lifecycle").
      // Per RESULT, not per settle: a batch can produce several and the pulse
      // spans all of them, exactly as `base` accumulates their tokens.
      if (state.pulse && typeof ev.duration_ms === "number") {
        state.pulse.cliMs += ev.duration_ms;
      }
      state.recapWorthy = !ev.is_error
        && !isStop(ev);
      // Same predicate, kept for the tab's status dot: a stop is not a failure,
      // and a turn that succeeded clears whatever the last one left behind.
      state.error = !!ev.is_error && !isStop(ev) && !wall;
      // A stop ends the batch whatever the ledger says — nothing else reaches
      // this window instantly on a stop, and without this every press of it
      // would leave the line breathing until the wrapper's five-second
      // idle_sync. But NOT the whole ledger: the interrupt receipt deliberately
      // keeps `still_queued[]` (server.py _settle_interrupt), and a blanket
      // clear here settled the window while a message it had sent was still on
      // its way to an answer — this rework's own defect, recreated client-side.
      //
      // The strip's keys ARE the ones the CLI may still be holding. Anything
      // not in it was running or already promoted, and this result is its
      // settle; a row still in the strip keeps its entry until its own
      // lifecycle event arrives — the synthetic `cancelled` the receipt
      // publishes (which hands its text back), or the `started` of one the CLI
      // kept, which promotes it with the pulse still alive.
      if (isStop(ev)) {
        for (const uuid of state.outstanding) {
          if (!state.queued.has(uuid)) state.outstanding.delete(uuid);
        }
      }
      if (state.outstanding.size) {
        // Commands still to report: the status line and the stop button both
        // stay, exactly as the CLI keeps its one spinner over the whole queue.
        resetTurn(true);
      } else {
        // Nothing outstanding — either every terminal state already arrived
        // (a folded command reports BEFORE the result) or this send carried no
        // uuid at all, which is the pre-2.1.241 contract: one result, one turn.
        endBatch(true, !ev.replayed);
      }
      if (onFocused()) {
        refreshProjects();   // the turn changed this session's preview/mtime
        // The turn is over but the helpers it dispatched are not: this is where
        // «در انتظار N عامل پس‌زمینه…» appears. Debounced, so a replayed
        // transcript's hundred result events cost one request.
        refreshAgents();
      }
      return;
    }

    case "command_lifecycle": {
      // The CLI's own ledger for the messages WE sent, and the only thing that
      // can say a queued batch is over: one of the four terminal states below
      // arrives for every uuid it was given. `queued` says nothing this window
      // can act on — the strip is built from the echo, not from it, because the
      // echo is the only event carrying the text.
      // `started` is the moment a queued message stops waiting, which is when
      // it earns its place in the transcript.
      if (ev.state === "started") {
        promoteQueued(ev.command_uuid);
        return;
      }
      if (!TERMINAL_COMMAND.has(ev.state)) return;
      // Two terminal states, two different facts about a row still waiting in
      // the strip. `completed` means it ran and we simply never saw its
      // `started` (a CLI with no lifecycle channel closes one arbitrary entry
      // per result), so it belongs in the transcript; the other three mean it
      // never will, so its text goes back to the composer. Both are no-ops for
      // a uuid that is not in the strip, which is every ordinary turn.
      if (ev.state === "completed") promoteQueued(ev.command_uuid);
      else dropQueued(ev.command_uuid, !ev.replayed);
      // The CLI mints uuids of its own too (a cron trigger, a teammate's
      // prompt, a deferred turn resuming) and reports them on this same
      // channel. Those are not this window's turns. delete() answers both
      // questions at once: false means we never sent it.
      if (!state.outstanding.delete(ev.command_uuid)) return;
      if (state.outstanding.size === 0) endBatch(true, !ev.replayed);
      return;
    }

    case "rate_limit_event":
      return;   // statusline-only; nothing user-facing yet

    case "tool_progress": {
      // A heartbeat the CLI sends while a tool runs long. As an unknown type it
      // fell through to renderRaw, so a slow Bash buried the transcript under
      // grey «رویداد ناشناخته» panels — one every 90 s, saying nothing.
      // The one useful field is the elapsed time, and it belongs on the card of
      // the tool actually running: the heartbeat's own id is synthetic
      // (`…-heartbeat-2`), so look up parent_tool_use_id.
      const seconds = ev.elapsed_time_seconds;
      const body = state.toolCards.get(ev.parent_tool_use_id ?? ev.tool_use_id);
      const summary = body?.parentElement?.querySelector("summary");
      if (!summary || typeof seconds !== "number") return;
      let el = summary.querySelector(".tool-elapsed");
      if (!el) {
        el = label("", "tool-elapsed");
        summary.append(el);
      }
      el.textContent = seconds < 60
        ? FA.elapsedSeconds.replace("{n}", Math.round(seconds))
        : FA.elapsedMinutes.replace("{n}", Math.round(seconds / 60));
      return;
    }

    case "wrapper":
      if (ev.subtype === "user_echo") {
        // Derive busy from the stream, not from our own submit handler: a turn
        // can also start from another window on the same server.
        toChrome("busy", true);
        toChrome("suggestion", "");
        // A send while a turn runs is QUEUED by the CLI, which keeps its one
        // spinner running over the whole queue — so the pulse it started keeps
        // its verb, its clock and its token count instead of restarting. The
        // live pulse is the whole condition: it is the status line this send
        // would be joining, and a batch whose pulse died has to start a fresh
        // one rather than run on with none.
        const queued = !!state.pulse;
        // ...and it is not DELIVERED either: it waits in the CLI's command
        // queue, where it may be folded, merged or dropped. So it waits in the
        // strip above the composer rather than in the transcript, until the CLI
        // says it started (see the queue section above). The uuid is what makes
        // that possible — a frame sent without one gets no lifecycle events at
        // all, so nothing could ever promote its row.
        const toQueue = !!ev.uuid && state.outstanding.size > 0;
        // The server's command_uuid for this message (server.py send_blocks).
        // The CLI reports it finished on `command_lifecycle`, and that — not
        // the next `result` — is what ends the batch.
        if (ev.uuid) state.outstanding.add(ev.uuid);
        // A new send retires the last turn's failure: the dot goes back to
        // «در حال کار» rather than staying red over a conversation that is
        // demonstrably working again.
        state.error = false;
        if (toQueue) {
          queueSend(ev.uuid, ev.text ?? "", ev.image_urls?.length ? ev.image_urls : ev.images ?? 0,
                    ev.timestamp);
        } else {
          resetTurn(queued);
          userRow(ev.text, ev.image_urls?.length ? ev.image_urls : ev.images,
                  { uuid: ev.uuid, ts: ev.timestamp });
        }
        // After the bubble, so the line reads as an answer to what was just
        // asked. resetTurn() above has already cleared any stale one. A batch
        // whose pulse died still gets a fresh one, queued row or not: the stop
        // button is showing and something has to say what it stops.
        if (!queued) startPulse(ev.text ?? "");
      } else if (ev.subtype === "shell") {
        renderShell(ev);
        // Its output went to the model as a turn: user_echo's bookkeeping,
        // with the shell row standing in for the bubble.
        if (ev.uuid) {
          toChrome("busy", true);
          state.outstanding.add(ev.uuid);
          state.error = false;
          if (!state.pulse) {
            resetTurn();
            startPulse("");
          }
        }
      } else if (ev.subtype === "auto_resume") {
        resumeRow(ev.state, ev.at, ev.account);
        if (ev.state === "fired") {
          // user_echo's bookkeeping for a message nobody typed: the turn is
          // working, its stop button stops it, and no bubble is drawn.
          toChrome("busy", true);
          if (ev.uuid) state.outstanding.add(ev.uuid);
          state.error = false;
          if (!state.pulse) {
            resetTurn();
            startPulse("");
          }
        }
      } else if (ev.subtype === "stderr") {
        bubble("error", ev.line);
      } else if (ev.subtype === "permission_request") {
        pulsePhase("waiting");
        // Not gated on the column: perm.js routes it to the dialog of the
        // column showing ev.tab, or holds it until one does - never into
        // another conversation's column (user, 2026-11-02).
        showPermission(ev);
        if (!ev.replayed) flashTaskbar();
      } else if (ev.subtype === "permission_resolved") {
        pulsePhase("tools");
        dismissPermission(ev.request_id);
        const card = state.toolCards.get(ev.tool_use_id);
        // A question was answered, not "allowed" — same event, different act.
        // So is an accepted plan: nothing was run, a plan was kept, which is
        // why the TUI writes «Plan saved!» there.
        const note = label(
          ev.tool_name === "AskUserQuestion" ? FA.askAnswered
            : ev.decision !== "allow" ? FA.permDenied
              : ev.tool_name === "ExitPlanMode" ? FA.planSaved : FA.permAllowed,
          "meta");
        // `cancelled`: the CLI withdrew the request (its turn was stopped).
        // Nobody refused anything, and «متوقف شد» already says what happened.
        if (card && ev.decision !== "cancelled") card.append(note);
        // Approved by the wrapper rather than by the user — either the
        // «خودکار» posture or an earlier «دوباره نپرس». The count, and the
        // list behind it, are the audit trail that keeps both honest.
        if (ev.auto) {
          // The one thing here that accumulates rather than overwrites: the
          // audit list is the whole defence of «خودکار», so a background tab
          // keeps every entry instead of the last one.
          if (state.cell) {
            state.cell.controls.noteAutoAction(ev.tool_name, ev.why, ev.target, ev.at);
            state.cell.controls.setAutoCount(ev.auto_count);
          } else {
            (state.chrome.autoActions ??= []).push({ tool: ev.tool_name, why: ev.why,
                                                      target: ev.target, at: ev.at });
            state.chrome.autoCount = ev.auto_count;
          }
        }
      } else if (ev.subtype === "init_info") {
        // Everything the CLI can do, answered at spawn and free
        // Richer than system/init.
        toChrome("initInfo", ev.info);
        // The spawn value for the style, so the status line is not blank until
        // the user changes something (§3.4: it replaces a chip that was
        // painted from this same reply).
        if (ev.info?.output_style) setStatus({ style: ev.info.output_style });
        if (Array.isArray(ev.info?.commands)) {
          toChrome("slash", ev.info.commands);
        }
        // ponytail: the subagent label map is module-global, so a background
        // tab's set waits its turn too — its Task rows fall back to the raw
        // agent name until the user looks at them. A per-tab map would be a
        // second registry for a tooltip.
        toChrome("agents", ev.info?.agents);
      } else if (ev.subtype === "output_style") {
        // Published after a change only; the spawn value rode in on init_info.
        toChrome("outputStyle", ev.style);
        if (ev.style) setStatus({ style: ev.style });
      } else if (ev.subtype === "posture") {
        toChrome("posture", { name: ev.posture, autoCount: ev.auto_count });
        // The `⏵⏵` row. Recorded for every tab, painted only for the visible
        // one — the pill it replaces had exactly this rule.
        if (ev.posture) setStatus({ posture: ev.posture });
      } else if (ev.subtype === "model") {
        // The settings' model, resolved by the server at spawn: what the first
        // turn will run on, before any system/init exists to say so.
        toChrome("model", ev.model);
      } else if (ev.subtype === "effort") {
        // Read back out of get_settings, never taken from an ack.
        toChrome("effort", ev.effort);
        // Whether «اولترا» (ultracode) can be offered for this model at all.
        if (typeof ev.ultracode_available === "boolean") {
          toChrome("ultracode", ev.ultracode_available);
        }
        if (ev.effort) setStatus({ effort: ev.effort });
      } else if (ev.subtype === "usage") {
        // Measured by the CLI itself (get_context_usage / get_usage) — the
        // only source of `context`; the `result` case publishes no estimate.
        // Only the keys that actually arrived: a missing one must not erase a
        // good value.
        const patch = {};
        for (const key of ["context", "cost", "quota"]) {
          if (typeof ev[key] === "number") patch[key] = ev[key];
        }
        // The composer bar's panel. `limits` may be null:
        // a login with no plan limits, which the panel says out loud.
        if ("limits" in ev) patch.limits = ev.limits;
        if (ev.context_detail && typeof ev.context_detail === "object") {
          patch.contextDetail = ev.context_detail;
        }
        setStatus(patch);
      } else if (ev.subtype === "statusline") {
        setStatus({ custom: ev.segments || (ev.text ? [{ text: ev.text }] : null) });
      } else if (ev.subtype === "resumed") {
        // A resumed session knows who it is before the CLI says a word: the id
        // and the folder come from the process we just spawned, not from state
        // the reset above deliberately cleared. The model is NOT here — only
        // system/init knows which one this session runs on.
        setStatus({ sessionId: ev.session_id, cwd: ev.cwd });
        // A fresh process: any queued message died with the old one, and a
        // deliberate restart suppresses the stale reader's cli_exited (the
        // generation guard), so the ledger is emptied here too. Nothing is
        // handed back HERE — the server publishes a synthetic `discarded` per
        // open uuid before it spawns (server.py start()), and that event is the
        // give-back, keyed so a replay cannot repeat it.
        state.outstanding.clear();
        clearQueued();
        // A settle that is a session swap, not a finished turn: whatever the
        // last result thought about a recap died with the old process.
        state.recapWorthy = false;
        state.error = false;   // ...and so did its failure
        // agentsUrl() sends the session id only when it is truthy, so the
        // refresh at reset time was always a 400 — this is the first moment a
        // resumed session's helpers can be listed.
        if (onFocused()) refreshAgents();
      } else if (ev.subtype === "reset") {
        // Clearing is STRUCTURAL now — each tab owns its own node, and a new
        // chat is a new tab, so the server has no production publisher for
        // this any more (T4a). The path stays because the event is still part
        // of the protocol and the spec harness drives it: scoped to the tab it
        // names, it clears that conversation and nothing else.
        closeDiff(log);   // a sibling of the log: replaceChildren misses it
        log.replaceChildren();
        state.turnEdits = new Map();   // no card for a conversation that is gone
        resetTurn();
        resetStatus();
        state.outstanding.clear();
        clearQueued();
        state.recapWorthy = false;
        state.error = false;
        state.toolCards.clear();
        if (state.cell) {
          state.cell.controls.resetControls();
          state.cell.composer.setBusy(false);  // a reset means no turn is running
          if (onFocused()) {
            resetAgents();  // list, strip, both poll timers and any open drawer
            refreshProjects();
          }
        } else {
          // Everything parked for this tab described the session it just
          // dropped. `reset` tells app.js to restore the chips to their
          // defaults rather than to what it snapshotted.
          state.chrome = { reset: true };
        }
      } else if (ev.subtype === "recap") {
        // The CLI's own «※ recap: …», asked for by the window (POST /api/recap)
        // once the turn is over and the person is not watching. It is a
        // sentence, not chrome: it belongs in the transcript, after the closing
        // line of the turn it summarises, and it stays there.
        const el = document.createElement("div");
        el.className = "recap";
        const glyph = label("※", "recap-glyph");
        glyph.setAttribute("aria-hidden", "true");
        const body = label("", "recap-body");
        body.append(...renderMarkdown(ev.text ?? "").childNodes);
        el.append(glyph, body);
        append(el);
      } else if (ev.subtype === "idle_sync") {
        // The wrapper says this conversation has nothing in flight. It keeps
        // the same ledger this window does (server.py _outstanding) and is the
        // only side that can see a command which will never report — a turn
        // that failed by throwing, an interrupt the CLI answered with silence,
        // a reader thread that died mid-batch. Without it the ledger below
        // never empties and the window works forever.
        //
        // Silent and idempotent: a window that already settled hits nothing
        // but no-ops. Nothing is printed — an aborted `result` arriving late
        // still writes its own «متوقف شد».
        state.outstanding.clear();
        // The strip empties AND hands its text back. A row still sitting in the
        // strip has emitted no lifecycle event at all — anything the CLI
        // actually reached was promoted out of it by its own `started` long
        // before five seconds of total silence could elapse — so nothing here
        // can have run, and on the no-receipt stop path (an older CLI, a
        // receipt that never came) this is the only thing standing between the
        // user and typed text that is nowhere.
        clearQueued(!ev.replayed);
        // A BACKSTOP settle: no recap. idle_sync is a guess from silence, and a
        // /recap bought on a wrong one is swallowed over a turn that is still
        // running — see endBatch().
        endBatch(false);
      } else if (ev.subtype === "cli_exited") {
        bubble("error", FA.cliExited);
        // Every queued message died with the process. The wrapper says so one
        // uuid at a time (a synthetic `discarded` per open entry) immediately
        // BEFORE this event, so a turn that was running is usually already
        // settled by the time this line runs — what is left here is the case
        // with nothing outstanding but a pulse still breathing, and that one
        // is CLEARED rather than settled: nothing finished, and the error
        // bubble above says why.
        state.outstanding.clear();
        // The process is gone, so anything still waiting in the queue provably
        // never ran: those texts go back to the composer rather than dying with
        // it. (For a conversation the user is not looking at they wait in the
        // scope until it is on screen — there is only one box.)
        clearQueued(!ev.replayed);
        state.recapWorthy = false;
        // The process is gone: that IS the failure the dot has to show, and
        // only a fresh send (or a resume) can clear it.
        state.error = true;
        clearPulse();
        toChrome("busy", false);
      }
      return;

    // The CLI's guess at the next message, after the turn it follows
    // (server.py _fetch_init_info asks for it). The prompt's, never a row.
    case "prompt_suggestion":
      toChrome("suggestion", String(ev.suggestion ?? ""));
      return;

    case "raw":
      bubble("error", ev.line);
      return;

    default:
      // The stream format grows across CLI versions. Never crash on a type we
      // do not know — show it and move on.
      if (!HANDLED.has(ev.type)) renderRaw(ev);
  }
}

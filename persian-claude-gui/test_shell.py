r"""Shell gate (v2.5): the status line under the prompt, and the commands the
window answers itself.

V2-PLAN.md §6 gives v2.5 §3.4 (the status line) and §3.5 (the window-local
commands), and §7 asks for every phase's acceptance to be machine-checked
without a real `claude` process. None of the four gates that already exist can
see any of it: `run_spec_test.py` asserts BiDi rules on message content,
`test_layout.py` measures boxes, `test_column.py` reads the transcript column
and `test_keys.py` presses keys at the composer. So this one drives the
shipping `index.html` headlessly — same Edge, same probe-page trick — and asks
what v2.5 is answerable for:

  - the status line carries only news (quota nearly spent, files changed) and
    is empty otherwise: the composer bar names the mode and model, and the
    machine's own statusLine output is no longer painted (2026-09-29);
  - the posture row follows the WRAPPER's posture rather than the CLI's raw
    `permissionMode`, because «محتاط» and «خودکار» are both `default` down the
    pipe and only the wrapper knows which one the user picked;
  - a turn that settles while the window is hidden asks the server for one
    taskbar flash, naming the window by its title, and so does a permission
    request; a REPLAYED settle or request asks for none — a refresh must not
    announce history;
  - every window-local command of §3.5 is answered here, at the right route,
    with the right body: /copy /export /status /resume /cd /add-dir /branch
    /btw /bash /config /hooks /keybindings /memory /tasks;
  - /btw says it costs a turn before it sends (measured, §5.4) and renders its
    answer as a side row rather than as a turn in the conversation;
  - /help opens the window's own command list (v2.6 wrote it; test_strings.py
    gates its contents against the command tables) and sends nothing;
  - and the one that is still NOT built — /theme (V2-PLAN §8.12, taste) —
    falls through to the CLI as text, along with any verb carrying an argument
    the window does not own.

Free: no CLI turn, no login. Every route is stubbed inside the page; the probe
page is deleted again on the way out.

    C:\Python314\python.exe persian-claude-gui\test_shell.py
"""

from __future__ import annotations

import os
import sys
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

# The Edge lookup, the SSE hold and the PROBE/ENDPROBE read are the same job
# test_layout.py already does; a second copy would drift from it.
from test_layout import boot_server, find_edge, hold_sse, measure  # noqa: E402

from server import EDITIONS  # noqa: E402

# The edition decides which UI folder this gate reads. PCG_UI picks it;
# the table itself lives in server.py and is never duplicated.
EDITION = os.environ.get("PCG_UI", "terminal")
STATIC = HERE / EDITIONS[EDITION][0]
PROBE = STATIC / "_shell_probe.html"

PROBE_JS = r"""
<pre id="probe-out" hidden></pre>
<script type="module">
/* The tab registry and the synchronous half of a switch. Importing the ENTRY
   module is safe from here and only from here (see the load-order note in
   app.js): this block runs after every module has evaluated, and the page is
   `data-render-only`, so nothing has opened a stream of its own. */
import { routeEvent, applySwitch, applyTabs } from "/static/js/app.js";
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const FA = window.STRINGS;
const log = document.querySelector(".log");
const input = document.querySelector(".input");
const composer = document.querySelector(".composer");
const statusline = document.querySelector(".statusline");
const picker = document.querySelector(".picker");
const sidebar = document.getElementById("projects");

/* --- every route the window can reach, answered here ----------------------- */
const calls = [];
const json = (o) => new Response(JSON.stringify(o), { status: 200,
  headers: { "Content-Type": "application/json" } });
const SESSIONS = [
  { session_id: "aaaaaaaa-1111-2222-3333-444444444444", title: "goftegoo yek",
    preview: "yek", modified: Date.now() / 1000 },
  { session_id: "bbbbbbbb-1111-2222-3333-444444444444", title: "goftegoo do",
    preview: "do", modified: Date.now() / 1000 },
];
const PROJECTS = {
  current_cwd: "C:/kar/proje",
  current_session: SESSIONS[0].session_id,
  projects: [{ path: "C:/kar/proje", name: "", archived: false, pinned: false,
               sessions: SESSIONS }],
};
/* A1: the attach route is the one stub with a settable status — a 400 there is
   not an edge case, it is the ONLY way a refused attachment can ever be seen
   (the CLI's own side of an `@path` read fails silently). */
let attachStatus = 200;
let messageStatus = 200;      // §D10: a send the server refuses
// Kept for ONE use: a real round trip to the server is the only wait that
// takes real time under --virtual-time-budget (see drop() below).
const realFetch = window.fetch.bind(window);
window.fetch = async (url, init) => {
  const u = String(url);
  calls.push({ url: u, body: init?.body ? JSON.parse(init.body) : null });
  if (u.startsWith("/api/message") && messageStatus !== 200) {
    await new Promise((r) => setTimeout(r, 60));   // time to type in between
    return new Response("no", { status: messageStatus });
  }
  if (u.startsWith("/api/attach/paste"))
    return attachStatus === 200
      ? json({ path: "C:/Users/ali reza/AppData/Local/Temp/paste-ab12cd34-note.txt" })
      : new Response("no", { status: attachStatus });
  if (u.startsWith("/api/projects")) return json(PROJECTS);
  if (u.startsWith("/api/agents")) return json({ agents: [] });
  if (u.startsWith("/api/open-file")) return json({ ok: true, path: "C:/khane/.claude/settings.json" });
  if (u.startsWith("/api/export")) return json({ ok: true, path: "C:/khane/goftegoo.txt" });
  if (u.startsWith("/api/session/fork")) return json({ ok: true, tab: "tab-2" });
  if (u.startsWith("/api/session/rewind"))
    return json({ ok: true, steps: 2, cut: "rw-uuid-1", text: "payame aval", attachments: [] });
  if (u.startsWith("/api/session?"))
    return json({ start: 0, events: [{ type: "user", uuid: "rw-uuid-0",
      message: { content: [{ type: "text", text: "payame sefr" }] } }] });
  if (u.startsWith("/api/project/open")) return json({ cwd: "C:/kar/digar", tab: "tab-3" });
  if (u.startsWith("/api/project/pick")) return json({ path: "C:/kar/entekhab" });
  if (u.startsWith("/api/add-dir"))
    return json({ ok: true, path: "C:/kar/sevvom va chaharom", dirs: ["C:/kar/sevvom va chaharom"] });
  if (u.startsWith("/api/control"))
    return json({ ok: true, response: { response: "PASOKHE JANEBI", synthetic: true } });
  return json({ ok: true });
};
const bodyOf = (path) => [...calls].reverse().find((c) => c.url.startsWith(path))?.body ?? null;
const called = (path) => calls.some((c) => c.url.startsWith(path));
const since = (path, mark) => calls.slice(mark).some((c) => c.url.startsWith(path));

/* The clipboard needs a user gesture and a focused document, neither of which
   a headless probe has -- so what is measured is what /copy HANDS it. */
const copied = [];
Object.defineProperty(navigator, "clipboard", {
  configurable: true,
  value: { writeText: (text) => { copied.push(text); return Promise.resolve(); } },
});

/* A hidden window. The turn-end signal is a taskbar flash the SERVER does
   (render.js flashTaskbar), so what is measured is the POST that asks for it. */
Object.defineProperty(document, "hidden", { configurable: true, get: () => true });
const flashes = (mark) => calls.slice(mark).filter((c) => c.url.startsWith("/api/attention"));

const send = async (text, wait = 90) => {
  input.value = text;
  composer.requestSubmit();
  await sleep(wait);
};
const keyAt = (el, k) => el.dispatchEvent(new KeyboardEvent("keydown",
  { key: k, bubbles: true, cancelable: true }));
const metaSaid = (text) => [...log.querySelectorAll(".msg")]
  .some((el) => text && el.textContent.includes(text));

(async () => {
 try {
  const out = {};

  /* --- §3.4 the status line ---------------------------------------------- */
  window.renderEvent({ type: "system", subtype: "init",
    model: "claude-opus-5", cwd: "C:/kar/proje", permissionMode: "acceptEdits",
    session_id: SESSIONS[0].session_id, output_style: "Explanatory",
    slash_commands: ["compact"] });
  window.renderEvent({ type: "wrapper", subtype: "effort", effort: "high" });
  window.renderEvent({ type: "wrapper", subtype: "statusline",
    segments: [{ text: "KHATE KHODAM" }] });
  await sleep(80);

  out.slOrder = [...statusline.children].map((el) => el.className);
  out.slCustom = statusline.querySelector(".sl-custom")?.textContent ?? "";
  out.slText = statusline.textContent;
  // Its [BADGES] are the one part that is drawn: a mode, not a meter.
  window.renderEvent({ type: "wrapper", subtype: "statusline", segments: [
    { text: "~/kar " }, { text: "[PONYTAIL]" }, { text: " Opus 5.5 " },
    { text: "[████░░░░] 36k/1m" }, { text: " [CAVEMAN:lite]" }] });
  await sleep(40);
  const badges = [...statusline.querySelectorAll(".sl-badge")];
  out.badges = badges.map((b) => b.textContent).join("|");
  out.badgeDir = badges[0] ? getComputedStyle(badges[0]).direction : "none";
  out.badgeRest = statusline.textContent;
  window.renderEvent({ type: "wrapper", subtype: "statusline",
    segments: [{ text: "KHATE KHODAM" }] });
  await sleep(40);
  out.slPostureRows = statusline.querySelectorAll(".sl-posture").length;
  out.chipAfterInit = document.querySelector(".posture-chip-name")?.textContent ?? "";
  out.faAcceptEdits = FA.postureAcceptEdits;
  out.faAsk = FA.postureAsk;
  out.faSentence = FA.slPostureAcceptEdits;
  out.faEffortLabel = FA.slEffort;
  out.faStyleLabel = FA.slStyle;

  // The wrapper's own posture WINS over the CLI's raw mode: `ask` and
  // `autoApprove` are both `default` down the pipe (server.py POSTURES).
  window.renderEvent({ type: "wrapper", subtype: "posture", posture: "ask", auto_count: 0 });
  await sleep(60);
  out.chipAfterWrapper = document.querySelector(".posture-chip-name")?.textContent ?? "";

  /* --- the turn-end taskbar flash ----------------------------------------- */
  const flashMark = calls.length;
  window.renderEvent({ type: "assistant", message: { content: [
    { type: "text", text: "\u067e\u0627\u0633\u062e \u0622\u0645\u0627\u062f\u0647 \u0627\u0633\u062a." }] } });
  window.renderEvent({ type: "result", subtype: "success", total_cost_usd: 0.0102 });
  await sleep(80);
  out.notifiedLive = flashes(flashMark).length;
  window.renderEvent({ type: "result", subtype: "success", total_cost_usd: 0.02,
                       replayed: true });
  await sleep(80);
  out.notifiedAfterReplay = flashes(flashMark).length;
  out.notifyTitle = flashes(flashMark)[0]?.body?.title ?? "";
  out.faNotify = document.title;

  // A permission request is a turn blocked on the person: it flashes too,
  // and a replayed one (the backlog after a reload) does not.
  const askMark = calls.length;
  const ask = (id, replayed) => {
    window.renderEvent({ type: "wrapper", subtype: "permission_request", request_id: id,
      tool_name: "Write", tool_input: { file_path: "C:/kar/a.txt", content: "x" },
      tool_use_id: "tu-" + id, suggestions: [], ...(replayed ? { replayed: true } : {}) });
    window.renderEvent({ type: "wrapper", subtype: "permission_resolved", request_id: id,
      tool_use_id: "tu-" + id, decision: "deny", ...(replayed ? { replayed: true } : {}) });
  };
  ask("perm-live", false);
  await sleep(60);
  out.askFlashLive = flashes(askMark).length;
  ask("perm-old", true);
  await sleep(60);
  out.askFlashReplayed = flashes(askMark).length;

  /* --- §3.5 /copy and /export --------------------------------------------- */
  await send("/copy");
  out.copied = copied[0] ?? "";
  out.copyNote = metaSaid(FA.cmdCopied) || metaSaid(FA.cmdCopyFailed);

  await send("/export");
  out.exportText = bodyOf("/api/export")?.text ?? "";
  out.exportNote = metaSaid("goftegoo.txt");

  /* --- /status ------------------------------------------------------------- */
  await send("/status");
  out.statusOpen = !!picker?.open;
  out.statusTitle = document.querySelector(".picker-title")?.textContent ?? "";
  out.statusBody = document.querySelector(".picker-body")?.textContent ?? "";
  out.faStatusTitle = FA.statusTitle;
  out.faVersion = FA.statusVersion;
  keyAt(picker.querySelector(".opts"), "Escape");
  await sleep(40);
  out.statusClosed = !picker.open;

  /* --- /resume: the keyboard in the sidebar ------------------------------- */
  await sleep(450);            // the sidebar's own debounce, then the stub
  out.sidebarRows = sidebar.querySelectorAll(".sess").length;
  await send("/resume");
  const first = document.activeElement;
  out.resumeFocused = !!first?.classList?.contains("sess");
  out.resumeStartsOnCurrent =
    first?.closest("li")?.dataset.session === SESSIONS[0].session_id;
  out.resumeRoving = [...sidebar.querySelectorAll(".sess")]
    .filter((el) => el.tabIndex === 0).length;
  keyAt(first, "ArrowDown");
  await sleep(40);
  out.resumeMoved =
    document.activeElement?.closest("li")?.dataset.session === SESSIONS[1].session_id;
  keyAt(document.activeElement, "Escape");
  await sleep(40);
  out.resumeEscHome = document.activeElement === input;
  out.resumeHint = metaSaid(FA.cmdResumeHint);

  /* --- /cd, /add-dir, /branch --------------------------------------------- */
  await send("/cd C:/kar/digar");
  out.cdPath = bodyOf("/api/project/open")?.path ?? "";
  let mark = calls.length;
  await send("/add-dir C:/kar/sevvom va chaharom");
  out.addDirPath = bodyOf("/api/add-dir")?.path ?? "";
  out.addDirNoTab = !since("/api/project/open", mark);
  out.addDirSaid = metaSaid(FA.addDirDone);

  await send("/branch");
  out.branched = called("/api/session/fork");
  out.branchNote = metaSaid(FA.cmdBranchDone);

  /* --- /btw: a side question, and it costs a turn ------------------------- */
  mark = calls.length;
  await send("/btw \u0627\u06cc\u0646 \u0641\u0627\u06cc\u0644 \u0686\u06cc\u0633\u062a\u061f", 140);
  const control = bodyOf("/api/control");
  out.btwSubtype = control?.subtype ?? "";
  out.btwQuestion = control?.params?.question ?? "";
  out.btwCostSaid = metaSaid(FA.cmdBtwCost);
  const sides = [...log.querySelectorAll(".msg.side")];
  out.sideRows = sides.length;
  out.sideMarks = sides.map((el) => el.querySelector(".side-mark")?.textContent ?? "");
  out.sideAnswer = sides[sides.length - 1]?.textContent ?? "";
  // A side answer is not a turn: it must not carry the transcript's own ⏺.
  out.sideNoTurnMark = sides.every(
    (el) => getComputedStyle(el, "::before").content === "none");
  // ...and it never reached the CLI as a message.
  out.btwNotSent = !since("/api/message", mark);

  /* --- /bash, and the four files ------------------------------------------ */
  mark = calls.length;
  await send("/bash dir");
  out.bashCommand = bodyOf("/api/shell")?.command ?? "";
  out.bashNotSent = !since("/api/message", mark);

  await send("/config");
  out.configWhat = bodyOf("/api/open-file")?.what ?? "";
  await send("/hooks");
  out.hooksWhat = bodyOf("/api/open-file")?.what ?? "";
  await send("/keybindings");
  out.keysWhat = bodyOf("/api/open-file")?.what ?? "";
  out.openedNote = metaSaid("settings.json");

  await send("/memory");
  out.memoryOpen = !!picker?.open;
  out.memoryRows = picker.querySelectorAll(".opt").length;
  out.memoryBody = document.querySelector(".picker-body")?.textContent ?? "";
  out.faMemoryTitle = FA.memoryTitle;
  out.faMemoryUser = FA.memoryUser;
  out.memoryTitle = document.querySelector(".picker-title")?.textContent ?? "";
  keyAt(picker.querySelector(".opts"), "Escape");
  await sleep(40);

  /* --- /tasks -------------------------------------------------------------- */
  await send("/tasks");
  out.tasksNote = metaSaid(FA.cmdTasksEmpty);

  /* --- /help, whose text v2.6 owns ----------------------------------------- */
  mark = calls.length;
  await send("/help");
  out.helpOpen = !!picker?.open;
  out.helpTitle = document.querySelector(".picker-title")?.textContent ?? "";
  out.faHelpTitle = FA.helpTitle;
  out.helpRows = [...picker.querySelectorAll(".opt-title")].map((el) => el.textContent);
  out.helpNotSent = !since("/api/message", mark);
  keyAt(picker.querySelector(".opts"), "Escape");
  await sleep(40);

  /* --- what still goes to the CLI ------------------------------------------ */
  for (const [name, text] of [["theme", "/theme"],
                              ["modelArg", "/model sonnet"], ["unknown", "/naparsi"]]) {
    mark = calls.length;
    await send(text);
    out["sent_" + name] = calls.slice(mark)
      .some((c) => c.url.startsWith("/api/message") && c.body?.text === text);
  }

  /* --- A1: dropping a NON-image file on the prompt -------------------------
     The terminal prompt has no paperclip (TP1 took it off to match the TUI), and
     `@` only sees files inside the project tree — so drop and Ctrl+V are the
     only way in for a text file on the desktop. Before A1 the drop handler
     filtered `image/*` and a dropped `.txt` did nothing whatsoever: no call, no
     chip, no error. That silence is what the first check below is for. */
  const dropTarget = document.querySelector(".composer");
  const attachRow = document.querySelector(".attachments");
  const chipCount = () => attachRow?.querySelectorAll(".chip").length ?? -1;
  const errorsSaying = (text) => [...log.querySelectorAll(".msg.error")]
    .filter((el) => el.textContent === text).length;
  /* Waiting on the OUTCOME, not on a stopwatch: every drop ends as exactly one
     chip or one error bubble, and a fixed sleep measured a FileReader that had
     not come back yet — which read as "the server said yes" and then landed a
     chip in the middle of the next case. (Why: --virtual-time-budget skips a
     timer forward instantly but does NOT wait on a FileReader, so a sleep here
     buys real time only by accident. It did: 25 x sleep(10) ran out before the
     reader answered, and «an image still posts» failed with called=False
    Each poll is now a real request to the server instead, and
     virtual time holds still while a request is out, so the reader gets the
     real milliseconds the old loop only pretended to give it.)

     The loop is bounded tightly on purpose. A drop that never resolves burns
     its whole budget, and four of those would run the page past the 9 s virtual
     budget — so the gate would die as «the probe never ran» instead of naming
     the check that broke. */
  const settled = () => chipCount() + errorsSaying(FA.pasteFailed);
  const drop = async (file, expect) => {
    const dt = new DataTransfer();
    dt.items.add(file);
    dropTarget.dispatchEvent(new DragEvent("drop",
      { dataTransfer: dt, bubbles: true, cancelable: true }));
    for (let i = 0; i < 200 && settled() < expect; i++) {
      await realFetch("/api/tabs" + location.search + "&poll=" + i, { cache: "no-store" })
        .catch(() => {});
    }
  };

  let attachMark = calls.length;
  await drop(new File(["salam"], "note.txt", { type: "text/plain" }), 1);
  const attachBody = bodyOf("/api/attach/paste");
  out.a1Called = since("/api/attach/paste", attachMark);
  out.a1Name = attachBody?.name ?? "";
  out.a1Data = attachBody?.data ?? "";
  out.a1Chips = chipCount();
  out.a1Errors = errorsSaying(FA.pasteFailed);

  // 300 KiB is past the CLI's 256 KiB at-mention cap, but no longer refused: the
  // server hands it over as a path for Read (2026-12-01). Past 5 MB is refused
  // BEFORE it is base64-encoded inside the tab.
  attachMark = calls.length;
  await drop(new File(["a".repeat(300 * 1024)], "mid.log", { type: "text/plain" }), 2);
  out.a1MidCalled = since("/api/attach/paste", attachMark);
  out.a1MidChips = chipCount();
  attachMark = calls.length;
  await drop(new File(["a".repeat(5 * 1024 * 1024 + 1)], "big.log", { type: "text/plain" }), 3);
  out.a1BigCalled = since("/api/attach/paste", attachMark);
  out.a1BigChips = chipCount();
  out.a1BigErrors = errorsSaying(FA.pasteFailed);

  // The server's own refusal reads as the same sentence, because every reason it
  // can refuse looks identical from here.
  attachStatus = 400;
  await drop(new File(["salam"], "deny.txt", { type: "text/plain" }), 4);
  out.a1DeniedErrors = errorsSaying(FA.pasteFailed);
  out.a1DeniedChips = chipCount();
  attachStatus = 200;

  // And an image is still an image: same route, same body it always sent.
  attachMark = calls.length;
  await drop(new File([new Uint8Array([137, 80, 78, 71])], "x.png",
                      { type: "image/png" }), 5);
  out.a1ImageCalled = since("/api/attach/paste", attachMark);
  out.a1ImageType = bodyOf("/api/attach/paste")?.media_type ?? "";
  out.a1ImageChips = chipCount();
  out.faPasteFailed = FA.pasteFailed;

  /* --- MA1: the per-conversation status dot, unread count, running badge ---
     Six conversations, one window: what is happening in the five you are NOT
     looking at is only legible from the sidebar. Everything below is derived in
     ONE place (chrome.js tabStatus) out of state this window already keeps, so
     each case drives the real event and reads the real row. */
  const stTab = "shell-tab-status";
  const otherTab = "shell-tab-other";
  applyTabs({ active: otherTab, tabs: [
    { tab: otherTab, session_id: null, cwd: "C:/kar/proje", busy: false },
    { tab: stTab, session_id: null, cwd: "C:/kar/digar", busy: false },
  ] });
  await sleep(60);
  const stRow = () =>
    document.querySelector('#open-tabs .tab-row[data-tab="' + stTab + '"]');
  const stDot = () => stRow()?.querySelector(".tab-dot");
  const stBadge = () =>
    document.getElementById("tabs-title")?.querySelector(".tabs-badge");
  const stUnread = () => stRow()?.querySelector(".tab-unread")?.textContent ?? "";

  routeEvent({ tab: stTab, type: "wrapper", subtype: "user_echo",
               uuid: "shell-status-uuid", text: "kar" });
  out.stRunning = stDot()?.dataset.status ?? "";
  out.stGlyph = stDot()?.textContent ?? "";
  out.stRunningLabel = stDot()?.getAttribute("aria-label") ?? "";
  out.stRunningBadge = stBadge()?.textContent ?? "";

  // Waiting on a human beats a turn in flight: it is the only one of the four
  // that will never resolve itself.
  routeEvent({ tab: stTab, type: "wrapper", subtype: "permission_request",
               request_id: "shell-status-perm", tool_name: "Bash",
               tool_use_id: "shell-status-tool",
               tool_input: { command: "echo status" } });
  out.stWaiting = stDot()?.dataset.status ?? "";
  out.stWaitingBadge = stBadge()?.textContent ?? "";
  routeEvent({ tab: stTab, type: "wrapper", subtype: "permission_resolved",
               request_id: "shell-status-perm", tool_use_id: "shell-status-tool",
               decision: "deny" });

  // A user-pressed stop arrives as is_error + aborted_streaming (B-9.10): not a
  // failure, and not news either — it would be reporting the reader's own stop
  // back to them as an unread answer.
  routeEvent({ tab: stTab, type: "result", subtype: "error_during_execution",
               is_error: true, terminal_reason: "aborted_streaming",
               total_cost_usd: 0, duration_ms: 5 });
  out.stAborted = stDot()?.dataset.status ?? "";
  out.stAbortedUnread = stUnread();
  out.stAbortedBadge = stBadge()?.textContent ?? "";

  routeEvent({ tab: stTab, type: "result", subtype: "success", is_error: true,
               result: "nashod", total_cost_usd: 0, duration_ms: 5 });
  out.stError = stDot()?.dataset.status ?? "";
  out.stUnread = stUnread();
  applySwitch(stTab);
  await sleep(60);
  out.stUnreadAfterSwitch = stUnread();

  /* §D10: a send that fails puts the box back, and says so. */
  messageStatus = 500;
  input.value = "matne ferestadeh nashode";
  composer.requestSubmit();
  await sleep(150);
  out.failRestored = input.value;
  out.failSaid = [...log.querySelectorAll(".msg.error")].at(-1)?.textContent ?? "";
  out.faFailRestored = FA.sendFailedRestored;
  // Something typed since stays first, and the lost text is appended whole.
  input.value = "dovvomi";
  composer.requestSubmit();
  await sleep(15);
  input.value = "jadid";
  await sleep(150);
  out.failAppended = input.value;
  messageStatus = 200;
  input.value = "";

  /* §D10: the eyebrow names the kind of action above the English tool name. */
  const kindOf = async (tool, inputObj) => {
    routeEvent({ type: "wrapper", subtype: "permission_request", request_id: "kind-" + tool,
                 tool_name: tool, tool_use_id: "kt-" + tool, tool_input: inputObj });
    await sleep(30);
    const text = document.querySelector(".perm .perm-kind")?.textContent ?? "";
    document.querySelector(".perm .perm-opts .opts")?.dispatchEvent(new KeyboardEvent("keydown",
      { key: "Escape", bubbles: true, cancelable: true }));
    await sleep(30);
    return text;
  };
  out.kinds = [await kindOf("Edit", { file_path: "a.txt", old_string: "a", new_string: "b" }),
               await kindOf("Bash", { command: "ls" }),
               await kindOf("mcp__github__get_me", {}),
               await kindOf("Grep", { pattern: "x" }),
               await kindOf("TodoWrite", { todos: [] })].join("|");
  out.faKinds = [FA.permKind.edit, FA.permKind.shell, FA.permKind.outside,
                 FA.permKind.read, FA.permKind.tool].join("|");
  out.faRunning = FA.tabStatus.running;
  out.faRunningBadge = FA.tabsRunning.replace("{n}", "\u06f1");
  out.faWaitingBadge = FA.tabsWaiting.replace("{n}", "\u06f1");

  /* --- /rewind: back to before one of your messages, in place (2026-12-09) -- */
  const rwTab = "shell-tab-rewind";
  applyTabs({ active: rwTab, tabs: [
    { tab: otherTab, session_id: null, cwd: "C:/kar/proje", busy: false },
    { tab: stTab, session_id: null, cwd: "C:/kar/digar", busy: false },
    { tab: rwTab, session_id: "cccccccc-1111-2222-3333-444444444444", cwd: "C:/kar/proje",
      busy: false },
  ] });
  applySwitch(rwTab);
  await sleep(60);
  await send("/rewind");
  out.rwEmpty = metaSaid(FA.rewindEmpty);
  const settle = (uuid) => {
    routeEvent({ tab: rwTab, type: "command_lifecycle", command_uuid: uuid, state: "completed" });
    routeEvent({ tab: rwTab, type: "result", subtype: "success", total_cost_usd: 0, duration_ms: 5 });
  };
  routeEvent({ tab: rwTab, type: "wrapper", subtype: "user_echo", uuid: "rw-uuid-1",
               text: "payame aval" });
  await sleep(40);
  await send("/rewind");
  out.rwBusy = metaSaid(FA.rewindBusy) && !picker.open;
  settle("rw-uuid-1");
  routeEvent({ tab: rwTab, type: "wrapper", subtype: "user_echo", uuid: "rw-uuid-2",
               text: "payame dovvom" });
  settle("rw-uuid-2");
  await sleep(60);
  mark = calls.length;
  await send("/rewind");
  out.rwOpen = !!picker?.open;
  out.rwTitle = document.querySelector(".picker-title")?.textContent ?? "";
  out.faRwTitle = FA.rewindTitle;
  out.rwRows = [...picker.querySelectorAll(".opt-title")].map((el) => el.textContent);
  keyAt(picker.querySelector(".opts"), "2");
  await sleep(200);
  out.rwBody = bodyOf("/api/session/rewind");
  out.rwNotSent = !since("/api/message", mark);
  out.rwRedrawn = since("/api/session?", mark)
    && [...log.querySelectorAll(".msg.user")].map((el) => el.dataset.uuid).join() === "rw-uuid-0";
  out.rwDone = metaSaid(FA.rewindDone);
  out.rwDraft = input.value;
  input.value = "";

  document.getElementById("probe-out").textContent = "PROBE" + JSON.stringify(out) + "ENDPROBE";
 } catch (err) {
  document.getElementById("probe-out").textContent =
    "PROBE" + JSON.stringify({ error: String(err && err.stack || err) }) + "ENDPROBE";
 }
})();
</script>
"""


def write_probe() -> None:
    """The probe page IS index.html — anything else would drift away from it."""
    page = (STATIC / "index.html").read_text(encoding="utf-8")
    page = page.replace("{{VERSION}}", "9.9.9")
    marker = '<body class="app">'
    if marker not in page:
        sys.exit("index.html no longer opens with " + marker)
    page = page.replace(marker, '<body class="app" data-render-only>', 1)
    PROBE.write_text(page.replace("</body>", PROBE_JS + "\n</body>", 1), encoding="utf-8")


def checks(m: dict) -> list[tuple[str, bool, str]]:
    """Every v2.5 acceptance item, as one assertion each."""
    out: list[tuple[str, bool, str]] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        out.append((name, bool(ok), detail))

    order = m.get("slOrder") or []
    # CLAUDE-AI-PARITY.md P1: the bar under the prompt names the mode and the
    # model, so the status line under it carries neither - the machine's own
    # line, and a state line only when there is news (quota, changed files).
    check("the status line is empty while there is no news",
          order == [], " | ".join(order) or "empty")

    # User decision 2026-09-29: the machine's statusLine output repeated the
    # folder, model, effort and usage that the pane header and the composer bar
    # already draw, so it is recorded but not painted.
    check("the machine's own statusLine output is not repeated under the bar",
          m.get("slCustom") == "" and "KHATE KHODAM" not in m.get("slText", ""),
          m.get("slCustom", "") or "not drawn")
    check("its [BADGES] are drawn as LTR chips, and nothing else of it is",
          m.get("badges") == "PONYTAIL|CAVEMAN:lite" and m.get("badgeDir") == "ltr"
          and "36k" not in m.get("badgeRest", "") and "kar" not in m.get("badgeRest", ""),
          f"{m.get('badges')} / {m.get('badgeDir')} / «{m.get('badgeRest')}»")

    text = m.get("slText", "")
    check("the status line repeats neither the mode nor the model the bar shows",
          m.get("slPostureRows") == 0 and "Opus" not in text
          and (m.get("faSentence") or "\0") not in text, text[:80] or "empty")

    check("the bar's mode chip names the CLI's mode at init",
          m.get("chipAfterInit") == m.get("faAcceptEdits"),
          f"{m.get('chipAfterInit')} / {m.get('faAcceptEdits')}")

    check("the WRAPPER's posture wins over the CLI's raw permissionMode",
          m.get("chipAfterWrapper") == m.get("faAsk"),
          f"{m.get('chipAfterWrapper')} / {m.get('faAsk')}")

    body = m.get("statusBody", "")
    check("effort and style live in /status",
          all(x and x in body for x in (m.get("faEffortLabel"), m.get("faStyleLabel"))),
          body[:80] or "no /status body")

    check("a settle while the window is hidden asks for ONE taskbar flash, by its title",
          m.get("notifiedLive") == 1 and m.get("notifyTitle")
          and m.get("notifyTitle") == m.get("faNotify"),
          f"{m.get('notifiedLive')} \u00d7 \u00ab{m.get('notifyTitle')}\u00bb")

    check("a REPLAYED settle asks for none",
          m.get("notifiedAfterReplay") == 1, str(m.get("notifiedAfterReplay")))

    check("a permission request flashes too, and a replayed one does not",
          m.get("askFlashLive") == 1 and m.get("askFlashReplayed") == 1,
          f"live {m.get('askFlashLive')}, after replay {m.get('askFlashReplayed')}")

    check("/copy hands the last answer to the clipboard",
          "\u0622\u0645\u0627\u062f\u0647" in m.get("copied", "")
          and m.get("copyNote") is True,
          m.get("copied", "")[:40] or "nothing copied")

    check("/export posts the conversation as text, and names the file",
          "\u0622\u0645\u0627\u062f\u0647" in m.get("exportText", "")
          and m.get("exportNote") is True,
          m.get("exportText", "")[:50] or "no text")

    check("/status opens the TUI's status block, off this tab's own state",
          m.get("statusOpen") is True
          and m.get("statusTitle") == m.get("faStatusTitle")
          and all(x in m.get("statusBody", "")
                  for x in ("9.9.9", "claude-opus-5", "aaaaaaaa")),
          m.get("statusBody", "")[:70] or "not open")

    check("...and Esc shuts it", m.get("statusClosed") is True, str(m.get("statusClosed")))

    check("/resume moves the keyboard into the sidebar's session list",
          m.get("sidebarRows") == 2 and m.get("resumeFocused") is True
          and m.get("resumeStartsOnCurrent") is True and m.get("resumeHint") is True,
          f"{m.get('sidebarRows')} rows, focused={m.get('resumeFocused')}, "
          f"current={m.get('resumeStartsOnCurrent')}")

    check("one row at a time is in the tab order (roving tabindex)",
          m.get("resumeRoving") == 1, str(m.get("resumeRoving")))

    check("Down walks the list, Esc goes back to the prompt",
          m.get("resumeMoved") is True and m.get("resumeEscHome") is True,
          f"moved={m.get('resumeMoved')}, home={m.get('resumeEscHome')}")

    check("/cd opens the folder it was given",
          m.get("cdPath") == "C:/kar/digar", m.get("cdPath", "") or "no call")

    check("/add-dir grants this conversation the folder, spaces kept, no new tab",
          m.get("addDirPath") == "C:/kar/sevvom va chaharom"
          and m.get("addDirNoTab") is True and m.get("addDirSaid") is True,
          f"path={m.get('addDirPath', '') or 'no call'}, "
          f"noTab={m.get('addDirNoTab')}, said={m.get('addDirSaid')}")

    check("/branch forks this session into its own tab",
          m.get("branched") is True and m.get("branchNote") is True,
          f"forked={m.get('branched')}, said={m.get('branchNote')}")

    check("/rewind with nothing said yet says so, and refuses while a turn runs",
          m.get("rwEmpty") is True and m.get("rwBusy") is True,
          f"empty={m.get('rwEmpty')}, busy={m.get('rwBusy')}")

    check("/rewind lists the person's messages newest first under its title",
          m.get("rwOpen") is True and m.get("rwTitle") == m.get("faRwTitle")
          and m.get("rwRows") == ["payame dovvom", "payame aval"], str(m.get("rwRows")))

    check("picking one posts its uuid for this tab, sends nothing, redraws, refills the prompt",
          (m.get("rwBody") or {}).get("uuid") == "rw-uuid-1"
          and (m.get("rwBody") or {}).get("tab") == "shell-tab-rewind"
          and m.get("rwNotSent") is True and m.get("rwRedrawn") is True
          and m.get("rwDone") is True and m.get("rwDraft") == "payame aval",
          f"body={m.get('rwBody')}, redrawn={m.get('rwRedrawn')}, said={m.get('rwDone')}, "
          f"draft={m.get('rwDraft')!r}")

    check("/btw sends side_question, with the question as its param",
          m.get("btwSubtype") == "side_question"
          and "\u0686\u06cc\u0633\u062a" in m.get("btwQuestion", ""),
          f"{m.get('btwSubtype')} / {m.get('btwQuestion', '')[:30]}")

    check("...and the window says it costs a turn BEFORE it sends",
          m.get("btwCostSaid") is True, str(m.get("btwCostSaid")))

    check("...and the answer is a side row, not a turn",
          m.get("sideRows") == 2 and m.get("sideMarks") == ["\u203b", "\u203b"]
          and "PASOKHE JANEBI" in m.get("sideAnswer", "")
          and m.get("sideNoTurnMark") is True and m.get("btwNotSent") is True,
          f"{m.get('sideRows')} rows {m.get('sideMarks')}, "
          f"no \u23fa={m.get('sideNoTurnMark')}")

    check("/bash is the `!` path, not a message to the model",
          m.get("bashCommand") == "dir" and m.get("bashNotSent") is True,
          m.get("bashCommand", "") or "no call")

    check("/config and /hooks open settings.json; /keybindings its own file",
          m.get("configWhat") == "settings" and m.get("hooksWhat") == "settings"
          and m.get("keysWhat") == "keybindings" and m.get("openedNote") is True,
          f"{m.get('configWhat')} / {m.get('hooksWhat')} / {m.get('keysWhat')}")

    check("/memory asks which memory, the way the CLI does",
          m.get("memoryOpen") is True and m.get("memoryRows") == 2
          and m.get("memoryTitle") == m.get("faMemoryTitle")
          and str(m.get("faMemoryUser")) in m.get("memoryBody", ""),
          f"{m.get('memoryRows')} rows / {m.get('memoryTitle')}")

    check("/tasks says so when nothing is running",
          m.get("tasksNote") is True, str(m.get("tasksNote")))

    # v2.6 took /help off the fall-through list: the phase that owns the words
    # is the one that could write them (V2-PLAN \u00a78.11A). The list's CONTENT is
    # gated in test_strings.py, which can compare it against the command tables
    # without a browser; what needs a page is that the verb opens it at all and
    # that nothing is sent to the CLI when it does.
    rows = m.get("helpRows") or []
    check("/help opens the window's own command list, and sends nothing",
          m.get("helpOpen") is True and m.get("helpNotSent") is True
          and m.get("helpTitle") == m.get("faHelpTitle") and len(rows) > 10,
          f"{len(rows)} rows / open={m.get('helpOpen')} / sent={not m.get('helpNotSent')}")

    check("/theme too \u2014 V2-PLAN \u00a78.12, and the owner owns it",
          m.get("sent_theme") is True, str(m.get("sent_theme")))

    check("a verb WITH an argument the window does not own falls through",
          m.get("sent_modelArg") is True, str(m.get("sent_modelArg")))

    check("and so does a command nobody here has heard of",
          m.get("sent_unknown") is True, str(m.get("sent_unknown")))

    # --- A1: a non-image file on the prompt ----------------------------------
    # The first of these is the whole defect: before A1 a dropped .txt made no
    # call at all, and the colleague was told nothing.
    check("a dropped text file posts to /api/attach/paste, with its own name",
          m.get("a1Called") is True and m.get("a1Name") == "note.txt",
          f"called={m.get('a1Called')} / name «{m.get('a1Name')}»")

    check("...carrying the file's bytes as base64, and one chip appears",
          m.get("a1Data") == "c2FsYW0=" and m.get("a1Chips") == 1
          and m.get("a1Errors") == 0,
          f"data «{m.get('a1Data')}» / chips {m.get('a1Chips')} / "
          f"errors {m.get('a1Errors')}")

    check("300 KiB (past the CLI's @ cap) still posts and adds a chip",
          m.get("a1MidCalled") is True and m.get("a1MidChips") == 2,
          f"called={m.get('a1MidCalled')} / chips {m.get('a1MidChips')}")

    check("past 5 MB is refused before it is ever encoded: no call, one sentence",
          m.get("a1BigCalled") is False and m.get("a1BigErrors") == 1
          and m.get("a1BigChips") == 2,
          f"called={m.get('a1BigCalled')} / errors {m.get('a1BigErrors')} / "
          f"chips {m.get('a1BigChips')}")

    check("a 400 from the server reads as the same sentence, and adds no chip",
          m.get("a1DeniedErrors") == 2 and m.get("a1DeniedChips") == 2,
          f"errors {m.get('a1DeniedErrors')} / chips {m.get('a1DeniedChips')}")

    check("the refusal names the rule, so it is actionable",
          "۵ مگابایت" in (m.get("faPasteFailed") or ""),
          m.get("faPasteFailed") or "")

    check("an image still posts exactly as it did, media_type and all",
          m.get("a1ImageCalled") is True and m.get("a1ImageType") == "image/png"
          and m.get("a1ImageChips") == 3,
          f"called={m.get('a1ImageCalled')} / type «{m.get('a1ImageType')}» / "
          f"chips {m.get('a1ImageChips')}")

    # --- MA1: per-tab status, unread, running badge --------------------------
    check("an outstanding message in a background conversation paints «در حال کار»",
          m.get("stRunning") == "running" and m.get("stGlyph") == "●"
          and m.get("stRunningLabel") == m.get("faRunning")
          and m.get("stRunningBadge") == m.get("faRunningBadge"),
          f"{m.get('stRunning')} / glyph «{m.get('stGlyph')}» / "
          f"badge «{m.get('stRunningBadge')}»")

    check("a tool waiting on a person outranks the turn it is inside, badge and all",
          m.get("stWaiting") == "waiting"
          and m.get("stWaitingBadge") == m.get("faWaitingBadge"),
          f"{m.get('stWaiting')} / badge «{m.get('stWaitingBadge')}»")

    check("a STOPPED turn is neither an error nor an unread answer",
          m.get("stAborted") == "idle" and m.get("stAbortedUnread") == ""
          and m.get("stAbortedBadge") == "",
          f"{m.get('stAborted')} / unread «{m.get('stAbortedUnread')}»")

    check("a failed turn paints «error» and counts one unread, cleared by looking at it",
          m.get("stError") == "error" and m.get("stUnread") == "۱"
          and m.get("stUnreadAfterSwitch") == "",
          f"{m.get('stError')} / unread «{m.get('stUnread')}» -> "
          f"«{m.get('stUnreadAfterSwitch')}»")

    check("a failed send puts the text back in the box and says so",
          m.get("failRestored") == "matne ferestadeh nashode"
          and m.get("failSaid") == m.get("faFailRestored"),
          f"box «{m.get('failRestored')}» / «{m.get('failSaid')}»")
    check("...and text typed since stays first, the lost message appended whole",
          m.get("failAppended") == "jadid\ndovvomi", repr(m.get("failAppended")))
    check("the permission card names the kind of action above the tool",
          m.get("kinds") == m.get("faKinds") and m.get("kinds", "").count("|") == 4,
          f"{m.get('kinds')} vs {m.get('faKinds')}")
    return out


def main() -> int:
    if EDITION != "terminal":
        # pcg-cjm: what this gate drives (the paste chip, mirrored glyphs, the
        # v2 key table and status stack) is the terminal edition's; the web
        # edition was redrawn after the VS Code webview without them and is
        # being phased out (bd memory web-edition-sunset).
        print(f"SKIP - test_shell is a terminal-only gate (PCG_UI={EDITION}); "
              "run it with PCG_UI unset or PCG_UI=terminal")
        return 0
    edge = find_edge()
    write_probe()
    try:
        proc, base, token = boot_server(edition=EDITION)
    except Exception as err:                          # noqa: BLE001
        print(f"FAIL - {err}")
        return 1
    try:
        stop = threading.Event()
        threading.Thread(target=hold_sse, args=(base, token, stop), daemon=True).start()
        url = f"{base}/static/_shell_probe.html?t={token}"
        try:
            report = measure(edge, url, 1280, 900)
        except Exception as err:                      # noqa: BLE001 - reported, not raised
            print(f"FAIL - {err}")
            return 1
    finally:
        proc.terminate()
        PROBE.unlink(missing_ok=True)

    if report.get("error"):
        print("FAIL - the probe threw: " + str(report["error"]))
        return 1

    results = checks(report)
    for name, ok, detail in results:
        print(f"  {'OK  ' if ok else 'FAIL'} {name}" + (f"  -- {detail}" if detail else ""))
    passed = sum(1 for _, ok, _ in results if ok)
    total = len(results)
    print(f"{'PASS' if passed == total else 'FAIL'} \u2014 {passed}/{total}")
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())

"""Render the terminal edition's fixed scene set to PNGs, for a look by eye.

    python persian-claude-gui/shots.py <label> [scene ...]

Writes shots/<label>/<scene>-<W>x<H>.png (git-ignored). This is the visual half of
every BridgeMind-port phase exit: the numeric gates
passed through a whole redesign while the screen stayed cluttered, so a phase is
not done until these have been looked at next to the reference screenshots in
ref/ (also git-ignored - the reference is a commercial product and this repo is
public).

Nothing here asserts anything. The scenes are driven the way test_split.py
drives the grid: synthetic events through APP.routeEvent on the shipping
index.html, with EventSource stubbed (a live SSE request stops the page from
ever settling - wiki/dev-environment.md) and /api/projects answered from a
canned list so the sidebar looks like a machine with real projects on it.
Every other route goes to the real server, booted through
test_layout.boot_server() so its stdout is drained.

One headless fact it works around, measured 2026-09-24:
- `--headless=new` (Edge, and Chromium's own binary) lays the page out in a
  viewport shorter than the window it was asked for (1280x800 -> 713 tall) and
  screenshots the whole window, leaving a dead band at the bottom. The delta is
  measured once per browser, the window is asked for that much taller, and the
  PNG's trailing rows are cut off again (a PNG scanline only ever refers to the
  one ABOVE it, so dropping rows at the bottom needs no pixel decoding).
It used to also "work around" a composer measured at 0x0 after a pane left the
home state, blamed on Chromium 141. That was the app's own bug, on Edge too
(the prompt vanished at the first message), fixed 2026-09-29 - the workaround
is gone so a shot can never hide it again.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from server import EDITIONS, edition_of, load_style_labels  # noqa: E402
from test_layout import boot_server, find_edge, hold_sse  # noqa: E402

EDITION = edition_of(os.environ.get("PCG_UI"))
STATIC = HERE / EDITIONS[EDITION][0]
PROBE = STATIC / "_shot_probe.html"
OUT_ROOT = HERE / "shots"

SIZES = ((1852, 1044), (1280, 800), (1052, 711))
SCENES = ("home", "conversation", "panes3", "panes4", "permission", "question", "panes6",
          "newsession",
          "newsession-pair", "bell", "bell-empty", "changes", "layout", "queue",
          "bar-model", "bar-slash", "bar-mode", "bar-usage", "bar-plus", "marks", "tasks", "lw0", "undo",
          "search", "bar-style", "bar-switch", "audit", "ctx", "idle", "beforeafter", "accounts", "wall",
          "servers", "servers-add", "search-text", "activity",
          "sidepanel", "settings", "shortcuts", "quickopen", "sessmenu", "acctmenu",
          "outputs", "outputs-md", "heartbeat", "fold-open", "fold-end", "perm-note",
          "suggest", "goal", "review", "compare", "broadcast", "update")

FALLBACK_STYLE_LABELS = [
    {"id": "frugal-concise", "title": "کار روزمره",
     "description": "برای کارهای معمول روی پروژه: رفع باگ، اضافه کردن قابلیت، تغییر کد و سؤال‌های کوتاه."},
    {"id": "explain-fa", "title": "توضیح فارسی",
     "description": "وقتی می‌خواهی بفهمی، نه فقط کار انجام شود. پاسخ‌ها بلندترند."},
    {"id": "advisor", "title": "مشاور",
     "description": "وقتی باید تصمیم بگیری. یک پیشنهاد روشن با دلیل و ریسک می‌گیری."},
]

NO_SSE = '<script>window.EventSource = function () { return { close() {} }; };</script>'

# What /api/projects answers in every shot: a sidebar that looks lived in, with
# a Persian project name, a pinned one and a git repo, instead of whatever this
# machine happens to have (the cloud container has one project, the author PC
# seventeen).
HOUR = 3600.0


def _projects(now: float) -> dict:
    def sess(sid: str, preview: str, ago: float, title: str | None = None) -> dict:
        return {"session_id": sid, "preview": preview, "modified": now - ago, "title": title}

    return {"current_cwd": "D:\\projects\\ClaudeCodePersianPort", "current_session": None, "projects": [
        {"path": "D:\\projects\\ClaudeCodePersianPort", "modified": now - 300, "git": True,
         "pinned": True, "archived": False, "sessions": [
             sess("sess-1", "نوار وضعیت را یک خطی کن", 300, "یک‌خطی کردن نوار وضعیت"),
             sess("sess-2", "fix the reload test on Linux", 2 * HOUR),
             sess("sess-3", "بررسی تغییرات قاب‌ها", 26 * HOUR)]},
        {"path": "D:\\projects\\وب‌سایت فروشگاه", "modified": now - 5 * HOUR, "git": True,
         "pinned": False, "archived": False, "sessions": [
             sess("sess-4", "صفحهٔ سبد خرید کند است", 5 * HOUR)]},
        {"path": "D:\\projects\\api-server", "modified": now - 50 * HOUR, "git": True,
         "pinned": False, "archived": False, "sessions": [
             sess("sess-5", "add rate limiting to /orders", 50 * HOUR)]},
        {"path": "C:\\Users\\Lion\\Documents\\گزارش‌ها", "modified": now - 200 * HOUR,
         "git": False, "pinned": False, "archived": False, "name": "گزارش‌های ماهانه",
         "sessions": [sess("sess-6", "جدول هزینه‌های شهریور", 200 * HOUR)]},
    ]}


def stub_script(now: float) -> str:
    """A classic script, so it runs before app.js captures `fetch`."""
    canned = json.dumps(_projects(now), ensure_ascii=False)
    return ("<script>(function () {"
            "const real = window.fetch.bind(window);"
            f"const PROJECTS = {canned};"
            "window.fetch = function (url, opts) {"
            "  const path = String(url).split('?')[0];"
            "  if (path === '/api/projects') return Promise.resolve(new Response("
            "    JSON.stringify(PROJECTS), {headers: {'Content-Type': 'application/json'}}));"
            # The scene's own tabs: the real server has none, and its empty answer
            # would take them back out of the sidebar and the pane headers.
            "  if (path === '/api/tabs') return Promise.resolve(new Response("
            "    JSON.stringify(window.__shotTabs || {tabs: [], active: ''}),"
            "    {headers: {'Content-Type': 'application/json'}}));"
            # The sidebar's full-text search: two conversations that matched in
            # their words only, each with the snippet around its hit.
            "  if (path === '/api/search') return Promise.resolve(new Response(JSON.stringify({hits: ["
            "    {session_id: 'sess-4', snippet: '…سبد خرید وقتی ده کالا دارد سه ثانیه طول می‌کشد تا باز شود، علتش کوئری‌های پشت سر هم است…'},"
            "    {session_id: 'sess-6', snippet: '…هزینه‌های شهریور را از روی فاکتورها جمع بزن و جدول را مرتب کن…'}]}),"
            "    {headers: {'Content-Type': 'application/json'}}));"
            # The composer bar's «+» asks for this machine's MCP servers.
            "  if (path === '/api/control' && String(opts && opts.body).includes('mcp_status'))"
            "    return Promise.resolve(new Response(JSON.stringify({ok: true, response: {mcpServers: ["
            "      {name: 'github', status: 'connected'}, {name: 'playwright', status: 'disabled'}]}}),"
            "      {headers: {'Content-Type': 'application/json'}}));"
            # The Background tasks panel: one helper still running, one done.
            "  if (path === '/api/agents') return Promise.resolve(new Response(JSON.stringify({agents: ["
            "    {id: 'ag1', kind: 'agent', description: 'CLI transcript rendering research', agentType: 'general-purpose',"
            "     model: 'claude-opus-5-5', status: 'running', startedAt: Date.now() / 1000 - 93},"
            "    {id: 'bg1', kind: 'command', description: 'Run rendering, layout and unit gates',"
            "     status: 'running', startedAt: Date.now() / 1000 - 1395, outputBytes: 2048,"
            "     outputAt: Date.now() - 4000},"
            "    {id: 'ag0', kind: 'command', description: 'npm test', status: 'completed',"
            "     startedAt: Date.now() / 1000 - 900, finishedAt: Date.now() / 1000 - 800}]}),"
            "    {headers: {'Content-Type': 'application/json'}}));"
            # Message marks: one pinned answer, so the rail has something to list.
            "  if (path === '/api/pins') return Promise.resolve(new Response("
            "    JSON.stringify({pins: [{uuid: 'a-t11', label: 'انجام شد. حالا هر قاب فقط یک خط وضعیت دارد'}]}),"
            "    {headers: {'Content-Type': 'application/json'}}));"
            # Several accounts (pcg-6ml): the sheet and the usage wall's buttons.
            "  if (path === '/api/auth') return Promise.resolve(new Response("
            "    JSON.stringify({loggedIn: true, email: 'maryam.k@example.com', subscriptionType: 'max'}),"
            "    {headers: {'Content-Type': 'application/json'}}));"
            "  if (path === '/api/accounts') return Promise.resolve(new Response(JSON.stringify("
            "    {active: 'maryam.k@example.com', accounts: ["
            "      {email: 'maryam.k@example.com', active: true, plan: 'max', expired: false},"
            "      {email: 'office.team@example.com', active: false, plan: 'team', expired: false},"
            "      {email: 'old.account@example.com', active: false, plan: 'pro', expired: true}]}),"
            "    {headers: {'Content-Type': 'application/json'}}));"
            # Linux servers (pcg-kwk): one open and current, one behind, one new.
            "  if (path === '/api/servers') return Promise.resolve(new Response(JSON.stringify("
            "    {version: '0.14.0', ssh: true, servers: ["
            "      {target: 'maryam@192.168.1.20', user: 'maryam', host: '192.168.1.20', name: 'سرور دفتر',"
            "       ssh_port: 22, port: 8701, open: true},"
            "      {target: 'dev@build.example.com', user: 'dev', host: 'build.example.com', name: 'build.example.com',"
            "       ssh_port: 22, port: 8702, open: false},"
            "      {target: 'ubuntu@10.0.0.7', user: 'ubuntu', host: '10.0.0.7', name: 'سرور آزمایشی',"
            "       ssh_port: 2222, port: 8703, open: false}]}),"
            "    {headers: {'Content-Type': 'application/json'}}));"
            "  if (path === '/api/servers/check') {"
            "    const t = JSON.parse(opts.body).target;"
            "    const r = t.startsWith('maryam') ? {ok: true, installed: true, version: '0.14.0'}"
            "      : t.startsWith('dev') ? {ok: true, installed: true, version: '0.13.0'}"
            "      : {ok: true, installed: false, claude: true, python_ok: true};"
            "    return Promise.resolve(new Response(JSON.stringify(r),"
            "      {headers: {'Content-Type': 'application/json'}}));"
            "  }"
            "  return real(url, opts);"
            "};"
            "})();</script>")


# The scenes. Each is a function of the synthetic events only, so two runs draw
# the same picture. Strings are Persian on purpose - the shots are read for
# BiDi as much as for layout.
SCENE_JS = r"""
<script type="module">
import * as APP from "/static/js/app.js";
import { openLogin } from "/static/js/login.js";
import { openServers } from "/static/js/servers.js";
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const SCENE = new URLSearchParams(location.search).get("scene");
const STYLE_LABELS = {{STYLE_LABELS}};
const TABS = [
  {tab: "t1", title: "یک‌خطی کردن نوار وضعیت", cwd: "D:\\projects\\ClaudeCodePersianPort",
   session_id: "sess-1", busy: false},
  {tab: "t2", title: "صفحهٔ سبد خرید کند است", cwd: "D:\\projects\\وب‌سایت فروشگاه",
   session_id: "sess-4", busy: false},
  {tab: "t3", title: "add rate limiting to /orders", cwd: "D:\\projects\\api-server",
   session_id: "sess-5", busy: false},
  {tab: "t4", title: "جدول هزینه‌های شهریور", cwd: "C:\\Users\\Lion\\Documents\\گزارش‌ها",
   session_id: "sess-6", busy: false},
];
const ev = (tab, e) => APP.routeEvent({tab, ...e});
const useTabs = (list, active) => { window.__shotTabs = {tabs: list, active}; };
const say = (tab, blocks) => ev(tab, {type: "assistant", message: {content: blocks}});
const toolResult = (tab, id, content) =>
  ev(tab, {type: "user", message: {content: [{type: "tool_result", tool_use_id: id, content}]}});

function status(tab, cwd) {
  ev(tab, {type: "system", subtype: "init", per_turn_effort_active: true, model: "claude-opus-5-5", cwd,
           permissionMode: "acceptEdits", output_style: "default",
           session_id: "0f9c2a71-4b3d-4e51-9a77-2c1e5d80ab3f",
           slash_commands: ["clear", "compact", "model", "status", "help"]});
  ev(tab, {type: "wrapper", subtype: "posture", posture: "acceptEdits", auto_count: 0});
  ev(tab, {type: "wrapper", subtype: "effort", effort: "high"});
  ev(tab, {type: "wrapper", subtype: "init_info", info: {models: [
    {value: "opus", resolvedModel: "claude-opus-5-5", displayName: "Opus",
     description: "Opus 5.5 · Best for everyday, complex tasks", supportsEffort: true,
     supportedEffortLevels: ["low", "medium", "high", "xhigh", "max"]},
    {value: "claude-fable-5-1", resolvedModel: "claude-fable-5-1", displayName: "Fable",
     description: "Fable 5.1 · Most capable for your hardest tasks", supportsEffort: true,
     supportedEffortLevels: ["low", "medium", "high", "xhigh", "max"]},
    {value: "sonnet", resolvedModel: "claude-sonnet-5-5", displayName: "Sonnet",
     description: "Sonnet 5.5 · Efficient for routine tasks", supportsEffort: true,
     supportedEffortLevels: ["low", "medium", "high", "xhigh", "max"]},
    {value: "haiku", resolvedModel: "claude-haiku-4-5", displayName: "Haiku",
     description: "Haiku 4.5 · Fastest for quick answers"}],
    output_style: "frugal-concise",
    available_output_styles: ["default", "Explanatory", ...STYLE_LABELS.map((s) => s.id)],
    output_style_labels: STYLE_LABELS}});
  ev(tab, {type: "wrapper", subtype: "usage", context: 42, cost: 0.4213, quota: 31,
           limits: {five_hour: {utilization: 31, resets_at: new Date(Date.now() + 16380e3).toISOString()},
                    seven_day: {utilization: 21, resets_at: new Date(Date.now() + 4 * 864e5).toISOString()},
                    model_scoped: [{display_name: "Fable", utilization: 7,
                                    resets_at: new Date(Date.now() + 4 * 864e5).toISOString()}]},
           context_detail: {total: 420000, max: 1000000, threshold: 967000, categories: [
             {name: "System prompt", tokens: 1500, color: "promptBorder", kind: "used"},
             {name: "System tools", tokens: 18500, color: "inactive", kind: "used"},
             {name: "Memory files", tokens: 31900, color: "claude", kind: "used"},
             {name: "Skills", tokens: 5100, color: "warning", kind: "used"},
             {name: "Messages", tokens: 363000, color: "purple_FOR_SUBAGENTS_ONLY", kind: "used"},
             {name: "Free space", tokens: 547000, color: "promptBorder", kind: "free"}]}});
}

function turn(tab, n) {
  const at = (min) => new Date(Date.now() - min * 60e3).toISOString();
  ev(tab, {type: "wrapper", subtype: "user_echo", uuid: "u-" + tab + n, timestamp: at(12),
           text: "نوار وضعیت هر قاب را یک‌خطی کن و میان‌برها را به صفحهٔ کلیدها ببر."});
  say(tab, [{type: "text", text:
    "باشد. اول `render.js` را می‌خوانم تا ببینم `setStatus()` چند ردیف می‌سازد، بعد:\n\n" +
    "- ردیف وضعیت را **یک خط** می‌کنم\n- میان‌برها به صفحهٔ `?` می‌روند\n" +
    "- فایل `D:\\projects\\ClaudeCodePersianPort\\static-terminal\\style.css` هم تغییر می‌کند"}]);
  for (const [i, cmd] of ["git status --short", "grep -n setStatus js/render.js",
                          "python test_shell.py"].entries()) {
    say(tab, [{type: "tool_use", id: "b" + tab + n + i, name: "Bash", input: {command: cmd}}]);
    toolResult(tab, "b" + tab + n + i, i === 2 ? "PASS — 39/39" : " M static-terminal/js/render.js");
  }
  say(tab, [{type: "tool_use", id: "e" + tab + n, name: "Edit", input: {
    file_path: "D:\\projects\\ClaudeCodePersianPort\\static-terminal\\strings.fa.js",
    old_string: '  hintZwnj: "نیم‌فاصله: Shift+Space",\n  hintKeys: "کلیدها: ?",',
    new_string: '  phIdle: "پیام خود را بنویسید — نیم‌فاصله: Shift+Space",'}}]);
  toolResult(tab, "e" + tab + n, "The file has been updated.");
  say(tab, [{type: "tool_use", id: "w" + tab + n, name: "Write", input: {
    file_path: "D:\\projects\\ClaudeCodePersianPort\\wiki\\grid.md",
    content: "## One status line\n\nThe pane keeps one row.\n"}}]);
  toolResult(tab, "w" + tab + n, "File created.");
  ev(tab, {type: "assistant", uuid: "a-" + tab + n, timestamp: at(9), message: {content: [{type: "text", text:
    "انجام شد. حالا هر قاب فقط **یک خط وضعیت** دارد: سطح اجازه، مدل و کارهای در پس‌زمینه. " +
    "بقیهٔ جزئیات در `/status` است."}]}});
}

async function run() {
  if (SCENE === "home") return;
  if (SCENE === "search") {
    // A Latin query turns the field LTR: the glass and the clear button must not meet.
    const field = document.getElementById("side-search");
    field.focus();
    field.value = "api";
    field.dispatchEvent(new Event("input", {bubbles: true}));
    await sleep(300);
    return;
  }
  if (SCENE === "search-text") {
    // A hit in the words only: its snippet goes on a line of its own under the row.
    const field = document.getElementById("side-search");
    field.focus();
    field.value = "هزینه";
    field.dispatchEvent(new Event("input", {bubbles: true}));
    await sleep(700);     // askText's 250 ms debounce, then the repaint
    return;
  }
  if (SCENE.startsWith("newsession")) {
    document.getElementById("btn-new").click();
    await sleep(150);
    const page = document.getElementById("new-session");
    const pick = (key) => page.querySelector(`.ns-seg [data-key="${key}"]`).click();
    pick(SCENE === "newsession" ? "group" : "pair");
    const task = page.querySelector(".ns-task");
    task.value = SCENE === "newsession"
      ? "آزمون‌های لینوکس را درست کن و نتیجه را گزارش بده."
      : "صفحهٔ تازه‌ٔ گفتگو را پیاده کن.";
    task.dispatchEvent(new Event("input"));
    return;
  }
  if (SCENE === "conversation" || SCENE === "permission" || SCENE === "marks" || SCENE === "tasks"
      || SCENE === "fold-open" || SCENE === "fold-end" || SCENE === "perm-note") {
    useTabs([TABS[0]], "t1");
    APP.applyTabs({tabs: [TABS[0]], active: "t1"});
    await sleep(60);
    status("t1", TABS[0].cwd);
    turn("t1", 1);
    ev("t1", {type: "result", subtype: "success", is_error: false, duration_ms: 42000,
              total_cost_usd: 0.42});
    ev("t1", {type: "command_lifecycle", command_uuid: "u-t11", state: "completed"});
    if (SCENE === "tasks") {
      // A turn still running, with a helper out: the working line carries the
      // chip, and the chip opens the panel.
      ev("t1", {type: "wrapper", subtype: "user_echo", uuid: "u-live",
                text: "این دو پروژه را بررسی کن و گزارش بده."});
      say("t1", [{type: "tool_use", id: "ag-t", name: "Agent", input: {
        description: "CLI transcript rendering research", subagent_type: "general-purpose",
        prompt: "…", run_in_background: true}}]);
      ev("t1", {type: "system", subtype: "task_progress", task_id: "ag1",
                usage: {total_tokens: 117600, tool_uses: 14, duration_ms: 93000},
                last_tool_name: "Bash"});
      await sleep(900);
      document.querySelector(".pulse-tasks:not([hidden])")?.click();
      await sleep(300);
    }
    if (SCENE === "marks") {
      // A still picture cannot hover: show the pinned answer's strip and the
      // rail's list the way a pointer resting on them would.
      const css = document.createElement("style");
      css.textContent = '.msg[data-uuid="a-t11"] .msg-acts { opacity: 1 !important; visibility: visible !important; }'
        + ' .pin-list { display: block !important; }';
      document.head.append(css);
      await sleep(200);
      document.querySelector('.msg[data-uuid="a-t11"]')?.dispatchEvent(new Event("mouseenter"));
    }
    if (SCENE === "fold-open") {
      // The settled turn's fold, opened: its steps in the column's rhythm.
      document.querySelector(".turn-fold > summary")?.click();
      await sleep(200);
    }
    if (SCENE === "fold-end") {
      // A turn the person stopped, then one that failed: the stop and the
      // error rows stay under the answer, outside the fold.
      ev("t1", {type: "wrapper", subtype: "user_echo", uuid: "u-s",
                text: "همهٔ تست‌ها را اجرا کن."});
      say("t1", [{type: "text", text: "اول تست‌های واحد را اجرا می‌کنم."}]);
      say("t1", [{type: "tool_use", id: "bs1", name: "Bash", input: {
        command: "python -m pytest -q", description: "Run the unit tests"}}]);
      ev("t1", {type: "user", message: {content: [{type: "tool_result", tool_use_id: "bs1", content: "12 passed"}]}});
      say("t1", [{type: "text", text: "تست‌های واحد قبول شدند؛ حالا تست‌های یکپارچه."}]);
      ev("t1", {type: "result", subtype: "error_during_execution", is_error: true,
                terminal_reason: "aborted_streaming", duration_ms: 8000});
      ev("t1", {type: "command_lifecycle", command_uuid: "u-s", state: "completed"});
      ev("t1", {type: "wrapper", subtype: "user_echo", uuid: "u-e",
                text: "دوباره امتحان کن."});
      say("t1", [{type: "tool_use", id: "bs2", name: "Bash", input: {
        command: "python -m pytest -q tests/integration", description: "Run the integration tests"}}]);
      ev("t1", {type: "user", message: {content: [{type: "tool_result", tool_use_id: "bs2", content: "ok"}]}});
      say("t1", [{type: "text", text: "نتیجه را خلاصه می‌کنم."}]);
      ev("t1", {type: "result", subtype: "success", is_error: true,
                result: "API Error: overloaded", duration_ms: 9000});
      ev("t1", {type: "command_lifecycle", command_uuid: "u-e", state: "completed"});
    }
    if (SCENE === "perm-note") {
      // A shell request with its details and its note box both opened.
      ev("t1", {type: "wrapper", subtype: "user_echo", uuid: "u-pn",
                text: "پوشهٔ build را پاک کن و دوباره بساز."});
      say("t1", [{type: "tool_use", id: "bn1", name: "Bash", input: {
        command: "Remove-Item -Recurse -Force .\\build; npm run build",
        description: "Delete the build folder and rebuild"}}]);
      ev("t1", {type: "wrapper", subtype: "permission_request", request_id: "rn1",
                tool_name: "Bash", tool_use_id: "bn1", tool_input: {
                  command: "Remove-Item -Recurse -Force .\\build; npm run build",
                  description: "Delete the build folder and rebuild"}});
      await sleep(150);
      document.querySelector(".cell .perm .perm-more")?.click();
      document.querySelector(".cell .perm .perm-note")?.click();
      await sleep(150);
    }
    if (SCENE === "permission") {
      ev("t1", {type: "wrapper", subtype: "user_echo", uuid: "u-p",
                text: "همین را برای نسخهٔ وب هم انجام بده."});
      say("t1", [{type: "tool_use", id: "w1", name: "Write", input: {
        file_path: "D:\\projects\\ClaudeCodePersianPort\\static\\strings.fa.js",
        content: "window.FA = {\n  phIdle: \"پیام خود را بنویسید\",\n};\n"}}]);
      ev("t1", {type: "wrapper", subtype: "permission_request", request_id: "r1",
                tool_name: "Write", tool_use_id: "w1", tool_input: {
                  file_path: "D:\\projects\\ClaudeCodePersianPort\\static\\strings.fa.js",
                  content: "window.FA = {\n  phIdle: \"پیام خود را بنویسید\",\n};\n"}});
    }
    return;
  }
  if (SCENE === "beforeafter") {
    // The launch clip's "after" half: the question and the CLI's own answer
    // from the 2026-10-05 before/after capture (docs/launch/before-after.png),
    // re-drawn by the shipping renderer so the clip shows the current design.
    const baTab = {...TABS[0], title: "رنگ دکمهٔ ذخیره"};
    useTabs([baTab], "t1");
    APP.applyTabs({tabs: [baTab], active: "t1"});
    await sleep(60);
    status("t1", TABS[0].cwd);
    ev("t1", {type: "wrapper", subtype: "user_echo", uuid: "u-ba",
              timestamp: new Date(Date.now() - 60e3).toISOString(), text:
      "در یک پاراگراف کوتاه فارسی توضیح بده که اگر فایل D:\\projects\\app\\style.css را عوض کنی، " +
      "رنگ دکمهٔ «ذخیره» در صفحهٔ settings.html چطور تغییر می‌کند. از هیچ ابزاری استفاده نکن، فقط جواب بده."});
    ev("t1", {type: "assistant", uuid: "a-ba", timestamp: new Date(Date.now() - 50e3).toISOString(),
              message: {content: [{type: "text", text:
      "فایل‌ها را ندیده‌ام، پس جواب شرطی است.\n\n" +
      "صفحه باید این فایل را با تگ لینک بارگذاری کند:\n\n" +
      "- `<link rel=\"stylesheet\" href=\"style.css\">`\n\n" +
      "بعد از آن، اگر در این فایل رنگ قاعده‌ای را که به کلاس یا شناسهٔ دکمهٔ «ذخیره» اشاره می‌کند عوض کنی، " +
      "با بارگذاری دوبارهٔ صفحه رنگ دکمه هم عوض می‌شود. این ویژگی‌ها رنگ را تعیین می‌کنند:\n\n" +
      "- `background-color`\n- `color`\n\n" +
      "در سه حالت تغییر تو دیده نمی‌شود: قاعده‌ای با انتخابگر دقیق‌تر وجود داشته باشد، رنگ به‌صورت درون‌خطی " +
      "روی خود دکمه نوشته شده باشد، یا فایل دیگری بعد از این فایل بارگذاری شود و همان ویژگی را دوباره تعیین کند. " +
      "همین اتفاق وقتی هم می‌افتد که قاعدهٔ دیگری این علامت را داشته باشد:\n\n" +
      "- `!important`\n\n" +
      "ممکن است مرورگر هنوز نسخهٔ قبلی را از حافظهٔ موقت نشان دهد. برای دیدن تغییر، صفحه را کامل دوباره بارگذاری کن:\n\n" +
      "- `Ctrl+F5`"}]}});
    ev("t1", {type: "result", subtype: "success", is_error: false, duration_ms: 9000, total_cost_usd: 0.05});
    ev("t1", {type: "command_lifecycle", command_uuid: "u-ba", state: "completed"});
    await sleep(200);
    document.querySelector(".log")?.scrollTo(0, 0);
    return;
  }
  if (SCENE === "lw0") {
    // pcg-lw0: a turn sent with an image, its always-on action row, a long
    // message folded behind «بیشتر», and a change row opened beside the log.
    useTabs([TABS[0]], "t1");
    APP.applyTabs({tabs: [TABS[0]], active: "t1"});
    await sleep(60);
    status("t1", TABS[0].cwd);
    const c = document.createElement("canvas");
    c.width = 320; c.height = 200;
    const g = c.getContext("2d");
    const grad = g.createLinearGradient(0, 0, 320, 200);
    grad.addColorStop(0, "#d97757"); grad.addColorStop(1, "#2b2b2b");
    g.fillStyle = grad; g.fillRect(0, 0, 320, 200);
    ev("t1", {type: "user", uuid: "u-img", timestamp: new Date(Date.now() - 6e5).toISOString(),
              message: {content: [
                {type: "image", source: {type: "base64", media_type: "image/png",
                                         data: c.toDataURL("image/png").split(",")[1]}},
                {type: "text", text: "این صفحه در عرض کم به هم می‌ریزد؛ ببین چرا."}]}});
    turn("t1", 1);
    ev("t1", {type: "result", subtype: "success", is_error: false, duration_ms: 42000});
    ev("t1", {type: "command_lifecycle", command_uuid: "u-t11", state: "completed"});
    ev("t1", {type: "wrapper", subtype: "user_echo", uuid: "u-long",
              text: Array.from({length: 22}, (_, i) => "سطر " + (i + 1) + " از یک پیام بلند که کاربر چسبانده است.").join("\n")});
    ev("t1", {type: "result", subtype: "success", is_error: false, duration_ms: 1000});
    ev("t1", {type: "command_lifecycle", command_uuid: "u-long", state: "completed"});
    await sleep(120);
    document.querySelector("#grid .cell .change-row")?.click();
    await sleep(200);
    return;
  }
  if (SCENE === "undo") {
    // The change card's «برگرداندن تغییرها», asked: the CLI's dry-run list
    // and the two buttons (marks.js undoRow).
    useTabs([TABS[0]], "t1");
    APP.applyTabs({tabs: [TABS[0]], active: "t1"});
    await sleep(60);
    status("t1", TABS[0].cwd);
    turn("t1", 1);
    ev("t1", {type: "result", subtype: "success", is_error: false, duration_ms: 42000});
    ev("t1", {type: "command_lifecycle", command_uuid: "u-t11", state: "completed"});
    await sleep(120);
    const real = window.fetch;
    window.fetch = (url, opts) => {
      if (!String(url).startsWith("/api/changes/undo")) return real(url, opts);
      return Promise.resolve(new Response(JSON.stringify({ok: true,
        files: ["C:\\Users\\kar\\site\\static\\strings.fa.js",
                "C:\\Users\\kar\\site\\static\\style.css"]}),
        {headers: {"Content-Type": "application/json"}}));
    };
    document.querySelector("#grid .cell .change-undo-btn")?.click();
    await sleep(200);
    document.querySelector("#grid .cell .change-card")?.scrollIntoView({block: "end"});
    await sleep(80);
    return;
  }
  if (SCENE === "servers" || SCENE === "servers-add") {
    useTabs([TABS[0]], "t1");
    APP.applyTabs({tabs: [TABS[0]], active: "t1"});
    await sleep(60);
    status("t1", TABS[0].cwd);
    await openServers();
    await sleep(300);
    if (SCENE === "servers-add") {
      [...document.querySelectorAll("#servers menu button")].at(-1).click();
      await sleep(100);
    }
    return;
  }
  if (SCENE === "accounts" || SCENE === "wall") {
    // pcg-6ml: /login with two other accounts (one run out), and a live usage
    // wall offering the usable one.
    useTabs([TABS[0]], "t1");
    APP.applyTabs({tabs: [TABS[0]], active: "t1"});
    await sleep(60);
    status("t1", TABS[0].cwd);
    turn("t1", 1);
    if (SCENE === "accounts") {
      ev("t1", {type: "result", subtype: "success", is_error: false, duration_ms: 42000});
      ev("t1", {type: "command_lifecycle", command_uuid: "u-t11", state: "completed"});
      await openLogin();
    } else {
      ev("t1", {type: "rate_limit_event", rate_limit_info: {status: "rejected",
                resetsAt: Math.floor(Date.now() / 1000) + 7200, rateLimitType: "five_hour"}});
      ev("t1", {type: "assistant", message: {model: "<synthetic>", content: [
        {type: "text", text: "You've hit your limit · resets 3:46pm (Asia/Tehran)"}]}});
      ev("t1", {type: "wrapper", subtype: "auto_resume", state: "armed",
                at: Math.floor(Date.now() / 1000) + 7200});
    }
    await sleep(300);
    return;
  }
  if (SCENE === "audit" || SCENE === "ctx" || SCENE === "idle") {
    // audit: what «تأیید همه» approved, the list beside the transcript.
    // ctx / idle: the notice above the prompt at 90 % context, and after an
    // hour away.
    useTabs([TABS[0]], "t1");
    APP.applyTabs({tabs: [TABS[0]], active: "t1"});
    await sleep(60);
    status("t1", TABS[0].cwd);
    turn("t1", 1);
    ev("t1", {type: "result", subtype: "success", is_error: false, duration_ms: 42000});
    ev("t1", {type: "command_lifecycle", command_uuid: "u-t11", state: "completed"});
    await sleep(120);
    const cell = APP.cells[0];
    if (SCENE === "audit") {
      const now = Date.now() / 1000;
      const done = [["Write", "D:\\projects\\ClaudeCodePersianPort\\static\\strings.fa.js", "posture"],
                    ["Bash", "python persian-claude-gui\\run_spec_test.py", "posture"],
                    ["Edit", "D:\\projects\\ClaudeCodePersianPort\\static-terminal\\js\\controls.js", "remembered"],
                    ["WebFetch", "https://code.claude.com/docs/en/settings", "posture"]];
      ev("t1", {type: "wrapper", subtype: "posture", posture: "autoApprove", auto_count: done.length});
      done.forEach(([tool, target, why], i) => ev("t1", {type: "wrapper", subtype: "permission_resolved",
        request_id: "ra" + i, tool_use_id: "ua" + i, decision: "allow", auto: true,
        auto_count: i + 1, tool_name: tool, why, target, at: now - (done.length - i) * 240}));
      await sleep(60);
      cell.controls.openAuditList();
    } else if (SCENE === "ctx") {
      cell.composer.noteContext(90);
    } else {
      cell.composer.setBusy(true); cell.composer.setBusy(false);
      cell.composer.checkIdle(Date.now() + 2 * 3600e3);
    }
    await sleep(200);
    return;
  }
  if (SCENE === "panes3") {
    const three = TABS.slice(0, 3);
    useTabs(three, "t1");
    APP.setSplit(3);
    APP.applyTabs({tabs: three, active: "t1"});
    for (let i = 1; i < 3; i++) { APP.focusCell(i); APP.applySwitch(three[i].tab); }
    APP.focusCell(0);
    await sleep(60);
    for (const t of three) status(t.tab, t.cwd);
    turn("t1", 1);
    turn("t2", 1);
    ev("t2", {type: "result", subtype: "success", is_error: false, duration_ms: 8000});
    ev("t2", {type: "command_lifecycle", command_uuid: "u-t21", state: "completed"});
    turn("t3", 1);
    ev("t3", {type: "result", subtype: "success", is_error: false, duration_ms: 8000});
    ev("t3", {type: "command_lifecycle", command_uuid: "u-t31", state: "completed"});
    return;
  }
  if (SCENE === "changes") {
    useTabs([TABS[0]], "t1");
    APP.applyTabs({tabs: [TABS[0]], active: "t1"});
    await sleep(60);
    status("t1", TABS[0].cwd);
    turn("t1", 1);
    const real = window.fetch;
    window.fetch = (url, opts) => {
      const u = String(url);
      if (!u.startsWith("/api/changes")) return real(url, opts);
      const file = new URL(u, location.href).searchParams.get("file");
      const body = file
        ? {state: "ok", path: file, diff: "--- a/x\n+++ b/x\n@@ -12,3 +12,4 @@\n" +
           "   phBusy: \"در حال کار\",\n-  hintZwnj: \"نیم‌فاصله: Shift+Space\",\n" +
           "+  phIdle: \"پیام خود را بنویسید — نیم‌فاصله: Shift+Space\",\n" +
           "+  sendFailedRestored: \"ارسال نشد — متن به جعبهٔ پیام برگشت\",\n" +
           "   sendFailed: \"ارسال ناموفق بود\",\n"}
        : {state: "ok", root: "D:/projects/ClaudeCodePersianPort", files: [
            {path: "static-terminal/strings.fa.js", status: "M", add: 2, del: 1},
            {path: "static-terminal/js/render.js", status: "M", add: 48, del: 12},
            {path: "wiki/یادداشت‌های طراحی.md", status: "?", add: 31, del: 0},
            {path: "static-terminal/style.css", status: "M", add: 120, del: 4}]};
      return Promise.resolve(new Response(JSON.stringify(body),
        {headers: {"Content-Type": "application/json"}}));
    };
    APP.cells[0].changes.open();
    await sleep(120);
    document.querySelector(".ch-file").open = true;
    return;
  }
  if (SCENE === "activity") {
    // The Activity panel (js/activity.js), opened the way a person does: Alt+A.
    useTabs([TABS[0]], "t1");
    APP.applyTabs({tabs: [TABS[0]], active: "t1"});
    await sleep(60);
    status("t1", TABS[0].cwd);
    turn("t1", 1);
    const real = window.fetch;
    window.fetch = (url, opts) => {
      const u = String(url);
      if (!u.startsWith("/api/changes")) return real(url, opts);
      const body = {state: "ok", count: 4, branch: "redesign/vscode-webview", add: 211, del: 18};
      return Promise.resolve(new Response(JSON.stringify(body),
        {headers: {"Content-Type": "application/json"}}));
    };
    document.dispatchEvent(new KeyboardEvent("keydown",
      {altKey: true, code: "KeyA", key: "a", bubbles: true}));
    await sleep(120);
    return;
  }
  if (SCENE === "sidepanel") {
    // The side panel (js/sidepanel.js) on its «گفتگوی فرعی» tab: one saved
    // side chat with two exchanges. Opened the way a person does: Alt+.
    useTabs([TABS[0]], "t1");
    APP.applyTabs({tabs: [TABS[0]], active: "t1"});
    await sleep(60);
    status("t1", TABS[0].cwd);
    turn("t1", 1);
    const real = window.fetch;
    window.fetch = (url, opts) => {
      const u = String(url);
      if (u.startsWith("/api/sidechats")) return Promise.resolve(new Response(JSON.stringify({chats: [
        {id: "c1", title: "چرا نوار وضعیت دو خط شد؟", created: Date.now() / 1000 - 600, items: [
          {q: "چرا نوار وضعیت دو خط شد؟", a: "چون `setStatus()` برای مدل و سطح اجازه دو ردیف جدا می‌سازد.", ts: Date.now() / 1000 - 600},
          {q: "یک ردیفش کنیم چیزی خراب می‌شود؟", a: "نه؛ فقط تست چیدمان باید دوباره اجرا شود.", ts: Date.now() / 1000 - 540}]}]}),
        {headers: {"Content-Type": "application/json"}}));
      return real(url, opts);
    };
    document.dispatchEvent(new KeyboardEvent("keydown",
      {altKey: true, code: "Period", key: ".", bubbles: true}));
    await sleep(150);
    document.getElementById("sp-tab-side")?.click();
    await sleep(200);
    return;
  }
  if (SCENE === "outputs" || SCENE === "outputs-md") {
    // The side panel's «خروجی‌ها» (codex-blend phase 4): three files this
    // conversation wrote, one gone; then a markdown one previewed.
    useTabs([TABS[0]], "t1");
    APP.applyTabs({tabs: [TABS[0]], active: "t1"});
    await sleep(60);
    status("t1", TABS[0].cwd);
    turn("t1", 1);
    const dir = "D:\\projects\\ClaudeCodePersianPort\\docs";
    const real = window.fetch;
    window.fetch = (url, opts) => {
      const u = String(url);
      const reply = (body, type = "application/json") => Promise.resolve(new Response(
        typeof body === "string" ? body : JSON.stringify(body), {headers: {"Content-Type": type}}));
      if (u.startsWith("/api/outputs")) return reply({files: [
        {path: dir + "\\گزارش-هفتگی.md", name: "گزارش-هفتگی.md", dir, exists: true, size: 2310, kind: "text"},
        {path: dir + "\\chart.png", name: "chart.png", dir, exists: true, size: 48211, kind: "image"},
        {path: dir + "\\old-notes.txt", name: "old-notes.txt", dir, exists: false, size: 0, kind: "text"}]});
      if (u.startsWith("/api/output?")) return reply(
        "# گزارش هفتگی\n\nاین هفته **نوار وضعیت** یک‌خطی شد و فایل `strings.fa.js` تغییر کرد.\n\n- تست چیدمان: پاس\n- تست مقیاس: پاس\n",
        "text/plain; charset=utf-8");
      return real(url, opts);
    };
    document.dispatchEvent(new KeyboardEvent("keydown",
      {altKey: true, code: "Period", key: ".", bubbles: true}));
    await sleep(150);
    document.getElementById("sp-tab-outputs")?.click();
    await sleep(250);
    if (SCENE === "outputs-md") {
      document.querySelector(".out-row")?.click();
      await sleep(250);
    }
    return;
  }
  if (["suggest", "goal", "review", "compare", "broadcast", "update"].includes(SCENE)) {
    // 1.19.0: the guess, the goal card, the edit review, the picture slider,
    // recording mode and the update card, each over the same conversation.
    useTabs([TABS[0]], "t1");
    const real = window.fetch;
    const reply = (body) => Promise.resolve(new Response(JSON.stringify(body),
      {headers: {"Content-Type": "application/json"}}));
    window.fetch = (url, opts) => {
      const u = String(url);
      if (u.startsWith("/api/goal")) return reply({goal: SCENE !== "goal" ? null : {state: "active", checks: 3,
        condition: "همهٔ تست‌های پوشهٔ tests سبز شوند و فایل README.md به‌روز باشد",
        reason: "دو تست در test_layout.py هنوز قرمز است و بخش نصب در README.md تغییری نکرده است."}});
      if (u.startsWith("/api/update")) return reply({supported: true, current: "1.19.0", phase: "idle", error: "",
        progress: 0, checkedAt: 1, available: "1.20.0", setup: false, page: "https://github.com/",
        notes: ["گفتگوی صوتی فارسی", "جستجوی سریع‌تر در گفتگوهای قدیمی"]});
      if (u.startsWith("/api/changes?")) return reply({state: "ok", root: "D:/projects/site", files: [
        {path: "assets/logo.png", status: "M", add: 0, del: 0},
        {path: "static/style.css", status: "M", add: 12, del: 4}]});
      return real(url, opts);
    };
    APP.applyTabs({tabs: [TABS[0]], active: "t1"});
    await sleep(60);
    status("t1", TABS[0].cwd);
    turn("t1", 1);
    ev("t1", {type: "result", subtype: "success", is_error: false, duration_ms: 42000});
    ev("t1", {type: "command_lifecycle", command_uuid: "u-t11", state: "completed"});
    await sleep(120);
    const cell = document.querySelector("#grid .cell");
    if (SCENE === "suggest") ev("t1", {type: "prompt_suggestion", suggestion: "حالا برای همین تغییر یک تست هم بنویس."});
    if (SCENE === "review") cell.querySelector(".change-review")?.click();
    if (SCENE === "update") {
      document.body.removeAttribute("data-render-only");
      (await import("./js/update.js")).initUpdate();
    }
    if (SCENE === "broadcast") {
      ev("t1", {type: "assistant", uuid: "a-bc", message: {content: [{type: "text", text:
        "به `ali.rezaei@example.com` فرستادم. سرور `185.12.40.9` است و کلید `sk-ant-api03-Qm3xT9vLr2` در فایل `C:\\Users\\Lion\\app\\.env` نوشته شده."}]}});
      (await import("./js/settings.js")).setSetting("privacy.broadcast", true);
    }
    if (SCENE === "compare") {
      const src = Object.getOwnPropertyDescriptor(HTMLImageElement.prototype, "src");
      Object.defineProperty(HTMLImageElement.prototype, "src", {configurable: true, get: src.get, set(v) {
        const [bg, fg, r] = v.includes("which=before") ? ["#20445c", "#e8b04b", 60] : ["#5c2031", "#f3f1ea", 90];
        src.set.call(this, !v.includes("image-version") ? v : "data:image/svg+xml," + encodeURIComponent(
          `<svg xmlns="http://www.w3.org/2000/svg" width="640" height="320"><rect width="640" height="320" fill="${bg}"/><circle cx="320" cy="160" r="${r}" fill="${fg}"/></svg>`));
      }});
      APP.cells[0].changes.open();
      await sleep(120);
      document.querySelector(".ch-group:not([open])")?.setAttribute("open", "");
      document.querySelector(".ch-file").open = true;
    }
    await sleep(250);
    return;
  }
  if (SCENE === "heartbeat") {
    // The usage heartbeat's one-time notice (js/heartbeat.js), over a conversation.
    useTabs([TABS[0]], "t1");
    APP.applyTabs({tabs: [TABS[0]], active: "t1"});
    await sleep(60);
    status("t1", TABS[0].cwd);
    turn("t1", 1);
    const real = window.fetch;
    window.fetch = (url, opts) => String(url).startsWith("/api/heartbeat")
      ? Promise.resolve(new Response(JSON.stringify({active: true, on: true, noticeSeen: false}),
          {headers: {"Content-Type": "application/json"}}))
      : real(url, opts);
    (await import("./js/heartbeat.js")).initHeartbeatNotice();
    await sleep(250);
    return;
  }
  if (SCENE === "settings" || SCENE === "shortcuts") {
    useTabs([TABS[0]], "t1");
    APP.applyTabs({tabs: [TABS[0]], active: "t1"});
    await sleep(60);
    status("t1", TABS[0].cwd);
    document.dispatchEvent(new KeyboardEvent("keydown", {ctrlKey: true,
      code: SCENE === "settings" ? "Comma" : "Slash", key: "/", bubbles: true}));
    await sleep(200);
    return;
  }
  if (SCENE === "quickopen") {
    useTabs([TABS[0]], "t1");
    APP.applyTabs({tabs: [TABS[0]], active: "t1"});
    await sleep(400);
    document.dispatchEvent(new KeyboardEvent("keydown",
      {ctrlKey: true, code: "KeyK", key: "k", bubbles: true}));
    await sleep(200);
    return;
  }
  if (SCENE === "acctmenu") {
    // The foot's account row and the menu it opens (codex-blend phase 2).
    useTabs([TABS[0]], "t1");
    APP.applyTabs({tabs: [TABS[0]], active: "t1"});
    await sleep(500);
    document.getElementById("side-account")?.click();
    await sleep(300);
    return;
  }
  if (SCENE === "sessmenu") {
    // A conversation row's «…» menu: P / U / R / C / M one-letter keys.
    useTabs([TABS[0]], "t1");
    APP.applyTabs({tabs: [TABS[0]], active: "t1"});
    await sleep(500);
    document.querySelector(".proj-sessions li .kebab-btn")?.click();
    await sleep(200);
    return;
  }
  if (SCENE === "bar-style") {
    // Before the first message: the mode menu's style row opens the list.
    useTabs([TABS[0]], "t1");
    APP.applyTabs({tabs: [TABS[0]], active: "t1"});
    await sleep(60);
    status("t1", TABS[0].cwd);
    await sleep(120);
    document.querySelector("#grid .cell .posture-chip")?.click();
    await sleep(120);
    document.querySelector(".bar-pop .bar-foot")?.click();
    await sleep(200);
    return;
  }
  if (SCENE.startsWith("bar-")) {
    useTabs([TABS[0]], "t1");
    APP.applyTabs({tabs: [TABS[0]], active: "t1"});
    await sleep(60);
    status("t1", TABS[0].cwd);
    turn("t1", 1);
    ev("t1", {type: "result", subtype: "success", is_error: false, duration_ms: 42000});
    ev("t1", {type: "command_lifecycle", command_uuid: "u-t11", state: "completed"});
    // A reply that wrote the 1h prompt cache two minutes ago: the clock chip.
    ev("t1", {type: "assistant", timestamp: new Date(Date.now() - 120e3).toISOString(),
              message: {id: "m-cache", role: "assistant", content: [],
                        usage: {input_tokens: 4, cache_read_input_tokens: 0,
                                cache_creation_input_tokens: 9000,
                                cache_creation: {ephemeral_1h_input_tokens: 9000}}}});
    await sleep(120);
    const cls = {"bar-model": "model-chip", "bar-slash": "bar-slash-btn", "bar-mode": "posture-chip",
                 "bar-usage": "bar-ring", "bar-plus": "bar-plus-btn",
                 "bar-switch": "model-chip"}[SCENE];
    document.querySelector("#grid .cell ." + cls)?.click();
    await sleep(200);
    // Mid-conversation, another model asks first.
    if (SCENE === "bar-switch") {
      document.querySelector('.bar-pop .bar-row[data-key="claude-fable-5-1"]')?.click();
      await sleep(200);
    }
    return;
  }
  if (SCENE === "queue") {
    useTabs([TABS[0]], "t1");
    APP.applyTabs({tabs: [TABS[0]], active: "t1"});
    await sleep(60);
    status("t1", TABS[0].cwd);
    turn("t1", 1);
    ev("t1", {type: "wrapper", subtype: "user_echo", uuid: "q1",
              text: "بعدش تست‌ها را هم دوباره اجرا کن"});
    ev("t1", {type: "wrapper", subtype: "user_echo", uuid: "q2",
              text: "and update the changelog when you are done"});
    return;
  }
  if (SCENE === "layout") {
    useTabs(TABS, "t1");
    APP.applyTabs({tabs: TABS, active: "t1"});
    await sleep(60);
    for (const t of TABS) status(t.tab, t.cwd);
    await sleep(400);     // the refreshed /api/tabs lands first, as in the bell scene
    // Split view (wiki/codex-blend-redesign.md): a sidebar row dragged over the
    // stage. A synthetic drag carries no DataTransfer, so the overlay is drawn
    // by its class - what the eye checks is the overlay, not the drag.
    document.getElementById("stage").classList.add("drop-beside");
    await sleep(120);
    return;
  }
  if (SCENE === "bell") {
    useTabs(TABS, "t1");
    APP.applyTabs({tabs: TABS, active: "t1"});
    await sleep(60);
    for (const t of TABS) status(t.tab, t.cwd);
    turn("t1", 1);
    ev("t2", {type: "result", subtype: "success", is_error: false, duration_ms: 8000});
    ev("t3", {type: "result", subtype: "success", is_error: true,
              result: "API Error: overloaded", duration_ms: 9000});
    ev("t4", {type: "wrapper", subtype: "permission_request", request_id: "r4",
              tool_name: "Bash", tool_use_id: "b4", tool_input: {command: "npm run build"}});
    await sleep(400);     // the session titles arrive with /api/projects
    document.getElementById("btn-bell").click();
    return;
  }
  if (SCENE === "bell-empty") {
    // The «اولویت» view with nothing wanting you: its empty state.
    useTabs(TABS, "t1");
    APP.applyTabs({tabs: TABS, active: "t1"});
    await sleep(400);
    document.getElementById("btn-bell").click();
    return;
  }
  if (SCENE === "question" || SCENE === "panes6") {
    // The two blocking dialogs, at one pane and at four (pcg-rf8: they must read
    // at a glance in EVERY layout, without scrolling).
    const SIX = [...TABS,
      {tab: "t5", title: "ترجمهٔ راهنما", cwd: "D:\\projects\\docs", session_id: "sess-7", busy: false},
      {tab: "t6", title: "fix flaky upload test", cwd: "D:\\projects\\api-server", session_id: "sess-8", busy: false}];
    const list = SCENE === "question" ? [TABS[0]] : SIX;
    useTabs(list, "t1");
    // Six open, four on screen (split view's cap); two wait in the sidebar.
    const shown = Math.min(list.length, 4);
    if (shown > 1) APP.setSplit(shown);
    APP.applyTabs({tabs: list, active: "t1"});
    for (let i = 1; i < shown; i++) { APP.focusCell(i); APP.applySwitch(list[i].tab); }
    APP.focusCell(0);
    await sleep(60);
    for (const t of list) { status(t.tab, t.cwd); turn(t.tab, 1); }
    const ask = {type: "wrapper", subtype: "permission_request", request_id: "rq",
      tool_name: "AskUserQuestion", tool_use_id: "aq", tool_input: {questions: [
        {question: "مرجع اصلی طراحی دوباره کدام باشد؟", header: "مرجع", multiSelect: false,
         options: [
           {label: "افزونهٔ ویژوال‌استودیو (پیشنهادی)", description: "فایل ظاهرش روی سیستم نصب است و اندازه‌ها دقیق خوانده می‌شود"},
           {label: "سایت کلاد کد", description: "فقط از روی عکس صفحه"},
           {label: "هر دو", description: "پایه از افزونه، کمبودها از سایت"}]},
        {question: "طراحی دوباره روی کدام نسخه اعمال شود؟", header: "نسخه", multiSelect: false,
         options: [{label: "فقط ترمینال", description: "همان که چیدمان چندتایی دارد"},
                   {label: "هر دو نسخه", description: "نسخهٔ وب هم عوض می‌شود"}]}]}};
    if (SCENE === "question") {
      ev("t1", ask);
    } else {
      ev("t1", {type: "wrapper", subtype: "permission_request", request_id: "rb",
                tool_name: "Bash", tool_use_id: "b1",
                tool_input: {command: "npm run build && npm test -- --runInBand",
                             description: "Build and run the test suite"}});
      ev("t2", {...ask, request_id: "rq2"});
      ev("t3", {type: "wrapper", subtype: "permission_request", request_id: "rw",
                tool_name: "Write", tool_use_id: "w3", tool_input: {
                  file_path: "D:\\projects\\api-server\\src\\limits.ts",
                  content: "export const LIMIT = 60;\nexport const WINDOW_MS = 60_000;\n"}});
    }
    return;
  }
  if (SCENE === "panes4") {
    useTabs(TABS, "t1");
    APP.setSplit(4);
    APP.applyTabs({tabs: TABS, active: "t1"});
    for (let i = 1; i < 4; i++) { APP.focusCell(i); APP.applySwitch(TABS[i].tab); }
    APP.focusCell(0);
    await sleep(60);
    for (const t of TABS) status(t.tab, t.cwd);
    turn("t1", 1);                                  // t1: running (ledger open)
    turn("t2", 1);                                  // t2: waiting on a person
    ev("t2", {type: "wrapper", subtype: "permission_request", request_id: "r2",
              tool_name: "Bash", tool_use_id: "b2x",
              tool_input: {command: "npm run build"}});
    turn("t3", 1);                                  // t3: failed
    ev("t3", {type: "result", subtype: "success", is_error: true,
              result: "API Error: overloaded", duration_ms: 9000});
    ev("t3", {type: "command_lifecycle", command_uuid: "u-t31", state: "completed"});
    ev("t4", {type: "wrapper", subtype: "user_echo", uuid: "u-t4",
              text: "جمع ستون هزینه را حساب کن."});   // t4: idle, settled
    say("t4", [{type: "text", text: "جمع ستون «هزینه» **۴۸٬۲۰۰٬۰۰۰ ریال** است."}]);
    ev("t4", {type: "result", subtype: "success", is_error: false, duration_ms: 3000});
    ev("t4", {type: "command_lifecycle", command_uuid: "u-t4", state: "completed"});
  }
}

(async () => {
  try { await run(); } catch (err) {
    document.title = "SCENE ERROR " + err;
    console.error(err);
  }
  await sleep(400);
  document.documentElement.dataset.sceneDone = "1";   // audit_ui.py waits on this
})();
</script>
"""


def write_probe(now: float) -> None:
    page = (STATIC / "index.html").read_text(encoding="utf-8")
    # The edition's real title and version: these shots also illustrate the
    # README, where «v0.0.0» in the footer would be a claim about nothing.
    _folder, title, version = EDITIONS[EDITION]
    page = page.replace("{{VERSION}}", version).replace("{{TITLE}}", title)
    marker = '<body class="app">'
    if marker not in page:
        sys.exit("index.html no longer opens with " + marker)
    # SHOT_ZOOM=1.25 renders the set in prefs.js's CSS zoom mode at that level
    # (BRIDGEMIND-PORT.md §D13 / M4): what the window would look like if the
    # Windows measurement picks CSS zoom over Edge's own.
    zoom = os.environ.get("SHOT_ZOOM", "")
    zoom_js = (f'<script>document.documentElement.dataset.zoomMode = "css";'
               f'try {{ sessionStorage.setItem("pcg.zoom", {float(zoom)!r}); }} catch (e) {{}}'
               f'</script>') if zoom else ""
    page = page.replace(marker, marker + NO_SSE + zoom_js + stub_script(now), 1)
    # The style menu draws THIS machine's output-styles.fa.json (what the server
    # sends at spawn), so a longer description in a new dotclaude version is
    # seen in the shot, not hidden behind canned text. No file: a canned list.
    labels = load_style_labels() or FALLBACK_STYLE_LABELS
    scene = SCENE_JS.replace("{{STYLE_LABELS}}", json.dumps(labels, ensure_ascii=False))
    PROBE.write_text(page.replace("</body>", scene + "\n</body>", 1), encoding="utf-8")


def viewport_delta(browser: str) -> int:
    """How much shorter than the window this browser's viewport is IN SCREENSHOT MODE.

    Measured from a screenshot, not from `--dump-dom`: on Windows Edge (2026-10-04)
    `--dump-dom` reports innerHeight 507 for a 600 window while `--screenshot` lays the
    page out at the full 600, so a delta taken from the DOM cropped the composer off
    every shot. The page paints its viewport white on black; the white rows are it.
    """
    with tempfile.TemporaryDirectory() as tmp:
        page, png = Path(tmp) / "vp.html", Path(tmp) / "vp.png"
        page.write_text('<html style="background:#000"><body style="margin:0">'
                        '<div style="height:100vh;background:#fff"></div></body></html>',
                        encoding="utf-8")
        subprocess.run(
            [browser, "--headless=new", "--disable-gpu", "--no-first-run", "--hide-scrollbars",
             f"--user-data-dir={Path(tmp) / 'p'}", "--window-size=200,600",
             f"--screenshot={png}", page.as_uri()],
            capture_output=True, timeout=60)
        rows = png_first_column(png) if png.exists() else []
    white = sum(1 for px in rows if min(px) > 200)
    return max(0, 600 - white) if white else 0


def png_first_column(path: Path) -> list[tuple[int, ...]]:
    """The first pixel of every row of an 8-bit, non-interlaced RGB(A) PNG."""
    data = path.read_bytes()
    chunks, pos = [], 8
    while pos < len(data):
        size = int.from_bytes(data[pos:pos + 4], "big")
        chunks.append((data[pos + 4:pos + 8], data[pos + 8:pos + 8 + size]))
        pos += 12 + size
    ihdr = chunks[0][1]
    width, height = int.from_bytes(ihdr[:4], "big"), int.from_bytes(ihdr[4:8], "big")
    bpp = {2: 3, 6: 4}.get(ihdr[9])
    if ihdr[8] != 8 or ihdr[12] or bpp is None:
        return []
    raw = zlib.decompress(b"".join(body for kind, body in chunks if kind == b"IDAT"))
    stride, prev, out = width * bpp, bytearray(width * bpp), []
    for y in range(height):
        kind, line = raw[y * (stride + 1)], bytearray(raw[y * (stride + 1) + 1:(y + 1) * (stride + 1)])
        for i in range(stride):
            a = line[i - bpp] if i >= bpp else 0
            b, c = prev[i], prev[i - bpp] if i >= bpp else 0
            if kind == 1:
                line[i] = (line[i] + a) & 255
            elif kind == 2:
                line[i] = (line[i] + b) & 255
            elif kind == 3:
                line[i] = (line[i] + (a + b) // 2) & 255
            elif kind == 4:
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                line[i] = (line[i] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
        out.append(tuple(line[:bpp]))
        prev = line
    return out


def _chunk(kind: bytes, body: bytes) -> bytes:
    return (len(body).to_bytes(4, "big") + kind + body
            + zlib.crc32(kind + body).to_bytes(4, "big"))


def crop_png(path: Path, height: int) -> None:
    """Keep the first `height` rows of an 8-bit, non-interlaced PNG."""
    data = path.read_bytes()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        return
    chunks, pos = [], 8
    while pos < len(data):
        size = int.from_bytes(data[pos:pos + 4], "big")
        chunks.append((data[pos + 4:pos + 8], data[pos + 8:pos + 8 + size]))
        pos += 12 + size
    ihdr = chunks[0][1]
    width, old_h = int.from_bytes(ihdr[:4], "big"), int.from_bytes(ihdr[4:8], "big")
    depth, colour, interlace = ihdr[8], ihdr[9], ihdr[12]
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}.get(colour)
    if height >= old_h or interlace or depth != 8 or channels is None:
        return
    stride = 1 + width * channels
    raw = zlib.decompress(b"".join(body for kind, body in chunks if kind == b"IDAT"))
    out = [b"\x89PNG\r\n\x1a\n",
           _chunk(b"IHDR", ihdr[:4] + height.to_bytes(4, "big") + ihdr[8:])]
    out += [_chunk(kind, body) for kind, body in chunks[1:]
            if kind not in (b"IDAT", b"IEND")]
    out += [_chunk(b"IDAT", zlib.compress(raw[:stride * height], 9)), _chunk(b"IEND", b"")]
    path.write_bytes(b"".join(out))


def main() -> int:
    if len(sys.argv) < 2:
        sys.exit(__doc__.split("\n\n")[1])
    label, scenes = sys.argv[1], sys.argv[2:] or list(SCENES)
    unknown = [s for s in scenes if s not in SCENES]
    if unknown:
        sys.exit(f"unknown scene(s) {unknown}; known: {', '.join(SCENES)}")
    browser = find_edge()
    delta = viewport_delta(browser)
    out_dir = OUT_ROOT / label
    out_dir.mkdir(parents=True, exist_ok=True)
    import time
    write_probe(time.time())
    proc, base, token = boot_server(edition=EDITION)
    stop = threading.Event()
    threading.Thread(target=hold_sse, args=(base, token, stop), daemon=True).start()
    written = []
    try:
        for scene in scenes:
            for width, height in SIZES:
                png = out_dir / f"{scene}-{width}x{height}.png"
                with tempfile.TemporaryDirectory() as profile:
                    subprocess.run(
                        [browser, "--headless=new", "--disable-gpu", "--no-first-run",
                         "--hide-scrollbars", f"--user-data-dir={profile}",
                         f"--window-size={width},{height + delta}",
                         "--virtual-time-budget=6000", f"--screenshot={png}",
                         f"{base}/static/{PROBE.name}?t={token}&scene={scene}"],
                        capture_output=True, timeout=180)
                if png.exists():
                    crop_png(png, height)
                    written.append(png)
                else:
                    print(f"  x {png.name}: no file written")
    finally:
        stop.set()
        proc.terminate()
        PROBE.unlink(missing_ok=True)
    for png in written:
        print(f"  {png.relative_to(HERE)}")
    print(f"{len(written)} shots, viewport delta {delta}px")
    return 0 if written else 1


if __name__ == "__main__":
    sys.exit(main())

"""The 1.19.0 features in the shipping page (routes stubbed, no CLI, no login):

  - the CLI's guess at the next message is the prompt's placeholder: Tab or its
    button writes it, Enter alone sends nothing, a turn starting drops it, a
    background conversation keeps its own, the setting switches it off;
  - the goal card (js/goal.js): goal, checks, what is missing; stopping it
    mid-turn sends `/goal clear` and ends the turn; «به هدف رسید» only where
    this window saw it running;
  - «مرور»: a turn's edits one at a time, by button and arrow key;
  - a changed picture under one before/after slider (js/changes.js);
  - recording mode (js/broadcast.js): shapes covered, text untouched, text that
    arrives later too, and all of it off again;
  - the update card (js/update.js): offer, progress, waiting, cancel, failure.

Free: no CLI, no git, no login.

    python persian-claude-gui\\test_features.py
"""

from __future__ import annotations

import os
import sys
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from test_layout import boot_server, find_edge, hold_sse, measure  # noqa: E402

from server import EDITIONS, edition_of  # noqa: E402

EDITION = edition_of(os.environ.get("PCG_UI"))
STATIC = HERE / EDITIONS[EDITION][0]
PROBE = STATIC / "_features_probe.html"

PROBE_JS = r"""
<pre id="probe-out" hidden></pre>
<script type="module">
import { routeEvent, applyTabs, applySwitch, cells } from "/static/js/app.js";
import { setSetting } from "/static/js/settings.js";
import { findPrivate } from "/static/js/broadcast.js";
import { initUpdate, updateRow } from "/static/js/update.js";
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const FA = window.STRINGS;
const posts = [];
const json = (o, status = 200) => new Response(JSON.stringify(o), { status,
  headers: { "Content-Type": "application/json" } });
const svg = (w, h, fill) => new Response(`<svg xmlns="http://www.w3.org/2000/svg" width="${w}" height="${h}"><rect width="100%" height="100%" fill="${fill}"/></svg>`,
  { headers: { "Content-Type": "image/svg+xml" } });
let goal = null;
let up = { supported: true, current: "1.19.0", phase: "idle", error: "", progress: 0, checkedAt: 1,
           available: "1.20.0", notes: ["یک چیز تازه"], setup: false, page: "https://github.com/x" };
const settings = {};
window.fetch = async (url, opts) => {
  const u = String(url);
  const body = opts?.body ? JSON.parse(opts.body) : null;
  if (body) posts.push([u.split("?")[0], body]);
  if (u.startsWith("/api/uisettings")) { if (body) settings[body.key] = body.value; return json({ settings }); }
  if (u.startsWith("/api/goal")) return json({ goal });
  if (u.startsWith("/api/update")) return json(up);
  if (u.startsWith("/api/changes")) return json({ state: "ok", root: "C:/kar", files: [
    { path: "img/logo.png", status: "M", add: 0, del: 0 }, { path: "new.png", status: "?", add: 0, del: 0 }] });
  if (u.startsWith("/api/projects")) return json({ projects: [] });
  return json({ ok: true });
};
const say = (tab, text, uuid) => routeEvent({ tab, type: "wrapper", subtype: "user_echo", uuid, text });
const end = (tab, uuid) => {
  routeEvent({ tab, type: "result", subtype: "success", is_error: false, duration_ms: 900 });
  routeEvent({ tab, type: "command_lifecycle", command_uuid: uuid, state: "completed" });
};
const guess = (tab, suggestion) => routeEvent({ tab, type: "prompt_suggestion", suggestion });

(async () => {
 const out = {};
 try {
  await sleep(200);
  applyTabs({ tabs: [{ tab: "t1", cwd: "C:/kar", session_id: "" }, { tab: "t2", cwd: "C:/kar", session_id: "" }], active: "t1" });
  await sleep(40);
  const cell = document.querySelector("#grid .cell");
  const input = cell.querySelector(".input");
  const key = (k, o = {}, at = input) => { const e = new KeyboardEvent("keydown",
    { key: k, code: k, bubbles: true, cancelable: true, ...o }); at.dispatchEvent(e); return e.defaultPrevented; };
  const messages = () => posts.filter(([u]) => u === "/api/message").map(([, b]) => b.text);

  // --- 1. the guess
  const take = () => cell.querySelector(".sug-take");
  out.tabFree = !key("Tab");
  say("t1", "سلام", "u1"); end("t1", "u1");
  guess("t1", "فهرست خرید را هم بنویس.");
  out.sugShown = input.placeholder === "فهرست خرید را هم بنویس." && input.value === "" && take()?.hidden === false;
  out.sugRtl = getComputedStyle(input).direction;
  guess("t1", "run the tests");
  out.sugLtr = getComputedStyle(input).direction;
  guess("t1", "فهرست خرید را هم بنویس.");
  key("Enter"); await sleep(20);
  out.enterSends = messages().length;
  out.sugTab = key("Tab") && input.value === "فهرست خرید را هم بنویس." && take().hidden;
  input.value = ""; input.dispatchEvent(new Event("input", { bubbles: true }));
  guess("t1", "دوم"); take().click();
  out.sugClick = input.value === "دوم";
  input.value = ""; input.dispatchEvent(new Event("input", { bubbles: true }));
  guess("t1", "کهنه"); say("t1", "کار دیگر", "u2");
  out.sugBusy = input.placeholder; out.faBusy = FA.phBusy;
  end("t1", "u2");
  out.sugAfter = input.placeholder; out.faIdle = FA.phIdle;
  // Another conversation's guess waits for it.
  guess("t2", "برای دومی");
  out.sugOther = input.placeholder === FA.phIdle;
  applySwitch("t2"); await sleep(30);
  out.sugParked = input.placeholder;
  applySwitch("t1"); await sleep(30);
  out.sugBack = input.placeholder === FA.phIdle;
  guess("t1", "سوم"); await setSetting("composer.suggest", false);
  out.sugOff = input.placeholder === FA.phIdle && take().hidden;
  guess("t1", "");

  // --- 2. the goal
  goal = { condition: "همهٔ تست‌ها سبز شوند", state: "active", reason: "دو تست هنوز قرمز است", checks: 2 };
  input.value = "/goal همهٔ تست‌ها سبز شوند"; input.dispatchEvent(new Event("input", { bubbles: true }));
  cell.querySelector(".slash-popup").hidden = true;
  cell.querySelector(".composer").requestSubmit();
  await sleep(1700);
  const strip = () => cell.querySelector(".goal-strip");
  out.goalShown = strip() && !strip().hidden && strip().querySelector(".goal-what").textContent === goal.condition;
  out.goalNote = strip()?.querySelector(".goal-note").textContent;
  out.faNote = FA.goalChecks.replace("{n}", "۲") + " دو تست هنوز قرمز است";
  const mark = posts.length;
  strip()?.querySelector("button").click(); await sleep(60);
  out.goalStop = posts.slice(mark).map(([u, b]) => u + ":" + (b.text ?? "")).join("|");
  goal = { ...goal, state: "met", checks: 3 };
  await sleep(1700);
  out.goalMet = strip().classList.contains("is-met") && strip().textContent.includes(FA.goalMet);
  strip().querySelector("button").click();
  out.goalGone = strip().hidden;
  cells[0].goal.refresh(); await sleep(60);
  out.goalOld = strip().hidden;            // reached, but not seen running any more
  cells[0].composer.setBusy(false);

  // --- 3. the review
  const edit = (id, file, a, b) => ({ type: "tool_use", id, name: "Edit",
    input: { file_path: "C:\\kar\\" + file, old_string: a, new_string: b } });
  say("t1", "ویرایش کن", "u3");
  routeEvent({ tab: "t1", type: "assistant", message: { content: [
    edit("e1", "a.txt", "one", "یک"), edit("e2", "a.txt", "two", "دو"), edit("e3", "b.txt", "three", "سه")] } });
  routeEvent({ tab: "t1", type: "user", message: { content: ["e1", "e2", "e3"].map((id) =>
    ({ type: "tool_result", tool_use_id: id, content: "ok" })) } });
  end("t1", "u3"); await sleep(60);
  const go = [...cell.querySelectorAll(".change-review")].pop();
  out.reviewButton = go?.textContent === FA.reviewStart;
  go?.click(); await sleep(60);
  const side = () => cell.querySelector(".diff-side");
  const at = () => side().querySelector(".diff-side-file").textContent + " " + side().querySelector(".review-count").textContent;
  const [prev, next] = side().querySelectorAll(".review-nav button");
  const walk = [at()];
  const spot = next.getBoundingClientRect().left;
  next.click(); walk.push(at());
  key("ArrowLeft", {}, side()); walk.push(at());
  out.reviewEnd = next.disabled && !prev.disabled && Math.abs(next.getBoundingClientRect().left - spot) < 1;
  out.reviewText = side().querySelector(".diff-side-body").textContent.includes("سه");
  key("ArrowRight", {}, side()); walk.push(at());
  out.reviewWalk = walk.join("|");
  key("Escape", {}, side());
  out.reviewShut = !side();

  // --- 4. the picture
  // An <img> does not go through window.fetch: point it at pictures it can load.
  const real = Object.getOwnPropertyDescriptor(HTMLImageElement.prototype, "src");
  const asked = [];
  Object.defineProperty(HTMLImageElement.prototype, "src", { configurable: true, get: real.get, set(v) {
    asked.push(v);
    real.set.call(this, "data:image/svg+xml," + encodeURIComponent('<svg xmlns="http://www.w3.org/2000/svg" width="400" height="200"><rect width="400" height="200" fill="' + (v.includes("before") ? "red" : "blue") + '"/></svg>'));
  } });
  cells[0].changes.open(); await sleep(80);
  const rows = [...cell.querySelectorAll(".ch-file")];
  rows[0].open = true; rows[1].open = true; await sleep(150);
  const frame = rows[0].querySelector(".cmp-frame"), range = rows[0].querySelector(".cmp-range");
  out.cmpAsked = asked.filter((v) => v.includes("img%2Flogo.png")).map((v) => /which=(\w+)/.exec(v)[1]).sort().join();
  const box = frame.getBoundingClientRect();
  const lineAt = () => (box.right - frame.querySelector(".cmp-line").getBoundingClientRect().right) / box.width;
  out.cmpHalf = Math.abs(lineAt() - 0.5) < 0.02 && box.height > 50;
  range.value = "20"; range.dispatchEvent(new Event("input"));
  out.cmpMove = Math.abs(lineAt() - 0.2) < 0.02;
  // The handle under the finger is where the line is: both count from the right.
  out.cmpDir = getComputedStyle(range).direction;
  out.cmpNew = !rows[1].querySelector(".cmp-frame") && rows[1].textContent.includes(FA.cmpNew);
  Object.defineProperty(HTMLImageElement.prototype, "src", real);
  cells[0].changes.close();

  // --- 5. recording mode
  const cut = (t) => findPrivate(t).map(([a, b]) => t.slice(a, b)).join("|");
  out.shapes = [cut("به ali.r@example.com بفرست"), cut("sk-ant-api03-abcdefghijklmnop"), cut("password: hunter22 و"),
    cut("C:\\Users\\Lion\\app"), cut("سرور 185.12.4.9 و 127.0.0.1"), cut("09123456789"),
    cut("Authorization: Bearer abc.def-ghi123")].join(" # ");
  out.innocent = ["نسخهٔ 1.19.0 منتشر شد", "ساعت 12:30، 2026-12-28", "src/js/app.js:120", "۳ از ۵ تست", "tokens 12345"]
    .map(cut).join("");
  const p = document.createElement("p");
  p.textContent = "ایمیل من a@b.co است"; p.title = "a@b.co";
  document.body.append(p);
  await setSetting("privacy.broadcast", true); await sleep(20);
  const covered = () => [...(CSS.highlights.get("private") ?? [])].map((r) => r.toString());
  out.covered = covered().includes("a@b.co") && p.textContent === "ایمیل من a@b.co است" && !p.title;
  const q = document.createElement("p"); q.textContent = "بعدی c@d.io"; document.body.append(q);
  await Promise.resolve();                  // the observer's own microtask, before any paint
  out.coveredLate = covered().includes("c@d.io");
  q.firstChild.data = "بی‌خطر"; await Promise.resolve();
  out.coveredGone = !covered().includes("c@d.io");
  input.value = "a@b.co"; input.dispatchEvent(new Event("input", { bubbles: true }));
  out.fieldBlur = getComputedStyle(input).filter.includes("blur");
  await setSetting("privacy.broadcast", false); await sleep(20);
  out.uncovered = !CSS.highlights.has("private") && p.title === "a@b.co" && getComputedStyle(input).filter === "none";
  input.value = ""; input.dispatchEvent(new Event("input", { bubbles: true }));

  // --- 6. the update card
  document.body.removeAttribute("data-render-only");
  initUpdate(); await sleep(60);
  document.body.setAttribute("data-render-only", "");
  const card = () => document.querySelector(".up-notice");
  const press = (text) => [...card().querySelectorAll("button")].find((b) => b.textContent === text)?.click();
  out.upOffer = card()?.textContent.includes("۱.۲۰.۰") && card().textContent.includes("یک چیز تازه");
  out.upNothing = !posts.some(([u]) => u.startsWith("/api/update"));
  up = { ...up, phase: "downloading", progress: 40 };
  press(FA.upInstall); await sleep(60);
  out.upBar = card().querySelector("progress")?.value === 40 && card().textContent.includes("۴۰");
  up = { ...up, phase: "waiting" }; await sleep(800);
  out.upWait = card().textContent.includes(FA.upWaitingHint);
  press(FA.upCancel); await sleep(20);
  out.upCancel = posts.some(([u]) => u === "/api/update/cancel");
  up = { ...up, phase: "idle", error: "package" }; await sleep(800);
  out.upFail = card().textContent.includes(FA.upErrors.package);
  press(FA.upLater);
  out.upLater = !card();
  const row = updateRow(); document.body.append(row);
  row.querySelector("button").click(); await sleep(60);
  out.upRow = !row.hidden && row.textContent.includes("۱.۲۰.۰");

  document.getElementById("probe-out").textContent = "PROBE" + JSON.stringify(out) + "ENDPROBE";
 } catch (err) {
  document.getElementById("probe-out").textContent =
    "PROBE" + JSON.stringify({ error: String(err && err.stack || err), partial: out }) + "ENDPROBE";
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
    rows = [
        ("with no guess, Tab still moves the focus", "tabFree", True),
        ("the guess is the placeholder, never the value", "sugShown", True),
        ("a Persian guess reads right to left", "sugRtl", "rtl"),
        ("an English one left to right", "sugLtr", "ltr"),
        ("Enter on it sends nothing", "enterSends", 0),
        ("Tab writes it", "sugTab", True),
        ("so does its button", "sugClick", True),
        ("a turn starting drops it", "sugBusy", m.get("faBusy")),
        ("...and it does not come back after", "sugAfter", m.get("faIdle")),
        ("another conversation's guess is not drawn here", "sugOther", True),
        ("...it waits there", "sugParked", "برای دومی"),
        ("...and stays there", "sugBack", True),
        ("the setting takes it away", "sugOff", True),
        ("`/goal` brings the card up", "goalShown", True),
        ("...with the checks and what is missing", "goalNote", m.get("faNote")),
        ("stopping mid-turn: /goal clear, then the turn ends", "goalStop",
         "/api/message:/goal clear|/api/interrupt:"),
        ("a goal this window saw running is announced when reached", "goalMet", True),
        ("...and goes on «باشه»", "goalGone", True),
        ("...and an old one is not announced again", "goalOld", True),
        ("a turn of several edits offers the review", "reviewButton", True),
        ("it walks every edit in order, by button and by arrow", "reviewWalk",
         "a.txt ۱ از ۳|a.txt ۲ از ۳|b.txt ۳ از ۳|a.txt ۲ از ۳"),
        ("the last one has no next, and the button did not move", "reviewEnd", True),
        ("it draws that edit's own diff", "reviewText", True),
        ("Esc shuts it", "reviewShut", True),
        ("a changed picture asks for both versions", "cmpAsked", "after,before"),
        ("the slider starts in the middle of a real picture", "cmpHalf", True),
        ("...and the line follows it, counted from the right", "cmpMove", True),
        ("...the same way the slider itself runs", "cmpDir", "rtl"),
        ("a new picture is drawn alone", "cmpNew", True),
        ("the private shapes are found, and only the private part", "shapes",
         "ali.r@example.com # sk-ant-api03-abcdefghijklmnop # hunter22 # Lion # 185.12.4.9"
         " # 09123456789 # abc.def-ghi123"),
        ("versions, times, paths and counts are not", "innocent", ""),
        ("recording mode covers it and leaves the text alone", "covered", True),
        ("text that arrives later is covered before it is painted", "coveredLate", True),
        ("...and let go when it is replaced", "coveredGone", True),
        ("a field holding something private is blurred", "fieldBlur", True),
        ("switched off, everything is back", "uncovered", True),
        ("a new version is offered with its notes", "upOffer", True),
        ("...and nothing was asked of the server yet", "upNothing", True),
        ("«نصب کن» shows the download", "upBar", True),
        ("running work is waited for", "upWait", True),
        ("...and the wait can be called off", "upCancel", True),
        ("a failure says why", "upFail", True),
        ("«بعداً» takes the card away", "upLater", True),
        ("the settings row checks on request", "upRow", True),
    ]
    return [(name, m.get(key) == want, "" if m.get(key) == want else f"{m.get(key)!r}")
            for name, key, want in rows]


def main() -> int:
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
        url = f"{base}/static/_features_probe.html?t={token}"
        try:
            report = measure(edge, url, 1280, 900)
        except Exception as err:                      # noqa: BLE001
            print(f"FAIL - {err}")
            return 1
    finally:
        proc.terminate()
        PROBE.unlink(missing_ok=True)

    if report.get("error"):
        print("FAIL - the probe threw: " + str(report["error"]))
        print("  partial: " + str(report.get("partial")))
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

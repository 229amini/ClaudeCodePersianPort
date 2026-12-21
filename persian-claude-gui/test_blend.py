r"""Codex + Claude Desktop blend gate (wiki/codex-blend-redesign.md, phases 2-3).

The chrome the blend moved or added, driven in the shipping `index.html` with
every route stubbed inside the page:

  - the sidebar foot is ONE account row naming the signed-in email and plan;
    it opens a menu holding the old foot entries, «تنظیمات» first, and a
    pick closes it;
  - the bell turns the sidebar into the «اولویت» view: one row per
    conversation that wants something, a filter menu that narrows it (and a
    chip that says so), the Alt+J button, and Esc gives the list back;
  - Ctrl+, opens the settings page on its category list (five), a category
    shows only its own controls, Ctrl+/ lands on «میان‌برها» with the search
    focused, and an access row is hidden while its sidebar entry is;
  - a pane title is a button that opens the conversation's menu (rename,
    pin, unread, copy id), and rename edits the title in place.

Free: no CLI, no login.

    python persian-claude-gui\test_blend.py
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
PROBE = STATIC / "_blend_probe.html"

PROBE_JS = r"""
<pre id="probe-out" hidden></pre>
<script type="module">
import { routeEvent, applyTabs } from "/static/js/app.js";
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const FA = window.STRINGS;
const json = (o) => new Response(JSON.stringify(o), { status: 200,
  headers: { "Content-Type": "application/json" } });
const calls = [];
window.fetch = async (url, opts) => {
  const u = String(url);
  calls.push(u.split("?")[0]);
  if (u.startsWith("/api/accounts")) return json({ active: "sara@example.com", accounts: [
    { email: "sara@example.com", active: true, plan: "max" }] });
  if (u.startsWith("/api/projects")) return json({ projects: [{ path: "C:/kar", sessions: [
    { session_id: "s1", title: "گفتگوی یک", preview: "", modified: 100 },
    { session_id: "s2", title: "گفتگوی دو", preview: "", modified: 90 }] }] });
  if (u.startsWith("/api/agents")) return json({ agents: [] });
  if (u.startsWith("/api/outputs")) return json({ files: [
    { path: "C:/kar/گزارش.md", name: "گزارش.md", dir: "C:/kar", exists: true, size: 2048, kind: "text" },
    { path: "C:/kar/old.txt", name: "old.txt", dir: "C:/kar", exists: false, size: 0, kind: "text" }] });
  if (u.startsWith("/api/output?")) return new Response("# سلام\n\nمتن **پررنگ**",
    { status: 200, headers: { "Content-Type": "text/plain; charset=utf-8" } });
  return json({ ok: true });
};
const key = (k, code, mods = {}) => document.dispatchEvent(new KeyboardEvent("keydown",
  { key: k, code, bubbles: true, cancelable: true, ...mods }));

(async () => {
 const out = {};
 try {
  await sleep(400);

  /* --- the account row ---------------------------------------------------- */
  const row = document.getElementById("side-account");
  const menu = document.getElementById("side-menu");
  out.footVisible = [...document.querySelectorAll(".side-foot > *")]
    .filter((el) => el.getClientRects().length && el !== menu).map((el) => el.id || el.className);
  // The row painted once at load, before this stub; opening the menu repaints
  // it, so it is read after the click (the stubbed account, not this PC's).
  row.click();
  await sleep(120);
  out.acctName = row.querySelector(".acct-name").textContent;
  out.acctPlan = row.querySelector(".acct-plan").textContent;
  out.acctAvatar = row.querySelector(".acct-avatar").textContent;
  out.menuOpen = menu.matches(":popover-open");
  const items = [...menu.querySelectorAll(".side-item")].filter((el) => !el.hidden);
  out.firstItem = items[0]?.id ?? "";
  const r = row.getBoundingClientRect(), m = menu.getBoundingClientRect();
  out.menuAbove = m.bottom <= r.top + 1 && m.top >= 0;
  document.getElementById("btn-help").addEventListener("click", (e) => e.preventDefault(), { once: true });
  document.getElementById("btn-help").click();
  await sleep(60);
  out.menuClosedAfterPick = !menu.matches(":popover-open");

  /* --- the bell: what the open conversations are doing --------------------- */
  applyTabs({ tabs: [{ tab: "t1", cwd: "C:/kar", session_id: "s1" },
                     { tab: "t2", cwd: "C:/kar", session_id: "s2" }], active: "t1" });
  await sleep(300);
  routeEvent({ type: "wrapper", subtype: "permission_request", tab: "t2", request_id: "r1",
               tool_name: "Bash", tool_use_id: "b1", tool_input: { command: "dir" } });
  await sleep(200);
  document.getElementById("btn-bell").click();
  await sleep(80);
  const av = document.getElementById("side-activity");
  const now = () => [...av.querySelectorAll(".act-item")].map((b) => b.dataset.state);
  out.nowAll = now().join();
  const fbtn = av.querySelector(".act-filter");
  const pick = async (i) => {
    fbtn.click();
    await sleep(40);
    const items = [...document.querySelectorAll(".kebab-menu")]
      .find((x) => x.matches(":popover-open"))?.querySelectorAll(".kebab-item") ?? [];
    if (i < 0) { out.filters = [...items].map((b) => b.textContent.trim()).join(); fbtn.click(); }
    else items[i]?.click();
    await sleep(40);
  };
  await pick(-1);
  out.faFilters = ["all", "waiting", "error", "ready", "running"]
    .map((k) => FA.activityFilter[k]).join();
  await pick(4);                                   // running
  out.nowRunning = av.querySelectorAll(".act-item").length;
  out.filteredEmpty = !!av.querySelector(".act-showall");
  out.chip = av.querySelector(".act-chip:not([hidden])")?.textContent ?? "";
  await pick(1);                                   // waiting
  out.nowWaiting = now().join();
  out.hintKey = av.querySelector(".act-next:not([hidden]) kbd")?.textContent ?? "";
  av.querySelector(".act-chip").click();           // back to «همه»
  await sleep(30);
  out.chipClears = av.querySelector(".act-chip").hidden;
  av.querySelector(".act-item").focus();
  av.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true }));
  await sleep(30);
  out.escCloses = av.hidden && document.getElementById("sidebar").dataset.view === undefined
    && document.activeElement?.id === "btn-bell";

  /* --- the settings page --------------------------------------------------- */
  document.getElementById("btn-lock").hidden = true;
  key(",", "Comma", { ctrlKey: true });
  await sleep(120);
  const page = document.getElementById("settings-page");
  out.settingsOpen = !page.hidden;
  const cats = [...page.querySelectorAll(".set-cat")];
  out.cats = cats.map((b) => b.dataset.cat).join();
  const visible = () => [...page.querySelectorAll(".set-pane")].filter((p) => !p.hidden)
    .map((p) => p.dataset.cat).join();
  out.firstPane = visible();
  cats.find((b) => b.dataset.cat === "look").click();
  await sleep(30);
  out.lookPane = visible();
  out.lookHasWidth = !!page.querySelector('.set-pane[data-cat="look"]:not([hidden]) .ns-seg');
  cats.find((b) => b.dataset.cat === "access").click();
  await sleep(30);
  const access = [...page.querySelectorAll('.set-pane[data-cat="access"] [data-entry]')];
  out.lockRowHidden = access.find((r) => r.dataset.entry === "btn-lock")?.hidden;
  key("Escape", "Escape");
  page.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
  await sleep(60);
  out.escClosed = page.hidden;
  key("/", "Slash", { ctrlKey: true });
  await sleep(120);
  out.slashPane = visible();
  out.searchFocused = document.activeElement?.classList.contains("set-search");
  page.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
  await sleep(60);

  /* --- the pane title's menu ---------------------------------------------- */
  const cell = document.querySelector("#grid .cell");
  const title = cell.querySelector(".topbar-title");
  out.titleRole = title.getAttribute("role");
  title.click();
  await sleep(80);
  const tmenu = [...cell.querySelectorAll(".kebab-menu")].find((x) => x.matches(":popover-open"));
  out.titleItems = tmenu ? [...tmenu.querySelectorAll("button.kebab-item")].length : 0;
  const rename = tmenu && [...tmenu.querySelectorAll("button.kebab-item")]
    .find((b) => b.textContent.includes(FA.renameSession));
  rename?.click();
  await sleep(60);
  const field = cell.querySelector(".title-rename");
  out.renameField = !!field && document.activeElement === field && title.hidden;
  if (field) {
    field.value = "نام تازه";
    const n = calls.length;
    field.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
    await sleep(80);
    out.renamePosted = calls.slice(n).includes("/api/session/rename");
    out.titleBack = !title.hidden && !cell.querySelector(".title-rename");
  }

  /* --- the side panel's «خروجی‌ها» ---------------------------------------- */
  key(".", "Period", { altKey: true });
  await sleep(120);
  const tabs = [...document.querySelectorAll(".sp-tab")];
  out.spTabs = tabs.map((b) => b.id.replace("sp-tab-", "")).join();
  out.spTabsOneRow = new Set(tabs.map((b) => Math.round(b.getBoundingClientRect().top))).size === 1;
  document.getElementById("sp-tab-outputs").click();
  await sleep(200);
  const orows = [...document.querySelectorAll(".out-row")];
  out.outRows = orows.length;
  out.outGoneDisabled = orows[1]?.disabled === true && orows[0]?.disabled === false;
  const oname = orows[0]?.querySelector(".out-name");
  out.outNameLtr = oname ? getComputedStyle(oname).direction : "";
  orows[0]?.click();
  await sleep(200);
  const md = document.querySelector(".out-md");
  out.outMdHeading = md?.querySelector("h1")?.textContent ?? "";
  out.outMdBold = md?.querySelector("strong")?.textContent ?? "";
  [...document.querySelectorAll(".out-tools button")].find((b) => b.textContent === FA.outBack)?.click();
  await sleep(200);
  out.outBackToList = document.querySelectorAll(".out-row").length === 2;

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
    out: list[tuple[str, bool, str]] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        out.append((name, bool(ok), detail))

    check("the foot shows one account row: email, plan, initial",
          m.get("acctName") == "sara@example.com" and "Max" in (m.get("acctPlan") or "")
          and m.get("acctAvatar") == "S",
          f"«{m.get('acctName')}» / «{m.get('acctPlan')}» / «{m.get('acctAvatar')}»")
    check("nothing else stands in the foot",
          m.get("footVisible") == ["side-account"], str(m.get("footVisible")))
    check("the row opens its menu above it, «تنظیمات» first",
          m.get("menuOpen") and m.get("menuAbove") and m.get("firstItem") == "btn-settings",
          f"open {m.get('menuOpen')}, above {m.get('menuAbove')}, first {m.get('firstItem')}")
    check("a pick closes the menu", m.get("menuClosedAfterPick"))
    check("the bell's view lists the open conversation waiting on you",
          m.get("nowAll") == "waiting", repr(m.get("nowAll")))
    check("its filter menu is all / waiting / error / ready / running",
          m.get("filters") == m.get("faFilters"), f"{m.get('filters')!r} vs {m.get('faFilters')!r}")
    check("a filter narrows the list and says so (none running, one waiting)",
          m.get("nowRunning") == 0 and m.get("filteredEmpty") and m.get("chip")
          and m.get("nowWaiting") == "waiting",
          f"running {m.get('nowRunning')}, empty {m.get('filteredEmpty')}, chip {m.get('chip')!r}, "
          f"waiting {m.get('nowWaiting')!r}")
    check("the view names Alt+J while one waits", m.get("hintKey") == "Alt+J", repr(m.get("hintKey")))
    check("the chip clears the filter; Esc gives the list back, focus on the bell",
          m.get("chipClears") and m.get("escCloses"),
          f"chip {m.get('chipClears')}, esc {m.get('escCloses')}")
    check("Ctrl+, opens settings on five categories, «عمومی» shown alone",
          m.get("settingsOpen") and m.get("cats") == "general,look,notify,keys,access"
          and m.get("firstPane") == "general",
          f"open {m.get('settingsOpen')}, cats {m.get('cats')}, shown {m.get('firstPane')}")
    check("a category shows only its own controls",
          m.get("lookPane") == "look" and m.get("lookHasWidth"),
          f"{m.get('lookPane')} / {m.get('lookHasWidth')}")
    check("an access row is hidden while its sidebar entry is", m.get("lockRowHidden") is True,
          repr(m.get("lockRowHidden")))
    check("Esc closes settings", m.get("escClosed"))
    check("Ctrl+/ lands on «میان‌برها» with the search focused",
          m.get("slashPane") == "keys" and m.get("searchFocused"),
          f"{m.get('slashPane')} / {m.get('searchFocused')}")
    check("a pane title is a button opening the conversation's four-item menu",
          m.get("titleRole") == "button" and m.get("titleItems") == 4,
          f"role {m.get('titleRole')}, {m.get('titleItems')} items")
    check("rename edits the title in place and posts it",
          m.get("renameField") and m.get("renamePosted") and m.get("titleBack"),
          f"field {m.get('renameField')}, posted {m.get('renamePosted')}, back {m.get('titleBack')}")
    check("the side panel has four tabs on one row, «خروجی‌ها» second",
          m.get("spTabs") == "changes,outputs,side,tasks" and m.get("spTabsOneRow"),
          f"{m.get('spTabs')} / one row {m.get('spTabsOneRow')}")
    check("«خروجی‌ها» lists the conversation's files, a deleted one disabled",
          m.get("outRows") == 2 and m.get("outGoneDisabled"),
          f"{m.get('outRows')} rows, gone disabled {m.get('outGoneDisabled')}")
    check("a file name is isolated LTR (its extension stays at the end)",
          m.get("outNameLtr") == "ltr", repr(m.get("outNameLtr")))
    check("a markdown output previews rendered, and back returns to the list",
          m.get("outMdHeading") == "سلام" and m.get("outMdBold") == "پررنگ" and m.get("outBackToList"),
          f"h1 {m.get('outMdHeading')!r}, b {m.get('outMdBold')!r}, back {m.get('outBackToList')}")
    return out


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
        url = f"{base}/static/_blend_probe.html?t={token}"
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

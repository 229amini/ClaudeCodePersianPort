"""Reload gate (R1 / bead pcg-1ug): a reloaded window still shows its transcript.

BOTH EDITIONS, one file, the same `PCG_UI` convention every other static-reading
gate uses - unset is the web edition, `PCG_UI=terminal` is the other one.

WHAT IT PROVES. A conversation's rows have two sources and only one of them
survives a reload: live events go through the hub, whose per-tab backlog is
replayed to every fresh window, while a RESUMED session's transcript is fetched
by the client and published nowhere (the resumed CLI does not re-emit it
either). So the window that reloaded onto a resumed conversation drew the status
line, the usage and the sidebar row - and zero message rows, with the home
greeting over the top of them. This boots a real server, resumes a real session
off disk, and loads the real index.html against it TWICE: the transcript has to
be there both times.

Free: no CLI turn is spent. An idle `--resume` emits no inference-shaped events
and costs no tokens, and the session it
resumes is a two-line transcript this file writes into a throwaway project
folder and deletes again - the author's own history is never touched.

THE ONE THING STUBBED, and why it changes nothing here: `window.EventSource`.
A page with a live SSE request never settles under `--headless --dump-dom`
(measured; it is the reason every other probe in this repo carries
`data-render-only`), and this one may not carry that attribute because the whole
point is to let the page boot itself - loadTabs -> applyTabs -> placeIn -> the
backfill. What the stub removes is the hub replay, which for a resumed session
is exactly the nothing this bead is about.

    python persian-claude-gui\\test_reload.py                          (web)
    set PCG_UI=terminal && python persian-claude-gui\\test_reload.py   (terminal)
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request

from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from server import EDITIONS, PROJECTS_DIR, transcript_dir  # noqa: E402
from test_layout import boot_server, find_edge, hold_sse, measure  # noqa: E402

EDITION = os.environ.get("PCG_UI", "web")
STATIC = HERE / EDITIONS[EDITION][0]
PROBE = STATIC / "_reload_probe.html"

# A session id of the shape the CLI writes, so transcript_path() resolves it
# exactly as it resolves a real one.
SESSION_ID = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
# Persian, because the assertion is that a REAL row was drawn from the file -
# a row count alone would pass on a spinner.
SAID = "پیامی که روی دیسک نوشته شده"
ANSWERED = "پاسخی که باید پس از بارگذاری دوباره دیده شود"
# Long enough to be several screens tall, so "opened at the bottom" is a
# measurement and not the only place a short transcript can be.
TURNS = 20
# And heavy enough (~650 K characters) to be more than one page of history
# (server.py HISTORY_PAGE_BYTES): the terminal edition asks for the tail only,
# and the first message has to come back through «پیام‌های قبلی».
FILLER_REPEATS = 700

# The setup pair, four per page load, and - terminal only - the older page per
# load and the rail on the reload; the web edition has neither.
CHECKS = 2 + 2 * 4 + (3 if EDITION == "terminal" else 0)


def transcript_lines(cwd: Path) -> str:
    """Two turns in the record format read_session() parses."""
    common = {"sessionId": SESSION_ID, "cwd": str(cwd), "version": "2.1.261"}
    filler = "\n\n".join(["یک بند پرکننده تا گفتگو از یک صفحه بلندتر شود."] * FILLER_REPEATS)
    rows = [
        {"type": "user", "uuid": "u1", "timestamp": "2026-09-08T10:00:00.000Z",
         "message": {"role": "user", "content": SAID}, **common},
    ]
    for i in range(2, TURNS + 1):
        rows += [
            {"type": "assistant", "uuid": f"a{i - 1}", "timestamp": "2026-09-08T10:00:05.000Z",
             "message": {"role": "assistant",
                         "content": [{"type": "text", "text": filler}]}, **common},
            {"type": "user", "uuid": f"u{i}", "timestamp": "2026-09-08T10:01:00.000Z",
             "message": {"role": "user", "content": f"پرسش شماره {i}"}, **common},
        ]
    rows.append(
        {"type": "assistant", "uuid": f"a{TURNS}", "timestamp": "2026-09-08T10:02:00.000Z",
         "message": {"role": "assistant",
                     "content": [{"type": "text", "text": ANSWERED}]}, **common})
    return "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows)


PROBE_JS = """
<pre id="probe-out" hidden></pre>
<script type="module">
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const SAID = __SAID__, ANSWERED = __ANSWERED__;
const cell = () => document.querySelector(".cell") || document.body;
const log = () => cell().querySelector(".log");

/* The page boots itself: nothing here drives it. All this waits for is the two
   round trips a real reload makes - /api/tabs, then the backfill's
   /api/session - and then reports what the column is showing. */
(async () => {
  const out = {};
  try {
    for (let i = 0; i < 60 && !log().childElementCount; i++) await sleep(100);
    out.rows = log().childElementCount;
    out.home = cell().classList.contains("home");
    out.rail = document.body.classList.contains("rail");
    const text = log().textContent;
    out.said = text.includes(SAID);
    out.answered = text.includes(ANSWERED);
    out.text = text.replace(/\\s+/g, " ").trim().slice(0, 120);
    // Where the column opened (pcg-256): at its newest message, not its first.
    // Read after two frames, so anything that grows the rows after the
    // synchronous render (fonts, folds, clipping) has had its turn.
    await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));
    const l = log();
    out.tall = l.scrollHeight > l.clientHeight * 2;
    out.gap = Math.round(l.scrollHeight - l.scrollTop - l.clientHeight);
    // A paged history (terminal): bring the older pages back one click at a
    // time, each a /api/session?before= round trip.
    out.earlier = !!l.querySelector(".history-earlier");
    for (let i = 0; i < 20; i++) {
      const row = l.querySelector(".history-earlier");
      if (!row) break;
      row.click();
      for (let j = 0; j < 30 && row.isConnected && row.disabled; j++) await sleep(50);
      await sleep(100);
    }
    out.saidAfter = l.textContent.includes(SAID);
  } catch (err) {
    out.error = String((err && err.stack) || err);
  }
  document.getElementById("probe-out").textContent =
    "PROBE" + JSON.stringify(out) + "ENDPROBE";
})();
</script>
"""

# Classic script, injected at the top of <body>: classic scripts run before any
# deferred module, so app.js sees the stub rather than the real constructor.
NO_SSE = '<script>window.EventSource = function () { return { close() {} }; };</script>'

# Phase 3: the sidebar's rail state rides in the same
# `pcg.layout` record as the split, so it has to come back the same way. Each
# load here is a fresh browser process and sessionStorage dies with the last
# one, so the second load is handed the record the first one would have
# written: `rail` true against `split` 1, which is only ever the toggle's own
# press (the width follows the split otherwise) and is therefore also the case
# that fails if restoreLayout drops the override and just re-derives it.
RAIL_SEED = ('<script>try { sessionStorage.setItem("pcg.layout", JSON.stringify('
             '{split: 1, cells: [""], rail: true})); } catch (e) {}</script>')


def write_probe(seed: str = "") -> None:
    """The probe page IS index.html - anything else would drift away from it."""
    page = (STATIC / "index.html").read_text(encoding="utf-8")
    page = page.replace("{{VERSION}}", "0.0.0").replace("{{TITLE}}", "probe")
    marker = '<body class="app">'
    if marker not in page:
        sys.exit("index.html no longer opens with " + marker)
    page = page.replace(marker, marker + NO_SSE + seed, 1)
    probe = (PROBE_JS.replace("__SAID__", json.dumps(SAID))
             .replace("__ANSWERED__", json.dumps(ANSWERED)))
    PROBE.write_text(page.replace("</body>", probe + "\n</body>", 1),
                     encoding="utf-8")


def post(base: str, token: str, path: str, body: dict) -> dict:
    req = urllib.request.Request(
        f"{base}{path}?t={token}", data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=60) as res:
        return json.loads(res.read().decode("utf-8"))


def get(base: str, token: str, path: str) -> dict:
    with urllib.request.urlopen(f"{base}{path}?t={token}", timeout=60) as res:
        return json.loads(res.read().decode("utf-8"))


def main() -> int:
    edge = find_edge()
    bad: list[str] = []
    project = Path(tempfile.mkdtemp(prefix="pcg-reload-"))
    # transcript_dir()'s own rule; without "/" a POSIX path stays absolute and
    # `PROJECTS_DIR /` it drops PROJECTS_DIR entirely.
    folder = PROJECTS_DIR / str(project).replace(":", "-").replace("\\", "-").replace("/", "-")
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{SESSION_ID}.jsonl").write_text(transcript_lines(project),
                                                encoding="utf-8")
    write_probe()
    proc = None
    stop = threading.Event()
    try:
        proc, base, token = boot_server(cwd=project, edition=EDITION)
        threading.Thread(target=hold_sse, args=(base, token, stop),
                         daemon=True).start()

        # The window's own resume path, over HTTP: one tab, one CLI, a
        # transcript on disk and NOTHING in the hub that draws a row.
        answer = post(base, token, "/api/session/resume",
                      {"session_id": SESSION_ID, "path": str(project)})
        tab = answer.get("tab") or ""
        if not tab:
            bad.append(f"/api/session/resume opened no tab: {answer}")
        listed = [t for t in get(base, token, "/api/tabs").get("tabs", [])
                  if t.get("tab") == tab]
        if not listed or listed[0].get("session_id") != SESSION_ID:
            bad.append("/api/tabs does not carry the resumed session id "
                       f"({listed}) - the backfill has nothing to ask for")

        # pcg-lpc: wait until the resumed CLI answers a control request. The
        # page's boot asks it things, and while the spawn is still under way
        # those requests hang; headless Edge then ends --dump-dom before the
        # probe has written anything, so load 1 failed as "the probe never ran"
        # on both editions while load 2 - seconds later - passed. A real window
        # just waits; only the virtual-time budget cannot. get_context_usage is
        # answered locally by the CLI, no turn spent.
        deadline = time.time() + 60
        while tab:
            try:
                post(base, token, "/api/control",
                     {"tab": tab, "subtype": "get_context_usage"})
                break
            except (urllib.error.URLError, OSError):
                if time.time() > deadline:
                    bad.append("the resumed CLI never answered a control request")
                    break
                time.sleep(0.5)

        # TWICE. The first load is the window the resume opened; the second is
        # the reload the bead is about, and it must be no different.
        for at in (1, 2):
            # The reload is also the load that carries a saved layout.
            if at == 2 and EDITION == "terminal":
                write_probe(RAIL_SEED)
            # pcg-998: on a busy machine (other gates running beside this one)
            # the virtual-time budget can run out before the page's first
            # requests to the resumed CLI come back, and the probe "never ran".
            # A module error or a throw fails the retry the same way, so one
            # retry for that message alone hides nothing real.
            url = f"{base}/static/{PROBE.name}?t={token}"
            try:
                try:
                    m = measure(edge, url, 1280, 800)
                except RuntimeError as err:
                    if "never ran" not in str(err):
                        raise
                    print(f"  load {at}: the probe never ran; retrying once (pcg-998)")
                    m = measure(edge, url, 1280, 800)
            except Exception as err:                  # noqa: BLE001
                bad.append(f"load {at}: {err}")
                continue
            where = f"load {at}"
            if m.get("error"):
                bad.append(f"{where}: the probe threw: {m['error']}")
                continue
            if not m["rows"]:
                bad.append(f"{where}: the column is empty - the transcript on "
                           "disk was never fetched")
            if m["home"]:
                bad.append(f"{where}: the home greeting is showing over an open "
                           "conversation")
            if EDITION == "terminal":
                if m.get("said") or not m.get("answered") or not m.get("earlier"):
                    bad.append(f"{where}: expected the last page only, with «پیام‌های "
                               f"قبلی» above it (said={m.get('said')}, "
                               f"earlier={m.get('earlier')}, {m['text'][:80]!r})")
                if not m.get("saidAfter"):
                    bad.append(f"{where}: the older pages never brought the first "
                               "message back")
            elif not (m.get("said") and m.get("answered")):
                bad.append(f"{where}: the rows are not this session's "
                           f"({m['text'][:120]!r})")
            if not m.get("tall"):
                bad.append(f"{where}: the transcript fits the column, so where "
                           "it opened proves nothing - make TURNS bigger")
            elif m.get("gap", 1e9) > 80:
                bad.append(f"{where}: the conversation opened {m.get('gap')} px "
                           "above its newest message (pcg-256)")
            if at == 2 and EDITION == "terminal" and not m.get("rail"):
                bad.append(f"{where}: the sidebar came back as the tree - the "
                           "rail state in pcg.layout did not survive the reload")
            print(f"  {where}: {m['rows']} rows, home={m['home']}, "
                  f"rail={m.get('rail')}, gap={m.get('gap')}px")
    finally:
        stop.set()
        # Leave no project behind: server.py lists every ~/.claude/projects entry
        # whose recorded cwd still exists, so a temp workdir that outlives this
        # gate shows up in the window's sidebar as a "pcg-reload-…" project
        # forever. taskkill /T because a plain kill
        # orphans the claude child, and Windows will not delete a folder that is
        # some process's cwd. Off Windows (the Linux cloud container) the same
        # tree is the server and its direct claude child.
        if proc is not None:
            if os.name == "nt":
                subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                               capture_output=True)
            else:
                subprocess.run(["pkill", "-KILL", "-P", str(proc.pid)],
                               capture_output=True)
                proc.kill()
            try:
                proc.wait(timeout=10)
            except Exception:
                pass
        PROBE.unlink(missing_ok=True)
        transcripts = transcript_dir(project)          # == folder, resolved fresh
        for _ in range(20):
            shutil.rmtree(project, ignore_errors=True)
            if not project.exists():
                break
            time.sleep(0.25)
        if transcripts:
            shutil.rmtree(transcripts, ignore_errors=True)

    if bad:
        print(f"FAIL - {len(bad)} problems")
        for item in bad:
            print("  x " + item)
        return 1
    print(f"PASS - {CHECKS}/{CHECKS} ({EDITION} edition)")
    return 0


if __name__ == "__main__":
    sys.exit(main())

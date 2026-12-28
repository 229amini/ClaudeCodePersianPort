"""Relaunch gate (2026-12-01): open conversations come back after the app closes.

Terminal edition. server.py keeps the open tabs (session id, folder, tab id)
and the window's layout blob in `<state dir>/open-tabs.json`, and the next
launch resumes them with --resume (wiki/restore-tabs.md). This boots a real
server with `--restore` against a throwaway PCG_STATE_DIR and a throwaway
project holding two transcripts, then:

  run 1   resumes both, posts a layout with them SWAPPED (B left of A), waits
          for the timer to write the list, and stops the server
  run 2   same state dir: both tabs are back under the same ids, same session
          ids, active kept, the layout handed out, `restore` true; and the real
          index.html, loaded fresh (no sessionStorage), lays them out as saved:
          two columns, B's transcript in the first, A's in the second
  run 3   while run 2 is alive: a second window must neither resume the same
          transcripts nor touch the list (`restore` false, no tabs, file unchanged)
  run 4   after run 2 exits: a deleted transcript and a missing folder are
          skipped, the rest still comes back
  run 5+6 the real close: run 5 loses its SSE client and leaves by itself;
          run 6, launched at once, waits for it and brings the tab back; run 6
          then closes the same way and leaves the list with no owner

Free: an idle --resume spends no turn. The author's history is never touched.

    python persian-claude-gui\\test_restore.py
"""

from __future__ import annotations

import http.client
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from server import EDITIONS, PROJECTS_DIR  # noqa: E402
from test_layout import find_edge, hold_sse, measure  # noqa: E402

STATIC = HERE / EDITIONS["terminal"][0]
PROBE = STATIC / "_restore_probe.html"
SID_A = "aaaaaaaa-1111-4ccc-8ddd-eeeeeeeeeeee"
SID_B = "bbbbbbbb-2222-4ccc-8ddd-eeeeeeeeeeee"
SAID_A = "گفتگوی نخست که باید برگردد"
SAID_B = "گفتگوی دوم که باید برگردد"

NO_SSE = '<script>window.EventSource = function () { return { close() {} }; };</script>'
PROBE_JS = """
<pre id="probe-out" hidden></pre>
<script type="module">
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
(async () => {
  const out = {};
  try {
    const logs = () => [...document.querySelectorAll(".cell")]
      .filter((c) => !c.hidden && c.offsetWidth).map((c) => c.querySelector(".log"));
    for (let i = 0; i < 80; i++) {
      const l = logs();
      if (l.length >= 2 && l.every((x) => x && x.childElementCount)) break;
      await sleep(100);
    }
    out.cells = logs().map((l) => (l ? l.textContent : ""));
  } catch (err) {
    out.error = String((err && err.stack) || err);
  }
  document.getElementById("probe-out").textContent =
    "PROBE" + JSON.stringify(out) + "ENDPROBE";
})();
</script>
"""


def transcript(cwd: Path, sid: str, said: str) -> str:
    common = {"sessionId": sid, "cwd": str(cwd), "version": "2.1.289"}
    rows = [
        {"type": "user", "uuid": f"{sid[:4]}u", "timestamp": "2026-12-01T10:00:00.000Z",
         "message": {"role": "user", "content": said}, **common},
        {"type": "assistant", "uuid": f"{sid[:4]}a", "timestamp": "2026-12-01T10:00:05.000Z",
         "message": {"role": "assistant", "content": [{"type": "text", "text": "باشه"}]},
         **common},
    ]
    return "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)


def boot(project: Path, state: Path) -> tuple[subprocess.Popen, str, str]:
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PCG_STATE_DIR": str(state)}
    proc = subprocess.Popen(
        [sys.executable, str(HERE / "server.py"), "--cwd", str(project),
         "--no-window", "--ui", "terminal", "--restore"],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, encoding="utf-8", errors="replace", env=env)
    for line in proc.stdout:                          # type: ignore[union-attr]
        found = re.search(r"(http://127\.0\.0\.1:\d+)/\?t=(\S+)", line)
        if found:
            threading.Thread(target=lambda: [None for _ in proc.stdout],
                             daemon=True).start()
            return proc, found.group(1), found.group(2)
    proc.terminate()
    raise RuntimeError("server never printed a listening URL")


def post(base: str, token: str, path: str, body: dict) -> dict:
    req = urllib.request.Request(
        f"{base}{path}?t={token}", data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=60) as res:
        return json.loads(res.read().decode("utf-8"))


def get(base: str, token: str, path: str) -> dict:
    with urllib.request.urlopen(f"{base}{path}?t={token}", timeout=60) as res:
        return json.loads(res.read().decode("utf-8"))


def wait_ready(base: str, token: str, tab: str) -> None:
    """The resumed CLI answers a control request (test_reload.py pcg-lpc)."""
    deadline = time.time() + 60
    while time.time() < deadline:
        try:
            post(base, token, "/api/control", {"tab": tab, "subtype": "get_context_usage"})
            return
        except OSError:
            time.sleep(0.5)


def droppable_sse(base: str, token: str):
    """One SSE client, and a function that drops it the way a closed window
    does: the socket goes away, nothing is said."""
    host, port = base.rsplit("/", 1)[-1].split(":")
    conn = http.client.HTTPConnection(host, int(port), timeout=600)
    conn.connect()
    sock = conn.sock   # getresponse() hands it to the response and clears it
    conn.request("GET", f"/api/events?t={token}")
    res = conn.getresponse()
    def drain() -> None:
        try:
            for _ in iter(res.readline, b""):
                pass
        except OSError:
            pass   # the drop below, which is the point
    threading.Thread(target=drain, daemon=True).start()

    def drop() -> None:
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        sock.close()
    return drop


def stop(proc: subprocess.Popen | None) -> None:
    if proc and proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            proc.kill()


def write_probe() -> None:
    page = (STATIC / "index.html").read_text(encoding="utf-8")
    page = page.replace("{{VERSION}}", "0.0.0").replace("{{TITLE}}", "probe")
    marker = '<body class="app">'
    if marker not in page:
        sys.exit("index.html no longer opens with " + marker)
    page = page.replace(marker, marker + NO_SSE, 1)
    PROBE.write_text(page.replace("</body>", PROBE_JS + "\n</body>", 1), encoding="utf-8")


def main() -> int:
    edge = find_edge()
    bad: list[str] = []
    checks = 0
    project = Path(tempfile.mkdtemp(prefix="pcg-restore-"))
    gone = Path(tempfile.mkdtemp(prefix="pcg-restore-gone-"))
    state = Path(tempfile.mkdtemp(prefix="pcg-restore-state-"))
    saved_file = state / "open-tabs.json"
    folder = PROJECTS_DIR / str(project).replace(":", "-").replace("\\", "-").replace("/", "-")
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{SID_A}.jsonl").write_text(transcript(project, SID_A, SAID_A), encoding="utf-8")
    (folder / f"{SID_B}.jsonl").write_text(transcript(project, SID_B, SAID_B), encoding="utf-8")
    write_probe()
    procs: list[subprocess.Popen] = []
    halt = threading.Event()

    def check(ok: bool, what: str) -> None:
        nonlocal checks
        checks += 1
        if not ok:
            bad.append(what)

    try:
        # --- run 1 ---------------------------------------------------------
        proc, base, token = boot(project, state)
        procs.append(proc)
        threading.Thread(target=hold_sse, args=(base, token, halt), daemon=True).start()
        tab_a = post(base, token, "/api/session/resume",
                     {"session_id": SID_A, "path": str(project)})["tab"]
        tab_b = post(base, token, "/api/session/resume",
                     {"session_id": SID_B, "path": str(project)})["tab"]
        first = get(base, token, "/api/tabs")
        check(first.get("restore") is True, f"run 1: /api/tabs restore={first.get('restore')}")
        layout = {"v": 2, "split": 2, "cells": [tab_b, tab_a], "rail": False}
        post(base, token, "/api/layout", {"layout": layout})
        post(base, token, "/api/tab/activate", {"tab": tab_a})
        time.sleep(3)   # RESTORE_SAVE_EVERY is 2 s
        stored = json.loads(saved_file.read_text(encoding="utf-8")) if saved_file.exists() else {}
        check(stored.get("pid") == proc.pid and
              [t["session_id"] for t in stored.get("tabs", [])] == [SID_A, SID_B] and
              stored.get("layout", {}).get("cells") == [tab_b, tab_a],
              f"run 1: the list on disk is not what is open: {stored}")
        stop(proc)

        # --- run 2 ---------------------------------------------------------
        proc, base, token = boot(project, state)
        procs.append(proc)
        threading.Thread(target=hold_sse, args=(base, token, halt), daemon=True).start()
        again = get(base, token, "/api/tabs")
        got = {t["tab"]: t["session_id"] for t in again.get("tabs", [])}
        check(got == {tab_a: SID_A, tab_b: SID_B},
              f"run 2: tabs not back under their ids: {got}")
        check(again.get("active") == tab_a, f"run 2: active {again.get('active')} != A")
        check((again.get("layout") or {}).get("cells") == [tab_b, tab_a],
              f"run 2: layout not handed out: {again.get('layout')}")
        for tab in (tab_a, tab_b):
            wait_ready(base, token, tab)
        try:
            m = measure(edge, f"{base}/static/{PROBE.name}?t={token}", 1280, 800)
            cells = m.get("cells", [])
            check(len(cells) == 2 and SAID_B in cells[0] and SAID_A in cells[1],
                  "run 2: the fresh page did not lay the two out as saved: "
                  + json.dumps([c[:40] for c in cells], ensure_ascii=False))
        except Exception as err:                      # noqa: BLE001
            check(False, f"run 2: page load: {err}")

        # --- run 3: a second window while run 2 is alive -------------------
        before = saved_file.read_text(encoding="utf-8")
        p3, base3, token3 = boot(project, state)
        procs.append(p3)
        threading.Thread(target=hold_sse, args=(base3, token3, halt), daemon=True).start()
        # It first waits out two heartbeats + idle + 5 s for the owner to exit, as
        # it would for a window closed a moment ago (restore_tabs).
        time.sleep(47)
        third = get(base3, token3, "/api/tabs")
        check(third.get("restore") is False and not third.get("tabs"),
              f"run 3: a second window took the list: {third}")
        # Not byte-equal: run 2 is the owner and keeps writing (the probe
        # page's own layout post lands after it). What run 3 must not do is
        # put its pid or its empty list there.
        after = json.loads(saved_file.read_text(encoding="utf-8"))
        check(after.get("pid") == proc.pid and
              [t["tab"] for t in after.get("tabs", [])] ==
              [t["tab"] for t in json.loads(before).get("tabs", [])],
              f"run 3: the second window rewrote the list: {after}")
        stop(p3)
        stop(proc)

        # --- run 4: a deleted transcript and a vanished folder are skipped --
        stored = json.loads(saved_file.read_text(encoding="utf-8"))
        stored["pid"] = None
        stored["tabs"].append({"tab": "c" * 32, "session_id": SID_A,
                               "cwd": str(gone / "nope"), "worktree": None})
        saved_file.write_text(json.dumps(stored), encoding="utf-8")
        (folder / f"{SID_B}.jsonl").unlink()
        proc, base, token = boot(project, state)
        procs.append(proc)
        threading.Thread(target=hold_sse, args=(base, token, halt), daemon=True).start()
        fourth = {t["tab"]: t["session_id"] for t in get(base, token, "/api/tabs")["tabs"]}
        check(fourth == {tab_a: SID_A}, f"run 4: expected only A back: {fourth}")
        stop(proc)

        # --- run 5 + 6: the window closed and the shortcut clicked again ---
        # Run 5 loses its only SSE client and must leave by itself (the idle
        # watchdog), writing its last list; run 6, started at once, must wait
        # for that and then bring A back. Then run 6 closes the same way and
        # leaves the list with no owner.
        p5, base5, token5 = boot(project, state)
        procs.append(p5)
        drop5 = droppable_sse(base5, token5)
        time.sleep(2)
        drop5()
        p6, base6, token6 = boot(project, state)
        procs.append(p6)
        drop6 = droppable_sse(base6, token6)
        try:
            p5.wait(timeout=60)
        except subprocess.TimeoutExpired:
            check(False, "run 5: still running 60 s after its window went")
        deadline = time.time() + 60
        sixth: dict = {}
        while time.time() < deadline:
            sixth = {t["tab"]: t["session_id"] for t in get(base6, token6, "/api/tabs")["tabs"]}
            if sixth:
                break
            time.sleep(1)
        check(sixth == {tab_a: SID_A}, f"run 6: A did not come back after run 5 left: {sixth}")
        drop6()
        try:
            p6.wait(timeout=60)
            last = json.loads(saved_file.read_text(encoding="utf-8"))
            check(last.get("pid") is None and [t["tab"] for t in last["tabs"]] == [tab_a],
                  f"run 6: the list it left on exit: {last}")
        except subprocess.TimeoutExpired:
            check(False, "run 6: still running 60 s after its window went")
    finally:
        halt.set()
        for p in procs:
            stop(p)
        PROBE.unlink(missing_ok=True)
        shutil.rmtree(folder, ignore_errors=True)
        for d in (project, gone, state):
            shutil.rmtree(d, ignore_errors=True)

    if bad:
        print(f"FAIL — {checks - len(bad)}/{checks}")
        for b in bad:
            print("  -", b)
        return 1
    print(f"PASS — {checks}/{checks}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

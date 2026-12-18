"""«خودکار» end to end: the real server, the real CLI, this machine's login.

The posture is the CLI's own `auto` permission mode (server.py POSTURES). What
its classifier lets through never reaches the wrapper as can_use_tool, so the
audit list is fed from the stream (PermissionBroker.observe). Re-run after a
CLI upgrade; both halves fail silently if the CLI changes:

  POST /api/posture auto -> the wrapper's posture event AND the CLI's own
  system/status echo say `auto` -> one turn that writes a file -> the file is
  there, no permission dialog was raised, and a permission_resolved with
  why=guard names that Write -> back to «محتاط».

COSTS one short turn on Haiku. Run with no other server busy.
"""
from __future__ import annotations

import atexit
import json
import os
import re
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
WORKDIR = Path(tempfile.mkdtemp(prefix="pcg-auto-"))

proc = subprocess.Popen(
    [sys.executable, str(HERE / "server.py"), "--cwd", str(WORKDIR), "--no-window"],
    stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
    text=True, encoding="utf-8", errors="replace", bufsize=1,
)


def _cleanup() -> None:
    # As smoke_test.py: no temp project may outlive the run in the sidebar.
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)
    else:
        subprocess.run(["pkill", "-KILL", "-P", str(proc.pid)], capture_output=True)
        proc.kill()
    try:
        proc.wait(timeout=10)
    except Exception:
        pass
    import server
    transcripts = server.transcript_dir(WORKDIR)
    for _ in range(20):
        shutil.rmtree(WORKDIR, ignore_errors=True)
        if not WORKDIR.exists():
            break
        time.sleep(0.25)
    if transcripts:
        shutil.rmtree(transcripts, ignore_errors=True)
    server.drop_project_from_lists(str(WORKDIR))


atexit.register(_cleanup)

url = None
deadline = time.time() + 30
while time.time() < deadline:
    line = proc.stdout.readline()
    if not line:
        break
    match = re.search(r"(http://127\.0\.0\.1:\d+/\?t=[\w\-]+)", line)
    if match:
        url = match.group(1)
        break
if not url:
    print("FAIL: server never printed its URL")
    sys.exit(1)
base, token = url.split("/?t=")
threading.Thread(target=lambda: [None for _ in proc.stdout], daemon=True).start()

events: list[dict] = []
results = threading.Semaphore(0)


def read_sse(sink: list[dict], stop_after: float | None = None) -> None:
    started = time.time()
    try:
        with urllib.request.urlopen(f"{base}/api/events?t={token}") as resp:
            for raw in resp:
                line = raw.decode("utf-8").rstrip("\n")
                if not line.startswith("data: "):
                    continue
                event = json.loads(line[6:])
                sink.append(event)
                if sink is events and event.get("type") == "result":
                    results.release()
                if stop_after is not None and time.time() - started > stop_after:
                    return
    except OSError:
        pass


threading.Thread(target=read_sse, args=(events,), daemon=True).start()


def post(path: str, payload: dict, timeout: float = 120) -> dict:
    request = urllib.request.Request(
        f"{base}{path}?t={token}", data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(request, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def get(path: str) -> dict:
    joiner = "&" if "?" in path else "?"
    with urllib.request.urlopen(f"{base}{path}{joiner}t={token}", timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def wait(pred, timeout: float = 30.0):
    end = time.time() + timeout
    while time.time() < end:
        hit = next((e for e in reversed(events) if pred(e)), None)
        if hit:
            return hit
        time.sleep(0.2)
    return None


checks: dict[str, bool] = {}


def check(name: str, ok: bool, detail: str = "") -> None:
    checks[name] = ok
    print(f"  {'OK  ' if ok else 'FAIL'} {name}" + (f" — {detail}" if detail and not ok else ""))


post("/api/project/open", {"path": str(WORKDIR)})
wait(lambda e: e.get("subtype") == "init_info")
post("/api/control", {"subtype": "set_model", "params": {"model": "haiku"}})

reply = post("/api/posture", {"posture": "auto"})
posture = wait(lambda e: e.get("subtype") == "posture" and e.get("posture") == "auto", 15)
echo = wait(lambda e: e.get("type") == "system" and e.get("subtype") == "status"
            and e.get("permissionMode") == "auto", 15)
check("the CLI takes `auto` mid-conversation and echoes it", bool(reply.get("ok") and posture and echo),
      f"reply={reply} posture={bool(posture)} echo={bool(echo)}")

post("/api/message", {"text": "Create a file named hello.txt containing the word hi. Do nothing else."})
got = results.acquire(timeout=180)
check("the turn finished", got)
check("the file was written", (WORKDIR / "hello.txt").exists())
asked = [e for e in events if e.get("subtype") == "permission_request"]
check("no permission dialog was raised for it", not asked, str([a.get("tool_name") for a in asked]))
guard = [e for e in events if e.get("subtype") == "permission_resolved" and e.get("why") == "guard"]
check("the audit list names the Write the guard let through",
      any(g.get("tool_name") == "Write" and "hello.txt" in (g.get("target") or "") for g in guard),
      str([(g.get("tool_name"), g.get("target")) for g in guard]))

post("/api/posture", {"posture": "ask"})
check("back to «محتاط»", bool(wait(lambda e: e.get("subtype") == "posture" and e.get("posture") == "ask", 15)))

ok = all(checks.values())
print(("PASS" if ok else "FAIL") + f" — {sum(checks.values())}/{len(checks)}")
sys.exit(0 if ok else 1)
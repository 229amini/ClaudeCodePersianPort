"""The next-message guess and `/goal`, end to end: the real server, the real
CLI, this machine's login. Re-run after a CLI upgrade: both are read out of
things the CLI does not document (server.py _fetch_init_info, read_goal).

  two short Persian turns -> a prompt_suggestion event follows one of them ->
  `/goal` with a condition nobody meets -> /api/goal says active, then counts a
  check and gives its reason -> `/goal clear` and a stop -> cleared.

COSTS a few short turns on Sonnet. Run with no other server busy.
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
WORKDIR = Path(tempfile.mkdtemp(prefix="pcg-goal-"))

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
post("/api/control", {"subtype": "set_model", "params": {"model": "sonnet"}})


def turn(text: str) -> float:
    post("/api/message", {"text": text})
    results.acquire(timeout=90)
    last = next((e for e in reversed(events) if e.get("type") == "result"), {})
    return float(last.get("total_cost_usd") or 0)


costs = [turn("سه غذای ایرانی را فقط نام ببر."), turn("مواد لازم قورمه‌سبزی را در یک خط بنویس.")]
guess = wait(lambda e: e.get("type") == "prompt_suggestion", 15)
check("a guess at the next message arrives", bool(guess and guess.get("suggestion")))
print(f"       «{(guess or {}).get('suggestion')}»  cost after each turn: {costs}")


def goal(pred, timeout: float = 45.0) -> dict | None:
    end = time.time() + timeout
    while time.time() < end:
        got = get("/api/goal").get("goal")
        if got and pred(got):
            return got
        time.sleep(0.5)
    return None


CONDITION = 'the user has typed the word pineapple. Reply only "waiting" each turn'
post("/api/message", {"text": "/goal " + CONDITION})
got = goal(lambda g: g["state"] == "active")
check("the goal is read as active", bool(got and got["condition"] == CONDITION), str(got))
got = goal(lambda g: g["checks"] >= 1)
check("...then checked, with what is missing", bool(got and got["reason"]), str(got))
post("/api/message", {"text": "/goal clear"})
post("/api/interrupt", {})
check("«توقف هدف»: cleared mid-turn", bool(goal(lambda g: g["state"] == "cleared", 30)))
count = len([e for e in events if e.get("type") == "result"])
time.sleep(5)
check("...and the conversation stays quiet",
      len([e for e in events if e.get("type") == "assistant"][-1:]) == 1
      and len([e for e in events if e.get("type") == "result"]) <= count + 1)

ok = all(checks.values())
print(("PASS" if ok else "FAIL") + f" — {sum(checks.values())}/{len(checks)}")
sys.exit(0 if ok else 1)

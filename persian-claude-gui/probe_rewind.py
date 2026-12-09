"""/rewind end to end: the real server, the real CLI, this machine's login.

Re-run after a CLI upgrade. rewind_conversation is an internal control subtype
whose rules were MEASURED, not documented (wiki/cli-stream-json-findings.md
§5.6): it takes the conversation's last message only, and the transcript keeps
the removed rows behind a `last-prompt` marker. Either rule changing breaks
/rewind silently, so this checks the whole chain:

  three messages -> POST /api/session/rewind to the second -> the reply says
  it walked back two messages and hands the second one's words back -> the
  history the window redraws from has only the first -> a fresh SSE window
  replays neither removed message -> the model's next answer knows only the
  first -> a uuid that is not a message the person sent is a 404.

COSTS four short turns on Haiku. Nothing else here is paid.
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
WORKDIR = Path(tempfile.mkdtemp(prefix="pcg-rewind-"))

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


# No boot tab since 2026-08-23: open one the way the sidebar does.
post("/api/project/open", {"path": str(WORKDIR)})
wait(lambda e: e.get("subtype") == "init_info")
post("/api/control", {"subtype": "set_model", "params": {"model": "haiku"}})

WORDS = ["APPLE", "BANANA", "CHERRY"]
uuids: list[str] = []
for word in WORDS:
    text = f"Reply with exactly the word {word}."
    post("/api/message", {"text": text})
    echo = wait(lambda e, t=text: e.get("subtype") == "user_echo" and e.get("text") == t)
    uuids.append((echo or {}).get("uuid", ""))
    if not results.acquire(timeout=120):
        print(f"FAIL: no result for {word}")
        sys.exit(1)
session_id = (wait(lambda e: e.get("type") == "system" and e.get("subtype") == "init") or {}).get("session_id")
print("session", session_id, "messages", [u[:8] for u in uuids])

reply = post("/api/session/rewind", {"uuid": uuids[1]})
check("the rewind to the second message is made, walking back two",
      reply.get("ok") is True and reply.get("steps") == 2 and reply.get("cut") == uuids[1],
      json.dumps(reply)[:300])
check("its words come back for the prompt",
      reply.get("text") == "Reply with exactly the word BANANA.", repr(reply.get("text")))

history = get(f"/api/session?id={session_id}&cwd={urllib.request.quote(str(WORKDIR))}")
said = [e["message"]["content"][0].get("text") for e in history.get("events", [])
        if e.get("type") == "user" and isinstance(e.get("message", {}).get("content"), list)
        and e["message"]["content"] and e["message"]["content"][0].get("type") == "text"]
check("the history the window redraws from holds the first message only",
      said == ["Reply with exactly the word APPLE."], repr(said))

fresh: list[dict] = []
threading.Thread(target=read_sse, args=(fresh, 2.0), daemon=True).start()
time.sleep(3)
echoed = [e.get("text") for e in fresh if e.get("subtype") == "user_echo"]
check("a fresh window's replay leaves the removed messages out",
      echoed == ["Reply with exactly the word APPLE."], repr(echoed))

post("/api/message", {"text": "List every word you replied with earlier in this conversation, comma-separated."})
results.acquire(timeout=120)
answer = (wait(lambda e: e.get("type") == "result") or {}).get("result", "")
check("the model's next answer knows only the first",
      "APPLE" in answer and "BANANA" not in answer and "CHERRY" not in answer, repr(answer))

try:
    post("/api/session/rewind", {"uuid": "0" * 8 + "-0000-0000-0000-" + "0" * 12})
    check("a uuid that is not one of the person's messages is a 404", False, "answered 200")
except urllib.error.HTTPError as exc:
    check("a uuid that is not one of the person's messages is a 404", exc.code == 404, str(exc.code))

if os.environ.get("PCG_REWIND_DEBUG"):
    import server
    for line in (server.transcript_path(WORKDIR, session_id) or Path(os.devnull)).open(encoding="utf-8"):
        rec = json.loads(line)
        if rec.get("type") in ("user", "last-prompt"):
            print("   ", rec.get("type"), rec.get("uuid"), rec.get("rewound"), rec.get("cutUuid"))

passed = sum(checks.values())
print(f"\n{'PASS' if passed == len(checks) else 'FAIL'} — {passed}/{len(checks)}")
sys.exit(0 if passed == len(checks) else 1)

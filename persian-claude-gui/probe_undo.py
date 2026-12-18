"""«برگرداندن» end to end: the real server, the real CLI, this machine's login.

The change card's undo is the CLI's own `rewind_files`, which -p only honours
when the spawn sets CLAUDE_CODE_ENABLE_SDK_FILE_CHECKPOINTING (server.py
spawn_env). Without it there are no backups and the dry run says canRewind
false, so this is the check that the env still reaches the CLI and the control
subtype still works. Re-run after a CLI upgrade:

  a.txt = "one" -> posture «ویرایش خودکار» -> one turn that edits a.txt and writes
  b.txt -> POST /api/changes/undo dry_run names both and touches neither ->
  the real call puts a.txt back to "one" and deletes b.txt -> a bad uuid is 400.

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
WORKDIR = Path(tempfile.mkdtemp(prefix="pcg-undo-"))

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


(WORKDIR / "a.txt").write_text("one\n", encoding="utf-8")
post("/api/project/open", {"path": str(WORKDIR)})
wait(lambda e: e.get("subtype") == "init_info")
post("/api/control", {"subtype": "set_model", "params": {"model": "haiku"}})
post("/api/posture", {"posture": "acceptEdits"})
wait(lambda e: e.get("subtype") == "posture" and e.get("posture") == "acceptEdits", 15)

PROMPT = ("Use the Edit tool to change the word one to two in a.txt, then use the Write "
          "tool to create b.txt containing hi. Do nothing else.")
post("/api/message", {"text": PROMPT})
echo = wait(lambda e: e.get("subtype") == "user_echo" and e.get("text") == PROMPT, 15)
uuid = (echo or {}).get("uuid")
got = results.acquire(timeout=180)
a_now = (WORKDIR / "a.txt").read_text(encoding="utf-8").strip()
check("the turn edited a.txt and wrote b.txt",
      bool(got and uuid and a_now == "two" and (WORKDIR / "b.txt").exists()),
      f"uuid={uuid} a={a_now!r} b={(WORKDIR / 'b.txt').exists()}")

dry = post("/api/changes/undo", {"uuid": uuid, "dry_run": True}) if uuid else {}
names = sorted(Path(f).name for f in dry.get("files") or [])
check("the dry run names both files", bool(dry.get("ok")) and names == ["a.txt", "b.txt"], str(dry))
check("...and touches neither",
      (WORKDIR / "a.txt").read_text(encoding="utf-8").strip() == "two" and (WORKDIR / "b.txt").exists())

real = post("/api/changes/undo", {"uuid": uuid, "dry_run": False}) if uuid else {}
a_back = (WORKDIR / "a.txt").read_text(encoding="utf-8").strip()
check("the real call puts a.txt back and removes b.txt",
      bool(real.get("ok")) and a_back == "one" and not (WORKDIR / "b.txt").exists(),
      f"{real} a={a_back!r} b={(WORKDIR / 'b.txt').exists()}")

try:
    post("/api/changes/undo", {"uuid": "not a uuid"})
    bad = False
except urllib.error.HTTPError as err:
    bad = err.code == 400
check("a bad uuid is a 400", bad)

post("/api/posture", {"posture": "ask"})
ok = all(checks.values())
print(("PASS" if ok else "FAIL") + f" — {sum(checks.values())}/{len(checks)}")
sys.exit(0 if ok else 1)

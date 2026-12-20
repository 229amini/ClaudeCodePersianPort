"""The usage heartbeat (bead pcg-hcr, wiki/heartbeat.md), with nothing sent
off this machine: server.send_heartbeat against a 127.0.0.1 stub.

Asserts what the Worker (heartbeat-worker/worker.js) will accept and what the
promise to the person says: exactly five fields, nothing identifying, an id
that stays the same across launches, the switch and PCG_HEARTBEAT=0 both
honoured, and the real server under --no-window reporting the loop inactive
(so no gate or shot ever shows the notice or sends a ping).

    python test_heartbeat.py      free, offline, ~10 s
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
STATE = Path(tempfile.mkdtemp(prefix="pcg-hb-"))
os.environ["PCG_STATE_DIR"] = str(STATE)
os.environ.pop("PCG_HEARTBEAT", None)
sys.path.insert(0, str(HERE))
import server  # noqa: E402

server.UI_SETTINGS_FILE = STATE / "ui-settings.json"
received: list[dict] = []


class Stub(BaseHTTPRequestHandler):
    def do_POST(self):  # noqa: N802
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        received.append({"body": json.loads(body), "ua": self.headers.get("User-Agent")})
        self.send_response(204)
        self.end_headers()

    def log_message(self, *a):
        pass


stub = ThreadingHTTPServer(("127.0.0.1", 0), Stub)
threading.Thread(target=stub.serve_forever, daemon=True).start()
server.HEARTBEAT_URL = f"http://127.0.0.1:{stub.server_address[1]}/ping"

checks: list[tuple[bool, str]] = []


def check(ok: bool, what: str) -> None:
    checks.append((bool(ok), what))
    print(("  ✓ " if ok else "  ✗ ") + what)


check(server.send_heartbeat("window") and len(received) == 1, "a ping reaches the endpoint and gets 204")
body = received[0]["body"] if received else {}
check(set(body) == {"id", "v", "ed", "os", "mode"}, f"exactly five fields {sorted(body)}")
check(re.fullmatch(r"[0-9a-f]{32}", str(body.get("id"))) is not None, "the id is 32 random hex digits")
check(re.fullmatch(r"\d{1,3}\.\d{1,3}\.\d{1,3}", str(body.get("v"))) is not None
      and body.get("ed") in ("web", "terminal") and body.get("os") in ("windows", "linux", "mac", "other")
      and body.get("mode") == "window", "every field is in the Worker's allowed set")
check(received and received[0]["ua"] == "persian-claude-heartbeat", "a generic client name, nothing personal")
blob = json.dumps(body).lower()
user = (os.environ.get("USERNAME") or os.environ.get("USER") or "").lower()
check((not user or user not in blob) and "\\" not in blob and "/" not in blob, "no user name and no path in the body")
check((STATE / "install-id").read_text().strip() == body.get("id"), "the id is kept in the state folder")
server.send_heartbeat("serve")
check(len(received) == 2 and received[1]["body"]["id"] == body.get("id")
      and received[1]["body"]["mode"] == "serve", "a second launch sends the same id")

check(server.heartbeat_on(), "on by default")
server.set_ui_setting("telemetry.heartbeat", False)
check(not server.heartbeat_on(), "the switch turns it off")
server.set_ui_setting("telemetry.heartbeat", True)
os.environ["PCG_HEARTBEAT"] = "0"
check(not server.heartbeat_on(), "PCG_HEARTBEAT=0 turns it off")
os.environ.pop("PCG_HEARTBEAT")

# The real server under --no-window: the loop never starts, the notice never shows.
proc = subprocess.Popen(
    [sys.executable, str(HERE / "server.py"), "--cwd", str(STATE), "--no-window"],
    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
    env={**os.environ, "PYTHONIOENCODING": "utf-8"})
url = None
deadline = time.time() + 30
while time.time() < deadline and url is None:
    line = proc.stdout.readline()
    m = re.search(r"(http://127\.0\.0\.1:\d+/\?t=[\w-]+)", line or "")
    if m:
        url = m.group(1)
try:
    if url:
        base, tok = url.split("/?t=")
        req = urllib.request.Request(f"{base}/api/heartbeat?t={tok}")
        events = urllib.request.urlopen(f"{base}/api/events?t={tok}", timeout=10)  # hold the watchdog off
        state = json.loads(urllib.request.urlopen(req, timeout=10).read())
        check(state.get("active") is False, f"--no-window reports the loop inactive {state}")
        events.close()
    else:
        check(False, "the server printed its URL")
finally:
    proc.kill()
stub.shutdown()

bad = [w for ok, w in checks if not ok]
print(f"\n{'PASS' if not bad else 'FAIL'} — {len(checks) - len(bad)}/{len(checks)}")
sys.exit(1 if bad else 0)

"""
The app lock (wiki/app-lock.md), server half: what a locked server answers,
what it holds back, how it unlocks, and what is on disk.

Boots the real server.py (--no-window) against a throwaway PCG_STATE_DIR, so
this PC's own lock record (if it has one) is never read or touched:

  - no record: nothing is locked, /api/lock says so;
  - a lock is set with a password; the record on disk holds no password and
    no recovery code, only their hashes;
  - locked: every data route is 423 (GET and POST, before the body is read),
    the page's own files and the tab strip's routes still answer;
  - the event stream holds what it would have sent and sends it, in order,
    after the unlock; the lock stream says locked/unlocked the moment it
    changes;
  - wrong passwords: the third starts a wait, which a restart keeps, and the
    right password inside the wait is refused too;
  - nobody here (no /api/lock/alive) for `focus` seconds locks it; a page
    saying "here" keeps it open;
  - change, settings, the recovery code (once: the old code stops working),
    remove;
  - a restart with a record starts LOCKED; the record deleted by hand unlocks
    at once (the forgotten-password path on a Linux server);
  - the page, in headless Edge, BOTH editions: a locked load draws the lock
    screen and nothing of the conversation; a wrong password says so; the
    right one brings the transcript; locking in place (a window that holds
    server tabs) hides it again, takes the title, and the password brings it
    back;
  - servers.py, offline: the key passphrase, the authorized_keys pruning
    (with `sh`, when there is one), the askpass helper deleting its secret,
    a locked tab's server refused before any ssh runs, and a lock key that
    opens with its passphrase and only with it.

Free: no message is sent; the CLIs spawned are never spoken to. ~4 min.
"""

from __future__ import annotations

import http.client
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
sys.path.insert(0, str(HERE))

PASSWORD = "رمز امن ۱۲۳"        # Persian on purpose: NFC and UTF-8 end to end
checks = 0
failed: list[str] = []


def check(ok: bool, what: str, detail: object = "") -> None:
    global checks
    checks += 1
    print(("ok   " if ok else "FAIL ") + what + (f"  [{detail}]" if not ok and detail != "" else ""))
    if not ok:
        failed.append(what)


def boot(project: Path, state: Path, edition: str = "terminal") -> tuple[subprocess.Popen, str, str]:
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PCG_STATE_DIR": str(state)}
    proc = subprocess.Popen(
        [sys.executable, str(HERE / "server.py"), "--cwd", str(project), "--no-window",
         "--ui", edition],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, encoding="utf-8", errors="replace", env=env)
    for line in proc.stdout:                          # type: ignore[union-attr]
        found = re.search(r"(http://127\.0\.0\.1:\d+)/\?t=(\S+)", line)
        if found:
            threading.Thread(target=lambda: [None for _ in proc.stdout], daemon=True).start()
            return proc, found.group(1), found.group(2)
    proc.terminate()
    raise RuntimeError("server never printed a listening URL")


def call(base: str, token: str, path: str, body: dict | None = None) -> tuple[int, dict]:
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(f"{base}{path}{'&' if '?' in path else '?'}t={token}", data=data,
                                 headers={"Content-Type": "application/json"},
                                 method="GET" if body is None else "POST")
    try:
        with urllib.request.urlopen(req, timeout=60) as res:
            raw = res.read()
            try:
                return res.status, json.loads(raw.decode("utf-8"))
            except ValueError:
                return res.status, {}
    except urllib.error.HTTPError as err:
        try:
            return err.code, json.loads(err.read().decode("utf-8") or "{}")
        except ValueError:
            return err.code, {}


class Stream:
    """One SSE connection, its `data:` lines kept with the time they came."""

    def __init__(self, base: str, token: str, query: str = "") -> None:
        host, port = base.rsplit("/", 1)[-1].split(":")
        self.conn = http.client.HTTPConnection(host, int(port), timeout=120)
        self.conn.request("GET", f"/api/events?t={token}{query}")
        self.res = self.conn.getresponse()
        self.items: list[tuple[float, dict]] = []
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        try:
            for raw in self.res:
                line = raw.decode("utf-8", "replace").strip()
                if line.startswith("data: "):
                    try:
                        self.items.append((time.monotonic(), json.loads(line[6:])))
                    except ValueError:
                        pass
        except OSError:
            pass

    def wait_for(self, pred, seconds: float) -> bool:
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if any(pred(e) for _, e in self.items):
                return True
            time.sleep(0.1)
        return False

    def close(self) -> None:
        try:
            self.res.close()
            self.conn.close()
        except (OSError, AttributeError):
            pass


def kill(proc: subprocess.Popen) -> None:
    """The server and its claude children (a plain terminate orphans them)."""
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)
    else:
        subprocess.run(["pkill", "-KILL", "-P", str(proc.pid)], capture_output=True)
        proc.kill()
    try:
        proc.wait(timeout=15)
    except subprocess.TimeoutExpired:
        pass


def server_half(project: Path, state: Path) -> None:
    proc, base, token = boot(project, state)
    keep = Stream(base, token, "&lock=1")      # holds the idle watchdog off
    try:
        status, st = call(base, token, "/api/lock")
        check(status == 200 and st.get("enabled") is False and st.get("locked") is False,
              "no record: nothing is locked", st)
        status, _ = call(base, token, "/api/projects")
        check(status == 200, "no record: data routes answer", status)

        status, r = call(base, token, "/api/lock/set", {"password": "abc", "focus": 30, "idle": 5})
        check(status == 400, "a password under the minimum is refused", status)
        status, r = call(base, token, "/api/lock/set", {"password": PASSWORD, "focus": 2, "idle": 5})
        check(status == 400, "a focus time under 5 s is refused", status)
        status, r = call(base, token, "/api/lock/set", {"password": PASSWORD, "focus": 600, "idle": 5})
        code = r.get("recovery") or ""
        check(status == 200 and r.get("ok") and re.fullmatch(r"([A-Z2-9]{4}-){4}[A-Z2-9]{4}", code),
              "set: ok, with a recovery code (a desktop machine)", r)
        status, st = call(base, token, "/api/lock")
        check(st.get("enabled") and not st.get("locked") and st.get("focus") == 600
              and st.get("idle") == 5 and st.get("recovery"), "set: on, unlocked, the numbers kept", st)
        status, r = call(base, token, "/api/lock/set", {"password": PASSWORD, "focus": 30, "idle": 5})
        check(status == 409, "a second set is refused (change it instead)", status)

        raw = (state / "lock.json").read_text(encoding="utf-8")
        plain = code.replace("-", "")
        check(PASSWORD not in raw and plain not in raw and code not in raw
              and "hash" in raw, "the record holds hashes only", raw[:80])

        # --- locked ------------------------------------------------------
        main = Stream(base, token)
        time.sleep(0.5)
        status, r = call(base, token, "/api/project/open", {"path": str(project)})
        tab = r.get("tab", "")
        check(status == 200 and tab, "a conversation opens while unlocked", r)
        call(base, token, "/api/lock/now", {})
        locked_at = time.monotonic()
        check(keep.wait_for(lambda e: e.get("locked") is True, 3),
              "the lock stream says locked at once")
        refused = []
        for path in ("/api/projects", "/api/tabs", "/api/sessions", "/api/search?q=x",
                     "/api/history", "/api/auth", "/api/accounts", "/api/image?path=x",
                     f"/api/session?id={'0' * 8}"):
            status, _ = call(base, token, path)
            if status != 423:
                refused.append((path, status))
        check(not refused, "every data GET is 423 while locked", refused)
        refused = []
        for path in ("/api/message", "/api/project/open", "/api/control", "/api/servers/save",
                     "/api/lock/settings", "/api/lock/change", "/api/attach/paste",
                     "/api/permission"):
            status, _ = call(base, token, path, {"text": "x", "tab": tab, "path": str(project)})
            if status != 423:
                refused.append((path, status))
        check(not refused, "every data POST is 423 while locked", refused)
        ok = [call(base, token, p)[0] for p in ("/api/lock",)]
        page = urllib.request.urlopen(f"{base}/?t={token}", timeout=10).status
        asset = urllib.request.urlopen(f"{base}/static/js/app.js?t={token}", timeout=10).status
        check(ok == [200] and page == 200 and asset == 200,
              "the page, its files and /api/lock still answer", (ok, page, asset))

        time.sleep(4)
        during = [e for t, e in main.items if t > locked_at + 0.2]
        check(not during, "the event stream sends nothing while locked",
              [e.get("type") for e in during][:5])

        # --- wrong passwords ----------------------------------------------
        waits = [call(base, token, "/api/lock/unlock", {"password": "wrong"})[1] for _ in range(3)]
        check([w.get("ok") for w in waits] == [False] * 3 and waits[2].get("wait", 0) > 0
              and waits[0].get("wait") == 0, "three wrong: the third starts a wait",
              waits)
        status, r = call(base, token, "/api/lock/unlock", {"password": PASSWORD})
        check(not r.get("ok") and r.get("wait", 0) > 0, "the right password inside the wait is refused",
              r)
        time.sleep(r.get("wait", 5) + 0.5)
        status, r = call(base, token, "/api/lock/unlock", {"password": PASSWORD})
        check(r.get("ok") is True, "the right password after the wait unlocks", r)
        check(keep.wait_for(lambda e: e.get("locked") is False and True, 3),
              "the lock stream says unlocked")
        held = main.wait_for(lambda e: e.get("tab") == tab and e.get("type") == "wrapper"
                             and e.get("subtype") == "init_info", 20)
        check(held, "what was held arrives after the unlock (init_info)")
        seqs = [e.get("seq") for _, e in main.items if e.get("seq")]
        check(seqs == sorted(seqs), "held events keep their order", seqs[:10])
        status, _ = call(base, token, "/api/tabs")
        check(status == 200, "data routes answer again", status)

        # --- nobody here ---------------------------------------------------
        call(base, token, "/api/lock/settings", {"focus": 5, "idle": 0})
        for _ in range(6):                         # 12 s of "here" every 2 s
            call(base, token, "/api/lock/alive", {})
            time.sleep(2)
        check(call(base, token, "/api/lock")[1].get("locked") is False,
              "a page saying 'here' keeps it open past focus")
        time.sleep(11)
        check(call(base, token, "/api/lock")[1].get("locked") is True,
              "nobody here for focus seconds locks it")
        status, r = call(base, token, "/api/lock/alive", {})
        check(r.get("locked") is True, "'here' does not unlock", r)

        # --- change / recover / remove --------------------------------------
        call(base, token, "/api/lock/unlock", {"password": PASSWORD})
        call(base, token, "/api/lock/settings", {"focus": 600, "idle": 0})
        status, r = call(base, token, "/api/lock/change", {"old": "nope", "new": "newpass1"})
        check(r.get("ok") is False, "change with the wrong old password is refused", r)
        status, r = call(base, token, "/api/lock/change", {"old": PASSWORD, "new": "newpass1"})
        check(r.get("ok") is True, "change with the right one", r)
        call(base, token, "/api/lock/now", {})
        check(call(base, token, "/api/lock/unlock", {"password": PASSWORD})[1].get("ok") is False
              and call(base, token, "/api/lock/unlock", {"password": "newpass1"})[1].get("ok") is True,
              "only the new password opens it")
        call(base, token, "/api/lock/now", {})
        status, r = call(base, token, "/api/lock/recover", {"code": "AAAA-BBBB", "password": "fresh123"})
        check(r.get("ok") is False, "a wrong recovery code is refused", r)
        status, r = call(base, token, "/api/lock/recover",
                         {"code": code.lower().replace("-", " "), "password": "fresh123"})
        new_code = r.get("recovery") or ""
        check(r.get("ok") is True and new_code and new_code != code,
              "the recovery code (any case, any separators) sets a new password and a new code", r)
        check(call(base, token, "/api/lock")[1].get("locked") is False, "recovery leaves it unlocked")
        call(base, token, "/api/lock/now", {})
        status, r = call(base, token, "/api/lock/recover", {"code": code, "password": "again123"})
        check(r.get("ok") is False, "the old recovery code works once only", r)
        check(call(base, token, "/api/lock/unlock", {"password": "fresh123"})[1].get("ok") is True,
              "the recovered password opens it")
        status, r = call(base, token, "/api/lock/remove", {"password": "wrong"})
        check(r.get("ok") is False and (state / "lock.json").exists(),
              "remove with the wrong password keeps the lock", r)
        main.close()
    finally:
        keep.close()
        kill(proc)

    # --- a restart ---------------------------------------------------------
    proc, base, token = boot(project, state)
    keep = Stream(base, token, "&lock=1")
    try:
        st = call(base, token, "/api/lock")[1]
        check(st.get("enabled") and st.get("locked"), "a restart with a record starts locked", st)
        status, _ = call(base, token, "/api/projects")
        check(status == 423, "and refuses data at once", status)
        (state / "lock.json").unlink()
        check(keep.wait_for(lambda e: e.get("locked") is False, 4),
              "the record deleted by hand unlocks it at once")
        check(call(base, token, "/api/projects")[0] == 200, "data answers with no record")
        call(base, token, "/api/lock/set", {"password": PASSWORD, "focus": 600, "idle": 0})
        status, r = call(base, token, "/api/lock/remove", {"password": PASSWORD})
        check(r.get("ok") is True and not (state / "lock.json").exists()
              and call(base, token, "/api/lock")[1].get("enabled") is False,
              "remove with the password: no record, nothing locked", r)
    finally:
        keep.close()
        kill(proc)


PAGE_PROBE = """
<pre id="probe-out" hidden></pre>
<script type="module">
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const SAID = __SAID__, PASSWORD = __PASSWORD__, APP = __APP__;
const out = {};
const flush = () => { document.getElementById("probe-out").textContent = "PROBE" + JSON.stringify(out) + "ENDPROBE"; };
const until = async (f, n = 80) => { for (let i = 0; i < n && !f(); i++) await sleep(100); flush(); return f(); };
const text = () => document.body.innerText;
const log = () => document.querySelector(".cell .log") || document.querySelector(".log");
async function submit(password) {
  const form = document.querySelector("#lock-screen form");
  form.querySelector("input[type=password]").value = password;
  form.requestSubmit();
}
(async () => {
  try {
    out.screen = !!(await until(() => document.getElementById("lock-screen")));
    out.title = document.querySelector("#lock-screen h2")?.textContent ?? "";
    await sleep(1500);                      // what a page would have drawn by now
    out.leakedLocked = text().includes(SAID) || !!(log() && log().textContent.includes(SAID));
    out.rowsLocked = log() ? log().childElementCount : 0;
    await submit("wrong password");
    out.wrong = await until(() => {
      const e = document.querySelector("#lock-screen .login-error");
      return e && !e.hidden && e.textContent;
    }, 60) || "";
    await submit(PASSWORD);
    out.gone = await until(() => !document.getElementById("lock-screen"), 100);
    out.shown = await until(() => log() && log().textContent.includes(SAID), 100);
    const title = document.title;
    // In place, as a window holding server tabs locks: it cannot reload.
    document.body.classList.add("hosted");
    const lock = await import("/static/js/lock.js");
    await lock.lockLocalNow();
    out.covered = document.body.classList.contains("pcg-locked")
      && !!document.getElementById("lock-screen");
    const l = log();
    out.hiddenLog = !l || getComputedStyle(l).visibility === "hidden";
    out.inert = !!l && !!l.closest("[inert]");
    out.lockedTitle = document.title === APP;
    await submit(PASSWORD);
    out.back = await until(() => !document.body.classList.contains("pcg-locked")
                                  && !document.getElementById("lock-screen"), 100);
    out.visibleAgain = !!log() && getComputedStyle(log()).visibility !== "hidden"
                       && !log().closest("[inert]");
    out.titleBack = document.title === title;
  } catch (err) {
    out.error = String((err && err.stack) || err);
  }
  document.getElementById("probe-out").textContent = "PROBE" + JSON.stringify(out) + "ENDPROBE";
})();
</script>
"""


def page_half(edition: str) -> None:
    from server import EDITIONS, PROJECTS_DIR, transcript_dir
    from test_layout import find_edge, measure
    import test_reload as tr

    static = HERE / EDITIONS[edition][0]
    probe = static / "_lock_probe.html"
    app_name = re.search(r'appName: "([^"]+)"',
                         (static / "strings.fa.js").read_text(encoding="utf-8")).group(1)
    page = (static / "index.html").read_text(encoding="utf-8")
    page = page.replace("{{VERSION}}", "0.0.0").replace("{{TITLE}}", "probe")
    marker = '<body class="app">'
    js = (PAGE_PROBE.replace("__SAID__", json.dumps(tr.ANSWERED))
          .replace("__PASSWORD__", json.dumps(PASSWORD)).replace("__APP__", json.dumps(app_name)))
    probe.write_text(page.replace(marker, marker + tr.NO_SSE, 1).replace("</body>", js + "</body>", 1),
                     encoding="utf-8")
    root = Path(tempfile.mkdtemp(prefix="pcg-lockpage-"))
    project = root / "project"
    project.mkdir()
    folder = PROJECTS_DIR / str(project).replace(":", "-").replace("\\", "-").replace("/", "-")
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{tr.SESSION_ID}.jsonl").write_text(tr.transcript_lines(project), encoding="utf-8")
    proc, base, token = boot(project, root / "state", edition)
    keep = Stream(base, token, "&lock=1")
    try:
        tab = call(base, token, "/api/session/resume",
                   {"session_id": tr.SESSION_ID, "path": str(project)})[1].get("tab", "")
        deadline = time.time() + 60
        while tab and time.time() < deadline:
            if call(base, token, "/api/control", {"tab": tab, "subtype": "get_context_usage"})[0] == 200:
                break
            time.sleep(0.5)
        call(base, token, "/api/lock/set", {"password": PASSWORD, "focus": 600, "idle": 0})
        call(base, token, "/api/lock/now", {})
        try:
            m = measure(find_edge(), f"{base}/static/{probe.name}?t={token}", 1280, 800)
        except Exception as err:                       # noqa: BLE001
            m = {"error": str(err)}
        where = f"[{edition}] "
        check(not m.get("error"), where + "the probe ran", m.get("error"))
        check(bool(m.get("screen")) and "قفل" in m.get("title", ""),
              where + "a locked load draws the lock screen", m.get("title"))
        check(m.get("leakedLocked") is False and not m.get("rowsLocked"),
              where + "and nothing of the conversation", (m.get("leakedLocked"), m.get("rowsLocked")))
        check(bool(m.get("wrong")), where + "a wrong password says so", m.get("wrong"))
        check(m.get("gone") and m.get("shown"), where + "the right one brings the transcript",
              (m.get("gone"), m.get("shown")))
        check(m.get("covered") and m.get("hiddenLog") and m.get("inert") and m.get("lockedTitle"),
              where + "locked in place: covered, hidden, inert, the title gone",
              {k: m.get(k) for k in ("covered", "hiddenLog", "inert", "lockedTitle")})
        check(m.get("back") and m.get("visibleAgain") and m.get("titleBack"),
              where + "and the password brings it back",
              {k: m.get(k) for k in ("back", "visibleAgain", "titleBack")})
    finally:
        keep.close()
        kill(proc)
        probe.unlink(missing_ok=True)
        transcripts = transcript_dir(project)
        for _ in range(20):
            shutil.rmtree(root, ignore_errors=True)
            if not root.exists():
                break
            time.sleep(0.25)
        if transcripts:
            shutil.rmtree(transcripts, ignore_errors=True)
        shutil.rmtree(folder, ignore_errors=True)


def servers_half(state: Path) -> None:
    os.environ["PCG_STATE_DIR"] = str(state)
    import servers

    a = servers.derive(PASSWORD, "00" * 16)
    check(a == servers.derive(PASSWORD, "00" * 16) and re.fullmatch(r"[0-9a-f]{64}", a)
          and a != servers.derive(PASSWORD, "01" * 16), "the key passphrase: ASCII, salted, stable")

    # A locked tab's server, with no passphrase in memory: refused before ssh.
    servers.save({"u@h": {"port": 8799, "name": "", "ssh_port": 22, "remote_port": 8765,
                          "lock": {"key": "id_" + "0" * 16, "salt": "00" * 16}}})
    rc, _, err = servers.run("u@h", "true")
    check(servers.classify(rc, err) == "locked", "a locked tab's server: no ssh without the password",
          err)
    check(servers.open_tunnel("u@h") == "locked", "and no tunnel either")
    row = servers.listing()[0]
    check(row.get("lock") and row.get("unlocked") is False, "the list says locked", row)

    # The askpass helper prints its secret file once and deletes it.
    secret = servers._secret_file("pass phrase ۱")
    helper = servers._askpass()
    env = {**os.environ, "PCG_SSH_SECRET_FILE": str(secret)}
    if sys.platform == "win32":
        done = subprocess.run(["cmd", "/c", str(helper)], capture_output=True, env=env)
    else:
        done = subprocess.run([str(helper)], capture_output=True, env=env)
    check(done.stdout.strip() == "pass phrase ۱".encode("utf-8") and not secret.exists(),
          "askpass prints the secret once and deletes it", (done.stdout, secret.exists()))
    check("PCG_SSH_SECRET" not in servers._base("x@y")[1], "no secret in ssh's environment")

    # A lock key, made with its passphrase through askpass (never on argv),
    # opens with it and only with it.
    keygen = servers._keygen()
    if shutil.which(keygen) or Path(keygen).exists():
        made = servers._new_key(PASSWORD, "u@h")
        check(made is not None and made[1].startswith("ssh-ed25519 ")
              and servers.LOCK_TAG in made[1], "a lock key is made, tagged, through askpass", made)
        if made:
            entry = {"lock": made[0]}
            right = servers.derive(PASSWORD, made[0]["salt"])
            check(servers._key_opens(entry, right) and not servers._key_opens(entry, "0" * 64),
                  "a lock key opens with its passphrase only")
            check(not list(state.glob("askpass-*.txt")), "no secret file is left behind")
            servers._drop_lock_key(entry)
            check(not servers.lock_key(entry).exists(), "removing it deletes both halves")
    else:
        print("skip ssh-keygen checks (none on this machine)")

    # The passphrase is held only while the window says someone is here.
    servers._hold("u@h", "x" * 64)
    check(servers._held("u@h") == "x" * 64 and servers.alive("u@h"), "held right after the unlock")
    servers._seen["u@h"] -= 30 + servers.LOCK_ALIVE_GRACE + 1
    check(servers._held("u@h") is None and "u@h" not in servers._secrets
          and servers.alive("u@h") is False, "forgotten focus + 4 s after the last 'here'")
    servers._hold("u@h", "x" * 64)
    servers.close("u@h")
    check(servers._held("u@h") is None, "closing the tunnel forgets it too")
    check("IdentityAgent=none" in servers.LOCK_SSH_OPTIONS
          and "AddKeysToAgent=no" in servers.LOCK_SSH_OPTIONS
          and "ControlPath=none" in servers.LOCK_SSH_OPTIONS,
          "a lock key never goes to ssh-agent or a shared connection")

    # authorized_keys: this PC's ordinary key and old lock keys go; the rest stay.
    sh = shutil.which("sh") or (r"C:\Program Files\Git\usr\bin\sh.exe"
                                if Path(r"C:\Program Files\Git\usr\bin\sh.exe").exists() else None)
    if sh:
        home = Path(tempfile.mkdtemp(prefix="pcg-home-"))
        (home / ".ssh").mkdir()
        tag = servers.LOCK_TAG + servers.pc_name()
        lines = ["ssh-ed25519 AAAAordinary me@pc",
                 "ssh-ed25519 AAAAother someone@else",
                 f"ssh-ed25519 AAAAoldlock {tag}:u@h",
                 f'from="10.0.0.1" ssh-ed25519 AAAAnewlock {tag}:u@h',
                 "ssh-ed25519 AAAAotherpc pcg-lock:OTHERPC:u@h",
                 'command="x" ssh-ed25519 AAAAordinary me@pc']
        (home / ".ssh" / "authorized_keys").write_text("\n".join(lines) + "\n", encoding="ascii",
                                                        newline="\n")
        script = servers.prune_script(keep="AAAAnewlock", drop="AAAAordinary")
        done = subprocess.run([sh, "-c", script], env={**os.environ, "HOME": str(home)},
                              capture_output=True)
        left = (home / ".ssh" / "authorized_keys").read_text(encoding="ascii").split("\n")
        check(done.returncode == 0 and [l for l in left if l] == [lines[1], lines[3], lines[4]],
              "prune keeps the others and the new lock key, drops ours", (done.stderr, left))
        shutil.rmtree(home, ignore_errors=True)
    else:
        print("skip prune check (no sh)")


def main() -> int:
    root = Path(tempfile.mkdtemp(prefix="pcg-lock-"))
    project = root / "project"
    project.mkdir()
    try:
        if os.environ.get("PCG_LOCK_ONLY") != "page":
            server_half(project, root / "state")
        for edition in ("web", "terminal"):
            page_half(edition)
        servers_half(root / "state2")
    finally:
        shutil.rmtree(root, ignore_errors=True)
    if failed:
        print(f"FAIL — {len(failed)} of {checks}")
        return 1
    print(f"PASS — {checks}/{checks}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

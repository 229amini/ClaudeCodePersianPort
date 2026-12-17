"""
SSH servers, managed from the window (pcg-kwk, wiki/linux-ssh.md).

The window on THIS PC lists the Linux servers it knows, opens one (an SSH tunnel
plus its own app window), closes the tunnel, and sets a new server up: the
password is asked once to install this PC's SSH key, and the app is copied and
installed there with install-linux.sh. Everything is plain OpenSSH; stdlib only.

State is %APPDATA%\\persian-claude\\tunnels.json, the same file connect.ps1
keeps, so connect.bat and the window agree on every server's local port. An
entry is {"port", "name", "ssh_port", "remote_port"}; connect.ps1's older bare
port number is read as {"port": n}.

Measured 2026-10-16 (Windows OpenSSH 9.5, Ubuntu 26.04 / OpenSSH 10):
- A password goes in through SSH_ASKPASS + SSH_ASKPASS_REQUIRE=force; a .cmd
  helper that prints the value with delayed expansion survives & ! ^ % in it.
- stdin to ssh must be BYTES: Python's text mode on Windows turns \\n into
  \\r\\n, and a password or script line then carries a \\r.
- OpenSSH 10's PerSourcePenalties drops every connection from an address for
  15 s or more after a failed login: "Connection closed" right after a wrong
  password means "wait", not "unreachable".

Imported lazily by server.py: a Linux server (install-linux.sh copies
server.py only) never needs it.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import re
import secrets
import shlex
import shutil
import socket
import subprocess
import sys
import tarfile
import threading
import time
import unicodedata
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
NEW_GROUP = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)

FIRST_LOCAL_PORT = 8701
DEFAULT_REMOTE_PORT = 8765
CONNECT_TIMEOUT = 10
TUNNEL_TIMEOUT = 20
TARGET_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}@[A-Za-z0-9.:_-]{1,253}$")

_lock = threading.RLock()

# A locked server's tab (wiki/app-lock.md): the passphrase of its own SSH key,
# derived from the tab's password, held only while the tab is unlocked, and
# the token of its window from the last open (for /api/lock/* through the
# tunnel). Never written anywhere.
_secrets: dict[str, str] = {}
_tokens: dict[str, str] = {}
# When the window last said someone is at this tab (/api/servers/lock/alive).
# The passphrase is forgotten `focus` + LOCK_ALIVE_GRACE seconds after that,
# on this server's clock: a tab closed, popped out or simply walked away from
# does not leave a usable key behind (review 2026-12-17).
_seen: dict[str, float] = {}
LOCK_ALIVE_GRACE = 4.0

LOCK_TAG = "pcg-lock:"
LOCK_MIN_PASSWORD = 8          # the key file can be copied and guessed at offline
LOCK_KEY_ROUNDS = "64"         # ssh-keygen -a: bcrypt rounds per guess
LOCK_PASS_ITERATIONS = 200_000
LOCK_FREE_TRIES = 3
LOCK_MAX_WAIT = 900


class Locked(Exception):
    """This server's tab is locked: its key cannot be used until the password
    is given again."""


# --- state -------------------------------------------------------------------

def state_dir() -> Path:
    # The gates' own (test_layout.boot_server): a harness page that restored the
    # PC's saved server tabs opened a real ssh tunnel, and headless Edge waited
    # on that frame forever (2026-10-18).
    if os.environ.get("PCG_STATE_DIR"):
        return Path(os.environ["PCG_STATE_DIR"])
    base = os.environ.get("APPDATA")
    return (Path(base) if base else Path.home() / ".config") / "persian-claude"


def state_file() -> Path:
    return state_dir() / "tunnels.json"


def load() -> dict[str, dict]:
    try:
        raw = json.loads(state_file().read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}
    out: dict[str, dict] = {}
    for target, value in (raw.items() if isinstance(raw, dict) else []):
        entry = {"port": value} if isinstance(value, int) else value
        if isinstance(entry, dict) and isinstance(entry.get("port"), int):
            out[target] = {"port": entry["port"],
                           "name": str(entry.get("name") or ""),
                           "ssh_port": int(entry.get("ssh_port") or 22),
                           "remote_port": int(entry.get("remote_port") or DEFAULT_REMOTE_PORT)}
            lock = entry.get("lock")
            if (isinstance(lock, dict) and isinstance(lock.get("salt"), str)
                    and re.fullmatch(r"id_[0-9a-f]{16}", str(lock.get("key") or ""))):
                out[target]["lock"] = dict(lock)
    return out


def save(entries: dict[str, dict]) -> None:
    state_dir().mkdir(parents=True, exist_ok=True)
    tmp = state_file().with_suffix(".tmp")
    tmp.write_text(json.dumps(entries, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, state_file())


def tabs_file() -> Path:
    return state_dir() / "tabs.json"


def load_tabs() -> dict:
    """The servers open as tabs in the window (js/hosts.js) and the one in
    front, kept here because the window's own origin changes every run."""
    try:
        raw = json.loads(tabs_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"tabs": [], "active": None}
    known = load()
    tabs = [t for t in raw.get("tabs", []) if isinstance(t, str) and t in known]         if isinstance(raw, dict) else []
    active = raw.get("active") if isinstance(raw, dict) else None
    return {"tabs": tabs, "active": active if active in tabs else None}


def save_tabs(tabs: list, active) -> None:
    known = load()
    tabs = [t for t in tabs if isinstance(t, str) and t in known][:32]
    state_dir().mkdir(parents=True, exist_ok=True)
    tmp = tabs_file().with_suffix(".tmp")
    tmp.write_text(json.dumps({"tabs": tabs, "active": active if active in tabs else None}),
                   encoding="utf-8")
    os.replace(tmp, tabs_file())


def port_open(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.3)
        return s.connect_ex(("127.0.0.1", port)) == 0


def listing() -> list[dict]:
    rows = []
    for target, e in load().items():
        user, _, host = target.partition("@")
        lock = e.get("lock")
        rows.append({"target": target, "user": user, "host": host, "name": e["name"] or host,
                     "ssh_port": e["ssh_port"], "port": e["port"], "open": port_open(e["port"]),
                     "lock": {"focus": int(lock.get("focus") or 30),
                              "idle": int(lock.get("idle") or 0)} if lock else None,
                     "unlocked": bool(lock) and _held(target) is not None})
    rows.sort(key=lambda r: r["name"].lower())
    return rows


def upsert(user: str, host: str, ssh_port: int, name: str, was: str | None) -> str:
    """Add or edit one server; returns its target. A NEW one takes the first
    local port from 8701 that no server has and nothing listens on; an edited
    one keeps its port, so its zoom and layout (per origin) stay."""
    target = f"{user}@{host}"
    if not TARGET_RE.match(target):
        raise ValueError("address")
    if not 1 <= ssh_port <= 65535:
        raise ValueError("port")
    with _lock:
        entries = load()
        old = entries.pop(was, None) if was and was != target else entries.get(target)
        if was and was != target and old:
            close(was, entries_hint=old)
        if old:
            port = old["port"]
        else:
            taken = {e["port"] for e in entries.values()}
            port = FIRST_LOCAL_PORT
            while port in taken or port_open(port):
                port += 1
        entries[target] = {"port": port, "name": name.strip()[:64],
                           "ssh_port": ssh_port,
                           "remote_port": (old or {}).get("remote_port", DEFAULT_REMOTE_PORT)}
        if old and old.get("lock"):
            entries[target]["lock"] = old["lock"]
            if was and was != target:
                _forget(was)                 # renamed: unlock it again
        save(entries)
    return target


def remove(target: str) -> None:
    with _lock:
        entries = load()
        entry = entries.pop(target, None)
        if entry:
            close(target, entries_hint=entry)
            save(entries)
            _drop_lock_key(entry)
        _forget(target)
        _tokens.pop(target, None)


# --- ssh ---------------------------------------------------------------------

def ssh_bin() -> str | None:
    found = shutil.which("ssh")
    if found:
        return found
    fallback = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "OpenSSH" / "ssh.exe"
    return str(fallback) if fallback.exists() else None


def _askpass() -> Path:
    """A helper that prints the file PCG_SSH_SECRET_FILE names and deletes it:
    the one channel OpenSSH takes a password or a key passphrase from with no
    terminal. Not the environment: a tunnel's ssh runs for hours, and any
    program of this user can read a process's environment (Process Explorer
    shows it) -- the passphrase of a locked tab's key would sit there."""
    state_dir().mkdir(parents=True, exist_ok=True)
    # PCG_SSH_SECRET_KEEP: ssh-keygen asks twice for a new passphrase; the
    # caller deletes the file when it returns.
    if sys.platform == "win32":
        path = state_dir() / "askpass.cmd"
        body = ('@echo off\r\ntype "%PCG_SSH_SECRET_FILE%" 2>nul\r\n'
                'if not defined PCG_SSH_SECRET_KEEP del /q "%PCG_SSH_SECRET_FILE%" >nul 2>&1\r\n')
    else:
        path = state_dir() / "askpass.sh"
        body = ('#!/bin/sh\ncat "$PCG_SSH_SECRET_FILE" 2>/dev/null\n'
                '[ -n "$PCG_SSH_SECRET_KEEP" ] || rm -f "$PCG_SSH_SECRET_FILE"\n')
    if not path.exists() or path.read_text(encoding="ascii", errors="replace") != body:
        path.write_text(body, encoding="ascii", newline="")
        if sys.platform != "win32":
            os.chmod(path, 0o700)
    return path


def _secret_file(secret: str) -> Path:
    """One use: the askpass helper deletes it as it prints it."""
    state_dir().mkdir(parents=True, exist_ok=True)
    path = state_dir() / f"askpass-{secrets.token_hex(8)}.txt"
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as handle:
        handle.write(secret.encode("utf-8"))
    return path


def _sweep_secret_files() -> None:
    """A secret file outlives its ssh only if this process died in between."""
    try:
        for path in state_dir().glob("askpass-*.txt"):
            try:
                if time.time() - path.stat().st_mtime > 120:
                    path.unlink()
            except OSError:
                pass
    except OSError:
        pass


_sweep_secret_files()


# Lock-key connections take nothing from the person's ~/.ssh/config that
# would keep the decrypted key, or the connection, usable without the
# password: no agent (Windows' ssh-agent keeps keys across reboots), no
# shared master connection.
LOCK_SSH_OPTIONS = ["-o", "IdentitiesOnly=yes", "-o", "AddKeysToAgent=no",
                    "-o", "IdentityAgent=none", "-o", "ControlMaster=no",
                    "-o", "ControlPath=none", "-o", "PasswordAuthentication=no",
                    "-o", "KbdInteractiveAuthentication=no", "-o", "NumberOfPasswordPrompts=1"]


def _drop_file(path: Path | None) -> None:
    if path is not None:
        try:
            path.unlink()
        except OSError:
            pass


def _base(target: str, password: str | None = None) -> tuple[list[str], dict, Path | None]:
    """argv and environment for ssh to TARGET, and the secret file to delete
    once ssh is done with it (None when there is none). A locked tab's
    server is reached with its own key only; raises Locked while the tab is."""
    ssh = ssh_bin()
    if not ssh:
        raise FileNotFoundError("ssh")
    e = load().get(target) or {}
    args = [ssh, "-o", f"ConnectTimeout={CONNECT_TIMEOUT}",
            "-o", "StrictHostKeyChecking=accept-new", "-p", str(e.get("ssh_port", 22))]
    env = dict(os.environ)
    env.pop("PCG_SSH_SECRET", None)
    secret = None
    if password is not None:
        args += ["-o", "PubkeyAuthentication=no", "-o", "NumberOfPasswordPrompts=1"]
        secret = password
    elif e.get("lock"):
        secret = _held(target)
        if not secret:
            raise Locked(target)
        args += ["-i", str(lock_key(e)), *LOCK_SSH_OPTIONS]
    else:
        args += ["-o", "BatchMode=yes"]
    path = None
    if secret is not None:
        path = _secret_file(secret)
        env.update(SSH_ASKPASS=str(_askpass()), SSH_ASKPASS_REQUIRE="force",
                   PCG_SSH_SECRET_FILE=str(path), DISPLAY=env.get("DISPLAY", ":0"))
    return args, env, path


def run(target: str, script: str, password: str | None = None,
        stdin: bytes | None = None, timeout: float = 30) -> tuple[int, str, str]:
    """Run SCRIPT on the server with sh. With STDIN, the script is the
    command line; without, the script itself goes in on stdin (no quoting
    to get wrong on either side)."""
    try:
        args, env, secret_file = _base(target, password)
    except Locked:
        return 255, "", "pcg: locked"
    if stdin is None:
        args += [target, "sh", "-s"]
        stdin = script.replace("\r\n", "\n").encode("utf-8")
    else:
        args += [target, script]
    try:
        done = subprocess.run(args, input=stdin, capture_output=True, env=env,
                              timeout=timeout, creationflags=NO_WINDOW)
    except subprocess.TimeoutExpired:
        return 124, "", "timed out"
    finally:
        _drop_file(secret_file)
    return (done.returncode, done.stdout.decode("utf-8", "replace"),
            done.stderr.decode("utf-8", "replace"))


def classify(rc: int, err: str) -> str | None:
    """What went wrong, as one of the window's words, or None if nothing."""
    if rc == 0:
        return None
    low = err.lower()
    if "pcg: locked" in low:
        return "locked"
    if "remote host identification has changed" in low or "host key verification failed" in low:
        return "hostkey"
    if "permission denied" in low:
        return "auth"
    if "could not resolve" in low or "name or service not known" in low:
        return "resolve"
    if "connection closed" in low or "connection reset" in low:
        return "penalty"
    if "timed out" in low or "no route" in low or "refused" in low or "unreachable" in low:
        return "unreachable"
    if rc == 124:
        return "unreachable"
    return "other"


PROBE = r"""
TOK="${XDG_CONFIG_HOME:-$HOME/.config}/persian-claude/token"
APP="${XDG_DATA_HOME:-$HOME/.local/share}/persian-claude/server.py"
[ -s "$TOK" ] && echo "token=$(head -n1 "$TOK")"
PF="${XDG_CONFIG_HOME:-$HOME/.config}/persian-claude/port"
UNIT="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user/persian-claude.service"
if [ -s "$PF" ]; then echo "port=$(head -n1 "$PF")"
elif [ -f "$UNIT" ]; then echo "port=$(sed -n 's/.*--port \([0-9][0-9]*\).*/\1/p' "$UNIT" | head -n1)"; fi
[ -f "$APP" ] && echo "version=$(sed -n 's/.*"static-terminal".*"\([0-9][0-9.]*\)").*/\1/p' "$APP" | head -n1)"
C="$(command -v claude 2>/dev/null)"; [ -z "$C" ] && [ -x "$HOME/.local/bin/claude" ] && C="$HOME/.local/bin/claude"
echo "claude=$C"
echo "python=$(python3 -c 'import sys; print("%d.%d" % sys.version_info[:2])' 2>/dev/null)"
echo "service=$(systemctl --user is-active persian-claude 2>/dev/null)"
echo "host=$(hostname)"
"""


def _facts(target: str) -> tuple[str | None, list[str], dict]:
    """PROBE over a key login: (problem, stderr tail, facts). The server's own
    port, when it reports one, is written into the entry: a second user on
    the same box listens on 8766, and a tunnel to 8765 would land on the
    FIRST user's window."""
    rc, out, err = run(target, PROBE)
    problem = classify(rc, err)
    if problem:
        return problem, err.strip().splitlines()[-1:] or [""], {}
    facts = dict(line.split("=", 1) for line in out.splitlines() if "=" in line)
    port = facts.get("port", "")
    if port.isdigit() and 1 <= int(port) <= 65535:
        with _lock:
            entries = load()
            if target in entries and entries[target]["remote_port"] != int(port):
                entries[target]["remote_port"] = int(port)
                save(entries)
    return None, [], facts


def probe(target: str) -> dict:
    """What the server has, over a key login. Never returns the token."""
    problem, detail, facts = _facts(target)
    if problem:
        return {"ok": False, "error": problem, "detail": detail}
    python = facts.get("python", "")
    try:
        py_ok = tuple(int(p) for p in python.split(".")) >= (3, 10)
    except ValueError:
        py_ok = False
    return {"ok": True, "installed": bool(facts.get("token")) and bool(facts.get("version")),
            "version": facts.get("version") or None, "claude": bool(facts.get("claude")),
            "python": python or None, "python_ok": py_ok,
            "service": facts.get("service") or None, "hostname": facts.get("host") or None}


def key_path() -> Path:
    return Path.home() / ".ssh" / "id_ed25519"


def ensure_key() -> Path:
    """This PC's key, made once (no passphrase: the tunnel runs unattended)."""
    key = key_path()
    if not key.exists():
        key.parent.mkdir(parents=True, exist_ok=True)
        keygen = shutil.which("ssh-keygen") or str(Path(ssh_bin() or "ssh").with_name(
            "ssh-keygen.exe" if sys.platform == "win32" else "ssh-keygen"))
        subprocess.run([keygen, "-q", "-t", "ed25519", "-N", "", "-C",
                        f"persian-claude@{socket.gethostname()}", "-f", str(key)],
                       capture_output=True, timeout=30, creationflags=NO_WINDOW, check=True)
    return key.with_suffix(".pub")


ADD_KEY = ("umask 077; mkdir -p ~/.ssh; k=$(cat); "
           "grep -qxF \"$k\" ~/.ssh/authorized_keys 2>/dev/null || printf '%s\\n' \"$k\" >> ~/.ssh/authorized_keys")
LOCK_RECORD = '"${XDG_CONFIG_HOME:-$HOME/.config}/persian-claude/lock.json"'


def pc_name() -> str:
    return re.sub(r"[^A-Za-z0-9._-]", "_", socket.gethostname())[:64] or "pc"


def prune_script(keep: str = "", drop: str = "") -> str:
    """authorized_keys without this PC's old ways in: the line whose key is
    DROP (this PC's own key) and every lock key this PC made except KEEP.
    Key bodies compared, so a line with options in front still matches.
    Rewritten in place (cat >), so the file keeps its mode and owner."""
    tag = LOCK_TAG + pc_name() + ":"
    return (f"f=\"$HOME/.ssh/authorized_keys\"; [ -f \"$f\" ] || exit 0\n"
            f"awk -v keep={shlex.quote(keep)} -v drop={shlex.quote(drop)} -v tag={shlex.quote(tag)} "
            "'{ body = \"\"; for (i = 1; i <= NF; i++) if ($i ~ /^AAAA/) { body = $i; break }\n"
            "  if (drop != \"\" && body == drop) next\n"
            "  if (index($0, tag) > 0 && body != keep) next\n"
            "  print }' \"$f\" > \"$f.pcg\" && cat \"$f.pcg\" > \"$f\"; rc=$?; rm -f \"$f.pcg\"; exit $rc\n")


def _body(pub: str) -> str:
    return next((part for part in pub.split() if part.startswith("AAAA")), "")


def install_key(target: str, password: str) -> str | None:
    """Put this PC's public key on the server with the password, once.
    Returns None, or the reason it did not take.

    The SSH password is also the way back from a forgotten tab password
    (wiki/app-lock.md): only someone who has it gets here, so this clears the
    server's lock record and every lock key this PC put there, and this PC
    forgets its own copy of that key."""
    try:
        pub = ensure_key().read_bytes().strip() + b"\n"
    except (OSError, subprocess.SubprocessError):
        return "keygen"
    script = (ADD_KEY + "\n" + prune_script() + "\nrm -f " + LOCK_RECORD + "\n")
    rc, _, err = run(target, "sh -c " + shlex.quote(script), password=password, stdin=pub)
    problem = classify(rc, err)
    if problem:
        return problem
    with _lock:
        entries = load()
        lock = (entries.get(target) or {}).pop("lock", None)
        if lock:
            save(entries)
            _drop_lock_key({"lock": lock})
    _forget(target)
    rc, _, err = run(target, "true")
    return classify(rc, err)


def forget_host_key(target: str) -> None:
    """The server was reinstalled (or a VM got another's address): drop the
    old key so accept-new takes the new one. Only on the person's click."""
    host = target.partition("@")[2]
    e = load().get(target) or {}
    keygen = shutil.which("ssh-keygen") or "ssh-keygen"
    for name in (host, f"[{host}]:{e.get('ssh_port', 22)}"):
        subprocess.run([keygen, "-R", name], capture_output=True, timeout=15,
                       creationflags=NO_WINDOW)


# --- install on the server ---------------------------------------------------

LINUX_PAYLOAD = ("server.py", "install-linux.sh", "static-terminal", "assets")


def payload() -> bytes:
    """The app as install-linux.sh expects to find it beside itself, gzipped
    tar, LF scripts (a Windows checkout may hold CRLF)."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name in LINUX_PAYLOAD:
            src = HERE / name
            if name.endswith(".sh"):
                data = src.read_bytes().replace(b"\r\n", b"\n")
                info = tarfile.TarInfo(name)
                info.size, info.mode, info.mtime = len(data), 0o755, int(time.time())
                tar.addfile(info, io.BytesIO(data))
            else:
                tar.add(src, arcname=name,
                        filter=lambda i: None if "__pycache__" in i.name or i.name.endswith(
                            ("_probe.html",)) else i)
    return buf.getvalue()


INSTALL = ('d=$(mktemp -d) && tar -xzf - -C "$d" && bash "$d/install-linux.sh" --yes; '
           'rc=$?; rm -rf "$d"; exit $rc')


class InstallJob:
    """One install per server at a time, its output kept for the window to
    poll (the way LoginFlow is polled)."""

    jobs: dict[str, "InstallJob"] = {}

    def __init__(self, target: str) -> None:
        self.target = target
        self.lines: list[str] = []
        self.rc: int | None = None

    @classmethod
    def start(cls, target: str) -> "InstallJob":
        with _lock:
            job = cls.jobs.get(target)
            if job and job.rc is None:
                return job
            job = cls.jobs[target] = InstallJob(target)
        threading.Thread(target=job._run, daemon=True).start()
        return job

    def _run(self) -> None:
        try:
            data = payload()
            args, env, secret_file = _base(self.target)
            try:
                proc = subprocess.Popen(args + [self.target, INSTALL], stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                        env=env, creationflags=NO_WINDOW)
                threading.Thread(target=self._feed, args=(proc, data), daemon=True).start()
                for raw in proc.stdout:
                    self.lines.append(raw.decode("utf-8", "replace").rstrip())
                self.rc = proc.wait(timeout=600)
            finally:
                _drop_file(secret_file)
        except Exception as err:                                  # noqa: BLE001
            self.lines.append(f"!! {err}")
            self.rc = 1

    @staticmethod
    def _feed(proc: subprocess.Popen, data: bytes) -> None:
        try:
            proc.stdin.write(data)
            proc.stdin.close()
        except OSError:
            pass

    def state(self) -> dict:
        return {"running": self.rc is None, "rc": self.rc, "lines": self.lines[-200:]}


# --- the tunnel and the window -----------------------------------------------

def _tunnel_pids(port: int) -> list[int]:
    """Every ssh process forwarding PORT, whoever started it (this window or
    connect.bat)."""
    pattern = f"-L {port}:127.0.0.1:"
    if sys.platform == "win32":
        script = ("Get-CimInstance Win32_Process -Filter \"Name = 'ssh.exe'\" | "
                  f"Where-Object {{ $_.CommandLine -like '*{pattern}*' }} | "
                  "ForEach-Object { $_.ProcessId }")
        encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
        done = subprocess.run(["powershell", "-NoProfile", "-NonInteractive",
                               "-EncodedCommand", encoded],
                              capture_output=True, text=True, timeout=30, creationflags=NO_WINDOW)
    else:
        done = subprocess.run(["pgrep", "-f", pattern], capture_output=True, text=True, timeout=10)
    return [int(p) for p in done.stdout.split() if p.isdigit()]


def close(target: str, entries_hint: dict | None = None) -> int:
    _forget(target)
    entry = entries_hint or load().get(target)
    if not entry:
        return 0
    pids = _tunnel_pids(entry["port"])
    for pid in pids:
        try:
            if sys.platform == "win32":
                subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True,
                               timeout=10, creationflags=NO_WINDOW)
            else:
                os.kill(pid, 15)
        except (OSError, subprocess.SubprocessError):
            pass
    return len(pids)


def open_tunnel(target: str) -> str | None:
    """The tunnel up (it may already be), or the reason it is not."""
    entry = load().get(target)
    if not entry:
        return "unknown"
    if port_open(entry["port"]):
        return None
    try:
        args, env, secret_file = _base(target)
    except Locked:
        return "locked"
    forward = f"{entry['port']}:127.0.0.1:{entry['remote_port']}"
    # Detached from this server: the tunnel belongs to the server's window,
    # which outlives the local window that opened it.
    try:
        subprocess.Popen(args + ["-N", "-o", "ExitOnForwardFailure=yes",
                                 "-o", "ServerAliveInterval=30", "-o", "ServerAliveCountMax=3",
                                 "-L", forward, target],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, env=env,
                         creationflags=NO_WINDOW | NEW_GROUP,
                         start_new_session=sys.platform != "win32")
        deadline = time.monotonic() + TUNNEL_TIMEOUT
        while time.monotonic() < deadline:
            if port_open(entry["port"]):
                return None
            time.sleep(0.3)
        return "tunnel"
    finally:
        _drop_file(secret_file)   # the helper deleted it already if ssh asked


def open_server(target: str, launch=None) -> dict:
    """Tunnel + the server's own app window (LAUNCH is server.launch_window),
    or, with no LAUNCH, the address for a tab in THIS window (js/hosts.js):
    the token goes only to the window of the person who could read it off
    the server with their own key anyway."""
    problem, _, facts = _facts(target)
    secret = facts.get("token", "")
    if problem or len(secret) < 32:
        return {"ok": False, "error": problem or "notinstalled"}
    _tokens[target] = secret
    problem = open_tunnel(target)
    if problem:
        return {"ok": False, "error": problem}
    port = load()[target]["port"]
    url = f"http://127.0.0.1:{port}/?t={secret}"
    if launch is None:
        return {"ok": True, "url": url, "port": port}
    launch(url)
    return {"ok": True}


# --- a locked tab (wiki/app-lock.md) -----------------------------------------
#
# Setting a lock on a server's tab gives this PC a key of its own for that
# server, encrypted with a passphrase derived from the tab's password, and
# takes this PC's ordinary key off the server: without the password nothing on
# this PC -- the window, a terminal, a copied key file -- gets a shell there.
# The server's window keeps its own record of the same password (server.py
# AppLock), so its tunnel, if one is still up, shows nothing either.
#
# The way back from a forgotten password is the server's SSH password:
# remove the server, add it again (install_key clears both).

def lock_key(entry: dict) -> Path:
    return state_dir() / "keys" / str((entry.get("lock") or {}).get("key") or "id_none")


def _drop_lock_key(entry: dict) -> None:
    if not (entry.get("lock") or {}).get("key"):
        return
    key = lock_key(entry)
    for path in (key, key.with_name(key.name + ".pub")):
        try:
            path.unlink()
        except OSError:
            pass


def _held(target: str) -> str | None:
    """The tab's key passphrase while someone is at the tab, else None (and
    forgotten)."""
    secret = _secrets.get(target)
    if secret is None:
        return None
    lock = (load().get(target) or {}).get("lock") or {}
    window = int(lock.get("focus") or 30) + LOCK_ALIVE_GRACE
    if time.monotonic() - _seen.get(target, 0.0) > window:
        _forget(target)
        return None
    return secret


def _hold(target: str, secret: str) -> None:
    _secrets[target] = secret
    _seen[target] = time.monotonic()


def _forget(target: str) -> None:
    _secrets.pop(target, None)
    _seen.pop(target, None)


def alive(target: str) -> bool:
    """The window says someone is at this tab. False when it is locked."""
    if _held(target) is None:
        return False
    _seen[target] = time.monotonic()
    return True


def _keygen() -> str:
    return shutil.which("ssh-keygen") or str(Path(ssh_bin() or "ssh").with_name(
        "ssh-keygen.exe" if sys.platform == "win32" else "ssh-keygen"))


def _keygen_run(args: list[str], passphrase: str, timeout: float = 60) -> subprocess.CompletedProcess:
    """ssh-keygen with the passphrase through askpass, never on its command
    line (which any program of this user, and an audit log, can read)."""
    path = _secret_file(passphrase)
    env = {**os.environ, "SSH_ASKPASS": str(_askpass()), "SSH_ASKPASS_REQUIRE": "force",
           "PCG_SSH_SECRET_FILE": str(path), "PCG_SSH_SECRET_KEEP": "1",
           "DISPLAY": os.environ.get("DISPLAY", ":0")}
    try:
        return subprocess.run([_keygen(), *args], capture_output=True, timeout=timeout, env=env,
                              stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
    finally:
        _drop_file(path)


def derive(password: str, salt: str) -> str:
    """The key's passphrase: ASCII whatever the password's script, and one
    more slow step per guess for anyone who copies the key file."""
    raw = unicodedata.normalize("NFC", password).encode("utf-8")
    return hashlib.pbkdf2_hmac("sha256", raw, bytes.fromhex(salt), LOCK_PASS_ITERATIONS).hex()


def _key_opens(entry: dict, passphrase: str) -> bool:
    """Does PASSPHRASE open this tab's key? Checked here, on this PC, so a
    wrong password costs no login on the server (and no 15 s penalty)."""
    try:
        done = _keygen_run(["-y", "-f", str(lock_key(entry))], passphrase, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return False
    return done.returncode == 0 and done.stdout.strip().startswith(b"ssh-")


def _new_key(password: str, target: str) -> tuple[dict, str] | None:
    """A fresh lock key for TARGET: ({"key", "salt"}, its public line), or
    None when ssh-keygen failed."""
    lock = {"key": "id_" + secrets.token_hex(8), "salt": secrets.token_hex(16)}
    key = lock_key({"lock": lock})
    key.parent.mkdir(parents=True, exist_ok=True)
    try:
        done = _keygen_run(["-q", "-t", "ed25519", "-a", LOCK_KEY_ROUNDS,
                            "-C", f"{LOCK_TAG}{pc_name()}:{target}", "-f", str(key)],
                           derive(password, lock["salt"]))
        pub = key.with_name(key.name + ".pub").read_text(encoding="ascii").strip()
    except (OSError, subprocess.SubprocessError):
        _drop_lock_key({"lock": lock})
        return None
    if done.returncode != 0 or not _key_opens({"lock": lock}, derive(password, lock["salt"])):
        _drop_lock_key({"lock": lock})
        return None
    return lock, pub


def _plain(target: str, script: str = "true") -> tuple[int, str, str]:
    """SCRIPT through whatever THIS PC can log in with WITHOUT the tab's
    password: its default keys and its ssh-agent, never a password. Used to
    prove that a locked server refuses exactly that, and that an unlocked one
    takes the ordinary key again."""
    ssh = ssh_bin()
    if not ssh:
        return 255, "", "no ssh"
    e = load().get(target) or {}
    args = [ssh, "-o", f"ConnectTimeout={CONNECT_TIMEOUT}", "-o", "StrictHostKeyChecking=accept-new",
            "-o", "BatchMode=yes", "-o", "PasswordAuthentication=no",
            "-o", "KbdInteractiveAuthentication=no", "-p", str(e.get("ssh_port", 22)),
            target, script]
    try:
        done = subprocess.run(args, capture_output=True, timeout=30, stdin=subprocess.DEVNULL,
                              creationflags=NO_WINDOW)
    except subprocess.TimeoutExpired:
        return 124, "", "timed out"
    return (done.returncode, done.stdout.decode("utf-8", "replace"),
            done.stderr.decode("utf-8", "replace"))


def _wait(target: str) -> int:
    lock = (load().get(target) or {}).get("lock") or {}
    return max(0, int(float(lock.get("next_at") or 0) - time.time() + 0.999))


def _count(target: str, ok: bool) -> int:
    """Wrong passwords, counted in tunnels.json: a restart keeps the wait."""
    with _lock:
        entries = load()
        lock = (entries.get(target) or {}).get("lock")
        if not lock:
            return 0
        fails = 0 if ok else int(lock.get("fails") or 0) + 1
        delay = 0 if fails < LOCK_FREE_TRIES else min(LOCK_MAX_WAIT,
                                                      5 * 2 ** (fails - LOCK_FREE_TRIES))
        if fails != int(lock.get("fails") or 0) or lock.get("next_at"):
            lock.update(fails=fails, next_at=time.time() + delay if delay else 0)
            save(entries)
        return delay


def _check_password(target: str, password: str) -> dict | None:
    """None when PASSWORD is this tab's; else the reply that says why not."""
    entry = load().get(target) or {}
    lock = entry.get("lock")
    if not lock:
        return {"ok": False, "error": "nolock"}
    wait = _wait(target)
    if wait:
        return {"ok": False, "error": "wait", "wait": wait}
    if not isinstance(password, str) or not password or len(password) > 1024:
        return {"ok": False, "error": "badpass", "wait": 0}
    if not _key_opens(entry, derive(password, lock["salt"])):
        return {"ok": False, "error": "badpass", "wait": _count(target, False)}
    _count(target, True)
    return None


def _tunnel_ours(port: int) -> bool:
    """Is what listens on PORT an ssh tunnel forwarding PORT? Anything else
    there (a program that took the port first) would be handed the password
    and the server's token by _remote."""
    if sys.platform == "win32":
        script = (f"$o = @((Get-NetTCPConnection -State Listen -LocalPort {port} "
                  "-ErrorAction SilentlyContinue).OwningProcess); "
                  "Get-CimInstance Win32_Process -Filter \"Name = 'ssh.exe'\" | "
                  f"Where-Object {{ $_.CommandLine -like '*-L {port}:127.0.0.1:*' "
                  "-and $o -contains $_.ProcessId } | ForEach-Object { $_.ProcessId }")
        encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
        try:
            done = subprocess.run(["powershell", "-NoProfile", "-NonInteractive",
                                   "-EncodedCommand", encoded], capture_output=True, text=True,
                                  timeout=30, creationflags=NO_WINDOW)
        except (OSError, subprocess.SubprocessError):
            return False
        return any(p.isdigit() for p in done.stdout.split())
    try:
        done = subprocess.run(["ss", "-ltnpH", f"sport = :{port}"], capture_output=True,
                              text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return False
    for pid in re.findall(r"pid=(\d+)", done.stdout):
        try:
            argv = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")
        except OSError:
            continue
        if f"{port}:127.0.0.1:".encode() in b" ".join(argv) and Path(argv[0].decode()).name == "ssh":
            return True
    return False


_NO_PROXY = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _remote(target: str, path: str, body: dict, timeout: float = 30) -> tuple[int, dict]:
    """POST to the server's own window through its tunnel, with the token the
    last open read off the server. (0, {}) when there is no way through, or
    when what listens on the port is not our tunnel."""
    entry = load().get(target)
    token = _tokens.get(target)
    if not entry or not token or not _tunnel_ours(entry["port"]):
        return 0, {}
    request = urllib.request.Request(
        f"http://127.0.0.1:{entry['port']}{path}", data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", "X-Auth-Token": token}, method="POST")
    try:
        with _NO_PROXY.open(request, timeout=timeout) as reply:
            return reply.status, json.loads(reply.read() or b"{}")
    except urllib.error.HTTPError as err:
        try:
            return err.code, json.loads(err.read() or b"{}")
        except ValueError:
            return err.code, {}
    except (OSError, ValueError):
        return 0, {}


def unlock(target: str, password: str) -> dict:
    """The tab's password: opens its key (checked on this PC first), the
    tunnel, and the server window's own lock. {"ok", "url", "port"} like
    open_server, or why not."""
    entry = load().get(target)
    if not entry:
        return {"ok": False, "error": "unknown"}
    if not entry.get("lock"):
        return open_server(target)
    refused = _check_password(target, password)
    if refused:
        return refused
    _hold(target, derive(password, entry["lock"]["salt"]))
    opened = open_server(target)
    if not opened.get("ok"):
        return {**opened, "unlocked": True}
    status, reply = _remote(target, "/api/lock/unlock", {"password": password})
    if status == 200 and not reply.get("ok"):
        # This PC's key took the password and the server's record did not:
        # changed from another PC. The server's word is the one for its window.
        return {"ok": False, "error": "remotepass", "wait": int(reply.get("wait") or 0),
                "unlocked": True}
    return opened


def lock_now(target: str) -> None:
    """The tab was left or nobody is here: forget the passphrase, and lock the
    server's window too if a tunnel to it is up."""
    _forget(target)
    entry = load().get(target)
    if entry and entry.get("lock") and port_open(entry["port"]):
        _remote(target, "/api/lock/now", {}, timeout=5)


def _set_entry_lock(target: str, lock: dict | None) -> None:
    with _lock:
        entries = load()
        if target in entries:
            if lock is None:
                entries[target].pop("lock", None)
            else:
                entries[target]["lock"] = lock
            save(entries)


def set_lock(target: str, password: str, focus: int, idle: int) -> dict:
    """Lock this server's tab. Done only when, at the end, a login from this
    PC WITHOUT the password is refused; otherwise everything is undone."""
    entry = load().get(target)
    if not entry:
        return {"ok": False, "error": "unknown"}
    if entry.get("lock"):
        return {"ok": False, "error": "exists"}
    if not isinstance(password, str) or len(password) < LOCK_MIN_PASSWORD or len(password) > 1024:
        return {"ok": False, "error": "short"}
    opened = open_server(target)              # the ordinary key still works, and the token
    if not opened.get("ok"):
        return opened
    made = _new_key(password, target)
    if made is None:
        return {"ok": False, "error": "keygen"}
    lock, pub = made
    lock.update(focus=focus, idle=idle, fails=0, next_at=0)
    rc, _, err = run(target, ADD_KEY, stdin=(pub + "\n").encode("ascii"))
    problem = classify(rc, err)
    if problem:
        _drop_lock_key({"lock": lock})
        return {"ok": False, "error": problem}
    status, reply = _remote(target, "/api/lock/set", {"password": password, "focus": focus,
                                                      "idle": idle, "min": LOCK_MIN_PASSWORD})
    if status != 200 or not reply.get("ok"):
        run(target, prune_script())          # the new key goes again
        _drop_lock_key({"lock": lock})
        return {"ok": False, "error": "oldserver" if status == 404 else
                ("exists" if status == 409 else "other")}
    _set_entry_lock(target, lock)
    _hold(target, derive(password, lock["salt"]))

    def undo(problem: str) -> dict:
        """Back to before: the ordinary key on the server (through the lock
        key, which still works), no record there, no lock key anywhere."""
        try:
            ordinary = ensure_key().read_bytes().strip() + b"\n"
            run(target, ADD_KEY, stdin=ordinary)
        except (OSError, subprocess.SubprocessError):
            pass
        _remote(target, "/api/lock/unlock", {"password": password})
        _remote(target, "/api/lock/remove", {"password": password})
        _set_entry_lock(target, None)
        _forget(target)
        _plain(target, prune_script())       # every lock key of this PC
        _drop_lock_key({"lock": lock})
        return {"ok": False, "error": problem}

    rc, _, err = run(target, "true")         # through the new key
    problem = classify(rc, err)
    if problem:
        return undo(problem)
    # The old ways in go: this PC's ordinary key and any earlier lock key.
    try:
        ordinary = _body(ensure_key().read_text(encoding="ascii"))
    except (OSError, subprocess.SubprocessError):
        return undo("keygen")
    rc, _, err = run(target, prune_script(keep=_body(pub), drop=ordinary))
    if classify(rc, err):
        return undo("prune")
    # The proof: nothing this PC holds gets in without the password (another
    # key in ~/.ssh, one in ssh-agent, one the server has by another name).
    rc, _, err = _plain(target)
    if rc == 0:
        return undo("otherkey")
    if classify(rc, err) != "auth":
        return undo("verify")
    return {"ok": True}


def change_lock(target: str, old: str, new: str) -> dict:
    """A new password is a NEW key, not the old one re-encrypted: a copy of
    the old key file with the old password must stop working too."""
    entry = load().get(target) or {}
    lock = entry.get("lock")
    if not lock:
        return {"ok": False, "error": "nolock"}
    if _held(target) is None:
        return {"ok": False, "error": "locked"}
    if not isinstance(new, str) or len(new) < LOCK_MIN_PASSWORD or len(new) > 1024:
        return {"ok": False, "error": "short"}
    refused = _check_password(target, old)
    if refused:
        return refused
    opened = open_server(target)
    if not opened.get("ok"):
        return opened
    made = _new_key(new, target)
    if made is None:
        return {"ok": False, "error": "keygen"}
    fresh, pub = made
    rc, _, err = run(target, ADD_KEY, stdin=(pub + "\n").encode("ascii"))   # through the old key
    problem = classify(rc, err)
    if problem:
        _drop_lock_key({"lock": fresh})
        return {"ok": False, "error": problem}
    old_body = _body(lock_key(entry).with_name(lock_key(entry).name + ".pub")
                     .read_text(encoding="ascii")) if lock_key(entry).with_name(
                         lock_key(entry).name + ".pub").exists() else ""
    status, reply = _remote(target, "/api/lock/change", {"old": old, "new": new,
                                                         "min": LOCK_MIN_PASSWORD})
    if status != 200 or not reply.get("ok"):
        run(target, prune_script(keep=old_body))
        _drop_lock_key({"lock": fresh})
        return {"ok": False, "error": "remotepass" if status == 200 else "other",
                "wait": int(reply.get("wait") or 0)}
    new_lock = {**lock, **fresh, "fails": 0, "next_at": 0}
    _set_entry_lock(target, new_lock)
    _hold(target, derive(new, fresh["salt"]))
    rc, _, err = run(target, "true")         # through the new key
    if classify(rc, err):
        _set_entry_lock(target, lock)
        _hold(target, derive(old, lock["salt"]))
        _remote(target, "/api/lock/change", {"old": new, "new": old})
        run(target, prune_script(keep=old_body))
        _drop_lock_key({"lock": fresh})
        return {"ok": False, "error": classify(rc, err)}
    rc, _, err = run(target, prune_script(keep=_body(pub)))   # the old key goes
    _drop_lock_key({"lock": lock})
    if classify(rc, err):
        return {"ok": False, "error": "prune"}
    return {"ok": True}


def lock_settings(target: str, focus: int, idle: int) -> dict:
    entry = load().get(target) or {}
    if not entry.get("lock"):
        return {"ok": False, "error": "nolock"}
    if _held(target) is None:
        return {"ok": False, "error": "locked"}
    opened = open_server(target)
    if not opened.get("ok"):
        return opened
    status, reply = _remote(target, "/api/lock/settings", {"focus": focus, "idle": idle})
    if status != 200 or not reply.get("ok"):
        return {"ok": False, "error": "other"}
    with _lock:
        entries = load()
        entries[target]["lock"].update(focus=focus, idle=idle)
        save(entries)
    return {"ok": True}


def remove_lock(target: str, password: str) -> dict:
    """Back to how the server was before the lock: this PC's ordinary key on
    it (proven to work BEFORE anything else goes), the server's record and
    the lock keys gone."""
    entry = load().get(target) or {}
    lock = entry.get("lock")
    if not lock:
        return {"ok": False, "error": "nolock"}
    refused = _check_password(target, password)
    if refused:
        return refused
    _hold(target, derive(password, lock["salt"]))
    opened = open_server(target)
    if not opened.get("ok"):
        return opened
    try:
        ordinary = ensure_key().read_bytes().strip() + b"\n"
    except (OSError, subprocess.SubprocessError):
        return {"ok": False, "error": "keygen"}
    rc, _, err = run(target, ADD_KEY, stdin=ordinary)        # through the lock key
    problem = classify(rc, err)
    if problem:
        return {"ok": False, "error": problem}
    rc, _, err = _plain(target)
    if rc != 0:
        return {"ok": False, "error": classify(rc, err) or "verify"}
    _remote(target, "/api/lock/unlock", {"password": password})
    status, reply = _remote(target, "/api/lock/remove", {"password": password})
    if status == 200 and not reply.get("ok"):
        return {"ok": False, "error": "remotepass", "wait": int(reply.get("wait") or 0)}
    _set_entry_lock(target, None)
    _forget(target)
    _plain(target, prune_script())          # every lock key of this PC
    _drop_lock_key({"lock": lock})
    return {"ok": True}

"""The app's own updater (wiki/updater.md). Stdlib only.

Two halves in one file:

  * inside the server: `Updater` asks GitHub for the newest release's
    `update.json`, tells the window, and - only when the person presses
    «نصب کن» - downloads that release's zip, checks it and hands over;
  * as a program (`updater.py apply <job.json>`): the short-lived helper that
    waits for the old server to exit, swaps the files, starts the new server
    on the SAME port with the SAME token (so the open window just reloads),
    and puts the old files back if the new server does not answer.

What it trusts: HTTPS to github.com, the same source the person downloaded the
app from. The sha256 in update.json catches a broken download, not a stolen
account: both files come from the same release.

It never touches anything but APP_ITEMS. The app folder also holds the
person's own lists (names.json, pins.json, ui-settings.json, ...).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath
from urllib.parse import urlparse

HERE = Path(__file__).resolve().parent
REPO = "https://github.com/229amini/ClaudeCodePersianPort"
ZIP_NAME = "persian-claude-gui.zip"
MANIFEST_NAME = "update.json"
AGENT = "persian-claude-updater"

# What an install consists of: setup.ps1's copy list, checked against it by
# test_updater.py. A zip entry outside it is ignored; a missing one is refused.
APP_ITEMS = ("server.py", "servers.py", "updater.py", "smoke_test.py", "test_no_console.py",
             "static-terminal", "assets", "install-linux.sh", "connect.bat", "connect.ps1")

CHECK_FIRST = 20.0              # after launch: the window and the CLIs go first
CHECK_EVERY = 6 * 3600.0
MAX_MANIFEST = 64 * 1024
MAX_ZIP = 80 * 1024 * 1024
MAX_UNPACKED = 300 * 1024 * 1024
OLD_EXIT_WAIT = 30.0
NEW_START_WAIT = 45.0
VERSION_RE = re.compile(r"\d{1,4}\.\d{1,4}\.\d{1,4}")
# github.com answers a release download with a redirect to its file host.
HOSTS = ("github.com", "githubusercontent.com")


def version_key(text: str) -> tuple[int, ...]:
    return tuple(int(n) for n in text.split("."))


def release_base() -> str:
    """Where releases live. PCG_UPDATE_URL points a gate at a stub on this
    machine; anything but 127.0.0.1 is ignored."""
    stub = os.environ.get("PCG_UPDATE_URL", "")
    if urlparse(stub).scheme == "http" and urlparse(stub).hostname == "127.0.0.1":
        return stub.rstrip("/")
    return REPO + "/releases"


def _allowed(url: str) -> bool:
    parts = urlparse(url)
    if url.startswith(release_base() + "/"):
        return True
    host = parts.hostname or ""
    return parts.scheme == "https" and any(host == h or host.endswith("." + h) for h in HOSTS)


class _Redirects(urllib.request.HTTPRedirectHandler):
    """Every hop is checked BEFORE it is followed."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not _allowed(newurl):
            raise urllib.error.URLError("redirect to an unexpected host")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open(url: str, timeout: float):
    request = urllib.request.Request(url, headers={"User-Agent": AGENT})
    handlers: list = [_Redirects]
    if release_base().startswith("http://"):        # a gate's stub: never through a proxy
        handlers.append(urllib.request.ProxyHandler({}))
    return urllib.request.build_opener(*handlers).open(request, timeout=timeout)


def read_manifest(raw: bytes) -> dict | None:
    """update.json, or None when it is not one this version understands."""
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    version, digest = data.get("version"), data.get("sha256")
    if not (isinstance(version, str) and VERSION_RE.fullmatch(version)
            and isinstance(digest, str) and re.fullmatch(r"[0-9a-f]{64}", digest)):
        return None
    notes = data.get("notes")
    notes = [n.strip()[:200] for n in notes if isinstance(n, str) and n.strip()][:6] \
        if isinstance(notes, list) else []
    # `setup`: this release needs setup.bat (a new Python, a new shortcut):
    # the window then sends the person to the release page instead.
    return {"version": version, "sha256": digest, "notes": notes,
            "setup": data.get("setup") is True}


def fetch_manifest() -> dict | None:
    url = f"{release_base()}/latest/download/{MANIFEST_NAME}"
    with _open(url, 20) as res:
        raw = res.read(MAX_MANIFEST + 1)
    return read_manifest(raw) if len(raw) <= MAX_MANIFEST else None


def unpack(archive: Path, dest: Path) -> None:
    """APP_ITEMS out of the release zip, and nothing else. Raises ValueError
    on a name that would land outside DEST or on an incomplete package."""
    dest.mkdir(parents=True, exist_ok=True)
    total = 0
    with zipfile.ZipFile(archive) as box:
        for info in box.infolist():
            if "\\" in info.filename or ":" in info.filename:
                raise ValueError("bad name in the package")
            parts = PurePosixPath(info.filename).parts
            if info.filename.startswith("/") or ".." in parts:
                raise ValueError("bad name in the package")
            if len(parts) < 2 or parts[0] != "persian-claude-gui" or parts[1] not in APP_ITEMS:
                continue
            total += info.file_size
            if total > MAX_UNPACKED:
                raise ValueError("the package is too large")
            target = dest.joinpath(*parts[1:])
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with box.open(info) as src, target.open("wb") as out:
                shutil.copyfileobj(src, out)
    missing = [name for name in APP_ITEMS if not (dest / name).exists()]
    if missing or not (dest / "static-terminal" / "index.html").is_file():
        raise ValueError("the package is incomplete")


def check_package(folder: Path, version: str) -> None:
    """The unpacked server compiles on THIS Python and is the version asked for."""
    for name in ("server.py", "servers.py", "updater.py"):
        source = (folder / name).read_text(encoding="utf-8")
        compile(source, name, "exec")
        if name == "server.py" and f'"{version}"' not in source:
            raise ValueError("the package is another version")


class Updater:
    """The server's half. One per process."""

    def __init__(self, current: str, root: Path = HERE) -> None:
        self.current = current
        self.root = root
        self.active = False            # set by serve(): a real local window
        self.latest: dict | None = None
        self.phase = "idle"            # idle | checking | waiting | downloading | restarting
        self.error = ""                # "" | check | download | package | start
        self.checked_at = 0.0
        self.done = 0                  # download progress, 0-100
        self._lock = threading.Lock()
        self._cancel = threading.Event()

    # --- what the window sees ---------------------------------------------
    @property
    def supported(self) -> bool:
        """Never over a git checkout: that one updates with git."""
        return self.active and not (self.root.parent / ".git").exists()

    def available(self) -> bool:
        return bool(self.latest) and version_key(self.latest["version"]) > version_key(self.current)

    def state(self) -> dict:
        new = self.latest if self.available() else None
        return {"supported": self.supported, "current": self.current, "phase": self.phase,
                "error": self.error, "progress": self.done, "checkedAt": self.checked_at,
                "available": new["version"] if new else None,
                "notes": new["notes"] if new else [],
                "setup": bool(new and new["setup"]),
                "page": f"{REPO}/releases/tag/v{new['version']}" if new else f"{REPO}/releases"}

    # --- the check --------------------------------------------------------
    def check(self) -> None:
        with self._lock:
            if self.phase != "idle":
                return
            self.phase = "checking"
        error = ""
        try:
            found = fetch_manifest()
            if found is None:
                error = "check"
            else:
                self.latest = found
                self.checked_at = time.time()
        except Exception:                 # noqa: BLE001 - offline, filtered, no release file
            error = "check"
        self.error = error
        self.phase = "idle"

    def loop(self, enabled) -> None:
        time.sleep(CHECK_FIRST)
        while True:
            if self.supported and enabled():
                self.check()
            time.sleep(CHECK_EVERY)

    # --- the install ------------------------------------------------------
    def install(self, working, restart) -> bool:
        """Start it: False when there is nothing to install or one is running.
        `working()` is how many conversations are mid-turn: the install waits
        for them. `restart(job)` hands over to the helper and ends this server."""
        with self._lock:
            if (self.phase != "idle" or not self.supported or not self.available()
                    or self.latest["setup"]):
                return False
            self.phase = "downloading"
            self.error = ""
            self.done = 0
            self._cancel.clear()
        threading.Thread(target=self._install, args=(dict(self.latest), working, restart),
                         daemon=True).start()
        return True

    def cancel(self) -> bool:
        """Only while it waits for running work: nothing has been touched yet."""
        if self.phase != "waiting":
            return False
        self._cancel.set()
        return True

    def _install(self, new: dict, working, restart) -> None:
        step = "download"
        try:
            work = self.root / ".update"
            shutil.rmtree(work, ignore_errors=True)
            work.mkdir(parents=True)
            archive = work / ZIP_NAME
            self._download(new, archive)
            step = "package"
            unpack(archive, work / "new")
            archive.unlink()
            check_package(work / "new", new["version"])
            self.phase = "waiting"
            while working():
                if self._cancel.wait(1.0):
                    shutil.rmtree(work, ignore_errors=True)
                    self.phase = "idle"
                    return
            if self._cancel.is_set():
                shutil.rmtree(work, ignore_errors=True)
                self.phase = "idle"
                return
            step = "start"
            self.phase = "restarting"
            time.sleep(1.5)               # one poll: the window learns why the server goes
            restart({"root": str(self.root), "from": self.current, "to": new["version"]})
        except Exception:                 # noqa: BLE001 - every cause is one line for the person
            self.error = step
            self.phase = "idle"

    def _download(self, new: dict, archive: Path) -> None:
        url = f"{release_base()}/download/v{new['version']}/{ZIP_NAME}"
        digest, size = hashlib.sha256(), 0
        with _open(url, 60) as res, archive.open("wb") as out:
            whole = int(res.headers.get("Content-Length") or 0)
            while True:
                chunk = res.read(256 * 1024)
                if not chunk:
                    break
                size += len(chunk)
                if size > MAX_ZIP:
                    raise ValueError("the package is too large")
                digest.update(chunk)
                out.write(chunk)
                self.done = min(100, size * 100 // whole) if whole else 0
        if digest.hexdigest() != new["sha256"]:
            raise ValueError("the package does not match its checksum")


def detached(args: list[str], env: dict | None = None, cwd: str | None = None) -> subprocess.Popen:
    """A process that outlives this one and never opens a console."""
    extra: dict = {"start_new_session": True}
    if os.name == "nt":
        extra = {"creationflags": subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP}
    return subprocess.Popen(args, env=env, cwd=cwd, stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            close_fds=True, **extra)


def hand_over(job: dict, port: int, token: str, argv: list[str]) -> None:
    """Start the helper. The token goes through its environment, never to disk
    or onto a command line another program could list."""
    work = Path(job["root"]) / ".update"
    helper = work / "helper.py"          # its own copy: updater.py is about to change
    shutil.copyfile(Path(__file__).resolve(), helper)
    job = {**job, "pid": os.getpid(), "port": port, "argv": argv}
    path = work / "job.json"
    path.write_text(json.dumps(job, ensure_ascii=False), encoding="utf-8")
    detached([sys.executable, str(helper), "apply", str(path)],
             env={**os.environ, "PCG_REATTACH_TOKEN": token}, cwd=str(work.parent))


# --- the helper process -------------------------------------------------------

def _alive(pid: int) -> bool:
    if os.name != "nt":
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False
    import ctypes                         # never os.kill(pid, 0) here: it terminates
    kernel = ctypes.windll.kernel32
    handle = kernel.OpenProcess(0x1000, False, pid)
    if not handle:
        return False
    try:
        code = ctypes.c_ulong()
        return bool(kernel.GetExitCodeProcess(handle, ctypes.byref(code))) and code.value == 259
    finally:
        kernel.CloseHandle(handle)


def _move(src: Path, dst: Path) -> None:
    """A rename, retried: a virus scanner holds a fresh file for a moment."""
    for attempt in range(20):
        try:
            os.replace(src, dst)
            return
        except OSError:
            if attempt == 19:
                raise
            time.sleep(0.5)


def _drop(path: Path) -> None:
    if path.is_dir():
        shutil.rmtree(path)
    elif path.exists():
        path.unlink()


def swap(root: Path, new: Path, old: Path) -> None:
    """NEW's items into ROOT, ROOT's into OLD. All of them, or none."""
    old.mkdir(parents=True, exist_ok=True)
    try:
        for name in APP_ITEMS:
            if (root / name).exists():
                _move(root / name, old / name)
            _move(new / name, root / name)
    except OSError:
        put_back(root, old)
        raise
    shutil.rmtree(root / "__pycache__", ignore_errors=True)


def put_back(root: Path, old: Path) -> None:
    for name in APP_ITEMS:
        if (old / name).exists():
            _drop(root / name)
            _move(old / name, root / name)
    shutil.rmtree(root / "__pycache__", ignore_errors=True)


def _answers(proc: subprocess.Popen, port: int, token: str) -> bool:
    """The new server is up: it knows the token and serves its page."""
    deadline = time.time() + NEW_START_WAIT
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    while time.time() < deadline:
        if proc.poll() is not None:
            return False
        try:
            request = urllib.request.Request(f"http://127.0.0.1:{port}/",
                                             headers={"X-Auth-Token": token})
            with opener.open(request, timeout=5) as res:
                if res.status == 200:
                    return True
        except (OSError, urllib.error.URLError):
            pass
        time.sleep(0.4)
    return False


def apply(job_path: Path) -> int:
    job = json.loads(job_path.read_text(encoding="utf-8"))
    token = os.environ.get("PCG_REATTACH_TOKEN", "")
    root, work = Path(job["root"]), job_path.parent
    log = (work / "log.txt").open("a", encoding="utf-8")

    def say(text: str) -> None:
        log.write(time.strftime("%Y-%m-%d %H:%M:%S ") + text + "\n")
        log.flush()

    def start() -> subprocess.Popen:
        return detached([sys.executable, str(root / "server.py"), *job["argv"],
                         "--port", str(job["port"]), "--reattach"], cwd=str(root))

    deadline = time.time() + OLD_EXIT_WAIT
    while _alive(job["pid"]) and time.time() < deadline:
        time.sleep(0.2)
    say(f"{job['from']} -> {job['to']}; old server gone: {not _alive(job['pid'])}")
    ok, old = False, work / "old"
    try:
        swap(root, work / "new", old)
        proc = start()
        ok = _answers(proc, job["port"], token)
        say(f"new server answers: {ok}")
        if not ok:
            if proc.poll() is None:
                proc.kill()
                proc.wait(10)
            put_back(root, old)
    except Exception as err:               # noqa: BLE001 - the old version must come back
        say(f"failed: {err!r}")
        ok = False
    if not ok:
        say(f"old version answers: {_answers(start(), job['port'], token)}")
    (work / "result.json").write_text(
        json.dumps({"ok": ok, "from": job["from"], "to": job["to"]}), encoding="utf-8")
    for name in ("new", "old", "job.json"):
        try:
            _drop(work / name)
        except OSError:
            pass
    log.close()
    return 0 if ok else 1


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "apply":
        sys.exit(apply(Path(sys.argv[2])))
    sys.exit("usage: updater.py apply <job.json>")

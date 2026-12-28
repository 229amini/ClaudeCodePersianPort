"""The app's own updater (updater.py, wiki/updater.md), nothing off this
machine: a 127.0.0.1 stub plays GitHub, and a copy of the app in a temp folder
is really updated by its own server, twice.

  offline   update.json is read strictly, a zip cannot write outside its folder
            or bring extra files, an incomplete or mislabelled one is refused,
            only GitHub's hosts are followed, the item list is setup.ps1's
  a good    the real server downloads, swaps and comes back on the SAME port
            and token as the new version; the person's own files are untouched
  a broken  a new version that cannot start is replaced by the old one, which
            answers on that port again
  a window  «نصب کن» in a real page: it reloads into the new version by
            itself, with the conversation that was open
  a bad     wrong checksum: nothing is touched, the server never stops

    python test_updater.py       free, offline, ~40 s
"""
from __future__ import annotations

import hashlib
import io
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
import zipfile
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.stdout.reconfigure(encoding="utf-8")
import updater  # noqa: E402

TMP = Path(tempfile.mkdtemp(prefix="pcg-up-"))
checks: list[tuple[bool, str]] = []


def check(ok, what: str) -> None:
    checks.append((bool(ok), what))
    print(("  ✓ " if ok else "  ✗ ") + what, flush=True)


def package(version: str, breaks: bool = False) -> bytes:
    """This working tree as a release zip, under another version number."""
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as box:
        for name in updater.APP_ITEMS:
            src = HERE / name
            files = [src] if src.is_file() else [f for f in src.rglob("*") if f.is_file()]
            for f in files:
                if "__pycache__" in f.parts or f.name.startswith("_"):
                    continue
                data = f.read_bytes()
                if name == "server.py":
                    data = re.sub(rb'("static-terminal",.*?")\d+\.\d+\.\d+(")',
                                  rb"\g<1>" + version.encode() + rb"\2", data, count=1)
                    if breaks:
                        data = data.replace(b"def serve(", b"raise SystemExit(3)\ndef serve(", 1)
                box.writestr("persian-claude-gui/" + f.relative_to(HERE).as_posix(), data)
        box.writestr("persian-claude-gui/names.json", "{}")     # must be ignored
    return out.getvalue()


class GitHub:
    """One stub per install under test, so the runs do not share a release."""

    def __init__(self, version: str, body: bytes, digest: str = ""):
        manifest = {"version": version, "sha256": digest or hashlib.sha256(body).hexdigest(),
                    "notes": ["یک چیز تازه"]}
        routes = {f"/latest/download/{updater.MANIFEST_NAME}": json.dumps(manifest).encode(),
                  f"/download/v{version}/{updater.ZIP_NAME}": body}

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                data = routes.get(self.path)
                self.send_response(200 if data else 404)
                self.send_header("Content-Length", str(len(data or b"")))
                self.end_headers()
                self.wfile.write(data or b"")

            def log_message(self, *a):
                pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"


class Install:
    """A deployed copy of the app, run by its own server.py."""

    def __init__(self, name: str, hub: GitHub, *args: str):
        self.root = TMP / name / "app"
        self.root.mkdir(parents=True)
        for item in updater.APP_ITEMS:
            src = HERE / item
            if src.is_dir():
                shutil.copytree(src, self.root / item, ignore=shutil.ignore_patterns("_*"))
            else:
                shutil.copy2(src, self.root / item)
        (self.root / "names.json").write_text('{"mine": "نام من"}', encoding="utf-8")
        cwd = TMP / name / "project"
        cwd.mkdir()
        env = {**os.environ, "PCG_UPDATE_URL": hub.url, "PYTHONIOENCODING": "utf-8",
               "PCG_STATE_DIR": str(TMP / name / "state"), "PCG_HEARTBEAT": "0"}
        self.proc = subprocess.Popen(
            [sys.executable, str(self.root / "server.py"), "--cwd", str(cwd), "--no-window", *args],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", env=env)
        self.base = self.token = ""
        deadline = time.time() + 40
        while time.time() < deadline and not self.base:
            m = re.search(r"(http://127\.0\.0\.1:\d+)/\?t=([\w-]+)", self.proc.stdout.readline() or "")
            if m:
                self.base, self.token = m.groups()
        threading.Thread(target=self.proc.stdout.read, daemon=True).start()
        self.stop = threading.Event()
        threading.Thread(target=self._window, daemon=True).start()

    def _window(self):
        """The page's EventSource: it reconnects for as long as it is open."""
        while not self.stop.is_set():
            try:
                with urllib.request.urlopen(f"{self.base}/api/events?t={self.token}", timeout=30) as res:
                    while not self.stop.is_set() and res.readline():
                        pass
            except (OSError, urllib.error.URLError):
                time.sleep(0.3)

    def api(self, path: str, post: bool | dict = False) -> dict:
        req = urllib.request.Request(f"{self.base}{path}?t={self.token}",
                                     data=json.dumps(post if isinstance(post, dict) else {}).encode() if post else None,
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=10) as res:
            return json.loads(res.read())

    def install(self) -> dict:
        """Press the button; the state once it has settled again."""
        first = self.api("/api/update/check", post=True)
        self.api("/api/update/install", post=True)
        result = self.root / ".update" / "result.json"
        deadline = time.time() + 100
        while time.time() < deadline:
            time.sleep(0.5)
            try:
                now = self.api("/api/update")
            except (OSError, urllib.error.URLError):
                continue
            if now["phase"] == "idle" and (now["error"] or result.is_file()):
                return {"first": first, "now": now,
                        "result": json.loads(result.read_text()) if result.is_file() else None}
        return {"first": first, "now": {}, "result": None}

    def close(self):
        self.stop.set()                    # no window left: the idle watchdog ends it


def offline() -> None:
    good = {"version": "2.0.0", "sha256": "a" * 64, "notes": ["یک", 3, " "]}
    enc = lambda d: json.dumps(d).encode()          # noqa: E731
    check(updater.read_manifest(enc(good)) == {"version": "2.0.0", "sha256": "a" * 64,
                                               "notes": ["یک"], "setup": False}
          and all(updater.read_manifest(raw) is None for raw in (
              b"<html>", b"[]", enc({**good, "version": "2.0/../x"}), enc({**good, "sha256": "zz"}))),
          "update.json is read strictly")
    check(updater.version_key("1.10.0") > updater.version_key("1.9.9"), "1.10.0 is newer than 1.9.9")

    def refused(names: dict) -> bool:
        path = TMP / "bad.zip"
        with zipfile.ZipFile(path, "w") as box:
            for name, data in names.items():
                box.writestr(name, data)
        try:
            updater.unpack(path, TMP / "bad" / "new")
        except ValueError:
            return True
        return False
    check(refused({"persian-claude-gui/../../evil.py": "x"}) and refused({"/evil.py": "x"})
          and refused({"persian-claude-gui/C:evil.py": "x"}) and not list(TMP.rglob("*evil.py")),
          "a zip that points outside its folder is refused, and writes nothing")
    check(refused({"persian-claude-gui/server.py": "x"}), "an incomplete package is refused")
    whole = TMP / "whole.zip"
    whole.write_bytes(package("9.9.9"))
    updater.unpack(whole, TMP / "whole")
    check(sorted(p.name for p in (TMP / "whole").iterdir()) == sorted(updater.APP_ITEMS),
          "only the app's own items come out of a package")
    updater.check_package(TMP / "whole", "9.9.9")
    try:
        updater.check_package(TMP / "whole", "9.9.8")
        check(False, "a package that is another version is refused")
    except ValueError:
        check(True, "a package that is another version is refused")
    ok = updater._allowed
    check(ok("https://github.com/x") and ok("https://objects.githubusercontent.com/x")
          and not ok("http://github.com/x") and not ok("https://github.com.evil.net/x")
          and not ok("https://evilgithub.com/x"), "only GitHub's hosts, only over https")
    os.environ["PCG_UPDATE_URL"] = "http://evil.net/x"
    check(updater.release_base().startswith("https://github.com/"), "the gate's switch takes 127.0.0.1 only")
    os.environ.pop("PCG_UPDATE_URL")
    setup = (HERE / "setup.ps1").read_text(encoding="utf-8-sig")
    listed = re.search(r"foreach \(\$item in @\((.*?)\)\)", setup, re.S).group(1)
    copied = set(re.findall(r"'([^']+)'", listed))
    check(set(updater.APP_ITEMS) <= copied, f"every item is one setup.ps1 installs {copied ^ set(updater.APP_ITEMS)}")
    check(not updater.Updater("1.0.0", HERE).supported, "never over a git checkout or in a gate")


def good_update() -> None:
    app = Install("good", GitHub("9.9.9", package("9.9.9")))
    got = app.install()
    check(got["first"]["supported"] and got["first"]["available"] == "9.9.9"
          and got["first"]["notes"] == ["یک چیز تازه"], "the window is told about the new version")
    check(got["now"].get("current") == "9.9.9" and got["result"] and got["result"]["ok"],
          f"the new version answers on the same port and token {got['result']}")
    check(app.proc.poll() is not None, "the old server is gone")
    check("نام من" in (app.root / "names.json").read_text(encoding="utf-8"),
          "the person's own files are untouched")
    check(sorted(p.name for p in (app.root / ".update").iterdir())
          == ["helper.py", "log.txt", "result.json"], "no copy of either version is left behind")
    log = (app.root / ".update" / "log.txt").read_text(encoding="utf-8")
    check(app.token not in log, "the token is not written to disk")
    app.close()


def broken_update() -> None:
    app = Install("broken", GitHub("9.9.9", package("9.9.9", breaks=True)))
    before = (app.root / "server.py").read_bytes()
    got = app.install()
    check(got["result"] and not got["result"]["ok"] and got["now"].get("current") == got["first"]["current"],
          f"a new version that will not start: the old one answers again {got['result']}")
    check((app.root / "server.py").read_bytes() == before
          and (app.root / "static-terminal" / "index.html").is_file(), "...with its own files back")
    app.close()


def bad_download() -> None:
    app = Install("bad", GitHub("9.9.9", package("9.9.9"), digest="0" * 64))
    got = app.install()
    check(got["now"].get("error") == "download" and app.proc.poll() is None and got["result"] is None,
          f"a wrong checksum touches nothing and the server never stops {got['now'].get('error')}")
    app.close()


def window_update() -> None:
    """The whole of it as the person sees it: a real page, «نصب کن», and the
    same window reloading into the new version with its conversation open."""
    from playwright.sync_api import sync_playwright
    strings = (HERE / "static-terminal" / "strings.fa.js").read_text(encoding="utf-8")
    install = re.search(r'upInstall: "([^"]+)"', strings).group(1)
    done = re.search(r'upDone: "([^"]+)"', strings).group(1).replace("{v}", "۹.۹.۹")
    app = Install("window", GitHub("9.9.9", package("9.9.9")), "--restore")
    app.api("/api/update/check", post=True)
    app.api("/api/project/open", {"path": str(TMP / "window" / "project")})
    tabs = [t["tab"] for t in app.api("/api/tabs")["tabs"]]
    with sync_playwright() as play:
        browser = play.chromium.launch()
        page = browser.new_page(viewport={"width": 1280, "height": 800})
        page.goto(f"{app.base}/?t={app.token}", wait_until="domcontentloaded")
        page.get_by_role("button", name=install, exact=True).click(timeout=15000)
        try:
            page.get_by_text(done).wait_for(timeout=60000)
            told = True
        except Exception:                 # noqa: BLE001 - playwright's own timeout class
            told = False
        shown = page.locator(".wel-ver").first.text_content()
        check(told and "9.9.9" in shown, f"the open window reloads into the new version and says so {shown}")
        deadline, back = time.time() + 30, []
        while time.time() < deadline and back != tabs:
            back = [t["tab"] for t in app.api("/api/tabs")["tabs"]]
            time.sleep(0.5)
        check(tabs and back == tabs, f"...with the conversation that was open {len(tabs)} -> {len(back)}")
        browser.close()
    app.close()


def main() -> int:
    offline()
    with ThreadPoolExecutor(4) as pool:
        for job in [pool.submit(f) for f in (good_update, broken_update, bad_download, window_update)]:
            job.result()
    bad = [w for ok, w in checks if not ok]
    print(f"\n{'PASS' if not bad else 'FAIL'} — {len(checks) - len(bad)}/{len(checks)}")
    time.sleep(1)
    shutil.rmtree(TMP, ignore_errors=True)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())

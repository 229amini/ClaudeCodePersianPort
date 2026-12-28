"""
server.py - local host for a Persian/RTL front-end over the real Claude Code CLI.

Stdlib only: no npm, no build step, no CDN (see CLAUDE.md). Responsibilities:

  1. serve static/ to a chrome-less Edge app-mode window
  2. own one long-lived `claude -p` subprocess per open TAB (up to MAX_TABS
     concurrent conversations), pumping NDJSON both ways
  3. fan CLI events out to the window over SSE, each tagged with its tab

The CLI contract below is verified against claude 2.1.221 and recorded in
wiki/cli-stream-json-findings.md. Re-verify after a CLI upgrade; the flags and the
event shapes are version-pinned.

Milestone: M2 (skeleton + English round-trip). The permission broker is M4.
"""

from __future__ import annotations

import argparse
import base64
import datetime
import gzip
import hashlib
import json
import os
import queue
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
import uuid
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

# The token cookie's name is this prefix plus the server's PORT. Cookies are
# scoped by host, never by port: with the web and the terminal edition open at
# once (both 127.0.0.1, one Edge profile) a shared name let the window opened
# last overwrite the other's token, and everything that authenticates by cookie
# alone -- a sent image's <img> thumbnail -- came back 403 (2026-10-08).
COOKIE_NAME = "pcg_token"

# Bump on every release. Substituted into any .html this server sends
# ({{VERSION}}), so the window title and the sidebar footer prove which
# build is actually running after an update — the one question a
# non-technical user cannot answer from a folder listing.
#
# 2.x is RESERVED for the terminal-shaped rewrite in V2-PLAN.md (phases v2.0
# through v2.7). The web shell releases as 1.x until that ships — do not bump
# this to 2.0.0 to mean "a big release".
# 2026-09-05: two editions, one engine. 2026-12-21: the web edition (static/)
# is gone (owner's call); the terminal edition is the app. EDITIONS keeps its
# shape so the gates' `EDITIONS[EDITION]` still reads, and "web" -- what an old
# shortcut, a Linux unit or a PCG_UI=web run still asks for -- serves it too.
EDITIONS = {
    "terminal": ("static-terminal", "کلاد فارسی",  "1.19.0"),
}
EDITION_ALIASES = {"web": "terminal"}

HERE = Path(__file__).resolve().parent


def edition_of(name) -> str:
    name = EDITION_ALIASES.get(name or "terminal", name or "terminal")
    return name if name in EDITIONS else "terminal"


UI_EDITION = edition_of(os.environ.get("PCG_UI"))
STATIC_DIR, APP_TITLE, APP_VERSION = (HERE / EDITIONS[UI_EDITION][0],) + EDITIONS[UI_EDITION][1:]

# Tools approved without a dialog. Deliberately tiny and read-only: a
# non-technical user cannot judge a prompt they get for every file read, and
# prompt fatigue is how people learn to click "allow" without looking.
# Everything else asks. See wiki/permission-broker.md for why the wrapper
# brokers all tools instead of deferring to the CLI's own rules.
AUTO_ALLOW = frozenset({"Read", "Glob", "Grep", "NotebookRead", "TodoWrite"})

# How long the GUI has to answer a can_use_tool request before the broker
# denies on its own: NEVER, like the TUI, which waits for the person however
# long they are away. This was 110 s, a leftover of the deleted PreToolUse hook
# and its 120 s limit (wiki/permission-transport.md); the in-band pipe has no
# limit. Reported 2026-10-07: a person away from the window for two minutes
# came back to no dialog at all -- it had opened, auto-denied and closed, and
# the model was told "timed out". What ends a wait now: the answer, the CLI's
# own control_cancel_request (a stop), the tab closing, the process dying.
PERMISSION_TIMEOUT = None

# AskUserQuestion is not a permission at all. The CLI routes the model's
# question to us over this same can_use_tool pipe and reads the answer back out
# of the ALLOW reply's `updatedInput.answers`, keyed by question TEXT (measured
# 2026-08-07 -- wiki/permission-transport.md). Three consequences, each a silent
# failure if missed:
#   * it must never be auto-approved. An allow carrying no `answers` is
#     answered "The user did not answer the questions." -- the posture would
#     eat the question and the user would never see it.
#   * it waits like a permission does: the CLI's own askUserQuestionTimeout
#     defaults to "never" (this was 900 s while permissions had 110 s).
#   * a question that ends unanswered must ALLOW with no answers, never deny.
#     Allow-with-nothing is exactly what the CLI's own Skip button sends; a deny
#     comes back as an is_error tool_result and reads to the model as a failure.
ASK_TOOL = "AskUserQuestion"
ASK_TIMEOUT = None

# The audit list's second line: what an auto-approved call touched. First key
# present wins, in the order the built-in tools name their subject; an MCP tool
# with none of them gets no line rather than a guess.
AUDIT_TARGET_KEYS = ("file_path", "notebook_path", "command", "url", "pattern",
                     "query", "path", "skill", "description", "prompt")

# The page token in a logged request line (`?t=…` or `&t=…`), redacted by
# Handler.log_message.
_TOKEN_IN_QUERY = re.compile(r"([?&])t=[^&\s\"]*")


def audit_target(tool_input) -> str:
    if not isinstance(tool_input, dict):
        return ""
    for key in AUDIT_TARGET_KEYS:
        value = tool_input.get(key)
        if isinstance(value, str) and value.strip():
            return " ".join(value.split())[:240]
    return ""


def classifier_reason(request: dict) -> str | None:
    """The auto-mode classifier's reason on a can_use_tool it handed to a
    person, or None for an ordinary request. The 2.1.340 bundle names the
    marker `decision_reason_type: 'classifier'`; the reason's own shape is
    unmeasured (no cheap prompt reaches the classifier: the model refuses
    first), so a string or a {reason|message} object are both read."""
    reason = request.get("decision_reason")
    kind = request.get("decision_reason_type")
    if kind is None and isinstance(reason, dict):
        kind = reason.get("type")
    if kind != "classifier":
        return None
    if isinstance(reason, dict):
        reason = reason.get("reason") or reason.get("message")
    return " ".join(str(reason or "").split())[:500]

# --verbose is mandatory: without it the CLI exits with
# "When using --print, --output-format=stream-json requires --verbose".
#
# --permission-prompt-tool stdio is what makes approvals work at all. It is
# hidden from `claude --help` but present in the arg parser, and it routes
# permission prompts to inbound `can_use_tool` control requests on this pipe.
# WITHOUT IT the CLI silently auto-denies in `default` mode and silently
# auto-approves in `auto` mode -- no dialog either way. The old --settings
# PreToolUse hook no longer fires at all on 2.1.221.
# See wiki/permission-transport.md and wiki/permission-hook-broken.md.
CLAUDE_ARGS = [
    "-p",
    "--verbose",
    "--output-format", "stream-json",
    "--input-format", "stream-json",
    "--include-partial-messages",
    "--permission-prompt-tool", "stdio",
    # The wrapper owns the approval posture, so pin the CLI to a mode that
    # actually ASKS us. Without this we inherit the user's
    # permissions.defaultMode: on a machine set to "auto" the CLI approves
    # everything itself and the Persian dialog never appears -- the exact
    # silent failure recorded in wiki/permission-hook-broken.md. The user's
    # own settings are never edited; this only pins OUR child process.
    "--permission-mode", "default",
]


def spawn_args(resume_id: str | None = None, fork_id: str | None = None,
               worktree: str | None = None, fork_at: str | None = None,
               chrome: bool = False, add_dirs: list[str] | tuple = ()) -> list[str]:
    """The CLI argv for one process, minus the binary itself.

    Lifted out of ClaudeSession.start() so the flag combinations can be
    asserted without spawning anything (test_units.py). `--worktree` is
    appended LAST and is orthogonal to the resume flags: a resumed session
    reuses the worktree it already had rather than making a second one
    (measured 2026-09-06, CLI 2.1.263).

    `--chrome` is the Claude in Chrome extension. `-p` ignores the TUI's own
    default (claudeInChromeDefaultEnabled in .claude.json) and connects the
    extension only when the flag is on argv (measured 2026-10-22, CLI
    2.1.301: 22 mcp__claude-in-chrome__* tools in system/init with the flag,
    none without). See chrome_default_enabled().

    `--add-dir` is /add-dir (ClaudeSession.add_dir). One flag per folder: the
    option is variadic and would swallow a following bare word. Launch-only on
    purpose -- the CLI's own mid-session add says "the file tools still refuse
    it: they count only the folders that this session was launched with"
    (2.1.340 bundle).
    """
    args = list(CLAUDE_ARGS)
    if chrome:
        args.append("--chrome")
    for folder in add_dirs:
        args += ["--add-dir", folder]
    if fork_id:
        args += ["--resume", fork_id, "--fork-session"]
        # Fork FROM A MESSAGE: the copy keeps the history only up
        # to and including that chain entry. Measured free on 2.1.289 with a
        # bogus --model: the new transcript held the turns before the cut and
        # nothing after it, and the source file was untouched.
        if fork_at:
            args += ["--resume-session-at", fork_at]
    elif resume_id:
        args += ["--resume", resume_id]
    if worktree:
        args += ["--worktree", worktree]
    return args

# Control-request subtypes the GUI may invoke through /api/control. A whitelist,
# not a passthrough: the browser must not be able to drive arbitrary control
# traffic into the CLI. Each one answered on a real 2.1.222 process.
#
# `compact` is NOT here: it answers "Unsupported control request subtype"
# (measured 2026-08-05). /compact reaches the CLI as ordinary message text like
# every other slash command -- do not add it back without re-probing.
CONTROL_ALLOWED = frozenset({
    "set_model", "set_permission_mode", "set_max_thinking_tokens",
    "rename_session", "get_context_usage", "get_usage",
    # `/btw` (V2-PLAN §3.5, probe 4). Its params are one question string and an
    # optional history flag -- no settings blob, nothing that outlives the
    # answer -- so it belongs on the whitelist rather than behind a route of its
    # own. It COSTS A TURN: the CLI asks the model and there is no free refusal
    # path, which is why the window says so before it sends.
    "side_question",
    # The composer bar's «+ → اتصال‌ها». `mcp_status` only
    # reads. `mcp_toggle {serverName, enabled}` is PERSISTENT, measured
    # 2026-09-29: it writes projects/<cwd>/disabledMcpServers into
    # ~/.claude.json, exactly as the TUI's own /mcp does, and the menu says so.
    "mcp_status", "mcp_toggle",
    # The Background tasks panel's stop square:
    # `{task_id}` stops one helper this session launched, the TUI's own
    # kill in /tasks.
    "stop_task",
})
# `apply_flag_settings` is deliberately NOT in that list even though the effort
# chip needs it. Its params are a free-form settings blob, so whitelisting the
# subtype would let the page write ANY setting -- permissions included -- which
# is the whole reason CONTROL_ALLOWED is a whitelist. /api/effort takes one
# level string instead. See ClaudeSession.set_effort().

# How long a control_request may take before the caller gives up. These are
# local round-trips on an open pipe, so anything slow means trouble.
CONTROL_TIMEOUT = 15.0

# `side_question` is the one whitelisted control that is a MODEL CALL (/btw,
# measured §5.4), not a local round-trip: it sends the conversation so far and
# waits for an answer, usually while the main turn is still streaming. 15 s cut
# every real one off -- the window said «پاسخ گرفته نشد» and the answer, when it
# came, found no waiter (2026-10-18).
SIDE_QUESTION_TIMEOUT = 300.0

# The interrupt receipt's own, much shorter budget. The CLI answers an
# interrupt as soon as it reads the line -- this is NOT one of the slow
# post-result requests (get_context_usage prices every skill, agent and MCP
# tool in scope and was measured at 13 s here; wiki/control-protocol.md §9), and
# borrowing that budget would leave a stop waiting a minute for facts the
# silence backstop had already settled without it. Nothing waits on this
# answer: it only lets the ledger settle EARLIER than the quiet window would.
INTERRUPT_RECEIPT_TIMEOUT = 5.0

# Dropping ONE message from the CLI's command queue by uuid. Same shape of
# request as the interrupt receipt -- a local queue lookup the CLI answers as
# soon as it reads the line -- and emphatically NOT one of the slow
# post-result requests, so it gets its own short budget rather than borrowing
# CONTROL_TIMEOUT. A user is waiting on this one: they clicked the row's x.
CANCEL_QUEUED_TIMEOUT = 5.0

# After an interrupt, how long the CLI must be SILENT before we tell the window
# the turn is over. The window derives "still working" from the result events it
# has seen, so a turn that never reports one leaves it spinning for the life of
# the session -- and the user has ALREADY pressed stop, which makes an
# idle-looking window the more truthful of the two lies.
#
# Silence, not elapsed time, is the signal, and that distinction is the whole
# safety of this: a genuinely stuck CLI says NOTHING, while one that merely
# takes a while to abort (a Bash child resisting termination) keeps streaming.
# Firing on a clock instead would land mid-stream -- resetTurn() nulls the
# streaming bubble, the pulse and the stop button vanish while output is still
# printing, and the next delta opens an orphan bubble nothing settles.
IDLE_SYNC_SECONDS = 5.0

# THE FIVE-HOUR WALL (pcg-k02, wiki/usage-limit-wall.md). `-p` stops at it and
# never continues; the TUI waits and, at reset, sends this exact text as a
# hidden prompt. The window does the same, from here, so a reload or a
# minimised window does not lose the wait. The renderer hides this text the
# way the TUI's isMeta does (render.js AUTO_RESUME).
AUTO_RESUME_PROMPT = ("Your claude.ai usage limit has reset. Continue the task you "
                      "were working on when the limit was reached; do not repeat "
                      "work that is already complete.")
AUTO_RESUME_HORIZON = 24 * 3600   # the TUI's own cutoff: further out, no wait
AUTO_RESUME_JITTER = (5.0, 30.0)  # after resetsAt, like the TUI, never before
# Checked on a short tick against the WALL clock, not one long timer: a PC that
# slept through the reset must not fire on waking - the TUI calls that "stale"
# and asks instead. A tick that crosses the reset after a gap longer than the
# grace slept through it.
AUTO_RESUME_TICK = 15.0
AUTO_RESUME_GRACE = 120.0

# What /recap says when it has nothing to recap or could not generate one, read
# out of the 2.1.235 bundle. All three come back as an ordinary SUCCESSFUL
# result, so the text is the only thing that tells them from a real recap.
# Re-check after a CLI upgrade; a drifted string costs one stray line, not a
# crash.
# get_context_usage gets its own, much longer budget. It is free, it runs
# off-thread, and nothing waits on it -- but it is not fast: its answer prices
# every skill, agent, MCP tool, slash command and memory file in scope, and it
# is asked at the one moment the CLI is busiest (right after a result).
# Measured 13 s on this PC after a free local command and longer after a real
# turn; the old 5 s budget meant the window's context meter never moved HERE
# and moved fine on a bare machine. See wiki/control-protocol.md §9.
CONTEXT_USAGE_TIMEOUT = 60.0

RECAP_NON_ANSWERS = ("Nothing to recap yet", "Recap cancelled",
                     "Couldn't generate a recap")

# command_lifecycle states that CLOSE a message: `queued` and `started` say
# nothing anyone here can act on. Exactly one of these arrives per command --
# `cancelled` is also what a user-requested removal looks like, so it is not by
# itself a failure. See wiki/cli-stream-json-findings.md "The message queue".
LIFECYCLE_TERMINAL = frozenset({"completed", "cancelled", "discarded",
                                "refused"})

# The approval postures the pill offers -> (CLI permission mode, wrapper
# auto-approve). `bypassPermissions` is never sent (the engine refuses it). The
# full-auto posture «تأیید همه» is wrapper-side -- the CLI still asks us, we
# answer instantly, and every answer is logged.
#
# «خودکار» (2026-12-18) is the CLI's OWN `auto` mode, Claude Desktop's default:
# its safety classifier lets ordinary work through and hands a call it blocks to
# a person as an ordinary can_use_tool request (decision_reason_type
# "classifier"), which no remembered grant may answer. What the classifier lets
# through never reaches request(), so PermissionBroker.observe() logs it from the
# stream into the same audit list -- approved without asking, never silently.
# Measured on 2.1.340: a Write and a Bash ran with no can_use_tool at all.
POSTURES = {
    # `plan` is the CLI's own mode: it refuses every edit and every command and
    # answers with a plan instead, which the model then asks to leave through
    # ExitPlanMode -- a normal can_use_tool request, so the plan arrives in the
    # same dialog as any other approval and is NOT in AUTO_ALLOW.
    "plan": ("plan", False),
    "ask": ("default", False),
    "acceptEdits": ("acceptEdits", False),
    "auto": ("auto", False),
    "autoApprove": ("default", True),
}

# The reverse map, for a mode the CLI changed by itself -- approving a plan
# leaves `plan` behind. `default` is deliberately absent: two postures map to
# it, so an echo of `default` is ambiguous and handled in sync_cli_mode().
CLI_MODE_POSTURE = {"plan": "plan", "acceptEdits": "acceptEdits", "auto": "auto"}

# Longest session title we ask the CLI to store. Titles render in a narrow
# sidebar; anything longer is truncated by CSS anyway.
TITLE_MAX = 60
# Same reasoning for a project's display name (one line in the same sidebar).
NAME_MAX = 64

EDGE_CANDIDATES = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
]
# A Linux desktop: any Chromium takes --app=, in this order of preference.
LINUX_BROWSERS = ("microsoft-edge", "microsoft-edge-stable", "google-chrome",
                  "google-chrome-stable", "chromium", "chromium-browser", "brave-browser")

# `--serve` (wiki/linux-ssh.md): the window is on ANOTHER machine, at the end of
# an SSH tunnel. Nothing may open on this machine's screen then -- no tkinter
# dialog, no editor, no file manager -- because nobody is looking at it, and the
# server outlives every window instead of following the last one out.
REMOTE = False
SERVE_PORT = 8765
# What _send() compresses for a remote window, and from what size up.
GZIP_TYPES = ("text/", "application/json", "image/svg+xml")
GZIP_MIN_BYTES = 1024

# Seconds with zero SSE clients before the server tears itself down.
IDLE_SHUTDOWN_SECONDS = 10.0
SSE_HEARTBEAT_SECONDS = 15.0

MIME_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".woff2": "font/woff2",
    ".svg": "image/svg+xml",
    ".ico": "image/x-icon",
}


def _version_key(text: str | None) -> tuple:
    found = CLI_VERSION_RE.search(text or "")
    return tuple(int(p) for p in found.group(0).split(".")) if found else ()


def find_claude() -> str:
    """Locate the real CLI. Never assume PATH resolves it under pythonw.

    PATH's `claude` is not necessarily the one the person runs: a systemd unit
    starts with a PATH that has no ~/.local/bin in it (where the native
    installer puts the self-updating CLI, on Linux too), and on 212.80.8.2
    (2026-10-17) PATH found a frozen /usr/local/bin/claude -> 2.1.259 while the
    shell ran ~/.local/bin/claude 2.1.301 -- so the window refused a model the
    person's own terminal served. With more than one install, take the newest."""
    candidates: list[str] = []
    seen: set[str] = set()
    for path in (shutil.which("claude"),
                 Path.home() / ".local" / "bin" / "claude.exe",
                 Path.home() / ".local" / "bin" / "claude",
                 Path.home() / ".claude" / "local" / "claude"):
        if not path or not Path(path).is_file():
            continue
        real = os.path.realpath(path)
        if real not in seen:
            seen.add(real)
            candidates.append(str(path))
    if not candidates:
        raise SystemExit("claude CLI not found. Install it, then re-run.")
    if len(candidates) == 1:
        return candidates[0]
    # max() keeps the first of equals, so PATH's wins a tie or an unreadable version.
    return max(candidates, key=lambda c: _version_key(cli_version(c)))


def has_desktop() -> bool:
    """Is there a screen on THIS machine that the person is looking at?"""
    if REMOTE:
        return False
    if sys.platform in ("win32", "darwin"):
        return True
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def desktop_open(target: Path | str) -> None:
    """What a double-click does: `startfile` on Windows, xdg-open on a Linux
    desktop. Raises OSError where there is no desktop to open it on."""
    if not has_desktop():
        raise OSError("no desktop on this machine")
    if sys.platform == "win32":
        os.startfile(str(target))   # noqa: S606 - Windows-only by design
        return
    opener = shutil.which("open" if sys.platform == "darwin" else "xdg-open")
    if not opener:
        raise OSError("xdg-open not found")
    subprocess.Popen([opener, str(target)], stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True)


LINK_SCHEMES = ("http", "https", "mailto")


def checked_link(url: object) -> str | None:
    """URL if a link in the window may go to the default browser, else None.
    `startfile` on anything else is "run this": a `file:` URL, a bare path or
    a registered protocol handler would be launched, not shown."""
    if not isinstance(url, str) or not 0 < len(url) <= 4096:
        return None
    if any(c.isspace() or ord(c) < 0x20 or ord(c) == 0x7F for c in url):
        return None
    parsed = urlparse(url)
    if parsed.scheme.lower() not in LINK_SCHEMES:
        return None
    if parsed.scheme.lower() != "mailto" and not parsed.netloc:
        return None
    return url


def shell_command(command: str, shell: str | None = None) -> str | list[str]:
    """argv for running `command` the way the user's own shell would.

    Windows: `cmd /s /c "<command>"`, never shell=True -- cmd strips the outer
    quote pair of a command that starts with a quoted exe path, which is exactly
    what every statusLine running node or python out of "C:\\Program Files\\…"
    looks like. `/s /c` is the documented form: strip one pair, pass the rest.
    POSIX: `<shell> -c`, `/bin/sh` unless the caller names one."""
    if sys.platform == "win32":
        return f'{os.environ.get("COMSPEC", "cmd.exe")} /s /c "{command}"'
    return [shell or "/bin/sh", "-c", command]


def config_dir() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "persian-claude"


def persistent_token() -> str:
    """`--serve`'s token: the same one across restarts, so a window reopened
    after the server came back up (or a second SSH tunnel) still gets in.
    0600, because whoever reads it IS this user as far as the window goes."""
    path = config_dir() / "token"
    try:
        saved = path.read_text(encoding="ascii").strip()
        if len(saved) >= 32:
            os.chmod(path, 0o600)
            return saved
    except (OSError, UnicodeDecodeError):
        pass
    path.parent.mkdir(parents=True, exist_ok=True)
    fresh = secrets.token_urlsafe(32)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="ascii") as handle:
        handle.write(fresh + "\n")
    return fresh


# --- the app lock (wiki/app-lock.md) -----------------------------------------
#
# A password on THIS server's window -- the «این رایانه» tab, or one Linux
# server's tab -- enforced HERE, not in the page: while locked every data route
# answers 423 and the event stream holds what it would have sent, so a DevTools
# console, a typed URL or a hidden overlay gets nothing. The record keeps a
# PBKDF2 hash, never the password. It locks itself when no window has said
# "someone is here" (/api/lock/alive) for the configured seconds; the page
# stops saying so when the window loses focus, its tab is left, or nobody has
# touched a key for the configured minutes.
#
# NOT a defence against whoever can read this account's files: the CLI writes
# every transcript in plain text under ~/.claude/projects, and deleting the
# record removes the lock. On a Linux server that takes a shell there, and the
# tab's SSH key -- encrypted with the same password (servers.py) -- is what
# stands in front of that.

LOCK_ITERATIONS = 600_000
LOCK_FOCUS_RANGE = (5, 3600)          # seconds with nobody here
LOCK_IDLE_RANGE = (0, 24 * 60)        # minutes with no key or click; 0 = off
LOCK_MIN_PASSWORD = 4
LOCK_ALIVE_GRACE = 4.0                # the page says "here" every 2 s
LOCK_FREE_TRIES = 3                   # wrong passwords before the waits start
LOCK_MAX_WAIT = 900
RECOVERY_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"

# Reachable while locked. Everything else is 423. The page's own files carry
# no data; /api/servers* are the tab strip's, and other tabs keep working
# while this one is locked (the user's decision, 2026-12-17).
LOCK_OPEN_GET = frozenset({"/", "/index.html", "/favicon.ico", "/api/lock", "/api/events",
                           "/api/servers"})
LOCK_OPEN_POST = frozenset({"/api/lock/unlock", "/api/lock/now", "/api/lock/alive",
                            "/api/lock/recover", "/api/servers/tabs", "/api/servers/open",
                            "/api/servers/unlock", "/api/servers/lock/now",
                            "/api/servers/lock/alive",
                            "/api/attention", "/api/open-link"})


def lock_dir() -> Path:
    if os.environ.get("PCG_STATE_DIR"):
        return Path(os.environ["PCG_STATE_DIR"])
    if sys.platform == "win32" and os.environ.get("APPDATA"):
        return Path(os.environ["APPDATA"]) / "persian-claude"
    return config_dir()


def lock_hash(secret: str, salt: bytes, iterations: int = LOCK_ITERATIONS) -> str:
    """NFC first: the same Persian word typed on two keyboards can arrive as
    two code point sequences."""
    raw = unicodedata.normalize("NFC", secret).encode("utf-8")
    return hashlib.pbkdf2_hmac("sha256", raw, salt, iterations).hex()


def lock_secret_record(secret: str) -> dict:
    salt = secrets.token_bytes(16)
    return {"salt": salt.hex(), "iterations": LOCK_ITERATIONS, "hash": lock_hash(secret, salt)}


def lock_secret_matches(record: object, secret: str) -> bool:
    if not isinstance(record, dict) or not isinstance(secret, str) or len(secret) > 1024:
        return False
    try:
        salt = bytes.fromhex(str(record["salt"]))
        iterations = int(record.get("iterations") or LOCK_ITERATIONS)
        expected = str(record["hash"])
    except (KeyError, TypeError, ValueError):
        return False
    if not 100_000 <= iterations <= 10_000_000:
        return False
    return secrets.compare_digest(lock_hash(secret, salt, iterations), expected)


def recovery_code() -> str:
    raw = "".join(secrets.choice(RECOVERY_ALPHABET) for _ in range(20))
    return "-".join(raw[i:i + 4] for i in range(0, 20, 4))


def recovery_normal(code: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", code.upper()) if isinstance(code, str) else ""


def lock_numbers(focus: object, idle: object) -> tuple[int, int] | None:
    try:
        focus_s, idle_m = int(focus), int(idle)
    except (TypeError, ValueError):
        return None
    if not (LOCK_FOCUS_RANGE[0] <= focus_s <= LOCK_FOCUS_RANGE[1]
            and LOCK_IDLE_RANGE[0] <= idle_m <= LOCK_IDLE_RANGE[1]):
        return None
    return focus_s, idle_m


class AppLock:
    """The record on disk (re-read whenever it changes, so a record removed
    over SSH -- the forgotten-password path -- takes effect at once) and the
    locked/unlocked state in memory. A server starts LOCKED when a record
    exists: every launch asks."""

    def __init__(self) -> None:
        self._mx = threading.Lock()
        self._changed = threading.Condition(self._mx)
        self._attempt = threading.Lock()    # one password check at a time
        self._locked = True
        self._shown = False                 # what the streams were last told
        self._last_alive = 0.0
        self.gen = 0
        self._cache: tuple[tuple[int, int], dict | None] | None = None

    @property
    def path(self) -> Path:
        return lock_dir() / "lock.json"

    def record(self) -> dict | None:
        try:
            st = self.path.stat()
        except OSError:
            return None
        key = (st.st_mtime_ns, st.st_size)
        cached = self._cache
        if cached and cached[0] == key:
            return cached[1]
        try:
            rec = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            rec = None
        if not (isinstance(rec, dict) and isinstance(rec.get("secret"), dict)):
            rec = None
        self._cache = (key, rec)
        return rec

    def _write(self, rec: dict | None) -> None:
        self._cache = None
        if rec is None:
            try:
                self.path.unlink()
            except FileNotFoundError:
                pass
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name("lock.json.tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(rec, handle)
        os.replace(tmp, self.path)

    def is_locked(self) -> bool:
        return self._locked and self.record() is not None

    def _notify(self) -> None:
        """Caller holds _mx."""
        now = self._locked and self.record() is not None
        if now != self._shown:
            self._shown = now
            self.gen += 1
            self._changed.notify_all()

    def _set(self, locked: bool) -> None:
        with self._mx:
            self._locked = locked
            if not locked:
                self._last_alive = time.monotonic()
            self._notify()

    def lock_now(self) -> None:
        self._set(True)

    def alive(self) -> None:
        with self._mx:
            if not self._locked:
                self._last_alive = time.monotonic()

    def tick(self) -> None:
        rec = self.record()
        with self._mx:
            if rec is not None and not self._locked:
                quiet = time.monotonic() - self._last_alive
                if quiet > int(rec.get("focus") or 30) + LOCK_ALIVE_GRACE:
                    self._locked = True
            self._notify()

    def wait_change(self, gen: int, timeout: float) -> int:
        with self._changed:
            if self.gen == gen:
                self._changed.wait(timeout)
            return self.gen

    def state(self) -> dict:
        rec = self.record()
        if rec is None:
            return {"enabled": False, "locked": False, "min": LOCK_MIN_PASSWORD}
        return {"enabled": True, "locked": self.is_locked(),
                "focus": int(rec.get("focus") or 30), "idle": int(rec.get("idle") or 0),
                "recovery": isinstance(rec.get("recovery"), dict),
                "wait": max(0, int(float(rec.get("next_at") or 0) - time.time() + 0.999)),
                "min": LOCK_MIN_PASSWORD}

    def _try(self, field: str, secret: str) -> tuple[bool, int]:
        """(matched, seconds to wait before the next try). Wrong answers are
        counted IN THE RECORD, so a restart does not reset the wait."""
        with self._attempt:
            rec = self.record()
            if rec is None:
                return False, 0
            wait = float(rec.get("next_at") or 0) - time.time()
            if wait > 0:
                return False, int(wait + 0.999)
            ok = lock_secret_matches(rec.get(field), secret)
            fails = 0 if ok else int(rec.get("fails") or 0) + 1
            delay = 0 if fails < LOCK_FREE_TRIES else min(LOCK_MAX_WAIT,
                                                          5 * 2 ** (fails - LOCK_FREE_TRIES))
            if fails != int(rec.get("fails") or 0) or rec.get("next_at"):
                self._write({**rec, "fails": fails, "next_at": time.time() + delay if delay else 0})
            return ok, delay

    def unlock(self, password: str) -> dict:
        if self.record() is None:
            self._set(False)
            return {"ok": True}
        ok, wait = self._try("secret", password)
        if ok:
            self._set(False)
        return {"ok": ok, "wait": wait}

    def create(self, password: str, focus: int, idle: int, recovery: bool) -> dict:
        code = recovery_code() if recovery else None
        rec = {"v": 1, "secret": lock_secret_record(password), "focus": focus, "idle": idle,
               "fails": 0, "next_at": 0}
        if code:
            rec["recovery"] = lock_secret_record(recovery_normal(code))
        with self._attempt:
            self._write(rec)
        self._set(False)
        return {"ok": True, "recovery": code}

    def change(self, old: str, new: str) -> dict:
        ok, wait = self._try("secret", old)
        if not ok:
            return {"ok": False, "wait": wait}
        with self._attempt:
            rec = self.record()
            if rec is None:
                return {"ok": False, "wait": 0}
            self._write({**rec, "secret": lock_secret_record(new)})
        return {"ok": True}

    def settings(self, focus: int, idle: int) -> dict:
        with self._attempt:
            rec = self.record()
            if rec is None:
                return {"ok": False}
            self._write({**rec, "focus": focus, "idle": idle})
        self.alive()
        return {"ok": True}

    def remove(self, password: str) -> dict:
        ok, wait = self._try("secret", password)
        if ok:
            with self._attempt:
                self._write(None)
            self._set(True)     # a record written later by hand starts locked
        return {"ok": ok, "wait": wait}

    def recover(self, code: str, password: str) -> dict:
        rec = self.record()
        if rec is None or not isinstance(rec.get("recovery"), dict):
            return {"ok": False, "wait": 0, "error": "norecovery"}
        ok, wait = self._try("recovery", recovery_normal(code))
        if not ok:
            return {"ok": False, "wait": wait}
        fresh = recovery_code()
        with self._attempt:
            rec = self.record() or rec
            self._write({**rec, "secret": lock_secret_record(password),
                         "recovery": lock_secret_record(recovery_normal(fresh)),
                         "fails": 0, "next_at": 0})
        self._set(False)
        return {"ok": True, "recovery": fresh}


APP_LOCK = AppLock()


def lock_watch() -> None:
    while True:
        try:
            APP_LOCK.tick()
        except Exception:                                      # noqa: BLE001
            pass
        time.sleep(1.0)


# --- login ------------------------------------------------------------------
#
# `/login` sent as text in -p answers "isn't available in this environment".
# `claude auth login` is the working path, and it runs on pipes: it prints the
# OAuth URL, then blocks on stdin for the code Anthropic's callback page shows
# (measured 2026-10-14, claude 2.1.296 -- wiki/cli-login.md). The window shows
# the link, the person pastes the code, we write it to that stdin.

AUTH_STATUS_TIMEOUT = 20
LOGIN_URL_TIMEOUT = 30      # spawn -> the URL is printed
LOGIN_CODE_TIMEOUT = 60     # code written -> the process exits
LOGIN_URL_RE = re.compile(r"https://\S+/oauth/authorize\?\S+")


def auth_status(claude_bin: str) -> dict:
    """`claude auth status --json`, trimmed to what the window shows.
    `loggedIn` is None when the CLI could not be asked at all."""
    try:
        done = subprocess.run([claude_bin, "auth", "status", "--json"],
                              capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=AUTH_STATUS_TIMEOUT,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        data = json.loads(done.stdout)
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return {"loggedIn": None}
    if not isinstance(data, dict):
        return {"loggedIn": None}
    return {"loggedIn": bool(data.get("loggedIn")),
            **{k: data[k] for k in ("email", "subscriptionType", "authMethod")
               if isinstance(data.get(k), str)}}


CLI_UPDATE_TIMEOUT = 600
CLI_UPDATE_EVERY = 24 * 3600    # --serve outlives every window; check daily
CLI_UPDATE_FIRST = 60           # after start: the first turn's spawn goes first
CLI_VERSION_RE = re.compile(r"\d+\.\d+\.\d+")


def cli_version(claude_bin: str) -> str | None:
    try:
        done = subprocess.run([claude_bin, "--version"], capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=AUTH_STATUS_TIMEOUT,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired):
        return None
    found = CLI_VERSION_RE.search(done.stdout)
    return found.group(0) if found else None


def autoupdate_allowed() -> bool:
    """The CLI updates itself only in its interactive REPL, never under -p --
    so a machine that only ever runs this window stays on the version it was
    installed with until a model it does not know is asked for (2026-10-16:
    2.1.259 refused claude-opus-5-5, which needs 2.1.280). The window does
    what the REPL would, and honours the same two switches that stop it."""
    if os.environ.get("DISABLE_AUTOUPDATER") not in (None, "", "0"):
        return False
    for path in (Path.home() / ".claude.json", USER_SETTINGS):
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and data.get("autoUpdates") is False:
            return False
    return True


class CliUpdate:
    """At most one `claude update` at a time, for the whole machine. When the
    version changed, every tab gets a new process on the same conversation
    (idle ones now, busy ones after their turn), the way an account switch
    does -- a running process keeps the old binary until it is respawned."""

    job: "CliUpdate | None" = None
    _lock = threading.Lock()

    def __init__(self, claude_bin: str, on_done) -> None:
        self.claude_bin = claude_bin
        self.on_done = on_done
        self.lines: list[str] = []
        self.rc: int | None = None
        self.before: str | None = None
        self.after: str | None = None

    @classmethod
    def start(cls, claude_bin: str, on_done) -> "CliUpdate":
        with cls._lock:
            if cls.job and cls.job.rc is None:
                return cls.job
            cls.job = CliUpdate(claude_bin, on_done)
        threading.Thread(target=cls.job._run, daemon=True).start()
        return cls.job

    def _run(self) -> None:
        self.before = cli_version(self.claude_bin)
        try:
            done = subprocess.run([self.claude_bin, "update"], capture_output=True, text=True,
                                  encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL,
                                  timeout=CLI_UPDATE_TIMEOUT,
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            self.lines = (done.stdout + done.stderr).strip().splitlines()[-40:]
            rc = done.returncode
        except (OSError, subprocess.TimeoutExpired) as err:
            self.lines = [str(err)]
            rc = 1
        self.after = cli_version(self.claude_bin)
        if rc == 0 and self.after and self.after != self.before:
            try:
                self.on_done()
            except Exception:                                      # noqa: BLE001
                pass
        self.rc = rc

    def state(self) -> dict:
        return {"running": self.rc is None, "rc": self.rc, "before": self.before,
                "after": self.after, "lines": self.lines[-12:]}


def cli_update_loop(claude_bin: str, on_done, every: float | None) -> None:
    """The background half: one check soon after start, then (EVERY) daily."""
    time.sleep(CLI_UPDATE_FIRST)
    while True:
        if autoupdate_allowed():
            CliUpdate.start(claude_bin, on_done)
        if not every:
            return
        time.sleep(every)


class LoginFlow:
    """At most one `claude auth login` at a time, for the whole window: a login
    is per machine, not per tab. Bytes, read in chunks -- the code prompt ends
    without a newline, so a line reader would never see it."""

    def __init__(self, claude_bin: str) -> None:
        self.claude_bin = claude_bin
        self.proc: subprocess.Popen | None = None
        self._out = bytearray()
        self._lock = threading.Lock()

    def _text(self) -> str:
        with self._lock:
            return self._out.decode("utf-8", "replace")

    def _pump(self, proc: subprocess.Popen) -> None:
        while True:
            try:
                chunk = proc.stdout.read1(4096)
            except (OSError, ValueError):
                return
            if not chunk:
                return
            with self._lock:
                self._out += chunk

    def _tail(self) -> str:
        """The CLI's last words, for an error line: the URL and prompt cut."""
        lines = [ln.strip() for ln in self._text().splitlines()]
        lines = [ln for ln in lines if ln and "oauth/authorize" not in ln
                 and not ln.startswith(("Opening browser", "Paste code"))]
        return lines[-1] if lines else ""

    def begin(self) -> dict:
        self.cancel()
        with self._lock:
            self._out = bytearray()
        try:
            proc = subprocess.Popen(
                [self.claude_bin, "auth", "login", "--claudeai"],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except OSError as err:
            return {"error": str(err)}
        self.proc = proc
        threading.Thread(target=self._pump, args=(proc,), daemon=True).start()
        deadline = time.monotonic() + LOGIN_URL_TIMEOUT
        while time.monotonic() < deadline:
            found = LOGIN_URL_RE.search(self._text())
            if found:
                return {"url": found.group(0)}
            if proc.poll() is not None:
                break
            time.sleep(0.1)
        self.cancel()
        return {"error": self._tail() or "no login link"}

    def _take(self, proc: subprocess.Popen) -> bool:
        """Claim a finished login exactly once: the pasted code and the browser
        callback can end the same process, and only one of them may report it
        (and respawn the tabs)."""
        with self._lock:
            if self.proc is not proc:
                return False
            self.proc = None
            return True

    def submit(self, code: str) -> dict:
        proc = self.proc
        if proc is None:
            return {"ok": False, "error": "no login in progress"}
        if proc.poll() is not None:   # the browser's callback got there first
            if not self._take(proc):
                return {"ok": False, "error": "no login in progress"}
            return {"ok": proc.returncode == 0}
        mark = len(self._text())
        try:
            proc.stdin.write(code.encode("utf-8") + b"\n")
            proc.stdin.flush()
            proc.wait(timeout=LOGIN_CODE_TIMEOUT)
        except subprocess.TimeoutExpired:
            self.cancel()
            return {"ok": False, "error": "timed out"}
        except OSError:
            pass
        rc = proc.poll()
        if not self._take(proc):
            return {"ok": False, "error": "no login in progress"}
        said = self._text()[mark:].strip()
        if rc == 0:
            return {"ok": True}
        return {"ok": False, "error": said.splitlines()[-1] if said else f"exit {rc}"}

    def state(self) -> dict:
        """The OTHER way a login ends. The CLI also listens on a localhost port
        and opens the browser with THAT as the redirect (the printed link is the
        manual one), so approving in the browser signs in with no code at all
        -- the process simply exits. The window polls this."""
        proc = self.proc
        if proc is None:
            return {"state": "idle"}
        rc = proc.poll()
        if rc is None:
            return {"state": "waiting"}
        if not self._take(proc):
            return {"state": "idle"}
        return {"state": "done", "ok": rc == 0}

    def cancel(self) -> None:
        with self._lock:
            proc, self.proc = self.proc, None
        if proc and proc.poll() is None:
            proc.kill()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass


def auth_logout(claude_bin: str) -> bool:
    try:
        done = subprocess.run([claude_bin, "auth", "logout"], capture_output=True,
                              timeout=AUTH_STATUS_TIMEOUT,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired):
        return False
    return done.returncode == 0


# --- accounts (pcg-6ml, wiki/accounts.md) -------------------------------------
#
# Several Claude accounts on ONE config dir: skills, hooks, settings, memory and
# history stay shared, only the identity moves. Measured on claude 2.1.300, the
# identity is two keys and nothing else:
#   - `claudeAiOauth` in <config>/.credentials.json. The same file holds
#     `mcpOAuth` (MCP servers' tokens), so only that one key is ever swapped.
#   - `oauthAccount` in the CLI's global config (~/.claude.json). That file is
#     the CLI's live state and can carry duplicate keys that a Python dict
#     would silently merge, so the one value is replaced in the TEXT and every
#     other byte is kept.
# A running CLI re-reads .credentials.json when its mtime moves (the bundle's
# lastCredentialsMtimeMs check), so a swap does not strand a turn in flight; the
# idle tabs are still respawned so nothing holds the old oauthAccount.

ACCOUNT_VAULT_NAME = ".persian-claude-accounts.json"


def claude_config_dir() -> Path:
    env = os.environ.get("CLAUDE_CONFIG_DIR")
    return Path(env) if env else Path.home() / ".claude"


def global_config_path() -> Path:
    """Where the CLI keeps oauthAccount: a legacy <config>/.config.json wins,
    else .claude.json in $CLAUDE_CONFIG_DIR or the home folder."""
    legacy = claude_config_dir() / ".config.json"
    if legacy.exists():
        return legacy
    env = os.environ.get("CLAUDE_CONFIG_DIR")
    return (Path(env) if env else Path.home()) / ".claude.json"


def chrome_default_enabled() -> bool:
    """The TUI's «/chrome → Enabled by default» choice, which `-p` does not
    read for itself (see spawn_args). False on any read or parse failure: a
    missing extension must never stop a conversation from starting."""
    try:
        data = json.loads(global_config_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(data, dict) and data.get("claudeInChromeDefaultEnabled") is True


def _write_private(path: Path, text: str) -> None:
    """Temp file + rename, the way the CLI writes its own (.claude.json.tmp.*),
    so a crash mid-write never leaves half a file. 0600 on POSIX: it holds
    live tokens. Windows refuses a rename onto a file someone has open for a
    moment, so that is retried briefly."""
    tmp = path.with_name(f"{path.name}.tmp.{os.getpid()}.{secrets.token_hex(4)}")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
        handle.write(text)
    for attempt in range(20):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if attempt == 19:
                tmp.unlink(missing_ok=True)
                raise
            time.sleep(0.05)


def _top_level_span(text: str, key: str) -> tuple[int, int] | None:
    """(start, end) of KEY's value in a JSON object's text, top level only, or
    None when the key is absent. ValueError when the text is not an object."""
    decoder = json.JSONDecoder()
    ws = re.compile(r"\s*")
    i = ws.match(text, 0).end()
    if text[i:i + 1] != "{":
        raise ValueError("not a JSON object")
    i = ws.match(text, i + 1).end()
    if text[i:i + 1] == "}":
        return None
    while True:
        name, i = decoder.raw_decode(text, i)
        i = ws.match(text, i).end()
        if text[i:i + 1] != ":":
            raise ValueError("expected ':'")
        start = ws.match(text, i + 1).end()
        _, end = decoder.raw_decode(text, start)
        if name == key:
            return start, end
        i = ws.match(text, end).end()
        if text[i:i + 1] == ",":
            i = ws.match(text, i + 1).end()
            continue
        if text[i:i + 1] == "}":
            return None
        raise ValueError("expected ',' or '}'")


def replace_top_level(text: str, key: str, value) -> str:
    """TEXT with KEY's top-level value set to VALUE (inserted first when
    absent), formatted the way JSON.stringify(_, null, 2) nests it."""
    rendered = json.dumps(value, indent=2, ensure_ascii=False).replace("\n", "\n  ")
    span = _top_level_span(text, key)
    if span:
        return text[:span[0]] + rendered + text[span[1]:]
    brace = text.index("{")
    entry = f"\n  {json.dumps(key)}: {rendered}"
    empty = re.match(r"\{\s*\}", text[brace:])
    if empty:
        return text[:brace] + "{" + entry + "\n}" + text[brace + empty.end():]
    return text[:brace + 1] + entry + "," + text[brace + 1:]


class AccountVault:
    """Every account this window has seen signed in, keyed by email: its
    claudeAiOauth and oauthAccount as they were when it last left the disk.

    The file sits beside .credentials.json (same owner, same 0600, never the
    repo, never a log). OAuth refresh tokens ROTATE: the CLI writes a new one
    on every refresh, so the copy that matters is always the one on disk now.
    capture() therefore runs before anything replaces it -- a switch, a new
    login -- and a stale vault copy of the ACTIVE account is never written back.
    """

    def __init__(self) -> None:
        self._lock = threading.RLock()

    @staticmethod
    def _vault_path() -> Path:
        return claude_config_dir() / ACCOUNT_VAULT_NAME

    @staticmethod
    def _creds_path() -> Path:
        return claude_config_dir() / ".credentials.json"

    def _load(self) -> dict:
        try:
            data = json.loads(self._vault_path().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        if not isinstance(data, dict) or not isinstance(data.get("accounts"), dict):
            data = {"version": 1, "active": None, "accounts": {}}
        return data

    def _save(self, data: dict) -> None:
        self._vault_path().parent.mkdir(parents=True, exist_ok=True)
        _write_private(self._vault_path(), json.dumps(data, indent=2, ensure_ascii=False))

    def _on_disk(self) -> tuple[dict, dict] | None:
        """(claudeAiOauth, oauthAccount) as the CLI has them now, or None when
        nobody is signed in through a subscription login."""
        try:
            creds = json.loads(self._creds_path().read_text(encoding="utf-8"))
            text = global_config_path().read_text(encoding="utf-8")
            span = _top_level_span(text, "oauthAccount")
            account = json.loads(text[span[0]:span[1]]) if span else None
        except (OSError, ValueError):
            return None
        oauth = creds.get("claudeAiOauth") if isinstance(creds, dict) else None
        if not (isinstance(oauth, dict) and oauth.get("accessToken")
                and isinstance(account, dict)
                and isinstance(account.get("emailAddress"), str)):
            return None
        return oauth, account

    def current_email(self) -> str | None:
        found = self._on_disk()
        return found[1]["emailAddress"] if found else None

    def capture(self) -> str | None:
        """File the account now on disk under its email and mark it active.
        Returns that email, or None when nobody is signed in."""
        with self._lock:
            found = self._on_disk()
            if not found:
                return None
            oauth, account = found
            email = account["emailAddress"]
            data = self._load()
            kept = data["accounts"].get(email) or {}
            if (data.get("active") == email and kept.get("oauth") == oauth
                    and kept.get("account") == account):
                return email   # nothing moved; a GET does not rewrite the file
            data["accounts"][email] = {"oauth": oauth, "account": account,
                                       "saved_at": int(time.time())}
            data["active"] = email
            self._save(data)
            return email

    @staticmethod
    def _expired(oauth: dict) -> bool:
        """The refresh token itself has run out: switching to it would land
        on "Not logged in", so the window offers a fresh login instead."""
        until = oauth.get("refreshTokenExpiresAt")
        if not isinstance(until, (int, float)):
            return False
        if until > 1e12:          # the CLI's timestamps are milliseconds
            until /= 1000
        return until < time.time()

    def listing(self) -> dict:
        with self._lock:
            active = self.capture()
            data = self._load()
            rows = []
            for email, entry in data["accounts"].items():
                oauth = entry.get("oauth") or {}
                account = entry.get("account") or {}
                rows.append({
                    "email": email,
                    "active": email == active,
                    "plan": oauth.get("subscriptionType"),
                    "org": account.get("organizationName"),
                    "expired": email != active and self._expired(oauth),
                })
            rows.sort(key=lambda r: (not r["active"], r["email"].lower()))
            return {"active": active, "accounts": rows}

    def switch(self, email: str) -> str | None:
        """Make EMAIL the account on disk. None on success, else the reason."""
        with self._lock:
            current = self.capture()
            if email == current:
                return None
            entry = self._load()["accounts"].get(email)
            if not entry:
                return "unknown account"
            if self._expired(entry.get("oauth") or {}):
                return "expired"
            try:
                creds_path = self._creds_path()
                try:
                    creds = json.loads(creds_path.read_text(encoding="utf-8"))
                except OSError:
                    creds = {}
                if not isinstance(creds, dict):
                    creds = {}
                creds["claudeAiOauth"] = entry["oauth"]
                config = global_config_path()
                text = config.read_text(encoding="utf-8") if config.exists() else "{}\n"
                # oauthAccount first: a CLI that reads the new token before the
                # new account would report the right email either way, but one
                # that saw only the token would fetch a profile for nothing.
                _write_private(config, replace_top_level(text, "oauthAccount", entry["account"]))
                _write_private(creds_path, json.dumps(creds, indent=2, ensure_ascii=False))
            except (OSError, ValueError) as err:
                return str(err)
            data = self._load()
            data["active"] = email
            self._save(data)
            return None

    def forget(self, email: str | None) -> bool:
        if not email:
            return False
        with self._lock:
            data = self._load()
            if data["accounts"].pop(email, None) is None:
                return False
            if data.get("active") == email:
                data["active"] = None
            self._save(data)
            return True


ACCOUNTS = AccountVault()


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


# Replay events kept PER TAB. Six long-lived conversations never reset any
# more, so this is the only bound left on Hub memory -- reset() used to supply
# one by accident, every time the single session was swapped.
HISTORY_MAX = 5000
# Wrapper events that each set one whole piece of a tab's chrome; the Hub keeps
# the latest of each past the bound above (Hub._sticky).
STICKY_SUBTYPES = frozenset({"init_info", "model", "effort", "output_style",
                             "posture", "usage", "statusline"})


class Hub:
    """Fan-out of CLI events to every connected SSE client.

    Replay history is bucketed by tab: every event carries the `tab` it belongs
    to (stamped by TabHub), one client replays all of them and routes per tab,
    and closing a tab drops its bucket wholesale.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._clients: set[queue.Queue] = set()
        self._history: dict[str | None, list[dict]] = {}
        # Tabs that have been closed. A stopped session's reader thread is
        # still draining a dying pipe and publishes wrapper/cli_exited some
        # milliseconds later -- without this it lands AFTER drop() and
        # re-creates the bucket it just deleted, which then replays to every
        # window for the life of the server.
        self._closed: set[str] = set()
        # Monotonic cursor stamped on every published event and sent as the
        # SSE `id:` field. An EventSource auto-reconnect sends it back as
        # Last-Event-ID, and subscribe() then replays only what the window
        # missed. Without this a reconnect (sleep/wake, any transient drop)
        # re-delivered the whole backlog: the transcript duplicated and the
        # renderer's user_echo/result counting ran a second time -- a
        # reconnect landing mid-turn left the window busy FOREVER, which is
        # the "finished session still says it is thinking" report.
        self._seq = 0
        # The latest event of each STATE subtype, per tab, kept outside the
        # bounded bucket. `init_info` is published once per spawn and carries
        # the model catalogue: a long conversation streams thousands of deltas
        # after it, the bucket drops it, and a reloaded window then had no model
        # list at all -- the model menu simply vanished from every old tab.
        # Each of these is a whole-state setter on the client, so the latest
        # one alone is the truth.
        self._sticky: dict[str | None, dict[str, dict]] = {}
        self.last_empty_at: float | None = time.monotonic()
        # Lock-state streams (/api/events?lock=1): no events, but a window
        # that holds only one -- a locked page -- is still a window, and the
        # idle watchdog must not take the server down under it.
        self._watchers = 0

    def subscribe(self, after: int = 0) -> queue.Queue:
        q: queue.Queue = queue.Queue()
        with self._lock:
            # Replay what already happened so a reconnecting window is not
            # blank. Order holds WITHIN a bucket, which is all that matters:
            # the client renders one tab at a time. `after` is the seq the
            # window last saw; 0 (a fresh window) replays everything.
            #
            # A FRESH window's replay is marked, because that window has to be
            # able to tell backlog from live: everything in it already happened,
            # and the give-back paths (a cancelled queued message hands its text
            # back to the composer) would re-run on every reload and grow a
            # zombie draft. A CURSOR-resume is deliberately NOT marked -- those
            # events have never been processed by that window, so they are
            # live-equivalent. Marked on a shallow COPY: the stored event is
            # replayed to every future subscriber and must stay pristine.
            #
            # Sticky state the bucket has already dropped goes first, in seq
            # order, so everything still in the bucket lands on top of it.
            for tab, bucket in self._history.items():
                oldest = bucket[0].get("seq", 0) if bucket else float("inf")
                kept = sorted((e for e in self._sticky.get(tab, {}).values()
                               if after < e.get("seq", 0) < oldest),
                              key=lambda e: e.get("seq", 0))
                for event in [*kept, *bucket]:
                    if event.get("seq", 0) > after:
                        q.put(event if after else {**event, "replayed": True})
            self._clients.add(q)
            self.last_empty_at = None
        return q

    def unsubscribe(self, q: queue.Queue) -> None:
        with self._lock:
            self._clients.discard(q)
            if not self._clients and not self._watchers:
                self.last_empty_at = time.monotonic()

    def watch(self, delta: int) -> None:
        with self._lock:
            self._watchers += delta
            if self._watchers > 0:
                self.last_empty_at = None
            elif not self._clients:
                self.last_empty_at = time.monotonic()

    def publish(self, event: dict) -> None:
        with self._lock:
            if event.get("tab") in self._closed:
                return
            self._seq += 1
            event["seq"] = self._seq
            bucket = self._history.setdefault(event.get("tab"), [])
            bucket.append(event)
            if event.get("type") == "wrapper" and event.get("subtype") in STICKY_SUBTYPES:
                self._sticky.setdefault(event.get("tab"), {})[event["subtype"]] = event
            if len(bucket) > HISTORY_MAX:
                del bucket[:-HISTORY_MAX]
            targets = list(self._clients)
        for q in targets:
            q.put(event)

    def idle_seconds(self) -> float:
        with self._lock:
            if self._clients or self._watchers or self.last_empty_at is None:
                return 0.0
            return time.monotonic() - self.last_empty_at

    def reset(self, tab: str | None = None) -> None:
        """Drop ONE tab's replay history and tell every window to clear it.

        Without this a window that reconnects would replay a conversation the
        tab no longer holds. Other tabs' buckets are untouched -- that is the
        whole difference from the single-session server this replaced.
        """
        with self._lock:
            self._history.pop(tab, None)
            self._sticky.pop(tab, None)
        self.publish({"type": "wrapper", "subtype": "reset", "tab": tab})

    def cut(self, tab: str | None, user_uuid: str) -> None:
        """After /rewind: forget this tab's replay from the message `user_uuid`
        on (its user_echo, or a CLI `user` event), so a reconnecting window
        does not draw the removed turns again. Whole-state setters stay: they
        are kept apart in _sticky only once the bucket has dropped them."""
        with self._lock:
            bucket = self._history.get(tab) or []
            at = next((i for i, e in enumerate(bucket) if e.get("uuid") == user_uuid
                       and (e.get("type") == "user" or e.get("subtype") == "user_echo")),
                      None)
            if at is not None:
                bucket[at:] = [e for e in bucket[at:] if e.get("type") == "wrapper"
                               and e.get("subtype") in STICKY_SUBTYPES]

    def drop(self, tab: str) -> None:
        """Forget a closed tab entirely: nothing of it replays again, and
        nothing it publishes from here on is kept either."""
        with self._lock:
            self._history.pop(tab, None)
            self._sticky.pop(tab, None)
            self._closed.add(tab)


class TabHub:
    """A Hub view bound to one tab: `publish` stamps, `reset` scopes.

    Every publisher underneath a conversation -- the ClaudeSession, its
    PermissionBroker, the /api/message echo -- holds one of these instead of
    the Hub itself, so all ~16 publish sites tag their events without knowing
    that tabs exist.
    """

    def __init__(self, hub: Hub, tab: str) -> None:
        self.hub = hub
        self.tab = tab

    def publish(self, event: dict) -> None:
        event["tab"] = self.tab
        self.hub.publish(event)

    def reset(self) -> None:
        self.hub.reset(self.tab)


PROJECTS_DIR = Path.home() / ".claude" / "projects"
RECENTS_FILE = HERE / "recents.json"
ARCHIVED_FILE = HERE / "archived.json"
PINNED_FILE = HERE / "pinned.json"
# Display-name overrides, {path: name}. Wrapper-only state: the CLI has no
# project-rename route (rename_session is a SESSION thing), and the folder on
# disk is never touched -- so it lives here beside the other three lists.
NAMES_FILE = HERE / "names.json"
# Pinned MESSAGES, {session_id: [{uuid, label}]} (the transcript's pin rail,
# pcg-8ip). Wrapper-only state like names.json: the CLI has no such idea.
PINS_FILE = HERE / "pins.json"
# The sidebar as a session manager (CLAUDE-2-REFERENCE.md §3 item 2):
# {"sessions": {session_id: {pinned, unread, section}}, "sections": [{id, name}]}.
# Wrapper-only, like pins.json -- the CLI has no idea of a section.
SESSION_META_FILE = HERE / "session-meta.json"
# Saved side chats (`/btw` kept, §3 item 3): {session_id: [{id, title, created,
# items: [{q, a, ts}]}]}. The CLI's side_question keeps nothing; this does.
SIDE_CHATS_FILE = HERE / "side-chats.json"
# The window's settings page (§3 items 4-6): {key: value}, keys and values
# checked against UI_SETTINGS below. Here rather than in the page's storage
# because that dies with the window (the port, and so the origin, changes
# every run -- prefs.js PREFS_STORE).
UI_SETTINGS_FILE = HERE / "ui-settings.json"
MAX_RECENTS = 10


def transcript_dir(cwd: Path) -> Path | None:
    """Locate ~/.claude/projects/<sanitized-cwd>/ for a working directory.

    The CLI builds the folder name by replacing path separators and the drive
    colon with "-", so C:\\Users\\x\\proj becomes C--Users-x-proj. That is an
    observed rule, not a documented one, so if the derived name is missing we
    fall back to reading the `cwd` recorded inside each transcript. The fallback
    is what keeps history working if the naming scheme ever changes.
    """
    if not PROJECTS_DIR.is_dir():
        return None

    guess = PROJECTS_DIR / str(cwd).replace(":", "-").replace("\\", "-").replace("/", "-")
    if guess.is_dir():
        return guess

    target = str(cwd).lower()
    for candidate in PROJECTS_DIR.iterdir():
        if not candidate.is_dir():
            continue
        for transcript in candidate.glob("*.jsonl"):
            recorded = _first_field(transcript, "cwd")
            if recorded and recorded.lower() == target:
                return candidate
            break   # one line is enough to identify the folder
    return None


def _first_field(path: Path, field: str) -> str | None:
    try:
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            for line in handle:
                try:
                    value = json.loads(line).get(field)
                except json.JSONDecodeError:
                    continue
                if value:
                    return value
    except OSError:
        pass
    return None


def list_sessions(cwd: Path) -> list[dict]:
    """Session list for the history browser: newest first, with a preview."""
    folder = transcript_dir(cwd)
    return _sessions_in(folder) if folder else []


# session_meta() reads a transcript end to end, and the sidebar asks for every
# session of every project on each refresh. Measured 2026-10-06 on a machine
# with 1452 transcripts (1.8 GB): 1.8 s per /api/projects with the disk cache
# warm, all of it under the GIL, so every open conversation's events stalled
# behind it. Keyed on (mtime_ns, size): an append changes both. The lock makes
# a second caller wait for the first scan and then read its answers, instead of
# both doing it.
_META_CACHE: dict[str, tuple[int, int, tuple]] = {}
_META_LOCK = threading.Lock()


def _cached_meta(transcript: Path, stat: os.stat_result) -> tuple:
    stamp = (stat.st_mtime_ns, stat.st_size)
    with _META_LOCK:
        hit = _META_CACHE.get(str(transcript))
        if hit is None or hit[:2] != stamp:
            hit = (*stamp, session_meta(transcript))
            _META_CACHE[str(transcript)] = hit
    return hit[2]


def _sessions_in(folder: Path) -> list[dict]:
    sessions = []
    for transcript in folder.glob("*.jsonl"):
        try:
            stat = transcript.stat()
        except OSError:
            continue
        mtime = stat.st_mtime
        preview, title, spoken = _cached_meta(transcript, stat)
        sessions.append({
            "session_id": transcript.stem,
            # When the conversation last SAID something, not when the file was
            # last touched -- see session_meta(). mtime only stands in for a
            # transcript with no message in it at all.
            "modified": spoken or mtime,
            "preview": (preview or "")[:160],
            "title": title,
        })
    sessions.sort(key=lambda item: item["modified"], reverse=True)
    return sessions


# --- the sidebar's full-text search (pcg-1eo, 2026-10-18) ---------------------
#
# The sidebar matches titles and first prompts itself; this is the rest of what
# was SAID — user and assistant text only, never tool output or thinking.
# Measured 2026-10-18: 589 transcripts, 1.6 GB on disk, 8.8 M characters of
# that kind; a cold scan is ~4 s, so every transcript's text is kept here,
# keyed like _META_CACHE on (mtime_ns, size) and re-read only when it changed.
_TEXT_CACHE: dict[str, tuple[int, int, list[tuple[str, str]]]] = {}
_TEXT_LOCK = threading.Lock()
SEARCH_LIMIT = 30
SEARCH_SNIPPET = 48     # characters of context on each side of a hit
_FOLD_DROP = dict.fromkeys(map(ord, "‌‍‎‏"))
_FOLD_SWAP = str.maketrans({"ي": "ی", "ك": "ک"})


def fold_text(text: str) -> str:
    """chrome.js foldText(): case, the half-space and the bidi marks, and the
    Arabic ي/ك a pasted word carries — so «میخواهم» finds «می‌خواهم»."""
    return text.lower().translate(_FOLD_DROP).translate(_FOLD_SWAP)


def _spoken_texts(transcript: Path) -> list[tuple[str, str]]:
    """(folded, original) for every user/assistant text the person saw."""
    out: list[tuple[str, str]] = []
    try:
        with transcript.open(encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if '"type":"user"' not in line and '"type":"assistant"' not in line:
                    continue
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if (event.get("type") not in ("user", "assistant") or event.get("isMeta")
                        or event.get("isSidechain")):
                    continue
                content = (event.get("message") or {}).get("content")
                parts = [content] if isinstance(content, str) else [
                    p.get("text") for p in content or []
                    if isinstance(p, dict) and p.get("type") == "text"]
                for text in parts:
                    # The CLI's own wrappers (<command-name>, caveats, task
                    # notifications) are not something anyone typed or read.
                    if isinstance(text, str) and text.strip() and not text.lstrip().startswith("<"):
                        out.append((fold_text(text), text))
    except OSError:
        return []
    return out


def _texts_of(transcript: Path, stat: os.stat_result) -> list[tuple[str, str]]:
    stamp = (stat.st_mtime_ns, stat.st_size)
    hit = _TEXT_CACHE.get(str(transcript))
    if hit is None or hit[:2] != stamp:
        hit = (*stamp, _spoken_texts(transcript))
        _TEXT_CACHE[str(transcript)] = hit
    return hit[2]


def _snippet(original: str, query: str) -> str:
    """The words around the first hit, in the ORIGINAL text: folded one
    character at a time, remembering where each folded character came from."""
    folded: list[str] = []
    source: list[int] = []
    for i, char in enumerate(original):
        for f in fold_text(char):
            folded.append(f)
            source.append(i)
    at = "".join(folded).find(query)
    if at < 0:
        return ""
    start, end = source[at], source[at + len(query) - 1] + 1
    left = max(0, start - SEARCH_SNIPPET)
    right = min(len(original), end + SEARCH_SNIPPET)
    text = " ".join(original[left:right].split())
    return ("…" if left else "") + text + ("…" if right < len(original) else "")


def search_transcripts(query: str) -> list[dict]:
    """Sessions whose spoken text contains `query`, newest first, one hit each.

    The project path and worktree are resolved the way list_projects() does
    it, so the window can draw each hit as the row it already knows."""
    q = fold_text(query).strip()
    hits: list[dict] = []
    if not PROJECTS_DIR.is_dir():
        return hits
    with _TEXT_LOCK:
        for candidate in PROJECTS_DIR.iterdir():
            if not candidate.is_dir():
                continue
            transcripts = list(candidate.glob("*.jsonl"))
            if not transcripts:
                continue
            cwd = _first_field(transcripts[0], "cwd")
            if not cwd:
                continue
            split = split_worktree(cwd)
            path, worktree = (split[0], split[1]) if split else (cwd, None)
            for transcript in transcripts:
                try:
                    stat = transcript.stat()
                except OSError:
                    continue
                texts = _texts_of(transcript, stat)
                if not q:
                    continue   # an empty query only warms the cache
                found = next((orig for folded, orig in texts if q in folded), None)
                if found is not None:
                    hits.append({"session_id": transcript.stem, "path": path,
                                 "worktree": worktree, "modified": stat.st_mtime,
                                 "snippet": _snippet(found, q)})
    hits.sort(key=lambda h: h["modified"], reverse=True)
    return hits[:SEARCH_LIMIT]


# --- git worktrees -----------------------------------------------------------
#
# `claude … --worktree <name>` creates <cwd>/.claude/worktrees/<name> on branch
# worktree-<name> AT SPAWN, before initialize, and holds a git lock on it for
# the life of the process (measured 2026-09-06, CLI 2.1.263; a second spawn with
# the same name reuses it silently). Two consequences the rest of this file has
# to respect:
#   * the process cwd stays the REPO — only the flag differs;
#   * the transcript lands under the WORKTREE's sanitised path, not the repo's,
#     so every by-id transcript lookup for such a tab uses worktree_cwd.
# Removing a worktree is not ours to do: the CLI owns the lock.
WORKTREE_NAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
# Either separator: the name arrives from a browser, the path from the CLI's own
# transcript, and Windows writes both.
_WORKTREE_IN_PATH = re.compile(
    r"^(?P<parent>.+)[\\/]\.claude[\\/]worktrees[\\/](?P<name>[^\\/]+)[\\/]?$")


def worktree_path(cwd: Path, name: str) -> Path:
    return cwd / ".claude" / "worktrees" / name


def split_worktree(path_str: str) -> tuple[str, str] | None:
    """(repo, name) when this path IS a worktree the CLI made, else None."""
    match = _WORKTREE_IN_PATH.match(path_str or "")
    return (match.group("parent"), match.group("name")) if match else None


# Names `worktree: "auto"` has handed out in this process, per repo. The CLI
# creates the worktree folder only AFTER spawn, so checking the disk alone
# gives two quick opens (the new-session page's «گروه» launches four back to
# back) the same agent-<n> -- two conversations in one worktree, which is the
# thing a worktree exists to prevent. BRIDGEMIND-PORT.md §D8 / M5.
_WORKTREE_HANDED: set[tuple[str, str]] = set()
_WORKTREE_LOCK = threading.Lock()


def next_worktree_name(cwd: Path) -> str:
    """What `worktree: "auto"` means: the smallest agent-<n> this repo has not
    got yet, on disk or handed out earlier in this process. No name prompt —
    the audience does not know what a worktree is."""
    repo = str(cwd).lower()
    with _WORKTREE_LOCK:
        n = 1
        while (worktree_path(cwd, f"agent-{n}").exists()
               or (repo, f"agent-{n}") in _WORKTREE_HANDED):
            n += 1
        _WORKTREE_HANDED.add((repo, f"agent-{n}"))
        return f"agent-{n}"


def resolve_worktree(cwd: Path, raw) -> tuple[str | None, str | None]:
    """(name, error) for a request's optional `worktree` field.

    Empty/absent is not an error — it is the ordinary "open a chat here". A
    name is refused outright outside a git repo, because the CLI would create
    the worktree at spawn and fail there, after the tab already exists.
    """
    name = raw.strip() if isinstance(raw, str) else ""
    if not name:
        return None, None
    if not (cwd / ".git").exists():
        return None, "not a git repo"
    if name == "auto":
        return next_worktree_name(cwd), None
    if not WORKTREE_NAME_RE.match(name):
        return None, "bad worktree name"
    return name, None


def list_projects() -> list[dict]:
    """Sidebar data: every project the CLI has transcripts for, plus recent
    folders opened through the wrapper that have no transcripts yet.

    The real cwd is read from inside the transcripts, not un-sanitised from the
    folder name — the name mangling is lossy (both ":" and "\\" become "-").
    Projects whose folder no longer exists on disk are dropped: opening one
    would only produce a "not a folder" error.
    """
    projects: dict[str, dict] = {}   # lowercased real path -> entry
    # Sessions the CLI wrote inside a worktree, waiting for their repo to turn
    # up: [(repo path, sessions)]. They are NOT projects of their own — the
    # user opened one conversation in a side branch of a project they already
    # have, and a second sidebar row for `…/.claude/worktrees/agent-1` is the
    # wrapper leaking its own mechanism at them.
    folded: list[tuple[str, list[dict]]] = []

    def entry_for(path_str: str) -> dict:
        key = path_str.lower()
        if key not in projects:
            projects[key] = {"path": path_str, "modified": 0.0, "sessions": []}
        return projects[key]

    if PROJECTS_DIR.is_dir():
        for candidate in PROJECTS_DIR.iterdir():
            if not candidate.is_dir():
                continue
            transcripts = list(candidate.glob("*.jsonl"))
            if not transcripts:
                continue
            cwd = _first_field(transcripts[0], "cwd")
            if not cwd or not Path(cwd).is_dir():
                continue
            split = split_worktree(cwd)
            if split:
                repo, name = split
                sessions = _sessions_in(candidate)
                for item in sessions:
                    # What the row shows as a chip, and what a resume has to
                    # pass back so the CLI reuses this worktree.
                    item["worktree"] = name
                folded.append((repo, sessions))
                continue
            entry = entry_for(cwd)
            entry["sessions"] = _sessions_in(candidate)
            if entry["sessions"]:
                entry["modified"] = entry["sessions"][0]["modified"]
    for recent in load_recents():
        if Path(recent).is_dir():
            entry_for(recent)
    # Folded AFTER recents and only into a repo that is listed on its own
    # account: entry_for() would otherwise CREATE the parent row, so a repo
    # whose transcripts are gone would come back as a project made entirely of
    # its worktrees.
    for repo, sessions in folded:
        entry = projects.get(repo.lower())
        if entry is None or not sessions:
            continue
        entry["sessions"] = sorted(entry["sessions"] + sessions,
                                   key=lambda item: item["modified"], reverse=True)
        entry["modified"] = max(entry["modified"], entry["sessions"][0]["modified"])
    archived = {a.lower() for a in load_archived()}
    pinned = {p.lower() for p in load_pinned()}
    names = _names_lower()
    # The sidebar's own facts about each conversation: pinned, marked unread,
    # filed in a section. Written onto the session rows so the window has one
    # payload to draw from.
    meta = load_session_meta()["sessions"]
    for entry in projects.values():
        for item in entry["sessions"]:
            item.update(meta.get(item["session_id"]) or {})
    # Pinned first, then most recent. Two keys in one sort rather than two
    # passes: `modified` is a float, so negating it reverses only that half.
    result = sorted(projects.values(),
                    key=lambda p: (p["path"].lower() not in pinned, -p["modified"]))
    for entry in result:
        entry["archived"] = entry["path"].lower() in archived
        entry["pinned"] = entry["path"].lower() in pinned
        # Whether «گفتگوی جدید در شاخهٔ جدا» can be offered at all. exists(),
        # not is_dir(): a worktree's own .git is a FILE pointing at the repo.
        entry["git"] = (Path(entry["path"]) / ".git").exists()
        # Absent when there is no override -- the window falls back to the
        # folder's own name, so there is nothing to send.
        if entry["path"].lower() in names:
            entry["name"] = names[entry["path"].lower()]
    return result


CLI_ENVELOPE_RE = re.compile(r"^\s*<[a-z][a-z-]+>")

# The interactive CLI's `!` lines. Measured 2026-09-05 in ~/.claude/projects
# (CLI 2.1.259): the command and its output are TWO CONSECUTIVE bare-string
# `user` records, not one --
#     {"message":{"content":"<bash-input> git status</bash-input>"}}
#     {"message":{"content":"<bash-stdout>…</bash-stdout><bash-stderr></bash-stderr>"}}
# -- whereas the wrapper's own shell rows park all three tags in a SINGLE
# message (`bash_message()`). Both are envelope-shaped, so CLI_ENVELOPE_RE
# dropped them and a session started in the real TUI replayed with no shell
# rows at all. They are real things the person did, so like
# `<task-notification>` they jump the filter rather than pass it, and the pair
# is rejoined into the one-message shape `splitBashBlocks()` already parses:
# its regex is anchored on `<bash-input>`, so a lone stdout record left on its
# own would render as prose with the literal tags showing.
BASH_INPUT_PREFIX = "<bash-input>"
BASH_OUTPUT_PREFIXES = ("<bash-stdout>", "<bash-stderr>")

# CLI stderr lines that are advice to a developer, not a failure, and that the
# person can do nothing about. Measured 2026-11-08 on CLI 2.1.301: every spawn
# that reads an MCP OAuth token stored before the upgrade (no `issuer` field --
# 40 of 41 on the author PC) prints
#     [mcp-sdk] SEP-2352: stored OAuth credential has no 'issuer' stamp ...
# The MCP server still connects. An account switch respawns the CLI, so it
# showed up as a red error card right after every switch.
STDERR_NOTICE_PREFIXES = ("[mcp-sdk] SEP-2352:",)


def is_stderr_notice(line: str) -> bool:
    return line.lstrip().startswith(STDERR_NOTICE_PREFIXES)


def bash_envelope_text(event: dict) -> str | None:
    """The text of a normalised user event that is one of the CLI's bash
    envelopes, or None. Reads the already-normalised `{type, message}` shape,
    so both `read_session()` and `read_agent_events()` can ask the question
    the same way."""
    if event.get("type") != "user":
        return None
    content = event.get("message", {}).get("content")
    if not isinstance(content, list) or len(content) != 1:
        return None
    part = content[0]
    if not isinstance(part, dict) or part.get("type") != "text":
        return None
    text = part.get("text") or ""
    stripped = text.lstrip()
    if stripped.startswith(BASH_INPUT_PREFIX) or stripped.startswith(BASH_OUTPUT_PREFIXES):
        return text
    return None


def _append_transcript_event(events: list[dict], normalized: dict) -> None:
    """Append one normalised event, folding a `<bash-stdout>`/`<bash-stderr>`
    record onto the `<bash-input>` record it belongs to.

    Joined with a newline in the CLI's own tag order, which is exactly what
    `bash_message()` builds for the wrapper's rows -- one shape reaches the
    renderer no matter which side ran the command."""
    text = bash_envelope_text(normalized)
    if text is not None and text.lstrip().startswith(BASH_OUTPUT_PREFIXES) and events:
        previous = bash_envelope_text(events[-1])
        if previous is not None and previous.lstrip().startswith(BASH_INPUT_PREFIX):
            events[-1]["message"]["content"][0]["text"] = previous + "\n" + text
            return
    events.append(normalized)


def user_prompt_text(content) -> str | None:
    """What the person actually typed on a `user` turn, or None.

    Two shapes reach here and only the second was ever handled, which is why
    every session started outside the wrapper had no preview at all:

    * the wrapper's own turns go out as stream-json, so they come back as
      ``[{"type": "text", ...}]``;
    * a session started in the interactive CLI stores the typed prompt as a
      bare **string**.

    That string is frequently not a prompt. The CLI injects its own
    ``<local-command-caveat>``, ``<command-name>`` and ``<system-reminder>``
    envelopes as user turns — it talking to itself. Showing one as a session's
    title, or replaying it as something the person said, is worse than showing
    nothing, so those are dropped and the caller keeps looking.
    """
    if isinstance(content, str):
        text = content.strip()
    else:
        text = ""
        for part in content or []:
            if isinstance(part, dict) and part.get("type") == "text":
                text = (part.get("text") or "").strip()
                break
    if not text or CLI_ENVELOPE_RE.match(text):
        return None
    return text


TIMESTAMP_RE = re.compile(r'"timestamp":"([^"]+)"')


def session_meta(path: Path) -> tuple[str | None, str | None, float | None]:
    """(first user text, session title, last spoken time) in one pass.

    `rename_session` persists a title by APPENDING
    {"type":"custom-title","customTitle":…} to the session's own transcript --
    the only place it lands. The last such line
    wins, so the file has to be read to the end; json.loads runs only on the
    lines that can possibly matter, because a long transcript is thousands of
    lines and the sidebar re-reads every session on each refresh.

    The third value is why the sidebar does not sort on st_mtime. MERELY OPENING
    a session rewrites its transcript: the CLI appends `mode`, `attachment` and
    `file-history-snapshot` lines at spawn, and any SessionStart hook adds an
    isMeta `user` line on top of that. So mtime moves the instant you click --
    the clicked session jumps to the top of the list under the cursor, before a
    single word has been exchanged. Measured on this machine: transcripts whose
    last real message was six hours old carried an mtime from a minute ago.

    A `user`/`assistant` line that is not isMeta is the one thing an open cannot
    fabricate, so its timestamp is what "recent" has to mean. Matched as raw
    text, not parsed: these files run to thousands of lines and every session in
    the sidebar is re-read on each refresh.
    """
    first = title = None
    spoken = None
    try:
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            for line in handle:
                if ('"type":"user"' in line or '"type":"assistant"' in line) \
                        and '"isMeta":true' not in line:
                    stamp = TIMESTAMP_RE.search(line)
                    if stamp:
                        spoken = stamp.group(1)
                if '"custom-title"' in line:
                    try:
                        event = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if event.get("type") == "custom-title":
                        title = (event.get("customTitle") or "").strip() or title
                elif first is None and '"user"' in line:
                    try:
                        event = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if event.get("type") != "user" or event.get("isSidechain"):
                        continue
                    first = user_prompt_text(event.get("message", {}).get("content"))
    except OSError:
        pass
    return first, title, iso_epoch(spoken)


def iso_epoch(stamp: str | None) -> float | None:
    """Transcript timestamps are UTC ISO-8601 with a literal Z, which
    fromisoformat only accepts from 3.11 on -- and the target PC's Python is
    whatever setup.ps1 found there."""
    if not stamp:
        return None
    try:
        return datetime.datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def transcript_path(cwd: Path, session_id: str) -> Path | None:
    """Existing transcript file for `session_id`, or None.

    Single choke point for the traversal guard: a crafted id must not escape
    the project's transcript folder. Every caller that touches a transcript by
    id goes through here.
    """
    folder = transcript_dir(cwd)
    if folder is None:
        return None
    transcript = (folder / f"{session_id}.jsonl").resolve()
    if folder.resolve() not in transcript.parents or not transcript.is_file():
        return None
    return transcript


GOAL_SCAN = 16 * 1024 * 1024


def read_goal(transcript: Path, limit: int = GOAL_SCAN) -> dict | None:
    """The conversation's `/goal`, from the CLI's own record of it, or None.

    The stream has no event for a goal that was reached; the transcript has a
    `goal_status` attachment for every step (measured 2026-12-28, CLI 2.1.358):
      set      {met: false, sentinel: true, condition}
      checked  {met: false, condition, reason}       after every turn
      reached  {met: true,  condition, reason, iterations}
      cleared  {met: true,  sentinel: true, condition}
    Read backwards and only LIMIT deep: a running goal writes one at the end of
    every turn, so the newest is near the end or there is none that matters.
    """
    mark = b'"goal_status"'
    newest: dict | None = None
    checks = 0
    try:
        with transcript.open("rb") as fh:
            end = fh.seek(0, os.SEEK_END)
            floor = max(0, end - limit)
            tail = b""
            while end > floor:
                start = max(floor, end - 512 * 1024)
                fh.seek(start)
                lines = (fh.read(end - start) + tail).split(b"\n")
                end = start
                # The first piece may be half a line: it waits for the rest.
                tail = lines.pop(0) if start > 0 else b""
                for line in reversed(lines):
                    if mark not in line:
                        continue
                    try:
                        event = json.loads(line)
                    except ValueError:
                        continue
                    got = event.get("attachment") if isinstance(event, dict) else None
                    if (event.get("type") != "attachment" or not isinstance(got, dict)
                            or got.get("type") != "goal_status"):
                        continue        # a tool result that merely quotes the word
                    if newest is None:
                        newest = got
                        if got.get("met"):
                            return _goal(got, int(got.get("iterations") or 0))
                    if got.get("sentinel"):
                        return _goal(newest, checks)
                    checks += 1
    except OSError:
        return None
    return _goal(newest, checks) if newest else None


def _goal(got: dict, checks: int) -> dict:
    state = ("cleared" if got.get("sentinel") else "met") if got.get("met") else "active"
    return {"condition": str(got.get("condition") or "")[:8000], "state": state,
            "reason": str(got.get("reason") or "")[:2000], "checks": checks}


def _normalize_transcript_event(event: dict) -> dict | None:
    """One transcript line -> the `{type, message}` shape the renderer wants,
    or None to drop it. Shared by `read_session()` and the per-agent
    transcript view (`read_agent_events()`) — an agent's own `.jsonl` is
    written in the identical record format, so
    the normalisation is the same; only the caller-side `isSidechain` check
    differs, because an agent file is entirely sidechain by definition.

    A message folded into a running turn (sent while one is in flight) is
    written ONLY as an `attachment`/`queued_command` line -- there is no
    `type:"user"` record for it anywhere in the file, so without this it
    silently disappears from replay while the answer to it stays. Every
    other attachment shape (`queue-operation` folds, bare bookkeeping) stays
    dropped; this is the one attachment shape that is a real thing the
    person said.
    """
    if event.get("type") == "attachment":
        attachment = event.get("attachment") or {}
        if (attachment.get("type") == "queued_command"
                and attachment.get("commandMode") == "prompt"
                and not event.get("isMeta") and not event.get("isSynthetic")):
            return {"type": "user", "message": {"content": attachment.get("prompt") or []},
                    **_marks_of(event)}
        return None
    if event.get("type") not in ("user", "assistant"):
        return None
    message = event.get("message", {})
    if event["type"] == "user" and isinstance(message.get("content"), str):
        raw = message["content"]
        if raw.lstrip().startswith((BASH_INPUT_PREFIX,) + BASH_OUTPUT_PREFIXES):
            # A `!` command the person ran in the interactive CLI, and its
            # output. Real activity, not the CLI talking to itself, so it
            # jumps CLI_ENVELOPE_RE the same way task-notification does; the
            # tags stay in the text because splitBashBlocks() is what reads
            # them. _append_transcript_event() rejoins the pair.
            message = {"content": [{"type": "text", "text": raw}]}
        elif raw.lstrip().startswith("<task-notification>"):
            # A real event, not the CLI talking to itself like the envelopes
            # below — must survive replay so the completion card can render.
            # Passed through BEFORE user_prompt_text(): its CLI_ENVELOPE_RE
            # matches "<task-notification>" too (same shape as the noise it
            # exists to drop), so this has to jump the filter, not pass it.
            message = {"content": [{"type": "text", "text": raw}]}
        else:
            # A typed prompt from a session started outside the wrapper.
            # Normalised to the block shape the renderer already handles, so
            # "one renderer, two sources" keeps holding, and filtered so the
            # CLI's own envelopes never replay as the person's words.
            text = user_prompt_text(raw)
            if text is None:
                return None
            message = {"content": [{"type": "text", "text": text}]}
    normalized = {"type": event["type"], "message": message, **_marks_of(event)}
    # An answered AskUserQuestion: the live stream carries {questions, answers}
    # as the event's `tool_use_result` and the transcript writes the same
    # object as `toolUseResult`. Passed on in
    # the live spelling, and only this shape, so a replayed answer draws the
    # Questions row instead of the model-facing English sentence.
    result = event.get("toolUseResult")
    if (event["type"] == "user" and isinstance(result, dict)
            and isinstance(result.get("questions"), list)
            and isinstance(result.get("answers"), dict)):
        normalized["tool_use_result"] = {"questions": result["questions"],
                                         "answers": result["answers"]}
    return normalized


def chain_entry(transcript: Path, entry_uuid: str) -> dict | None:
    """The transcript record with this uuid, or None. A fork from a message
    needs the record itself: its parentUuid is where a fork that
    leaves the message OUT is cut. Matched as raw text first, as session_meta
    does, so a long transcript costs one json.loads."""
    try:
        with transcript.open("r", encoding="utf-8", errors="replace") as handle:
            for line in handle:
                if entry_uuid not in line:
                    continue
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if event.get("uuid") == entry_uuid:
                    return event
    except OSError:
        pass
    return None


def spill_images(entry: dict | None) -> list[str]:
    """A transcript message's image blocks, saved as paste files, so a message
    handed back to the prompt (a fork from before it, /rewind) keeps its
    images. Text alone read as the whole message and was sent again without
    them (2026-10-18)."""
    content = ((entry or {}).get("message") or {}).get("content")
    images: list[str] = []
    for part in content if isinstance(content, list) else []:
        if not isinstance(part, dict) or part.get("type") != "image":
            continue
        src = part.get("source") or {}
        if src.get("type") == "base64":
            saved = save_pasted_file(src.get("media_type", ""), src.get("data", ""))
            if saved:
                images.append(saved)
    return images


def spawn_env() -> dict:
    """The CLI's environment: ours, plus file checkpoints. -p keeps no file
    backups unless CLAUDE_CODE_ENABLE_SDK_FILE_CHECKPOINTING is set (the Agent
    SDK's enableFileCheckpointing); with it, `rewind_files` puts a turn's files
    back, a resume included (measured 2026-12-18, CLI 2.1.340,
    wiki/cli-stream-json-findings.md §5.6). Backups go to
    ~/.claude/file-history/<session>/, the same place the TUI keeps them."""
    env = dict(os.environ)
    env.setdefault("CLAUDE_CODE_ENABLE_SDK_FILE_CHECKPOINTING", "1")
    return env


def undo_files(session: "ClaudeSession", target: str, dry_run: bool) -> dict:
    """Put the files back the way they were before the person's message
    `target` — the CLI's own `rewind_files`, the TUI's «restore code». A dry
    run names the files without touching them; the window shows that list and
    asks before the real one. Every file the CLI tracked since `target` goes
    back, later turns' edits to them included (the dry run's list says which).
    The conversation itself is not cut."""
    deadline = time.monotonic() + REWIND_BUSY_WAIT
    while True:
        try:
            reply = session.control("rewind_files", user_message_id=target,
                                     dry_run=bool(dry_run))
        except RuntimeError:
            return {"ok": False, "reason": "not running"}
        answer = reply.get("response") or {}
        reason = answer.get("reason") or answer.get("error") or reply.get("error")
        if reason == "turn_running" and time.monotonic() < deadline:
            time.sleep(0.5)
            continue
        break
    if reply.get("subtype") == "error" or not answer.get("canRewind"):
        return {"ok": False, "reason": reason or "cannot"}
    files = [f for f in answer.get("filesChanged") or [] if isinstance(f, str)]
    return {"ok": True, "files": files,
            "insertions": answer.get("insertions") or 0,
            "deletions": answer.get("deletions") or 0}


# A turn that has just settled still answers rewind_conversation with
# `turn_running` for a moment (its Stop hooks); measured right after `result`.
REWIND_BUSY_WAIT = 8.0
REWIND_WRITE_WAIT = 5.0


def _rewind_written(transcript: Path, cut: str) -> bool:
    """Has the CLI appended the rewound `last-prompt` marker for `cut` yet?
    The tail only: the marker is the newest thing in the file."""
    try:
        with transcript.open("rb") as handle:
            handle.seek(0, os.SEEK_END)
            handle.seek(max(0, handle.tell() - 256 * 1024))
            tail = handle.read().decode("utf-8", errors="replace")
    except OSError:
        return True   # nothing to wait for
    return any(cut in line and "cutUuid" in line and "last-prompt" in line
               for line in tail.splitlines())


def rewind_session(session: "ClaudeSession", target: str) -> dict:
    """Cut the live conversation back to before the person's message `target`.

    rewind_conversation takes the conversation's LAST message only: any other
    answers `stale_target` (measured 2026-12-09, CLI 2.1.340, wiki
    cli-stream-json-findings.md §5.6). So this walks back from the newest of the
    person's messages to `target`, one call each. A message the CLI does not
    count as one (a task notice drawn as a turn) answers stale_target too and
    is stepped over; on `target` itself that is a failure.

    `steps` > 0 with ok false is a rewind that stopped short: the window still
    has to redraw, because turns did come off the tail."""
    sid, cwd = session.session_id, session.history_cwd
    events = read_session(cwd, sid) if sid and cwd is not None else []
    starts = [e["uuid"] for e in events if _turn_start(e) and isinstance(e.get("uuid"), str)]
    if target not in starts:
        return {"ok": False, "error": "no such message"}
    transcript = transcript_path(cwd, sid)
    entry = chain_entry(transcript, target) if transcript else None
    steps, cut, reason, text = 0, None, None, None
    for message in reversed(starts[starts.index(target):]):
        deadline = time.monotonic() + REWIND_BUSY_WAIT
        while True:
            try:
                reply = session.control("rewind_conversation", target_message_uuid=message)
            except RuntimeError:
                reply = {"subtype": "error", "error": "not running"}
            answer = reply.get("response") or {}
            reason = answer.get("reason") or reply.get("error") or answer.get("error")
            if reason == "turn_running" and time.monotonic() < deadline:
                time.sleep(0.5)
                continue
            break
        if answer.get("rewound"):
            steps, cut, reason = steps + 1, message, None
            text = answer.get("prefillText")
            continue
        if message != target and reason == "stale_target":
            continue
        break
    # The CLI answers before its transcript writer has appended the marker
    # (measured: a history read right after the reply still had every turn), and
    # the window redraws from the transcript as soon as this returns.
    if cut and transcript:
        end = time.monotonic() + REWIND_WRITE_WAIT
        while time.monotonic() < end and not _rewind_written(transcript, cut):
            time.sleep(0.1)
    done = cut == target
    return {"ok": done, "steps": steps, "cut": cut,
            "reason": None if done else (reason or "failed"),
            "text": text if done else None,
            "attachments": spill_images(entry) if done else []}


def _marks_of(event: dict) -> dict:
    """The record's own id and time, for the window's message marks (pins and
    «۹ دقیقهٔ پیش», pcg-8ip). The SAME uuid the live stream carries for the
    message, so a pin made live finds its message again in a replay."""
    return {k: event[k] for k in ("uuid", "timestamp") if isinstance(event.get(k), str)}


def drop_signatures(event: dict) -> dict:
    """Blank what only the API can read: a thinking block's `signature` and a
    redacted one's `data`. The window draws neither, the CLI keeps its own
    copy, and on a real server they were 63 of a transcript's 168 MB -- the bulk
    of what /api/session and the live stream pushed through an SSH tunnel
    (wiki/linux-ssh.md §"Slow links"). In place; returns the event."""
    inner = event.get("event") if event.get("type") == "stream_event" else None
    if isinstance(inner, dict):
        delta = inner.get("delta")
        if isinstance(delta, dict) and "signature" in delta:
            delta["signature"] = ""
        parts = [inner.get("content_block")]
    else:
        message = event.get("message")
        parts = message.get("content") if isinstance(message, dict) else None
    for part in parts if isinstance(parts, list) else ():
        if not isinstance(part, dict):
            continue
        if part.get("type") == "thinking" and "signature" in part:
            part["signature"] = ""
        elif part.get("type") == "redacted_thinking" and "data" in part:
            part["data"] = ""
    return event


# One page of an old conversation (wiki/linux-ssh.md §"Slow links"): the window
# asks for the tail and brings the rest back a page at a time. A page closes at
# whichever comes first, then widens back to the start of its turn so a
# tool_result never lands on a page without the tool_use it answers.
HISTORY_PAGE_EVENTS = 300
HISTORY_PAGE_BYTES = 512 * 1024
# How far a page may widen to reach its turn's start before it is cut mid-turn
# instead: one autonomous turn ran to ~850 transcript lines on a real server.
HISTORY_PAGE_SLACK = 4


def _turn_start(event: dict) -> bool:
    """Something the person said -- the same test as chrome.js isTurnStart()."""
    if event.get("type") != "user":
        return False
    content = (event.get("message") or {}).get("content")
    if isinstance(content, str):
        return True
    kinds = {p.get("type") for p in content if isinstance(p, dict)} if isinstance(content, list) else set()
    return "text" in kinds and "tool_result" not in kinds


def history_page_start(events: list[dict], end: int) -> int:
    """Where the page that ends at `end` begins. A turn start when one is within
    reach; otherwise the nearest assistant event right after a tool_result (every
    call before it is answered), so no card is split; otherwise the budget's own
    edge."""
    end = max(0, min(end, len(events)))
    at, size = end, 0
    while at > 0 and end - at < HISTORY_PAGE_EVENTS and size < HISTORY_PAGE_BYTES:
        at -= 1
        size += len(json.dumps(events[at], ensure_ascii=False))
    turn = at
    while turn > 0 and not _turn_start(events[turn]) and size < HISTORY_PAGE_BYTES * HISTORY_PAGE_SLACK:
        turn -= 1
        size += len(json.dumps(events[turn], ensure_ascii=False))
    if turn == 0 or _turn_start(events[turn]):
        return turn
    for cut in range(at, turn, -1):
        if events[cut].get("type") == "assistant" and events[cut - 1].get("type") == "user":
            return cut
    return at


def _says_something(event: dict) -> bool:
    content = (event.get("message") or {}).get("content")
    return isinstance(content, list) and any(
        isinstance(p, dict) and p.get("type") == "text" and (p.get("text") or "").strip()
        for p in content)


def read_session(cwd: Path, session_id: str, said: int = 0) -> list[dict]:
    """Replayable events for one session.

    Transcript `user`/`assistant` lines carry the same `message` shape as live
    stream events, so the window renders them with the identical code path
    (plan §B-4: one renderer, two sources). Everything else in the file —
    queue-operation, attachment, last-prompt, and sidechain (subagent) turns —
    is bookkeeping and would only add noise.

    `said` > 0 stops reading once that many events have text in them: the
    sidebar's hover preview wants the first few lines, not a 168 MB file.
    """
    transcript = transcript_path(cwd, session_id)
    if transcript is None:
        return []

    events: list[dict] = []
    spoken = 0
    # Where each record would sit in `events`, for a rewind (below). Kept for
    # records that draw nothing too, so a cut at one of those still lands.
    position: dict[str, int] = {}
    with transcript.open("r", encoding="utf-8", errors="replace") as handle:
        for line in handle:
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(event.get("uuid"), str):
                position.setdefault(event["uuid"], len(events))
            if event.get("type") == "last-prompt" and event.get("rewound"):
                # /rewind (rewind_conversation) leaves the rows it removed in
                # the file and appends this marker naming the first one,
                # `cutUuid`; the next message hangs off the row before it
                # (measured 2026-12-09, CLI 2.1.340). A rewind only ever takes
                # the conversation's tail, so in file order the cut is a
                # truncation. Without it a reload drew the removed turns again.
                # (A `said` preview that stops before the marker still shows
                # the removed turns: it reads the head of the file only.)
                at = position.get(event.get("cutUuid") or "")
                if at is not None:
                    del events[at:]
                    spoken = sum(1 for e in events if _says_something(e))
                continue
            if event.get("isMeta"):
                # The CLI's own UI never shows these, and a skill load injects
                # its ENTIRE SKILL.md as ordinary block-shaped content under
                # this flag -- session_meta() already treats isMeta as "not
                # real activity" for sort purposes; this is that same flag,
                # gating replay instead. A task-notification user message
                # carries no isMeta key, so this cannot eat one.
                continue
            if event.get("isSidechain"):
                continue
            normalized = _normalize_transcript_event(event)
            if normalized is not None:
                _append_transcript_event(events, drop_signatures(normalized))
                if said and _says_something(normalized):
                    spoken += 1
                    if spoken >= said:
                        break
    return events


# --- Background agents ---------------------------------------------------
#
# wiki/background-agents.md is the measured contract. Registry state comes
# ONLY from the main transcript file on disk, never from the live stdout
# stream: whether the task-notification actually reaches stream-json stdout
# in `-p` mode is unmeasured (the session the contract was measured against
# ran the interactive TUI), but the CLI demonstrably WRITES both the launch
# ack and every notification to the transcript, live and in replay alike.
# One parser, one source of truth, no leaning on an unverified stream shape.

AGENT_ID_RE = re.compile(r"^[0-9a-f]{6,40}$")
TASK_NOTIFICATION_RE = re.compile(r"<task-notification>(.*?)</task-notification>", re.DOTALL)
ASYNC_AGENT_ID_RE = re.compile(r"agentId:\s*([0-9a-f]{6,40})")
# The summary of an agent that stopped with background work of its own running.
AGENT_WAITING = "is waiting on its own background work"
# A background command's launch ack, when the sibling toolUseResult is absent
# (the live stream): "Command running in background with ID: b70grb4eh. ..."
BG_COMMAND_ID_RE = re.compile(
    r"(?:running in background with ID:|moved to the background \(ID:|Monitor started \(task)\s*([A-Za-z0-9_-]{4,40})")
BG_COMMAND_TOOLS = ("Bash", "PowerShell", "Monitor")
# Where a background command's output goes, from the same ack. Only ever
# STATTED (bg_output_facts), never read or served: its size and last write are
# the one sign of life a shell command has -- it spends no tokens.
BG_OUTPUT_RE = re.compile(r"Output is being written to:\s*(\S[^\r\n]*?\.output)\b")


def subagents_dir(cwd: Path, session_id: str) -> Path | None:
    r"""`<transcript-dir>\<session-id>\subagents\` for one session, or None.

    Routed through `transcript_path()` first, so a session id that fails
    ITS traversal/existence guard can never reach here either.
    """
    transcript = transcript_path(cwd, session_id)
    if transcript is None:
        return None
    folder = transcript.parent / session_id / "subagents"
    return folder if folder.is_dir() else None


def agent_file_path(cwd: Path, session_id: str, agent_id: str, suffix: str) -> Path | None:
    """`agent-<agent_id>.<suffix>` inside one session's subagents folder, or
    None. Same choke-point discipline as `transcript_path()`: the id must
    match the CLI's own hex-id shape AND the resolved path must stay inside
    the folder — every caller that touches an agent file by id goes through
    here.
    """
    if not AGENT_ID_RE.match(agent_id):
        return None
    folder = subagents_dir(cwd, session_id)
    if folder is None:
        return None
    target = (folder / f"agent-{agent_id}.{suffix}").resolve()
    if folder.resolve() not in target.parents or not target.is_file():
        return None
    return target


def _xml_unescape(text: str) -> str:
    """task-notification content escapes &, < and > — undo it before a tag's value reaches a caller."""
    return (text.replace("&lt;", "<").replace("&gt;", ">")
                .replace("&quot;", '"').replace("&apos;", "'")
                .replace("&amp;", "&"))


def _tag(body: str, name: str) -> str | None:
    match = re.search(rf"<{name}>(.*?)</{name}>", body, re.DOTALL)
    return _xml_unescape(match.group(1).strip()) if match else None


def _tool_result_text(content) -> str:
    """Plain text out of a `tool_result`'s own `content`, which is either a
    bare string or the usual `[{"type": "text", ...}]` blocks."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return " ".join(part.get("text", "") for part in content
                        if isinstance(part, dict) and part.get("type") == "text")
    return ""


def _tail_lines(path: Path, offset: int) -> tuple[list[str], int]:
    """Complete lines appended after byte `offset`, and the new offset.

    A trailing partial line (the CLI still mid-write) is left unconsumed —
    parsing it now would silently drop it on a JSON error, and the offset
    would already be past it, losing it for good. So the offset only
    advances past the last full line; the partial one is read whole on the
    next poll.
    """
    with path.open("rb") as handle:
        handle.seek(offset)
        chunk = handle.read()
    if not chunk:
        return [], offset
    cut = chunk.rfind(b"\n")
    if cut == -1:
        return [], offset
    lines = chunk[:cut].decode("utf-8", errors="replace").split("\n")
    return lines, offset + cut + 1


def _msg_content(event: dict):
    """`message.content`, or None. Its SHAPE is what tells the two `user`
    records apart (see `_scan_agent_line`): a bare string is the CLI
    auto-submitting a task-notification, a list is tool_result parts."""
    message = event.get("message")
    return message.get("content") if isinstance(message, dict) else None


def _scan_agent_launch(event: dict, pending: dict) -> None:
    """`assistant` event, `tool_use` named "Agent" -> stash description +
    agentType under the tool_use id, awaiting the launch ack (the join key,
    wiki/background-agents.md)."""
    for part in (_msg_content(event) or []):
        if not (isinstance(part, dict) and part.get("type") == "tool_use"):
            continue
        tool_use_id = part.get("id")
        inp = part.get("input") or {}
        if not tool_use_id:
            continue
        # A background COMMAND (pcg-1p3): until 2026-10-08 it was registered by
        # its task-notification alone, i.e. only once it had FINISHED, so the
        # panel never showed one running. Its ack carries the task id. EVERY
        # shell call is a candidate, not only run_in_background ones: a
        # foreground command that outlives its timeout is moved to the
        # background by the CLI, and the ack is the first word of it.
        if part.get("name") in BG_COMMAND_TOOLS:
            command = str(inp.get("command") or "")
            pending[tool_use_id] = {
                "kind": "command",
                "description": inp.get("description") or command[:80] or None,
            }
            continue
        if part.get("name") != "Agent":
            continue
        # A synchronous agent (run_in_background: false) never acks, so this
        # entry is simply never claimed — harmless, not worth pruning for the
        # lifetime of one project's cache entry.
        pending[tool_use_id] = {
            "description": inp.get("description"),
            "agentType": inp.get("subagent_type"),
        }


def _scan_agent_ack(event: dict, registry: dict, pending: dict) -> None:
    """`user` event carrying the `tool_result` for an `Agent` tool_use ->
    create the registry entry. Two data sources, per wiki/background-agents
    .md: the sibling `toolUseResult` field when present, else the
    `tool_result` TEXT (what actually streams live), parsed as a fallback.

    An entry is created ONLY when the tool_use_id joins a pending `Agent`
    launch. Without that join any tool_result whose TEXT merely quotes
    "Async agent launched" — reading a wiki page or another transcript does
    it — minted a description-less entry that reported "running" for the
    life of the process (3 such entries across this machine's 315 real
    transcripts, all stuck at completed=False).
    """
    tur = event.get("toolUseResult")
    # TaskStop writes no task-notification, so a stopped command (or agent)
    # would read "running" for the life of the process. Its result names the
    # task; nothing else needs to join.
    if (isinstance(tur, dict) and tur.get("task_id")
            and str(tur.get("message") or "").startswith("Successfully stopped task")):
        entry = registry.get(tur["task_id"])
        stamp = iso_epoch(event.get("timestamp"))
        # Compaction copies old records back in: a stop from before the last
        # resume is not about this run.
        stale = (entry is not None and entry.get("reopenedAt") and stamp
                 and stamp < entry["reopenedAt"])
        if entry is not None and not entry.get("completed") and not stale:
            entry["completed"] = True
            entry["stopped"] = True
            entry["finishedAt"] = stamp
    # SendMessage to a finished agent starts it again under the same id, with
    # no new Agent launch: this result is the only record of it.
    if isinstance(tur, dict) and isinstance(tur.get("resumedAgentId"), str):
        entry = registry.get(tur["resumedAgentId"])
        run = next((part.get("tool_use_id") for part in (_msg_content(event) or [])
                    if isinstance(part, dict) and part.get("type") == "tool_result"), None)
        if entry is not None and run and run not in entry.setdefault("runs", []):
            entry["runs"].append(run)
            entry["startedAt"] = iso_epoch(event.get("timestamp")) or entry.get("startedAt")
            _reopen(entry, entry["startedAt"])
    for part in (_msg_content(event) or []):
        if not (isinstance(part, dict) and part.get("type") == "tool_result"):
            continue
        tool_use_id = part.get("tool_use_id")
        launch = pending.pop(tool_use_id, None) if tool_use_id else None
        if launch is None:
            continue
        if launch.get("kind") == "command":
            task_id = tur.get("backgroundTaskId") if isinstance(tur, dict) else None
            if not task_id:
                match = BG_COMMAND_ID_RE.search(_tool_result_text(part.get("content")))
                task_id = match.group(1) if match else None
            if not task_id:
                continue
            entry = registry.setdefault(task_id, {"completed": False, "finishedAt": None,
                                                  "summary": None})
            entry.update({"id": task_id, "kind": "command",
                          "description": launch.get("description"),
                          "agentType": None, "model": None,
                          "startedAt": iso_epoch(event.get("timestamp"))})
            out = BG_OUTPUT_RE.search(_tool_result_text(part.get("content")))
            if out:
                entry["outputFile"] = out.group(1).strip()
            continue
        agent_id = model = description = None
        if isinstance(tur, dict) and tur.get("isAsync") and tur.get("status") == "async_launched":
            agent_id = tur.get("agentId")
            model = tur.get("resolvedModel")
            description = tur.get("description")
        else:
            text = _tool_result_text(part.get("content"))
            if "Async agent launched" not in text:
                continue
            match = ASYNC_AGENT_ID_RE.search(text)
            if not match:
                continue
            agent_id = match.group(1)
        if not agent_id:
            continue
        entry = registry.setdefault(agent_id, {"completed": False, "finishedAt": None, "summary": None})
        if tool_use_id in entry.setdefault("runs", []):
            continue   # compaction copied this ack back in
        entry["runs"].append(tool_use_id)
        entry["id"] = agent_id
        entry["kind"] = "agent"
        entry["description"] = description or launch.get("description")
        entry["agentType"] = launch.get("agentType")
        entry["model"] = model
        entry["startedAt"] = iso_epoch(event.get("timestamp"))


def bg_output_facts(path: str | None) -> dict:
    """Size and last write (epoch ms) of a background command's output file.

    The path comes out of a transcript, so it is held to the one place the CLI
    writes these -- `<temp>/claude/...*.output` -- and only stat()ed."""
    if not path:
        return {}
    try:
        target = Path(path).resolve()
        root = (Path(tempfile.gettempdir()) / "claude").resolve()
        if target.suffix != ".output" or not target.is_relative_to(root):
            return {}
        st = target.stat()
    except (OSError, ValueError):
        return {}
    return {"outputBytes": st.st_size, "outputAt": int(st.st_mtime * 1000)}


def _reopen(entry: dict, stamp: float | None) -> None:
    """Back to "still at work": resumed, or stopped only to wait on its own
    background work. `reopenedAt` tells _enrich_agent_meta() which of the
    meta file's flags are about an earlier stop."""
    entry.update(completed=False, stopped=False, finishedAt=None, reopenedAt=stamp)


def _scan_notification(event: dict, registry: dict) -> None:
    """A `<task-notification>` block, as either a `queue-operation` record
    or the `user` message the CLI auto-submits from it — both carry the same tags, and the same task-id can appear
    twice, so this always overwrites rather than appending.

    A task-id with no matching registry entry is a background COMMAND
    (`Bash` with `run_in_background`): it has no Agent launch/ack to join
    to and no subagents files, so its notification IS the whole record.

    Two notifications are NOT an ending (wiki/background-agents.md): an agent
    "waiting on its own background work" (status `completed` all the same),
    and a Monitor's event, which has no <status> until the "[Monitor expired"
    one.
    """
    content = event.get("content") if event.get("type") == "queue-operation" \
        else _msg_content(event)
    if not isinstance(content, str):
        return
    match = TASK_NOTIFICATION_RE.search(content)
    if not match:
        return
    body = match.group(1)
    task_id = _tag(body, "task-id")
    if not task_id:
        return
    timestamp = iso_epoch(event.get("timestamp"))
    entry = registry.get(task_id)
    if entry is None:
        entry = {
            "id": task_id, "kind": "command", "description": None,
            "agentType": None, "model": None, "startedAt": timestamp,
        }
        registry[task_id] = entry
    else:
        # The `user` record is the DELIVERY of a queue-operation already seen,
        # and can land after the agent was resumed (or be copied back in by a
        # compaction): an earlier run's ending says nothing about this one.
        delivery = event.get("type") == "user"
        if delivery and _tag(body, "tool-use-id") in entry.get("runs", [])[:-1]:
            return
        if _tag(body, "status") is None and "[Monitor expired" not in body:
            return
        if AGENT_WAITING in (_tag(body, "summary") or ""):
            if not delivery:
                _reopen(entry, timestamp)
                entry["summary"] = _tag(body, "summary")
            return
    entry["finishedAt"] = timestamp
    entry["summary"] = _tag(body, "summary")
    entry["completed"] = True


# The cheap pre-filter: a line mentioning none of these three cannot carry any
# of the three markers, and skipping it costs one substring scan instead of a
# json.loads. It is a FILTER, never a route — see _scan_agent_line().
_AGENT_MARKERS = ('"name":"Agent"', '"tool_result"', "task-notification",
                  '"name":"Bash"', '"name":"PowerShell"', '"name":"Monitor"')


def _scan_agent_line(line: str, registry: dict, pending: dict) -> None:
    """Route one transcript line to the scanner its PARSED shape calls for.

    Deciding the route from substring order instead was wrong in both
    directions: a task-notification carries the finished agent's own final
    text, so it can quote `"tool_result"` or `"name":"Agent"` and be handed
    to a scanner that parses it cleanly, matches nothing and drops it — after
    which nothing ever marks that agent completed and the panel reports it
    running forever. json.loads once, then dispatch on `type` plus the SHAPE
    of `message.content`: a bare string is the auto-submitted notification, a
    list is tool_result parts.
    """
    if not any(marker in line for marker in _AGENT_MARKERS):
        return
    try:
        event = json.loads(line)
    except json.JSONDecodeError:
        return
    if not isinstance(event, dict):
        return
    etype = event.get("type")
    if etype == "assistant":
        _scan_agent_launch(event, pending)
    elif etype == "queue-operation":
        _scan_notification(event, registry)
    elif etype == "user":
        content = _msg_content(event)
        if isinstance(content, str):
            _scan_notification(event, registry)
        elif isinstance(content, list):
            _scan_agent_ack(event, registry, pending)


_AGENT_CACHE: dict[str, dict] = {}
_AGENT_CACHE_LOCK = threading.Lock()


def build_agent_registry(transcript: Path) -> dict[str, dict]:
    """Agents and background commands launched from one transcript, keyed by
    id.

    Cached per transcript path: a request re-stats the file and parses only
    the bytes appended since the last call — the CLI only appends, so the
    common case is a handful of new lines, not a multi-thousand-line re-read
    on every poll. A file that got SHORTER than the cached offset (rotated,
    or a stale cache from a deleted+recreated session) forces a full rescan
    rather than reading from a now-bogus offset.

    Returns a shallow copy so a caller iterating the result cannot collide
    with another thread's concurrent scan mutating the live cache —
    ThreadingHTTPServer means two /api/agents polls for the same session can
    race.
    """
    key = str(transcript)
    with _AGENT_CACHE_LOCK:
        try:
            size = transcript.stat().st_size
        except OSError:
            return {}
        cached = _AGENT_CACHE.get(key)
        if cached is None or cached["offset"] > size:
            offset, registry, pending = 0, {}, {}
        else:
            offset, registry, pending = cached["offset"], cached["registry"], cached["pending"]
        lines, new_offset = _tail_lines(transcript, offset)
        for line in lines:
            _scan_agent_line(line, registry, pending)
        _AGENT_CACHE[key] = {"offset": new_offset, "registry": registry, "pending": pending}
        return {agent_id: dict(entry) for agent_id, entry in registry.items()}


def _agent_status(entry: dict, live: bool, spawned_at: float | None) -> str:
    """"completed" once any task-notification was seen, else "running" only
    if this is the wrapper's currently live CLI session AND the entry's ack
    (`startedAt`) is not older than that process's own `spawned_at`.

    `--resume` keeps `session_id` stable across a kill (B-9.8), so `live`
    alone cannot tell a genuinely running agent from one orphaned by a PRIOR
    process: killing the CLI kills every agent it launched too, but writes no
    task-notification, so nothing ever marks that entry completed. Without
    the age check, --resume makes `live` true again and the orphan reports
    "running" forever. An entry with no `startedAt` (unparseable timestamp)
    is given the benefit of the doubt rather than assumed orphaned.
    """
    if entry.get("stopped"):
        return "stopped"
    if entry.get("completed"):
        return "completed"
    if not live:
        return "stopped"
    started = entry.get("startedAt")
    if spawned_at is not None and started is not None and started < spawned_at:
        return "stopped"
    return "running"


def _enrich_agent_meta(folder: Path | None, entry: dict) -> None:
    """Fill agentType/model from `agent-<id>.meta.json` when it exists —
    written once per agent and more precise than the launch/ack (wiki/
    background-agents.md: meta's `model` is the short name, e.g. "opus",
    where the ack's `resolvedModel` is the full id)."""
    agent_id = entry.get("id") or ""
    if folder is None or entry.get("kind") != "agent" or not AGENT_ID_RE.match(agent_id):
        return
    try:
        meta_file = folder / f"agent-{agent_id}.meta.json"
        meta = json.loads(meta_file.read_text(encoding="utf-8"))
        meta_at = meta_file.stat().st_mtime
    except (OSError, json.JSONDecodeError):
        return
    if meta.get("agentType"):
        entry["agentType"] = meta["agentType"]
    if meta.get("model"):
        entry["model"] = meta["model"]
    # A stop from the CLI's own UI (Esc / kill) writes no task-notification and
    # no TaskStop result — only this flag — so without it the agent of a still
    # open session reported "running" forever.
    # A reopened agent's flags may be left from its previous stop: `finished`
    # is already true while it waits on its own background work, and its real
    # ending always writes a notification.
    reopened = entry.get("reopenedAt")
    if (meta.get("stoppedByUser") and not entry.get("completed")
            and (not reopened or meta_at > reopened + 5)):
        entry["completed"] = True
        entry["stopped"] = True
    elif meta.get("finished") and not reopened:
        entry["completed"] = True


def read_agent_events(agent_file: Path, after: int = 0) -> tuple[list[dict], int]:
    """Replayable events from one agent's own transcript, same `{type,
    message}` shape as `read_session()` — the file is the identical record
    format, but every line is `isSidechain:
    true` (the file IS the sidechain), so that flag is not a drop signal
    here the way it is for the main transcript.

    `after` and the returned int are LINE indices into the raw file, not
    event counts (most lines are bookkeeping the caller never sees), so the
    client can pass the returned value back verbatim as the next `after`.

    Same straggler discipline as `_tail_lines()`: text-mode iteration still
    yields a trailing line with no newline yet (the CLI mid-write on it), so
    a line missing its terminator is never counted into `total` -- doing so
    would put the client's cursor past a record that doesn't exist yet, and
    once the CLI finished writing it the line would be skipped forever.
    """
    events: list[dict] = []
    total = 0
    with agent_file.open("r", encoding="utf-8", errors="replace") as handle:
        for total, line in enumerate(handle, start=1):
            if total <= after:
                continue
            if not line.endswith("\n"):
                total -= 1
                break
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            if event.get("isMeta"):
                # Same flag, same reason as read_session()'s isMeta guard --
                # a skill load injects its whole SKILL.md under this flag, and
                # unlike there, _normalize_transcript_event() drops isMeta
                # entirely, so it must be checked on the raw event.
                continue
            normalized = _normalize_transcript_event(event)
            if normalized is not None:
                _append_transcript_event(events, drop_signatures(normalized))
    return events, total


USER_SETTINGS = Path.home() / ".claude" / "settings.json"
# Persian titles and one-line "pick this when" descriptions for the output
# styles, written by the user's dotclaude repo (`claude/output-styles.fa.json`,
# installed by its `node setup.js install`) next to settings.json. Its array
# order is the menu's order. Optional: absent or malformed, the window falls
# back to strings.fa.js styleNames, and only styles the CLI itself advertises
# (initialize.available_output_styles) are ever offered (2026-10-08).
STYLE_LABELS_FILE = (Path(os.environ["CLAUDE_CONFIG_DIR"]) if os.environ.get("CLAUDE_CONFIG_DIR")
                     else Path.home() / ".claude") / "output-styles.fa.json"


def load_style_labels(path: Path = STYLE_LABELS_FILE) -> list[dict]:
    """[{id, title, description}] in menu order, or [] on anything unexpected.

    Only the user's own styles: entries marked `"source": "built-in"` (the
    CLI's default/Proactive/Concise/...) are dropped — the user asked for the
    styles they defined, not Claude's (2026-10-08)."""
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return []
    styles = data.get("styles") if isinstance(data, dict) else None
    out: list[dict] = []
    for s in styles if isinstance(styles, list) else []:
        if (isinstance(s, dict) and s.get("source") != "built-in"
                and isinstance(s.get("id"), str) and s["id"]
                and isinstance(s.get("title"), str) and s["title"]):
            out.append({"id": s["id"], "title": s["title"],
                        "description": s["description"] if isinstance(s.get("description"), str) else ""})
    return out


ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
SGR_RE = re.compile(r"\x1b\[([0-9;]*)m")
NON_SGR_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-ln-z]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")

# xterm-256 index -> #rrggbb. 0-15 is the terminal's own palette (these are the
# Windows Terminal / VS Code values); 16-231 is the 6x6x6 cube, 232-255 the
# greyscale ramp. Both formulas are the standard ones.
BASE16 = ("#3b3b3b", "#cd3131", "#0dbc79", "#e5e510", "#3b8eea", "#bc3fbc",
          "#11a8cd", "#cccccc", "#666666", "#f14c4c", "#23d18b", "#f5f543",
          "#6ab0ff", "#d670d6", "#29b8db", "#ffffff")
CUBE = (0, 95, 135, 175, 215, 255)


def statusline_command() -> str | None:
    """The target machine's own statusLine command, if it configured one.

    Plan §B-7: inherit the user's statusline rather than reinventing it. We run
    their command with the same JSON-on-stdin contract the CLI uses and show
    the output, instead of guessing what they wanted on screen.
    """
    try:
        settings = json.loads(USER_SETTINGS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    entry = settings.get("statusLine")
    if isinstance(entry, dict) and entry.get("type") == "command":
        return entry.get("command") or None
    return None


def xterm_color(n: int) -> str:
    if n < 16:
        return BASE16[n]
    if n < 232:
        n -= 16
        return "#%02x%02x%02x" % (CUBE[n // 36], CUBE[n // 6 % 6], CUBE[n % 6])
    v = 8 + 10 * (n - 232)
    return "#%02x%02x%02x" % (v, v, v)


def apply_sgr(style: dict, params: str) -> dict:
    """Fold one SGR escape into the running style. Unknown codes are ignored."""
    codes = [int(p) for p in params.split(";") if p != ""] or [0]
    style = dict(style)
    i = 0
    while i < len(codes):
        c = codes[i]
        if c == 0:
            style = {}
        elif c in (1, 2, 3):
            style[{1: "bold", 2: "dim", 3: "italic"}[c]] = True
        elif c == 22:
            style.pop("bold", None), style.pop("dim", None)
        elif c == 23:
            style.pop("italic", None)
        elif c == 39:
            style.pop("fg", None)
        elif c == 49:
            style.pop("bg", None)
        elif 30 <= c <= 37:
            style["fg"] = BASE16[c - 30]
        elif 90 <= c <= 97:
            style["fg"] = BASE16[c - 82]
        elif 40 <= c <= 47:
            style["bg"] = BASE16[c - 40]
        elif 100 <= c <= 107:
            style["bg"] = BASE16[c - 92]
        elif c in (38, 48):
            key = "fg" if c == 38 else "bg"
            if codes[i + 1:i + 2] == [5] and len(codes) > i + 2:
                style[key] = xterm_color(codes[i + 2])
                i += 2
            elif codes[i + 1:i + 2] == [2] and len(codes) > i + 4:
                style[key] = "#%02x%02x%02x" % tuple(codes[i + 2:i + 5])
                i += 4
        i += 1
    return style


def ansi_segments(text: str) -> list[dict]:
    """Split terminal output into styled runs: [{text, fg?, bg?, bold?, …}].

    A statusline encodes meaning in colour — which mode is active, whether the
    context bar is near full. The window used to strip ANSI and show grey text,
    which threw that channel away. Parsed here rather than in JS so the client
    only has to build spans, and so nothing ever reaches the DOM as markup.
    """
    text = NON_SGR_RE.sub("", text)
    segments: list[dict] = []
    style: dict = {}
    pos = 0
    for m in SGR_RE.finditer(text):
        run = text[pos:m.start()]
        if run:
            segments.append({"text": run, **style})
        style = apply_sgr(style, m.group(1))
        pos = m.end()
    if text[pos:]:
        segments.append({"text": text[pos:], **style})
    return segments


def run_statusline(command: str, payload: dict) -> list[dict] | None:
    # NOT shell=True: on Windows that is `cmd /c`, which failed with rc=1 and
    # empty stdout on every quoted exe path, and this function swallowed it, so
    # plan §B-7 passthrough was silently dead. See shell_command().
    try:
        done = subprocess.run(
            shell_command(command),
            input=json.dumps(payload, ensure_ascii=False),
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=10, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return ansi_segments((done.stdout or "").strip()) or None


# --- the statusLine payload --------------------------------------------------
#
# A statusLine script is written against what the TUI hands it on stdin, and it
# prints only the fields it finds. We used to send six of them, so the user's
# script printed its folder and its style and nothing else — no model, effort,
# context bar, cache or 5h/7d quota. The shape below is the CLI's own builder
# (`fKn` in the 2.1.284 bundle), filled from what this wrapper already
# measures. A field we cannot know is LEFT OUT, the way the CLI itself omits
# `effort`, `rate_limits` and `prompt_cache` when it has no value — never
# invented, because a script prints whatever it is given.
# wiki/parity-chrome.md §"The statusLine payload".

def model_display_name(model_id: str | None, models: list | None) -> str | None:
    """"Sonnet 5.5" for claude-sonnet-5-5: the first half of the catalogue
    entry's description («Sonnet 5.5 · Efficient for …»), which is where the
    CLI's own display name lives in `initialize.models`. The id otherwise."""
    if not model_id:
        return None
    for entry in models or []:
        if isinstance(entry, dict) and entry.get("resolvedModel") == model_id:
            name = str(entry.get("description") or "").split(" · ")[0].strip()
            if name:
                return name
    return model_id


def resolve_model(alias: str | None, models: list | None) -> str | None:
    """What a settings `model` value (an alias like "opus", or nothing) runs
    as, per the same catalogue. None when the catalogue does not say."""
    want = alias or "default"
    for entry in models or []:
        if isinstance(entry, dict) and want in (entry.get("value"), entry.get("resolvedModel")):
            return entry.get("resolvedModel") or None
    return alias or None


def last_main_usage(transcript: Path | None, tail_bytes: int = 512 * 1024) -> dict | None:
    """The `usage` of the last main-thread assistant message in a transcript.

    The CLI's context figure is exactly this (`PEe`: the newest assistant
    message's usage). A live process gives it to us on the stream; a resumed
    one does not re-emit its history, so a resume reads it back from disk.
    Only the tail is read — the answer is in the last records."""
    if transcript is None:
        return None
    try:
        with open(transcript, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            fh.seek(max(0, size - tail_bytes))
            lines = fh.read().decode("utf-8", errors="replace").splitlines()
    except OSError:
        return None
    for line in reversed(lines):
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if rec.get("type") != "assistant" or rec.get("isSidechain"):
            continue
        usage = (rec.get("message") or {}).get("usage")
        if isinstance(usage, dict):
            return usage
    return None


def _tokens(usage: dict, key: str) -> int:
    value = usage.get(key)
    return value if isinstance(value, int) else 0


def statusline_payload(f: dict) -> dict:
    """The statusLine stdin, in the CLI's shape, from the facts in `f`."""
    cwd = f.get("cwd") or ""
    payload: dict = {
        "session_id": f.get("session_id"),
        "transcript_path": f.get("transcript_path"),
        "cwd": cwd,
        "model": {"id": f.get("model_id"), "display_name": f.get("model_name")},
        "workspace": {"current_dir": cwd, "project_dir": f.get("project_dir") or cwd,
                      "added_dirs": []},
        "version": f.get("version"),
        "output_style": {"name": f.get("output_style") or "default"},
    }
    cost = f.get("cost")
    if isinstance(cost, dict):
        payload["cost"] = {k: cost[k] for k in (
            "total_cost_usd", "total_duration_ms", "total_api_duration_ms",
            "total_lines_added", "total_lines_removed") if k in cost}

    # `XTe`: totals and percentages from the LAST message's usage, against the
    # model's window. No message yet -> zeros and null percentages, as the CLI.
    usage = f.get("usage") if isinstance(f.get("usage"), dict) else None
    window = f.get("window")
    total_in = (_tokens(usage, "input_tokens") + _tokens(usage, "cache_creation_input_tokens")
                + _tokens(usage, "cache_read_input_tokens")) if usage else 0
    used = remaining = None
    if usage and isinstance(window, int) and window > 0:
        used = min(100, max(0, round(total_in / window * 100)))
        remaining = 100 - used
    payload["context_window"] = {
        "total_input_tokens": total_in,
        "total_output_tokens": _tokens(usage, "output_tokens") if usage else 0,
        "context_window_size": window,
        "current_usage": ({k: _tokens(usage, k) for k in (
            "input_tokens", "output_tokens", "cache_creation_input_tokens",
            "cache_read_input_tokens")} if usage else None),
        "used_percentage": used,
        "remaining_percentage": remaining,
    }
    payload["exceeds_200k_tokens"] = total_in > 200_000

    # The CLI's prompt-cache tracker, reduced to what the stream can tell us:
    # hit_ratio is Σ cache reads over Σ all input, per API request (`nn`).
    cache = f.get("cache") or {}
    if cache.get("requests"):
        seen = cache["read"] + cache["write"] + cache["input"]
        payload["prompt_cache"] = {
            "requests": cache["requests"],
            "caching_observed": cache["read"] + cache["write"] > 0,
            "hit_ratio": cache["read"] / seen if seen else None,
            "cache_write_tokens": cache["write"],
        }
    if f.get("effort"):
        payload["effort"] = {"level": f["effort"]}

    # get_usage reports utilization as a percent already; the CLI's own
    # used_percentage is the same number to one decimal (`Vgt`).
    limits: dict = {}
    for key in ("five_hour", "seven_day"):
        window_info = (f.get("rate_limits") or {}).get(key)
        if isinstance(window_info, dict) and isinstance(window_info.get("utilization"), (int, float)):
            limits[key] = {"used_percentage": round(window_info["utilization"] * 10) / 10,
                           "resets_at": window_info.get("resets_at")}
    if limits:
        payload["rate_limits"] = limits
    tree = f.get("worktree")
    if isinstance(tree, dict):
        payload["worktree"] = tree
    return payload


IMAGE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".gif", ".webp"})
IMAGE_MEDIA_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
                     ".gif": "image/gif", ".webp": "image/webp"}
MAX_IMAGE_BYTES = 5 * 1024 * 1024
# The images this process has sent the CLI, by resolved path. The
# window's thumbnail of a live send is `GET /api/image?path=` and that route
# serves these and nothing else: it is not a file server. Added only after the
# CLI took the message, and re-checked when served (the path must still resolve
# to itself and still be an image's size). A replayed turn needs none of it --
# the transcript carries the image itself.
SENT_IMAGES: set[str] = set()
# The CLI's own at-mention read cap, read out of the 2.1.263 bundle:
# `the = 262144`, compared with `<=`. Past it the read hands back `null` and
# says nothing at all — see save_pasted_file's docstring for why that makes
# this constant ours to enforce rather than the CLI's.
MAX_TEXT_BYTES = 256 * 1024
# A dropped or pasted file the at-mention cannot carry (past MAX_TEXT_BYTES, or
# not text at all) is still spilled, up to this, and handed to the model as a
# plain path it opens with its own Read tool -- which has no 256 KiB cap and
# reads PDFs. Sized to fit MAX_BODY_BYTES once base64-encoded. A file picked
# with «+» has a real path and is never spilled, so it has no cap at all.
MAX_SPILL_BYTES = 5 * 1024 * 1024
# What the model reads in front of such a path. Persian, because the colleague
# reads it too: it stays in their own message bubble.
READ_PATH_LABEL = "فایل پیوست:"
PASTE_DIR = Path(tempfile.gettempdir()) / "persian-claude-gui-paste"
# `"` and `#` are not merely awkward in a filename, they are grammar: the CLI's
# mention scanner reads `@"([^"]+)"` and splits a `#L10-20` line range off the
# tail (§5.2), so either character in the stored basename truncates the path the
# CLI resolves. The separators go for the ordinary reason — the client names a
# file, never a place.
UNSAFE_NAME_CHARS = '"#\\/:*?<>|'


def _as_utf8_text(raw: bytes) -> bytes | None:
    """The same bytes as UTF-8, or None if they are not text at all.

    Notepad still writes UTF-16 with a BOM on this platform, and the CLI's
    reader assumes UTF-8, so a BOM-marked UTF-16 file is re-encoded rather than
    refused. Everything else has to decode as UTF-8 (BOM tolerated); a NUL byte
    is the cheap and reliable "this is a zip/exe/pdf" test, and it has to be
    checked AFTER the UTF-16 branch because ASCII in UTF-16 is half NULs.
    """
    encoding = "utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig"
    if encoding == "utf-8-sig" and b"\x00" in raw:
        return None
    try:
        text = raw.decode(encoding)
    except (UnicodeDecodeError, UnicodeError):
        return None
    if "\x00" in text:      # UTF-32, or a binary that happened to carry a BOM
        return None
    return text.encode("utf-8")


def _safe_paste_name(name: str) -> tuple[str, str]:
    """Stem and suffix to store a text paste under: nothing here is trusted.

    The client supplies a display name, so this keeps the part a person would
    recognise («گزارش ماهانه») and drops everything that could steer where the
    file lands or how the CLI decodes it once it is there.
    """
    clean = "".join(c for c in name
                    if c.isprintable() and c not in UNSAFE_NAME_CHARS).strip(" .")
    stem, _, ext = clean.rpartition(".")
    if not stem:                       # no dot, or nothing in front of it
        stem, ext = clean, ""
    suffix = ("." + ext).lower() if ext else ""
    # Text content behind a `.png` or `.pdf` name routes the CLI to the wrong
    # decoder (`HYe = {"pdf"}` is a separate path), and it fails silently there.
    if suffix in IMAGE_SUFFIXES or suffix == ".pdf" or not suffix:
        suffix = ".txt"
    return (stem or "file")[:60], suffix


def _safe_spill_name(name: str) -> tuple[str, str]:
    """Stem and suffix for a non-text spill: the client's name, cleaned as in
    _safe_paste_name, but with its own extension kept (or `.bin`)."""
    clean = "".join(c for c in name
                    if c.isprintable() and c not in UNSAFE_NAME_CHARS).strip(" .")
    stem, _, ext = clean.rpartition(".")
    if not stem:
        stem, ext = clean, ""
    suffix = ("." + ext).lower() if ext and len(ext) <= 10 else ".bin"
    return (stem or "file")[:60], suffix


def _mentionable(path: Path) -> bool:
    """Whether the CLI's own at-mention read can carry this file: text, and
    within its silent 256 KiB cap. Anything else goes to the model as a path."""
    try:
        if path.stat().st_size > MAX_TEXT_BYTES:
            return False
        raw = path.read_bytes()
    except OSError:
        return False
    # UTF-16 decodes in _as_utf8_text, but the CLI's reader assumes UTF-8.
    return raw[:2] not in (b"\xff\xfe", b"\xfe\xff") and _as_utf8_text(raw) is not None


def save_pasted_file(media_type: str, data: str, name: str = "") -> str | None:
    """Spill pasted or dropped bytes to disk and hand back their path.

    Ctrl+V in the CLI attaches an image; in the window the clipboard gives us
    bytes with no path, and every downstream step here (the chip row,
    build_message_blocks, the size cap) is written against paths. Writing one
    temp file reuses all of it instead of growing a second attachment shape.

    A non-image lands here too (A1), because a non-image attachment is already
    an `@path` mention that the CLI resolves in its own attachment pass (§5.2) —
    no tool call, no permission prompt, so nothing about this reaches the broker.
    But **every failure on that side is a silent `return null`**: too big, a
    `permissions.deny` Read rule, an undecodable byte. All three are
    indistinguishable from success by the time the model answers. So a file the
    at-mention cannot carry (past 256 KiB, or not text) is no longer refused
    (2026-12-01): it is spilled anyway and build_message_blocks hands it to the
    model as a plain path for its Read tool. The only refusal left is past
    MAX_SPILL_BYTES. `media_type` is ignored for non-images — Windows reports
    `""` for a dropped `.log`.
    """
    try:
        raw = base64.b64decode(data, validate=True)
    except (ValueError, TypeError):
        return None
    if not raw:
        return None

    suffix = next((s for s, m in IMAGE_MEDIA_TYPES.items() if m == media_type), None)
    if suffix is not None:
        if len(raw) > MAX_IMAGE_BYTES:
            return None
        stem = f"paste-{uuid.uuid4().hex[:12]}"
    else:
        if len(raw) > MAX_SPILL_BYTES:
            return None
        text = _as_utf8_text(raw)
        if text is not None:
            raw = text
            safe_stem, suffix = _safe_paste_name(name)
        else:
            # Not text: kept byte for byte under its own extension, because the
            # Read tool picks its decoder (PDF, notebook, image) by the suffix.
            # build_message_blocks hands it over as a path, never an `@`.
            safe_stem, suffix = _safe_spill_name(name)
        stem = f"paste-{uuid.uuid4().hex[:8]}-{safe_stem}"

    PASTE_DIR.mkdir(parents=True, exist_ok=True)
    target = PASTE_DIR / f"{stem}{suffix}"
    target.write_bytes(raw)
    return str(target)


def build_message_blocks(text: str, attachments: list[str],
                         images_out: list[str] | None = None) -> list[dict]:
    """Turn composer text plus attachments into stream-json content blocks.

    Images become base64 `image` blocks (verified accepted, B-9.5). Everything
    else becomes an `@path` mention appended to the text, which is what the CLI
    natively understands — the wrapper does not read the file itself.

    The mention is QUOTED. The CLI's unquoted form is `@([^\\s]+)\\b`, so an
    `@C:\\Users\\ali reza\\note.txt` attaches `C:\\Users\\ali` and nothing tells
    anyone — and both a temp paste (`%TEMP%` is under the profile) and any file
    the paperclip picks can carry a space. `@"([^"]+)"` is the CLI's own quoted
    alternative and it is scanned first (§5.2).

    A file the at-mention would drop in silence — past its 256 KiB cap, not
    UTF-8 text, or an image past MAX_IMAGE_BYTES — goes as a labelled plain
    path instead (READ_PATH_LABEL), and the model opens it with Read. That read
    is an ordinary tool call, so it goes through the permission broker.
    """
    blocks: list[dict] = []
    mentions: list[str] = []

    for raw in attachments:
        path = Path(raw)
        if not path.is_file():
            continue
        suffix = path.suffix.lower()
        if suffix in IMAGE_SUFFIXES and path.stat().st_size <= MAX_IMAGE_BYTES:
            if images_out is not None:
                images_out.append(str(path.resolve()))
            blocks.append({
                "type": "image",
                "source": {
                    "type": "base64",
                    "media_type": IMAGE_MEDIA_TYPES[suffix],
                    "data": base64.b64encode(path.read_bytes()).decode("ascii"),
                },
            })
        elif _mentionable(path):
            mentions.append(f'@"{path}"')
        else:
            mentions.append(f'{READ_PATH_LABEL} "{path}"')

    combined = " ".join([text, *mentions]).strip()
    if combined:
        blocks.append({"type": "text", "text": combined})
    return blocks


# --- the prompt box's four routes (V2-PLAN §2, built in v2.3) ---------------
#
# History, file completion, `!` bash mode and the external editor. Each one is
# something the TUI does locally and the stream-json pipe does not carry, and
# each one was measured before it was written (wiki/cli-stream-json-findings.md
# §5.1, §5.2, §5.8, §5.11).

# The TUI's own prompt history, shared in both directions: the terminal appends
# to this file and so do we, so pressing Up in either one walks the same list.
HISTORY_FILE = Path.home() / ".claude" / "history.jsonl"
# The CLI runs a retention prune that REWRITES this file under a
# directory-shaped lock (proper-lockfile: `<path>.lock` is a directory, and its
# mtime is the heartbeat). A blind append during that rewrite is a lost line,
# so every write here takes the same lock -- measured §5.8, non-negotiable.
HISTORY_LOCK_STALE = 15.0    # a lock older than this belonged to a dead process
HISTORY_LOCK_WAIT = 2.0      # how long a prune may hold us up before we give up
# NOT `HISTORY_MAX`: that name is the Hub's replay bound above, and a second
# assignment at module level silently cut every tab's replay from 5000 events
# to 300 (2026-09-05 → 2026-11-23).
PROMPT_HISTORY_MAX = 300     # prompts handed to one window; the file has ~9k


def _take_history_lock(lock: Path) -> bool:
    """mkdir IS the lock: it is atomic on every filesystem Windows offers, and
    it is the shape proper-lockfile already uses, so the CLI and this server
    contend for the same object rather than for two unrelated ones."""
    deadline = time.monotonic() + HISTORY_LOCK_WAIT
    while True:
        try:
            lock.mkdir()
            return True
        except FileExistsError:
            try:
                stale = time.time() - lock.stat().st_mtime > HISTORY_LOCK_STALE
            except OSError:
                stale = False
            if stale:
                # The holder died mid-prune. Steal it: the alternative is a
                # window that can never write history again until a reboot.
                try:
                    lock.rmdir()
                except OSError:
                    pass
                continue
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.05)
        except OSError:
            return False


def read_history(cwd: Path, limit: int = PROMPT_HISTORY_MAX) -> list[str]:
    """This project's prompts, oldest first -- Up walks backwards from the end.

    Consecutive repeats are folded, because a prompt re-sent twice is one entry
    to walk past, not two. A malformed line is skipped rather than fatal: this
    file is written by another program and is being pruned underneath us.
    """
    if not HISTORY_FILE.is_file():
        return []
    want = str(cwd).rstrip("\\/").lower()
    out: list[str] = []
    try:
        with HISTORY_FILE.open("r", encoding="utf-8", errors="replace") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(entry, dict):
                    continue
                if str(entry.get("project") or "").rstrip("\\/").lower() != want:
                    continue
                text = entry.get("display")
                if not isinstance(text, str) or not text.strip():
                    continue
                if out and out[-1] == text:
                    continue
                out.append(text)
    except OSError:
        return []
    return out[-limit:]


def append_history(cwd: Path, text: str, session_id: str | None) -> bool:
    """One line in the TUI's exact shape, so the terminal can read it back.

    Best effort by design: a prompt is SENT whether or not its history line
    lands, and losing the send because a prune held the lock would be the worse
    failure by far.
    """
    if not text.strip():
        return False
    folder = HISTORY_FILE.parent
    if not folder.is_dir():
        return False
    lock = HISTORY_FILE.with_name(HISTORY_FILE.name + ".lock")
    if not _take_history_lock(lock):
        return False
    try:
        entry = {
            "display": text,
            "pastedContents": {},
            "timestamp": int(time.time() * 1000),
            "project": str(cwd),
            "sessionId": session_id or "",
        }
        with HISTORY_FILE.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
        return True
    except OSError:
        return False
    finally:
        try:
            lock.rmdir()
        except OSError:
            pass


# `@` completion. The CLI's own fuzzy index is a control subtype (§5.11), so
# the menu inherits the ranking the terminal shows instead of inventing a
# second opinion about what a file is called. os.walk is the fallback for the
# window where that index is still cold -- measured: the first query after a
# spawn always answers zero.
FILE_SUGGEST_MAX = 20
FILE_SUGGEST_TIMEOUT = 5.0
WALK_SKIP = frozenset({".git", "node_modules", "__pycache__", ".venv", "venv",
                       ".mypy_cache", ".pytest_cache", "dist", "build",
                       ".next", ".idea", ".vscode"})
WALK_MAX_ENTRIES = 20000


def walk_files(cwd: Path, query: str, limit: int = FILE_SUGGEST_MAX) -> list[str]:
    """Filename-substring match over the project, cwd-relative, cheapest first.

    Deliberately the same matching rule the CLI's index uses (§5.11: it matches
    filename substrings, not paths), so a cold index and a warm one do not
    disagree about what the query means.
    """
    needle = query.lower()
    seen = 0
    hits: list[str] = []
    for root, dirs, names in os.walk(cwd):
        dirs[:] = [d for d in dirs if d not in WALK_SKIP and not d.startswith(".")]
        for name in names:
            seen += 1
            if seen > WALK_MAX_ENTRIES:
                return hits
            if needle in name.lower():
                try:
                    hits.append(str(Path(root, name).relative_to(cwd)))
                except ValueError:
                    continue
                if len(hits) >= limit:
                    return hits
    return hits


def suggest_files(session: "ClaudeSession", query: str) -> tuple[list[str], str]:
    """(paths, source). Absolute paths are dropped, and that is a decision:
    the index also returns `~/.claude/skills` and `~/.claude/agents` entries
    (§5.11), which are not files in this project and cannot be `@`-mentioned as
    a relative path."""
    paths: list[str] = []
    try:
        answer = session.control("file_suggestions", timeout=FILE_SUGGEST_TIMEOUT,
                                 query=query)
    except (RuntimeError, TypeError):
        answer = {}
    for item in ((answer.get("response") or {}).get("suggestions") or []):
        path = item.get("path") if isinstance(item, dict) else item
        if not isinstance(path, str) or not path.strip():
            continue
        if os.path.isabs(path):
            continue
        paths.append(path)
        if len(paths) >= FILE_SUGGEST_MAX:
            break
    if paths:
        return paths, "cli"
    return walk_files(session.cwd, query), "walk"


# `!` bash mode. Measured (§5.1): the CLI will NOT run a `!` line -- the model
# just reads it as text -- and the TUI's own bash output DOES enter the
# conversation, tagged. So the wrapper runs the command and hands the tagged
# text to the next message, which is where the TUI puts it too.
SHELL_TIMEOUT = 60.0
SHELL_MAX_OUTPUT = 20000


def _clip(text: str) -> str:
    text = text.replace("\r\n", "\n").rstrip()
    if len(text) <= SHELL_MAX_OUTPUT:
        return text
    return text[:SHELL_MAX_OUTPUT] + f"\n… [{len(text) - SHELL_MAX_OUTPUT} more characters]"


def run_shell(command: str, cwd: Path) -> dict:
    """The user's own shell, in the session's folder: cmd on Windows, $SHELL
    elsewhere (shell_command)."""
    try:
        done = subprocess.run(
            shell_command(command, os.environ.get("SHELL")), cwd=str(cwd),
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=SHELL_TIMEOUT,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired:
        return {"code": None, "stdout": "",
                "stderr": f"timed out after {int(SHELL_TIMEOUT)}s"}
    except OSError as exc:
        return {"code": None, "stdout": "", "stderr": str(exc)}
    return {"code": done.returncode, "stdout": _clip(done.stdout or ""),
            "stderr": _clip(done.stderr or "")}


# The Changes panel. Read-only git, in the
# SESSION's folder (history_cwd: the worktree when it has one) -- the path to
# look at never comes from the request, the same key-not-path rule as
# open_known_file. `core.quotepath=off` is what keeps a Persian filename from
# arriving as octal escapes, and -z is what keeps a name with a space whole.
CHANGES_TIMEOUT = 10.0
CHANGES_MAX_FILES = 500
CHANGES_MAX_DIFF = 200 * 1024


def _git(git: str, cwd: Path, *args: str) -> subprocess.CompletedProcess | None:
    try:
        return subprocess.run(
            [git, "-c", "core.quotepath=off", *args], cwd=str(cwd),
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=CHANGES_TIMEOUT,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (subprocess.TimeoutExpired, OSError):
        return None


def _status_letter(xy: str) -> str:
    if xy == "??":
        return "?"
    for letter in ("R", "C", "D", "A", "U"):
        if letter in xy:
            return letter
    return "M"


def _text_lines(path: Path) -> list[str] | None:
    """An untracked file's lines, or None when it is not something a diff can
    show (too big, binary, unreadable)."""
    try:
        data = path.read_bytes()
    except OSError:
        return None
    if len(data) > MAX_TEXT_BYTES or b"\0" in data:
        return None
    return data.decode("utf-8", errors="replace").splitlines()


# --- Outputs (wiki/codex-blend-redesign.md phase 4) --------------------------
# The side panel's «خروجی‌ها»: the files THIS conversation's own edit tools
# wrote, previewed beside the transcript (Claude Desktop's Outputs card,
# Codex's preview pane). The list is read out of the conversation's own
# transcript, so a resumed conversation has its outputs too, and a write counts
# only once its tool_result came back without an error -- a denied Write to
# some path must not turn that path into something this window will show.
# GET /api/output serves a file only if it is on that list: like /api/image,
# this is not a file server.
OUTPUT_TOOLS = frozenset({"Write", "Edit", "MultiEdit", "NotebookEdit"})
MAX_OUTPUT_BYTES = 5 * 1024 * 1024
OUTPUT_IMAGE = {**IMAGE_MEDIA_TYPES, ".svg": "image/svg+xml", ".bmp": "image/bmp"}
OUTPUT_TEXT = frozenset({
    ".txt", ".md", ".markdown", ".json", ".csv", ".tsv", ".log", ".py", ".js", ".mjs",
    ".ts", ".tsx", ".jsx", ".html", ".htm", ".css", ".xml", ".yaml", ".yml", ".toml",
    ".ini", ".cfg", ".ps1", ".bat", ".cmd", ".sh", ".sql", ".java", ".c", ".h", ".cpp",
    ".cs", ".go", ".rs", ".rb", ".php", ".kt", ".swift", ".vue", ".svelte", ".ipynb",
})


# A picture or file the model made is served inert: an SVG's script, or a page
# opened by hand, must not run on this origin.
INERT_HEADERS = (("X-Content-Type-Options", "nosniff"),
                 ("Content-Security-Policy", "sandbox; default-src 'none'; "
                  "img-src 'self' data:; style-src 'unsafe-inline'"))


def output_kind(path: Path) -> str:
    """How the panel previews it: image, pdf, text, or none."""
    suffix = path.suffix.lower()
    if suffix in OUTPUT_IMAGE:
        return "image"
    if suffix == ".pdf":
        return "pdf"
    if suffix in OUTPUT_TEXT:
        return "text"
    return "none"


def written_files(cwd: Path, session_id: str | None) -> list[dict]:
    """The files a conversation's own edit tools wrote, newest first.

    `cwd` is where the conversation runs (its worktree when it has one): the
    transcript lives under it and a relative `file_path` resolves against it.
    """
    if not session_id:
        return []
    transcript = transcript_path(cwd, session_id)
    if transcript is None:
        return []
    asked: dict[str, str] = {}          # tool_use id -> resolved path
    done: dict[str, None] = {}          # resolved path, in the order last written
    try:
        with transcript.open(encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if '"tool_use"' not in line and '"tool_result"' not in line:
                    continue
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                content = (event.get("message") or {}).get("content")
                if not isinstance(content, list):
                    continue
                for part in content:
                    if not isinstance(part, dict):
                        continue
                    if part.get("type") == "tool_use" and part.get("name") in OUTPUT_TOOLS:
                        args = part.get("input") or {}
                        raw = args.get("file_path") or args.get("notebook_path")
                        if isinstance(raw, str) and raw.strip():
                            target = Path(raw)
                            if not target.is_absolute():
                                target = cwd / target
                            try:
                                asked[str(part.get("id"))] = str(target.resolve())
                            except OSError:
                                continue
                    elif part.get("type") == "tool_result" and not part.get("is_error"):
                        key = asked.pop(str(part.get("tool_use_id")), None)
                        if key:
                            done.pop(key, None)
                            done[key] = None
    except OSError:
        return []
    rows = []
    for key in reversed(done):
        path = Path(key)
        exists = path.is_file()
        rows.append({"path": key, "name": path.name, "dir": str(path.parent),
                     "exists": exists, "size": path.stat().st_size if exists else 0,
                     "kind": output_kind(path)})
    return rows


def list_changes(cwd: Path) -> dict:
    git = shutil.which("git")
    if not git:
        return {"state": "no-git"}
    inside = _git(git, cwd, "rev-parse", "--is-inside-work-tree", "--show-toplevel")
    lines = (inside.stdout.split("\n") if inside and inside.returncode == 0 else [])
    if not lines or lines[0].strip() != "true":
        return {"state": "no-repo"}
    root = lines[1].strip() if len(lines) > 1 else str(cwd)
    status = _git(git, cwd, "status", "--porcelain=v1", "-z", "--untracked-files=all")
    if status is None or status.returncode != 0:
        return {"state": "no-repo"}
    files: list[dict] = []
    parts = status.stdout.split("\0")
    i = 0
    while i < len(parts) and len(files) < CHANGES_MAX_FILES:
        entry = parts[i]
        i += 1
        if len(entry) < 4:
            continue
        xy, name = entry[:2], entry[3:]
        letter = _status_letter(xy)
        if letter in ("R", "C"):
            i += 1                      # -z puts the ORIGINAL name next
        files.append({"path": name, "status": letter, "add": 0, "del": 0})
    by_path = {f["path"]: f for f in files}
    # Counts against HEAD, so a staged change counts too; a repository with no
    # commit yet has no HEAD, and the plain form counts the worktree instead.
    numstat = _git(git, cwd, "diff", "--numstat", "-z", "HEAD")
    if numstat is None or numstat.returncode != 0:
        numstat = _git(git, cwd, "diff", "--numstat", "-z")
    fields = (numstat.stdout.split("\0") if numstat and numstat.returncode == 0 else [])
    j = 0
    while j < len(fields):
        head = fields[j].split("\t")
        j += 1
        if len(head) < 3:
            continue
        name = head[2]
        if not name and j + 1 < len(fields):   # a rename: old, then new
            name = fields[j + 1]
            j += 2
        hit = by_path.get(name)
        if hit is not None and head[0].isdigit() and head[1].isdigit():
            hit["add"], hit["del"] = int(head[0]), int(head[1])
    root_path = Path(root)
    for f in files:
        if f["status"] == "?":
            text = _text_lines(root_path / f["path"])
            f["add"] = len(text) if text is not None else 0
    return {"state": "ok", "root": root, "files": files,
            "branch": _git_branch(git, cwd),
            "truncated": len(files) >= CHANGES_MAX_FILES}


def _git_branch(git: str, cwd: Path) -> str:
    """The checked-out branch, or the short commit when HEAD is detached, or ""
    when neither answers (the Activity panel then leaves the row out). The
    symbolic ref also names the branch of a repository with no commit yet,
    where `rev-parse` has nothing to point at."""
    ref = _git(git, cwd, "symbolic-ref", "--short", "-q", "HEAD")
    if ref is not None and ref.returncode == 0 and ref.stdout.strip():
        return ref.stdout.strip()
    sha = _git(git, cwd, "rev-parse", "--short", "HEAD")
    if sha is not None and sha.returncode == 0:
        return sha.stdout.strip()
    return ""


def file_changes(cwd: Path, name: str) -> tuple[int, dict]:
    """One file's diff. `name` must be a path the listing above returned --
    it is validated against that list and never used on its own."""
    listing = list_changes(cwd)
    if listing["state"] != "ok":
        return 200, listing
    entry = next((f for f in listing["files"] if f["path"] == name), None)
    if entry is None:
        return 400, {"state": "unknown-file"}
    root = Path(listing["root"])
    if entry["status"] == "?":
        lines = _text_lines(root / name)
        if lines is None:
            return 200, {"state": "too-large", "lines": 0}
        diff = (f"--- /dev/null\n+++ b/{name}\n@@ -0,0 +1,{len(lines)} @@\n"
                + "".join("+" + line + "\n" for line in lines))
    else:
        git = shutil.which("git") or "git"
        done = _git(git, root, "diff", "--no-color", "--no-ext-diff", "HEAD", "--", name)
        if done is None or done.returncode != 0:
            done = _git(git, root, "diff", "--no-color", "--no-ext-diff", "--", name)
        diff = done.stdout if done is not None else ""
    if len(diff.encode("utf-8")) > CHANGES_MAX_DIFF:
        return 200, {"state": "too-large", "lines": diff.count("\n")}
    return 200, {"state": "ok", "path": name, "status": entry["status"], "diff": diff}


def image_version(cwd: Path, name: str, which: str) -> tuple[bytes, str] | None:
    """A changed image as the last commit has it ("before") or as it is on
    disk now ("after"), for the Changes panel's slider. NAME must be one the
    listing returned, like file_changes."""
    media = OUTPUT_IMAGE.get(Path(name).suffix.lower())
    listing = list_changes(cwd) if media else {"state": "none"}
    if listing["state"] != "ok":
        return None
    entry = next((f for f in listing["files"] if f["path"] == name), None)
    if entry is None:
        return None
    root = Path(listing["root"])
    if which == "after":
        path = root / name
        try:
            if (root.resolve() not in path.resolve().parents
                    or path.stat().st_size > MAX_OUTPUT_BYTES):
                return None              # a link must not lead out of the listing
            return path.read_bytes(), media
        except OSError:
            return None
    git = shutil.which("git")
    if not git:
        return None
    # Bytes, so not _git(): that one decodes. cat-file honours no filters,
    # which is what a picture wants.
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        size = subprocess.run([git, "cat-file", "-s", f"HEAD:{name}"], cwd=str(root),
                              capture_output=True, timeout=CHANGES_TIMEOUT, creationflags=flags)
        if size.returncode != 0 or int(size.stdout) > MAX_OUTPUT_BYTES:
            return None
        done = subprocess.run([git, "cat-file", "blob", f"HEAD:{name}"], cwd=str(root),
                              capture_output=True, timeout=CHANGES_TIMEOUT, creationflags=flags)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None
    return (done.stdout, media) if done.returncode == 0 else None


def bash_message(command: str, result: dict) -> str:
    """The TUI's own tagging, in the TUI's own order -- the transcript reader
    matches `<bash-input>` at the START of the message (§5.1)."""
    parts = [f"<bash-input>{command}</bash-input>"]
    if result.get("stdout"):
        parts.append(f"<bash-stdout>{result['stdout']}</bash-stdout>")
    if result.get("stderr"):
        parts.append(f"<bash-stderr>{result['stderr']}</bash-stderr>")
    return "\n".join(parts)


# Ctrl+G, the external editor. The TUI hands the draft to $EDITOR; a window
# hands it to whatever Windows opens a .md with, which is the same promise
# made with the tool the user already chose.
EDITOR_DIR = Path(tempfile.gettempdir()) / "persian-claude-gui-draft"
EDITOR_WAIT = 300.0
EDITOR_SETTLE = 1.0


def edit_externally(text: str) -> tuple[str, bool]:
    """Spill the draft, open it, and wait for the file to stop changing.

    Returns (text, changed). There is no way to learn that an editor was CLOSED
    -- `startfile` hands the path to the shell and returns -- so the signal is
    the file itself: the first save wins, and a settle window catches an editor
    that writes in two passes.
    """
    EDITOR_DIR.mkdir(parents=True, exist_ok=True)
    draft = EDITOR_DIR / f"draft-{uuid.uuid4().hex[:8]}.md"
    draft.write_text(text, encoding="utf-8")
    before = draft.stat().st_mtime_ns
    try:
        desktop_open(draft)
    except OSError:
        draft.unlink(missing_ok=True)
        return text, False
    deadline = time.monotonic() + EDITOR_WAIT
    changed = False
    while time.monotonic() < deadline:
        time.sleep(0.4)
        try:
            now = draft.stat().st_mtime_ns
        except OSError:
            break
        if now != before:
            changed = True
            before = now
            # Let a two-pass save finish before reading it.
            time.sleep(EDITOR_SETTLE)
            try:
                if draft.stat().st_mtime_ns != before:
                    before = draft.stat().st_mtime_ns
                    continue
            except OSError:
                break
            break
    if not changed:
        draft.unlink(missing_ok=True)
        return text, False
    try:
        edited = draft.read_text(encoding="utf-8")
    except OSError:
        edited = text
        changed = False
    draft.unlink(missing_ok=True)
    return edited, changed


# --- the shell's window-local commands ------------------------

# `/config`, `/permissions`, `/hooks`, `/memory`, `/keybindings`. The TUI opens
# an editor for every one of these; so does the window, through the file
# association the user already chose.
#
# A FIXED MAP, never a path off the request. This route hands a string to the
# Windows shell, so the only defence that holds is that the page cannot name
# the string: `/api/project/reveal` guards itself by requiring an existing
# FOLDER, and a file has no equivalent check -- `os.startfile` on an arbitrary
# path runs whatever is associated with it.
def known_files(cwd: Path | None) -> dict[str, Path]:
    home = Path.home() / ".claude"
    files = {
        # One file answers four commands: permissions, hooks and the rest all
        # live in settings.json. Naming them separately in the window and
        # opening one file is what the CLI does too.
        "settings": home / "settings.json",
        "keybindings": home / "keybindings.json",
        "memory": home / "CLAUDE.md",
    }
    if cwd is not None:
        files["project-memory"] = cwd / "CLAUDE.md"
    return files


# What an absent file is created with. A command whose whole purpose is "open
# this so you can write it" must not fail on the machine where it has never
# been written -- `~/.claude/keybindings.json` does not exist on a stock
# install, and that is exactly the user who wants to make one.
FILE_SEEDS = {".json": "{}\n", ".md": ""}


def open_known_file(what: str, cwd: Path | None) -> tuple[str | None, str | None]:
    """Open one of the files above. Returns (path, error).

    With no desktop here (`--serve`) the file is still made and its path still
    returned: the window names it, for the person's own `ssh` and editor."""
    target = known_files(cwd).get(what)
    if target is None:
        return None, "unknown file"
    try:
        if not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(FILE_SEEDS.get(target.suffix.lower(), ""),
                              encoding="utf-8")
        if has_desktop():
            desktop_open(target)
    except OSError as exc:
        return None, str(exc)
    return str(target), None


def export_transcript(text: str) -> tuple[str | None, str | None]:
    """`/export`: spill the conversation to a file and open it.

    Shares EDITOR_DIR with Ctrl+G but NOT its wait: nothing is coming back from
    this one, so the file is left on disk for the person reading it rather than
    polled and unlinked.
    """
    try:
        EDITOR_DIR.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        target = EDITOR_DIR / f"export-{stamp}-{uuid.uuid4().hex[:6]}.md"
        target.write_text(text, encoding="utf-8")
        if has_desktop():
            desktop_open(target)
    except OSError as exc:
        return None, str(exc)
    return str(target), None


# The turn-end signal (render.js flashTaskbar). A page cannot flash its own
# taskbar button and Edge app mode never grants a Notification (measured on the
# target PC, wiki/grid.md M2), so the server does it: FlashWindowEx through
# stdlib ctypes. The window is found by the title the page itself sent,
# compared with the BiDi marks stripped (Chromium may wrap an RTL title in
# them) and as a substring (Edge may append its own name). The foreground
# window is skipped -- it is being looked at -- and FLASHW_TIMERNOFG stops the
# flash by itself once the window comes to the front.
FLASHW_TRAY, FLASHW_TIMERNOFG = 0x2, 0xC
BIDI_MARKS = dict.fromkeys(map(ord, "\u200e\u200f\u202a\u202b\u202c\u202d\u202e"
                                    "\u2066\u2067\u2068\u2069"))


def flash_window(title: str) -> int:
    """Flash the taskbar button of every window showing `title`. Returns how many."""
    title = title.translate(BIDI_MARKS).strip()
    if sys.platform != "win32" or not title:
        return 0
    try:
        import ctypes
        from ctypes import wintypes

        class FLASHWINFO(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.UINT), ("hwnd", wintypes.HWND),
                        ("dwFlags", wintypes.DWORD), ("uCount", wintypes.UINT),
                        ("dwTimeout", wintypes.DWORD)]

        user32 = ctypes.WinDLL("user32")
        user32.GetForegroundWindow.restype = wintypes.HWND
        foreground = user32.GetForegroundWindow()
        found: list[int] = []

        def visit(hwnd, _lparam):
            # A minimised window is not being looked at, even while Windows
            # still reports it foreground (suspected cause of the one probe run
            # in five that flashed nothing, 2026-10-04 -- unconfirmed).
            if ((hwnd == foreground and not user32.IsIconic(hwnd))
                    or not user32.IsWindowVisible(hwnd)):
                return True
            cls = ctypes.create_unicode_buffer(64)
            user32.GetClassNameW(hwnd, cls, 64)
            if cls.value != "Chrome_WidgetWin_1":
                return True
            size = user32.GetWindowTextLengthW(hwnd)
            if size > 0:
                text = ctypes.create_unicode_buffer(size + 1)
                user32.GetWindowTextW(hwnd, text, size + 1)
                if title in text.value.translate(BIDI_MARKS):
                    found.append(hwnd)
            return True

        callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)(visit)
        user32.EnumWindows(callback, 0)
        for hwnd in found:
            info = FLASHWINFO(ctypes.sizeof(FLASHWINFO), hwnd,
                              FLASHW_TRAY | FLASHW_TIMERNOFG, 0, 0)
            user32.FlashWindowEx(ctypes.byref(info))
        return len(found)
    except (OSError, AttributeError, ValueError):
        # A nicety: a failed flash must never fail the request it rides on.
        return 0


def pick_files(interpreter: Path) -> list[str]:
    """Native file dialog, in a child process (same reasoning as pick_folder)."""
    code = (
        "import tkinter, tkinter.filedialog as fd;"
        "r = tkinter.Tk(); r.withdraw(); r.attributes('-topmost', True);"
        "print('\\n'.join(fd.askopenfilenames() or ()))"
    )
    try:
        done = subprocess.run(
            [str(interpreter), "-c", code],
            capture_output=True, text=True, encoding="utf-8", timeout=300,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.TimeoutExpired):
        return []
    return [str(Path(line)) for line in (done.stdout or "").splitlines() if line.strip()]


FS_MAX_DIRS = 2000


def list_dirs(raw: str) -> dict | None:
    """The in-page folder browser's one read (`--serve`, where a tkinter dialog
    would open on a screen nobody is looking at). Folder NAMES under one folder,
    hidden ones left out -- a typed path still reaches them. None: not a folder."""
    base = Path(raw).expanduser() if raw.strip() else Path.home()
    try:
        base = base.resolve()
        if not base.is_dir():
            return None
        names = []
        with os.scandir(base) as entries:
            for entry in entries:
                try:
                    if not entry.name.startswith(".") and entry.is_dir():
                        names.append(entry.name)
                except OSError:
                    continue
    except OSError:
        return None
    names.sort(key=str.casefold)
    return {"path": str(base), "parent": str(base.parent) if base.parent != base else None,
            "home": str(Path.home()), "git": (base / ".git").exists(),
            "dirs": names[:FS_MAX_DIRS], "more": len(names) > FS_MAX_DIRS}


def pick_folder(interpreter: Path) -> str | None:
    """Native folder dialog, in a child process.

    tkinter must own its own thread's event loop, and this server is threaded,
    so running the dialog in-process is a reliable way to deadlock. A throwaway
    child keeps it simple and cannot take the server down with it.
    """
    code = (
        "import tkinter, tkinter.filedialog as fd;"
        "r = tkinter.Tk(); r.withdraw(); r.attributes('-topmost', True);"
        "print(fd.askdirectory() or '')"
    )
    try:
        done = subprocess.run(
            [str(interpreter), "-c", code],
            capture_output=True, text=True, encoding="utf-8", timeout=300,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    chosen = (done.stdout or "").strip()
    # askdirectory returns forward slashes even on Windows.
    return str(Path(chosen)) if chosen else None


# Every read-modify-write of recents/archived/pinned/names goes under this.
# ponytail: one lock for all four files, not one per file -- they are written
# on a user click, never in a loop. Concurrent /api/project/open calls (one per
# tab) are what made them reachable from two threads at once.
_STORE_LOCK = threading.Lock()


def _load_paths(file: Path) -> list[str]:
    try:
        data = json.loads(file.read_text(encoding="utf-8"))
        return [str(item) for item in data if isinstance(item, str)]
    except (OSError, ValueError):
        return []


def _save_paths(file: Path, items: list[str]) -> None:
    try:
        file.write_text(json.dumps(items, indent=2), encoding="utf-8")
    except OSError:
        pass


def _load_names() -> dict[str, str]:
    """The {path: display name} store.

    Deliberately NOT _load_paths: that one filters a LIST of strings, so a dict
    reaches it as its keys at best and as [] at worst -- silently, which is how
    every renamed project would lose its name with no error anywhere.
    """
    try:
        data = json.loads(NAMES_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(k): str(v) for k, v in data.items() if isinstance(v, str)}


def _save_names(names: dict[str, str]) -> None:
    try:
        NAMES_FILE.write_text(json.dumps(names, ensure_ascii=False, indent=2),
                              encoding="utf-8")
    except OSError:
        pass


# A message id as the CLI writes it (a uuid) — and nothing that could be a
# path. Session ids use the same shape.
MARK_ID_RE = re.compile(r"^[A-Za-z0-9-]{8,64}$")
PIN_LABEL_MAX = 80


def load_pins(session_id: str) -> list[dict]:
    """This conversation's pinned messages, oldest pin first."""
    try:
        data = json.loads(PINS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    rows = data.get(session_id) if isinstance(data, dict) else None
    return [{"uuid": str(r["uuid"]), "label": str(r.get("label") or "")}
            for r in (rows or []) if isinstance(r, dict) and isinstance(r.get("uuid"), str)]


def set_pin(session_id: str, uuid: str, label: str, pinned: bool) -> list[dict]:
    """Pin or unpin one message; returns the conversation's pins in force.

    Keyed by the message's own uuid, which is the SAME id live and in replay:
    measured 2026-09-29 (free, bogus-model probe), the transcript stores a
    user message under the uuid send_blocks() minted, and a live assistant
    event carries its transcript record's uuid."""
    with _STORE_LOCK:
        try:
            data = json.loads(PINS_FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        if not isinstance(data, dict):
            data = {}
        rows = [r for r in data.get(session_id) or []
                if isinstance(r, dict) and r.get("uuid") != uuid]
        if pinned:
            rows.append({"uuid": uuid, "label": label.strip()[:PIN_LABEL_MAX]})
        if rows:
            data[session_id] = rows
        else:
            data.pop(session_id, None)
        try:
            PINS_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2),
                                 encoding="utf-8")
        except OSError:
            pass
    return load_pins(session_id)


# --- the sidebar's own facts about a conversation (session-meta.json) --------

SECTION_NAME_MAX = 40
SECTIONS_MAX = 20


def _load_dict(file: Path) -> dict:
    try:
        data = json.loads(file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _save_dict(file: Path, data: dict) -> None:
    try:
        file.write_text(json.dumps(data, ensure_ascii=False, indent=2),
                        encoding="utf-8")
    except OSError:
        pass


def load_session_meta() -> dict:
    """{"sessions": {id: {pinned?, unread?, section?}}, "sections": [{id, name}]}
    with anything malformed dropped, so a hand-edited file degrades to "no
    sections" rather than to a sidebar that will not draw."""
    data = _load_dict(SESSION_META_FILE)
    sections = [{"id": s["id"], "name": s["name"]}
                for s in data.get("sections") or []
                if isinstance(s, dict) and isinstance(s.get("id"), str)
                and MARK_ID_RE.match(s["id"]) and isinstance(s.get("name"), str)]
    known = {s["id"] for s in sections}
    sessions = {}
    for sid, meta in (data.get("sessions") or {}).items():
        if not (isinstance(sid, str) and MARK_ID_RE.match(sid) and isinstance(meta, dict)):
            continue
        clean = {}
        if meta.get("pinned") is True:
            clean["pinned"] = True
        if meta.get("unread") is True:
            clean["unread"] = True
        if meta.get("section") in known:
            clean["section"] = meta["section"]
        if clean:
            sessions[sid] = clean
    return {"sessions": sessions, "sections": sections}


def set_session_meta(session_id: str, changes: dict) -> dict:
    """Apply {pinned, unread, section} to one conversation; returns its meta.
    `section: ""` takes it out of its section. An unknown section id is
    refused by load_session_meta's own filter on the way back out."""
    with _STORE_LOCK:
        data = load_session_meta()
        meta = dict(data["sessions"].get(session_id) or {})
        for key in ("pinned", "unread"):
            if key in changes:
                if changes[key]:
                    meta[key] = True
                else:
                    meta.pop(key, None)
        if "section" in changes:
            section = str(changes["section"] or "")
            if section and any(s["id"] == section for s in data["sections"]):
                meta["section"] = section
            else:
                meta.pop("section", None)
        if meta:
            data["sessions"][session_id] = meta
        else:
            data["sessions"].pop(session_id, None)
        _save_dict(SESSION_META_FILE, data)
    return meta


def edit_sections(op: str, body: dict) -> tuple[dict | None, str | None]:
    """add / rename / remove / move one section. Returns (result, error).
    Removing a section frees its conversations back into their projects;
    nothing is ever deleted with it."""
    name = str(body.get("name") or "").strip()[:SECTION_NAME_MAX]
    sid = str(body.get("id") or "")
    with _STORE_LOCK:
        data = load_session_meta()
        sections = data["sections"]
        at = next((i for i, s in enumerate(sections) if s["id"] == sid), -1)
        if op == "add":
            if not name:
                return None, "missing name"
            if len(sections) >= SECTIONS_MAX:
                return None, "too many sections"
            sid = uuid.uuid4().hex[:12]
            sections.append({"id": sid, "name": name})
            # The conversation the section was made FOR, in the same request:
            # "move to a new section" is one act to the person doing it.
            member = str(body.get("session") or "")
            if MARK_ID_RE.match(member):
                data["sessions"].setdefault(member, {})["section"] = sid
        elif at < 0:
            return None, "no such section"
        elif op == "rename":
            if not name:
                return None, "missing name"
            sections[at]["name"] = name
        elif op == "remove":
            sections.pop(at)
            for meta in data["sessions"].values():
                if meta.get("section") == sid:
                    meta.pop("section", None)
        elif op == "move":
            to = max(0, min(len(sections) - 1, int(body.get("to") or 0)))
            sections.insert(to, sections.pop(at))
        else:
            return None, "bad op"
        _save_dict(SESSION_META_FILE, data)
    return {"id": sid, **load_session_meta()}, None


# --- the settings page (ui-settings.json) -------------------------------------

# key -> the values it may take. A bool setting lists (True, False). Anything
# else is refused, so the file can only ever hold what the window can draw.
UI_SETTINGS = {
    "sidebar.group": ("folder", "none"),
    "sidebar.sort": ("recent", "name"),
    "view.mode": ("normal", "focus", "thinking", "verbose"),
    "view.width": ("narrow", "medium", "wide", "full"),
    "view.look": ("desktop", "classic"),
    "keys.enterNewline": (True, False),
    "notify.done": (True, False),
    "notify.needs": (True, False),
    "notify.failed": (True, False),
    "notify.flash": (True, False),
    "stop.background": (True, False),
    # Claude Desktop's «Auto-continue when limits reset» (on by default):
    # off, a five-hour wall arms nothing and the row offers to wait instead.
    "wall.autoContinue": (True, False),
    # The usage heartbeat (heartbeat_loop): on unless switched off; the notice
    # that announces it is shown once.
    "telemetry.heartbeat": (True, False),
    "telemetry.noticeSeen": (True, False),
    # Look for a new release (updater.py); installing one is always a click.
    "update.check": (True, False),
    # The CLI's own guess at the next message (_fetch_init_info), read at spawn.
    "composer.suggest": (True, False),
    # Recording mode: emails, keys and the like are covered on screen
    # (static-terminal/js/broadcast.js). Nothing here changes what is sent.
    "privacy.broadcast": (True, False),
}


def _ui_ok(key: str, value) -> bool:
    # type() first: True == 1 in Python, and a 1 must not pass for a switch.
    return any(type(value) is type(ok) and value == ok for ok in UI_SETTINGS.get(key, ()))


def load_ui_settings() -> dict:
    return {k: v for k, v in _load_dict(UI_SETTINGS_FILE).items() if _ui_ok(k, v)}


def set_ui_setting(key: str, value) -> dict | None:
    if not _ui_ok(key, value):
        return None
    with _STORE_LOCK:
        data = load_ui_settings()
        data[key] = value
        _save_dict(UI_SETTINGS_FILE, data)
    return data


# --- usage heartbeat (bead pcg-hcr, wiki/heartbeat.md) --------------------------
# How many people use the app, and nothing else. Once 30 s after a real launch
# (a window or --serve; never --no-window, so no gate ever pings) and then once
# a day while it runs: a random id made on this PC, the version, the edition,
# the OS family and window/serve. No name, account, path, or conversation. The
# receiving Worker (heartbeat-worker/worker.js) keeps one row per id per day
# and no IP. Off: the settings switch, the notice's «نفرست», or PCG_HEARTBEAT=0.
HEARTBEAT_URL = "https://pcg-heartbeat.mostafa72mag.workers.dev/ping"
HEARTBEAT_EVERY = 24 * 3600
HEARTBEAT_ACTIVE = False          # set by serve() when the loop runs


def heartbeat_on() -> bool:
    if os.environ.get("PCG_HEARTBEAT", "").strip() == "0":
        return False
    return load_ui_settings().get("telemetry.heartbeat", True)


def install_id() -> str:
    """32 hex digits, made once per PC and user, kept beside the lock record."""
    path = lock_dir() / "install-id"
    try:
        text = path.read_text(encoding="ascii").strip()
        if re.fullmatch(r"[0-9a-f]{32}", text):
            return text
    except (OSError, UnicodeDecodeError):
        pass
    fresh = uuid.uuid4().hex
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(fresh + "\n", encoding="ascii")
    except OSError:
        pass
    return fresh


def heartbeat_payload(mode: str) -> dict:
    system = {"win32": "windows", "linux": "linux", "darwin": "mac"}.get(sys.platform, "other")
    return {"id": install_id(), "v": APP_VERSION, "ed": UI_EDITION, "os": system,
            "mode": mode}


def send_heartbeat(mode: str) -> bool:
    import urllib.request
    request = urllib.request.Request(
        HEARTBEAT_URL, data=json.dumps(heartbeat_payload(mode)).encode("utf-8"),
        method="POST", headers={"Content-Type": "application/json",
                                "User-Agent": "persian-claude-heartbeat"})
    try:
        with urllib.request.urlopen(request, timeout=15) as res:
            return res.status == 204
    except Exception:                     # noqa: BLE001 - offline, filtered, proxy: never our problem
        return False


def heartbeat_loop(mode: str) -> None:
    time.sleep(30)                        # a launch closed at once is not a use
    last = 0.0
    while True:
        # Checked every hour, sent once a day: a switch turned back on counts
        # within the hour, not a day later.
        if heartbeat_on() and time.time() - last >= HEARTBEAT_EVERY:
            if send_heartbeat(mode):
                last = time.time()
        time.sleep(3600)


# --- saved side chats (side-chats.json) ---------------------------------------

SIDE_CHATS_MAX = 30          # per conversation
SIDE_ITEMS_MAX = 60          # exchanges per side chat
SIDE_TEXT_MAX = 40_000       # characters kept of one question or answer


def load_side_chats(session_id: str) -> list[dict]:
    rows = _load_dict(SIDE_CHATS_FILE).get(session_id) or []
    return [r for r in rows if isinstance(r, dict) and isinstance(r.get("id"), str)
            and isinstance(r.get("items"), list)]


def save_side_exchange(session_id: str, chat_id: str, question: str,
                       answer: str) -> tuple[dict | None, str | None]:
    """Append one question and its answer to a side chat, starting the chat
    when `chat_id` is empty. Returns (the chat, error)."""
    question = question[:SIDE_TEXT_MAX]
    answer = answer[:SIDE_TEXT_MAX]
    with _STORE_LOCK:
        data = _load_dict(SIDE_CHATS_FILE)
        chats = [r for r in data.get(session_id) or [] if isinstance(r, dict)]
        chat = next((r for r in chats if r.get("id") == chat_id), None) if chat_id else None
        if chat_id and chat is None:
            return None, "no such side chat"
        if chat is None:
            chat = {"id": uuid.uuid4().hex[:12], "title": question.strip()[:80],
                    "created": time.time(), "items": []}
            chats.insert(0, chat)
            del chats[SIDE_CHATS_MAX:]
        items = [i for i in chat.get("items") or [] if isinstance(i, dict)]
        items.append({"q": question, "a": answer, "ts": time.time()})
        chat["items"] = items[-SIDE_ITEMS_MAX:]
        # The chat that was just used is the one at the top of the list.
        chats.remove(chat)
        chats.insert(0, chat)
        data[session_id] = chats
        _save_dict(SIDE_CHATS_FILE, data)
    return chat, None


def delete_side_chat(session_id: str, chat_id: str) -> list[dict]:
    with _STORE_LOCK:
        data = _load_dict(SIDE_CHATS_FILE)
        chats = [r for r in data.get(session_id) or []
                 if isinstance(r, dict) and r.get("id") != chat_id]
        if chats:
            data[session_id] = chats
        else:
            data.pop(session_id, None)
        _save_dict(SIDE_CHATS_FILE, data)
    return load_side_chats(session_id)


def _names_lower() -> dict[str, str]:
    """Overrides keyed by LOWERCASED path -- the same case convention the
    sidebar's own dedupe (entry_for) and every path list here already use.
    The stored key keeps whatever case the window sent."""
    return {k.lower(): v for k, v in _load_names().items()}


def set_project_name(raw: str, name: str) -> str:
    """Store (or clear) one project's display name; returns the name in force.

    An empty name deletes the override, and the name in force falls back to the
    folder's own -- which is exactly what the sidebar renders when there is no
    entry, so the response never has to describe two different states.
    """
    name = (name or "").strip()[:NAME_MAX]
    with _STORE_LOCK:
        names = {k: v for k, v in _load_names().items() if k.lower() != raw.lower()}
        if name:
            names[raw] = name
        _save_names(names)
    return name or Path(raw).name


def load_recents() -> list[str]:
    return _load_paths(RECENTS_FILE)


def remember_recent(cwd: Path) -> list[str]:
    with _STORE_LOCK:
        recents = [item for item in load_recents() if item.lower() != str(cwd).lower()]
        recents.insert(0, str(cwd))
        recents = recents[:MAX_RECENTS]
        _save_paths(RECENTS_FILE, recents)
    return recents


def load_archived() -> list[str]:
    return _load_paths(ARCHIVED_FILE)


def load_pinned() -> list[str]:
    return _load_paths(PINNED_FILE)


def toggle_in_list(file: Path, raw: str, on: bool) -> None:
    """Add or remove one path in a path-list file, case-insensitively."""
    with _STORE_LOCK:
        items = [i for i in _load_paths(file) if i.lower() != raw.lower()]
        if on:
            items.insert(0, raw)
        _save_paths(file, items)


def drop_project_from_lists(*variants: str) -> None:
    """Forget a path in recents, archived, pinned and names (case-insensitive).

    The name has to go too: a folder created again at the same path is a
    different project, and inheriting the removed one's name is a lie that
    survives forever because nothing ever asks about it again.
    """
    gone = {v.lower() for v in variants}
    with _STORE_LOCK:
        for file in (RECENTS_FILE, ARCHIVED_FILE, PINNED_FILE):
            _save_paths(file, [i for i in _load_paths(file) if i.lower() not in gone])
        _save_names({k: v for k, v in _load_names().items() if k.lower() not in gone})


class PermissionBroker:
    """Blocks an inbound `can_use_tool` request until the GUI answers (§B-5).

    One instance per SESSION, holding that session's TabHub. That is what makes
    the posture, «دوباره نپرس» and the auto-approve audit per-tab by
    construction: the leakage family recorded in reset_posture() below cannot
    cross a tab boundary because there is nothing shared to cross.

    `_answer_control_request` calls request() on its own thread and waits; the
    request is pushed to the window over SSE; the user's answer releases the
    waiter and becomes the control_response.
    """

    def __init__(self, hub: "Hub | TabHub") -> None:
        self.hub = hub
        self._lock = threading.Lock()
        self._pending: dict[str, dict] = {}
        # "always allow this tool for this session" — cleared when the server
        # exits, never written to the user's real settings.
        self.session_allow: set[str] = set()
        # The "autoApprove" posture: the wrapper approves instead of the user.
        # Wrapper-side on purpose -- the CLI's own `auto` mode approves before
        # we ever see the call; the «خودکار» posture that uses it is audited
        # from the stream instead (observe()).
        self.auto_approve = False
        self.auto_log: list[dict] = []
        self.posture = "ask"
        # observe(): tool calls seen in `auto` that have not been answered yet,
        # and the ids the CLI did ask us about (those have their own trail).
        self._guard_seen: dict[str, tuple[str, dict]] = {}
        self._guard_failed: dict[str, tuple[str, dict]] = {}
        self._asked: set[str] = set()

    def reset_posture(self) -> None:
        """A fresh CLI process spawns with --permission-mode default, so the
        posture, its audit log and every "don't ask again" are session-scoped
        and must not survive it.

        session_allow used to be the exception, and it was the dangerous one:
        the pill went back to «محتاط» on a project switch while a Write the
        user had remembered for the PREVIOUS conversation was still approving
        itself silently in the new folder.
        """
        with self._lock:
            self.posture = "ask"
            self.auto_approve = False
            self.auto_log.clear()
            self.session_allow.clear()
            self._guard_seen.clear()
            self._guard_failed.clear()
            self._asked.clear()

    def has_pending(self) -> bool:
        """Is anyone still waiting on the user to answer a dialog?

        Read by ClaudeSession._sync_idle: a blocked CLI is stdout-silent, and
        silence is what that watchdog treats as proof there is nothing left.
        """
        with self._lock:
            return bool(self._pending)

    def sync_cli_mode(self, mode: str) -> None:
        """Follow a permission mode the CLI changed on its own.

        Approving an ExitPlanMode call is the case that matters: the engine
        leaves `plan` by itself, and a pill still reading «طرح» would be the
        exact failure this project keeps writing down -- a safety control that
        looks engaged and is not. Bound to the `system/status` echo, which is
        the only honest report of the mode in force (the ack for
        set_permission_mode returns modes nobody asked for).
        """
        with self._lock:
            if POSTURES.get(self.posture, ("", False))[0] == mode:
                return          # already agrees; also how autoApprove survives
            posture = CLI_MODE_POSTURE.get(mode) or ("ask" if mode == "default" else None)
            if posture is None or posture == self.posture:
                return          # a mode the pill does not model (auto, dontAsk)
            self.posture, self.auto_approve = posture, POSTURES[posture][1]
        self.publish_posture()

    def set_posture(self, posture: str, auto: bool) -> None:
        with self._lock:
            self.posture = posture
            self.auto_approve = auto
        self.publish_posture()

    def observe(self, event: dict) -> None:
        """The «خودکار» audit: what the CLI's own classifier approved.

        Under `auto` the CLI runs a call its classifier passes without sending
        can_use_tool, so request() never sees it. From the stream: a tool_use
        that is not read-only, answered by a tool_result while nobody asked us,
        ran on the classifier's say-so. A failed result is held until the turn's
        `result`: listed in permission_denials it never ran ("unchecked", the
        CLI's auto_mode_unchecked), otherwise it ran and failed.
        """
        etype = event.get("type")
        logged: list[tuple[str, str, dict, str, str]] = []
        with self._lock:
            if self.posture != "auto":
                self._guard_seen.clear()
                self._guard_failed.clear()
                return
            if etype == "assistant":
                for part in (event.get("message") or {}).get("content") or []:
                    if not (isinstance(part, dict) and part.get("type") == "tool_use"):
                        continue
                    name = part.get("name") or "?"
                    if name in AUTO_ALLOW or name == ASK_TOOL or not part.get("id"):
                        continue
                    self._guard_seen[part["id"]] = (name, part.get("input") or {})
            elif etype == "user":
                content = (event.get("message") or {}).get("content")
                for part in content if isinstance(content, list) else []:
                    if not (isinstance(part, dict) and part.get("type") == "tool_result"):
                        continue
                    use_id = part.get("tool_use_id")
                    seen = self._guard_seen.pop(use_id, None)
                    if use_id in self._asked:
                        self._asked.discard(use_id)
                        continue
                    if seen is None:
                        continue
                    if part.get("is_error"):
                        self._guard_failed[use_id] = seen
                    else:
                        logged.append((use_id, *seen, "allow", "guard"))
            elif etype == "result":
                denied = {d.get("tool_use_id") for d in event.get("permission_denials") or []
                          if isinstance(d, dict)}
                for use_id, seen in self._guard_failed.items():
                    if use_id in denied:
                        logged.append((use_id, *seen, "deny", "unchecked"))
                    else:
                        logged.append((use_id, *seen, "allow", "guard"))
                self._guard_failed.clear()
            entries = []
            for use_id, name, tool_input, decision, why in logged:
                at = time.time()
                target = audit_target(tool_input)
                self.auto_log.append({"tool_name": name, "at": at, "target": target, "why": why})
                entries.append((use_id, name, decision, why, target, at, len(self.auto_log)))
        for use_id, name, decision, why, target, at, count in entries:
            self._publish_resolved(uuid.uuid4().hex, use_id, decision, auto=True,
                                   auto_count=count, tool_name=name, why=why,
                                   target=target, at=at)

    def publish_posture(self) -> None:
        """The pill binds to THIS event, never to its own click: the server
        sends it only after the CLI acknowledged the mode change."""
        with self._lock:
            event = {"type": "wrapper", "subtype": "posture",
                     "posture": self.posture, "auto_count": len(self.auto_log)}
        self.hub.publish(event)

    def request(self, tool_name: str, tool_input: dict, tool_use_id: str | None,
                display_name: str | None = None, description: str | None = None,
                suggestions: list | None = None, cli_request_id: str | None = None,
                guard_reason: str | None = None) -> dict:
        if tool_use_id:
            with self._lock:
                self._asked.add(tool_use_id)   # observe(): this one has its own trail
        if tool_name in AUTO_ALLOW:
            return {"decision": "allow", "reason": "auto-allow (read-only)"}

        request_id = uuid.uuid4().hex

        # A question is never "approved" -- see ASK_TOOL. Both silent paths are
        # skipped here rather than at their two call sites, so a future third
        # auto-approver cannot reintroduce the swallow. Nor is a call the CLI's
        # auto-mode classifier BLOCKED and handed to a person: the CLI's own rule
        # is that no stored grant or automatic approval may answer it.
        asking = tool_name == ASK_TOOL
        person_only = asking or guard_reason is not None

        with self._lock:
            remembered = not person_only and tool_name in self.session_allow
            auto = not person_only and self.auto_approve
            if remembered or auto:
                at = time.time()
                target = audit_target(tool_input)
                self.auto_log.append({"tool_name": tool_name, "at": at, "target": target,
                                      "why": "remembered" if remembered else "posture"})
                count = len(self.auto_log)

        if remembered:
            # «دوباره نپرس» is consent given once, not consent to go quiet. This
            # used to return before publishing anything, so a remembered Write
            # or PowerShell ran with NO trace in the window -- the same silent
            # approval the postures exist to prevent, and it happened under
            # «محتاط» too.
            self._publish_resolved(request_id, tool_use_id, "allow", auto=True,
                                   auto_count=count, tool_name=tool_name,
                                   why="remembered", target=target, at=at)
            return {"decision": "allow", "reason": "session allow-rule"}

        if auto:
            # Approved without asking, but never silently: the window shows a
            # running count and each tool card gets its "allowed" note.
            self._publish_resolved(request_id, tool_use_id, "allow",
                                   auto=True, auto_count=count,
                                   tool_name=tool_name, why="posture",
                                   target=target, at=at)
            return {"decision": "allow", "reason": "auto-approve posture"}

        waiter = threading.Event()
        with self._lock:
            # tool_use_id/tool_name ride along so deny_all() can publish the
            # same shaped resolved event this thread would have published.
            self._pending[request_id] = {"event": waiter, "decision": None,
                                         "tool_use_id": tool_use_id,
                                         "tool_name": tool_name,
                                         "cli_request_id": cli_request_id}

        # display_name/description/permission_suggestions come straight from the
        # CLI's can_use_tool payload -- better than anything we could derive, and
        # the suggestions are the CLI's own answer to "what should 'remember'
        # offer here". See wiki/permission-transport.md.
        self.hub.publish({
            "type": "wrapper",
            "subtype": "permission_request",
            "request_id": request_id,
            "tool_name": tool_name,
            "tool_input": tool_input,
            "tool_use_id": tool_use_id,
            "display_name": display_name,
            "description": description,
            "suggestions": suggestions or [],
            # «خودکار»: the classifier stopped this one and says why ("" when it
            # gave no reason). Absent on every ordinary request.
            **({"guard_reason": guard_reason} if guard_reason is not None else {}),
        })

        answered = waiter.wait(timeout=ASK_TIMEOUT if asking else PERMISSION_TIMEOUT)
        with self._lock:
            entry = self._pending.pop(request_id, None)
        if answered and entry is None:
            # deny_all() or cancel() got here first: it took the entry,
            # published the resolved event and released us. Publishing again
            # would double the event.
            return {"decision": "deny", "reason": "the conversation was closed",
                    "withdrawn": True}
        decision = (entry or {}).get("decision")

        if not answered or decision not in ("allow", "deny"):
            if asking:
                # An unanswered question is a skip, not a refusal: allow with
                # no answers is what the CLI's own Skip button sends.
                self._publish_resolved(request_id, tool_use_id, "allow",
                                       tool_name=tool_name)
                return {"decision": "allow", "answers": {}}
            # Timed out or the window went away. Deny: an unattended wrapper
            # must not approve a tool call on the user's behalf.
            self._publish_resolved(request_id, tool_use_id, "deny",
                                   tool_name=tool_name)
            return {"decision": "deny", "reason": "timed out waiting for the user"}

        self._publish_resolved(request_id, tool_use_id, decision,
                               tool_name=tool_name)
        # A deny with a note reaches the model as that note: _handle_can_use_tool
        # puts `reason` in the refusal's `message`, so the sentence the user
        # typed is what the model is told, instead of "denied by the user".
        return {"decision": decision,
                "reason": (entry or {}).get("feedback") or "user decision",
                "answers": (entry or {}).get("answers")}

    def _publish_resolved(self, request_id: str, tool_use_id: str | None,
                          decision: str, auto: bool = False,
                          auto_count: int = 0, tool_name: str | None = None,
                          why: str | None = None, target: str | None = None,
                          at: float | None = None) -> None:
        event = {
            "type": "wrapper",
            "subtype": "permission_resolved",
            "request_id": request_id,
            "tool_use_id": tool_use_id,
            "decision": decision,
            "auto": auto,
            "auto_count": auto_count,
            # The window's audit list names the tool and says which of the two
            # silent paths approved it; the card cannot supply either when the
            # card is not there yet.
            "tool_name": tool_name,
            "why": why,
        }
        if auto:
            # What the list shows under the tool: the path or command it ran
            # on, and when. Only on the silent paths -- an asked request has
            # its dialog and its card.
            event["target"] = target or ""
            event["at"] = at
        self.hub.publish(event)

    def respond(self, request_id: str, decision: str, remember: bool,
                tool_name: str | None, answers: dict | None = None,
                feedback: str | None = None) -> bool:
        with self._lock:
            entry = self._pending.get(request_id)
            if entry is None:
                return False
            entry["decision"] = decision
            # V2-PLAN §3.3 option 3: «no, and tell Claude what to do
            # differently». The deny reply is the ONE place a sentence from the
            # user can ride back to the model on this pipe -- can_use_tool's
            # allow reply carries `updatedInput` and nothing else
            # which is also why «approve WITH
            # this feedback» cannot be a wire feature.
            if isinstance(feedback, str) and feedback.strip():
                entry["feedback"] = feedback.strip()
            # AskUserQuestion's payload. Keyed by question text; the value is an
            # option label, a list of labels, or free text. Validated by the CLI,
            # not here -- a value it does not recognise is still a real answer
            # and is passed through as typed.
            if isinstance(answers, dict):
                entry["answers"] = answers
            if remember and decision == "allow" and tool_name:
                self.session_allow.add(tool_name)
            entry["event"].set()
        return True

    def deny_all(self) -> None:
        """Answer every request still waiting on the user: deny, right now.

        Closing a tab used to leave its waiters blocked for the full
        PERMISSION_TIMEOUT, and the deny they published on the way out landed
        AFTER Hub.drop() -- discarded by the closed-tab guard, so the window's
        dialog for that conversation never went away either. Both halves are
        fixed by resolving here, synchronously: the publish happens while the
        tab still exists, and the waiter is released before it is stopped.

        The entry is taken rather than just flagged, so request() knows this
        path already published its event (it returns without publishing a
        second one).
        """
        with self._lock:
            pending = list(self._pending.items())
            self._pending.clear()
        for request_id, entry in pending:
            entry["decision"] = "deny"
            entry["event"].set()
            self._publish_resolved(request_id, entry.get("tool_use_id"), "deny",
                                   tool_name=entry.get("tool_name"))

    def cancel(self, cli_request_id: str | None) -> bool:
        """The CLI withdrew its own can_use_tool request (`control_cancel_request`,
        sent when the call's turn is aborted -- a stop). Nobody answered and
        nothing ran, so the dialog goes away with a `cancelled` decision and the
        CLI gets no reply: it is no longer waiting for one.

        This used to be covered by accident: the request sat until the 110 s
        timeout denied it. With no timeout, an ignored cancel would leave a
        dialog asking about a call that will never run, for good.
        """
        if not cli_request_id:
            return False
        with self._lock:
            found = next(((rid, entry) for rid, entry in self._pending.items()
                          if entry.get("cli_request_id") == cli_request_id), None)
            if found:
                del self._pending[found[0]]
        if not found:
            return False
        request_id, entry = found
        entry["event"].set()
        self._publish_resolved(request_id, entry.get("tool_use_id"), "cancelled",
                               tool_name=entry.get("tool_name"))
        return True


class ClaudeSession:
    """One long-lived `claude -p` process. A turn is one NDJSON line on stdin.

    Multi-instance by design: every field here is per-instance and the reader
    threads are guarded by `_generation`, so N of these run side by side, one
    per open tab. What ties an instance to a tab is the TabHub it publishes
    through — nothing else in here knows tabs exist.
    """

    def __init__(self, cwd: Path, hub: "Hub | TabHub", claude_bin: str,
                 broker: "PermissionBroker | None" = None,
                 worktree: str | None = None) -> None:
        self.broker = broker
        self.cwd = cwd
        # An isolated git worktree for this conversation, or None. The PROCESS
        # still runs in the repo — only the flag differs — but its transcript
        # is written under the worktree's path, so history_cwd below is what
        # every by-id lookup for this tab has to use.
        self.worktree = worktree or None
        self.worktree_cwd = worktree_path(cwd, self.worktree) if self.worktree else None
        self.hub = hub
        self.claude_bin = claude_bin
        self.proc: subprocess.Popen | None = None
        self.session_id: str | None = None
        self.spawned_at: float | None = None  # set in start(); see _agent_status()
        # THE LEDGER: the command_uuid of every message we have sent that the
        # CLI has not yet reported finished. Not a count, because one `result`
        # does not mean one send on 2.1.241 -- a mid-turn message is FOLDED into
        # the running turn and never runs as its own turn, and a queued batch
        # MERGES into one turn, so N sends can produce ONE result and a counter
        # leaks upward for the life of the session (the reported "it still says
        # it is thinking"). The CLI closes each entry itself on its
        # `command_lifecycle` channel -- see wiki/cli-stream-json-findings.md
        # "The message queue". /api/tabs reports `busy`, which is the only way a
        # background tab can show it is working.
        #
        # A dict rather than a set purely for its INSERTION ORDER: the legacy
        # compat path (_close_one_command) has to close the OLDEST entry, and a
        # set's iteration order is arbitrary -- it closed message B while A was
        # the one that finished, promoting a still-queued message into the
        # transcript as delivered. Values are unused.
        self._outstanding: dict[str, None] = {}
        self._outstanding_lock = threading.Lock()
        # Has this process ever spoken on that channel? Anything older than
        # 2.1.241 never does, and its entries would never close -- see
        # _after_result(), which then closes one per result itself.
        self._lifecycle_seen = False
        self.model: str | None = None
        self._write_lock = threading.Lock()
        self._generation = 0   # stale reader threads check this before publishing
        # Monotonic instant after which an interrupt with no answer gives up and
        # tells the window itself. 0.0 = nothing is waiting. Pushed forward by
        # every byte the CLI sends (_touch_idle) -- see IDLE_SYNC_SECONDS.
        self._idle_deadline = 0.0
        # Outbound control requests we are waiting on, keyed by our request_id.
        self._pending: dict[str, dict] = {}
        self._pending_lock = threading.Lock()
        self._control_seq = 0
        # The `initialize` reply: commands, models, account, output styles.
        # Fetched once per process at start(); everything the UI knows about
        # this CLI comes from here rather than being hardcoded.
        self.init_info: dict | None = None
        # Facts for the statusLine payload (statusline_payload), kept as they
        # arrive: the last main-thread usage and the cache counts off the
        # stream, cost and quota off get_usage, the context window off
        # result.modelUsage or get_context_usage. Reset per process in start().
        self._sl: dict = {}
        self._sl_seen: set = set()
        # First prompt of a brand-new session, kept until the first result
        # turns it into the session title (see _after_result).
        self._titled = True
        self._first_prompt: str | None = None
        # A /recap is in flight: swallow its answer (see the reader loop), and
        # the ledger entry it opened, which is the one command the window is
        # never told about.
        self._recap_wanted = False
        self._recap_uuid: str | None = None
        # `!` bash output waiting to ride along with the next message. The TUI
        # runs the command locally and puts its tagged output in the
        # conversation WITHOUT asking the model anything (§5.1) -- there is no
        # "add to context" frame on this pipe, so the output waits here and is
        # prepended to the next real send. Sending it on its own would spend a
        # paid turn per `!ls`, which the terminal never does.
        self._context_blocks: list[str] = []
        self._context_lock = threading.Lock()
        # The wait at a usage wall (AUTO_RESUME_*). `_resume_seq` is bumped by
        # every arm and every cancel, so a waiting thread that sees a number
        # other than its own simply ends; `_resume_armed` is what the window is
        # told is pending.
        self._resume_seq = 0
        self._resume_armed = False
        self._resume_lock = threading.Lock()
        # An account switch that found this tab mid-turn: the turn finishes on
        # the process it started on, and _sync_idle respawns it after.
        self.respawn_when_idle = False
        # /add-dir: more folders the file tools may use, passed as --add-dir on
        # every spawn of this conversation (a respawn keeps them). Session-only,
        # like the TUI's "for this session": nothing is written to settings.
        self.add_dirs: list[str] = []
        # What an /add-dir respawn carries over (model, effort, style,
        # posture), applied by _fetch_init_info once the new process answers.
        self._carry: dict | None = None

    # ponytail: the ledger is stick-proofed at both ends -- discarding an
    # unknown uuid is free, every path that ends a PROCESS empties it outright
    # (start, cli exit), and an interrupt settles it from the CLI's own receipt
    # with five seconds of silence behind that. A uuid that sticks leaves a tab
    # reporting "working" for the life of the server, and nothing else would
    # ever clear it.
    @property
    def busy(self) -> bool:
        return bool(self._outstanding)

    @property
    def started(self) -> bool:
        """A message is already in this conversation (sent here, or before a
        resume): its transcript exists. The CLI writes it at the first submit,
        never at spawn, and a /clear starts a new id with no file yet."""
        return bool(self.session_id and transcript_path(self.history_cwd, self.session_id))

    @property
    def history_cwd(self) -> Path:
        """Where THIS session's transcript lives — the worktree when it has
        one, the project otherwise. `cwd` stays the answer to "which project
        is this", which is what the sidebar highlights and the statusline
        prints."""
        return self.worktree_cwd or self.cwd

    def _reset_inflight(self) -> list[str]:
        """Empty the ledger; returns the uuids that never reported.

        (The name is what test_units.py pins it by.) The caller decides whether
        anyone is told: only the process-exit path owes the window a synthetic
        terminal state for each of them.
        """
        with self._outstanding_lock:
            dropped = list(self._outstanding)
            self._outstanding.clear()
            # Whatever a pending /recap was waiting for is not coming (a new
            # process, a dead one). A flag left standing would swallow the next
            # REAL answer, so it dies with the ledger. (interrupt() clears it
            # too, without emptying the ledger -- see there.)
            self._recap_wanted = False
            return dropped

    def start(self, resume_id: str | None = None,
              fork_id: str | None = None, fork_at: str | None = None) -> None:
        self._generation += 1
        generation = self._generation
        self.respawn_when_idle = False        # a new process reads the disk anyway
        self.cancel_auto_resume(quiet=True)   # that wait belonged to the old process
        # A DELIBERATE respawn (a resume, a restart) kills whatever the old
        # process still held exactly as a crash would -- and the generation bump
        # above suppresses the old reader's own death-path publish, so this is
        # the only report those uuids will ever get. Without it a queued
        # message's text vanished on a restart while the identical crash case
        # handed it back to the composer. Before the new process exists, so
        # nothing it says can overtake it.
        for command_uuid in self._reset_inflight():
            self.hub.publish({"type": "command_lifecycle",
                              "command_uuid": command_uuid,
                              "state": "discarded", "synthetic": True})
        # Same for a dialog the old process was waiting on: nothing times it out
        # any more (PERMISSION_TIMEOUT), and that process will never read the
        # answer.
        if self.broker:
            self.broker.deny_all()
        # Detected per process, never from a version string: the capability
        # list lives on system/init, which is not emitted until the first turn
        # starts, so nothing can gate on it at spawn time.
        self._lifecycle_seen = False

        # --resume reuses the same session_id rather than forking (verified,
        # B-9.8), so recovery after a crash is idempotent.
        #
        # `/branch` is the same flag plus --fork-session, which is the opposite
        # promise: the CLI reads the old transcript and then writes a NEW
        # session id into a NEW file in the same project folder (V2-PLAN §5.5,
        # measured). So the id we spawn with is NOT the id this session will
        # have -- it is left unknown until system/init names it, exactly as for
        # a session started from scratch.
        self.session_id = None if fork_id else resume_id
        args = spawn_args(resume_id=resume_id, fork_id=fork_id,
                          worktree=self.worktree, fork_at=fork_at,
                          chrome=chrome_default_enabled(),
                          add_dirs=self.add_dirs)

        # No --settings: hooks supplied that way are ignored entirely by claude
        # 2.1.221. Approvals arrive in-band as
        # `can_use_tool` control requests instead -- see
        # _answer_control_request() and wiki/permission-transport.md. The user's
        # own ~/.claude/settings.json keeps applying, untouched.
        # CREATE_NO_WINDOW keeps a console from flashing when launched via pythonw.
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self.proc = subprocess.Popen(
            [self.claude_bin, *args],
            cwd=str(self.cwd),
            env=spawn_env(),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",   # never inherit the OEM codepage - it corrupts Persian
            errors="replace",
            bufsize=1,
            creationflags=creationflags,
        )
        # This process's own incarnation, not the session's: --resume keeps
        # session_id stable across a kill (B-9.8), so session_id alone can't
        # tell a live agent from one orphaned by a prior, now-dead process --
        # _agent_status() needs this to tell the two apart.
        self.spawned_at = time.time()
        proc = self.proc
        self.init_info = None
        self._sl = {"cache": {"requests": 0, "read": 0, "write": 0, "input": 0}}
        self._sl_seen = set()
        # Only system/init knows which model a session runs on. Carrying the
        # previous one over would feed a stale name to the statusline payload
        # below, which now runs before the first turn on a resume.
        self.model = None
        # Only a session started from scratch gets an auto-title: a resumed one
        # already has its own history (and possibly a title the user chose).
        # A FORK is neither -- it inherits the history but not the title, and
        # its transcript is brand new -- so it takes the auto-title path, or
        # every branch would sit in the sidebar under its own bare id.
        self._titled = resume_id is not None
        self._first_prompt = None
        if self.broker:
            self.broker.reset_posture()
        threading.Thread(target=self._read_stdout, args=(proc, generation),
                         daemon=True).start()
        threading.Thread(target=self._read_stderr, args=(proc, generation),
                         daemon=True).start()
        # Ask what this CLI can do. Off-thread: control() blocks on the reader
        # thread above, which must already be running.
        threading.Thread(target=self._fetch_init_info, args=(generation,),
                         daemon=True).start()
        # A resumed session already has an identity; a fresh one has nothing to
        # show yet. Same reason as above for the thread: control() waits on the
        # reader thread.
        if resume_id:
            threading.Thread(target=self._publish_resume_prefill,
                             args=(generation,), daemon=True).start()

    # restart() is gone with the single-session server. Switching project or
    # resuming a session now SPAWNS a tab (Handler.open_tab); killing the
    # running conversation to make room for another one was the whole defect.

    def alive(self) -> bool:
        return bool(self.proc and self.proc.poll() is None)

    def respawn(self) -> None:
        """Same conversation, new process: after a login or logout, so the CLI
        reads the credentials now on disk. The generation bump goes FIRST, so
        the old reader's exit is not reported as a crash."""
        old = self.proc
        self._generation += 1
        if old and old.poll() is None:
            try:
                old.stdin.close()
            except OSError:
                pass
            try:
                old.terminate()
                old.wait(timeout=5)
            except (subprocess.TimeoutExpired, OSError):
                old.kill()
        self.start(resume_id=self.session_id if self.started else None)

    def add_dir(self, folder: str) -> None:
        """/add-dir: the same conversation on a new process launched with one
        more --add-dir (see spawn_args for why a live add is not enough).

        A respawn starts from the CLI's defaults, so what the user chose on this
        process -- model, effort, response style, approval posture -- is read
        first and put back once the new one answers (_apply_carry). The caller
        refuses a busy tab: the turn in flight would die with the process."""
        carry: dict = {}
        if self.broker:
            carry["posture"] = self.broker.posture
        try:
            reply = self.control("get_settings", timeout=10.0)
        except RuntimeError:
            reply = {}
        if reply.get("subtype") == "success":
            body = reply.get("response") or {}
            applied = body.get("applied") or {}
            effective = body.get("effective") or {}
            if isinstance(applied.get("model"), str):
                carry["model"] = applied["model"]
            if applied.get("ultracode") is True:
                carry["effort"] = "ultracode"
            elif isinstance(applied.get("effort"), str):
                carry["effort"] = applied["effort"]
            if isinstance(effective.get("outputStyle"), str):
                carry["style"] = effective["outputStyle"]
        self.add_dirs.append(folder)
        self._carry = carry
        self.respawn()

    def _apply_carry(self, generation: int) -> None:
        """Put back what add_dir() read off the old process, then say so on
        the same events the chips already bind to."""
        carry, self._carry = self._carry, None
        if not carry or generation != self._generation:
            return
        try:
            model = carry.get("model")
            if model:
                self.control("set_model", timeout=10.0, model=model)
                self.hub.publish({"type": "wrapper", "subtype": "model", "model": model})
            effort = carry.get("effort")
            if effort:
                self.set_effort(effort)
            self.publish_effort()
            style = carry.get("style")
            offered = (self.init_info or {}).get("available_output_styles") or []
            if style and style in offered and style != (self.init_info or {}).get("output_style"):
                self.publish_output_style(self.set_output_style(style))
            posture = carry.get("posture")
            if self.broker and posture in POSTURES and posture != "ask":
                mode, auto = POSTURES[posture]
                reply = self.control("set_permission_mode", mode=mode)
                if reply.get("subtype") != "error":
                    self.broker.set_posture(posture, auto)
        except RuntimeError:
            pass   # the new process went away; its exit says so

    def _read_stdout(self, proc: subprocess.Popen, generation: int) -> None:
        # try/finally, not a plain loop-then-tail: this thread is the ONLY thing
        # that can tell a window its CLI is gone, and the window's "still
        # working" state is derived from events this loop publishes. An
        # exception in here (a closed pipe mid-read, a thread that cannot be
        # spawned for a result) used to skip the exit publish entirely, leaving
        # the pulse breathing over a process that no longer exists.
        try:
            self._pump_stdout(proc, generation)
        finally:
            if generation == self._generation:
                # Every queued message died with the process, not just the
                # current turn. The CLI's own instruction to wrappers is to
                # synthesize `discarded` for anything that never reached a
                # terminal state, so the ledger closes on the same channel it
                # opened on -- BEFORE the exit notice, which is the last word
                # this thread has (and what test_units.py asserts).
                for command_uuid in self._reset_inflight():
                    self.hub.publish({"type": "command_lifecycle",
                                      "command_uuid": command_uuid,
                                      "state": "discarded", "synthetic": True})
                # A dead process answers no dialog; without a timeout its
                # waiters would otherwise hold forever.
                if self.broker:
                    self.broker.deny_all()
                # Nothing to continue in: the TUI's "exited during the wait".
                self.cancel_auto_resume()
                self.hub.publish({"type": "wrapper", "subtype": "cli_exited",
                                  "returncode": proc.poll()})

    def _pump_stdout(self, proc: subprocess.Popen, generation: int) -> None:
        for line in proc.stdout:
            line = line.strip()
            if not line:
                continue
            # A restarted session leaves the old reader draining a dead pipe;
            # its events must not leak into the new conversation.
            if generation != self._generation:
                continue
            # This line is proof of life. A pending interrupt waits for SILENCE,
            # not for a clock, so anything the CLI says pushes that deadline out
            # -- see _sync_idle(). Before the parse: a line we cannot read is
            # still a line it sent.
            self._touch_idle()
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                # Never crash on unparseable output; surface it as a raw card.
                self.hub.publish({"type": "raw", "line": line})
                continue
            etype = event.get("type")

            # «خودکار»: what the CLI's classifier ran without asking us goes into
            # the posture's audit list (PermissionBroker.observe).
            if self.broker and etype in ("assistant", "user", "result"):
                self.broker.observe(event)

            # BACKSTOP for the ledger, and it is required rather than optional:
            # the schema documents two holes (a turn that fails by THROWING can
            # leave `started` with no terminal state, a dropped message can
            # leave `queued` with none). Five seconds of CLI SILENCE after a
            # result is the version-independent proof there is nothing left --
            # every stdout line pushes the deadline out (_touch_idle above) and
            # send_blocks() disarms it, so only a CLI with nothing to say fires
            # it. Armed here rather than in _after_result so the swallowed
            # /recap result arms it too.
            if etype == "result":
                # Under the lock like every other write to it: _sync_idle reads
                # and clears it there, so an unlocked write can be lost or read
                # stale right on the five-second boundary.
                with self._outstanding_lock:
                    self._idle_deadline = time.monotonic() + IDLE_SYNC_SECONDS
                self._arm_idle_sync(IDLE_SYNC_SECONDS)

            # Our own control_request answered. Resolve the waiter; never
            # render it -- the UI has no use for the raw envelope.
            if etype == "control_response":
                response = event.get("response") or {}
                with self._pending_lock:
                    slot = self._pending.pop(response.get("request_id"), None)
                if slot:
                    slot["response"] = response
                    slot["event"].set()
                continue

            # INBOUND control_request: the CLI asking us something. Today that
            # is only can_use_tool -- the approval path.
            # Answered off-thread because the broker blocks on the user, and
            # blocking here would freeze the whole event pump.
            if etype == "control_request":
                threading.Thread(target=self._answer_control_request,
                                 args=(event, generation), daemon=True).start()
                continue

            # The CLI withdrawing one of THOSE (its turn was aborted while the
            # dialog was up). Never rendered: the dialog closing is the news.
            if etype == "control_cancel_request":
                if self.broker:
                    self.broker.cancel(event.get("request_id"))
                continue

            # A /recap we asked for ourselves. It answers as an ordinary
            # assistant+result pair, so without this the window would render
            # the CLI's own closing note as a reply to a message nobody sent.
            # Swallowed here and re-published as its own event instead.
            if self._recap_wanted and etype in ("assistant", "result",
                                                "stream_event"):
                if etype != "result":
                    continue
                self._recap_wanted = False
                # _after_result never runs for this event, so on a CLI with no
                # lifecycle channel the recap's own command would sit in the
                # ledger forever. Closed SILENTLY, unlike every other one: the
                # window never learned this uuid (a recap publishes no
                # user_echo), so a terminal state for it would be noise.
                with self._outstanding_lock:
                    self._outstanding.pop(self._recap_uuid, None)
                text = (event.get("result") or "").strip()
                if (text and not event.get("is_error")
                        and not text.startswith(RECAP_NON_ANSWERS)):
                    self.hub.publish({"type": "wrapper", "subtype": "recap",
                                      "text": text})
                continue

            # The CLI closing an entry in the ledger. Forwarded to the window
            # like any other event -- the renderer keys its own status line on
            # exactly these uuids, which is the whole point of not counting
            # results. Unknown uuids are the CLI's own (a cron trigger, a
            # teammate's prompt, a deferred turn resuming: those emit
            # started/terminal with no `queued`), and pop() ignores them.
            if etype == "command_lifecycle":
                self._lifecycle_seen = True
                if event.get("state") in LIFECYCLE_TERMINAL:
                    with self._outstanding_lock:
                        self._outstanding.pop(event.get("command_uuid"), None)
                elif event.get("state") == "started":
                    self._turn_began()

            if etype == "assistant" and not event.get("parent_tool_use_id"):
                self._note_usage(event.get("message") or {})
            if etype == "result":
                # The window the CLI measures context against, per model.
                for name, row in (event.get("modelUsage") or {}).items():
                    size = (row or {}).get("contextWindow")
                    if isinstance(size, int) and size > 0 and (
                            name == self.model or "window" not in self._sl):
                        self._sl["window"] = size
            if etype == "system" and event.get("subtype") == "init":
                self._turn_began()   # for a CLI with no lifecycle channel
                self.session_id = event.get("session_id")
                self.model = event.get("model")
                self._sl["version"] = event.get("claude_code_version")
                # The CLI shows its statusline from the moment it starts, not
                # from the first answer. Publishing only on `result` left the
                # bar empty for the whole first turn. Off-thread for the same
                # reason `_after_result` is: it runs someone else's script.
                threading.Thread(target=self._publish_statusline,
                                 args=(generation,), daemon=True).start()
            # The CLI's own echo of the mode in force. It moves without being
            # asked -- approving a plan leaves `plan` -- so the pill follows it.
            if etype == "system" and isinstance(event.get("permissionMode"), str):
                if self.broker:
                    self.broker.sync_cli_mode(event["permissionMode"])
            drop_signatures(event)
            self.hub.publish(event)
            if etype == "rate_limit_event":
                self._arm_auto_resume(event.get("rate_limit_info") or {}, generation)
            if etype == "result":
                # Off-thread: the statusline is someone else's script, and the
                # usage/rename control requests wait on THIS reader thread for
                # their replies — doing either here deadlocks the event pump.
                # AFTER the publish above, so the synthetic terminal state it
                # may emit cannot overtake the result it belongs to.
                threading.Thread(target=self._after_result,
                                 args=(event, generation), daemon=True).start()

    def _after_result(self, result: dict, generation: int) -> None:
        """Everything that happens once a turn is finished, on one thread."""
        if generation != self._generation:
            return   # a dead process's turn; start() already emptied the ledger
        # A CLI with no command_lifecycle channel (anything before 2.1.241)
        # never closes its own entries, so the wrapper closes one per result --
        # exactly what it counted before the channel existed -- and SAYS so on
        # that channel, so the window has one code path for both. A CLI that
        # does have it always emits `queued`/`started` before the first result,
        # so this never fires there.
        if not self._lifecycle_seen:
            self._close_one_command()
        try:
            self._title_session(generation)
        except RuntimeError:
            return   # the process went away mid-turn; there is nothing to ask
        self._publish_usage(generation, True)

    def _close_one_command(self) -> None:
        """Close the OLDEST ledger entry ourselves, on the CLI's behalf.

        The legacy contract is one result per message, in order, so the oldest
        open entry is the one this result belongs to -- which is why the ledger
        is insertion-ordered. Taking an arbitrary one closed the message still
        sitting in the CLI's queue and promoted it into the transcript as
        delivered while the CLI still held it. The window keys on the uuid, so
        the closure is published rather than done silently -- it renders
        identically to a real terminal state.
        """
        with self._outstanding_lock:
            command_uuid = next(iter(self._outstanding), None)
            if command_uuid is None:
                return
            self._outstanding.pop(command_uuid, None)
        self.hub.publish({"type": "command_lifecycle", "state": "completed",
                          "command_uuid": command_uuid, "synthetic": True})

    def _title_session(self, generation: int) -> None:
        """Name a fresh session after its first prompt.

        Only after the first result: on a session with no messages yet the CLI
        writes the title nowhere at all and the rename is silently lost
       The ack means nothing either way, so the
        sidebar reads the title back out of the transcript.
        """
        if self._titled or not self._first_prompt:
            return
        self._titled = True
        title = " ".join(self._first_prompt.split())[:TITLE_MAX]
        if title:
            self.control("rename_session", title=title)

    def _publish_usage(self, generation: int, statusline: bool = False) -> None:
        """Real context/cost numbers from the CLI instead of client arithmetic.

        Both requests are free and answer on an idle process. If either is
        missing on an older build the client keeps its own estimate — hence
        every key here is optional. With `statusline`, the machine's own
        statusLine runs as soon as the FAST half has answered (cost, quota),
        and again once the slow half names a context window it lacked.
        """
        try:
            self._publish_usage_inner(generation, statusline)
        except RuntimeError:
            if statusline:     # the process went away; say what we know
                self._publish_statusline(generation)

    @staticmethod
    def context_patch(body: dict) -> dict:
        """A get_context_usage answer as the window's usage patch, {} if it
        names no percentage. The composer bar's context panel draws the same
        numbers the TUI's /context does, category by category; `raw_max` and
        `model` are what let the window follow a running turn between two of
        these answers (render.js noteLiveContext)."""
        if not isinstance(body.get("percentage"), (int, float)):
            return {}
        return {"context": body["percentage"],
                "context_detail": {
                    "total": body.get("totalTokens"),
                    "max": body.get("maxTokens"),
                    "raw_max": body.get("rawMaxTokens"),
                    "model": body.get("model"),
                    "threshold": body.get("autoCompactThreshold")
                    if body.get("isAutoCompactEnabled") else None,
                    "categories": [
                        {k: c.get(k) for k in ("name", "tokens", "color", "kind")}
                        for c in (body.get("categories") or [])
                        if isinstance(c, dict)],
                }}

    def _publish_usage_inner(self, generation: int, statusline: bool) -> None:
        def publish(patch: dict) -> None:
            if patch and generation == self._generation:
                self.hub.publish({"type": "wrapper", "subtype": "usage", **patch})

        # Two requests, published SEPARATELY as each answers -- the renderer
        # merges whatever keys arrive and never erases a good value with a
        # missing one. One patch at the end put them in a queue, and the slow
        # one then took the fast one down with it: get_usage is ~1 s, while
        # get_context_usage after a real turn is tens of seconds (§9), so the
        # cost and quota numbers were lost to a context breakdown that had not
        # come back yet.
        # skip_behaviors: the reply's `behaviors` section is a scan of every
        # transcript touched in seven days, which nothing here reads.
        usage = self.control("get_usage", skip_behaviors=True)
        if usage.get("subtype") == "success":
            body = usage.get("response") or {}
            patch: dict = {}
            cost = (body.get("session") or {}).get("total_cost_usd")
            if isinstance(cost, (int, float)):
                patch["cost"] = cost
            five = (body.get("rate_limits") or {}).get("five_hour") or {}
            if isinstance(five.get("utilization"), (int, float)):
                patch["quota"] = five["utilization"]
            # The whole object for the composer bar's usage panel: 5h, 7d and
            # the per-model weekly windows (`model_scoped`). None on a login
            # with no plan limits, which the panel says rather than hides.
            if "rate_limits" in body:
                patch["limits"] = body["rate_limits"]
            publish(patch)
            if isinstance(body.get("session"), dict):
                self._sl["cost"] = body["session"]
            if isinstance(body.get("rate_limits"), dict):
                self._sl["rate_limits"] = body["rate_limits"]
        if statusline:
            self._publish_statusline(generation)

        # Last, and with a budget of its own: nothing waits on it now.
        context = self.control("get_context_usage", timeout=CONTEXT_USAGE_TIMEOUT)
        if context.get("subtype") == "success":
            body = context.get("response") or {}
            publish(self.context_patch(body))
            size = body.get("maxTokens")
            if statusline and "window" not in self._sl and isinstance(size, int) and size > 0:
                self._sl["window"] = size
                self._publish_statusline(generation)

    def _note_usage(self, message: dict) -> None:
        """One main-thread assistant message: its usage is the context figure,
        and each API request counts once toward the cache ratio. With partial
        messages on, one request arrives as several `assistant` events that
        share an id, so the id is what is counted."""
        usage = message.get("usage")
        if not isinstance(usage, dict):
            return
        self._sl["usage"] = usage
        mid = message.get("id")
        if not mid or mid in self._sl_seen:
            return
        self._sl_seen.add(mid)
        cache = self._sl.setdefault("cache", {"requests": 0, "read": 0, "write": 0, "input": 0})
        cache["requests"] += 1
        cache["read"] += _tokens(usage, "cache_read_input_tokens")
        cache["write"] += _tokens(usage, "cache_creation_input_tokens")
        cache["input"] += _tokens(usage, "input_tokens")

    def _statusline_facts(self) -> dict:
        """Everything statusline_payload() reads, as known right now."""
        info = self.init_info or {}
        models = info.get("models")
        settings: dict = {}
        try:
            reply = self.control("get_settings", timeout=10.0)
            if reply.get("subtype") == "success":
                settings = (reply.get("response") or {}).get("effective") or {}
        except RuntimeError:
            pass
        # Before system/init names it, the model is what the settings resolve
        # to — the one the CLI will run the first turn on.
        model = self.model or resolve_model(settings.get("model"), models)
        here = self.history_cwd
        transcript = transcript_path(here, self.session_id) if self.session_id else None
        facts = {
            "session_id": self.session_id,
            "transcript_path": str(transcript) if transcript else None,
            "cwd": str(here),
            "project_dir": str(self.cwd),
            "model_id": model,
            "model_name": model_display_name(model, models),
            "version": self._sl.get("version"),
            "output_style": settings.get("outputStyle") or info.get("output_style"),
            "effort": settings.get("effortLevel"),
            **{k: self._sl.get(k) for k in ("cost", "window", "rate_limits", "cache")},
            # A resumed process does not re-emit its history: read it back.
            "usage": self._sl.get("usage") or last_main_usage(transcript),
        }
        if self.worktree:
            facts["worktree"] = {"name": self.worktree, "path": str(self.worktree_cwd),
                                 "branch": f"worktree-{self.worktree}",
                                 "original_cwd": str(self.cwd)}
        return facts

    def _publish_statusline(self, generation: int) -> None:
        command = statusline_command()
        if not command or generation != self._generation:
            return
        segments = run_statusline(command, statusline_payload(self._statusline_facts()))
        if segments and generation == self._generation:
            self.hub.publish({"type": "wrapper", "subtype": "statusline",
                              "segments": segments,
                              "text": "".join(s["text"] for s in segments)})

    def _publish_resume_prefill(self, generation: int) -> None:
        """Fill the status bar of a resumed session before its first turn.

        Everything that normally paints it — system/init, result, usage,
        statusline — only arrives once the CLI has processed a message, so a
        resumed session showed a blank bar until the user typed. By now we
        already know the two facts that identify it: session_id (it IS the
        resume id, set in start()) and cwd. Usage and the statusline come
        from _fetch_init_info, as for every spawn.

        The state line's model stays unknown until system/init names it.
        init_info's `models` is the catalogue of what this account CAN use,
        not what this session is on. Only the statusLine SCRIPT gets a model
        before that, resolved from the effective settings the way the CLI
        picks its first turn's model (_statusline_facts).
        """
        if generation != self._generation:
            return
        self.hub.publish({"type": "wrapper", "subtype": "resumed",
                          "session_id": self.session_id, "cwd": str(self.cwd)})
        # Usage and the statusline follow from _fetch_init_info, for every
        # spawn: the bar needs the model catalogue, which only arrives there.

    def _read_stderr(self, proc: subprocess.Popen, generation: int) -> None:
        for line in proc.stderr:
            line = line.rstrip("\n")
            if not line or generation != self._generation:
                continue
            if is_stderr_notice(line):
                # Kept for the console, never drawn: the window paints every
                # stderr line as a red error card.
                if sys.stderr is not None:
                    sys.stderr.write("[claude] " + line + "\n")
                continue
            self.hub.publish({"type": "wrapper", "subtype": "stderr", "line": line})

    def _write_line(self, obj: dict) -> None:
        if not self.proc or not self.proc.stdin or self.proc.poll() is not None:
            raise RuntimeError("claude process is not running")
        # ensure_ascii=False keeps Persian and ZWNJ (U+200C) intact on the wire.
        payload = json.dumps(obj, ensure_ascii=False) + "\n"
        with self._write_lock:
            self.proc.stdin.write(payload)
            self.proc.stdin.flush()

    def send_blocks(self, blocks: list[dict], recap: bool = False) -> str:
        """Send one message; returns the command_uuid the CLI will report on."""
        # The person wrote something: that, not the wait, is what happens next
        # (a /recap is the window's own and does not count).
        if not recap:
            self.cancel_auto_resume()
        if not self._titled and self._first_prompt is None:
            # A `!` line is not a prompt: its tags would become the title.
            self._first_prompt = next(
                (b.get("text") for b in blocks if b.get("type") == "text"
                 and not b.get("text", "").startswith(BASH_INPUT_PREFIX)), None)
        # The uuid is what turns the lifecycle channel ON for this message: the
        # CLI emits no lifecycle events at all for a frame without one, and it
        # validates the format, so uuid4 rather than anything of our own.
        command_uuid = str(uuid.uuid4())
        # Recorded BEFORE the write: a fast result can land while _write_line is
        # still returning, and recording it afterwards would leave the ledger --
        # and therefore the tab -- stuck at "working" forever.
        with self._outstanding_lock:
            self._outstanding[command_uuid] = None
            # Set here rather than by the caller so that ANY ordinary send
            # clears it: a /recap whose answer never arrived would otherwise
            # leave the flag standing and eat the next real reply.
            self._recap_wanted = recap
            # Disarm the silence backstop: the CLI has work again, so whatever
            # quiet the last result armed is no longer evidence of anything.
            self._idle_deadline = 0.0
        try:
            # The uuid goes at the TOP LEVEL of the frame, beside `type` -- not
            # inside `message`. Measured on the wire, 2.1.241.
            self._write_line({"type": "user", "uuid": command_uuid,
                              "message": {"role": "user", "content": blocks}})
        except Exception:
            with self._outstanding_lock:
                self._outstanding.pop(command_uuid, None)
                self._recap_wanted = False   # nothing was sent; nothing to swallow
            raise
        return command_uuid

    def send_text(self, text: str, recap: bool = False) -> str:
        return self.send_blocks([{"type": "text", "text": text}], recap=recap)

    # --- the wait at a usage wall (AUTO_RESUME_*) ---------------------------

    def _arm_auto_resume(self, info: dict, generation: int, asked: bool = False) -> None:
        """A five-hour wall the CLI reported: wait for its reset, then go on.

        Only `rejected` + `five_hour`, like the TUI: a weekly wall or one more
        than a day out is not worth holding a turn open for. A second report
        of the same wall re-arms rather than stacking a second wait.

        With the settings page's «ادامهٔ خودکار» off (wall.autoContinue) nothing
        is armed: the row says so and offers the wait for THIS wall (`asked`,
        the /api/auto_resume "arm" action).
        """
        if info.get("status") != "rejected" or info.get("rateLimitType") != "five_hour":
            return
        reset = info.get("resetsAt")
        if not isinstance(reset, (int, float)) or reset - time.time() > AUTO_RESUME_HORIZON:
            return
        self._wall_info = (info, generation)
        if not asked and load_ui_settings().get("wall.autoContinue", True) is False:
            self.hub.publish({"type": "wrapper", "subtype": "auto_resume",
                              "state": "off", "at": reset})
            return
        fire_at = reset + secrets.SystemRandom().uniform(*AUTO_RESUME_JITTER)
        with self._resume_lock:
            self._resume_seq += 1
            seq = self._resume_seq
            self._resume_armed = True
        self.hub.publish({"type": "wrapper", "subtype": "auto_resume",
                          "state": "armed", "at": reset})
        threading.Thread(target=self._wait_auto_resume, args=(seq, fire_at, generation),
                         daemon=True).start()

    def _wait_auto_resume(self, seq: int, fire_at: float, generation: int) -> None:
        last = time.time()
        while True:
            time.sleep(min(AUTO_RESUME_TICK, max(0.5, fire_at - time.time())))
            if seq != self._resume_seq or generation != self._generation:
                return                       # cancelled, re-armed, or a new process
            now = time.time()
            gap, last = now - last, now
            if now < fire_at:
                continue
            with self._resume_lock:
                if seq != self._resume_seq:
                    return
                self._resume_seq += 1
                self._resume_armed = False
            if gap > AUTO_RESUME_TICK + AUTO_RESUME_GRACE:
                # Slept through it. Sending now would start work the person is
                # not there to see begin; the window asks instead.
                self.hub.publish({"type": "wrapper", "subtype": "auto_resume",
                                  "state": "stale"})
                return
            if self.alive():
                self.resume_now()
            return

    def resume_now(self, account: str | None = None) -> str:
        """Send the TUI's continuation prompt. The armed wait, if any, ends.
        ACCOUNT: the one this goes on after a switch at the wall, for the row."""
        with self._resume_lock:
            self._resume_seq += 1
            self._resume_armed = False
        command_uuid = self.send_text(AUTO_RESUME_PROMPT)
        # The window's user_echo for a message nobody typed: it carries the
        # ledger uuid (so the turn shows as working and the stop button stops
        # it) and no text (so no bubble).
        self.hub.publish({"type": "wrapper", "subtype": "auto_resume", "state": "fired",
                          "uuid": command_uuid,
                          **({"account": account} if account else {})})
        return command_uuid

    def arm_last_wall(self) -> bool:
        """«بعد از ریست ادامه بده» on an "off" row: wait out the wall it names.
        False when there is no such wall, or it belonged to an older process."""
        info, generation = getattr(self, "_wall_info", None) or ({}, -1)
        if generation != self._generation or not info:
            return False
        reset = info.get("resetsAt")
        if not isinstance(reset, (int, float)) or reset < time.time() - 3600:
            return False
        self._arm_auto_resume(info, generation, asked=True)
        return self._resume_armed

    @property
    def at_wall(self) -> bool:
        """Waiting out a usage wall (an armed auto-resume)."""
        return self._resume_armed

    def cancel_auto_resume(self, quiet: bool = False) -> bool:
        """End a pending wait. False when there was none (nothing published)."""
        with self._resume_lock:
            was = self._resume_armed
            self._resume_seq += 1
            self._resume_armed = False
        if was and not quiet:
            self.hub.publish({"type": "wrapper", "subtype": "auto_resume",
                              "state": "cancelled"})
        return was

    def park_context(self, text: str) -> None:
        """Hold text until the next message carries it (see _context_blocks)."""
        if not text:
            return
        with self._context_lock:
            self._context_blocks.append(text)

    def take_context(self) -> list[str]:
        with self._context_lock:
            parked, self._context_blocks = self._context_blocks, []
            return parked

    def request_recap(self) -> bool:
        """Ask the CLI for its own one-line session recap.

        `/recap` is a LOCAL command (`supportsNonInteractive: true`, measured on
        2.1.235): it answers over this same pipe as a synthetic assistant
        message plus a result, is never written to the transcript, and on an
        empty session refuses for free with "Nothing to recap yet". It is not
        free otherwise -- it re-reads the conversation and generates a line --
        which is why the CLI itself only fires it when the user has been away.

        Refused while a turn is running: the reader tells a recap from a real
        answer by a flag, and two in flight at once would cross the wires.
        """
        if self.busy or self._recap_wanted:
            return False
        self._recap_uuid = self.send_text("/recap", recap=True)
        return True

    def control(self, subtype: str, timeout: float = CONTROL_TIMEOUT,
                wait: bool = True, **params) -> dict:
        """Send one control_request and (optionally) wait for its response.

        Unknown subtypes come back as {"subtype": "error", "error": "Unsupported
        control request subtype: X"} rather than failing silently -- that clean
        error is the feature-detection branch. Never gate on a CLI version.
        """
        request_id, slot = self._send_control(subtype, wait, params)
        if slot is None:
            return {}
        return self._await_control(subtype, request_id, slot, timeout)

    def _send_control(self, subtype: str, wait: bool,
                      params: dict) -> tuple[str, dict | None]:
        """Write one control_request; returns its id and (if waiting) its slot.

        Split out of control() so a caller can send on ITS OWN thread and wait
        on another -- interrupt() must, because the reply arrives on the reader
        thread and the HTTP handler may not sit on it (see _settle_interrupt).
        """
        slot = {"event": threading.Event(), "response": None} if wait else None
        # The counter mints the request_id, so it belongs under the same lock as
        # the pending table: spawn already fires initialize/get_settings/usage
        # concurrently, and two callers reading the same seq would produce one
        # id for two waiters -- the reply then resolves whichever it finds and
        # the other waits out its timeout for an answer that already arrived.
        with self._pending_lock:
            self._control_seq += 1
            request_id = f"pcg-{subtype}-{self._control_seq}"
            if slot is not None:
                self._pending[request_id] = slot
        try:
            self._write_line({
                "type": "control_request",
                "request_id": request_id,
                "request": {"subtype": subtype, **params},
            })
        except Exception:
            with self._pending_lock:
                self._pending.pop(request_id, None)
            raise
        return request_id, slot

    def _await_control(self, subtype: str, request_id: str, slot: dict,
                       timeout: float) -> dict:
        if not slot["event"].wait(timeout):
            with self._pending_lock:
                self._pending.pop(request_id, None)
            return {"subtype": "error", "error": f"{subtype}: timed out"}
        return slot["response"] or {}

    def interrupt(self) -> None:
        """Stop the current turn without killing the process (B-9.10).

        Verified: the CLI answers with control_response subtype "success" and
        ends the turn as result/error_during_execution with terminal_reason
        "aborted_streaming". The process stays alive, so the session — and
        therefore the conversation — survives. Do not kill instead.

        Fire-and-forget for the CALLER: the receipt is read on a thread of its
        own and the turn's own result event is still the real signal, so the
        HTTP response never waits on either.
        """
        # `cancel_queued` FALSE, matching the CLI's own Esc: the interrupt
        # aborts the turn that is RUNNING, and queued messages survive to run
        # next -- "queued commands survive the interrupt", the CLI's own docs
        # (wiki/cli-stream-json-findings.md, "The message queue"). This build
        # sent True from 2026-08-24 to 2026-08-31 because a surviving queue
        # then ran with no spinner and no way out; the uuid ledger closed that
        # hole (still_queued rows keep the window busy, `started` promotes
        # them), so True had become parity debt: the TUI's Esc keeps the queue,
        # this window's stop drained it. The strip's per-row X
        # (/api/queue/cancel) is the queue-cancel now; stop is not one.
        #
        # Sent even when we believe nothing is running. The ledger is our
        # bookkeeping, not the CLI's, and a stop button that quietly declines to
        # send because OUR view drifted is the failure the user reported --
        # pressing it twice is exactly what happens when the first press looked
        # like nothing. The CLI answers an interrupt it has no turn for with a
        # plain `success`, so the cost of being wrong here is one line on a pipe.
        # Stop also ends a wait at the usage wall (the TUI's Esc does).
        self.cancel_auto_resume()
        request_id, slot = self._send_control("interrupt", True,
                                              {"cancel_queued": False})
        # Off-thread on purpose: the answer is delivered BY the reader thread,
        # so waiting on this one would deadlock the event pump, and the HTTP
        # handler must not sit on it either.
        threading.Thread(target=self._settle_interrupt,
                         args=(request_id, slot, self._generation),
                         daemon=True).start()
        # Whatever a pending /recap was waiting for is not coming; a flag left
        # standing would refuse the next recap and (until the next ordinary
        # send reset it) swallow an answer.
        self._recap_wanted = False
        # ONE path, busy or not, and the ledger is NOT emptied here: the receipt
        # says which uuids the CLI actually cancelled, and the ones it lists as
        # still queued will run and report for themselves. What covers the rest
        # -- no receipt at all, an older CLI, the running command's terminal
        # state (unmeasured, so never assumed) -- is SILENCE, which also answers
        # the "we already knew nothing was running" case, since a CLI with
        # nothing to do is exactly the one that stays quiet.
        # Under the lock: send_blocks() disarms it there, and an unlocked arm
        # here could land after a concurrent send had already cancelled it.
        with self._outstanding_lock:
            self._idle_deadline = time.monotonic() + IDLE_SYNC_SECONDS
        self._arm_idle_sync(IDLE_SYNC_SECONDS)

    def cancel_queued(self, message_uuid: str) -> bool:
        """Drop ONE pending message from the CLI's command queue, by uuid.

        `cancel_async_message` is documented as a no-op for a message already
        dequeued for execution, and answers {"cancelled": false} for it -- which
        is the whole protocol the window needs: false means that message is
        running and its own `started` will report it, so the row it belongs to
        must stay. Measured free for a uuid that was never enqueued
        (wiki/cli-stream-json-findings.md, probe_queue.py).

        A true answer closes our ledger entry and SAYS so on the lifecycle
        channel, exactly as _settle_interrupt does: the window keys its status
        line on these uuids, so a cancellation nobody publishes would leave it
        working forever. Whether the CLI also emits its own `cancelled` for the
        uuid is unmeasured and does not matter -- discarding an entry that is
        already gone is a no-op here and in the window.
        """
        reply = self.control("cancel_async_message",
                             timeout=CANCEL_QUEUED_TIMEOUT,
                             message_uuid=message_uuid)
        if reply.get("subtype") != "success":
            return False
        if not (reply.get("response") or {}).get("cancelled"):
            return False
        with self._outstanding_lock:
            ours = message_uuid in self._outstanding
            self._outstanding.pop(message_uuid, None)
        if ours:
            self.hub.publish({"type": "command_lifecycle", "state": "cancelled",
                              "command_uuid": message_uuid, "synthetic": True})
        return True

    def _settle_interrupt(self, request_id: str, slot: dict,
                          generation: int) -> None:
        """Close the ledger entries the interrupt's receipt says were cancelled.

        The receipt (`interrupt_receipt_v1`) carries `cancelled[]` and
        `still_queued[]`. Only the first list is acted on: a still-queued
        command WILL run and report its own terminal state, and clearing it here
        was the defect -- the window settled its status line while a message it
        had sent was still on its way to an answer.

        Idempotent by construction: the CLI may also emit its own `cancelled`
        lifecycle for these uuids, and discarding one that is already gone is a
        no-op both here and in the window (render.js ignores a uuid it never
        sent). No receipt, or one this build does not answer, is not an error --
        the silence backstop in _sync_idle() settles exactly as it did before.
        """
        receipt = self._await_control("interrupt", request_id, slot,
                                      INTERRUPT_RECEIPT_TIMEOUT)
        if generation != self._generation:
            return   # a dead process's ledger; start()/cli exit emptied it
        cancelled = (receipt.get("response") or {}).get("cancelled")
        if receipt.get("subtype") != "success" or not isinstance(cancelled, list):
            return
        for command_uuid in cancelled:
            with self._outstanding_lock:
                if command_uuid not in self._outstanding:
                    continue        # already closed, or never ours
                self._outstanding.pop(command_uuid, None)
            # Published, not dropped: the window keys its own status line on
            # these uuids (the _close_one_command precedent) and a synthetic
            # terminal state renders identically to a real one.
            self.hub.publish({"type": "command_lifecycle", "state": "cancelled",
                              "command_uuid": command_uuid, "synthetic": True})

    def _arm_idle_sync(self, delay: float) -> None:
        timer = threading.Timer(delay, self._sync_idle, (self._generation,))
        timer.daemon = True   # never hold the process open for this
        timer.start()

    def _turn_began(self) -> None:
        """A turn STARTED: silence stops being evidence, so stop watching it.

        The watchdog is armed by a `result` and by an interrupt, and until
        2026-10-06 only send_blocks() disarmed it -- which covers a message
        sent AFTER the result and nothing else. A message sent while a turn was
        running (queued, or kept alive across a stop: `cancel_queued` is false)
        starts with the watchdog its predecessor's result armed still live, and
        the first tool call that ran quiet for five seconds cleared the ledger
        under it: the window dropped its working line and its stop button with
        the turn still running, for the rest of that turn. Reported from a
        session that sent mid-turn and pressed stop as a habit, with tool calls
        running for minutes.

        `started` on the lifecycle channel is the CLI saying it has work; a
        `system/init` says the same for a build that has no such channel. The
        turn this opens ends in a `result`, which arms the watchdog again.

        Residual, accepted: a stop pressed in the instant before one of these
        two lines arrives is disarmed by it, and then relies on the aborted
        `result` to re-arm -- which every measured stop has produced.
        """
        with self._outstanding_lock:
            self._idle_deadline = 0.0

    def _touch_idle(self) -> None:
        """Any byte from the CLI means it is alive: push the deadline out.

        Cheap on purpose -- this runs once per stdout line. Re-arming a real
        timer per event would be one thread per event; the timer already out
        re-arms itself once, for whatever is left (see _sync_idle).

        Under the lock, like every other read or write of the deadline: it is
        uncontended, and once per stdout line is not a cost worth a race with
        the timer thread that reads-then-clears it.
        """
        with self._outstanding_lock:
            if self._idle_deadline:
                self._idle_deadline = time.monotonic() + IDLE_SYNC_SECONDS

    def _sync_idle(self, generation: int) -> None:
        """Tell every window this conversation has nothing in flight.

        The window keys its status line on the same uuid ledger this class
        keeps, so anything that loses a terminal state strands it at "working"
        forever -- an interrupt the CLI answered with silence, a turn that
        failed by throwing, a reader thread that died mid-batch. This is the
        wrapper saying what only it can know.

        Two guards, each for a race that would produce a visible defect:

        - a deadline still in the FUTURE means the CLI has spoken since the
          arming, so it is alive and its own events will do the cleanup. Wait
          out the rest of the silence rather than firing mid-stream, which would
          null the streaming bubble and drop the pulse and the stop button while
          output was still printing.
        - a ZERO deadline means nobody is waiting. That dedupes the second timer
          left over by a second press of stop, and it is how send_blocks()
          cancels a sync whose window elapsed just as a message went out --
          under the SAME lock this reads it, so there is no gap left.

        There is a THIRD guard, and it is the one that made silence an unsafe
        proof on its own: a `can_use_tool` request the user has not answered yet
        is the CLI BLOCKED, not the CLI idle -- it says nothing on stdout for as
        long as the dialog is up, so the deadline expires mid-turn and the ledger
        gets cleared under a running turn. The broker is the only side that knows,
        so the deadline is pushed out for as long as it has anyone waiting.

        The residual this leaves is a model that stalls for more than five
        seconds between stream events with NO permission pending, which is
        accepted: it settles the window early, and both halves of that are
        harmless now -- a queued row is handed back to the composer rather than
        lost (render.js clearQueued), and the settle buys no /recap, so it cannot
        eat the answer that is still coming.

        The ledger is then EMPTIED rather than consulted: it is armed only by an
        interrupt or by a `result`, and after either of those a CLI that still
        had work would be talking. Silence is the evidence. Idempotent -- the
        renderer's handler is a no-op on a window that has already settled, so
        the ordinary fire five seconds after a finished turn costs nothing.
        """
        if generation != self._generation:
            return
        with self._outstanding_lock:
            deadline = self._idle_deadline
            if not deadline:
                return
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                if self.broker and self.broker.has_pending():
                    # Blocked on the user, not idle. Re-arm for a full window:
                    # the answer is the event that makes the CLI speak again.
                    self._idle_deadline = time.monotonic() + IDLE_SYNC_SECONDS
                    remaining = IDLE_SYNC_SECONDS
                else:
                    self._idle_deadline = 0.0
                    self._outstanding.clear()
                    self.hub.publish({"type": "wrapper", "subtype": "idle_sync"})
                    if self.respawn_when_idle:
                        threading.Thread(target=self.respawn, daemon=True).start()
                    return
        self._arm_idle_sync(remaining)

    def _answer_control_request(self, event: dict, generation: int) -> None:
        """Answer a control_request the CLI sent US.

        Only `can_use_tool` today: the approval path enabled by
        --permission-prompt-tool stdio. The request_id is a CLI-generated UUID
        and must be echoed verbatim -- do not substitute our own counter.
        """
        request = event.get("request") or {}
        request_id = event.get("request_id")
        subtype = request.get("subtype")

        if subtype != "can_use_tool":
            # Unknown inbound request. Refuse explicitly rather than hanging
            # the CLI, and surface it so the drift is visible.
            self.hub.publish({"type": "wrapper", "subtype": "stderr",
                              "line": f"unhandled inbound control_request: {subtype}"})
            self._reply_control(request_id, {
                "subtype": "error",
                "error": f"unsupported inbound subtype: {subtype}",
            })
            return

        tool_name = request.get("tool_name") or "?"
        tool_input = request.get("input") or {}
        if self.broker is None:
            answer = {"decision": "deny", "reason": "no broker"}
        else:
            answer = self.broker.request(
                tool_name=tool_name,
                tool_input=tool_input,
                tool_use_id=request.get("tool_use_id"),
                display_name=request.get("display_name"),
                description=request.get("description"),
                suggestions=request.get("permission_suggestions") or [],
                cli_request_id=request_id,
                guard_reason=classifier_reason(request),
            )

        if generation != self._generation:
            return   # session restarted while the user was deciding
        if answer.get("withdrawn"):
            return   # the CLI cancelled it, or its process/tab is gone

        if answer.get("decision") == "allow":
            updated = dict(tool_input)
            # The one place an AskUserQuestion answer can travel. Absent for
            # every other tool, so the input goes back byte-identical.
            if isinstance(answer.get("answers"), dict):
                updated["answers"] = answer["answers"]
            body = {"behavior": "allow", "updatedInput": updated}
        else:
            body = {"behavior": "deny",
                    "message": answer.get("reason") or "denied by the user",
                    "interrupt": False}
        self._reply_control(request_id, {"subtype": "success", "response": body})

    def _reply_control(self, request_id: str | None, response: dict) -> None:
        try:
            self._write_line({"type": "control_response",
                              "response": {"request_id": request_id, **response}})
        except Exception as exc:
            self.hub.publish({"type": "wrapper", "subtype": "stderr",
                              "line": f"control_response failed: {exc}"})

    def _fetch_init_info(self, generation: int) -> None:
        """Ask the CLI what it can do, at spawn, before any user message.

        The `system/init` EVENT only arrives after the first turn, which is why
        a fresh window used to show an empty slash popup. This control request
        answers immediately and costs no turn, and its command list is richer
        (descriptions + argument hints). See wiki/control-protocol.md.
        """
        try:
            # promptSuggestions: a `prompt_suggestion` event after a turn
            # (wiki/cli-stream-json-findings.md). In this request and not as
            # --prompt-suggestions, because an older CLI ignores a field it
            # does not know and refuses to start on a flag it does not know.
            response = self.control(
                "initialize", timeout=20.0,
                promptSuggestions=load_ui_settings().get("composer.suggest", True))
        except Exception as exc:
            self.hub.publish({"type": "wrapper", "subtype": "stderr",
                              "line": f"initialize failed: {exc}"})
            return
        info = response.get("response") if response.get("subtype") == "success" else None
        if not info or generation != self._generation:
            return
        # Not the CLI's: the Persian labels for its styles, re-read at every
        # spawn so an edited file shows up with the next conversation.
        info = {**info, "output_style_labels": load_style_labels()}
        self.init_info = info
        self.hub.publish({"type": "wrapper", "subtype": "init_info", "info": info})
        # The TUI draws its statusline from the moment it starts, not after
        # the first answer — so the bar runs here, for a fresh session too,
        # now that the model catalogue it resolves names from is in hand.
        threading.Thread(target=self._publish_usage, args=(generation, True),
                         daemon=True).start()
        # Publish the (reset) posture on the same path, so a window that opens
        # or reconnects later gets it out of Hub history instead of guessing.
        if self.broker:
            self.broker.publish_posture()
        # Which model the FIRST turn will run on: the settings' own, resolved
        # against the catalogue (the same rule the statusLine payload uses).
        # Without it the chip named models[0] -- «Default», Opus -- on a
        # machine whose settings.json said "fable[1m]", until system/init
        # corrected it one paid turn later (measured 2026-10-06).
        try:
            reply = self.control("get_settings", timeout=10.0)
        except RuntimeError:
            return   # the process went away; nothing to report
        effective = ((reply.get("response") or {}).get("effective") or {})             if reply.get("subtype") == "success" else {}
        model = resolve_model(effective.get("model"), info.get("models"))
        if model and generation == self._generation:
            self.hub.publish({"type": "wrapper", "subtype": "model", "model": model})
        # effective.effortLevel is NOT the level in force any more (see
        # _effort_state): publish_effort reads `applied` itself.
        self.publish_effort()
        # Last, on this same thread: an /add-dir respawn's own choices land
        # after the defaults above, so the chips end on what is in force.
        if self._carry:
            self._apply_carry(generation)

    # --- reasoning effort ---------------------------------------------------
    #
    # `initialize` advertises supportedEffortLevels PER MODEL, but there is no
    # set_effort control subtype on this build -- the only route is
    # apply_flag_settings, whose ack is an empty object and means nothing
    # (measured: a garbage level acks "success" and changes nothing).
    #
    # The honest read-back is get_settings().response.effective.effortLevel:
    #
    #   sources[0]  the user's real ~/.claude/settings.json  -- never written
    #   sources[1]  a session-scoped overlay apply_flag_settings creates
    #   applied     the last level REQUESTED, not the one in force
    #   effective   the merged truth
    #
    # This matters because the two lists disagree: models advertise five levels
    # including "max", while the settings schema is a four-value enum
    # (low/medium/high/xhigh) that silently drops anything else and falls back
    # to the user's own value. So "max" is offered by the CLI and refused by the
    # CLI. Never report success from the ack -- only from effective.

    # 2.1.294 (measured 2026-10-09) moved the truth. get_settings now carries
    # `applied` = {model, effort, ultracode, ultracodeAvailable, ...}, computed
    # rather than echoed: a garbage level leaves applied.effort unchanged, "max"
    # lands there, and Haiku 4.5 reports effort None. effective.effortLevel is
    # the SETTINGS merge and stays "high" through a max or an ultracode -- it was
    # the right field on 2.1.223 and is the wrong one now. Read `applied`, fall
    # back to `effective` on a build without it.
    #
    # ULTRACODE («اولترا») is the CLI's sixth effort stop: apply_flag_settings
    # {"effortLevel": "ultracode"} turns on xhigh plus standing workflow
    # orchestration (applied.effort "xhigh", applied.ultracode true). Any other
    # level turns it back off. applied.ultracodeAvailable is per model (false on
    # Haiku 4.5) and decides whether the stop is offered at all.

    def _effort_state(self) -> tuple[str | None, bool]:
        """(the level in force, with "ultracode" for ultracode; available?)"""
        response = self.control("get_settings", timeout=10.0)
        if response.get("subtype") != "success":
            return None, False
        body = response.get("response") or {}
        applied = body.get("applied")
        if isinstance(applied, dict):
            if applied.get("ultracode") is True:
                return "ultracode", True
            level = applied.get("effort")
            return (level if isinstance(level, str) else None,
                    applied.get("ultracodeAvailable") is True)
        level = (body.get("effective") or {}).get("effortLevel")
        return (level if isinstance(level, str) else None), False

    def effort(self) -> str | None:
        return self._effort_state()[0]

    def set_effort(self, level: str) -> str | None:
        """Apply a level and return what is ACTUALLY in force afterwards.

        The caller compares: a returned level that is not the requested one
        means the CLI refused it, quietly, with a cheerful success.
        """
        settings: dict = {"effortLevel": level}
        if level != "ultracode":
            settings["ultracode"] = False
        self.control("apply_flag_settings", timeout=10.0, settings=settings)
        return self.effort()

    def publish_effort(self, level: str | None = None) -> None:
        try:
            current, available = self._effort_state()
        except RuntimeError:
            return   # the process went away; nothing to report
        current = level if level is not None else current
        # Published with no level too: a model that takes none (Haiku 4.5)
        # still has to retract the ultracode stop the last one offered.
        self.hub.publish({"type": "wrapper", "subtype": "effort",
                          "effort": current, "ultracode_available": available})

    # --- output style -------------------------------------------------------
    #
    # Same route as effort -- apply_flag_settings, ack still an empty object --
    # with one difference measured 2026-08-08 on 2.1.223: `outputStyle` has no
    # schema behind it at all. "nonsense-style" is accepted, lands in
    # effective.outputStyle, AND is echoed back by a second `initialize`. So
    # unlike effortLevel there is no refusal to detect, and the read-back cannot
    # vet a name. The guard goes at the door instead: only a style the CLI
    # itself advertised in initialize.available_output_styles gets through
    # (see the /api/output-style handler).
    #
    # There is no set_output_style control subtype -- probed, "Unsupported
    # control request subtype" -- and the CLI's own /output-style command writes
    # the user's real settings.json, which this wrapper never does.

    def output_style(self) -> str | None:
        response = self.control("get_settings", timeout=10.0)
        if response.get("subtype") == "success":
            effective = ((response.get("response") or {}).get("effective") or {})
            name = effective.get("outputStyle")
            if isinstance(name, str):
                return name
        # Nothing applied on this process yet, so the settings overlay is empty
        # and the spawn-time value is the truth.
        name = (self.init_info or {}).get("output_style")
        return name if isinstance(name, str) else None

    def set_output_style(self, name: str) -> str | None:
        self.control("apply_flag_settings", timeout=10.0,
                     settings={"outputStyle": name})
        return self.output_style()

    def publish_output_style(self, name: str | None = None) -> None:
        """Fired after a change only: init_info already carries the spawn value.

        A window that reloads replays Hub history, where this lands *after* the
        init_info that named the old style -- so the chip repaints to the new
        one rather than to the stale spawn value.
        """
        try:
            current = name if name is not None else self.output_style()
        except RuntimeError:
            return   # the process went away; nothing to report
        if current:
            self.hub.publish({"type": "wrapper", "subtype": "output_style",
                              "style": current})

    def stop(self) -> None:
        if not self.proc or self.proc.poll() is not None:
            return
        try:
            if self.proc.stdin:
                self.proc.stdin.close()
        except OSError:
            pass
        try:
            self.proc.terminate()
            self.proc.wait(timeout=5)
        except (subprocess.TimeoutExpired, OSError):
            self.proc.kill()


# --- tabs ----------------------------------------------------------------
#
# N concurrent conversations, keyed by a wrapper-minted uuid4. NOT by the CLI's
# session_id: that is None until the first turn completes (wiki/cli-stream-json
# -findings.md), so it cannot be the routing key for a tab the user just opened.

# ponytail: arbitrary ceiling, raise if RAM allows. Each tab is a real `claude`
# process.
MAX_TABS = 6

# ThreadingHTTPServer answers every request on its own thread, so the tab
# registry is shared mutable state: two windows (or a double-click) reaching
# /api/project/open at once both read len(sessions) < MAX_TABS and both spawn,
# and an unguarded `active = tab` lets the second spawn steal the first one
# mid-flight. Every mutation of `Handler.sessions` / `Handler.active` takes this
# -- same pattern as _STORE_LOCK above. Held only around the dict work: the
# spawn itself happens outside it, on a slot already reserved.
_SESSIONS_LOCK = threading.Lock()


def tab_running(sessions: dict[str, ClaudeSession], session_id: str) -> str | None:
    """The tab whose LIVE process owns `session_id`, or None.

    One rule, three callers: /api/session/resume ADOPTS that tab instead of
    starting a second CLI on the same transcript (two processes appending to
    one .jsonl is corruption), /api/session/delete refuses to unlink it, and
    /api/agents reads its spawned_at. A dead tab does not count -- its process
    is not writing anything any more.
    """
    if not session_id:
        return None
    for tab, session in list(sessions.items()):
        if session.session_id == session_id and session.alive():
            return tab
    return None


def respond_permission(sessions: dict[str, ClaudeSession], request_id: str,
                       decision: str, remember: bool, tool_name: str | None,
                       answers: dict | None, feedback: str | None = None) -> bool:
    """Hand an answer to whichever tab's broker is holding `request_id`.

    Scanned rather than routed: request ids are uuid4, so the window does not
    have to tell us which tab it answered for, and a stale dialog from a closed
    tab simply finds no holder and reports False.
    """
    for session in list(sessions.values()):
        broker = session.broker
        if broker is not None and broker.respond(request_id, decision, remember,
                                                 tool_name, answers, feedback):
            return True
    return False


def stop_all(sessions: dict[str, ClaudeSession]) -> None:
    """The window closed -> every tab dies. Unchanged product semantics from
    the single-session server, now plural."""
    for session in list(sessions.values()):
        session.stop()


# --- open conversations survive a relaunch (terminal edition, desktop) -------
#
# Closing the window still stops every `claude` (idle_watchdog): nothing keeps
# running unseen. What survives is the LIST -- which conversations were open,
# in which folder, under which tab id -- plus the window's layout blob, and the
# next launch resumes each one with --resume. Kept by the server because the
# page origin changes every run (random port), so no browser store outlives
# a relaunch (static-terminal/js/prefs.js PREFS_STORE). wiki/restore-tabs.md.
#
# Set in main(): terminal edition, a real window, not --serve (which outlives
# every window anyway), or --restore for a gate with a throwaway state dir.
RESTORE = False
RESTORE_SAVE_EVERY = 2.0
_RESTORE_LOCK = threading.Lock()
_restore_written: str | None = None
_restore_final = False
_restore_pending = False


def restore_file() -> Path:
    # servers.state_dir()'s folder, and its PCG_STATE_DIR override for gates.
    if os.environ.get("PCG_STATE_DIR"):
        return Path(os.environ["PCG_STATE_DIR"]) / "open-tabs.json"
    base = os.environ.get("APPDATA")
    return (Path(base) if base else Path.home() / ".config") / "persian-claude" / "open-tabs.json"


def _pid_alive(pid: int) -> bool:
    """Is PID a running process? Never os.kill(pid, 0): on Windows that is
    TerminateProcess."""
    if not isinstance(pid, int) or pid <= 0 or pid == os.getpid():
        return False
    if os.name != "nt":
        try:
            os.kill(pid, 0)
            return True
        except PermissionError:
            return True
        except OSError:
            return False
    import ctypes
    kernel = ctypes.windll.kernel32
    handle = kernel.OpenProcess(0x1000, False, pid)   # QUERY_LIMITED_INFORMATION
    if not handle:
        return False
    try:
        code = ctypes.c_ulong()
        return bool(kernel.GetExitCodeProcess(handle, ctypes.byref(code))) and code.value == 259
    finally:
        kernel.CloseHandle(handle)


def load_restore() -> dict:
    try:
        raw = json.loads(restore_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return raw if isinstance(raw, dict) else {}


def restore_snapshot(owner: bool = True) -> dict:
    with _SESSIONS_LOCK:
        items = list(Handler.sessions.items())
        active = Handler.active
    return {
        "v": 1,
        # Who holds these conversations right now: a second window launched
        # meanwhile must not resume the same transcripts (two processes on one
        # .jsonl is corruption -- tab_running) nor overwrite this list.
        "pid": os.getpid() if owner else None,
        "active": active,
        "tabs": [{"tab": tab, "session_id": s.session_id, "cwd": str(s.cwd),
                  "worktree": s.worktree} for tab, s in items],
        "layout": Handler.layout,
    }


def save_restore(owner: bool = True) -> None:
    """Write the list when it changed. Called on a timer rather than from every
    place a tab or its session id changes (open, close, system/init, /branch):
    one writer, nothing to forget, and a PC switched off mid-session loses at
    most RESTORE_SAVE_EVERY of it."""
    global _restore_written, _restore_final
    data = json.dumps(restore_snapshot(owner), ensure_ascii=False)
    with _RESTORE_LOCK:
        # After the last write (owner=False, at shutdown) the timer must not
        # put this pid back: the next launch would think the list is held.
        if _restore_final or data == _restore_written:
            return
        _restore_final = not owner
        path = restore_file()
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(data, encoding="utf-8")
            os.replace(tmp, path)
            _restore_written = data
        except OSError:
            pass   # a read-only profile costs the memory, never the window


def restore_saver() -> None:
    while True:
        time.sleep(RESTORE_SAVE_EVERY)
        save_restore()


def restore_tabs(wait: bool = False) -> int:
    """Reopen what the last run left open. Returns how many came back.

    The list's owner still alive is usually the window closed a moment ago:
    its server notices the dropped SSE at the next heartbeat and leaves
    IDLE_SHUTDOWN_SECONDS later. With WAIT, give it that long to exit and
    write its last list; two heartbeats, because the first write to a dropped
    socket can still succeed (28 s measured against the old 30 s limit, and
    past it now and then: the window then came back with nothing open). Still alive after that, it is a second window that
    really is open: it keeps the list and RESTORE goes off for this run."""
    global RESTORE
    saved = load_restore()
    deadline = time.time() + 2 * SSE_HEARTBEAT_SECONDS + IDLE_SHUTDOWN_SECONDS + 5
    while _pid_alive(saved.get("pid")):
        if not wait or time.time() > deadline:
            RESTORE = False
            return 0
        time.sleep(0.25)
        saved = load_restore()
    layout = saved.get("layout")
    Handler.layout = layout if isinstance(layout, dict) else None
    opened = 0
    for entry in (saved.get("tabs") or [])[:MAX_TABS]:
        if not isinstance(entry, dict):
            continue
        cwd = Path(str(entry.get("cwd") or ""))
        if not entry.get("cwd") or not cwd.is_dir():
            continue   # the folder was moved or deleted since
        worktree = entry.get("worktree") if isinstance(entry.get("worktree"), str) else None
        sid = entry.get("session_id") if isinstance(entry.get("session_id"), str) else None
        if sid and transcript_path(worktree_path(cwd, worktree) if worktree else cwd,
                                   sid) is None:
            continue   # deleted from the sidebar: --resume would only fail
        if sid and tab_running(Handler.sessions, sid):
            continue   # reopened by hand while this waited (restore_boot)
        tab = entry.get("tab") if isinstance(entry.get("tab"), str) else None
        # A conversation that never had a turn has no session id: it comes
        # back as a fresh one in the same folder, which is all it ever was.
        if Handler.open_tab(cwd, resume_id=sid, worktree=worktree, tab_id=tab):
            opened += 1
    active = saved.get("active")
    if opened and isinstance(active, str):
        Handler.activate_tab(active)
    return opened


def restore_boot(wait: bool) -> None:
    global _restore_pending
    try:
        restore_tabs(wait)
    finally:
        _restore_pending = False
    if RESTORE:   # still the owner (restore_tabs clears it otherwise)
        save_restore()
        threading.Thread(target=restore_saver, daemon=True).start()


# One base64 image at MAX_IMAGE_BYTES is ~6.7 MB of JSON; 8 MiB is that with
# room to spare and still far below anything worth worrying about locally.
MAX_BODY_BYTES = 8 * 1024 * 1024


class BodyTooLarge(Exception):
    """A POST whose Content-Length is past MAX_BODY_BYTES -> 413."""


class Handler(BaseHTTPRequestHandler):
    server_version = "PersianClaudeGUI/0.1"
    protocol_version = "HTTP/1.1"

    # Injected by serve().
    token: str = ""
    hub: Hub
    claude_bin: str = ""
    login: "LoginFlow | None" = None
    # Open conversations, insertion-ordered (that is the tab strip's order), and
    # which one an endpoint means when it is given no `tab`.
    sessions: dict[str, ClaudeSession] = {}
    active: str = ""
    # The terminal window's layout blob (split, cell -> tab, dividers), kept
    # for the next launch when RESTORE is on. Opaque here.
    layout: dict | None = None

    # --- tabs ----------------------------------------------------------

    @classmethod
    def open_tab(cls, cwd: Path, resume_id: str | None = None,
                 fork_id: str | None = None,
                 worktree: str | None = None,
                 fork_at: str | None = None,
                 tab_id: str | None = None) -> str | None:
        """Spawn one more conversation and make it active, or None at the cap.

        The boot tab comes through here too, so there is one spawn path rather
        than a second one in serve() that drifts -- and the MAX_TABS check
        lives HERE, with the assignment it guards. Checked by the caller it
        raced every other request thread: two callers both saw room and both
        spawned, and the seventh `claude` process was already running by the
        time anything noticed.
        """
        # TAB_ID: a restored tab keeps last run's id, so the saved layout's
        # cell -> tab map still names it.
        tab = tab_id if tab_id and re.fullmatch(r"[0-9a-f]{32}", tab_id) \
            and tab_id not in cls.sessions else uuid.uuid4().hex
        view = TabHub(cls.hub, tab)
        session = ClaudeSession(cwd=cwd, hub=view, claude_bin=cls.claude_bin,
                                broker=PermissionBroker(view), worktree=worktree)
        with _SESSIONS_LOCK:
            if len(cls.sessions) >= MAX_TABS:
                return None
            # The slot is reserved here; start() spawns outside the lock, so a
            # slow CLI launch cannot block the other tabs' endpoints.
            cls.sessions[tab] = session
            cls.active = tab
        session.start(resume_id=resume_id, fork_id=fork_id, fork_at=fork_at)
        return tab

    @classmethod
    def activate_tab(cls, tab: str) -> bool:
        """Make an existing tab active. False when there is no such tab."""
        with _SESSIONS_LOCK:
            if tab not in cls.sessions:
                return False
            cls.active = tab
            return True

    @classmethod
    def close_tab(cls, tab: str) -> None:
        """Stop that conversation and forget it, everywhere."""
        with _SESSIONS_LOCK:
            session = cls.sessions.pop(tab, None)
            if session is not None and cls.active == tab:
                # The most recently spawned survivor, which is the one nearest
                # to what the user was doing. Empty string when none is left.
                # Skipped when another thread already made its own new tab
                # active -- that one is nearer still.
                cls.active = max(cls.sessions,
                                 key=lambda t: cls.sessions[t].spawned_at or 0.0,
                                 default="")
        if session is None:
            return
        # Order is the fix here. Pending approvals are denied FIRST: their
        # waiters are released now instead of sitting out PERMISSION_TIMEOUT,
        # and the resolved event that dismisses the window's dialog is
        # published while the tab still exists -- after hub.drop() the
        # closed-tab guard would throw it away.
        if session.broker is not None:
            session.broker.deny_all()
        session.stop()
        # Published BEFORE the bucket is dropped: live windows get the event,
        # and nothing of a closed tab is ever replayed to a new one.
        session.hub.publish({"type": "wrapper", "subtype": "closed"})
        cls.hub.drop(tab)

    def _lock(self, verb: str, body: dict) -> None:
        """/api/lock/{unlock,now,alive,recover,set,change,settings,remove} --
        see AppLock. The password never leaves this function: nothing logs a
        body, and a reply says only yes, no, or how long to wait."""
        def text(name: str) -> str:
            value = body.get(name)
            return value if isinstance(value, str) and len(value) <= 1024 else ""

        enabled = APP_LOCK.record() is not None
        if verb == "unlock":
            self._send_json(HTTPStatus.OK, APP_LOCK.unlock(text("password")))
        elif verb == "now":
            APP_LOCK.lock_now()
            self._send_json(HTTPStatus.OK, {"ok": True})
        elif verb == "alive":
            APP_LOCK.alive()
            self._send_json(HTTPStatus.OK, {"ok": True, "locked": APP_LOCK.is_locked()})
        elif verb == "recover":
            # Only where a person sits at this machine: a Linux server's lock
            # is reset by adding the server again with its SSH password.
            if not has_desktop():
                self._send_json(HTTPStatus.CONFLICT, {"error": "remote"})
                return
            new = text("password")
            if len(new) < LOCK_MIN_PASSWORD:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "short"})
                return
            self._send_json(HTTPStatus.OK, APP_LOCK.recover(text("code"), new))
        elif verb == "set":
            if enabled:
                self._send_json(HTTPStatus.CONFLICT, {"error": "exists"})
                return
            numbers = lock_numbers(body.get("focus"), body.get("idle"))
            password = text("password")
            minimum = int(body.get("min") or 0) if str(body.get("min") or "").isdigit() else 0
            if numbers is None or len(password) < max(LOCK_MIN_PASSWORD, minimum):
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "short" if numbers else "numbers"})
                return
            self._send_json(HTTPStatus.OK, APP_LOCK.create(password, *numbers,
                                                           recovery=has_desktop()))
        elif not enabled:
            self._send_json(HTTPStatus.CONFLICT, {"error": "none"})
        elif verb == "change":
            new = text("new")
            minimum = int(body.get("min") or 0) if str(body.get("min") or "").isdigit() else 0
            if len(new) < max(LOCK_MIN_PASSWORD, minimum):
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "short"})
                return
            self._send_json(HTTPStatus.OK, APP_LOCK.change(text("old"), new))
        elif verb == "settings":
            numbers = lock_numbers(body.get("focus"), body.get("idle"))
            if numbers is None:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "numbers"})
                return
            self._send_json(HTTPStatus.OK, APP_LOCK.settings(*numbers))
        elif verb == "remove":
            self._send_json(HTTPStatus.OK, APP_LOCK.remove(text("password")))
        else:
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "verb"})

    def _auth(self, verb: str, body: dict) -> None:
        """/api/auth/{login,code,flow,cancel,logout} -- see LoginFlow. A login or a
        logout that took respawns every idle tab on the same conversation, so
        the CLI under it is using the account now on disk. A busy one keeps
        its turn; it picks the change up at its next respawn."""
        cls = type(self)
        if cls.login is None:
            cls.login = LoginFlow(cls.claude_bin)
        if verb == "login":
            # The login about to run overwrites whoever is signed in; their
            # tokens go into the vault first, so «ورود با حساب دیگر» ADDS an
            # account instead of replacing one.
            ACCOUNTS.capture()
            reply = cls.login.begin()
            self._send_json(HTTPStatus.OK if "url" in reply else HTTPStatus.BAD_GATEWAY, reply)
            return
        if verb == "cancel":
            cls.login.cancel()
            self._send_json(HTTPStatus.OK, {"ok": True})
            return
        if verb == "code":
            code = body.get("code")
            if not isinstance(code, str) or not code.strip() or len(code) > 4096:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "bad code"})
                return
            reply = cls.login.submit(code.strip())
        elif verb == "flow":
            reply = cls.login.state()
            if reply["state"] != "done":
                self._send_json(HTTPStatus.OK, reply)
                return
        else:   # logout
            cls.login.cancel()
            leaving = ACCOUNTS.current_email()
            reply = {"ok": auth_logout(cls.claude_bin)}
            if reply["ok"]:
                ACCOUNTS.forget(leaving)   # signing out of it means it is gone
        if reply.get("ok"):
            # A login is a new account: tabs waiting out the old one's wall
            # carry on, on it, rather than wait for a reset that no longer matters.
            joined = ACCOUNTS.capture() if verb != "logout" else None
            reply["deferred"] = cls.respawn_for_account(account=joined)
            reply["status"] = auth_status(cls.claude_bin)
        self._send_json(HTTPStatus.OK, reply)

    @classmethod
    def respawn_for_account(cls, resume: str | None = None,
                            account: str | None = None) -> int:
        """The account on disk changed: every idle tab gets a new process now
        on the same conversation, a busy one after its turn (respawn_when_idle).
        With ACCOUNT (a switch or a login), the tab the switch was made from
        (RESUME) and every tab waiting out a usage wall carry on at once, on
        it. Returns how many tabs were left to finish their turn first."""
        with _SESSIONS_LOCK:
            tabs = list(cls.sessions.items())
        deferred = 0
        for tab, session in tabs:
            go_on = account is not None and (tab == resume or session.at_wall)
            if session.busy and not go_on:
                session.respawn_when_idle = True
                deferred += 1
                continue
            if session.at_wall and not go_on:
                session.cancel_auto_resume()   # said, not dropped by start()
            session.respawn()
            if go_on:
                try:
                    session.resume_now(account)
                except RuntimeError:
                    pass   # the new process died at once; its exit says so
        return deferred

    def _servers(self, verb: str, body: dict) -> None:
        """/api/servers[/save,tabs,check,install,install/state,open,close,remove,hostkey]
        -- the Linux servers this PC reaches over SSH (servers.py). Only where a
        person sits at THIS machine: a window that is itself at the end of a
        tunnel has nothing to open a tunnel from."""
        if not has_desktop():
            self._send_json(HTTPStatus.CONFLICT, {"error": "remote"})
            return
        import servers   # lazy: a Linux --serve install carries server.py alone
        local = EDITIONS["terminal"][2]
        if verb == "list":
            self._send_json(HTTPStatus.OK, {"servers": servers.listing(), "version": local,
                                            "ssh": bool(servers.ssh_bin()),
                                            "tabs": servers.load_tabs()})
            return
        if verb == "tabs":
            tabs = body.get("tabs")
            servers.save_tabs(tabs if isinstance(tabs, list) else [], body.get("active"))
            self._send_json(HTTPStatus.OK, {"ok": True})
            return
        if verb == "save":
            try:
                ssh_port = int(body.get("ssh_port") or 22)
                target = servers.upsert(str(body.get("user") or "").strip(),
                                        str(body.get("host") or "").strip(), ssh_port,
                                        str(body.get("name") or ""),
                                        body.get("was") if isinstance(body.get("was"), str) else None)
            except (TypeError, ValueError) as err:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(err)})
                return
            self._send_json(HTTPStatus.OK, {"target": target, "servers": servers.listing()})
            return
        target = body.get("target")
        if not isinstance(target, str) or target not in servers.load():
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "unknown"})
            return
        if verb == "check":
            password = body.get("password")
            if isinstance(password, str) and password:
                problem = servers.install_key(target, password)
                if problem:
                    self._send_json(HTTPStatus.OK, {"ok": False, "error": problem})
                    return
            self._send_json(HTTPStatus.OK, {**servers.probe(target), "local": local})
        elif verb == "install":
            self._send_json(HTTPStatus.OK, servers.InstallJob.start(target).state())
        elif verb == "install/state":
            job = servers.InstallJob.jobs.get(target)
            self._send_json(HTTPStatus.OK, job.state() if job else {"running": False, "rc": None,
                                                                    "lines": []})
        elif verb == "open":
            # "inline": a tab in this window (js/hosts.js), not a window of its own.
            self._send_json(HTTPStatus.OK, servers.open_server(
                target, None if body.get("inline") else launch_window))
        elif verb == "close":
            self._send_json(HTTPStatus.OK, {"closed": servers.close(target),
                                            "servers": servers.listing()})
        elif verb == "remove":
            servers.remove(target)
            self._send_json(HTTPStatus.OK, {"servers": servers.listing()})
        elif verb == "hostkey":
            servers.forget_host_key(target)
            self._send_json(HTTPStatus.OK, {"ok": True})
        elif verb == "unlock":
            password = body.get("password")
            self._send_json(HTTPStatus.OK, servers.unlock(
                target, password if isinstance(password, str) else ""))
        elif verb == "lock/now":
            servers.lock_now(target)
            self._send_json(HTTPStatus.OK, {"ok": True})
        elif verb == "lock/alive":
            self._send_json(HTTPStatus.OK, {"ok": servers.alive(target)})
        elif verb in ("lock/set", "lock/settings"):
            numbers = lock_numbers(body.get("focus"), body.get("idle"))
            if numbers is None:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "numbers"})
            elif verb == "lock/set":
                password = body.get("password")
                self._send_json(HTTPStatus.OK, servers.set_lock(
                    target, password if isinstance(password, str) else "", *numbers))
            else:
                self._send_json(HTTPStatus.OK, servers.lock_settings(target, *numbers))
        elif verb == "lock/change":
            old, new = body.get("old"), body.get("new")
            self._send_json(HTTPStatus.OK, servers.change_lock(
                target, old if isinstance(old, str) else "", new if isinstance(new, str) else ""))
        elif verb == "lock/remove":
            password = body.get("password")
            self._send_json(HTTPStatus.OK, servers.remove_lock(
                target, password if isinstance(password, str) else ""))
        else:
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "verb"})

    def _accounts(self, verb: str, body: dict) -> None:
        """/api/accounts/{switch,remove} -- see AccountVault."""
        cls = type(self)
        email = body.get("email")
        if not isinstance(email, str) or not email:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "email"})
            return
        if verb == "remove":
            if email == ACCOUNTS.current_email():
                self._send_json(HTTPStatus.CONFLICT, {"error": "active"})
                return
            ACCOUNTS.forget(email)
            self._send_json(HTTPStatus.OK, ACCOUNTS.listing())
            return
        if cls.login is not None:
            cls.login.cancel()   # a half-done login would land on top of the switch
        was = ACCOUNTS.current_email()
        why = ACCOUNTS.switch(email)
        if why:
            self._send_json(HTTPStatus.CONFLICT, {"error": why})
            return
        resume = body.get("resume") if isinstance(body.get("resume"), str) else None
        deferred = cls.respawn_for_account(resume=resume, account=email) if email != was else 0
        self._send_json(HTTPStatus.OK, {**ACCOUNTS.listing(), "deferred": deferred,
                                        "status": auth_status(cls.claude_bin)})

    @classmethod
    def tabs_payload(cls) -> dict:
        return {
            "active": cls.active,
            "tabs": [{
                "tab": tab,
                "session_id": session.session_id,
                "cwd": str(session.cwd),
                "busy": session.busy,
                # Is this conversation blocked on a human? Read-only, and the
                # ONLY reason it is here: a window that reconnects mid-dialog
                # can paint its status dot «منتظر تأیید» straight away instead
                # of waiting for the SSE backlog to replay the request. Once
                # the window has seen that request itself, its own queue is the
                # truth (static/js/chrome.js permSeen).
                "pending_permission": bool(
                    session.broker is not None and session.broker.has_pending()),
                "spawned_at": session.spawned_at,
                # The tab strip's ⎇ chip, and null for the ordinary case.
                "worktree": session.worktree,
            } for tab, session in list(cls.sessions.items())],
            # The window posts its layout back (/api/layout) only when told the
            # server keeps it, and reads it on a fresh page with no layout of
            # its own -- the first page after a relaunch.
            "restore": RESTORE,
            "layout": cls.layout if RESTORE else None,
            # Still waiting for the last window to exit (restore_boot): the
            # list is about to grow, so the window keeps its layout restore.
            "restoring": _restore_pending,
        }

    def _target(self, tab: str | None) -> ClaudeSession | None:
        """The session an endpoint acts on: the named tab, else the active one.

        Answers 404 itself when there is no such tab, so a caller only has to
        `return` on None. Every session-scoped endpoint takes `tab` as an
        OPTIONAL body key or query param -- omitting it is what keeps the
        pre-tabs window and smoke_test.py working unchanged.
        """
        session = self.sessions.get(tab or self.active)
        if session is None:
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "no such tab"})
        return session

    def _cwd_for(self, cwd_raw: str, tab: str | None,
                 worktree: str | None = None) -> Path | None:
        """Where a history endpoint should LOOK: the explicit `cwd` it was
        given, else the tab's own transcript folder.

        `worktree` names a side branch of that project (the sidebar folds those
        sessions into their repo, so the row knows the repo path and the name,
        not the worktree path). It is a path segment off a request, so the
        regex is the traversal guard at the door — transcript_path() is still
        the one behind it.

        None means the answer has already been sent (404 or 400).
        """
        if cwd_raw:
            base = Path(cwd_raw).expanduser()
            if not worktree:
                return base
            if not WORKTREE_NAME_RE.match(worktree):
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "bad worktree name"})
                return None
            return worktree_path(base, worktree)
        session = self._target(tab)
        return session.history_cwd if session is not None else None

    def _owner(self, session_id: str) -> ClaudeSession | None:
        """The live session running this CLI session id, in whichever tab —
        which is not necessarily the active one, and is None for a session
        that is only history."""
        tab = tab_running(self.sessions, session_id)
        return self.sessions.get(tab) if tab else None

    def log_message(self, fmt: str, *args) -> None:
        # The request line carries the token as ?t=; under --serve stderr is
        # the systemd journal, which must never hold it (wiki/linux-ssh.md).
        if self.server.verbose:  # type: ignore[attr-defined]
            line = _TOKEN_IN_QUERY.sub(r"\1t=<token>", fmt % args)
            sys.stderr.write("[http] " + line + "\n")

    # --- helpers -------------------------------------------------------

    def _authorized(self, params: dict) -> bool:
        """Token may arrive three ways.

        The window is opened at /?t=<token>, but subresources (style.css,
        app.js, the fonts) and the SSE reconnect cannot carry that query
        string. Serving them unauthenticated would leave the whole UI readable
        by any local process, so the root response sets the token as a
        host-only cookie and every later request is checked against it.
        """
        supplied = params.get("t", [None])[0] or self.headers.get("X-Auth-Token")
        if not supplied:
            jar = SimpleCookie(self.headers.get("Cookie", ""))
            morsel = jar.get(self._cookie_name())
            supplied = morsel.value if morsel else None
        return bool(supplied) and secrets.compare_digest(supplied, self.token)

    def _cookie_name(self) -> str:
        # The port the BROWSER sees, off the Host header: two SSH tunnels to
        # two servers that both listen on 8765 arrive as 127.0.0.1:8701 and
        # :8702, and named after the server's own port they would share one
        # cookie. Locally the two numbers are the same one.
        port = self.headers.get("Host", "").rpartition(":")[2]
        if not port.isdigit():
            port = str(self.server.server_address[1])
        return f"{COOKIE_NAME}_{port}"

    def _send(self, status: int, body: bytes, content_type: str,
              extra_headers: tuple[tuple[str, str], ...] = (),
              cache: str = "no-store") -> None:
        # Over an SSH tunnel every byte counts (wiki/linux-ssh.md §"Slow
        # links"): JSON and the page's own files shrink ~4x. Locally there is
        # no wire to save, so the CPU is not spent.
        if (REMOTE and len(body) >= GZIP_MIN_BYTES
                and content_type.startswith(GZIP_TYPES)
                and "gzip" in self.headers.get("Accept-Encoding", "")):
            body = gzip.compress(body, compresslevel=5)
            extra_headers = (("Content-Encoding", "gzip"), ("Vary", "Accept-Encoding"),
                             *extra_headers)
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        for name, value in extra_headers:
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, status: int, obj: dict) -> None:
        self._send(status, json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                   "application/json; charset=utf-8")

    def _read_body(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BODY_BYTES:
            # There was no cap here at all until A1: the client's own `image/*`
            # filter was the only thing bounding a POST, and A1 removes it, so a
            # dropped 4 GB video would otherwise be base64'd into this process's
            # memory before anything looked at it.
            raise BodyTooLarge(length)
        if not length:
            return {}
        return json.loads(self.rfile.read(length).decode("utf-8"))

    # --- routes --------------------------------------------------------

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        params = parse_qs(parsed.query)
        if not self._authorized(params):
            self._send(HTTPStatus.FORBIDDEN, b"forbidden", "text/plain; charset=utf-8")
            return
        if (APP_LOCK.is_locked() and parsed.path not in LOCK_OPEN_GET
                and not parsed.path.startswith("/static/")):
            self._send_json(HTTPStatus.LOCKED, {"error": "locked"})
            return

        # Hand the cookie out whenever the token arrived in the URL, so that a
        # page opened directly (index.html, or spec-test.html during QA) can
        # authenticate its own subresources.
        set_cookie = "t" in params
        tab = params.get("tab", [""])[0]

        if parsed.path in ("/", "/index.html"):
            self._serve_file(STATIC_DIR / "index.html", set_cookie=set_cookie)
        elif parsed.path == "/api/events":
            if params.get("lock", [""])[0] == "1":
                self._serve_lock_stream()
            else:
                self._serve_sse()
        elif parsed.path == "/api/lock":
            self._send_json(HTTPStatus.OK, APP_LOCK.state())
        elif parsed.path == "/api/tabs":
            self._send_json(HTTPStatus.OK, self.tabs_payload())
        elif parsed.path == "/api/auth":
            self._send_json(HTTPStatus.OK, auth_status(self.claude_bin))
        elif parsed.path == "/api/accounts":
            self._send_json(HTTPStatus.OK, ACCOUNTS.listing())
        elif parsed.path == "/api/servers":
            self._servers("list", {})
        elif parsed.path == "/api/image":
            key = params.get("path", [""])[0]
            image = Path(key)
            if (key not in SENT_IMAGES or not image.is_file()
                    or str(image.resolve()) != key
                    or image.stat().st_size > MAX_IMAGE_BYTES):
                self._send(HTTPStatus.NOT_FOUND, b"not found", "text/plain; charset=utf-8")
                return
            self._send(HTTPStatus.OK, image.read_bytes(),
                       IMAGE_MEDIA_TYPES.get(image.suffix.lower(), "application/octet-stream"))
        elif parsed.path == "/api/pins":
            sid = params.get("session", [""])[0]
            if not MARK_ID_RE.match(sid):
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "bad session"})
                return
            self._send_json(HTTPStatus.OK, {"pins": load_pins(sid)})
        elif parsed.path == "/api/sidechats":
            sid = params.get("session", [""])[0]
            if not MARK_ID_RE.match(sid):
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "bad session"})
                return
            self._send_json(HTTPStatus.OK, {"chats": load_side_chats(sid)})
        elif parsed.path == "/api/uisettings":
            self._send_json(HTTPStatus.OK, {"settings": load_ui_settings()})
        elif parsed.path == "/api/heartbeat":
            # What the one-time notice needs (js/heartbeat.js): it shows only
            # where the loop really runs, never in a --no-window gate.
            settings = load_ui_settings()
            self._send_json(HTTPStatus.OK, {
                "active": HEARTBEAT_ACTIVE, "on": heartbeat_on(),
                "noticeSeen": settings.get("telemetry.noticeSeen", False)})
        elif parsed.path == "/api/sessions":
            session = self._target(tab)
            if session is None:
                return
            self._send_json(HTTPStatus.OK, {
                "cwd": str(session.cwd),
                "current": session.session_id,
                "recents": load_recents(),
                "sessions": list_sessions(session.history_cwd),
            })
        elif parsed.path == "/api/search":
            # Full-text search for the sidebar (pcg-1eo). Tab-less like
            # /api/projects below, and for the same reason. An empty `q`
            # warms the cache: the window sends one when the field is focused.
            query = params.get("q", [""])[0][:200]
            self._send_json(HTTPStatus.OK, {"hits": search_transcripts(query)})
        elif parsed.path == "/api/projects":
            # Sidebar payload: all known projects with their sessions inline,
            # one round-trip. The current project may be brand new (opened via
            # --cwd at boot, no transcripts, not in recents yet) — always
            # include it so the sidebar can highlight it.
            #
            # Deliberately TAB-LESS: only the current-project entry needs a live
            # session, so closing the last tab must not 404 here. It did, and
            # the window catches that silently — the sidebar simply froze on
            # the last payload it ever got, which is also the state the user is
            # in when they need it most (nothing open, pick something).
            session = self.sessions.get(tab or self.active)
            projects = list_projects()
            current = str(session.cwd) if session is not None else ""
            if current and not any(p["path"].lower() == current.lower() for p in projects):
                bare = {"path": current, "modified": 0.0, "sessions": [],
                        "git": (Path(current) / ".git").exists()}
                # Decorated here too: a brand-new project skips list_projects()
                # entirely, and without this its rename would show up nowhere.
                name = _names_lower().get(current.lower())
                if name:
                    bare["name"] = name
                projects.insert(0, bare)
            self._send_json(HTTPStatus.OK, {
                "current_cwd": current,
                "current_session": session.session_id if session is not None else None,
                "projects": projects,
                "sections": load_session_meta()["sections"],
            })
        elif parsed.path == "/api/session":
            session_id = params.get("id", [""])[0]
            if not session_id:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "missing id"})
                return
            # Optional cwd: the sidebar replays sessions from any project, not
            # just the open one. A bogus path just yields an empty event list.
            # Optional worktree: a folded session's transcript is under the
            # worktree, while the row carries the repo path (list_projects).
            cwd = self._cwd_for(params.get("cwd", [""])[0], tab,
                                params.get("worktree", [""])[0])
            if cwd is None:
                return
            # `preview=N`: only up to the Nth thing said (the hover card).
            # `tail=1` / `before=K`: one page, ending at the end / at event K,
            # with `start` = its first event's index in the whole list -- the
            # window passes that back as the next `before`. No paging
            # parameter: the whole list, as before (fork, the web edition).
            def number(name: str) -> int:
                raw = params.get(name, [""])[0]
                return int(raw) if raw.isdigit() else -1
            preview, before = number("preview"), number("before")
            events = read_session(cwd, session_id, said=max(preview, 0))
            reply: dict = {"session_id": session_id}
            if params.get("tail", [""])[0] == "1" or before >= 0:
                end = len(events) if before < 0 else min(before, len(events))
                start = history_page_start(events, end)
                reply.update(events=events[start:end], start=start)
            else:
                reply["events"] = events
            self._send_json(HTTPStatus.OK, reply)
        elif parsed.path == "/api/agents":
            # Background-agents panel, one round-trip per poll. Same id/cwd
            # convention as /api/session -- any project's history, not just
            # the open one.
            session_id = params.get("id", [""])[0]
            if not session_id:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "missing id"})
                return
            cwd = self._cwd_for(params.get("cwd", [""])[0], tab)
            if cwd is None:
                return
            transcript = transcript_path(cwd, session_id)
            if transcript is None:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "no such session"})
                return
            # "Live" means some tab is running this very session -- not that it
            # is the tab asking. An agent launched in tab 2 keeps reporting
            # running while the user reads tab 1.
            owner = self._owner(session_id)
            live = owner is not None
            spawned_at = owner.spawned_at if owner else None
            folder = subagents_dir(cwd, session_id)
            agents = []
            for entry in build_agent_registry(transcript).values():
                _enrich_agent_meta(folder, entry)
                status = _agent_status(entry, live, spawned_at)
                agents.append({
                    **(bg_output_facts(entry.get("outputFile"))
                       if status == "running" else {}),
                    "id": entry["id"], "kind": entry["kind"],
                    "description": entry.get("description"),
                    "agentType": entry.get("agentType"),
                    "model": entry.get("model"),
                    "status": status,
                    "startedAt": entry.get("startedAt"),
                    "finishedAt": entry.get("finishedAt"),
                    "summary": entry.get("summary"),
                })
            agents.sort(key=lambda a: a["startedAt"] or 0)
            self._send_json(HTTPStatus.OK, {"agents": agents})
        elif parsed.path == "/api/agent":
            # One agent's own transcript, incrementally: `after` is the line
            # offset the client already has (see read_agent_events()).
            session_id = params.get("id", [""])[0]
            agent_id = params.get("agent", [""])[0]
            if not session_id or not agent_id:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "missing id"})
                return
            cwd = self._cwd_for(params.get("cwd", [""])[0], tab)
            if cwd is None:
                return
            transcript = transcript_path(cwd, session_id)
            if transcript is None:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "no such session"})
                return
            agent_file = agent_file_path(cwd, session_id, agent_id, "jsonl")
            if agent_file is None:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "no such agent"})
                return
            try:
                after = max(0, int(params.get("after", ["0"])[0]))
            except ValueError:
                after = 0
            events, next_line = read_agent_events(agent_file, after)
            entry = build_agent_registry(transcript).get(agent_id, {})
            _enrich_agent_meta(subagents_dir(cwd, session_id), entry)
            owner = self._owner(session_id)
            self._send_json(HTTPStatus.OK, {
                "events": events,
                "next": next_line,
                "running": _agent_status(entry, owner is not None,
                                         owner.spawned_at if owner else None) == "running",
                "meta": {
                    "description": entry.get("description"),
                    "agentType": entry.get("agentType"),
                    "model": entry.get("model"),
                },
            })
        elif parsed.path == "/api/history":
            # Up/Down and Ctrl+R walk this. Shared with the real TUI: same file,
            # same shape, filtered to this project the way the terminal filters
            # it.
            #
            # session.cwd, NOT history_cwd: history.jsonl is keyed by the
            # process's working directory, and a worktree tab still RUNS in the
            # repo — only its transcript moves. append_history() writes with the
            # same key, so the two stay one file.
            raw = params.get("cwd", [""])[0]
            if raw:
                cwd = Path(raw).expanduser()
            else:
                session = self._target(tab)
                if session is None:
                    return
                cwd = session.cwd
            self._send_json(HTTPStatus.OK, {"prompts": read_history(cwd)})
        elif parsed.path == "/api/outputs":
            # The side panel's «خروجی‌ها» (written_files()).
            session = self._target(tab)
            if session is None:
                return
            self._send_json(HTTPStatus.OK, {
                "files": written_files(session.history_cwd, session.session_id)})
        elif parsed.path == "/api/output":
            # One of those files, for its preview -- and nothing else.
            session = self._target(tab)
            if session is None:
                return
            key = params.get("path", [""])[0]
            listed = {row["path"]: row for row in
                      written_files(session.history_cwd, session.session_id)}
            row = listed.get(key)
            path = Path(key)
            # resolve() again: a listed file swapped for a link since it was
            # written must not lead this route anywhere else.
            try:
                moved = path.resolve() != path
            except OSError:
                moved = True
            if (row is None or row["kind"] == "none" or moved or not path.is_file()
                    or path.stat().st_size > MAX_OUTPUT_BYTES):
                self._send(HTTPStatus.NOT_FOUND, b"not found", "text/plain; charset=utf-8")
                return
            kind = row["kind"]
            if kind == "image":
                media = OUTPUT_IMAGE.get(path.suffix.lower(), "application/octet-stream")
            elif kind == "pdf":
                media = "application/pdf"
            else:
                # Source, never a page: an .html output is shown as its text.
                media = "text/plain; charset=utf-8"
            # A written file is the model's, not ours: nothing in it may run
            # on this origin (an SVG's script, a page opened by hand). The PDF
            # viewer needs its own frame, so it alone is not sandboxed.
            self._send(HTTPStatus.OK, path.read_bytes(), media,
                       extra_headers=INERT_HEADERS[:1] if kind == "pdf" else INERT_HEADERS)
        elif parsed.path == "/api/image-version":
            # The Changes panel's before/after slider (image_version()).
            session = self._target(tab)
            if session is None:
                return
            found = image_version(session.history_cwd, params.get("file", [""])[0],
                                  "before" if params.get("which", [""])[0] == "before" else "after")
            if found is None:
                self._send(HTTPStatus.NOT_FOUND, b"not found", "text/plain; charset=utf-8")
                return
            self._send(HTTPStatus.OK, found[0], found[1], extra_headers=INERT_HEADERS)
        elif parsed.path == "/api/goal":
            session = self._target(tab)
            if session is None:
                return
            transcript = (transcript_path(session.history_cwd, session.session_id)
                          if session.session_id else None)
            self._send_json(HTTPStatus.OK, {"goal": read_goal(transcript) if transcript else None})
        elif parsed.path == "/api/update":
            self._send_json(HTTPStatus.OK, UPDATER.state() if UPDATER else {"supported": False})
        elif parsed.path == "/api/changes":
            # The Changes panel (§D12). Only the terminal edition asks.
            session = self._target(tab)
            if session is None:
                return
            name = params.get("file", [""])[0]
            if name:
                status, payload = file_changes(session.history_cwd, name)
                self._send_json(status, payload)
                return
            listing = list_changes(session.history_cwd)
            if params.get("summary", [""])[0] == "1" and listing["state"] == "ok":
                # The state line wants the count; the Activity panel also the
                # branch and the line totals.
                files = listing["files"]
                listing = {"state": "ok", "count": len(files),
                           "branch": listing["branch"],
                           "add": sum(f["add"] for f in files),
                           "del": sum(f["del"] for f in files)}
            self._send_json(HTTPStatus.OK, listing)
        elif parsed.path == "/api/files":
            # `@` completion, through the CLI's own index (§5.11). The empty
            # query is not a request for everything -- the menu opens on `@`
            # and asks again per keystroke.
            session = self._target(tab)
            if session is None:
                return
            query = params.get("q", [""])[0].strip()
            if not query:
                self._send_json(HTTPStatus.OK, {"files": [], "source": "none"})
                return
            files, source = suggest_files(session, query)
            self._send_json(HTTPStatus.OK, {"files": files, "source": source})
        elif parsed.path == "/favicon.ico":
            # Edge asks for this on its own; the auth cookie is already set by
            # the time it does. Same icon the desktop shortcut uses.
            self._serve_file(HERE / "assets" / "icon.ico")
        elif parsed.path.startswith("/static/"):
            rel = parsed.path[len("/static/"):]
            target = (STATIC_DIR / rel).resolve()
            if STATIC_DIR.resolve() not in target.parents:
                self._send(HTTPStatus.FORBIDDEN, b"forbidden", "text/plain; charset=utf-8")
                return
            self._serve_file(target, set_cookie=set_cookie)
        else:
            self._send(HTTPStatus.NOT_FOUND, b"not found", "text/plain; charset=utf-8")

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        params = parse_qs(parsed.query)
        if not self._authorized(params):
            self._send_json(HTTPStatus.FORBIDDEN, {"error": "forbidden"})
            return
        if APP_LOCK.is_locked() and parsed.path not in LOCK_OPEN_POST:
            # Before the body is read: a locked window uploads nothing.
            self.close_connection = True
            self._send_json(HTTPStatus.LOCKED, {"error": "locked"})
            return

        try:
            body = self._read_body()
        except BodyTooLarge:
            # The body is never read, so this connection cannot be reused: the
            # unread bytes would be parsed as the next request line. HTTP/1.1
            # keeps it alive by default, hence the explicit close.
            self.close_connection = True
            self._send_json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": "too large"})
            return
        except (ValueError, json.JSONDecodeError):
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "bad json"})
            return

        # Every session-scoped endpoint below reads this; absent means the
        # active tab, which is how the pre-tabs window keeps working.
        tab = body.get("tab") if isinstance(body.get("tab"), str) else None

        if parsed.path.startswith("/api/lock/"):
            self._lock(parsed.path[len("/api/lock/"):], body)
        elif parsed.path in ("/api/auth/login", "/api/auth/code", "/api/auth/flow",
                             "/api/auth/cancel", "/api/auth/logout"):
            self._auth(parsed.path.rsplit("/", 1)[1], body)
        elif parsed.path in ("/api/accounts/switch", "/api/accounts/remove"):
            self._accounts(parsed.path.rsplit("/", 1)[1], body)
        elif parsed.path.startswith("/api/servers/"):
            self._servers(parsed.path[len("/api/servers/"):], body)
        elif parsed.path == "/api/cli/update":
            # The person asked for it (the error row's button): no
            # autoUpdates check -- that switch is about doing it unasked.
            cls = type(self)
            self._send_json(HTTPStatus.OK, CliUpdate.start(
                cls.claude_bin, lambda: cls.respawn_for_account()).state())
        elif parsed.path == "/api/cli/update/state":
            job = CliUpdate.job
            self._send_json(HTTPStatus.OK, job.state() if job else
                            {"running": False, "rc": None, "lines": []})
        elif parsed.path in ("/api/update/check", "/api/update/install", "/api/update/cancel"):
            verb = parsed.path.rsplit("/", 1)[1]
            if not UPDATER or not UPDATER.supported:
                self._send_json(HTTPStatus.CONFLICT, {"error": "unsupported"})
                return
            if verb == "check":
                UPDATER.check()
            elif verb == "cancel":
                UPDATER.cancel()
            else:
                httpd = self.server
                UPDATER.install(working_tabs, lambda job: restart_into(job, httpd))
            self._send_json(HTTPStatus.OK, UPDATER.state())
        elif parsed.path == "/api/message":
            session = self._target(tab)
            if session is None:
                return
            text = (body.get("text") or "").strip()
            attachments = [str(a) for a in (body.get("attachments") or [])]
            if not text and not attachments:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "empty message"})
                return
            image_paths: list[str] = []
            blocks = build_message_blocks(text, attachments, image_paths)
            if not blocks:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "nothing to send"})
                return
            # What the window echoes is what the PERSON wrote: read before the
            # parked blocks go in front of it, or a `!` command's output would
            # be rendered as the user's message.
            echo_text = next((b["text"] for b in blocks if b["type"] == "text"), "")
            # `!` output the user ran since the last message rides in FRONT of
            # it, in its own text block: that is the order the TUI's transcript
            # has, and the CLI reads the blocks in order.
            parked = session.take_context()
            if parked:
                blocks = [{"type": "text", "text": t} for t in parked] + blocks
            try:
                command_uuid = session.send_blocks(blocks)
            except RuntimeError as exc:
                self._send_json(HTTPStatus.CONFLICT, {"error": str(exc)})
                return
            SENT_IMAGES.update(image_paths)
            # Echo locally so the window can render the user turn immediately:
            # the CLI does not replay user messages back to us. Through the
            # session's own TabHub, or the echo would land in no tab at all.
            # The uuid rides along because the window keeps the same ledger the
            # session does: this is the only place it learns which command the
            # CLI will later report finished (command_lifecycle).
            session.hub.publish({
                "type": "wrapper", "subtype": "user_echo",
                "uuid": command_uuid,
                # The transcript stamps this message too; the window shows
                # the same moment live and after a reload.
                "timestamp": datetime.datetime.now(datetime.timezone.utc)
                                     .isoformat(timespec="milliseconds").replace("+00:00", "Z"),
                "text": echo_text,
                "images": sum(1 for b in blocks if b["type"] == "image"),
                # What the window draws as thumbnails: this send's
                # own image blocks, in their order.
                "image_urls": [f"/api/image?path={quote(key)}" for key in image_paths],
            })
            # The TUI writes every prompt it sends to ~/.claude/history.jsonl,
            # so Up in the terminal and Up in the window walk one list. Written
            # HERE rather than by the page: this is the one place a prompt is
            # actually sent, so nothing can send without recording and nothing
            # can record without sending.
            append_history(session.cwd, text, session.session_id)
            self._send_json(HTTPStatus.OK, {"ok": True})
        elif parsed.path == "/api/tab/activate":
            # Class state under _SESSIONS_LOCK: `self.active = …` would shadow
            # it, and the check has to be atomic with the assignment or a tab
            # closing on another thread is activated after it stopped existing.
            wanted = (body.get("tab") or "").strip()
            if not self.activate_tab(wanted):
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "no such tab"})
                return
            self._send_json(HTTPStatus.OK, {"ok": True, "active": wanted})
        elif parsed.path == "/api/tab/close":
            wanted = (body.get("tab") or "").strip() or self.active
            if wanted not in self.sessions:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "no such tab"})
                return
            self.close_tab(wanted)
            self._send_json(HTTPStatus.OK, {"ok": True, "active": Handler.active})
        elif parsed.path == "/api/layout":
            layout = body.get("layout")
            if not isinstance(layout, dict) or len(json.dumps(layout)) > 8192:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "bad layout"})
                return
            Handler.layout = layout
            self._send_json(HTTPStatus.OK, {"ok": True})
        elif parsed.path == "/api/interrupt":
            session = self._target(tab)
            if session is None:
                return
            try:
                session.interrupt()
            except RuntimeError as exc:
                self._send_json(HTTPStatus.CONFLICT, {"error": str(exc)})
                return
            self._send_json(HTTPStatus.OK, {"ok": True})
        elif parsed.path == "/api/queue/cancel":
            # One message out of the CLI's own command queue, by uuid. Not
            # reachable through /api/control: that whitelist is for requests
            # whose params are a fixed shape the page cannot abuse, and this one
            # needs the ledger bookkeeping in cancel_queued() around it.
            session = self._target(tab)
            if session is None:
                return
            message_uuid = (body.get("uuid") or "").strip()
            if not message_uuid:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "no uuid"})
                return
            try:
                cancelled = session.cancel_queued(message_uuid)
            except RuntimeError as exc:
                self._send_json(HTTPStatus.CONFLICT, {"error": str(exc)})
                return
            # The CLI's own answer, unedited: false is not an error, it is
            # "already running" (see ClaudeSession.cancel_queued).
            self._send_json(HTTPStatus.OK, {"cancelled": cancelled})
        elif parsed.path == "/api/auto_resume":
            # The usage-wall row's two buttons: «ادامه نده» while it waits,
            # «ادامه بده» once the wait went stale (the PC slept through it).
            session = self._target(tab)
            if session is None:
                return
            action = body.get("action")
            # "arm": «بعد از ریست ادامه بده» on a wall met with the setting off.
            if action not in ("cancel", "now", "arm"):
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "action"})
                return
            try:
                ok = (session.cancel_auto_resume() if action == "cancel"
                      else session.arm_last_wall() if action == "arm"
                      else bool(session.resume_now()))
            except RuntimeError as exc:
                self._send_json(HTTPStatus.CONFLICT, {"error": str(exc)})
                return
            self._send_json(HTTPStatus.OK, {"ok": ok})
        elif parsed.path == "/api/recap":
            # Fire-and-forget: the recap arrives over SSE as wrapper/recap, the
            # same way every other CLI answer does. `ok:false` means the window
            # asked while a turn was still running -- not an error.
            session = self._target(tab)
            if session is None:
                return
            try:
                started = session.request_recap()
            except RuntimeError as exc:
                self._send_json(HTTPStatus.CONFLICT, {"error": str(exc)})
                return
            self._send_json(HTTPStatus.OK, {"ok": started})
        elif parsed.path == "/api/control":
            # One whitelisted chokepoint for every live CLI control (model,
            # permission mode, compact, rename, usage). Not a passthrough.
            session = self._target(tab)
            if session is None:
                return
            subtype = (body.get("subtype") or "").strip()
            if subtype not in CONTROL_ALLOWED:
                self._send_json(HTTPStatus.BAD_REQUEST,
                                {"error": f"unsupported control: {subtype}"})
                return
            # Not `params` - that name already holds the parsed query string.
            control_params = body.get("params") or {}
            if not isinstance(control_params, dict):
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "params must be an object"})
                return
            # control() takes `timeout` and `wait` as its own keyword arguments,
            # so a params object carrying either would reach into the transport
            # instead of the CLI -- a browser must not be able to do that.
            if control_params.keys() & {"timeout", "wait"}:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "reserved param"})
                return
            try:
                timeout = (SIDE_QUESTION_TIMEOUT if subtype == "side_question"
                           else CONTROL_TIMEOUT)
                response = session.control(subtype, timeout=timeout, **control_params)
            except (RuntimeError, TypeError) as exc:
                self._send_json(HTTPStatus.CONFLICT, {"error": str(exc)})
                return
            if response.get("subtype") == "error":
                # Includes "Unsupported control request subtype: X" from a CLI
                # build that lacks it - the client feature-detects on this.
                self._send_json(HTTPStatus.OK,
                                {"ok": False, "error": response.get("error")})
                return
            self._send_json(HTTPStatus.OK,
                            {"ok": True, "response": response.get("response") or {}})
            # A new model brings its own effort and its own ultracode
            # availability (none on Haiku 4.5): the effort stops follow it.
            if subtype == "set_model":
                threading.Thread(target=session.publish_effort, daemon=True).start()
            # The usage panel asked: the ring behind it learns the answer too,
            # or it keeps last turn's figure under a panel that says another.
            if subtype == "get_context_usage":
                patch = session.context_patch(response.get("response") or {})
                if patch:
                    session.hub.publish({"type": "wrapper", "subtype": "usage", **patch})
        elif parsed.path == "/api/effort":
            # One level string, never a settings blob: apply_flag_settings takes
            # arbitrary settings and must not be reachable from the page.
            # The reply carries what is ACTUALLY in force, which is not always
            # what was asked for -- see ClaudeSession.set_effort().
            session = self._target(tab)
            if session is None:
                return
            level = (body.get("level") or "").strip()
            if not level or not level.isalpha():
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "bad level"})
                return
            try:
                current = session.set_effort(level)
            except RuntimeError as exc:
                self._send_json(HTTPStatus.CONFLICT, {"error": str(exc)})
                return
            session.publish_effort(current)
            self._send_json(HTTPStatus.OK,
                            {"ok": current == level, "effort": current})
            # (ultracode on a model without it comes back as the old level:
            # the same refusal path as any other level the CLI dropped.)
        elif parsed.path == "/api/output-style":
            # One style name, never a settings blob -- same reason as /api/effort.
            # Validated against what the CLI advertised, because nothing
            # downstream will: apply_flag_settings takes any string as
            # outputStyle and both read-backs echo a typo happily.
            session = self._target(tab)
            if session is None:
                return
            name = (body.get("style") or "").strip()
            offered = (session.init_info or {}).get("available_output_styles")
            if not isinstance(offered, list) or name not in offered:
                self._send_json(HTTPStatus.BAD_REQUEST,
                                {"error": f"unknown output style: {name}"})
                return
            # The user's rule (2026-10-08): the style is chosen before the first
            # message and then fixed. It is part of the system prompt, so a change
            # mid-conversation re-reads the whole prefix without the cache.
            if session.started and name != session.output_style():
                self._send_json(HTTPStatus.CONFLICT,
                                {"error": "output style is fixed once the conversation has started",
                                 "style": session.output_style()})
                return
            try:
                current = session.set_output_style(name)
            except RuntimeError as exc:
                self._send_json(HTTPStatus.CONFLICT, {"error": str(exc)})
                return
            session.publish_output_style(current)
            self._send_json(HTTPStatus.OK,
                            {"ok": current == name, "style": current})
        elif parsed.path == "/api/posture":
            # The approval posture is two settings at once (the CLI's permission
            # mode and the wrapper's auto-approve flag), so it is one endpoint
            # rather than two client calls that can half-apply. Per tab: the
            # posture belongs to one conversation's broker, not to the server.
            session = self._target(tab)
            if session is None:
                return
            posture = (body.get("posture") or "").strip()
            if posture not in POSTURES:
                self._send_json(HTTPStatus.BAD_REQUEST,
                                {"error": f"unknown posture: {posture}"})
                return
            mode, auto = POSTURES[posture]
            try:
                response = session.control("set_permission_mode", mode=mode)
            except RuntimeError as exc:
                self._send_json(HTTPStatus.CONFLICT, {"error": str(exc)})
                return
            if response.get("subtype") == "error":
                # The CLI refused the mode: change nothing. The pill listens for
                # the posture event, so it stays on the posture that is real.
                self._send_json(HTTPStatus.OK,
                                {"ok": False, "error": response.get("error")})
                return
            if session.broker:
                session.broker.set_posture(posture, auto)
            self._send_json(HTTPStatus.OK, {"ok": True, "posture": posture,
                                            "mode": mode})
        elif parsed.path == "/api/add-dir":
            # /add-dir: one more folder the file tools may use, in THIS
            # conversation (ClaudeSession.add_dir). Not a new tab -- that is /cd.
            session = self._target(tab)
            if session is None:
                return
            raw = (body.get("path") or "").strip().strip('"')
            folder = Path(raw).expanduser() if raw else None
            if folder is None or not folder.is_absolute() or not folder.is_dir():
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "not a folder"})
                return
            folder = folder.resolve()

            def same(a: Path, b: Path) -> bool:
                return os.path.normcase(str(a)) == os.path.normcase(str(b))

            known = [session.cwd.resolve(), *(Path(d) for d in session.add_dirs)]
            if any(same(folder, k) for k in known):
                self._send_json(HTTPStatus.OK, {"ok": True, "already": True,
                                                "path": str(folder),
                                                "dirs": session.add_dirs})
                return
            if session.busy or session.at_wall:
                # The respawn would kill the turn in flight (or the wait at a
                # usage wall); the window says to try again when it is done.
                self._send_json(HTTPStatus.CONFLICT, {"error": "busy"})
                return
            session.add_dir(str(folder))
            self._send_json(HTTPStatus.OK, {"ok": True, "path": str(folder),
                                            "dirs": session.add_dirs})
        elif parsed.path == "/api/shell":
            # `!` bash mode. The CLI cannot run this line for us (§5.1), so the
            # wrapper runs it in the session's own folder and sends the tagged
            # output as a turn of its own, so the model answers it -- what the
            # TUI does (user report, 2026-10-17; it used to be parked for the
            # next message). A CLI that cannot take it still gets it parked.
            session = self._target(tab)
            if session is None:
                return
            command = (body.get("command") or "").strip()
            if not command:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "empty command"})
                return
            result = run_shell(command, session.cwd)
            tagged = bash_message(command, result)
            # Anything parked earlier rides in front, as it would on a message.
            blocks = [{"type": "text", "text": t}
                      for t in session.take_context() + [tagged]]
            try:
                command_uuid = session.send_blocks(blocks)
            except RuntimeError:
                command_uuid = None
                for block in blocks:
                    session.park_context(block["text"])
            # The row is published rather than returned so it lands in the tab
            # that ran it, in transcript order, like every other row. The uuid
            # is user_echo's: the window counts the turn as working on it.
            session.hub.publish({
                "type": "wrapper", "subtype": "shell", "command": command,
                "stdout": result["stdout"], "stderr": result["stderr"],
                "code": result["code"], "uuid": command_uuid,
            })
            self._send_json(HTTPStatus.OK, {"ok": True, **result})
        elif parsed.path == "/api/editor":
            # Ctrl+G. Blocks until the file is saved or the wait runs out --
            # the window shows its own «در ویرایشگر بیرونی» state meanwhile.
            text = body.get("text")
            if not isinstance(text, str):
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "no text"})
                return
            if not has_desktop():
                self._send_json(HTTPStatus.CONFLICT, {"error": "no desktop"})
                return
            edited, changed = edit_externally(text)
            self._send_json(HTTPStatus.OK, {"text": edited, "changed": changed})
        elif parsed.path == "/api/open-file":
            # `/config`, `/permissions`, `/hooks`, `/memory`, `/keybindings`
            # (V2-PLAN §2, §3.5). `what` is a KEY into a fixed map, never a
            # path: see known_files() for why that is the whole security model
            # of this route.
            what = str(body.get("what") or "")
            session = self.sessions.get(tab or self.active)
            path, error = open_known_file(what, session.cwd if session else None)
            if error is not None:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": error})
                return
            self._send_json(HTTPStatus.OK, {"ok": True, "path": path,
                                            "opened": has_desktop()})
        elif parsed.path == "/api/export":
            # `/export`. The transcript is already text in the window (the
            # reader built it), so the server's whole job is a file and a
            # double-click -- there is no second transcript reader here.
            text = body.get("text")
            if not isinstance(text, str) or not text.strip():
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "no text"})
                return
            path, error = export_transcript(text)
            if error is not None:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": error})
                return
            self._send_json(HTTPStatus.OK, {"ok": True, "path": path})
        elif parsed.path == "/api/open-link":
            # A link in a message opens in the person's default browser, not
            # in this app window (where it replaced the app). No desktop here
            # (--serve): 409, and the page opens it in its own browser.
            url = checked_link(body.get("url"))
            if url is None:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "not a link"})
                return
            if not has_desktop():
                self._send_json(HTTPStatus.CONFLICT, {"error": "no desktop"})
                return
            try:
                desktop_open(url)
            except OSError as exc:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})
                return
            self._send_json(HTTPStatus.OK, {"ok": True})
        elif parsed.path == "/api/attention":
            title = body.get("title")
            flashed = flash_window(title[:512]) if isinstance(title, str) else 0
            self._send_json(HTTPStatus.OK, {"ok": True, "flashed": flashed})
        elif parsed.path == "/api/attach/pick":
            # No desktop here: the dialog would open where nobody looks and the
            # request would hang five minutes. The page uploads instead.
            if not has_desktop():
                self._send_json(HTTPStatus.CONFLICT, {"error": "no desktop"})
                return
            self._send_json(HTTPStatus.OK, {"paths": pick_files(Path(sys.executable))})
        elif parsed.path == "/api/fs/dirs":
            listing = list_dirs(str(body.get("path") or ""))
            if listing is None:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "not a folder"})
                return
            self._send_json(HTTPStatus.OK, listing)
        elif parsed.path == "/api/attach/paste":
            path = save_pasted_file(str(body.get("media_type") or ""),
                                    str(body.get("data") or ""),
                                    str(body.get("name") or ""))
            if path is None:
                # The one place a refusal can speak: the CLI's own side of an
                # `@path` read fails silently (save_pasted_file's docstring).
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "not attachable"})
                return
            self._send_json(HTTPStatus.OK, {"path": path})
        elif parsed.path == "/api/permission/respond":
            # No `tab` needed: the request id names exactly one broker across
            # every open tab (see respond_permission).
            ok = respond_permission(
                self.sessions,
                body.get("request_id") or "",
                body.get("decision") or "deny",
                bool(body.get("remember")),
                body.get("tool_name"),
                body.get("answers") if isinstance(body.get("answers"), dict) else None,
                body.get("feedback") if isinstance(body.get("feedback"), str) else None,
            )
            self._send_json(HTTPStatus.OK if ok else HTTPStatus.NOT_FOUND,
                            {"ok": ok})
        elif parsed.path == "/api/project/pick":
            if not has_desktop():   # the page has its own browser (/api/fs/dirs)
                self._send_json(HTTPStatus.CONFLICT, {"error": "no desktop"})
                return
            chosen = pick_folder(Path(sys.executable))
            # `git` too: the new-session page offers a branch of its own only
            # in a repo, and a folder picked here was always taken for none.
            # Same test as list_projects (a worktree's .git is a FILE).
            self._send_json(HTTPStatus.OK, {
                "path": chosen, "git": bool(chosen) and (Path(chosen) / ".git").exists()})
        elif parsed.path == "/api/project/open":
            # SPAWNS a tab. Every other open conversation keeps running -- this
            # endpoint used to kill the one session the server had, which is
            # the whole reason tabs exist.
            raw = (body.get("path") or "").strip()
            target = Path(raw).expanduser() if raw else None
            if not target or not target.is_dir():
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "not a folder"})
                return
            target = target.resolve()
            # Optional: open this conversation in a git worktree of its own, so
            # several of them can edit one repo without overwriting each other.
            # "auto" means "name it for me" -- see next_worktree_name().
            name, error = resolve_worktree(target, body.get("worktree"))
            if error:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": error})
                return
            # The cap is enforced inside open_tab, atomically with the slot it
            # hands out -- checking it here would race every other spawn.
            new_tab = self.open_tab(target, worktree=name)
            if new_tab is None:
                self._send_json(HTTPStatus.CONFLICT,
                                {"error": "too many tabs", "max_tabs": MAX_TABS})
                return
            self._send_json(HTTPStatus.OK, {
                "cwd": str(target), "tab": new_tab, "worktree": name,
                "recents": remember_recent(target),
            })
        elif parsed.path == "/api/project/archive":
            # Hide from the sidebar but keep every transcript — reversible.
            raw = (body.get("path") or "").strip()
            if not raw:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "missing path"})
                return
            flag = bool(body.get("archived"))
            toggle_in_list(ARCHIVED_FILE, raw, flag)
            self._send_json(HTTPStatus.OK, {"ok": True, "archived": flag})
        elif parsed.path == "/api/pins":
            # Pin or unpin one MESSAGE (the transcript's pin rail, pcg-8ip) —
            # not to be confused with /api/project/pin below.
            sid = str(body.get("session") or "")
            uuid = str(body.get("uuid") or "")
            if not MARK_ID_RE.match(sid) or not MARK_ID_RE.match(uuid):
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "bad id"})
                return
            self._send_json(HTTPStatus.OK, {"pins": set_pin(
                sid, uuid, str(body.get("label") or ""), bool(body.get("pinned")))})
        elif parsed.path == "/api/session/meta":
            # Pin / mark unread / file in a section, for ONE conversation.
            sid = str(body.get("session") or "")
            if not MARK_ID_RE.match(sid):
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "bad session"})
                return
            changes = {k: body[k] for k in ("pinned", "unread", "section") if k in body}
            self._send_json(HTTPStatus.OK, {"meta": set_session_meta(sid, changes)})
        elif parsed.path == "/api/uisettings":
            settings = set_ui_setting(str(body.get("key") or ""), body.get("value"))
            if settings is None:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "bad setting"})
                return
            self._send_json(HTTPStatus.OK, {"settings": settings})
        elif parsed.path == "/api/sections":
            result, error = edit_sections(str(body.get("op") or ""), body)
            if error:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": error})
                return
            self._send_json(HTTPStatus.OK, result)
        elif parsed.path == "/api/sidechat/save":
            sid = str(body.get("session") or "")
            chat_id = str(body.get("chat") or "")
            question = str(body.get("question") or "")
            if not MARK_ID_RE.match(sid) or (chat_id and not MARK_ID_RE.match(chat_id)) \
                    or not question.strip():
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "bad request"})
                return
            chat, error = save_side_exchange(sid, chat_id, question,
                                             str(body.get("answer") or ""))
            if error:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": error})
                return
            self._send_json(HTTPStatus.OK, {"chat": chat})
        elif parsed.path == "/api/sidechat/delete":
            sid = str(body.get("session") or "")
            chat_id = str(body.get("chat") or "")
            if not MARK_ID_RE.match(sid) or not MARK_ID_RE.match(chat_id):
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "bad request"})
                return
            self._send_json(HTTPStatus.OK, {"chats": delete_side_chat(sid, chat_id)})
        elif parsed.path == "/api/project/pin":
            # Sticks a project to the top of the sidebar. Same shape as archive
            # — a path list on disk — so the sort in list_projects() is the only
            # thing that has to know the difference.
            raw = (body.get("path") or "").strip()
            if not raw:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "missing path"})
                return
            flag = bool(body.get("pinned"))
            toggle_in_list(PINNED_FILE, raw, flag)
            self._send_json(HTTPStatus.OK, {"ok": True, "pinned": flag})
        elif parsed.path == "/api/project/rename":
            # Display name only — nothing on disk is renamed, and the CLI is
            # never told. An empty name deletes the override; the response is
            # always the name in force, so the window never has to guess.
            raw = (body.get("path") or "").strip()
            if not raw:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "missing path"})
                return
            self._send_json(HTTPStatus.OK, {
                "ok": True, "name": set_project_name(raw, str(body.get("name") or "")),
            })
        elif parsed.path == "/api/project/reveal":
            # Opens the project folder in Explorer. `startfile` on a directory is
            # what the shell does for a double-click, so the user's own file
            # associations decide — we are not naming explorer.exe.
            # The existence check is the trust boundary: this hands a string to
            # the Windows shell, so it opens FOLDERS THAT EXIST and nothing else
            # — never a file, which would run whatever is associated with it.
            raw = (body.get("path") or "").strip()
            target = Path(raw).expanduser() if raw else None
            if target is None or not target.is_dir():
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "not a folder"})
                return
            try:
                desktop_open(target.resolve())
            except OSError as exc:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})
                return
            self._send_json(HTTPStatus.OK, {"ok": True})
        elif parsed.path == "/api/project/remove":
            # Deletes the project's TRANSCRIPTS and list entries. Never touches
            # the project folder itself — those are the user's files.
            raw = (body.get("path") or "").strip()
            if not raw:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "missing path"})
                return
            target = Path(raw).expanduser()
            norm = str(target.resolve()).lower()
            # ANY tab, not just the active one -- deleting the transcripts of a
            # project a background conversation is still writing to is the same
            # broken state, one tab over.
            if any(str(s.cwd).lower() == norm for s in list(self.sessions.values())):
                self._send_json(HTTPStatus.CONFLICT, {"error": "project is open"})
                return
            folder = transcript_dir(target)
            if folder is not None:
                # Always a child of PROJECTS_DIR by construction (the sanitised
                # name contains no separators; the fallback iterates children).
                shutil.rmtree(folder, ignore_errors=True)
            drop_project_from_lists(raw, norm)
            self._send_json(HTTPStatus.OK, {"ok": True})
        elif parsed.path == "/api/session/resume":
            session_id = (body.get("session_id") or "").strip()
            if not session_id:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "missing session_id"})
                return
            # Already open in a tab? ADOPT it -- just make that tab active.
            # Resuming it a second time would leave two CLI processes appending
            # to one .jsonl, which corrupts the transcript.
            adopted = tab_running(self.sessions, session_id)
            if adopted is not None and self.activate_tab(adopted):
                self._send_json(HTTPStatus.OK, {"ok": True, "tab": adopted,
                                                "adopted": True,
                                                "session_id": session_id})
                return
            # Optional path: a session that belongs to another project resumes
            # in its own folder. Without one, the tab that asked supplies it.
            raw = (body.get("path") or "").strip()
            if raw:
                target = Path(raw).expanduser()
                if not target.is_dir():
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "not a folder"})
                    return
                cwd = target.resolve()
            else:
                current = self._target(tab)
                if current is None:
                    return
                cwd = current.cwd
            # A session that was started in a worktree resumes in the SAME one:
            # the sidebar folds those rows into the repo, so it sends the repo
            # path plus the name, and --resume + --worktree reuses the existing
            # tree rather than making a second (measured).
            name, error = resolve_worktree(cwd, body.get("worktree"))
            if error:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": error})
                return
            new_tab = self.open_tab(cwd, resume_id=session_id, worktree=name)
            if new_tab is None:
                self._send_json(HTTPStatus.CONFLICT,
                                {"error": "too many tabs", "max_tabs": MAX_TABS})
                return
            if raw:
                remember_recent(cwd)
            self._send_json(HTTPStatus.OK, {"ok": True, "tab": new_tab,
                                            "adopted": False,
                                            "worktree": name,
                                            "session_id": session_id})
        elif parsed.path == "/api/session/fork":
            # `/branch`: keep this conversation and continue a COPY of it.
            # Measured: --fork-session gives a new session id and
            # a second transcript in the same project folder, so the sidebar
            # lists both with no new code. Unlike a resume there is nothing to
            # adopt -- forking a session that is open is the normal case, and
            # the two processes write different files.
            session = self._target(tab)
            if session is None:
                return
            source = (body.get("session_id") or session.session_id or "").strip()
            if not source:
                self._send_json(HTTPStatus.CONFLICT,
                                {"error": "session has no id yet"})
                return
            # Fork from a message: `at` names one by its own uuid.
            # The copy keeps everything up to and including it, or with
            # `before` everything BEFORE it -- the cut moves to its chain
            # parent, and the window hands the message's text back to the
            # prompt. Before the very first message there is nothing to keep,
            # so that is a new conversation rather than a fork.
            at = (body.get("at") or "").strip()
            fork_at: str | None = None
            fresh = False
            if at:
                transcript = (transcript_path(session.history_cwd, source)
                              if session.history_cwd else None)
                entry = chain_entry(transcript, at) if transcript else None
                if entry is None or not MARK_ID_RE.match(at):
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "no such message"})
                    return
                fork_at = (entry.get("parentUuid") or None) if body.get("before") else at
                fresh = fork_at is None
            # A branch of a worktree conversation stays in that worktree —
            # otherwise the copy would look at different files from the
            # conversation it copied.
            if fresh:
                new_tab = self.open_tab(session.cwd, worktree=session.worktree)
            else:
                new_tab = self.open_tab(session.cwd, fork_id=source,
                                        worktree=session.worktree, fork_at=fork_at)
            if new_tab is None:
                self._send_json(HTTPStatus.CONFLICT,
                                {"error": "too many tabs", "max_tabs": MAX_TABS})
                return
            # The words go back to the prompt (the window does that) and so do
            # the message's images: the transcript holds their bytes, spilled
            # to files here exactly like a paste. Text alone read as the whole
            # message and was sent again without them (2026-10-18).
            images = spill_images(entry) if at and body.get("before") else []
            self._send_json(HTTPStatus.OK, {"ok": True, "tab": new_tab,
                                            "forked_from": source, "at": fork_at,
                                            "attachments": images})
        elif parsed.path == "/api/session/rewind":
            # /rewind: cut THIS conversation back to before one of the person's
            # messages, in place, the way the TUI's /rewind does. -p refuses
            # the command as text («/rewind isn't available in this
            # environment»); the control subtype does the work.
            session = self._target(tab)
            if session is None:
                return
            target = (body.get("uuid") or "").strip()
            if not MARK_ID_RE.match(target):
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "bad uuid"})
                return
            result = rewind_session(session, target)
            if result.get("error") == "no such message":
                self._send_json(HTTPStatus.NOT_FOUND, result)
                return
            if result.get("steps"):
                # Even a rewind that stopped short took turns off the tail.
                session.hub.hub.cut(session.hub.tab, result["cut"])
            self._send_json(HTTPStatus.OK, result)
        elif parsed.path == "/api/changes/undo":
            # The change card's «برگرداندن»: this conversation's files back to
            # before one of the person's messages (undo_files). dry_run first.
            session = self._target(tab)
            if session is None:
                return
            target = (body.get("uuid") or "").strip()
            if not MARK_ID_RE.match(target):
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "bad uuid"})
                return
            self._send_json(HTTPStatus.OK,
                            undo_files(session, target, body.get("dry_run", True)))
        elif parsed.path == "/api/session/delete":
            session_id = (body.get("session_id") or "").strip()
            if not session_id:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "missing session_id"})
                return
            # The live process keeps writing its own transcript; deleting it
            # underneath the CLI is a broken state, not a feature. Checked
            # across every tab -- the session need not be the active one.
            if tab_running(self.sessions, session_id) is not None:
                self._send_json(HTTPStatus.CONFLICT, {"error": "session is active"})
                return
            # Optional path: the sidebar deletes sessions in any project. The
            # traversal guard on the id lives in transcript_path either way.
            raw = (body.get("path") or "").strip()
            cwd = self._cwd_for(raw, tab, (body.get("worktree") or "").strip())
            if cwd is None:
                return
            transcript = transcript_path(cwd, session_id)
            if transcript is None:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "no such session"})
                return
            try:
                transcript.unlink()
            except OSError as exc:
                self._send_json(HTTPStatus.CONFLICT, {"error": str(exc)})
                return
            self._send_json(HTTPStatus.OK, {"ok": True, "session_id": session_id})
        elif parsed.path == "/api/session/rename":
            session_id = (body.get("session_id") or "").strip()
            title = " ".join(str(body.get("title") or "").split())[:TITLE_MAX]
            if not session_id or not title:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "missing session_id or title"})
                return
            # A running conversation is renamed by its own CLI, which appends
            # the custom-title line itself -- two
            # writers on one transcript is the corruption delete refuses.
            live = tab_running(self.sessions, session_id)
            if live is not None:
                session = self.sessions[live]
                session._titled = True     # the first-prompt title must not win later
                try:
                    session.control("rename_session", title=title)
                except RuntimeError as exc:
                    self._send_json(HTTPStatus.CONFLICT, {"error": str(exc)})
                    return
                self._send_json(HTTPStatus.OK, {"ok": True, "title": title})
                return
            raw = (body.get("path") or "").strip()
            cwd = self._cwd_for(raw, tab, (body.get("worktree") or "").strip())
            if cwd is None:
                return
            transcript = transcript_path(cwd, session_id)
            if transcript is None:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "no such session"})
                return
            # A closed one gets the very line the CLI would have written, so the
            # CLI's own /resume list and this sidebar both read the new name.
            record = json.dumps({"type": "custom-title", "customTitle": title,
                                 "sessionId": session_id},
                                ensure_ascii=False, separators=(",", ":"))
            try:
                with transcript.open("rb+") as handle:
                    handle.seek(0, os.SEEK_END)
                    if handle.tell():
                        handle.seek(-1, os.SEEK_END)
                        if handle.read(1) != b"\n":
                            handle.write(b"\n")
                    handle.write(record.encode("utf-8") + b"\n")
            except OSError as exc:
                self._send_json(HTTPStatus.CONFLICT, {"error": str(exc)})
                return
            self._send_json(HTTPStatus.OK, {"ok": True, "title": title})
        elif parsed.path == "/api/status":
            session = self._target(tab)
            if session is None:
                return
            self._send_json(HTTPStatus.OK, {
                "session_id": session.session_id,
                "cwd": str(session.cwd),
                "running": session.alive(),
                "tab": tab or self.active,
                "active": self.active,
                # Commands, models and account from the CLI's own `initialize`.
                # None until it answers (milliseconds after spawn); the UI must
                # tolerate that and also listen for wrapper/init_info over SSE.
                "init_info": session.init_info,
            })
        else:
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "not found"})

    # --- transports ----------------------------------------------------

    def _serve_file(self, path: Path, set_cookie: bool = False) -> None:
        if not path.is_file():
            self._send(HTTPStatus.NOT_FOUND, b"not found", "text/plain; charset=utf-8")
            return
        body = path.read_bytes()
        ctype = MIME_TYPES.get(path.suffix.lower(), "application/octet-stream")
        if path.suffix.lower() == ".html":
            body = body.replace(b"{{VERSION}}", APP_VERSION.encode("utf-8"))
            body = body.replace(b"{{TITLE}}", APP_TITLE.encode("utf-8"))
            # Where the window is: "remote" turns the native dialogs into the
            # page's own (folders.js) -- this machine's screen is not the one
            # being looked at.
            body = body.replace(b"{{HOST}}", b"local" if has_desktop() else b"remote")
            # The page awaits its lock gate only when this says so (lock.js).
            body = body.replace(b"{{LOCKED}}", b"1" if APP_LOCK.is_locked() else b"0")
            # Recording mode covers the very first frame (broadcast.js).
            body = body.replace(b"{{BROADCAST}}",
                                b"1" if load_ui_settings().get("privacy.broadcast") else b"0")
        extra: tuple[tuple[str, str], ...] = ()
        if set_cookie:
            # Host-only, session-scoped, not readable from JS. The server is
            # bound to 127.0.0.1 so there is no transport to secure beyond that.
            extra = ((
                "Set-Cookie",
                f"{self._cookie_name()}={self.token}; Path=/; HttpOnly; SameSite=Strict",
            ),)
        if path.suffix.lower() == ".html" or not REMOTE:
            self._send(HTTPStatus.OK, body, ctype, extra)
            return
        # Remote: the page's ~1.3 MB of modules, fonts and styles are kept by
        # the browser and asked about again on every load (no-cache, not
        # no-store), so a reload costs one 304 per file instead of the whole
        # set through the tunnel. An upgrade changes the bytes, so the tag.
        tag = '"' + hashlib.blake2b(body, digest_size=12).hexdigest() + '"'
        if tag in self.headers.get("If-None-Match", ""):
            self.send_response(HTTPStatus.NOT_MODIFIED)
            self.send_header("ETag", tag)
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            return
        self._send(HTTPStatus.OK, body, ctype, (("ETag", tag), *extra), cache="no-cache")

    def _hold_while_locked(self) -> None:
        """While the lock is on, nothing of the conversation goes out: the
        queue keeps filling and is written, in order, after the unlock."""
        gen = APP_LOCK.gen
        while APP_LOCK.is_locked():
            gen = APP_LOCK.wait_change(gen, SSE_HEARTBEAT_SECONDS)
            self.wfile.write(b": ping\n\n")
            self.wfile.flush()

    def _serve_lock_stream(self) -> None:
        """/api/events?lock=1: the lock state and nothing else, the moment it
        changes. A locked page holds only this one."""
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "keep-alive")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()
        self.hub.watch(1)
        try:
            gen, shown = APP_LOCK.gen, None
            while True:
                locked = APP_LOCK.is_locked()
                if locked != shown:
                    shown = locked
                    self.wfile.write(f'data: {{"locked": {"true" if locked else "false"}}}\n\n'
                                     .encode("ascii"))
                else:
                    self.wfile.write(b": ping\n\n")
                self.wfile.flush()
                gen = APP_LOCK.wait_change(gen, SSE_HEARTBEAT_SECONDS)
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            self.hub.watch(-1)

    def _serve_sse(self) -> None:
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "keep-alive")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()

        # An EventSource auto-reconnect sends the last `id:` it saw back as
        # Last-Event-ID; honouring it is what stops a reconnect from replaying
        # a transcript the window already rendered (and from double-counting
        # user_echo/result, which stuck the busy pulse for good).
        try:
            after = int(self.headers.get("Last-Event-ID", "") or 0)
        except ValueError:
            after = 0
        q = self.hub.subscribe(after)
        try:
            while True:
                self._hold_while_locked()
                try:
                    event = q.get(timeout=SSE_HEARTBEAT_SECONDS)
                except queue.Empty:
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
                    continue
                # Locked while this one waited: it goes out after the unlock.
                self._hold_while_locked()
                data = json.dumps(event, ensure_ascii=False)
                seq = event.get("seq")
                head = f"id: {seq}\n" if seq is not None else ""
                self.wfile.write(f"{head}data: {data}\n\n".encode("utf-8"))
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            self.hub.unsubscribe(q)


def launch_window(url: str) -> None:
    for candidate in EDGE_CANDIDATES:
        if Path(candidate).exists():
            subprocess.Popen([candidate, f"--app={url}"],
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            return
    if sys.platform.startswith("linux"):
        for name in LINUX_BROWSERS:
            found = shutil.which(name)
            if found:
                subprocess.Popen([found, f"--app={url}"], stdin=subprocess.DEVNULL,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                 start_new_session=True)
                return
    # Degraded but working: a normal browser tab (plan Phase 0 decision matrix).
    import webbrowser
    webbrowser.open(url)


# --- the app's own updates (updater.py, wiki/updater.md) -------------------------
# Made by serve() in every run; `active` only in a real window, like the
# heartbeat, so no gate and no dev run ever asks GitHub. None where updater.py
# is not installed: a Linux server gets its updates from the Windows window.
UPDATER = None


def working_tabs() -> int:
    """Conversations an update would cut off: a turn in flight, or one waiting
    out the usage wall to carry on by itself."""
    with _SESSIONS_LOCK:
        sessions = list(Handler.sessions.values())
    return sum(1 for s in sessions if s.alive() and (s.busy or s.at_wall))


def restart_into(job: dict, httpd: ThreadingHTTPServer) -> None:
    """Hand the swap to updater.py's helper and leave the way a closed window
    does: the open conversations are written down first, and the new server
    (same port, same token) reopens them."""
    import updater
    argv, skip = [], False
    for arg in sys.argv[1:]:
        if skip:
            skip = False
        elif arg == "--port":
            skip = True
        elif arg != "--reattach" and not arg.startswith("--port="):
            argv.append(arg)
    updater.hand_over(job, httpd.server_address[1], Handler.token, argv)
    if RESTORE:
        save_restore(owner=False)
    # The helper waits for this process: a CLI that will not end must not
    # keep the person looking at a dead window.
    timer = threading.Timer(20.0, os._exit, args=(0,))
    timer.daemon = True
    timer.start()
    stop_all(Handler.sessions)
    httpd.shutdown()


def idle_watchdog(hub: Hub, sessions: dict[str, ClaudeSession],
                  httpd: ThreadingHTTPServer, grace: float) -> None:
    """Server lifetime is tied to the window: last client gone -> shut down.

    Every tab dies with it. `sessions` is the live registry, not a copy, so a
    tab opened after this thread started is stopped too.
    """
    # Give the window time to make its first connection before arming.
    time.sleep(grace)
    while True:
        if hub.idle_seconds() > IDLE_SHUTDOWN_SECONDS:
            # The list as the window left it, BEFORE the processes go: what
            # was open is what the next launch reopens.
            if RESTORE:
                save_restore(owner=False)
            stop_all(sessions)
            if Handler.login:
                Handler.login.cancel()   # a login left waiting for its code
            threading.Thread(target=httpd.shutdown, daemon=True).start()
            return
        time.sleep(1.0)


def serve(cwd: Path, open_window: bool, verbose: bool,
          port: int = 0, keep_alive: bool = False, reattach: bool = False) -> None:
    global _restore_pending, UPDATER
    # --serve keeps one token across restarts (persistent_token); a window
    # launched from a shortcut gets a fresh one every time, as it always has.
    token = persistent_token() if keep_alive else secrets.token_urlsafe(32)
    # Started by updater.py: the window is already open, on this port and this
    # token. Popped, so no child process inherits it.
    handed = os.environ.pop("PCG_REATTACH_TOKEN", "")
    if reattach and len(handed) >= 32:
        token = handed
    port = port or free_port()
    endpoint = f"http://127.0.0.1:{port}"
    hub = Hub()

    Handler.token = token
    Handler.hub = hub
    Handler.claude_bin = find_claude()
    Handler.sessions = {}
    Handler.active = ""
    # No boot tab: the window opens on the home state and nothing spawns until
    # the user picks a project or session (user decision 2026-08-23 — launching
    # the app must not open a conversation). --cwd still seeds the recents list
    # below, so the shortcut's project is one click away.

    try:
        httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    except OSError as exc:
        raise SystemExit(f"cannot listen on 127.0.0.1:{port} ({exc}). "
                         "Is the server already running?") from exc
    httpd.daemon_threads = True
    httpd.verbose = verbose  # type: ignore[attr-defined]

    url = f"{endpoint}/?t={token}"
    if verbose:
        print(f"[server] cwd     : {cwd}")
        if keep_alive:
            # The token stays in its file, not in a log a systemd journal keeps.
            print(f"[server] listening: {endpoint}/?t=<{config_dir() / 'token'}>",
                  flush=True)
        else:
            print(f"[server] listening: {url}", flush=True)

    threading.Thread(target=lock_watch, daemon=True).start()
    remember_recent(cwd)
    # Before the window opens, so its first /api/tabs already lists them.
    # Each is a Popen that returns at once; the CLIs boot while Edge does.
    # The last window still on its way out: wait for it off-thread, and the
    # resumed tabs' `resumed` events make the window ask for the list again.
    if RESTORE:
        if _pid_alive(load_restore().get("pid")):
            _restore_pending = True
            threading.Thread(target=restore_boot, args=(True,), daemon=True).start()
        else:
            restore_boot(False)
    # Fill _META_CACHE while Edge is still starting, so the sidebar's first
    # /api/projects waits on a scan already under way instead of starting one.
    threading.Thread(target=list_projects, daemon=True).start()
    # --serve outlives every window: an SSH drop must not take the
    # conversations with it, and the next tunnel finds them still running.
    if not keep_alive:
        threading.Thread(target=idle_watchdog,
                         args=(hub, Handler.sessions, httpd, 30.0),
                         daemon=True).start()
    # A real window or --serve only: --no-window is a dev or test run, and a
    # `claude update` landing mid-test would respawn its tabs under it.
    if open_window or keep_alive:
        global HEARTBEAT_ACTIVE
        HEARTBEAT_ACTIVE = True
        threading.Thread(target=heartbeat_loop, args=("serve" if keep_alive else "window",),
                         daemon=True).start()
        threading.Thread(target=cli_update_loop,
                         args=(Handler.claude_bin, lambda: Handler.respawn_for_account(),
                               CLI_UPDATE_EVERY if keep_alive else None),
                         daemon=True).start()
    if not keep_alive:
        try:
            import updater
        except ImportError:
            pass
        else:
            UPDATER = updater.Updater(APP_VERSION, HERE)
            # A gate turns it on with its own stub address (updater.release_base).
            UPDATER.active = open_window or bool(os.environ.get("PCG_UPDATE_URL"))
            if open_window:
                threading.Thread(
                    target=UPDATER.loop,
                    args=(lambda: load_ui_settings().get("update.check", True),),
                    daemon=True).start()
    if open_window and not reattach:
        launch_window(url)

    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if RESTORE:
            save_restore(owner=False)
        stop_all(Handler.sessions)


def main() -> None:
    # The edition decides the static folder, the window title and the version
    # number, and nothing else. Rebinding the module globals every reader
    # already looks at beats threading a parameter through serve().
    global UI_EDITION, STATIC_DIR, APP_TITLE, APP_VERSION, REMOTE, RESTORE

    parser = argparse.ArgumentParser(description="Persian RTL front-end for Claude Code")
    parser.add_argument("--cwd", default=os.getcwd(),
                        help="project directory the CLI runs in")
    parser.add_argument("--no-window", action="store_true",
                        help="do not launch Edge (dev mode)")
    parser.add_argument("--quiet", action="store_true", help="suppress console logging")
    parser.add_argument("--ui", choices=sorted({*EDITIONS, *EDITION_ALIASES}), default=UI_EDITION,
                        help="kept for old shortcuts: every value serves the terminal edition")
    parser.add_argument("--serve", action="store_true",
                        help="for a window on another machine (SSH tunnel): no window "
                             f"here, port {SERVE_PORT} unless --port, a token kept in "
                             "~/.config/persian-claude/token, and no idle shutdown")
    parser.add_argument("--port", type=int, default=0,
                        help="listen on this port (default: a free one; "
                             f"{SERVE_PORT} with --serve)")
    parser.add_argument("--restore", action="store_true",
                        help="reopen last run's conversations and keep the list even "
                             "with --no-window (gates; set PCG_STATE_DIR)")
    parser.add_argument("--reattach", action="store_true",
                        help="started by updater.py: the window is already open")
    args = parser.parse_args()

    REMOTE = args.serve
    # Terminal edition in a real window only: a --no-window dev or gate run
    # must neither reopen the user's conversations nor overwrite their list.
    RESTORE = args.restore or (edition_of(args.ui) == "terminal" and not args.serve
                               and not args.no_window)
    UI_EDITION = edition_of(args.ui)
    folder, APP_TITLE, APP_VERSION = EDITIONS[UI_EDITION]
    STATIC_DIR = HERE / folder
    if REMOTE:
        # Several servers open at once are several windows with one title
        # otherwise; the taskbar has to say which machine each one is.
        APP_TITLE = f"{APP_TITLE} — {socket.gethostname()}"

    # The desktop shortcut runs pythonw.exe, a GUI-subsystem binary with no
    # console: sys.stderr is None there. print() is a silent no-op in that
    # case, but log_message's sys.stderr.write is not — it raises inside
    # send_response, before a single byte reaches the socket, so the window
    # gets ERR_EMPTY_RESPONSE instead of the UI. No console -> no logging.
    serve(cwd=Path(args.cwd).resolve(),
          open_window=not (args.no_window or args.serve),
          verbose=not args.quiet and sys.stderr is not None,
          port=args.port or (SERVE_PORT if args.serve else 0),
          keep_alive=args.serve, reattach=args.reattach)


if __name__ == "__main__":
    main()

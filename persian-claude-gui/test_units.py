"""The pure server-side helpers behind the statusline and clipboard paste.

No server, no CLI, no cost. Run: C:\\Python314\\python.exe test_units.py

Both of these guard failure modes that produce no error message at all —
`run_statusline` swallowed a non-zero exit for months, and `save_pasted_file`
takes bytes straight off a POST body — and since A1 it is also the ONLY layer
that can refuse a non-image attachment out loud, because the CLI's own `@path`
read hands back a null and says nothing.
"""
import base64
import http.client
import json
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import server  # noqa: E402

fails = []


def check(name, cond):
    print(("  OK   " if cond else "  FAIL ") + name)
    if not cond:
        fails.append(name)


# The app is Windows-only (cmd.exe for `!` and the statusLine, `D:\` paths from
# the CLI). Off Windows these checks cannot mean anything, so they are counted
# as skipped rather than failed -- and never skipped on the machine that ships.
skipped = []


def check_win(name, cond):
    if os.name == "nt":
        check(name, cond)
    else:
        print("  SKIP " + name + " (Windows-only)")
        skipped.append(name)


print("ansi_segments")
segs = server.ansi_segments("\x1b[1;34mD:/p\x1b[0m \x1b[2m|\x1b[0m \x1b[38;5;172mX\x1b[0m")
check("bold+basic fg on one run", segs[0] == {"text": "D:/p", "bold": True, "fg": "#3b8eea"})
check("reset clears style", segs[1] == {"text": " "})
check("dim without colour", segs[2] == {"text": "|", "dim": True})
check("256-colour fg resolves", segs[4]["fg"] == "#d78700")
check("plain text is one run", server.ansi_segments("plain") == [{"text": "plain"}])
check("empty in, empty out", server.ansi_segments("") == [])
check("truecolour fg", server.ansi_segments("\x1b[38;2;255;0;16mz")[0]["fg"] == "#ff0010")
check("background fg pair", server.ansi_segments("\x1b[41;97mz")[0]
      == {"text": "z", "bg": "#cd3131", "fg": "#ffffff"})
check("bare ESC[m resets", server.ansi_segments("\x1b[1ma\x1b[mb")[1] == {"text": "b"})
check("cursor moves are dropped", server.ansi_segments("a\x1b[2Kb") == [{"text": "ab"}])
check("greyscale ramp end", server.xterm_color(255) == "#eeeeee")
check("cube corner", server.xterm_color(231) == "#ffffff")

print("is_stderr_notice: CLI advice is not drawn as an error")
check("the SEP-2352 issuer notice is a notice",
      server.is_stderr_notice("[mcp-sdk] SEP-2352: stored OAuth credential has no 'issuer' stamp "
                              "(pre-upgrade storage or provider not round-tripping the value)."))
check("a real CLI error is not", not server.is_stderr_notice("Error: Invalid API key"))
check("nor another mcp-sdk line", not server.is_stderr_notice("[mcp-sdk] connection refused"))

print("run_statusline: cmd.exe quote stripping")
# The regression this was written for: a command whose exe path is quoted,
# which is every statusLine running node/python out of "C:\Program Files\...".
# shell=True fed that to `cmd /c` and cmd ate the outer quotes.
quoted = f'"{sys.executable}" -c "import sys; sys.stdout.write(sys.stdin.read())"'
check_win("quoted exe path survives",
          server.run_statusline(quoted, {"cwd": "D:/x"}) == [{"text": '{"cwd": "D:/x"}'}])
check("a failing command is None", server.run_statusline("exit 1", {}) is None)
check("and a command's output comes back on this OS's own shell",
      server.run_statusline("echo pcg-sl", {}) == [{"text": "pcg-sl"}])

print("--serve on Linux (wiki/linux-ssh.md): shell, folders, token, cookie")
if os.name == "nt":
    check("Windows keeps cmd /s /c", server.shell_command("x").endswith('/s /c "x"'))
else:
    check("POSIX runs sh -c", server.shell_command("x") == ["/bin/sh", "-c", "x"])
    check("and `!` takes the user's $SHELL", server.shell_command("x", "/bin/zsh")[0] == "/bin/zsh")
_fs = Path(tempfile.mkdtemp(prefix="pcg-fs-"))
try:
    for name in ("b-dir", "A-dir", ".hidden", "پوشه"):
        (_fs / name).mkdir()
    (_fs / "file.txt").write_text("x", encoding="utf-8")
    (_fs / ".git").mkdir()
    listing = server.list_dirs(str(_fs))
    check("list_dirs: folders only, hidden left out, sorted without case",
          listing["dirs"] == ["A-dir", "b-dir", "پوشه"])
    check("and it says whether the folder is a repo, and where up is",
          listing["git"] is True and listing["parent"] == str(_fs.resolve().parent))
    check("a file is not a folder", server.list_dirs(str(_fs / "file.txt")) is None)
    check("nor is a path that does not exist", server.list_dirs(str(_fs / "nope")) is None)
    check("an empty path starts at home", server.list_dirs("")["path"] == str(Path.home().resolve()))

    _real_xdg = os.environ.get("XDG_CONFIG_HOME")
    os.environ["XDG_CONFIG_HOME"] = str(_fs / "cfg")
    try:
        first = server.persistent_token()
        check("persistent_token: the same token across restarts",
              len(first) >= 32 and server.persistent_token() == first)
        token_file = _fs / "cfg" / "persian-claude" / "token"
        check("kept in the config folder", token_file.read_text(encoding="ascii").strip() == first)
        if os.name != "nt":
            check("and readable by this user alone", (token_file.stat().st_mode & 0o777) == 0o600)
        token_file.write_text("short\n", encoding="ascii")
        check("a damaged file is replaced, not trusted", server.persistent_token() != "short")
    finally:
        if _real_xdg is None:
            os.environ.pop("XDG_CONFIG_HOME", None)
        else:
            os.environ["XDG_CONFIG_HOME"] = _real_xdg
finally:
    shutil.rmtree(_fs, ignore_errors=True)


class _CookieProbe:
    _cookie_name = server.Handler._cookie_name

    def __init__(self, host, port=8765):
        self.headers = {"Host": host} if host is not None else {}
        self.server = type("S", (), {"server_address": ("127.0.0.1", port)})()


check("the cookie is named for the port the BROWSER sees (two tunnels, one remote port)",
      _CookieProbe("127.0.0.1:8701")._cookie_name() == "pcg_token_8701"
      and _CookieProbe("127.0.0.1:8702")._cookie_name() == "pcg_token_8702")
check("and falls back to the server's own port with no Host",
      _CookieProbe(None)._cookie_name() == "pcg_token_8765"
      and _CookieProbe("[::1]:9000")._cookie_name() == "pcg_token_9000")

print("statusline_payload: the CLI's own shape (fKn, 2.1.284)")
# A statusLine script prints what it is handed. With six fields it printed the
# folder and the style and nothing else -- the user's report, 2026-09-29.
CATALOGUE = [{"value": "default", "resolvedModel": "claude-sonnet-5-5",
              "description": "Sonnet 5.5 · Efficient for routine tasks"},
             {"value": "opus", "resolvedModel": "claude-opus-5-5",
              "description": "Opus 5.5 · Most capable"}]
check("display name is the catalogue's, not the id",
      server.model_display_name("claude-opus-5-5", CATALOGUE) == "Opus 5.5")
check("an unknown id falls back to itself",
      server.model_display_name("claude-x", CATALOGUE) == "claude-x")
check("no settings model resolves to the default entry",
      server.resolve_model(None, CATALOGUE) == "claude-sonnet-5-5")
check("an alias resolves through the catalogue",
      server.resolve_model("opus", CATALOGUE) == "claude-opus-5-5")
last = {"input_tokens": 10, "output_tokens": 500, "cache_creation_input_tokens": 1000,
        "cache_read_input_tokens": 49_000}
sl = server.statusline_payload({
    "session_id": "s1", "cwd": "D:/p", "model_id": "claude-sonnet-5-5",
    "model_name": "Sonnet 5.5", "version": "2.1.284", "output_style": "caveman",
    "effort": "medium", "usage": last, "window": 1_000_000,
    "cost": {"total_cost_usd": 0.5, "total_lines_added": 3, "model_usage": {}},
    "rate_limits": {"five_hour": {"utilization": 28, "resets_at": 1}, "seven_day":
                    {"utilization": 21.04, "resets_at": 2}},
    "cache": {"requests": 2, "read": 54, "write": 36, "input": 10}})
cw = sl["context_window"]
check("context: input + cache creation + cache read",
      cw["total_input_tokens"] == 50_010 and cw["context_window_size"] == 1_000_000)
check("context: used/remaining rounded like nmn()",
      (cw["used_percentage"], cw["remaining_percentage"]) == (5, 95))
check("model, effort and style reach the script",
      sl["model"] == {"id": "claude-sonnet-5-5", "display_name": "Sonnet 5.5"}
      and sl["effort"] == {"level": "medium"} and sl["output_style"] == {"name": "caveman"})
check("5h and 7d quotas as used_percentage",
      sl["rate_limits"] == {"five_hour": {"used_percentage": 28, "resets_at": 1},
                            "seven_day": {"used_percentage": 21, "resets_at": 2}})
check("cache hit ratio is reads over all input",
      sl["prompt_cache"]["hit_ratio"] == 0.54 and sl["prompt_cache"]["requests"] == 2)
check("cost keeps the CLI's keys and drops the rest",
      sl["cost"] == {"total_cost_usd": 0.5, "total_lines_added": 3})
bare = server.statusline_payload({"cwd": "D:/p"})
check("before any message: zeros and null percentages, like the CLI",
      bare["context_window"]["total_input_tokens"] == 0
      and bare["context_window"]["used_percentage"] is None)
check("an unknown quota, effort or cache is left out, never invented",
      not {"rate_limits", "effort", "prompt_cache"} & set(bare))

print("last_main_usage / _note_usage: where the context figure comes from")
with tempfile.TemporaryDirectory() as tmp:
    tr = Path(tmp) / "t.jsonl"
    tr.write_text("\n".join(json.dumps(r) for r in [
        {"type": "assistant", "message": {"usage": {"input_tokens": 1}}},
        {"type": "assistant", "isSidechain": True, "message": {"usage": {"input_tokens": 99}}},
        {"type": "user", "message": {}},
    ]) + "\nnot json\n", encoding="utf-8")
    check("a resume reads the last MAIN-thread usage back from disk",
          server.last_main_usage(tr) == {"input_tokens": 1})
    check("no transcript, no usage", server.last_main_usage(Path(tmp) / "none") is None)
noted = server.ClaudeSession(Path("D:/p"), None, "claude.exe")   # no hub: nothing publishes
noted._sl = {"cache": {"requests": 0, "read": 0, "write": 0, "input": 0}}
for _ in range(3):   # partial messages: one request, three events, one id
    noted._note_usage({"id": "m1", "usage": {"input_tokens": 5, "cache_read_input_tokens": 7}})
noted._note_usage({"id": "m2", "usage": {"input_tokens": 1}})
check("one API request counts once however many events carry it",
      noted._sl["cache"] == {"requests": 2, "read": 7, "write": 0, "input": 6}
      and noted._sl["usage"] == {"input_tokens": 1})

print("save_pasted_file: the image branch, unchanged by A1")
png = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"0" * 32).decode()
path = server.save_pasted_file("image/png", png)
check("writes a .png and returns its path", path is not None and path.endswith(".png")
      and Path(path).read_bytes().startswith(b"\x89PNG"))
not_image = server.save_pasted_file("text/html", png)
check("a non-image media type is never stored as an image (a .bin for Read)",
      not_image is not None and not_image.endswith(".bin"))
check("rejects bad base64", server.save_pasted_file("image/png", "not!base64") is None)
check("rejects empty payload", server.save_pasted_file("image/png", "") is None)
oversize = base64.b64encode(b"0" * (server.MAX_IMAGE_BYTES + 1)).decode()
check("rejects oversize", server.save_pasted_file("image/png", oversize) is None)
if path:
    os.remove(path)

print("save_pasted_file: a text file (A1)")
# Everything the CLI would refuse here refuses SILENTLY on its side (a null
# return plus telemetry), so each of these is a case that would otherwise reach
# the model as a message with an attachment that was never attached.
b64 = lambda raw: base64.b64encode(raw).decode()   # noqa: E731
written = []


def saved(raw, name, media_type=""):
    p = server.save_pasted_file(media_type, b64(raw), name)
    if p:
        written.append(p)
    return p

report = saved("گزارش ماهانه ۱۴۰۴\n".encode("utf-8"), "گزارش ماهانه.txt")
check("a Persian-named text file lands under PASTE_DIR",
      report is not None and Path(report).parent == server.PASTE_DIR)
check("its bytes are the bytes that were sent",
      report is not None
      and Path(report).read_bytes() == "گزارش ماهانه ۱۴۰۴\n".encode("utf-8"))
check("the name survives, the grammar characters do not",
      report is not None and "گزارش ماهانه" in Path(report).name
      and not (set('"#\\/') & set(Path(report).name)))

quoted = saved(b"salam", 'note"weird#L1-2.txt')
check("a name carrying `\"` or `#` is stripped of both",
      quoted is not None and not (set('"#') & set(Path(quoted).name))
      and Path(quoted).suffix == ".txt")

png_named = saved(b"this is text, not a png", "x.png")
pdf_named = saved(b"this is text, not a pdf", "x.pdf")
check("text behind an image or .pdf name is stored as .txt",
      png_named is not None and png_named.endswith(".txt")
      and pdf_named is not None and pdf_named.endswith(".txt"))

zip_raw = b"PK\x03\x04\x14\x00\x00\x00\x08\x00"
bundle = saved(zip_raw, "bundle.zip")
check("a binary is spilled byte for byte under its own extension",
      bundle is not None and bundle.endswith(".zip")
      and Path(bundle).read_bytes() == zip_raw)
big = saved(b"a" * (server.MAX_TEXT_BYTES + 1), "big.log")
check("256 KiB + 1 is spilled too (2026-12-01), not refused",
      big is not None and big.endswith(".log"))
fits = saved(b"a" * server.MAX_TEXT_BYTES, "just-fits.log")
check("256 KiB exactly is accepted", fits is not None)
check("past MAX_SPILL_BYTES is refused at our door",
      saved(b"a" * (server.MAX_SPILL_BYTES + 1), "huge.log") is None)

print("build_message_blocks: @ for what the CLI reads, a path for the rest")
text_of = lambda paths: server.build_message_blocks("x", paths)[-1]["text"]  # noqa: E731
check("text within 256 KiB is an @-mention",
      text_of([fits]) == f'x @"{fits}"')
check("text past 256 KiB is a labelled path for Read",
      text_of([big]) == f'x {server.READ_PATH_LABEL} "{big}"')
check("a binary is a labelled path for Read",
      text_of([bundle]) == f'x {server.READ_PATH_LABEL} "{bundle}"')

utf16 = saved("سلام".encode("utf-16"), "notepad.txt")
check("a UTF-16 BOM file is re-encoded as UTF-8 (the CLI reads UTF-8)",
      utf16 is not None and Path(utf16).read_bytes() == "سلام".encode("utf-8"))

escaped = saved(b"nope", "..\\..\\x.txt")
check("a traversal-shaped name stays inside PASTE_DIR",
      escaped is not None and Path(escaped).parent == server.PASTE_DIR
      and ".." not in Path(escaped).name)

for p in written:
    os.remove(p)

print("build_message_blocks: the mention is QUOTED")
# The one line that matters in both editions. The CLI's unquoted mention form is
# `@([^\s]+)\b`, so an unquoted temp path under `C:\Users\ali reza\` attaches
# `C:\Users\ali` and reports success. Revert the quotes in server.py and this
# fails — that is what it is for.
spaced = Path(tempfile.gettempdir()) / "pcg unit test.txt"
spaced.write_text("salam", encoding="utf-8")
blocks = server.build_message_blocks("hi", [str(spaced)])
check("a non-image attachment becomes @\"<path>\"",
      blocks == [{"type": "text", "text": f'hi @"{spaced}"'}])
spaced.unlink()

print("PermissionBroker: AskUserQuestion is a question, not an approval")
# Every one of these fails SILENTLY in production: the question simply never
# reaches the user, or reaches the CLI with an empty answer, and the model says
# "the user did not answer" as though they had walked away.


class _Hub:
    def __init__(self):
        self.events = []

    def publish(self, event):
        self.events.append(event)


def _answer(broker, request_id, **kw):
    """Answer from another thread, the way the window does."""
    threading.Thread(target=lambda: (time.sleep(0.05),
                                     broker.respond(request_id, **kw)),
                     daemon=True).start()


hub = _Hub()
broker = server.PermissionBroker(hub)
broker.set_posture("autoApprove", True)
broker.session_allow.add(server.ASK_TOOL)

# Under «خودکار» AND remembered — both silent paths — a question must still ask.
holder = {}


def _run():
    holder["result"] = broker.request(server.ASK_TOOL, {"questions": []}, "t1")


thread = threading.Thread(target=_run, daemon=True)
thread.start()
time.sleep(0.3)
asked = [e for e in hub.events if e.get("subtype") == "permission_request"]
check("auto-approve posture cannot swallow a question", len(asked) == 1)
if asked:
    _answer(broker, asked[0]["request_id"], decision="allow", remember=False,
            tool_name=server.ASK_TOOL, answers={"Tea or coffee?": "Coffee"})
thread.join(timeout=5)
check("the answer reaches the caller verbatim",
      holder.get("result", {}).get("answers") == {"Tea or coffee?": "Coffee"})

# An ordinary tool under the same posture must still be approved silently —
# the guard above must not have disarmed the posture itself.
check("an ordinary tool is still auto-approved",
      broker.request("Bash", {"command": "x"}, "t2").get("decision") == "allow")

# respond() ignores a non-dict; a garbage `answers` must not become updatedInput.
broker2 = server.PermissionBroker(_Hub())
holder2 = {}
thread2 = threading.Thread(
    target=lambda: holder2.update(
        r=broker2.request("Write", {"file_path": "x"}, "t3")), daemon=True)
thread2.start()
time.sleep(0.3)
pending = list(broker2._pending)
if pending:
    broker2.respond(pending[0], "allow", False, "Write", answers="not-a-dict")
thread2.join(timeout=5)
check("a non-dict answers payload is dropped", holder2.get("r", {}).get("answers") is None)

print("session_meta: opening a session must not reorder the sidebar")
# The exact line shapes the CLI writes at SPAWN, before a word is exchanged --
# plus the isMeta `user` line a SessionStart hook produces. If any of these
# counted, clicking a session would bump it to the top of the list.
OPEN_ONLY = [
    '{"type":"mode","mode":"default","timestamp":"2026-08-08T12:00:00.000Z"}',
    '{"type":"attachment","attachment":{},"timestamp":"2026-08-08T12:00:00.000Z"}',
    '{"type":"file-history-snapshot","timestamp":"2026-08-08T12:00:00.000Z"}',
    '{"type":"user","isMeta":true,"message":{"content":"hook output"},'
    '"timestamp":"2026-08-08T12:00:00.000Z"}',
]
SPOKEN = ('{"type":"user","message":{"content":[{"type":"text","text":"سلام"}]},'
          '"timestamp":"2026-08-01T09:00:00.000Z"}')

with tempfile.TemporaryDirectory() as tmp:
    transcript = Path(tmp) / "s.jsonl"
    transcript.write_text("\n".join([SPOKEN, *OPEN_ONLY]) + "\n", encoding="utf-8")
    first, _, spoken = server.session_meta(transcript)
    check("the first prompt still reads", first == "سلام")
    check("spawn-only lines do not count as activity",
          spoken == server.iso_epoch("2026-08-01T09:00:00.000Z"))
    # And the value it replaces really would have moved: mtime is now-ish.
    check("mtime would have said otherwise",
          transcript.stat().st_mtime - spoken > 3600)

    empty = Path(tmp) / "e.jsonl"
    empty.write_text("\n".join(OPEN_ONLY) + "\n", encoding="utf-8")
    check("a transcript with nothing said falls back to mtime",
          server.session_meta(empty)[2] is None)

check("Z-suffixed ISO parses", server.iso_epoch("2026-08-01T09:00:00.000Z") > 0)
check("garbage timestamp is dropped", server.iso_epoch("not-a-time") is None)

# --- background agents -------------------------------------------------------
# wiki/background-agents.md: registry state comes ONLY from the main
# transcript on disk. These lines are the synthetic shape of the three
# markers that contract describes, not a copy of a real transcript.


def _line(obj) -> str:
    # Compact, no spaces -- the real CLI writes jsonl this tight, and
    # build_agent_registry's cheap pre-filters (e.g. '"name":"Agent"') assume it.
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def _launch(tool_use_id, description, subagent_type="general-purpose", ts="2026-08-09T10:00:00.000Z"):
    return _line({
        "type": "assistant", "timestamp": ts,
        "message": {"role": "assistant", "content": [{
            "type": "tool_use", "id": tool_use_id, "name": "Agent",
            "input": {"description": description, "subagent_type": subagent_type},
        }]},
    })


def _ack_with_result(tool_use_id, agent_id, description, ts="2026-08-09T10:00:05.000Z"):
    # The toolUseResult sibling field -- present when the CLI's own record
    # carries it (wiki: authoritative source #1).
    return _line({
        "type": "user", "timestamp": ts,
        "toolUseResult": {"isAsync": True, "status": "async_launched",
                          "agentId": agent_id, "description": description,
                          "resolvedModel": "claude-fable-5"},
        "message": {"role": "user", "content": [{
            "tool_use_id": tool_use_id, "type": "tool_result",
            "content": [{"type": "text", "text": "Async agent launched successfully."}],
        }]},
    })


def _ack_text_only(tool_use_id, agent_id, ts="2026-08-09T10:01:05.000Z"):
    # No toolUseResult at all -- what actually streams live (wiki:
    # authoritative source #2, the fallback).
    text = ("Async agent launched successfully. (internal metadata)\n"
            f"agentId: {agent_id} (internal ID - do not mention to user.)")
    return _line({
        "type": "user", "timestamp": ts,
        "message": {"role": "user", "content": [{
            "tool_use_id": tool_use_id, "type": "tool_result",
            "content": [{"type": "text", "text": text}],
        }]},
    })


def _notification(task_id, tool_use_id, summary, ts, as_queue_op, with_result=True):
    content = (f"<task-notification>\n<task-id>{task_id}</task-id>\n"
              f"<tool-use-id>{tool_use_id}</tool-use-id>\n<status>completed</status>\n"
              f"<summary>{summary}</summary>\n")
    if with_result:
        content += "<result>the deliverable, with an escaped &amp; in it</result>\n"
    content += "</task-notification>"
    if as_queue_op:
        return _line({"type": "queue-operation", "operation": "enqueue",
                     "timestamp": ts, "content": content})
    return _line({"type": "user", "timestamp": ts, "message": {"role": "user", "content": content}})


print("build_agent_registry: the three markers, from synthetic transcript lines")
AGENT_A = "aaaaaaaaaaaaaaaa"     # toolUseResult-carrying ack
AGENT_B = "bbbbbbbbbbbbbbbb"     # text-only ack (no toolUseResult)
CMD_ID = "cmd0123456"           # a background COMMAND's short task-id

lines = [
    _launch("toolu_A", "Do the async thing"),
    _ack_with_result("toolu_A", AGENT_A, "Do the async thing"),
    _launch("toolu_B", "Do the other thing"),
    _ack_text_only("toolu_B", AGENT_B),
    _notification(AGENT_A, "toolu_A", 'Agent "Do the async thing" finished',
                 "2026-08-09T10:05:00.000Z", as_queue_op=True),
    _notification(CMD_ID, "toolu_C", 'Background command "echo hi" completed (exit code 0)',
                 "2026-08-09T10:06:00.000Z", as_queue_op=True, with_result=False),
]

with tempfile.TemporaryDirectory() as tmp:
    transcript = Path(tmp) / "reg.jsonl"
    transcript.write_text("\n".join(lines) + "\n", encoding="utf-8")

    registry = server.build_agent_registry(transcript)
    check("both agent launches are registered", set(registry) >= {AGENT_A, AGENT_B, CMD_ID})
    check("toolUseResult-carrying ack resolves kind+model",
          registry[AGENT_A]["kind"] == "agent" and registry[AGENT_A]["model"] == "claude-fable-5")
    check("toolUseResult-carrying ack's startedAt is the ack's own timestamp",
          registry[AGENT_A]["startedAt"] == server.iso_epoch("2026-08-09T10:00:05.000Z"))
    check("text-only ack still resolves the agentId",
          registry[AGENT_B]["kind"] == "agent" and registry[AGENT_B]["description"] == "Do the other thing")
    check("notification marks the agent completed with its summary",
          registry[AGENT_A]["completed"] is True
          and registry[AGENT_A]["summary"] == 'Agent "Do the async thing" finished')
    check("an unmatched task-id becomes a kind:command entry",
          registry[CMD_ID]["kind"] == "command" and registry[CMD_ID]["completed"] is True)
    check("a still-running agent (no notification yet) is not completed",
          registry[AGENT_B]["completed"] is False)

    # Duplicate notification for the SAME task-id -- last one wins, no new entry.
    before = len(registry)
    dup = _notification(AGENT_A, "toolu_A", 'Agent "Do the async thing" finished AGAIN',
                        "2026-08-09T10:07:00.000Z", as_queue_op=False)
    transcript.write_text(transcript.read_text(encoding="utf-8") + dup + "\n", encoding="utf-8")
    registry2 = server.build_agent_registry(transcript)
    check("a duplicate notification does not add an entry", len(registry2) == before)
    check("a duplicate notification overwrites (last one wins)",
          registry2[AGENT_A]["summary"] == 'Agent "Do the async thing" finished AGAIN')

print("build_agent_registry: background commands are seen at LAUNCH, not at finish (pcg-1p3)")


def _shell_use(tool_use_id, name, inp, ts="2026-10-08T10:00:00.000Z"):
    return _line({"type": "assistant", "timestamp": ts, "message": {"role": "assistant",
                  "content": [{"type": "tool_use", "id": tool_use_id, "name": name, "input": inp}]}})


def _shell_ack(tool_use_id, text, tur=None, ts="2026-10-08T10:00:01.000Z"):
    record = {"type": "user", "timestamp": ts, "message": {"role": "user", "content": [
        {"tool_use_id": tool_use_id, "type": "tool_result", "content": text}]}}
    if tur is not None:
        record["toolUseResult"] = tur
    return _line(record)


bg_lines = [
    # run_in_background, with the toolUseResult the transcript carries
    _shell_use("toolu_bg1", "Bash", {"command": "sleep 99", "description": "Long run",
                                     "run_in_background": True}),
    _shell_ack("toolu_bg1", "Command running in background with ID: bgaaaa111. Output ...",
               {"stdout": "", "backgroundTaskId": "bgaaaa111"}),
    # run_in_background, text only (the live stream has no toolUseResult)
    _shell_use("toolu_bg2", "PowerShell", {"command": "Start-Sleep 99", "run_in_background": True}),
    _shell_ack("toolu_bg2", "Command running in background with ID: bgbbbb222. Output ..."),
    # a FOREGROUND command the CLI moved to the background at its timeout
    _shell_use("toolu_bg3", "Bash", {"command": "rm -rf wb", "description": "Delete workspaces"}),
    _shell_ack("toolu_bg3", "Command did not complete within its 600s timeout and was moved "
               "to the background (ID: bgcccc333). Output is being written to: x",
               {"backgroundTaskId": "bgcccc333", "timedOutAfterMs": 600000}),
    # a Monitor
    _shell_use("toolu_bg4", "Monitor", {"command": "tail -f log", "description": "Watch the log"}),
    _shell_ack("toolu_bg4", "Monitor started (task bgdddd444, expires in 30m ...)"),
    # an ordinary foreground command: no entry
    _shell_use("toolu_fg", "Bash", {"command": "ls", "description": "List"}),
    _shell_ack("toolu_fg", "a.txt"),
    # TaskStop on the first; it writes no task-notification
    _shell_ack("toolu_stop", '{"message":"Successfully stopped task: bgaaaa111 (sleep 99)",'
               '"task_id":"bgaaaa111"}',
               {"message": "Successfully stopped task: bgaaaa111 (sleep 99)",
                "task_id": "bgaaaa111", "task_type": "local_bash"},
               ts="2026-10-08T10:00:05.000Z"),
    # the second finishes normally
    _notification("bgbbbb222", "toolu_bg2", 'Background command "Start-Sleep 99" completed',
                  "2026-10-08T10:00:09.000Z", as_queue_op=True, with_result=False),
]

with tempfile.TemporaryDirectory() as tmp:
    transcript = Path(tmp) / "bg.jsonl"
    transcript.write_text("\n".join(bg_lines) + "\n", encoding="utf-8")
    reg = server.build_agent_registry(transcript)
    status = {k: server._agent_status(e, True, None) for k, e in reg.items()}
    check("four background tasks registered, the foreground `ls` is not",
          set(reg) == {"bgaaaa111", "bgbbbb222", "bgcccc333", "bgdddd444"})
    check("a running command reads running, with its own description",
          status.get("bgcccc333") == "running"
          and reg["bgcccc333"]["description"] == "Delete workspaces"
          and reg["bgcccc333"]["kind"] == "command")
    check("a Monitor reads running", status.get("bgdddd444") == "running")
    check("no description falls back to the command",
          reg["bgbbbb222"]["description"] == "Start-Sleep 99")
    check("TaskStop marks it stopped (no notification is ever written)",
          status.get("bgaaaa111") == "stopped")
    check("a notification still completes a launch-registered command",
          status.get("bgbbbb222") == "completed")

print("build_agent_registry: a resumed or waiting agent is running, not finished")


def _resume(tool_use_id, agent_id, ts):
    result = {"success": True, "message": f"Resuming agent {agent_id[:7]}", "resumedAgentId": agent_id}
    return _shell_ack(tool_use_id, json.dumps(result, separators=(",", ":")), result, ts)


def _event_note(task_id, event, ts):
    return _line({"type": "queue-operation", "operation": "enqueue", "timestamp": ts, "content":
                  f'<task-notification>\n<task-id>{task_id}</task-id>\n<summary>Monitor event: "w"</summary>'
                  f"\n<event>{event}</event>\n</task-notification>"})


RE_ID = "cccccccccccccccc"
DONE, WAIT = 'Agent "Fix" finished', 'Agent "Fix" is waiting on its own background work'
first_run = [
    _launch("toolu_R0", "Fix", ts="2026-12-27T10:00:00.000Z"),
    _ack_with_result("toolu_R0", RE_ID, "Fix", ts="2026-12-27T10:00:01.000Z"),
    _notification(RE_ID, "toolu_R0", DONE, "2026-12-27T10:05:00.000Z", as_queue_op=True),
]
resume = _resume("toolu_R1", RE_ID, "2026-12-27T10:06:00.000Z")
late_copy = _notification(RE_ID, "toolu_R0", DONE, "2026-12-27T10:06:30.000Z", as_queue_op=False)
waiting = _notification(RE_ID, "toolu_R1", WAIT, "2026-12-27T10:08:00.000Z", as_queue_op=True)
waiting_copy = _notification(RE_ID, "toolu_R1", WAIT, "2026-12-27T10:08:01.000Z", as_queue_op=False)
final = _notification(RE_ID, "toolu_R1", DONE, "2026-12-27T10:09:00.000Z", as_queue_op=True)

with tempfile.TemporaryDirectory() as tmp:
    def _state(name, rows, meta=None):
        path = Path(tmp) / f"{name}.jsonl"
        path.write_text("\n".join(rows) + "\n", encoding="utf-8")
        entry = server.build_agent_registry(path)[RE_ID]
        if meta is not None:
            (Path(tmp) / f"agent-{RE_ID}.meta.json").write_text(json.dumps(meta), encoding="utf-8")
            server._enrich_agent_meta(Path(tmp), entry)
        return server._agent_status(entry, True, None), entry

    check("finished before the resume", _state("r0", first_run)[0] == "completed")
    status, entry = _state("r1", first_run + [resume], {"finished": True})
    check("SendMessage puts it back to running, clock restarted, a stale `finished` flag ignored",
          status == "running" and entry["finishedAt"] is None
          and entry["startedAt"] == server.iso_epoch("2026-12-27T10:06:00.000Z"))
    check("the first run's late delivery does not finish the second",
          _state("r2", first_run + [resume, late_copy])[0] == "running")
    check("waiting on its own background work is still running",
          _state("r3", first_run + [resume, waiting, waiting_copy], {"finished": True})[0] == "running")
    check("the real ending finishes it, and a late waiting copy does not reopen it",
          _state("r4", first_run + [resume, waiting, final, waiting_copy])[0] == "completed")
    check("records a compaction copies back in do not revive it",
          _state("r5", first_run + [resume, final, first_run[0], first_run[1], resume])[0] == "completed")
    check("a user's stop after the resume still counts",
          _state("r6", first_run + [resume], {"stoppedByUser": True})[0] == "stopped")

    mon = Path(tmp) / "mon.jsonl"
    rows = [_shell_use("toolu_m", "Monitor", {"command": "tail", "description": "w"}),
            _shell_ack("toolu_m", "Monitor started (task bmon11111, expires in 30m ...)"),
            _event_note("bmon11111", "50%", "2026-12-27T10:01:00.000Z")]
    mon.write_text("\n".join(rows) + "\n", encoding="utf-8")
    check("a Monitor's event does not end the Monitor",
          server.build_agent_registry(mon)["bmon11111"]["completed"] is False)
    with mon.open("a", encoding="utf-8") as handle:
        handle.write(_event_note("bmon11111", "[Monitor expired after 30m with 1 event delivered.]",
                                 "2026-12-27T10:31:00.000Z") + "\n")
    check("its expiry does", server.build_agent_registry(mon)["bmon11111"]["completed"] is True)

print("build_agent_registry: the route is the parsed shape, not substring order")
# The three cheap markers ('"name":"Agent"', '"tool_result"',
# "task-notification") may FILTER a line but must never DECIDE its route: a
# notification carries the finished agent's own final text and can quote any
# of them. Measured across this machine's 315 real transcripts, a genuine
# notification is `queue-operation`+string (708) or `user`+string (273) and
# never a `user`+list -- so `type` plus the SHAPE of message.content is the
# CLI's actual contract, and a substring cascade only agrees with it by luck.


def _with_raw_marker(line, decoy):
    r"""Append a sibling field carrying `decoy` VERBATIM.

    Hand-built on purpose. The CLI escapes every quote inside the
    notification's own text, so a body quoting `"tool_result"` reaches the
    line as `\"tool_result\"` and no substring test can see it -- a marker
    OUTSIDE the JSON string is the only shape in which a substring cascade
    and the parsed record can disagree, and disagreeing is exactly what
    dropped the notification (leaving the agent "running" forever).
    """
    return line[:-1] + f',"noise":{decoy}}}'


AGENT_C = "cccccccccccccccc"   # its notification line also reads "tool_result"
AGENT_D = "dddddddddddddddd"   # its notification line also reads "name":"Agent"

with tempfile.TemporaryDirectory() as tmp:
    transcript = Path(tmp) / "noisy.jsonl"
    transcript.write_text("\n".join([
        _launch("toolu_C", "Quote a tool result"),
        _ack_with_result("toolu_C", AGENT_C, "Quote a tool result"),
        _with_raw_marker(
            _notification(AGENT_C, "toolu_C", 'Agent "Quote a tool result" finished',
                          "2026-08-09T11:00:00.000Z", as_queue_op=False),
            '{"type":"tool_result"}'),
        _launch("toolu_D", "Quote a launch"),
        _ack_text_only("toolu_D", AGENT_D),
        _with_raw_marker(
            _notification(AGENT_D, "toolu_D", 'Agent "Quote a launch" finished',
                          "2026-08-09T11:01:00.000Z", as_queue_op=False),
            '{"name":"Agent"}'),
    ]) + "\n", encoding="utf-8")

    noisy = server.build_agent_registry(transcript)
    check('a notification whose line also reads "tool_result" still completes its agent',
          noisy.get(AGENT_C, {}).get("completed") is True)
    check('a notification whose line also reads "name":"Agent" still completes its agent',
          noisy.get(AGENT_D, {}).get("completed") is True)
    check("launch -> ack -> notification still yields a completed entry with its description",
          noisy.get(AGENT_D, {}).get("description") == "Quote a launch"
          and noisy[AGENT_D]["summary"] == 'Agent "Quote a launch" finished')

print("build_agent_registry: a tool_result that merely MENTIONS a launch mints nothing")
# Measured: 3 such entries across this machine's real transcripts, every one
# of them stuck at completed=False, i.e. reporting "running" for the life of
# the process. Reading a wiki page or another session's transcript is enough --
# the quoted text carries the CLI's own launch line, agentId and all. Only the
# join to a pending `Agent` tool_use says this ack is real.
with tempfile.TemporaryDirectory() as tmp:
    transcript = Path(tmp) / "mention.jsonl"
    transcript.write_text(_line({
        "type": "user", "timestamp": "2026-08-09T12:00:00.000Z",
        "message": {"role": "user", "content": [{
            "tool_use_id": "toolu_READ", "type": "tool_result",
            "content": [{"type": "text", "text":
                         "wiki/background-agents.md line 20:\n"
                         "Async agent launched successfully. (internal metadata)\n"
                         "agentId: 0123456789abcdef (internal ID)"}],
        }]},
    }) + "\n", encoding="utf-8")
    check("a quoted launch with no Agent tool_use behind it creates no entry",
          server.build_agent_registry(transcript) == {})

print("build_agent_registry: incremental parsing only reads appended bytes")
offsets = []
orig_tail = server._tail_lines


def _spy(path, offset):
    offsets.append(offset)
    return orig_tail(path, offset)


server._tail_lines = _spy
try:
    with tempfile.TemporaryDirectory() as tmp:
        transcript = Path(tmp) / "inc.jsonl"
        transcript.write_text(_launch("toolu_X", "first") + "\n"
                              + _ack_with_result("toolu_X", "c" * 16, "first") + "\n",
                              encoding="utf-8")
        server.build_agent_registry(transcript)
        check("first parse starts at offset 0", offsets[-1] == 0)
        size_after_first = transcript.stat().st_size

        with transcript.open("a", encoding="utf-8") as handle:
            handle.write(_launch("toolu_Y", "second") + "\n"
                         + _ack_with_result("toolu_Y", "d" * 16, "second") + "\n")
        registry3 = server.build_agent_registry(transcript)
        check("second parse resumes from where the first left off, not 0",
              offsets[-1] == size_after_first)
        check("both agents are visible after the incremental parse",
              {"c" * 16, "d" * 16} <= set(registry3))

        # Shrunk file (rotated/truncated) -- must fall back to a full rescan.
        transcript.write_text(_launch("toolu_Z", "third") + "\n"
                              + _ack_with_result("toolu_Z", "e" * 16, "third") + "\n",
                              encoding="utf-8")
        registry4 = server.build_agent_registry(transcript)
        check("a shrunk file rescans from 0", offsets[-1] == 0)
        check("a shrunk file's registry does not carry over stale agents",
              set(registry4) == {"e" * 16})
finally:
    server._tail_lines = orig_tail

print("agent_file_path: traversal guard")
with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    cwd = root / "proj"
    cwd.mkdir()
    old_projects_dir = server.PROJECTS_DIR
    server.PROJECTS_DIR = root / "projects"
    folder = server.PROJECTS_DIR / str(cwd).replace(":", "-").replace("\\", "-").replace("/", "-")
    folder.mkdir(parents=True)
    (folder / "sess.jsonl").write_text("{}\n", encoding="utf-8")
    subagents = folder / "sess" / "subagents"
    subagents.mkdir(parents=True)
    good_id = "abcdef0123456789"
    (subagents / f"agent-{good_id}.jsonl").write_text("{}\n", encoding="utf-8")
    outside = root / "projects" / "secret.jsonl"
    outside.write_text("{}\n", encoding="utf-8")

    try:
        check("a real agent id resolves inside the subagents folder",
              server.agent_file_path(cwd, "sess", good_id, "jsonl")
              == (subagents / f"agent-{good_id}.jsonl").resolve())
        for escape in ("../../secret", "..\\..\\secret", good_id + "/../../../secret"):
            check(f"traversal-shaped id is rejected: {escape}",
                  server.agent_file_path(cwd, "sess", escape, "jsonl") is None)
        for bad in ("ABCDEF0123456789", "abc", "not-hex-at-all!", ""):
            check(f"bad-charset/length id is rejected: {bad!r}",
                  server.agent_file_path(cwd, "sess", bad, "jsonl") is None)
        check("outside file was never touched", outside.is_file())
        check("an id with no matching file is rejected",
              server.agent_file_path(cwd, "sess", "f" * 16, "jsonl") is None)
    finally:
        server.PROJECTS_DIR = old_projects_dir

print("read_session: a bare-string <task-notification> survives replay")
with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    cwd = root / "proj2"
    cwd.mkdir()
    old_projects_dir = server.PROJECTS_DIR
    server.PROJECTS_DIR = root / "projects"
    folder = server.PROJECTS_DIR / str(cwd).replace(":", "-").replace("\\", "-").replace("/", "-")
    folder.mkdir(parents=True)
    notif = _notification("aaaa1111", "toolu_Q", "Agent finished",
                          "2026-08-09T10:08:00.000Z", as_queue_op=False)
    queue_op = _notification("aaaa1111", "toolu_Q", "Agent finished",
                             "2026-08-09T10:07:59.000Z", as_queue_op=True)
    # A skill load: the CLI injects the whole SKILL.md as ordinary
    # BLOCK-shaped content under isMeta:true -- shape modelled on the real
    # line in a04d070b-7743-41f0-9b4c-9c34756e0a78.jsonl. The CLI's own UI
    # never shows this; replaying it was one giant user bubble.
    skill_meta = _line({
        "type": "user", "isMeta": True, "timestamp": "2026-08-09T10:07:00.000Z",
        "message": {"role": "user", "content": [
            {"type": "text", "text": "Base directory for this skill: C:\\fake\\path\n\n"
                                     "# Some Skill\n\nlong SKILL.md body here..."},
        ]},
    })
    (folder / "s2.jsonl").write_text(
        queue_op + "\n" + skill_meta + "\n" + notif + "\n", encoding="utf-8")

    try:
        events = server.read_session(cwd, "s2")
        check("isMeta + queue-operation both stay filtered -- one event replays",
              len(events) == 1)
        check("it is a text block carrying the raw <task-notification> string",
              events[0]["message"]["content"][0]["type"] == "text"
              and events[0]["message"]["content"][0]["text"].startswith("<task-notification>"))
        check("the isMeta skill body never made it into replay",
              "SKILL.md" not in str(events))
        # Proof this needed a special case: today's envelope filter alone
        # WOULD have dropped it -- "task-notification" matches CLI_ENVELOPE_RE
        # the same as the noise it exists to drop.
        check("user_prompt_text alone (no special-case) would have dropped it",
              server.user_prompt_text(json.loads(notif)["message"]["content"]) is None)
    finally:
        server.PROJECTS_DIR = old_projects_dir

print("read_session: a folded mid-turn message (attachment/queued_command) survives replay")
# CLI 2.1.241: a message sent while a turn is running gets folded into it and
# written ONLY as an attachment line -- no type:"user" record anywhere in the
# file. Shape measured verbatim from a real transcript (see server.py's
# _normalize_transcript_event docstring / the task spec). queue-operation and
# isMeta stay filtered exactly as before.
with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    cwd = root / "proj3"
    cwd.mkdir()
    old_projects_dir = server.PROJECTS_DIR
    server.PROJECTS_DIR = root / "projects"
    folder = server.PROJECTS_DIR / str(cwd).replace(":", "-").replace("\\", "-").replace("/", "-")
    folder.mkdir(parents=True)

    ordinary_user = _line({
        "type": "user", "timestamp": "2026-08-23T23:35:00.000Z",
        "message": {"role": "user", "content": [{"type": "text", "text": "شروع کن"}]},
    })
    folded_prompt = "آهان یه نکنه دیگه بهتره لیست ایده ها رو یکم هم توضیح بدیم"
    queued_command = _line({
        "parentUuid": "p1", "isSidechain": False,
        "attachment": {
            "type": "queued_command",
            "prompt": [{"type": "text", "text": folded_prompt}],
            "commandMode": "prompt",
            "timestamp": "2026-08-23T23:36:12.318Z",
        },
        "type": "attachment", "uuid": "4df59347-6f31-4147-8f6e-4e89b1bb55c3",
        "timestamp": "2026-08-23T23:36:12.318Z", "userType": "external",
        "entrypoint": "sdk-cli", "cwd": "D:\\Project",
        "sessionId": "e9ecc3c6-…", "version": "2.1.241", "gitBranch": "HEAD",
    })
    queue_op_fold = _line({
        "type": "attachment", "timestamp": "2026-08-23T23:36:13.000Z",
        "attachment": {"type": "queue-operation", "operation": "enqueue"},
    })
    meta_user = _line({
        "type": "user", "isMeta": True, "timestamp": "2026-08-23T23:36:14.000Z",
        "message": {"role": "user", "content": [{"type": "text", "text": "hook noise"}]},
    })
    (folder / "s3.jsonl").write_text(
        "\n".join([ordinary_user, queued_command, queue_op_fold, meta_user]) + "\n",
        encoding="utf-8")

    try:
        events = server.read_session(cwd, "s3")
        check("exactly two events replay -- the ordinary user turn and the folded one",
              len(events) == 2)
        check("the ordinary user turn comes first, in order",
              events[0]["type"] == "user"
              and events[0]["message"]["content"][0]["text"] == "شروع کن")
        check("the folded queued_command's prompt text comes back as a user event",
              events[1]["type"] == "user"
              and events[1]["message"]["content"][0]["type"] == "text"
              and events[1]["message"]["content"][0]["text"] == folded_prompt)
    finally:
        server.PROJECTS_DIR = old_projects_dir

print("read_session: the interactive CLI's `!` lines replay as shell rows")
# A session started in the REAL TUI (not the wrapper) writes a `!` command and
# its output as TWO CONSECUTIVE bare-string user records -- shape copied
# verbatim from 328615cf-5f5c-4404-8de1-e7a41b02fc78.jsonl, CLI 2.1.259. Both
# are envelope-shaped, so CLI_ENVELOPE_RE dropped both and such a session
# replayed with no shell rows at all. They must survive AND be rejoined into
# the single-message shape splitBashBlocks() parses: its regex is anchored on
# <bash-input>, so a lone stdout record would render as prose, tags showing.
with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    cwd = root / "proj4"
    cwd.mkdir()
    old_projects_dir = server.PROJECTS_DIR
    server.PROJECTS_DIR = root / "projects"
    folder = server.PROJECTS_DIR / str(cwd).replace(":", "-").replace("\\", "-").replace("/", "-")
    folder.mkdir(parents=True)

    command = "git status --short"
    bash_input = _line({
        "type": "user", "isSidechain": False, "timestamp": "2026-09-04T01:23:47.900Z",
        "message": {"role": "user", "content": f"<bash-input> {command}</bash-input>"},
    })
    bash_output = _line({
        "type": "user", "isSidechain": False, "timestamp": "2026-09-04T01:23:48.041Z",
        "message": {"role": "user",
                    "content": "<bash-stdout>ok</bash-stdout><bash-stderr></bash-stderr>"},
    })
    after = _line({
        "type": "user", "timestamp": "2026-09-04T01:24:00.000Z",
        "message": {"role": "user", "content": [{"type": "text", "text": "ادامه بده"}]},
    })
    # Still noise, still dropped: the envelopes the filter actually exists for.
    reminder = _line({
        "type": "user", "timestamp": "2026-09-04T01:23:49.000Z",
        "message": {"role": "user", "content": "<system-reminder>ignore me</system-reminder>"},
    })
    (folder / "s4.jsonl").write_text(
        "\n".join([bash_input, bash_output, reminder, after]) + "\n", encoding="utf-8")

    try:
        events = server.read_session(cwd, "s4")
        check("the `!` pair folds into ONE event, and the typed turn follows",
              len(events) == 2)
        shell_text = events[0]["message"]["content"][0]["text"]
        check("the folded event carries the command and its output together",
              f"<bash-input> {command}</bash-input>" in shell_text
              and "<bash-stdout>ok</bash-stdout>" in shell_text)
        check("input comes before output, the order splitBashBlocks() requires",
              shell_text.index("<bash-input>") < shell_text.index("<bash-stdout>"))
        check("it is block-shaped, like every other replayed user turn",
              events[0]["type"] == "user"
              and events[0]["message"]["content"][0]["type"] == "text")
        check("the ordinary typed turn still replays after it",
              events[1]["message"]["content"][0]["text"] == "ادامه بده")
        check("a <system-reminder> is still dropped -- the filter still filters",
              "ignore me" not in str(events))
        # Proof this needed a special case, same as task-notification.
        check("user_prompt_text alone would have dropped the command",
              server.user_prompt_text(f"<bash-input> {command}</bash-input>") is None)
        # A `!` command must never become the session's title or preview.
        first, _title, _spoken = server.session_meta(folder / "s4.jsonl")
        check("session_meta still skips the `!` line and previews the typed turn",
              first == "ادامه بده")
    finally:
        server.PROJECTS_DIR = old_projects_dir

print("slow links: signatures dropped, history paged, preview stops early (2026-10-21)")
with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    cwd = root / "proj5"
    cwd.mkdir()
    old_projects_dir = server.PROJECTS_DIR
    server.PROJECTS_DIR = root / "projects"
    folder = server.PROJECTS_DIR / str(cwd).replace(":", "-").replace("\\", "-").replace("/", "-")
    folder.mkdir(parents=True)

    def said(text):
        return {"type": "user", "message": {"role": "user", "content": [{"type": "text", "text": text}]}}

    def thought(i):
        return {"type": "assistant", "message": {"role": "assistant", "content": [
            {"type": "thinking", "thinking": "", "signature": "S" * 4000},
            {"type": "redacted_thinking", "data": "D" * 100},
            {"type": "tool_use", "id": f"t{i}", "name": "Bash", "input": {"command": "ls"}}]}}

    def answered(i):
        return {"type": "user", "message": {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": f"t{i}", "content": "x" * 3000}]}}

    lines = []
    for turn in range(4):
        lines.append(said(f"turn {turn}"))
        for i in range(60):
            lines += [thought(i), answered(i)]
        lines.append({"type": "assistant", "message": {"role": "assistant", "content": [
            {"type": "text", "text": f"done {turn}"}]}})
    (folder / "s5.jsonl").write_text("\n".join(map(_line, lines)) + "\n", encoding="utf-8")
    try:
        events = server.read_session(cwd, "s5")
        check("a replayed thinking block keeps no signature and a redacted one no data",
              "SSSS" not in json.dumps(events) and "DDDD" not in json.dumps(events))
        live = server.drop_signatures({"type": "stream_event", "event": {
            "type": "content_block_delta", "delta": {"type": "signature_delta", "signature": "abc"}}})
        check("a live signature_delta is blanked, the event itself kept",
              live["event"]["delta"] == {"type": "signature_delta", "signature": ""})
        start = server.history_page_start(events, len(events))
        page = events[start:]
        check("the tail page is whole turns under the budget: it opens on what the person said",
              0 < start < len(events) and page[0]["message"]["content"][0].get("text", "").startswith("turn")
              and len(json.dumps(page)) < server.HISTORY_PAGE_BYTES * server.HISTORY_PAGE_SLACK)
        before = server.history_page_start(events, start)
        check("the page before it ends where the tail began and opens on a turn too",
              before < start and events[before]["message"]["content"][0].get("text", "").startswith("turn"))
        # A turn longer than the slack: cut mid-turn, but never between a call
        # and its answer.
        server.HISTORY_PAGE_BYTES, old_bytes = 20 * 1024, server.HISTORY_PAGE_BYTES
        try:
            cut = server.history_page_start(events, len(events))
        finally:
            server.HISTORY_PAGE_BYTES = old_bytes
        check("an over-long turn is cut before an assistant event that follows an answer",
              events[cut]["type"] == "assistant" and events[cut - 1]["type"] == "user"
              and cut > start)
        head = server.read_session(cwd, "s5", said=2)
        check("preview=2 stops reading after the second thing said",
              [e["message"]["content"][0].get("text") for e in head if server._says_something(e)]
              == ["turn 0", "done 0"] and len(head) < len(events))
    finally:
        server.PROJECTS_DIR = old_projects_dir

print("/rewind: the replay honours the cut, the walk goes back one message at a time (2026-12-09)")
with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    cwd = root / "proj6"
    cwd.mkdir()
    old_projects_dir = server.PROJECTS_DIR
    server.PROJECTS_DIR = root / "projects"
    folder = server.PROJECTS_DIR / str(cwd).replace(":", "-").replace("\\", "-").replace("/", "-")
    folder.mkdir(parents=True)

    def rec(kind, uid, parent, text=None, **extra):
        out = {"type": kind, "uuid": uid, "parentUuid": parent, **extra}
        if text is not None:
            out["message"] = {"role": kind, "content": [{"type": "text", "text": text}]}
        return out

    # The shape CLI 2.1.340 wrote: the removed rows stay, a rewound last-prompt
    # names the first of them, the next message hangs off the row before it.
    rewound = [
        rec("user", "u-1", None, "APPLE?"), rec("assistant", "a-1", "u-1", "APPLE"),
        rec("system", "s-1", "a-1"),
        rec("user", "u-2", "s-1", "BANANA?"), rec("attachment", "x-2", "u-2", attachment={}),
        rec("assistant", "a-2", "x-2", "BANANA"),
        rec("user", "u-3", "a-2", "CHERRY?"), rec("assistant", "a-3", "u-3", "CHERRY"),
        {"type": "last-prompt", "rewound": True, "cutUuid": "u-3", "leafUuid": "a-2"},
        {"type": "last-prompt", "rewound": True, "cutUuid": "u-2", "leafUuid": "a-1"},
        rec("user", "u-4", "s-1", "LIST?"), rec("assistant", "a-4", "u-4", "APPLE"),
    ]
    (folder / "s6.jsonl").write_text("\n".join(map(_line, rewound)) + "\n", encoding="utf-8")

    class FakeCli:
        """rewind_conversation as measured: the LAST message the CLI counts,
        or stale_target. `t-1` is drawn as a turn but not counted."""
        def __init__(self, counted, busy=0):
            self.counted, self.busy, self.calls = list(counted), busy, []
            self.session_id, self.history_cwd = "s6", cwd

        def control(self, subtype, **params):
            target = params["target_message_uuid"]
            self.calls.append(target)
            if self.busy:
                self.busy -= 1
                return {"subtype": "success", "response": {"rewound": False, "reason": "turn_running"}}
            if self.counted and self.counted[-1] == target:
                self.counted.pop()
                return {"subtype": "success", "response": {"rewound": True, "prefillText": target + " words"}}
            return {"subtype": "success", "response": {"rewound": False, "reason": "stale_target"}}

    try:
        texts = [e["message"]["content"][0]["text"] for e in server.read_session(cwd, "s6")]
        check("a replay leaves out what a rewind removed and keeps what came after it",
              texts == ["APPLE?", "APPLE", "LIST?", "APPLE"])
        live = [rec("user", "u-1", None, "one"), rec("assistant", "a-1", "u-1", "1"),
                rec("user", "u-2", "a-1", "two"), rec("assistant", "a-2", "u-2", "2"),
                rec("user", "t-1", "a-2", "<task-notification>done</task-notification>"),
                rec("user", "u-3", "t-1", "three"), rec("assistant", "a-3", "u-3", "3")]
        (folder / "s6.jsonl").write_text("\n".join(map(_line, live)) + "\n", encoding="utf-8")
        # FakeCli writes no marker, so the wait for one would run out each time.
        server.REWIND_WRITE_WAIT = 0.2
        cli = FakeCli(["u-1", "u-2", "u-3"], busy=1)
        got = server.rewind_session(cli, "u-2")
        check("rewind walks back newest first, steps over a turn the CLI does not count, waits out turn_running",
              got["ok"] and got["steps"] == 2 and got["cut"] == "u-2" and got["text"] == "u-2 words"
              and cli.calls == ["u-3", "u-3", "t-1", "u-2"] and cli.counted == ["u-1"])
        cli = FakeCli(["u-1", "u-3"])   # the CLI does not count u-2 at all
        got = server.rewind_session(cli, "u-2")
        check("a target the CLI refuses is a failure that still reports the steps it made",
              not got["ok"] and got["steps"] == 1 and got["cut"] == "u-3"
              and got["reason"] == "stale_target" and got["text"] is None)
        check("a uuid that is not one of the person's messages is refused before any control request",
              server.rewind_session(FakeCli([]), "a-1").get("error") == "no such message")
        marked = Path(tmp) / "marked.jsonl"
        marked.write_text(_line(rewound[8]) + "\n", encoding="utf-8")
        check("the marker wait sees a written cut and not another one",
              server._rewind_written(marked, "u-3") and not server._rewind_written(marked, "u-2"))
    finally:
        server.PROJECTS_DIR = old_projects_dir
        server.REWIND_WRITE_WAIT = 5.0

print("read_agent_events: after/next offset behaviour")
with tempfile.TemporaryDirectory() as tmp:
    agent_file = Path(tmp) / "agent-f00d.jsonl"
    agent_lines = [
        _line({"type": "user", "isSidechain": True,
              "message": {"role": "user", "content": "the agent's own prompt"}}),
        _line({"type": "attachment", "isSidechain": True, "attachment": {}}),
        _line({"type": "assistant", "isSidechain": True,
              "message": {"role": "assistant", "content": [{"type": "text", "text": "working..."}]}}),
    ]
    agent_file.write_text("\n".join(agent_lines) + "\n", encoding="utf-8")

    events, next1 = server.read_agent_events(agent_file, 0)
    check("isSidechain does not drop lines from an agent's own file",
          len(events) == 2 and events[0]["type"] == "user" and events[1]["type"] == "assistant")
    check("next counts raw lines, including the dropped attachment line", next1 == 3)

    events2, next2 = server.read_agent_events(agent_file, next1)
    check("polling again with after=next yields nothing new", events2 == [] and next2 == 3)

    with agent_file.open("a", encoding="utf-8") as handle:
        handle.write(_line({"type": "assistant", "isSidechain": True,
                            "message": {"role": "assistant",
                                       "content": [{"type": "text", "text": "done"}]}}) + "\n")
    events3, next3 = server.read_agent_events(agent_file, next1)
    check("after=<previous next> returns only the newly appended event",
          len(events3) == 1 and events3[0]["message"]["content"][0]["text"] == "done")
    check("next advances by exactly the appended line", next3 == 4)

print("read_agent_events: a half-written trailing line is not counted into next")
# Same straggler class _tail_lines() was written to avoid: the CLI is still
# mid-write on the transcript's last line when the poll lands.
with tempfile.TemporaryDirectory() as tmp:
    agent_file = Path(tmp) / "agent-half.jsonl"
    first = _line({"type": "assistant", "isSidechain": True,
                  "message": {"role": "assistant",
                             "content": [{"type": "text", "text": "first"}]}})
    second_full = _line({"type": "assistant", "isSidechain": True,
                        "message": {"role": "assistant",
                                   "content": [{"type": "text", "text": "second"}]}})
    truncated = second_full[:-8]   # cut mid-record, no trailing newline yet
    agent_file.write_text(first + "\n" + truncated, encoding="utf-8")

    events, next1 = server.read_agent_events(agent_file, 0)
    check("only the complete line is returned",
          len(events) == 1 and events[0]["message"]["content"][0]["text"] == "first")
    check("the truncated trailing line is NOT counted into next", next1 == 1)

    # The CLI finishes writing the record.
    with agent_file.open("a", encoding="utf-8") as handle:
        handle.write(second_full[len(truncated):] + "\n")
    events2, next2 = server.read_agent_events(agent_file, next1)
    check("re-reading from the same `next` now returns the completed line",
          len(events2) == 1 and events2[0]["message"]["content"][0]["text"] == "second")
    check("next advances past it once complete", next2 == 2)

print("read_agent_events: isMeta lines are dropped before normalisation, same as read_session")
with tempfile.TemporaryDirectory() as tmp:
    agent_file = Path(tmp) / "agent-meta.jsonl"
    # Shape modelled on the real skill-load line -- block content
    # under isMeta:true, which _normalize_transcript_event() cannot filter
    # because it discards the isMeta flag on its way out.
    skill_meta = _line({
        "type": "user", "isSidechain": True, "isMeta": True,
        "message": {"role": "user", "content": [
            {"type": "text", "text": "Base directory for this skill: C:\\fake\\path\n\n"
                                     "# Some Skill\n\nlong SKILL.md body here..."},
        ]},
    })
    normal = _line({"type": "assistant", "isSidechain": True,
                    "message": {"role": "assistant",
                               "content": [{"type": "text", "text": "working..."}]}})
    agent_file.write_text(skill_meta + "\n" + normal + "\n", encoding="utf-8")

    events, next1 = server.read_agent_events(agent_file, 0)
    check("the isMeta skill-load line never reaches the agent drawer",
          len(events) == 1 and events[0]["type"] == "assistant")
    check("next still counts the isMeta line -- it's complete, just filtered", next1 == 2)

print("_agent_status: an agent orphaned by a killed-then-resumed process reports stopped")
# --resume keeps session_id stable across a kill (B-9.8), so `live` alone
# can't distinguish this process's agents from a prior, now-dead process's.
OLD_ACK = server.iso_epoch("2026-08-09T10:00:00.000Z")
NEW_SPAWN = server.iso_epoch("2026-08-09T10:05:00.000Z")
NEW_ACK = server.iso_epoch("2026-08-09T10:06:00.000Z")
orphan = {"completed": False, "startedAt": OLD_ACK}
fresh = {"completed": False, "startedAt": NEW_ACK}
check("an ack from BEFORE the current process's spawn is stopped, not running",
      server._agent_status(orphan, True, NEW_SPAWN) == "stopped")
check("an ack from AFTER the current process's spawn is still running",
      server._agent_status(fresh, True, NEW_SPAWN) == "running")
check("completed wins regardless of age", server._agent_status(
    {"completed": True, "startedAt": OLD_ACK}, True, NEW_SPAWN) == "completed")
check("not live is stopped regardless of age",
      server._agent_status(fresh, False, NEW_SPAWN) == "stopped")
check("no spawned_at falls back to the live-only check",
      server._agent_status(orphan, True, None) == "running")

# --- pinned / archived path lists -------------------------------------------
# Both toggles and the "forget this project" sweep are the same few lines of
# case-insensitive matching — exactly the kind of thing that works on the path
# you typed and fails on the one Windows handed you.
with tempfile.TemporaryDirectory() as tmp:
    store = Path(tmp) / "pinned.json"
    server.toggle_in_list(store, r"C:\Users\Lion\Proj", True)
    check("pin writes the path", server._load_paths(store) == [r"C:\Users\Lion\Proj"])
    server.toggle_in_list(store, r"c:\users\lion\proj", True)
    check("pinning the same path in another case does not duplicate it",
          server._load_paths(store) == [r"c:\users\lion\proj"])
    server.toggle_in_list(store, r"C:\USERS\LION\PROJ", False)
    check("unpin matches case-insensitively", server._load_paths(store) == [])

    # drop_project_from_lists sweeps all three files; it used to name only two,
    # so a removed project would come back pinned the next time it was opened.
    olds = (server.RECENTS_FILE, server.ARCHIVED_FILE, server.PINNED_FILE)
    try:
        server.RECENTS_FILE = Path(tmp) / "r.json"
        server.ARCHIVED_FILE = Path(tmp) / "a.json"
        server.PINNED_FILE = Path(tmp) / "p.json"
        for f in (server.RECENTS_FILE, server.ARCHIVED_FILE, server.PINNED_FILE):
            server.toggle_in_list(f, r"D:\Work\App", True)
        server.drop_project_from_lists(r"d:\work\app")
        check("removing a project forgets it in recents, archived AND pinned",
              not any(server._load_paths(f) for f in
                      (server.RECENTS_FILE, server.ARCHIVED_FILE, server.PINNED_FILE)))
    finally:
        server.RECENTS_FILE, server.ARCHIVED_FILE, server.PINNED_FILE = olds

# --- project display names ---------------------------------------------------
# The store is a DICT, unlike the three lists above — _load_paths would take it
# and hand back [] with no error, which is the whole reason these are separate.
print("set_project_name: the display-name override")
with tempfile.TemporaryDirectory() as tmp:
    old_names = server.NAMES_FILE
    olds = (server.RECENTS_FILE, server.ARCHIVED_FILE, server.PINNED_FILE)
    try:
        server.NAMES_FILE = Path(tmp) / "names.json"
        check("a missing file reads as an empty dict", server._load_names() == {})

        in_force = server.set_project_name(r"D:\Work\App", " برنامه‌ی کاری ")
        check("Persian name round-trips through the file",
              server._load_names() == {r"D:\Work\App": "برنامه‌ی کاری"})
        check("the name in force comes back stripped", in_force == "برنامه‌ی کاری")
        check("lookup is case-insensitive",
              server._names_lower().get(r"d:\work\app") == "برنامه‌ی کاری")

        # Same folder, the case Windows handed us this time.
        server.set_project_name(r"d:\WORK\app", "دومی")
        check("renaming in another case replaces rather than duplicates",
              list(server._load_names().values()) == ["دومی"])

        check("a name longer than NAME_MAX is capped",
              len(server.set_project_name(r"D:\Work\App", "ب" * 200)) == server.NAME_MAX)

        check_win("an empty name reports the folder's own name",
                  server.set_project_name(r"D:\Work\App", "   ") == "App")
        check("and deletes the override entirely", server._load_names() == {})

        server.NAMES_FILE.write_text("{ not json", encoding="utf-8")
        check("a corrupt file reads as an empty dict", server._load_names() == {})
        server.NAMES_FILE.write_text('["a list"]', encoding="utf-8")
        check("a list-shaped file reads as an empty dict", server._load_names() == {})

        # A removed project must not leave its name behind for the next folder
        # created at the same path.
        server.RECENTS_FILE = Path(tmp) / "r2.json"
        server.ARCHIVED_FILE = Path(tmp) / "a2.json"
        server.PINNED_FILE = Path(tmp) / "p2.json"
        server.set_project_name(r"D:\Work\App", "برنامه")
        server.drop_project_from_lists(r"d:\work\app")
        check("removing a project forgets its display name too",
              server._load_names() == {})
    finally:
        server.NAMES_FILE = old_names
        server.RECENTS_FILE, server.ARCHIVED_FILE, server.PINNED_FILE = olds

print("pins: a message pinned by its own uuid, per conversation")
with tempfile.TemporaryDirectory() as tmp:
    old_pins = server.PINS_FILE
    try:
        server.PINS_FILE = Path(tmp) / "pins.json"
        check("no pins yet is an empty list", server.load_pins("sess-aaaaaaaa") == [])
        server.set_pin("sess-aaaaaaaa", "uuid-1111", "اول", True)
        rows = server.set_pin("sess-aaaaaaaa", "uuid-2222", "x" * 200, True)
        check("pins keep the order they were made in, labels capped",
              [r["uuid"] for r in rows] == ["uuid-1111", "uuid-2222"] and len(rows[1]["label"]) == 80)
        check("another conversation's pins are its own", server.load_pins("sess-bbbbbbbb") == [])
        rows = server.set_pin("sess-aaaaaaaa", "uuid-1111", "", False)
        check("unpinning drops that message only", [r["uuid"] for r in rows] == ["uuid-2222"])
        server.set_pin("sess-aaaaaaaa", "uuid-2222", "", False)
        check("the last unpin forgets the conversation",
              "sess-aaaaaaaa" not in json.loads(server.PINS_FILE.read_text(encoding="utf-8")))
        check("an id is a uuid, never a path", not server.MARK_ID_RE.match("../../etc")
              and server.MARK_ID_RE.match("54f679f2-9318-41be-93b5-39ce9b8b629d"))
    finally:
        server.PINS_FILE = old_pins
ev = server._normalize_transcript_event({"type": "assistant", "uuid": "dcc1f12b-6db3",
    "timestamp": "2026-09-29T12:10:48.344Z", "message": {"content": [{"type": "text", "text": "x"}]}})
check("history keeps each message's uuid and time for the marks",
      ev.get("uuid") == "dcc1f12b-6db3" and ev.get("timestamp") == "2026-09-29T12:10:48.344Z")
# pcg-ahh.2: an answered question replays as the Questions row, so the
# transcript's toolUseResult rides on in the live stream's spelling.
_qs = [{"question": "کدام؟", "options": [{"label": "A"}]}]
ev = server._normalize_transcript_event({"type": "user", "toolUseResult": {
    "questions": _qs, "answers": {"کدام؟": "A"}, "extra": "dropped"},
    "message": {"content": [{"type": "tool_result", "tool_use_id": "t", "content": "ok"}]}})
check("an answered question's structured result replays as tool_use_result",
      ev.get("tool_use_result") == {"questions": _qs, "answers": {"کدام؟": "A"}})
ev = server._normalize_transcript_event({"type": "user", "toolUseResult": {"stdout": "x"},
    "message": {"content": [{"type": "tool_result", "tool_use_id": "t", "content": "ok"}]}})
check("...and any other tool's result does not", "tool_use_result" not in ev)

# --- resume prefill ----------------------------------------------------------
# After /api/session/resume the bar stayed blank until the first turn: every
# source that fills it (system/init, result, usage, statusline) waits for the
# CLI to process a message. The three facts below are already known at spawn.
# What can go wrong is silent in both directions -- a stale generation painting
# a dead session's numbers over the new one, or a machine with no statusLine
# taking the whole prefill down with it.
print("_publish_resume_prefill: the bar is filled before the first turn")

PREFILL_ID = "resumed-0123456789"
PREFILL_CWD = Path("D:/proj")


def _stub_session(hub):
    """A ClaudeSession with no subprocess: __init__ spawns nothing, and control()
    is the only thing _publish_resume_prefill needs from the live CLI."""
    session = server.ClaudeSession(PREFILL_CWD, hub, "claude.exe")
    session.session_id = PREFILL_ID
    session._generation = 1
    session.asked = []

    def _control(subtype, timeout=None, wait=True, **params):
        session.asked.append(subtype)
        session.params = getattr(session, "params", {})
        session.params[subtype] = params
        if subtype == "get_context_usage":
            return {"subtype": "success", "response": {
                "percentage": 12.5, "totalTokens": 125, "maxTokens": 1000,
                "rawMaxTokens": 1000, "model": "claude-opus-5-5",
                "autoCompactThreshold": 967, "isAutoCompactEnabled": True,
                "categories": [{"name": "Messages", "tokens": 100, "color": "purple",
                                "kind": "used", "extra": "dropped"}]}}
        if subtype == "get_usage":
            return {"subtype": "success", "response": {
                "session": {"total_cost_usd": 0.42},
                "rate_limits": {"five_hour": {"utilization": 7},
                                "model_scoped": [{"display_name": "Fable",
                                                  "utilization": 7, "resets_at": None}]}}}
        return {"subtype": "error", "error": f"unexpected: {subtype}"}

    session.control = _control
    return session


_old_statusline_command = server.statusline_command
_old_run_statusline = server.run_statusline
try:
    # The machine HAS a statusLine: echo the payload back so the JSON the
    # script is handed can be read out of the published text. The runner is
    # stubbed (its cmd.exe quoting has its own Windows check above), so what
    # is asserted here -- the order and the payload -- runs on every platform.
    server.statusline_command = lambda: "echo"
    server.run_statusline = lambda command, payload: [{"text": json.dumps(payload)}]

    prefill_hub = _Hub()
    _stub_session(prefill_hub)._publish_resume_prefill(1)
    check("the resumed event carries the session id and the cwd",
          prefill_hub.events == [{"type": "wrapper", "subtype": "resumed",
                                   "session_id": PREFILL_ID, "cwd": str(PREFILL_CWD)}])

    # Usage and the statusline now run for EVERY spawn, from _fetch_init_info
    # -- a fresh conversation showed no bar at all until its first answer.
    spawn_hub = _Hub()
    spawned = _stub_session(spawn_hub)
    spawned.init_info = {"models": [
        {"value": "default", "resolvedModel": "claude-sonnet-5-5",
         "description": "Sonnet 5.5 · Efficient for routine tasks"},
        {"value": "opus", "resolvedModel": "claude-opus-5-5",
         "description": "Opus 5.5 · Most capable"}]}
    spawned._publish_usage(1, True)
    kinds = [e.get("subtype") for e in spawn_hub.events]
    # TWO usage events, cost before context: get_context_usage after a turn is
    # tens of seconds on a machine with a large ~/.claude, and one merged patch
    # meant the fast, always-available cost and quota numbers waited for it --
    # and were dropped entirely when it never came.
    # The statusline runs between them, on the fast half, and once more when
    # the slow half names a context window it did not have.
    check("usage, then the statusline, then the slow context, then the bar again",
          kinds == ["usage", "statusline", "usage", "statusline"])
    check("cost does not wait on the slow context breakdown",
          "cost" in spawn_hub.events[0] and "context" in spawn_hub.events[2])
    usage = {}
    for event in spawn_hub.events:
        if event.get("subtype") == "usage":
            usage.update(event)   # merged the way the renderer merges them
    check("usage carries the CLI's own numbers, not client arithmetic",
          (usage.get("context"), usage.get("cost"), usage.get("quota")) == (12.5, 0.42, 7))
    check("the composer bar gets the whole rate_limits object, per-model rows included",
          usage.get("limits", {}).get("model_scoped", [{}])[0].get("display_name") == "Fable")
    check("...and the context by category, with the auto-compact threshold",
          usage.get("context_detail") == {"total": 125, "max": 1000, "raw_max": 1000,
              "model": "claude-opus-5-5", "threshold": 967,
              "categories": [{"name": "Messages", "tokens": 100, "color": "purple", "kind": "used"}]})
    check("get_usage skips the seven-day behaviors scan nothing reads",
          spawned.params.get("get_usage") == {"skip_behaviors": True})
    statusline = next((e for e in spawn_hub.events
                       if e.get("subtype") == "statusline"), {})
    payload = json.loads(statusline.get("text") or "{}")
    check("the statusline script is handed the session's own id",
              payload.get("session_id") == PREFILL_ID)
    check("and the model the settings resolve to, by its display name",
              payload.get("model") == {"id": "claude-sonnet-5-5",
                                       "display_name": "Sonnet 5.5"})
    check("and the 5h window as used_percentage",
              payload.get("rate_limits", {}).get("five_hour", {}).get("used_percentage") == 7)

    # A restart while this thread was still starting up: publishing anything
    # now writes the dead session's numbers into the live one's bar.
    stale_hub = _Hub()
    stale = _stub_session(stale_hub)
    stale._publish_resume_prefill(0)
    check("a stale generation publishes nothing", stale_hub.events == [])
    check("a stale generation does not even ask the CLI", stale.asked == [])

    # statusline_command() returns None on a machine that configured none --
    # the silent-skip path, which must not take usage down with it.
    server.statusline_command = lambda: None
    bare_hub = _Hub()
    _stub_session(bare_hub)._publish_usage(1, True)
    check("no statusLine configured still publishes usage",
          [e.get("subtype") for e in bare_hub.events] == ["usage", "usage"])
finally:
    server.statusline_command = _old_statusline_command
    server.run_statusline = _old_run_statusline

# --- concurrent tabs ---------------------------------------------------------
# N conversations at once, each its own ClaudeSession + PermissionBroker,
# distinguished ONLY by the tab their TabHub stamps on every event. What can go
# wrong here is invisible until it is expensive: one tab's events rendered into
# another, a bucket that grows for a week because nothing resets it any more, or
# a resume that starts a SECOND CLI on a transcript one is already appending to.


def _drain(q):
    out = []
    while True:
        try:
            out.append(q.get_nowait())
        except queue.Empty:
            return out


print("TabHub: every publish carries its tab")
live_hub = server.Hub()
tab_a = server.TabHub(live_hub, "tab-a")
tab_b = server.TabHub(live_hub, "tab-b")
tab_a.publish({"type": "wrapper", "subtype": "x"})
tab_b.publish({"type": "wrapper", "subtype": "y"})

client = live_hub.subscribe()
replayed = _drain(client)
check("a new client replays every bucket", len(replayed) == 2)
check("each event carries the tab that published it",
      {e["subtype"]: e["tab"] for e in replayed} == {"x": "tab-a", "y": "tab-b"})
tab_a.publish({"type": "wrapper", "subtype": "z"})
check("a live publish reaches the connected client, tagged",
      [(e["subtype"], e["tab"]) for e in _drain(client)] == [("z", "tab-a")])

print("Hub.reset(tab): one bucket, not the server")
tab_a.reset()
check("the reset event itself is tagged with the tab it cleared",
      [(e["subtype"], e["tab"]) for e in _drain(client)] == [("reset", "tab-a")])
check("tab A's history is gone, tab B's is untouched, and the reset replays",
      {(e["subtype"], e["tab"]) for e in _drain(live_hub.subscribe())}
      == {("y", "tab-b"), ("reset", "tab-a")})

print("Hub: replay history is capped PER TAB")
# The bound matters now: six long-lived tabs never reset, where the
# single-session server used to bound this by accident on every project switch.
capped = server.Hub()
_old_max = server.HISTORY_MAX
try:
    server.HISTORY_MAX = 5
    noisy = server.TabHub(capped, "loud")
    quiet = server.TabHub(capped, "quiet")
    quiet.publish({"n": -1})
    for n in range(8):
        noisy.publish({"n": n})
    kept = _drain(capped.subscribe())
finally:
    server.HISTORY_MAX = _old_max
check("a busy tab is capped at HISTORY_MAX",
      [e["n"] for e in kept if e["tab"] == "loud"] == [3, 4, 5, 6, 7])
check("the cap is per tab, so a quiet tab keeps its one event",
      [e["n"] for e in kept if e["tab"] == "quiet"] == [-1])
check("the Hub's bound is 5000 and nothing else rebinds the name",
      server.HISTORY_MAX == 5000 and server.PROMPT_HISTORY_MAX == 300)

print("Hub: the latest state events outlive the cap")
# The model menu vanished from every long-lived tab after a reload: the one
# init_info its spawn published had been pushed out by streamed deltas.
sticky = server.Hub()
try:
    server.HISTORY_MAX = 5
    long_tab = server.TabHub(sticky, "long")
    long_tab.publish({"type": "wrapper", "subtype": "init_info", "info": {"models": ["m"]}})
    long_tab.publish({"type": "wrapper", "subtype": "effort", "effort": "low"})
    long_tab.publish({"type": "wrapper", "subtype": "effort", "effort": "high"})
    for n in range(8):
        long_tab.publish({"type": "stream_event", "n": n})
    replay = _drain(sticky.subscribe())
    resumed = _drain(sticky.subscribe(after=replay[-1]["seq"] - 2))
    long_tab.publish({"type": "wrapper", "subtype": "effort", "effort": "max"})
    fresh = _drain(sticky.subscribe())
    long_tab.reset()
    after_reset = _drain(sticky.subscribe())
finally:
    server.HISTORY_MAX = _old_max
check("a dropped init_info and the LATEST dropped effort replay first, in order",
      [e.get("subtype") or e.get("n") for e in replay[:2]] == ["init_info", "effort"]
      and replay[1]["effort"] == "high" and all(e.get("replayed") for e in replay))
check("then the bucket, unchanged",
      [e.get("n") for e in replay[2:]] == [3, 4, 5, 6, 7])
check("a cursor resume gets only what it missed, no sticky repeat",
      [e.get("n") for e in resumed] == [6, 7])
check("a sticky event still in the bucket is not sent twice",
      [e.get("effort") for e in fresh if e.get("subtype") == "effort"] == ["max"]
      and fresh[0].get("subtype") == "init_info")
check("reset forgets the sticky state with the bucket",
      [e.get("subtype") for e in after_reset] == ["reset"])

print("Hub.cut: a rewound tab replays nothing from the cut on, state kept")
cutting = server.Hub()
cut_tab = server.TabHub(cutting, "c")
other_tab = server.TabHub(cutting, "o")
cut_tab.publish({"type": "wrapper", "subtype": "user_echo", "uuid": "u-1", "text": "one"})
cut_tab.publish({"type": "assistant", "n": 1})
cut_tab.publish({"type": "wrapper", "subtype": "user_echo", "uuid": "u-2", "text": "two"})
cut_tab.publish({"type": "assistant", "n": 2})
cut_tab.publish({"type": "wrapper", "subtype": "usage", "usage": {}})
other_tab.publish({"type": "wrapper", "subtype": "user_echo", "uuid": "u-2", "text": "elsewhere"})
cutting.cut("c", "u-2")
after_cut = _drain(cutting.subscribe())
check("the cut message and what followed it are gone; earlier turns, state and other tabs stay",
      [(e["tab"], e.get("uuid") or e.get("n") or e.get("subtype")) for e in after_cut]
      == [("c", "u-1"), ("c", 1), ("c", "usage"), ("o", "u-2")])

print("Hub.drop(tab): a closed tab replays nothing, ever")
closing = server.Hub()
server.TabHub(closing, "gone").publish({"subtype": "old"})
server.TabHub(closing, "stays").publish({"subtype": "kept"})
closing.drop("gone")
check("the closed tab's bucket is dropped entirely",
      [e["subtype"] for e in _drain(closing.subscribe())] == ["kept"])
# The stopped session's reader thread is still draining a dying pipe and
# publishes wrapper/cli_exited a few ms later. Measured on the running server:
# it lands after drop(), and without this it re-creates the bucket -- which
# then replays to every window for the life of the server.
server.TabHub(closing, "gone").publish({"subtype": "cli_exited"})
check("a late event from a closed tab does not resurrect its bucket",
      [e["subtype"] for e in _drain(closing.subscribe())] == ["kept"])

print("Hub: an SSE reconnect resumes at its cursor instead of replaying")
# The third way to stick the busy pulse (parity-chrome.md): an EventSource
# auto-reconnect used to replay the whole backlog, so a drop landing mid-turn
# re-counted user_echo (+1) with only one result left to pay it back.
resumed = server.Hub()
rtab = server.TabHub(resumed, "t")
rtab.publish({"subtype": "user_echo"})
rtab.publish({"subtype": "result"})
first = _drain(resumed.subscribe())
check("every published event is stamped with a monotonic seq",
      [e["seq"] for e in first] == [1, 2])
rtab.publish({"subtype": "late"})
check("a reconnect with a cursor replays only what the window missed",
      [e["subtype"] for e in _drain(resumed.subscribe(first[-1]["seq"]))]
      == ["late"])
check("a fresh window (no cursor) still replays everything",
      len(_drain(resumed.subscribe())) == 3)
check("seq is global, so within-bucket order survives the filter",
      [e["seq"] for e in _drain(resumed.subscribe(1))] == [2, 3])

print("Hub: a fresh window is told which of its events are BACKLOG")
# The window has give-back paths -- a cancelled queued message hands its text
# back to the composer -- and a fresh window replays the WHOLE history, so a
# cancellation from an hour ago used to be re-delivered on every reload and grow
# a zombie draft. A cursor-resume is deliberately NOT marked: those events have
# never reached that window, so they are live-equivalent.
marked = server.Hub()
mtab = server.TabHub(marked, "t")
mtab.publish({"subtype": "history"})
stored = marked._history["t"][0]
fresh_backlog = _drain(marked.subscribe())
check("a fresh window's backlog is marked replayed",
      [e.get("replayed") for e in fresh_backlog] == [True])
check("the stored event itself is untouched -- the mark rides on a copy",
      "replayed" not in stored and stored is not fresh_backlog[0])
mtab.publish({"subtype": "later"})
cursor_backlog = _drain(marked.subscribe(1))
check("a cursor-resume is not marked: those events are new to that window",
      [e.get("subtype") for e in cursor_backlog] == ["later"]
      and "replayed" not in cursor_backlog[0])
watcher = marked.subscribe(2)          # caught up: nothing to replay
mtab.publish({"subtype": "live"})
live_seen = _drain(watcher)
check("and a live event is never marked",
      [e.get("subtype") for e in live_seen] == ["live"]
      and "replayed" not in live_seen[0])


class _StubSession:
    """A ClaudeSession's tab-facing surface: no subprocess, no CLI."""

    def __init__(self, session_id, alive=True, cwd="D:/x"):
        self.session_id = session_id
        self.cwd = Path(cwd)
        self.spawned_at = 1.0
        self.broker = None
        self.hub = None
        self.stopped = False
        self._alive = alive

    def alive(self):
        return self._alive

    def stop(self):
        self.stopped = True
        self._alive = False


print("tab_running: resume ADOPTS a live tab and spawns for anything else")
# Two CLI processes appending to one .jsonl is corruption, so "already open"
# has to be answered before a resume spawns anything.
tabs = {
    "t1": _StubSession("sess-A"),
    "t2": _StubSession("sess-B", alive=False),   # killed; its transcript is idle
    "t3": _StubSession(None),                    # spawned, no first turn yet
}
check("a live tab on that session is adopted", server.tab_running(tabs, "sess-A") == "t1")
check("a DEAD tab is not adopted -- resume spawns a new one",
      server.tab_running(tabs, "sess-B") is None)
check("a session nobody is running spawns", server.tab_running(tabs, "sess-C") is None)
check("an empty session id never matches the tab that has none yet",
      server.tab_running(tabs, "") is None)

print("GET /api/tabs: a conversation blocked on a dialog says so, read-only")
# The window paints a per-tab status dot, and «منتظر تأیید» is the one state it
# cannot derive on its own the moment it connects: the request that is blocking
# that CLI was published before this window existed and only reaches it when the
# SSE backlog replays. So the snapshot carries the fact, once, as a boolean.


class _TabsStub(_StubSession):
    """Everything tabs_payload reads that the tab-facing stub above does not
    carry. The payload grows a field per feature; this gate is about one."""

    busy = False

    def __getattr__(self, name):        # noqa: D105 - anything newer is None
        return None


_perm_broker = server.PermissionBroker(_Hub())
_idle_tab, _blocked_tab = _TabsStub("sess-idle"), _TabsStub("sess-blocked")
_blocked_tab.broker = _perm_broker
threading.Thread(
    target=lambda: _perm_broker.request("Write", {"file_path": "x"}, "tu-block"),
    daemon=True).start()
time.sleep(0.3)
_saved_tabs = (server.Handler.sessions, server.Handler.active)
server.Handler.sessions = {"idle": _idle_tab, "blocked": _blocked_tab}
server.Handler.active = "idle"
try:
    _payload = {t["tab"]: t for t in server.Handler.tabs_payload()["tabs"]}
finally:
    server.Handler.sessions, server.Handler.active = _saved_tabs
check("a tab whose broker is holding a request reports pending_permission",
      _payload["blocked"]["pending_permission"] is True)
check("a tab with no broker at all reports False, never None",
      _payload["idle"]["pending_permission"] is False)
_perm_broker.deny_all()
time.sleep(0.2)
check("...and it goes back to False once the request is answered",
      _perm_broker.has_pending() is False)

print("respond_permission: the id finds its own tab's broker, and only that one")
first, second = _StubSession("a"), _StubSession("b")
first.broker = server.PermissionBroker(_Hub())
second.broker = server.PermissionBroker(_Hub())
two_tabs = {"t1": first, "t2": second}

answered = {}
threading.Thread(target=lambda: answered.update(
    r=second.broker.request("Write", {"file_path": "x"}, "tu1")), daemon=True).start()
time.sleep(0.3)
held = list(second.broker._pending)
check("the second tab's broker is holding the request", len(held) == 1)
check("an unknown request id is refused by every broker",
      server.respond_permission(two_tabs, "no-such-id", "allow", False, "Write", None)
      is False)
if held:
    check("the answer reaches whichever broker holds the id",
          server.respond_permission(two_tabs, held[0], "allow", True, "Write", None)
          is True)
time.sleep(0.3)
check("the waiting caller got the decision", answered.get("r", {}).get("decision") == "allow")
check("«دوباره نپرس» stayed in the tab that granted it",
      second.broker.session_allow == {"Write"} and first.broker.session_allow == set())

print("close_tab: a pending approval is denied BEFORE the tab stops existing")
# The tabs rework broke an invariant the single-session server had for free:
# the broker always had a listener. Closing a tab left its waiters blocked for
# the full PERMISSION_TIMEOUT (110 s), and the deny they published on the way
# out landed after Hub.drop() -- discarded by the closed-tab guard, so the
# window's dialog for that conversation never went away.
closing_hub = server.Hub()
window = closing_hub.subscribe()          # a connected window, watching
victim = _StubSession("sess-doomed")
victim.hub = server.TabHub(closing_hub, "doomed")
victim.broker = server.PermissionBroker(victim.hub)

waited = {}
waiter = threading.Thread(target=lambda: waited.update(
    r=victim.broker.request("Write", {"file_path": "x"}, "tu-doomed")), daemon=True)
waiter.start()
time.sleep(0.3)
check("the doomed tab's broker is holding a request", len(victim.broker._pending) == 1)

_saved_tabs = (getattr(server.Handler, "hub", None),
               server.Handler.sessions, server.Handler.active)
try:
    server.Handler.hub = closing_hub
    server.Handler.sessions = {"doomed": victim}
    server.Handler.active = "doomed"
    started = time.monotonic()
    server.Handler.close_tab("doomed")
    check("close_tab does not block on the pending approval",
          time.monotonic() - started < 5.0)
finally:
    server.Handler.hub, server.Handler.sessions, server.Handler.active = _saved_tabs

waiter.join(timeout=5)
check("the blocked waiter was released with a deny",
      waited.get("r", {}).get("decision") == "deny")
check("nothing is left pending", victim.broker._pending == {})
closed_events = _drain(window)
resolved = [e for e in closed_events if e.get("subtype") == "permission_resolved"]
check("exactly one resolved event, published while the tab still existed",
      len(resolved) == 1 and resolved[0]["decision"] == "deny"
      and resolved[0]["tab"] == "doomed")
check("it carries the tool_use_id the dialog is keyed on",
      resolved[0]["tool_use_id"] == "tu-doomed")
check("the deny is published BEFORE wrapper/closed",
      [e.get("subtype") for e in closed_events
       if e.get("subtype") in ("permission_resolved", "closed")]
      == ["permission_resolved", "closed"])
check("the session was stopped and its bucket dropped",
      victim.stopped and _drain(closing_hub.subscribe()) == [])

print("A permission waits for the person, and the CLI can withdraw it (2026-10-07)")
# Reported: a person away from the window for two minutes came back to no
# dialog -- it had opened, auto-denied at 110 s and closed. The TUI waits.
check("no timeout on a permission or a question, like the TUI",
      server.PERMISSION_TIMEOUT is None and server.ASK_TIMEOUT is None)
patient = server.PermissionBroker(_Hub())
got = {}
held_thread = threading.Thread(target=lambda: got.update(
    r=patient.request("Write", {"file_path": "x"}, "tu-wait", cli_request_id="cli-1")),
    daemon=True)
held_thread.start()
time.sleep(1.5)
check("a request is still waiting after a while, not denied",
      held_thread.is_alive() and "r" not in got)
check("a cancel for some other request id touches nothing",
      patient.cancel("cli-other") is False and len(patient._pending) == 1)
check("the CLI's control_cancel_request releases it",
      patient.cancel("cli-1") is True)
held_thread.join(timeout=5)
check("...as withdrawn, so no control_response is written back",
      got.get("r", {}).get("withdrawn") is True)
cancelled = [e for e in patient.hub.events if e.get("subtype") == "permission_resolved"]
check("...and the dialog closes on a `cancelled` resolve, not a deny",
      len(cancelled) == 1 and cancelled[0]["decision"] == "cancelled"
      and cancelled[0]["tool_use_id"] == "tu-wait")

print("ClaudeSession.busy: an in-flight COUNTER, not a boolean")
# Two defects in one field. `busy = True` used to run AFTER _write_line, so a
# fast result cleared it before it was set and the tab reported "working"
# forever; and mid-turn sends are allowed by design (the CLI queues extra stdin
# messages), so turn 1's result cleared a flag queued turn 2 still owned.
counter = server.ClaudeSession(Path("D:/x"), _Hub(), "claude.exe")
seen_busy = []
counter._write_line = lambda obj: seen_busy.append(counter.busy)
counter._publish_usage = lambda generation, statusline=False: None
counter._publish_statusline = lambda generation: None
GEN = counter._generation

counter.send_blocks([{"type": "text", "text": "one"}])
check("busy is already true while the line is being written", seen_busy == [True])
counter.send_blocks([{"type": "text", "text": "two"}])       # queued mid-turn
counter._after_result({}, GEN)
check("turn 1's result does not clear a queued turn 2", counter.busy is True)
counter._after_result({}, GEN)
check("the second result clears it", counter.busy is False)
counter._after_result({}, GEN)                                # the extra result
counter.send_blocks([{"type": "text", "text": "three"}])
check("an extra result cannot drive the count below zero -- a later turn is busy",
      counter.busy is True)
counter._after_result({}, GEN)
check("and one result still ends it", counter.busy is False)

counter.send_blocks([{"type": "text", "text": "four"}])
counter.send_blocks([{"type": "text", "text": "five"}])
counter.interrupt()
# This used to assert a blanket clear, and that clear was an ASSUMPTION: the
# CLI keeps its queued commands unless the interrupt asks it not to, and even
# then only the receipt says which ones actually went. Until one arrives the
# ledger stands -- see "the receipt settles the ledger" below.
check("an interrupt whose receipt has not arrived leaves the ledger standing",
      counter.busy is True)
counter._idle_deadline = time.monotonic() - 0.01
counter._sync_idle(GEN)
check("and the silence window still settles it, exactly as before",
      counter.busy is False)
counter._after_result({}, GEN)   # the aborted turn's own result still arrives
check("the aborted turn's result is absorbed by the clamp", counter.busy is False)


class _DeadPipe:
    """A process whose pipes are already at EOF: _read_stdout falls straight
    through to its exit path, which is also start()'s reset."""
    stdout = ()
    stderr = ()

    def poll(self):
        return 0


counter.send_blocks([{"type": "text", "text": "six"}])
counter._read_stdout(_DeadPipe(), GEN)
check("the CLI exiting resets the whole count, not just the current turn",
      counter.busy is False)
counter.send_blocks([{"type": "text", "text": "seven"}])
counter._reset_inflight()        # what start() calls on a restart
check("a restart resets it too", counter.busy is False)


class _BrokenPipe:
    """stdout that dies mid-read.

    This thread is the ONLY thing that can tell a window its CLI is gone, and
    the window's "still working" state is derived from the events it publishes.
    An exception in the read loop used to skip the exit notice entirely, which
    left the pulse breathing over a process that no longer exists.
    """

    stderr = ()

    @property
    def stdout(self):
        yield '{"type":"tool_progress","elapsed_time_seconds":1}'
        raise ValueError("I/O operation on closed file")

    def poll(self):
        return 1


print("_read_stdout: a reader that dies still reports the exit")
broken = server.ClaudeSession(Path("D:/x"), _Hub(), "claude.exe")
broken._write_line = lambda obj: None
broken.send_blocks([{"type": "text", "text": "in flight"}])
try:
    broken._read_stdout(_BrokenPipe(), broken._generation)
except ValueError:
    pass                      # the thread still dies; what matters is the notice
check("a reader thread that dies mid-read still publishes cli_exited",
      [e.get("subtype") for e in broken.hub.events][-1:] == ["cli_exited"])
check("and the in-flight count dies with the process",
      broken.busy is False)

print("interrupt: the window is told only after the CLI has gone quiet")
# The reported defect: the pulse ran forever and stop did nothing. The window
# counts turns for itself (one status line over a queued batch), so anything
# that eats a `result` strands it -- and an interrupt aimed at an idle CLI
# produces no aborted result to unstick it either. What we wait on is SILENCE:
# a stuck CLI says nothing, while one that is merely slow to abort keeps
# streaming, and firing on a clock instead would tear a live stream down
# mid-sentence.
idle = server.ClaudeSession(Path("D:/x"), _Hub(), "claude.exe")
sent = []
idle._write_line = sent.append
idle.interrupt()
check("an interrupt with nothing running still reaches the CLI",
      [o.get("request", {}).get("subtype") for o in sent] == ["interrupt"])
check("and nothing is published on the spot -- the CLI gets its window to answer",
      idle.hub.events == [])

idle._idle_deadline = time.monotonic() - 0.01      # the silence has elapsed
idle._sync_idle(idle._generation)
check("once the CLI has been quiet for the window, the wrapper says so",
      [e.get("subtype") for e in idle.hub.events] == ["idle_sync"])
idle._sync_idle(idle._generation)
check("and says it once: a second press of stop cannot double-publish",
      len(idle.hub.events) == 1)

# (i) The CLI is not stuck, it is slow to abort -- a Bash child resisting
# termination goes on streaming. Landing mid-stream nulls the streaming bubble
# and drops the pulse and the stop button while output is still printing.
alive = server.ClaudeSession(Path("D:/x"), _Hub(), "claude.exe")
alive._write_line = lambda obj: None
alive.send_blocks([{"type": "text", "text": "a real turn"}])
alive.interrupt()
alive._idle_deadline = time.monotonic() - 0.01
alive._touch_idle()                 # one more stdout line, right on the boundary
alive._sync_idle(alive._generation)
check("an event inside the window defers the sync instead of firing mid-stream",
      alive.hub.events == [])
check("and it stays armed -- the deadline moved, it was not dropped",
      alive._idle_deadline > time.monotonic())

# (ii) The deadline passes, then /api/message lands before the timer thread gets
# to publish. _inflight is re-read under the same lock send_blocks increments,
# with the publish inside it, so there is no gap left to lose.
alive._idle_deadline = time.monotonic() - 0.01
alive.send_blocks([{"type": "text", "text": "sent inside the window"}])
alive._sync_idle(alive._generation)
check("a message sent inside the window cancels the sync",
      alive.hub.events == [])
alive._reset_inflight()
alive._idle_deadline = time.monotonic() - 0.01
alive._sync_idle(alive._generation - 1)
check("a stale generation publishes nothing either", alive.hub.events == [])
alive._idle_deadline = 0.0          # disarm: nothing else here reads this session


print("interrupt: the receipt settles the ledger, an assumption used to")
# Measured contract (wiki/cli-stream-json-findings.md, "The message queue"):
# "queued commands survive the interrupt and are listed under still_queued … A
# stop-means-stop-everything client sets this true so one round-trip halts the
# session". We sent a BARE interrupt and emptied the ledger anyway, so a message
# the CLI had kept still ran -- while the window had already settled the pulse
# and hidden the stop button. The answer then arrives with no spinner and no way
# out. Both halves are fixed here: the field goes out, and the answer is READ.


class _Lines:
    """A CLI that says exactly these lines and then stops talking."""

    stderr = ()

    def __init__(self, *events):
        self.stdout = [json.dumps(e) for e in events]

    def poll(self):
        return None


def _eventually(cond, timeout=2.0):
    """The receipt is settled off-thread (it arrives ON the reader thread)."""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.01)
    return cond()


stop = server.ClaudeSession(Path("D:/x"), _Hub(), "claude.exe")
frames = []
stop._write_line = frames.append
doomed = stop.send_blocks([{"type": "text", "text": "queued"}])
kept = stop.send_blocks([{"type": "text", "text": "also queued"}])
stop.interrupt()
check("the interrupt frame leaves the queue alive (cancel_queued: false)",
      frames[-1]["request"] == {"subtype": "interrupt", "cancel_queued": False})
# False since 2026-08-31, matching the TUI's own Esc: the running turn aborts,
# queued messages survive and run next. True (2026-08-24..31) drained the queue
# on every stop -- parity debt once the uuid ledger let a surviving queue keep
# the spinner. The receipt below still names cancelled uuids because the
# MACHINERY must keep settling whatever a CLI reports, whichever flag went out.
check("and it is a waited control_request, not fire-and-forget any more",
      frames[-1]["type"] == "control_request"
      and frames[-1]["request_id"] in stop._pending)

stranger = "11111111-2222-3333-4444-555555555555"   # a uuid the CLI minted
stop._pump_stdout(_Lines({
    "type": "control_response",
    "response": {"subtype": "success", "request_id": frames[-1]["request_id"],
                 "response": {"cancelled": [doomed, stranger],
                              "still_queued": [kept]}},
}), stop._generation)
check("the receipt's cancelled uuid leaves the ledger",
      _eventually(lambda: doomed not in stop._outstanding))
check("and the window is told, on the channel the CLI would have used itself",
      [(e.get("type"), e.get("state"), e.get("command_uuid"), e.get("synthetic"))
       for e in stop.hub.events]
      == [("command_lifecycle", "cancelled", doomed, True)])
check("a uuid we never sent is not ours to close -- no second event",
      stranger not in stop._outstanding and len(stop.hub.events) == 1)
check("the still-queued one STAYS: it will run and report for itself",
      kept in stop._outstanding and stop.busy is True)
stop._pump_stdout(_Lines({"type": "command_lifecycle", "state": "cancelled",
                          "command_uuid": doomed}), stop._generation)
check("the CLI's own cancelled for an already-closed uuid is a no-op",
      stop.busy is True)
stop._pump_stdout(_Lines({"type": "command_lifecycle", "state": "completed",
                          "command_uuid": kept}), stop._generation)
check("busy ends when THAT command reports, not when stop was pressed",
      stop.busy is False)
stop._idle_deadline = 0.0           # disarm the backstop this session armed

# A receipt that is not a success (an older CLI, a timeout) settles nothing --
# and must not: the silence window is what covers that case, unchanged.
refused = server.ClaudeSession(Path("D:/x"), _Hub(), "claude.exe")
refused._write_line = lambda obj: None
lonely = refused.send_blocks([{"type": "text", "text": "still running"}])
timed_out = {"event": threading.Event(),
             "response": {"subtype": "error", "error": "interrupt: timed out"}}
timed_out["event"].set()
refused._settle_interrupt("pcg-interrupt-1", timed_out, refused._generation)
check("a timed-out receipt leaves the ledger and the window alone",
      lonely in refused._outstanding and refused.hub.events == [])

print("idle_sync: an unanswered permission dialog is not silence")
# The third and biggest way the watchdog was wrong: a `can_use_tool` request the
# user is still READING. The CLI is blocked, not idle -- it says nothing on
# stdout for as long as the dialog is up -- so the deadline expired under a turn
# that was genuinely running and the ledger was cleared out from under it. The
# broker is the only side that knows, so the watchdog asks it.
gated_hub = _Hub()
gated_broker = server.PermissionBroker(gated_hub)
gated = server.ClaudeSession(Path("D:/x"), gated_hub, "claude.exe", gated_broker)
gated._write_line = lambda obj: None
gated_uuid = gated.send_blocks([{"type": "text", "text": "write the file"}])
threading.Thread(
    target=lambda: gated_broker.request("Write", {"file_path": "x"}, "tu-gate"),
    daemon=True).start()
check("the broker reports the request the user is still reading",
      _eventually(gated_broker.has_pending))
gated._idle_deadline = time.monotonic() - 0.01
gated._sync_idle(gated._generation)
check("an unanswered permission dialog defers the watchdog instead of force-idling",
      [e.get("subtype") for e in gated_hub.events] == ["permission_request"]
      and gated_uuid in gated._outstanding)
check("and it re-arms for a full window rather than dropping the watch",
      gated._idle_deadline > time.monotonic())
gated_broker.respond(gated_hub.events[0]["request_id"], "allow", False, "Write")
check("the answer releases it", _eventually(lambda: not gated_broker.has_pending()))
gated._idle_deadline = time.monotonic() - 0.01
gated._sync_idle(gated._generation)
check("and the same silence then settles the ledger, exactly as before",
      [e.get("subtype") for e in gated_hub.events][-1] == "idle_sync"
      and gated.busy is False)
gated._idle_deadline = 0.0

print("_turn_began: a turn that STARTED is not silence")
# Message Y is sent while X runs, so send_blocks() has nothing to disarm yet.
# X's result arms the watchdog; the CLI then starts Y, which runs one tool that
# says nothing for longer than IDLE_SYNC_SECONDS. Until 2026-10-06 that cleared
# the ledger under Y: no working line and no stop button for a running turn.
began_hub = _Hub()
began = server.ClaudeSession(Path("D:/x"), began_hub, "claude.exe", None)
began._write_line = lambda obj: None
began_x = began.send_blocks([{"type": "text", "text": "first"}])
began_y = began.send_blocks([{"type": "text", "text": "second, sent mid-turn"}])
began._pump_stdout(_Lines(
    {"type": "command_lifecycle", "state": "completed", "command_uuid": began_x},
    {"type": "result", "subtype": "success", "is_error": False},
), began._generation)
check("a result arms the watchdog, as before", began._idle_deadline > 0)
began._pump_stdout(_Lines(
    {"type": "command_lifecycle", "state": "started", "command_uuid": began_y},
), began._generation)
check("the next turn's `started` disarms it", began._idle_deadline == 0.0)
began._sync_idle(began._generation)
check("so a quiet tool call in that turn cannot clear the ledger under it",
      began_y in began._outstanding and began.busy is True
      and "idle_sync" not in [e.get("subtype") for e in began_hub.events])
began._idle_deadline = time.monotonic() + 60
began._pump_stdout(_Lines({"type": "system", "subtype": "init", "session_id": "s",
                           "model": "m"}), began._generation)
check("a CLI with no lifecycle channel says the same with system/init",
      began._idle_deadline == 0.0)
began._pump_stdout(_Lines(
    {"type": "command_lifecycle", "state": "completed", "command_uuid": began_y},
    {"type": "result", "subtype": "success", "is_error": False},
), began._generation)
check("and that turn's own result arms it again", began._idle_deadline > 0)
began._idle_deadline = 0.0

print("_after_result: an older CLI closes one per result, the silence watchdog gets the rest")
# 2.1.241's fold means N sends can produce ONE result (cli-stream-json-findings.md
# "The message queue"). An older CLI has no command_lifecycle channel at all, so
# _lifecycle_seen stays False and the compat path (_close_one_command) closes
# exactly ONE entry per result -- not the whole batch. Whatever is left has no
# other way to clear itself except the silence backstop.
legacy = server.ClaudeSession(Path("D:/x"), _Hub(), "claude.exe")
legacy._write_line = lambda obj: None
legacy._publish_usage = lambda generation, statusline=False: None
legacy._publish_statusline = lambda generation: None
legacy_first = legacy.send_blocks([{"type": "text", "text": "one"}])
legacy_second = legacy.send_blocks([{"type": "text", "text": "two"}])
LEGACY_GEN = legacy._generation
legacy._after_result({}, LEGACY_GEN)   # the ONE result the fold produced
check("the compat path closes exactly one entry, not the whole batch",
      len(legacy._outstanding) == 1 and legacy.busy is True)
# And it closes the OLDEST one. The ledger used to be a set, so `next(iter(...))`
# picked arbitrarily: it closed the message still sitting in the CLI's queue and
# the window promoted it into the transcript as delivered, while the CLI still
# held it. The legacy contract is one result per message, IN ORDER.
check("the entry it closes is the FIRST one sent, not an arbitrary one",
      legacy_first not in legacy._outstanding
      and list(legacy._outstanding) == [legacy_second])
check("and the window is told about that one, by uuid",
      legacy.hub.events[-1].get("command_uuid") == legacy_first)
# Eight in a row, because ONE close matches by luck half the time and a whole
# batch in order does not: a set would have to guess 8! ways right.
fifo = server.ClaudeSession(Path("D:/x"), _Hub(), "claude.exe")
fifo._write_line = lambda obj: None
fifo._publish_usage = lambda generation, statusline=False: None
fifo._publish_statusline = lambda generation: None
FIFO_GEN = fifo._generation
fifo_sent = [fifo.send_blocks([{"type": "text", "text": str(n)}]) for n in range(8)]
for _ in fifo_sent:
    fifo._after_result({}, FIFO_GEN)
check("a whole legacy batch closes in the order it was sent",
      [e.get("command_uuid") for e in fifo.hub.events] == fifo_sent)
fifo._idle_deadline = 0.0
legacy._idle_deadline = time.monotonic() - 0.01
legacy._sync_idle(LEGACY_GEN)
check("the silence watchdog settles what the compat path could not",
      legacy.busy is False)


class _FakeProc:
    """A process that exists and says nothing. start() only needs poll()."""

    stdout = ()
    stderr = ()
    stdin = None

    def poll(self):
        return None


print("start(): a deliberate respawn discards what the old process still held")
# The process-DEATH path publishes a synthetic `discarded` per unreported uuid,
# but start() threw the same list away -- and its generation bump suppresses the
# old reader's own publish, so a queued message's text vanished on a restart
# while the identical crash case handed it back to the composer.
respawn = server.ClaudeSession(Path("D:/x"), _Hub(), "claude.exe")
respawn._write_line = lambda obj: None
respawn_a = respawn.send_blocks([{"type": "text", "text": "first"}])
respawn_b = respawn.send_blocks([{"type": "text", "text": "second"}])
respawn._read_stdout = lambda proc, generation: None
respawn._read_stderr = lambda proc, generation: None
respawn._fetch_init_info = lambda generation: None
_real_popen = server.subprocess.Popen
server.subprocess.Popen = lambda *a, **k: _FakeProc()
try:
    respawn.start()
finally:
    server.subprocess.Popen = _real_popen
check("every uuid the old process still held is reported discarded, in order",
      [(e.get("type"), e.get("state"), e.get("command_uuid"), e.get("synthetic"))
       for e in respawn.hub.events]
      == [("command_lifecycle", "discarded", respawn_a, True),
          ("command_lifecycle", "discarded", respawn_b, True)])
check("and the ledger is empty afterwards", respawn.busy is False)

print("flash_window")
check("a title of BiDi marks and blanks flashes nothing",
      server.flash_window("\u200f\u2067 \u2069") == 0)
check("off Windows it is a no-op, never an error",
      os.name == "nt" or server.flash_window("کلاد فارسی") == 0)

print("GET /api/projects: the sidebar answers with no tabs open")
# Routing it through _target() 404d once the last tab closed, and the window
# catches that silently -- the sidebar froze exactly when the user needs it
# (nothing open, pick something).
with tempfile.TemporaryDirectory() as tmp:
    _saved_tabs = (getattr(server.Handler, "hub", None), server.Handler.sessions,
                   server.Handler.active, server.Handler.token)
    _saved_paths = (server.PROJECTS_DIR, server.RECENTS_FILE,
                    server.ARCHIVED_FILE, server.PINNED_FILE, server.NAMES_FILE)
    httpd = None
    try:
        # Hermetic: never scan the author's real ~/.claude/projects.
        server.PROJECTS_DIR = Path(tmp) / "projects"
        server.PROJECTS_DIR.mkdir()
        for attr in ("RECENTS_FILE", "ARCHIVED_FILE", "PINNED_FILE", "NAMES_FILE"):
            setattr(server, attr, Path(tmp) / f"{attr.lower()}.json")

        server.Handler.token = "unit-token"
        server.Handler.hub = server.Hub()
        server.Handler.sessions = {}          # every tab closed
        server.Handler.active = ""
        httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        httpd.daemon_threads = True
        httpd.verbose = False
        threading.Thread(target=httpd.serve_forever, daemon=True).start()

        conn = http.client.HTTPConnection("127.0.0.1", httpd.server_address[1], timeout=5)
        conn.request("GET", "/api/projects?t=unit-token")
        response = conn.getresponse()
        payload = json.loads(response.read().decode("utf-8"))
        conn.close()
        check("no tabs open is 200, not 404", response.status == 200)
        check("the project list is still a list", isinstance(payload.get("projects"), list))
        check("and it reports no current project rather than failing",
              payload.get("current_cwd") == "" and payload.get("current_session") is None)

        # A1 removed the client's `image/*` filter, which was the only thing
        # bounding a POST body. The refusal has to come off the HEADER, before
        # the bytes are read -- so this announces a huge Content-Length and
        # sends nothing at all, which is a hang if the cap is not there.
        conn = http.client.HTTPConnection("127.0.0.1", httpd.server_address[1], timeout=5)
        conn.putrequest("POST", "/api/attach/paste?t=unit-token")
        conn.putheader("Content-Type", "application/json")
        conn.putheader("Content-Length", str(server.MAX_BODY_BYTES + 1))
        conn.endheaders()
        oversized = conn.getresponse()
        oversized.read()
        conn.close()
        check("a POST past MAX_BODY_BYTES is 413, decided off the header",
              oversized.status == 413)

        # The turn-end taskbar flash (render.js flashTaskbar). The title is one
        # no window has, so this asks for nothing to flash on Windows either.
        conn = http.client.HTTPConnection("127.0.0.1", httpd.server_address[1], timeout=5)
        conn.request("POST", "/api/attention?t=unit-token",
                     body=json.dumps({"title": "pcg-unit-" + uuid.uuid4().hex}),
                     headers={"Content-Type": "application/json"})
        attention = conn.getresponse()
        answer = json.loads(attention.read().decode("utf-8"))
        conn.close()
        check("POST /api/attention answers with no tabs open and flashes nothing unmatched",
              attention.status == 200 and answer == {"ok": True, "flashed": 0})

        # pcg-lw0: a live send's thumbnail. The route serves an image this
        # process SENT and nothing else -- a real file it never sent is a 404.
        with tempfile.TemporaryDirectory() as img_dir:
            png = Path(img_dir) / "shot.png"
            png.write_bytes(b"\x89PNG\r\n\x1a\nunit")
            other = Path(img_dir) / "other.png"
            other.write_bytes(b"\x89PNG\r\n\x1a\nnope")

            def get_image(p: Path) -> tuple[int, str, bytes]:
                c = http.client.HTTPConnection("127.0.0.1", httpd.server_address[1], timeout=5)
                c.request("GET", "/api/image?t=unit-token&path="
                          + server.quote(str(p.resolve())))
                r = c.getresponse()
                out = (r.status, r.getheader("Content-Type") or "", r.read())
                c.close()
                return out

            check("GET /api/image refuses an image the wrapper never sent",
                  get_image(png)[0] == 404)
            sent: list[str] = []
            blocks = server.build_message_blocks("x", [str(png), str(other) + ".missing"], sent)
            check("building the blocks reports exactly this message's images, registering none",
                  blocks[0]["type"] == "image" and sent == [str(png.resolve())]
                  and str(png.resolve()) not in server.SENT_IMAGES)
            server.SENT_IMAGES.update(sent)      # what /api/message does once the CLI took it
            status, ctype, data = get_image(png)
            check("GET /api/image serves a sent image with its own type",
                  status == 200 and ctype == "image/png" and data.endswith(b"unit"))
            check("...and still refuses its neighbour", get_image(other)[0] == 404)
            saved_cap = server.MAX_IMAGE_BYTES
            server.MAX_IMAGE_BYTES = 4
            try:
                check("...and refuses it once it is bigger than an image may be",
                      get_image(png)[0] == 404)
            finally:
                server.MAX_IMAGE_BYTES = saved_cap
            server.SENT_IMAGES.discard(str(png.resolve()))

        # pcg-ahh.1: renaming a CLOSED conversation appends the CLI's own
        # custom-title record, so the sidebar and `claude --resume` both read it.
        proj = Path(tmp) / "proj"
        proj.mkdir()
        sid = str(uuid.uuid4())
        folder = server.PROJECTS_DIR / str(proj).replace(":", "-").replace("\\", "-").replace("/", "-")
        folder.mkdir()
        jsonl = folder / f"{sid}.jsonl"
        jsonl.write_text('{"type":"user","message":{"role":"user","content":"سلام"},'
                         '"timestamp":"2026-10-04T10:00:00Z"}', encoding="utf-8")   # no final newline

        def rename(body: dict) -> int:
            c = http.client.HTTPConnection("127.0.0.1", httpd.server_address[1], timeout=5)
            c.request("POST", "/api/session/rename?t=unit-token",
                      body=json.dumps(body), headers={"Content-Type": "application/json"})
            r = c.getresponse()
            r.read()
            c.close()
            return r.status

        status = rename({"session_id": sid, "path": str(proj), "title": "  نام   تازه  "})
        lines = jsonl.read_text(encoding="utf-8").splitlines()
        check("POST /api/session/rename on a closed session appends one custom-title line",
              status == 200 and len(lines) == 2
              and json.loads(lines[1]) == {"type": "custom-title", "customTitle": "نام تازه",
                                           "sessionId": sid})
        check("...which the sidebar reads back as the title",
              server.session_meta(jsonl)[1] == "نام تازه")
        check("...and an empty name or an unknown session is refused, writing nothing",
              rename({"session_id": sid, "path": str(proj), "title": "  "}) == 400
              and rename({"session_id": str(uuid.uuid4()), "path": str(proj), "title": "x"}) == 404
              and len(jsonl.read_text(encoding="utf-8").splitlines()) == 2)
    finally:
        if httpd is not None:
            httpd.shutdown()
            httpd.server_close()
        (server.Handler.hub, server.Handler.sessions,
         server.Handler.active, server.Handler.token) = _saved_tabs
        (server.PROJECTS_DIR, server.RECENTS_FILE, server.ARCHIVED_FILE,
         server.PINNED_FILE, server.NAMES_FILE) = _saved_paths

print("POST /api/project/open: MAX_TABS holds when every request thread asks at once")
# Driven over HTTP on purpose. ThreadingHTTPServer answers each request on its
# own thread, and the cap check used to sit in the ENDPOINT with a filesystem
# call (Path.resolve) between it and the spawn it guarded -- so N callers all
# read len(sessions) < MAX_TABS and all spawned. A seventh `claude` process is
# real memory, already running by the time anything notices. Calling open_tab
# directly cannot see this: the GIL hides a check and a store that sit next to
# each other, which is exactly why the check had to move down to the store.
with tempfile.TemporaryDirectory() as tmp:
    _saved_tabs = (getattr(server.Handler, "hub", None), server.Handler.sessions,
                   server.Handler.active, server.Handler.claude_bin,
                   server.Handler.token)
    _saved_recents = server.RECENTS_FILE
    _old_start = server.ClaudeSession.start
    httpd = None
    try:
        # Stubbed spawn: no CLI, but slow enough to keep the threads overlapping.
        server.ClaudeSession.start = (
            lambda self, resume_id=None, fork_id=None, fork_at=None: time.sleep(0.02))
        server.RECENTS_FILE = Path(tmp) / "recents.json"
        server.Handler.token = "unit-token"
        server.Handler.hub = server.Hub()
        server.Handler.sessions = {}
        server.Handler.active = ""
        server.Handler.claude_bin = "claude.exe"
        # The listen backlog is socketserver's default of 5, and this test
        # connects MAX_TABS * 3 sockets at once on purpose. Windows queues the
        # overflow; Linux resets it (ConnectionResetError), which reads as a
        # missing 409 when the cap held fine. A browser never opens more than
        # six connections per origin, so only this test needs the deeper queue.
        class _Httpd(server.ThreadingHTTPServer):
            request_queue_size = server.MAX_TABS * 3

        httpd = _Httpd(("127.0.0.1", 0), server.Handler)
        httpd.daemon_threads = True
        httpd.verbose = False
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        port = httpd.server_address[1]

        statuses = []
        statuses_lock = threading.Lock()
        # All of them inside the endpoint at once -- the whole point. Without
        # the barrier they queue up behind thread creation.
        gate = threading.Barrier(server.MAX_TABS * 3)

        def _race():
            payload = json.dumps({"path": tmp})
            gate.wait()
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
            conn.request("POST", "/api/project/open?t=unit-token", payload,
                         {"Content-Type": "application/json"})
            status = conn.getresponse()
            status.read()
            conn.close()
            with statuses_lock:
                statuses.append(status.status)

        threads = [threading.Thread(target=_race) for _ in range(server.MAX_TABS * 3)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=30)

        check("never more tabs than MAX_TABS",
              len(server.Handler.sessions) == server.MAX_TABS)
        check("exactly MAX_TABS callers got one", statuses.count(200) == server.MAX_TABS)
        check("everyone else got the 409, not a seventh process",
              statuses.count(409) == server.MAX_TABS * 2)
        check("active is one of the winners, not a tab that lost the race",
              server.Handler.active in server.Handler.sessions)
    finally:
        if httpd is not None:
            httpd.shutdown()
            httpd.server_close()
        server.ClaudeSession.start = _old_start
        server.RECENTS_FILE = _saved_recents
        (server.Handler.hub, server.Handler.sessions, server.Handler.active,
         server.Handler.claude_bin, server.Handler.token) = _saved_tabs

print("/recap: the CLI's own closing note, swallowed and re-published")
# `/recap` is a LOCAL command: it answers over the same pipe as a synthetic
# assistant message plus a result, and is never written to the transcript. Left
# alone, the window would render the CLI's closing note as a reply to a message
# nobody sent -- so the reader swallows the pair and publishes one wrapper
# event instead. The dangerous half is the flag: one left standing eats the
# next REAL answer, which is silence with no error anywhere.


class _RecapPipe:
    """The exact pair a /recap comes back as, then EOF."""

    stderr = ()

    def __init__(self, text, is_error=False):
        self._text = text
        self._is_error = is_error

    @property
    def stdout(self):
        yield json.dumps({"type": "assistant", "message": {
            "model": "<synthetic>", "role": "assistant",
            "content": [{"type": "text", "text": self._text}]}})
        yield json.dumps({"type": "result", "subtype": "success",
                          "is_error": self._is_error, "result": self._text})

    def poll(self):
        return 0


recap = server.ClaudeSession(Path("D:/x"), _Hub(), "claude.exe")
sent = []
recap._write_line = sent.append
check("a recap is refused while a turn is running -- the flag could not tell them apart",
      (recap.send_blocks([{"type": "text", "text": "کار واقعی"}]),
       recap.request_recap())[1] is False)
recap._read_stdout(_RecapPipe("یک پاسخ واقعی"), recap._generation)
check("so the real turn's answer is rendered, not eaten",
      [e.get("type") for e in recap.hub.events][:2] == ["assistant", "result"])

recap = server.ClaudeSession(Path("D:/x"), _Hub(), "claude.exe")
recap._write_line = sent.append
check("an idle session takes the request", recap.request_recap() is True)
check("and it goes out as the CLI's own command, not a control request",
      sent[-1]["message"]["content"] == [{"type": "text", "text": "/recap"}])
recap._read_stdout(_RecapPipe("هدف: تمام کردن setup. بعدی: تست."), recap._generation)
check("the assistant/result pair is swallowed and re-published as one line",
      [(e.get("type"), e.get("subtype")) for e in recap.hub.events]
      == [("wrapper", "recap"), ("wrapper", "cli_exited")])
check("carrying the CLI's text", recap.hub.events[0]["text"].startswith("هدف:"))
check("and the count it borrowed is given back", recap.busy is False)

# The refusal is an ordinary SUCCESSFUL result, so only its text tells it from
# a real recap -- and «Nothing to recap yet» in English under a Persian turn is
# exactly the kind of stray line this window exists to prevent.
recap = server.ClaudeSession(Path("D:/x"), _Hub(), "claude.exe")
recap._write_line = sent.append
recap.request_recap()
recap._read_stdout(_RecapPipe("Nothing to recap yet — send a message first."),
                   recap._generation)
check("the CLI's «nothing to recap yet» is swallowed whole, not printed",
      [e.get("subtype") for e in recap.hub.events] == ["cli_exited"])

# A send that never reached the pipe: the flag must not outlive it.
recap = server.ClaudeSession(Path("D:/x"), _Hub(), "claude.exe")
try:
    recap.request_recap()      # no _write_line stub: RuntimeError, nothing sent
except RuntimeError:
    pass
check("a recap that failed to send leaves nothing armed to swallow the next answer",
      recap._recap_wanted is False and recap.busy is False)

print("auto-resume at the five-hour wall (pcg-k02)")
# `-p` stops at the wall and never continues (wiki/usage-limit-wall.md), so this
# wait is the only thing that does. Every case fails silently in production: a
# turn that never resumes, one that resumes behind a person who said no, or one
# that starts the moment a PC that slept through the reset wakes up.
_resume_saved = (server.AUTO_RESUME_JITTER, server.AUTO_RESUME_TICK, server.AUTO_RESUME_GRACE)
server.AUTO_RESUME_JITTER, server.AUTO_RESUME_TICK = (0.0, 0.0), 0.05
WALL = {"status": "rejected", "rateLimitType": "five_hour"}


def _walled():
    s = server.ClaudeSession(Path("D:/x"), _Hub(), "claude.exe")
    s.sent = []
    s._write_line = s.sent.append
    s.alive = lambda: True
    return s


def _phases(s):
    return [e.get("state") for e in s.hub.events if e.get("subtype") == "auto_resume"]


try:
    wall = _walled()
    wall._arm_auto_resume({**WALL, "resetsAt": time.time() + 0.3}, wall._generation)
    time.sleep(0.8)
    check("a five-hour wall arms, and at its reset the TUI's own prompt goes out by itself",
          _phases(wall) == ["armed", "fired"] and len(wall.sent) == 1
          and wall.sent[0]["message"]["content"][0]["text"] == server.AUTO_RESUME_PROMPT)
    check("the fired event carries the ledger uuid, so the window shows it working",
          wall.hub.events[-1].get("uuid") == wall.sent[0]["uuid"] and wall.busy)

    wall = _walled()
    wall._arm_auto_resume({**WALL, "resetsAt": time.time() + 0.3}, wall._generation)
    wall.send_text("خودم ادامه می‌دهم")
    time.sleep(0.8)
    check("a message the person sends during the wait cancels it, and nothing else goes out",
          _phases(wall) == ["armed", "cancelled"] and len(wall.sent) == 1)

    # The settings page's «ادامهٔ خودکار» off (wall.autoContinue, 2026-12-18).
    _ui_saved = server.load_ui_settings
    server.load_ui_settings = lambda: {"wall.autoContinue": False}
    try:
        wall = _walled()
        wall._arm_auto_resume({**WALL, "resetsAt": time.time() + 0.3}, wall._generation)
        time.sleep(0.8)
        check("with auto-continue off a wall arms nothing and the row says so",
              _phases(wall) == ["off"] and wall.sent == [] and not wall.at_wall)
        check("«بعد از آزاد شدن ادامه بده» waits out that wall after all",
              wall.arm_last_wall() is True and _phases(wall) == ["off", "armed"])
        time.sleep(0.8)
        check("...and goes on at its reset", _phases(wall)[-1] == "fired" and len(wall.sent) == 1)
        fresh = _walled()
        check("no wall seen, nothing to arm", fresh.arm_last_wall() is False)
    finally:
        server.load_ui_settings = _ui_saved

    wall = _walled()
    wall._arm_auto_resume({**WALL, "resetsAt": time.time() + 0.3}, wall._generation)
    check("«ادامه نده» answers that it cancelled something", wall.cancel_auto_resume() is True)
    time.sleep(0.8)
    check("and nothing is sent at the reset", wall.sent == [] and _phases(wall) == ["armed", "cancelled"])

    wall = _walled()
    wall._arm_auto_resume({**WALL, "rateLimitType": "seven_day", "resetsAt": time.time() + 0.3},
                          wall._generation)
    wall._arm_auto_resume({**WALL, "resetsAt": time.time() + 3 * 86400}, wall._generation)
    time.sleep(0.5)
    check("a weekly wall, or one more than a day out, arms nothing (the TUI's rule)",
          _phases(wall) == [] and wall.sent == [])

    server.AUTO_RESUME_GRACE = -1.0     # every tick reads as a gap: the PC "slept"
    wall = _walled()
    wall._arm_auto_resume({**WALL, "resetsAt": time.time() + 0.3}, wall._generation)
    time.sleep(0.8)
    check("a reset slept through is offered, not sent", _phases(wall) == ["armed", "stale"]
          and wall.sent == [])
finally:
    server.AUTO_RESUME_JITTER, server.AUTO_RESUME_TICK, server.AUTO_RESUME_GRACE = _resume_saved

# --- v2.3: the prompt box's four routes --------------------------------------
# History, `@` completion, `!` bash mode and the external editor. Everything
# here fails quietly in production if it is wrong: a lost history line, a menu
# offering paths that cannot be mentioned, bash output that never reaches the
# model, or a `!` command echoed as though the user had typed it.

print("read_history / append_history: one file, shared with the real TUI")
hist_dir = Path(tempfile.mkdtemp(prefix="pcg-history-"))
_old_history = server.HISTORY_FILE
try:
    server.HISTORY_FILE = hist_dir / "history.jsonl"
    project = Path("D:/proj/one")
    other = Path("D:/proj/two")
    lines = [
        {"display": "aval", "pastedContents": {}, "timestamp": 1,
         "project": "D:\\proj\\one", "sessionId": "s1"},
        {"display": "dovom", "pastedContents": {}, "timestamp": 2,
         "project": "D:\\proj\\two", "sessionId": "s2"},
        {"display": "aval", "pastedContents": {}, "timestamp": 3,
         "project": "D:/PROJ/ONE", "sessionId": "s1"},
        {"display": "sevom", "pastedContents": {}, "timestamp": 4,
         "project": "D:\\proj\\one\\", "sessionId": "s1"},
    ]
    server.HISTORY_FILE.write_text(
        "\n".join(json.dumps(x, ensure_ascii=False) for x in lines) + "\nnot json\n",
        encoding="utf-8")
    check_win("history is filtered to the project, case and separators aside",
              server.read_history(project) == ["aval", "sevom"])
    check_win("another project's prompts are not this project's",
              server.read_history(other) == ["dovom"])
    check("a line the prune left half-written is skipped, not fatal",
          server.read_history(Path("D:/nope")) == [])

    check("a sent prompt is appended in the TUI's own shape",
          server.append_history(project, "چهارم", "s9") is True)
    written = json.loads(server.HISTORY_FILE.read_text(encoding="utf-8")
                         .strip().splitlines()[-1])
    check("with display, project, sessionId and ms timestamp",
          written["display"] == "چهارم" and written["project"] == str(project)
          and written["sessionId"] == "s9" and written["pastedContents"] == {}
          and written["timestamp"] > 1_700_000_000_000)
    check("and the window can read back what it just wrote",
          server.read_history(project)[-1] == "چهارم")

    # The CLI's retention prune holds `history.jsonl.lock` (a DIRECTORY, the
    # proper-lockfile shape) while it rewrites the whole file. Appending
    # through that is how a line is lost.
    lock = server.HISTORY_FILE.with_name(server.HISTORY_FILE.name + ".lock")
    lock.mkdir()
    before = server.HISTORY_FILE.read_text(encoding="utf-8")
    old_wait = server.HISTORY_LOCK_WAIT
    server.HISTORY_LOCK_WAIT = 0.1
    try:
        check("a prune holding the lock blocks the append instead of racing it",
              server.append_history(project, "پنجم", "s9") is False
              and server.HISTORY_FILE.read_text(encoding="utf-8") == before)
        # A lock left behind by a process that died must not lock the user out
        # of their own history until they reboot.
        os.utime(lock, (time.time() - 3600, time.time() - 3600))
        check("a stale lock is stolen, not obeyed",
              server.append_history(project, "پنجم", "s9") is True)
    finally:
        server.HISTORY_LOCK_WAIT = old_wait
        if lock.is_dir():
            lock.rmdir()
    check("the lock is released again after a successful append", not lock.exists())
finally:
    server.HISTORY_FILE = _old_history
    shutil.rmtree(hist_dir, ignore_errors=True)

print("suggest_files: the CLI's index first, os.walk only while it is cold")
walk_dir = Path(tempfile.mkdtemp(prefix="pcg-walk-"))
try:
    (walk_dir / "src").mkdir()
    (walk_dir / "src" / "nested_module.py").write_text("x", encoding="utf-8")
    (walk_dir / ".git").mkdir()
    (walk_dir / ".git" / "nested_module.py").write_text("x", encoding="utf-8")
    check("os.walk matches filename substrings, cwd-relative",
          server.walk_files(walk_dir, "nested") == [str(Path("src/nested_module.py"))])
    check("and never offers the repository's own plumbing",
          server.walk_files(walk_dir, "nested_module") ==
          [str(Path("src/nested_module.py"))])
    check("a path prefix is not a query — the CLI's index does not match one either",
          server.walk_files(walk_dir, "src/") == [])

    class _IndexSession:
        def __init__(self, answer):
            self.cwd = walk_dir
            self.answer = answer
            self.asked = []

        def control(self, subtype, timeout=None, wait=True, **params):
            self.asked.append((subtype, params.get("query")))
            return self.answer

    warm = _IndexSession({"subtype": "success", "response": {"suggestions": [
        {"path": "src\\nested_module.py", "score": 9},
        # Measured: the index also returns ABSOLUTE paths from ~/.claude/skills
        # and ~/.claude/agents, which are not files in this project.
        {"path": "C:\\Users\\x\\.claude\\skills\\nested\\SKILL.md", "score": 3},
    ]}})
    files, source = server.suggest_files(warm, "nested")
    check("a warm index answers, and the window asks it by the right subtype",
          source == "cli" and warm.asked == [("file_suggestions", "nested")])
    check_win("absolute suggestions are dropped: an @mention has to be relative",
              files == ["src\\nested_module.py"])

    cold = _IndexSession({"subtype": "success", "response": {"suggestions": []}})
    files, source = server.suggest_files(cold, "nested")
    check("the cold first query falls back to the walk rather than to nothing",
          source == "walk" and files == [str(Path("src/nested_module.py"))])

    class _DeadSession(_IndexSession):
        def control(self, subtype, timeout=None, wait=True, **params):
            raise RuntimeError("claude process is not running")

    files, source = server.suggest_files(_DeadSession({}), "nested")
    check("a CLI that cannot answer does not take the menu down with it",
          source == "walk" and files == [str(Path("src/nested_module.py"))])
finally:
    shutil.rmtree(walk_dir, ignore_errors=True)

print("`!` bash mode: run it here, tag it the way the TUI tags it")
shell_dir = Path(tempfile.mkdtemp(prefix="pcg-shell-"))
try:
    ran = server.run_shell("echo pcg-hello", shell_dir)
    check("the command runs in the session's own folder and reports its code",
          ran["code"] == 0 and "pcg-hello" in ran["stdout"])
    check("a failure is a result, not an exception",
          server.run_shell("exit 3", shell_dir)["code"] == 3)
    tagged = server.bash_message("echo pcg-hello", ran)
    check("the message opens with <bash-input>, which is what the reader matches",
          tagged.startswith("<bash-input>echo pcg-hello</bash-input>"))
    check("and carries stdout in the TUI's own tag",
          "<bash-stdout>" in tagged and "pcg-hello" in tagged)
    check("no stderr, no empty <bash-stderr>",
          "<bash-stderr>" not in tagged)
    check("stderr gets its own tag when there is any",
          "<bash-stderr>boom</bash-stderr>" in server.bash_message(
              "x", {"code": 1, "stdout": "", "stderr": "boom"}))
    check("output is clipped, so a `!` on a log file cannot flood the context",
          len(server.run_shell(
              f'"{sys.executable}" -c "print(\'x\' * 100000)"',
              shell_dir)["stdout"]) < server.SHELL_MAX_OUTPUT + 200)
finally:
    shutil.rmtree(shell_dir, ignore_errors=True)

print("parked context: bash output waits for the next message, it does not buy a turn")
parking = server.ClaudeSession(Path("D:/x"), _Hub(), "claude.exe")
parking.park_context("<bash-input>ls</bash-input>")
parking.park_context("<bash-input>pwd</bash-input>")
check("parked blocks come back in the order they were run",
      parking.take_context() == ["<bash-input>ls</bash-input>",
                                 "<bash-input>pwd</bash-input>"])
check("and only once — the next message must not re-send them",
      parking.take_context() == [])

print("permission feedback: option 3 says what to do instead, and the model reads it")
# V2-PLAN §3.3's third option is «no, and tell Claude what to do differently».
# The deny reply's `message` is the only field on this pipe that carries a
# sentence back to the model, so the note has to
# arrive as the broker's `reason` or it is a text box that goes nowhere.
fb_hub = _Hub()
fb_broker = server.PermissionBroker(fb_hub)
fb_answer: dict = {}
threading.Thread(
    target=lambda: fb_answer.update(
        fb_broker.request("Bash", {"command": "rm -rf ."}, "tu-fb")),
    daemon=True).start()
check("the request reaches the window before anything is decided",
      _eventually(fb_broker.has_pending))
fb_id = fb_hub.events[0]["request_id"]
check("a deny carrying a note is accepted by the broker",
      fb_broker.respond(fb_id, "deny", False, "Bash", None,
                        "فقط فهرست را بگیر"))
check("and the note is what the model is told, not \"denied by the user\"",
      _eventually(lambda: fb_answer.get("reason")
                  == "فقط فهرست را بگیر"))

blank_hub = _Hub()
blank_broker = server.PermissionBroker(blank_hub)
blank_answer: dict = {}
threading.Thread(
    target=lambda: blank_answer.update(
        blank_broker.request("Bash", {"command": "ls"}, "tu-fb2")),
    daemon=True).start()
_eventually(blank_broker.has_pending)
blank_broker.respond(blank_hub.events[0]["request_id"], "deny", False, "Bash", None, "   ")
check("whitespace is not a note: the plain refusal survives",
      _eventually(lambda: blank_answer.get("reason") == "user decision"))

print("start(fork_id=): /branch is a respawn, and it is NOT a resume")
# V2-PLAN §5.5, measured: --fork-session reads the old transcript and then
# writes a NEW session id into a NEW file in the same folder. So the id we
# spawn with must not be adopted as this session's own — a fork that reported
# its parent's id would have two live processes claiming one transcript in the
# sidebar, which is the corruption /api/session/resume exists to refuse.
spawned: list[list[str]] = []


def _capture_popen(*a, **k):
    spawned.append(list(a[0]))
    return _FakeProc()


fork = server.ClaudeSession(Path("D:/x"), _Hub(), "claude.exe")
fork._read_stdout = lambda proc, generation: None
fork._read_stderr = lambda proc, generation: None
fork._fetch_init_info = lambda generation: None
fork._publish_resume_prefill = lambda generation: None
_real_popen = server.subprocess.Popen
server.subprocess.Popen = _capture_popen
try:
    fork.start(fork_id="parent-session-id")
    forked_argv = spawned[-1]
    forked_id = fork.session_id
    fork.start(resume_id="parent-session-id")
    resumed_argv = spawned[-1]
    resumed_id = fork.session_id
finally:
    server.subprocess.Popen = _real_popen
check("a fork spawns --resume <id> --fork-session",
      forked_argv[-3:] == ["--resume", "parent-session-id", "--fork-session"])
check("and refuses to claim the parent's id", forked_id is None)
check("a plain resume is unchanged: no --fork-session",
      resumed_argv[-2:] == ["--resume", "parent-session-id"]
      and "--fork-session" not in resumed_argv)
check("and it still adopts the id it resumed", resumed_id == "parent-session-id")

print("open_known_file: a KEY into a fixed map, never a path off the request")
# This route hands a string to the Windows shell. /api/project/reveal guards
# itself by demanding an existing FOLDER; a file has no such check, so the only
# defence that holds is that the page cannot name the string at all.
opened: list[str] = []
# desktop_open is the one door to the shell (startfile / xdg-open), so the stub
# there runs anywhere; has_desktop is pinned so a headless box opens "too".
_real_desktop_open, _real_has_desktop = server.desktop_open, server.has_desktop
server.desktop_open = lambda path: opened.append(str(path))
server.has_desktop = lambda: True
_seed_home = Path(tempfile.mkdtemp(prefix="pcg-home-"))
_seed_proj = Path(tempfile.mkdtemp(prefix="pcg-proj-"))
_real_home = server.Path.home
server.Path.home = classmethod(lambda cls: _seed_home)
try:
    check("an unknown key opens nothing",
          server.open_known_file("../../../windows/system32/calc.exe", None)
          == (None, "unknown file") and not opened)
    check("and so does a name that is not in the map",
          server.open_known_file("settings.json", None) == (None, "unknown file"))
    seeded, seed_err = server.open_known_file("keybindings", None)
    check("a file that has never existed is created, then opened",
          seed_err is None and seeded is not None
          and Path(seeded).read_text(encoding="utf-8") == "{}\n"
          and opened == [seeded])
    project = _seed_proj
    memo, memo_err = server.open_known_file("project-memory", project)
    check("the project's own CLAUDE.md is the session's, not the home one",
          memo_err is None and Path(memo).parent == project)
    check("and a project file is unreachable when no session is open",
          server.open_known_file("project-memory", None) == (None, "unknown file"))

    print("export_transcript: /export writes the text and opens it")
    opened.clear()
    out_path, out_err = server.export_transcript("گفتگو\nline two")
    check("the file holds exactly what the window sent",
          out_err is None and out_path is not None
          and Path(out_path).read_text(encoding="utf-8") == "گفتگو\nline two")
    check("and it is handed to the shell, not polled like a draft",
          opened == [out_path])

    print("no desktop here (--serve): files are still made, nothing is opened")
    # The REAL door, which raises with no desktop: a caller that still knocked
    # would come back with an error (and edit_externally would not wait 300 s).
    server.has_desktop = lambda: False
    server.desktop_open = _real_desktop_open
    opened.clear()
    remote_path, remote_err = server.open_known_file("memory", None)
    check("open_known_file still names the file and opens nothing",
          remote_err is None and Path(remote_path).is_file() and not opened)
    remote_out, remote_out_err = server.export_transcript("x")
    check("and so does export_transcript", remote_out_err is None and not opened)
    check("Ctrl+G's editor never starts", server.edit_externally("draft") == ("draft", False))

    print("checked_link: /api/open-link hands only a web or mail link to the shell")
    check("http, https and mailto pass unchanged",
          [server.checked_link(u) for u in ("https://a.b/c?d=1#e", "http://a.b", "mailto:x@y.z")]
          == ["https://a.b/c?d=1#e", "http://a.b", "mailto:x@y.z"])
    check("anything startfile would RUN is refused",
          not any(server.checked_link(u) for u in (
              "file:///C:/Windows/System32/calc.exe", r"C:\Windows\System32\calc.exe",
              "ms-settings:", "javascript:alert(1)", "https:", "https://a.b/ c",
              "https://a.b/\nc", "", None, 5, "https://" + "a" * 4096)))
finally:
    server.desktop_open, server.has_desktop = _real_desktop_open, _real_has_desktop
    server.Path.home = _real_home
    shutil.rmtree(_seed_home, ignore_errors=True)
    shutil.rmtree(_seed_proj, ignore_errors=True)

print("spawn_args: --worktree is orthogonal to the resume flags")
# Lifted out of start() so the argv can be asserted without a process. The one
# thing that has to hold: a RESUMED worktree session carries both flags, because
# --resume alone would run the conversation against the repo's own checkout --
# the wrong files, silently.
check("a plain conversation asks for no worktree",
      "--worktree" not in server.spawn_args())
check("a name is appended as its own flag pair",
      server.spawn_args(worktree="agent-2")[-2:] == ["--worktree", "agent-2"])
check("resume keeps its own flags AND the worktree",
      server.spawn_args(resume_id="sess-1", worktree="agent-2")[-4:]
      == ["--resume", "sess-1", "--worktree", "agent-2"])
check("a branch (/branch) forks inside the same worktree",
      server.spawn_args(fork_id="sess-1", worktree="agent-2")[-5:]
      == ["--resume", "sess-1", "--fork-session", "--worktree", "agent-2"])
check("fork still wins over resume, worktree or not",
      "--fork-session" in server.spawn_args(resume_id="a", fork_id="b")
      and server.spawn_args(resume_id="a", fork_id="b").count("--resume") == 1)
check("every spawn still carries the base args",
      server.spawn_args(worktree="x")[:len(server.CLAUDE_ARGS)] == server.CLAUDE_ARGS)
# /add-dir: one --add-dir per folder (the option is variadic), kept on resume.
_added = server.spawn_args(resume_id="s", add_dirs=["C:/a b", "D:/c"])
check("/add-dir folders ride on the spawn, one flag each, with the resume",
      _added[len(server.CLAUDE_ARGS):] == ["--add-dir", "C:/a b", "--add-dir", "D:/c",
                                           "--resume", "s"])
check("no /add-dir, no flag", "--add-dir" not in server.spawn_args(resume_id="s"))
# pcg-ahh.4: a fork from a message is the CLI's own cut, measured free on 2.1.289.
check("a fork from a message cuts the copy with --resume-session-at",
      server.spawn_args(fork_id="s", fork_at="m-1", worktree="w")[-7:]
      == ["--resume", "s", "--fork-session", "--resume-session-at", "m-1", "--worktree", "w"])
check("...and a plain resume never carries a cut",
      "--resume-session-at" not in server.spawn_args(resume_id="s", fork_at="m-1"))
check("--chrome only when asked, and the worktree still last",
      "--chrome" not in server.spawn_args()
      and server.spawn_args(resume_id="s", worktree="w", chrome=True)[-5:]
      == ["--chrome", "--resume", "s", "--worktree", "w"])
_saved_cfg = os.environ.get("CLAUDE_CONFIG_DIR")
with tempfile.TemporaryDirectory() as tmp:
    os.environ["CLAUDE_CONFIG_DIR"] = tmp
    try:
        check("no .claude.json → no --chrome", server.chrome_default_enabled() is False)
        (Path(tmp) / ".claude.json").write_text('{"claudeInChromeDefaultEnabled": true}',
                                                encoding="utf-8")
        check("the TUI's Chrome default is honoured", server.chrome_default_enabled() is True)
        (Path(tmp) / ".claude.json").write_text('{"claudeInChromeDefaultEnabled": false',
                                                encoding="utf-8")
        check("a half-written .claude.json reads as off", server.chrome_default_enabled() is False)
    finally:
        if _saved_cfg is None:
            os.environ.pop("CLAUDE_CONFIG_DIR", None)
        else:
            os.environ["CLAUDE_CONFIG_DIR"] = _saved_cfg
with tempfile.TemporaryDirectory() as tmp:
    chain = Path(tmp) / "c.jsonl"
    chain.write_text('{"type":"user","uuid":"u-1","parentUuid":null}\n'
                     'not json u-2\n'
                     '{"type":"assistant","uuid":"a-1","parentUuid":"u-1"}\n'
                     '{"type": "user", "uuid": "u-2", "parentUuid": "a-1"}\n', encoding="utf-8")
    check("chain_entry finds a record by its uuid, spaced JSON too, and skips a broken line",
          server.chain_entry(chain, "u-2") == {"type": "user", "uuid": "u-2", "parentUuid": "a-1"}
          and server.chain_entry(chain, "u-1")["parentUuid"] is None
          and server.chain_entry(chain, "nope") is None
          and server.chain_entry(Path(tmp) / "missing.jsonl", "u-1") is None)

print("resolve_worktree: the name is a path segment off a request")
with tempfile.TemporaryDirectory() as tmp:
    plain = Path(tmp) / "plain"
    plain.mkdir()
    repo = Path(tmp) / "repo"
    (repo / ".git").mkdir(parents=True)
    check("no name asked for is not an error", server.resolve_worktree(plain, None)
          == (None, None) and server.resolve_worktree(plain, "  ") == (None, None))
    # Refused HERE rather than at spawn: the CLI creates the tree before it says
    # anything at all, so a tab would already exist by the time it failed.
    check("a folder with no .git refuses the whole request",
          server.resolve_worktree(plain, "auto") == (None, "not a git repo"))
    for bad in ("../evil", "..", "a/b", "a\\b", "has space", "agent!", "x" * 41,
                ".hidden", "agent.1"):
        name, error = server.resolve_worktree(repo, bad)
        check(f"refused as a name: {bad!r}", name is None and error == "bad worktree name")
    check("an ordinary name passes through unchanged",
          server.resolve_worktree(repo, "agent-2") == ("agent-2", None))
    check("auto names the first free one", server.resolve_worktree(repo, "auto")
          == ("agent-1", None))
    server.worktree_path(repo, "agent-1").mkdir(parents=True)
    server.worktree_path(repo, "agent-2").mkdir(parents=True)
    check("and skips the ones that exist", server.resolve_worktree(repo, "auto")
          == ("agent-3", None))
    # M5: the CLI makes the folder only after spawn,
    # so a second quick "auto" must not get agent-3 again off the disk alone.
    check("a name handed out is not handed out twice before its folder exists",
          server.resolve_worktree(repo, "auto") == ("agent-4", None))
    other = Path(tmp) / "other"
    (other / ".git").mkdir(parents=True)
    check("the reservation is per repo", server.resolve_worktree(other, "auto")
          == ("agent-1", None))
    picked, lock = [], threading.Lock()
    def _grab():
        name = server.next_worktree_name(other)
        with lock:
            picked.append(name)
    workers = [threading.Thread(target=_grab) for _ in range(8)]
    for w in workers:
        w.start()
    for w in workers:
        w.join()
    check("eight concurrent opens get eight names", len(set(picked)) == 8)
    check("worktree_path is the CLI's own layout",
          server.worktree_path(repo, "agent-1")
          == repo / ".claude" / "worktrees" / "agent-1")

print("list_projects: a worktree is a session of its repo, not a project")
# The CLI writes a worktree session's transcript under the WORKTREE's sanitised
# path, so without folding the sidebar grows a second top-level row per
# conversation, named `.claude` -- the wrapper leaking its own mechanism at a
# user who has never heard of a worktree.
with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    _saved_paths = (server.PROJECTS_DIR, server.RECENTS_FILE,
                    server.ARCHIVED_FILE, server.PINNED_FILE, server.NAMES_FILE)
    try:
        server.PROJECTS_DIR = root / "projects"
        server.PROJECTS_DIR.mkdir()
        for attr in ("RECENTS_FILE", "ARCHIVED_FILE", "PINNED_FILE", "NAMES_FILE"):
            setattr(server, attr, root / f"{attr.lower()}.json")

        repo = root / "repo"
        (repo / ".git").mkdir(parents=True)
        gone = root / "gone"          # a repo with no transcripts of its own
        (gone / ".git").mkdir(parents=True)
        tree = server.worktree_path(repo, "agent-1")
        tree.mkdir(parents=True)
        orphan = server.worktree_path(gone, "agent-9")
        orphan.mkdir(parents=True)

        def _seed(folder_name, cwd, session, stamp):
            folder = server.PROJECTS_DIR / folder_name
            folder.mkdir(exist_ok=True)
            (folder / f"{session}.jsonl").write_text(_line({
                "type": "user", "cwd": str(cwd), "timestamp": stamp,
                "message": {"role": "user", "content": [
                    {"type": "text", "text": "hello"}]},
            }) + "\n", encoding="utf-8")

        _seed("repo-folder", repo, "sess-repo", "2026-09-06T09:00:00.000Z")
        _seed("tree-folder", tree, "sess-tree", "2026-09-06T10:00:00.000Z")
        _seed("orphan-folder", orphan, "sess-orphan", "2026-09-06T11:00:00.000Z")

        projects = server.list_projects()
        paths = [p["path"] for p in projects]
        check("the repo is listed exactly once", paths.count(str(repo)) == 1)
        check("and no worktree path is a project of its own",
              not any("worktrees" in p for p in paths))
        entry = next(p for p in projects if p["path"] == str(repo))
        ids = [s["session_id"] for s in entry["sessions"]]
        check("both conversations hang off the repo", sorted(ids) == ["sess-repo", "sess-tree"])
        check("newest first, the worktree one included", ids[0] == "sess-tree")
        check("the folded row says which worktree it was in",
              next(s for s in entry["sessions"] if s["session_id"] == "sess-tree")
              .get("worktree") == "agent-1")
        check("a repo session carries no worktree key",
              "worktree" not in next(s for s in entry["sessions"]
                                     if s["session_id"] == "sess-repo"))
        check("the repo's own timestamp moved up to the folded session's",
              entry["modified"] == entry["sessions"][0]["modified"])
        # entry_for() would happily CREATE the parent row, which would resurrect
        # a project the user deleted the transcripts of, as a row made entirely
        # out of its worktrees.
        check("a worktree whose repo is not listed is dropped entirely",
              str(gone) not in paths and "sess-orphan" not in str(projects))
        check("git is reported so the menu can offer the action", entry["git"] is True)
    finally:
        (server.PROJECTS_DIR, server.RECENTS_FILE, server.ARCHIVED_FILE,
         server.PINNED_FILE, server.NAMES_FILE) = _saved_paths

print("CONTROL_ALLOWED: /btw is reachable, a settings blob still is not")
check("side_question is whitelisted",
      "side_question" in server.CONTROL_ALLOWED)
check("apply_flag_settings is still NOT — that is the whole point of a whitelist",
      "apply_flag_settings" not in server.CONTROL_ALLOWED)

print("list_changes / file_changes: the Changes panel's git")
with tempfile.TemporaryDirectory() as tmp:
    plain = Path(tmp) / "plain"
    plain.mkdir()
    check("a folder that is not a repository says so",
          server.list_changes(plain) == {"state": "no-repo"})
    saved_which = server.shutil.which
    server.shutil.which = lambda name: None
    try:
        check("no git on the machine says so", server.list_changes(plain) == {"state": "no-git"})
    finally:
        server.shutil.which = saved_which
    if shutil.which("git"):
        repo = Path(tmp) / "repo"
        repo.mkdir()
        def git(*args):
            subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)
        git("init", "-q")
        git("config", "user.email", "t@example.com")
        git("config", "user.name", "t")
        (repo / "a.txt").write_text("one\ntwo\n", encoding="utf-8")
        (repo / "big.txt").write_text("x\n", encoding="utf-8")
        git("add", ".")
        git("commit", "-q", "-m", "one")
        (repo / "a.txt").write_text("one\nدو\nthree\n", encoding="utf-8")
        (repo / "یادداشت.txt").write_text("سلام\n", encoding="utf-8")
        (repo / "b c.txt").write_text("x\ny\n", encoding="utf-8")
        listing = server.list_changes(repo)
        by = {f["path"]: f for f in listing.get("files", [])}
        check("a repository lists its changes", listing.get("state") == "ok")
        check("a modified file carries its counts against HEAD",
              by.get("a.txt", {}).get("status") == "M"
              and (by["a.txt"]["add"], by["a.txt"]["del"]) == (2, 1))
        check("a Persian filename arrives as itself, not as octal escapes",
              by.get("یادداشت.txt", {}).get("status") == "?"
              and by["یادداشت.txt"]["add"] == 1)
        check("a name with a space stays whole", "b c.txt" in by)
        status, one = server.file_changes(repo, "a.txt")
        check("one file's diff is git's own unified diff",
              status == 200 and one.get("state") == "ok" and "+دو" in one.get("diff", "")
              and "-two" in one["diff"])
        status, new = server.file_changes(repo, "یادداشت.txt")
        check("an untracked file comes back as an all-added diff",
              status == 200 and "@@ -0,0 +1,1 @@" in new.get("diff", "")
              and "+سلام" in new["diff"])
        for bad in ("../plain", "a.txt ", "big.txt", str(repo / "a.txt")):
            status, refused = server.file_changes(repo, bad)
            check(f"a path not in the listing is refused: {bad!r}",
                  status == 400 and refused == {"state": "unknown-file"})
        (repo / "big.txt").write_text("y" * 80 + "\n" + ("z" * 99 + "\n") * 3000,
                                      encoding="utf-8")
        status, big = server.file_changes(repo, "big.txt")
        check("a diff over the cap says how big it is instead of sending it",
              status == 200 and big.get("state") == "too-large" and big.get("lines", 0) > 3000)
    else:
        print("  skip  git is not installed here")

print("load_style_labels: the user's Persian style list (2026-10-08)")
with tempfile.TemporaryDirectory() as tmp:
    labels = Path(tmp) / "output-styles.fa.json"
    check("no file is no labels", server.load_style_labels(labels) == [])
    labels.write_text("{not json", encoding="utf-8")
    check("a malformed file is no labels, not an error", server.load_style_labels(labels) == [])
    labels.write_text(json.dumps({"version": 2, "styles": [
        {"id": "frugal-concise", "title": "کار روزمره", "description": "برای بیشتر کارها"},
        {"id": "advisor", "title": "مشاور تصمیم"},
        {"id": "", "title": "بی‌شناسه"},
        {"id": "Learning"},
        {"id": "Concise", "source": "built-in", "title": "مختصر"},
        "not a style",
    ]}, ensure_ascii=False), encoding="utf-8-sig")
    got = server.load_style_labels(labels)
    check("the file's order, a missing description as empty, the malformed and built-in entries dropped (BOM read)",
          got == [{"id": "frugal-concise", "title": "کار روزمره", "description": "برای بیشتر کارها"},
                  {"id": "advisor", "title": "مشاور تصمیم", "description": ""}])

print("«خودکار»: the CLI's own auto mode, audited from the stream (2026-12-18)")
check("the posture maps to the CLI's auto mode with no wrapper approve",
      server.POSTURES.get("auto") == ("auto", False)
      and server.CLI_MODE_POSTURE.get("auto") == "auto")
check("classifier_reason: an ordinary request is None",
      server.classifier_reason({"subtype": "can_use_tool", "tool_name": "Bash"}) is None)
check("classifier_reason: the marker with a string reason",
      server.classifier_reason({"decision_reason_type": "classifier",
                                "decision_reason": "pushes   to a shared branch"})
      == "pushes to a shared branch")
check("classifier_reason: an object reason, and a missing one is empty, not None",
      server.classifier_reason({"decision_reason": {"type": "classifier", "reason": "x"}}) == "x"
      and server.classifier_reason({"decision_reason_type": "classifier"}) == "")

g_hub = _Hub()
g = server.PermissionBroker(g_hub)


def _turn(*events):
    for ev in events:
        g.observe(ev)


def _use(uid, name, **inp):
    return {"type": "assistant", "message": {"content": [
        {"type": "tool_use", "id": uid, "name": name, "input": inp}]}}


def _res(uid, err=False):
    return {"type": "user", "message": {"content": [
        {"type": "tool_result", "tool_use_id": uid, "is_error": err, "content": "x"}]}}


_turn(_use("t0", "Write", file_path="C:/a.txt"), _res("t0"))
check("outside «خودکار» nothing is logged", g.auto_log == [] and g_hub.events == [])
g.set_posture("auto", False)
g_hub.events.clear()
_turn(_use("t1", "Write", file_path="C:/a.txt"), _use("t2", "Read", file_path="C:/b"),
      _res("t1"), _res("t2"))
check("a write the guard ran is logged with its path; a read-only tool is not",
      [(e["tool_name"], e["why"], e["target"]) for e in g.auto_log] == [("Write", "guard", "C:/a.txt")])
ev = [e for e in g_hub.events if e.get("subtype") == "permission_resolved"]
check("...and published as an auto-approval on that tool card",
      len(ev) == 1 and ev[0]["tool_use_id"] == "t1" and ev[0]["auto"] and ev[0]["why"] == "guard"
      and ev[0]["decision"] == "allow" and ev[0]["auto_count"] == 1)
_turn(_use("t3", "Bash", command="npm test"), _res("t3", err=True),
      _use("t4", "Bash", command="rm -rf build"), _res("t4", err=True))
check("a failed result waits for the turn's result", len(g.auto_log) == 1)
_turn({"type": "result", "permission_denials": [{"tool_use_id": "t4", "tool_name": "Bash"}]})
check("...then: denied as unchecked, or ran and failed",
      [(e["tool_name"], e["why"]) for e in g.auto_log[1:]] == [("Bash", "guard"), ("Bash", "unchecked")]
      and [e["decision"] for e in g_hub.events if e.get("subtype") == "permission_resolved"][-2:]
      == ["allow", "deny"])
# A call the CLI DID ask about has the dialog's own trail: not logged twice.
holder = {}
g.session_allow.add("Edit")
threading.Thread(target=lambda: holder.update(a=g.request("Edit", {"file_path": "C:/c"}, "t5")),
                 daemon=True).start()
time.sleep(0.2)
check("a remembered tool still answers an ordinary ask in «خودکار»",
      holder.get("a", {}).get("decision") == "allow")
n = len(g.auto_log)
_turn(_use("t5", "Edit", file_path="C:/c"), _res("t5"))
check("...and its result is not logged a second time by observe()", len(g.auto_log) == n)
# A call the classifier blocked and handed to the person: no grant may answer.
holder.clear()
threading.Thread(target=lambda: holder.update(a=g.request("Edit", {"file_path": "C:/d"}, "t6",
                                                         guard_reason="outside the project")),
                 daemon=True).start()
time.sleep(0.2)
pending = [e for e in g_hub.events if e.get("subtype") == "permission_request"]
check("a guard-blocked call asks the person even with «دوباره نپرس», reason attached",
      "a" not in holder and pending and pending[-1].get("guard_reason") == "outside the project")
g.respond(pending[-1]["request_id"], "deny", False, "Edit")
time.sleep(0.2)
check("...and the person's no is the answer", holder.get("a", {}).get("decision") == "deny")
g.reset_posture()
check("a fresh process forgets the guard's bookkeeping",
      not g._guard_seen and not g._guard_failed and not g._asked)

# --- written_files(): the side panel's «خروجی‌ها» (codex-blend phase 4) ----
with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    (root / "out").mkdir()
    (root / "out" / "a.md").write_text("# a", encoding="utf-8")
    (root / "out" / "b.png").write_bytes(b"\x89PNG")
    (root / "secret.txt").write_text("x", encoding="utf-8")
    log = root / "s.jsonl"

    def _use(i, name, path):
        return json.dumps({"type": "assistant", "message": {"content": [
            {"type": "tool_use", "id": i, "name": name, "input": {"file_path": path}}]}})

    def _res(i, err=False):
        return json.dumps({"type": "user", "message": {"content": [
            {"type": "tool_result", "tool_use_id": i, "is_error": err, "content": "ok"}]}})

    log.write_text("\n".join([
        _use("u1", "Write", "out/a.md"), _res("u1"),
        _use("u2", "Write", str(root / "out" / "b.png")), _res("u2"),
        _use("u3", "Write", str(root / "secret.txt")), _res("u3", err=True),
        _use("u4", "Read", str(root / "secret.txt")), _res("u4"),
        _use("u5", "Edit", "out/a.md"), _res("u5"),
        _use("u6", "Write", str(root / "gone.txt")), _res("u6"),
    ]) + "\n", encoding="utf-8")
    _real_tp = server.transcript_path
    server.transcript_path = lambda cwd, sid: log if sid == "s" else None
    try:
        rows = server.written_files(root, "s")
    finally:
        server.transcript_path = _real_tp
    names = [r["name"] for r in rows]
    check("written_files: newest write first, a re-edit moves its file up",
          names == ["gone.txt", "a.md", "b.png"])
    check("...a failed write and a Read are not outputs", "secret.txt" not in names)
    check("...a relative path resolves against the conversation's folder",
          rows[1]["path"] == str((root / "out" / "a.md").resolve()))
    check("...kinds and existence are reported",
          [(r["kind"], r["exists"]) for r in rows]
          == [("text", False), ("text", True), ("image", True)])
    check("...no session, no outputs", server.written_files(root, None) == [])

print("read_goal: the CLI's own record of /goal")
with tempfile.TemporaryDirectory() as tmp:
    log = Path(tmp) / "s.jsonl"

    def _goal_line(**got):
        return json.dumps({"type": "attachment", "attachment": {"type": "goal_status", **got}})

    def _goal_of(*lines, **kw):
        log.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return server.read_goal(log, **kw)

    _set = _goal_line(met=False, sentinel=True, condition="سبز شود")
    _chk = _goal_line(met=False, condition="سبز شود", reason="دو تا مانده")
    _pad = json.dumps({"type": "user", "message": {"content": "x" * 700_000}})
    check("no goal is None", _goal_of(json.dumps({"type": "user"})) is None
          and server.read_goal(Path(tmp) / "none.jsonl") is None)
    check("a goal just set is active, unchecked", _goal_of(_set)
          == {"condition": "سبز شود", "state": "active", "reason": "", "checks": 0})
    check("checks are counted across read blocks, the newest reason kept",
          _goal_of(_set, _chk, _pad, _chk) == {"condition": "سبز شود", "state": "active",
                                               "reason": "دو تا مانده", "checks": 2})
    check("reached", _goal_of(_set, _chk, _goal_line(met=True, condition="سبز شود", reason="ok",
                                                     iterations=3))["state"] == "met")
    check("cleared", _goal_of(_set, _goal_line(met=True, sentinel=True, condition="سبز شود"))["state"]
          == "cleared")
    check("a tool result that quotes the word is not a goal", _goal_of(json.dumps(
        {"type": "user", "message": {"content": '{"goal_status": 1} "goal_status"'}})) is None)
    check("the read is bounded", _goal_of(_set, _pad, limit=100_000) is None)

if shutil.which("git"):
    print("image_version: the before/after slider's two pictures")
    with tempfile.TemporaryDirectory() as tmp:
        repo = Path(tmp) / "r"
        (repo / "img").mkdir(parents=True)
        old, new = b"\x89PNG\r\n\x1a\nold\r\n", b"\x89PNG\r\n\x1a\nnew"
        (repo / "img" / "لوگو.png").write_bytes(old)
        (repo / "secret.txt").write_text("a", encoding="utf-8")
        _g = ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]
        for args in (["init", "-q"], ["add", "-A"], ["commit", "-qm", "x"]):
            subprocess.run([*_g, *args], cwd=repo, check=True, capture_output=True)
        check("an unchanged picture is not served", server.image_version(repo, "img/لوگو.png", "before") is None)
        (repo / "img" / "لوگو.png").write_bytes(new)
        (repo / "secret.txt").write_text("b", encoding="utf-8")
        check("before is the commit's, byte for byte",
              server.image_version(repo, "img/لوگو.png", "before") == (old, "image/png"))
        check("after is the disk's", server.image_version(repo, "img/لوگو.png", "after") == (new, "image/png"))
        check("nothing but a listed picture is served",
              server.image_version(repo, "secret.txt", "after") is None
              and server.image_version(repo, "../r/img/لوگو.png", "after") is None)

print(("FAIL — " + ", ".join(fails)) if fails else "PASS — all unit checks"
      + (f" ({len(skipped)} Windows-only skipped)" if skipped else ""))
sys.exit(1 if fails else 0)

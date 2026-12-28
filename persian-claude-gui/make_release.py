"""Build what a GitHub release needs so installed copies can update themselves
(updater.py, wiki/updater.md): persian-claude-gui.zip and update.json.

    python make_release.py --out <dir> --note "..." --note "..." [--setup]

The zip is HEAD's own files (`git archive`), so commit first. --setup marks a
release that needs setup.bat run again (a new Python, a new shortcut): the
window then sends people to the release page instead of installing it.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path

import updater

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True


def build(out: Path, notes: list[str], setup: bool) -> dict:
    from server import APP_VERSION
    out.mkdir(parents=True, exist_ok=True)
    archive = out / updater.ZIP_NAME
    # autocrlf off: the files as committed, the bytes GitHub's own zip has.
    subprocess.run(["git", "-c", "core.autocrlf=false", "archive", "--format=zip",
                    "-o", str(archive), "HEAD", "--", "persian-claude-gui"],
                   cwd=str(HERE.parent), check=True)
    with tempfile.TemporaryDirectory() as tmp:       # what the window will do with it
        updater.unpack(archive, Path(tmp) / "new")
        updater.check_package(Path(tmp) / "new", APP_VERSION)
    manifest = {"version": APP_VERSION, "notes": notes, "setup": setup,
                "sha256": hashlib.sha256(archive.read_bytes()).hexdigest()}
    raw = json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")
    if updater.read_manifest(raw) is None:
        raise SystemExit("update.json would be refused by the window")
    (out / updater.MANIFEST_NAME).write_bytes(raw)
    return manifest


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--note", action="append", default=[])
    parser.add_argument("--setup", action="store_true")
    args = parser.parse_args()
    made = build(args.out, args.note, args.setup)
    print(f"v{made['version']}  {made['sha256']}  -> {args.out}")

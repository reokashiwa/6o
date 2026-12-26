#!/usr/bin/env python3
"""Generate a macOS LaunchAgent plist for the current 6O checkout.

This writes the plist but does not bootstrap it. Run launchctl explicitly after
reviewing the job and committing the automation files.
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import plistlib
import re
import shutil
import sys
import tempfile

DEFAULT_LABEL = "jp.reo.6o.daily"
DEFAULT_STATE = Path.home() / "Library/Application Support/6o/daily"
DEFAULT_LOG = Path.home() / "Library/Logs/6o"


def parse_args(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--repo", type=Path, default=Path(__file__).absolute().parent)
    p.add_argument("--git", default=shutil.which("git"))
    p.add_argument("--hour", type=int, default=5)
    p.add_argument("--minute", type=int, default=0)
    p.add_argument("--label", default=DEFAULT_LABEL)
    p.add_argument("--state-dir", type=Path, default=DEFAULT_STATE)
    p.add_argument("--log-dir", type=Path, default=DEFAULT_LOG)
    p.add_argument("--branch", default="main")
    p.add_argument("--remote", default="origin")
    p.add_argument("--tag", default="6o-main")
    p.add_argument("--output", type=Path, help="write to alternate path (for review/testing)")
    p.add_argument("--replace", action="store_true", help="explicitly permit replacing an existing plist")
    args = p.parse_args(argv)
    if not 0 <= args.hour <= 23 or not 0 <= args.minute <= 59:
        p.error("hour must be 0..23, minute 0..59")
    if not re.fullmatch(r"[A-Za-z0-9._-]+", args.label):
        p.error("invalid label")
    if not args.git:
        p.error("git not found; specify --git")
    return args


def make_plist(args):
    repo = args.repo.expanduser().resolve()
    state = args.state_dir.expanduser().resolve()
    logs = args.log_dir.expanduser().resolve()
    git = os.path.abspath(args.git)
    # Preserve the venv executable path even when it is a symlink.
    python = os.path.abspath(sys.executable)
    runner = repo / "daily_observe.py"
    if not runner.is_file() or not os.access(git, os.X_OK) or Path(git).name != "git":
        raise ValueError("daily_observe.py or git executable not found")
    if state.is_relative_to(repo) or logs.is_relative_to(repo):
        raise ValueError("state and logs must be outside the Git checkout")
    path = os.pathsep.join(dict.fromkeys([str(Path(git).parent), str(Path(python).parent),
                                        "/opt/homebrew/bin", "/usr/local/bin", "/usr/bin",
                                        "/bin", "/usr/sbin", "/sbin"]))
    return {
        "Label": args.label,
        "ProgramArguments": [python, str(runner), "--repo", str(repo), "--state-dir", str(state),
                             "--git", git, "--branch", args.branch, "--remote", args.remote,
                             "--tag", args.tag],
        "WorkingDirectory": str(repo),
        "EnvironmentVariables": {"PATH": path, "PYTHONUNBUFFERED": "1", "GIT_TERMINAL_PROMPT": "0"},
        "StartCalendarInterval": {"Hour": args.hour, "Minute": args.minute},
        "RunAtLoad": False,
        "KeepAlive": False,
        "StandardOutPath": str(logs / "daily.log"),
        "StandardErrorPath": str(logs / "daily.err.log"),
        "ProcessType": "Background",
    }


def main(argv=None):
    args = parse_args(argv)
    try:
        if sys.platform != "darwin" and args.output is None:
            raise ValueError("default LaunchAgents destination is for macOS; use --output for review elsewhere")
        dest = (args.output or Path.home() / "Library/LaunchAgents" / (args.label + ".plist")).expanduser().absolute()
        if dest.exists() and not args.replace:
            raise ValueError(f"plist already exists: {dest}; review before using --replace")
        if dest.is_symlink():
            raise ValueError("refusing to replace a symlinked plist")
        plist = make_plist(args)
        args.state_dir.expanduser().mkdir(parents=True, exist_ok=True, mode=0o700)
        args.log_dir.expanduser().mkdir(parents=True, exist_ok=True, mode=0o700)
        dest.parent.mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(prefix="." + dest.name, dir=dest.parent)
        tmp = Path(name)
        try:
            with os.fdopen(fd, "wb") as f:
                plistlib.dump(plist, f, sort_keys=False)
                f.flush()
                os.fsync(f.fileno())
            if args.replace:
                os.replace(tmp, dest)
            else:
                # Atomic no-overwrite installation in the destination directory.
                os.link(tmp, dest)
        finally:
            tmp.unlink(missing_ok=True)
        print(f"Generated: {dest}")
        print(f"Schedule: {args.hour:02d}:{args.minute:02d} daily (Mac local timezone)")
        print(f"Python: {plist['ProgramArguments'][0]}")
        print(f"Git: {args.git}")
        print(f"Logs: {args.log_dir.expanduser()}")
        print("The LaunchAgent has not been loaded. Verify the plist and run launchctl bootstrap.")
        return 0
    except (OSError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

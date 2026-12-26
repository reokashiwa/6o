#!/usr/bin/env python3
"""Run a single 6O daily observation transaction and publish it to Git.

The main checkout is not changed until scan, diff and dashboard generation all
succeed in a detached temporary worktree. Only generated data is committed.
"""
from __future__ import annotations

import argparse
import contextlib
import fcntl
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from zoneinfo import ZoneInfo

JST = ZoneInfo("Asia/Tokyo")
OBS = "data/observations.json"
REPORT = "data/last_scan.json"
DIFF = "data/changes.json"
MASTER = "data/universities.json"
PUBLIC = "docs/data"
SCRIPTS = ("dns_scanner.py", "dns_diff.py", "build_dashboard.py")
DEFAULT_STATE = Path.home() / "Library/Application Support/6o/daily"
RETRY_DELAYS = (0, 15, 45)


class JobError(RuntimeError):
    pass


def log(message):
    print(f"[{datetime.now(JST).isoformat(timespec='seconds')}] {message}", flush=True)


def day(value):
    d = datetime.fromisoformat(value)
    if d.tzinfo is None:
        raise JobError("observation timestamp lacks a timezone")
    return d.astimezone(JST).date().isoformat()


def today():
    return datetime.now(JST).date().isoformat()


def read_json(path):
    obj = json.loads(path.read_bytes())
    if not isinstance(obj, dict):
        raise JobError(f"invalid JSON object: {path}")
    return obj


def atomic_json(path, doc):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix="." + path.name + ".", dir=path.parent)
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(doc, f, ensure_ascii=False, indent=2, sort_keys=True)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


@contextlib.contextmanager
def locked(state):
    state.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (state / "run.lock").open("a+") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise JobError("another 6O daily invocation is running") from exc
        yield


def checked_report(root):
    raw = (root / OBS).read_bytes()
    r = read_json(root / REPORT)
    if r.get("schema_version") != 1 or r.get("snapshot_written") is not True or r.get("degraded") is not False:
        raise JobError("last_scan is not a successful saved observation")
    if r.get("snapshot_sha256") != hashlib.sha256(raw).hexdigest():
        raise JobError("last_scan does not match observations.json SHA-256")
    sel = r.get("selection")
    if not isinstance(sel, dict) or any(k not in sel or sel[k] is not None for k in ("ids", "categories", "limit")):
        raise JobError("last_scan is a partial observation")
    day(r["finished_at"])
    return r


def generated(path):
    return path in (OBS, REPORT, DIFF) or path.startswith(PUBLIC + "/")


def run_process(command, cwd, env, timeout, capture=False):
    """No shell expansion. Terminate the whole child process group on timeout."""
    try:
        p = subprocess.Popen(command, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE if capture else None,
                             stderr=subprocess.PIPE if capture else None,
                             start_new_session=True)
    except OSError as exc:
        raise JobError(f"cannot launch {command[0]}: {exc}") from exc
    try:
        out, err = p.communicate(timeout=timeout)
    except (subprocess.TimeoutExpired, KeyboardInterrupt, SystemExit) as exc:
        try:
            os.killpg(p.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        try:
            p.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            p.communicate()
        if isinstance(exc, subprocess.TimeoutExpired):
            raise JobError(f"command timed out after {timeout}s: {command[0]} {command[1]}") from exc
        raise
    if p.returncode:
        detail = (err or b"").decode(errors="replace").strip()
        raise JobError(f"command failed ({p.returncode}): {shlex.join(command)}" +
                       (f"\n{detail}" if detail else ""))
    return out if capture else b""


class Job:
    def __init__(self, args):
        self.args = args
        self.repo = args.repo.expanduser().resolve()
        self.state = args.state_dir.expanduser().resolve()
        self.pending_path = self.state / "pending.json"
        # Do not resolve the venv symlink: invoking the real system binary would
        # lose venv site-packages.
        self.python = os.path.abspath(sys.executable)
        self.git_path = os.path.abspath(args.git)
        self.env = dict(os.environ)
        # dns_diff.py and build_dashboard.py invoke "git" via PATH.
        self.env["PATH"] = os.pathsep.join(dict.fromkeys([
            str(Path(self.git_path).parent), str(Path(self.python).parent),
            "/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin",
            "/usr/sbin", "/sbin", *self.env.get("PATH", "").split(os.pathsep)
        ]))
        self.env["GIT_TERMINAL_PROMPT"] = "0"
        self.env["GIT_EDITOR"] = "true"
        self.env["GIT_SEQUENCE_EDITOR"] = "true"
        self.env["PYTHONUNBUFFERED"] = "1"
        # Do not carry a caller's alternate index/worktree into the transaction.
        for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR",
                    "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES"):
            self.env.pop(key, None)

    def git(self, *args, root=None, timeout=120, capture=True, env=None):
        return run_process([self.git_path, *map(str, args)], root or self.repo,
                           env or self.env, timeout, capture)

    def text(self, *args, **kwargs):
        return self.git(*args, **kwargs).decode(errors="replace").strip()

    def head(self):
        return self.text("rev-parse", "HEAD")

    def assert_main_clean(self, expected=None):
        if self.text("symbolic-ref", "--short", "HEAD") != self.args.branch:
            raise JobError("wrong checkout branch; refusing to modify it")
        if self.git("status", "--porcelain=v1", "--untracked-files=no").strip():
            raise JobError("tracked working tree or index is dirty; commit or review changes manually")
        # Untracked venvs and unrelated files are fine. Untracked generated
        # data could be overwritten by a fast-forward, so refuse those.
        extra = self.git("ls-files", "--others", "--exclude-standard", "-z", "--",
                         OBS, REPORT, DIFF, PUBLIC)
        if extra:
            raise JobError("untracked generated files in the main checkout; review manually")
        if expected is not None and self.head() != expected:
            raise JobError("main HEAD changed during the job; refusing to merge/push")
        # Do not fast-forward through an in-progress merge/rebase/cherry-pick.
        for marker in ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge", "rebase-apply", "BISECT_LOG"):
            path = Path(self.text("rev-parse", "--git-path", marker))
            if not path.is_absolute():
                path = self.repo / path
            if path.exists():
                raise JobError(f"Git operation in progress: {marker}")

    def preflight(self):
        if os.path.basename(self.git_path) != "git" or not os.access(self.git_path, os.X_OK):
            raise JobError("--git must point to an executable named git")
        if self.state.is_relative_to(self.repo):
            raise JobError("state directory must be outside the repository")
        if Path(self.text("rev-parse", "--show-toplevel")).resolve() != self.repo:
            raise JobError("--repo is not the repository root")
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]*", self.args.branch) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]*", self.args.remote):
            raise JobError("unsupported branch or remote name")
        self.git("check-ref-format", "refs/heads/" + self.args.branch)
        self.assert_main_clean()
        expected = f"refs/remotes/{self.args.remote}/{self.args.branch}"
        if self.text("rev-parse", "--symbolic-full-name", "@{upstream}") != expected:
            raise JobError(f"branch must track {self.args.remote}/{self.args.branch}")
        # Refuse a missing or ambiguous push destination. An explicit branch
        # refspec is used later rather than push.default.
        push_urls = self.text("remote", "get-url", "--push", "--all", self.args.remote).splitlines()
        if len(push_urls) != 1 or not push_urls[0]:
            raise JobError("remote has zero or multiple push URLs")
        log(f"repo={self.repo}; branch={self.args.branch}; git={self.git_path}; python={self.python}")
        log(f"state={self.state}; object_format={self.text('rev-parse', '--show-object-format')}")
        if not self.args.push_only:
            for name in (*SCRIPTS, MASTER, OBS, REPORT, DIFF, PUBLIC + "/dashboard.json"):
                if not (self.repo / name).is_file():
                    raise JobError(f"required input missing: {name}")
                self.git("ls-files", "--error-unmatch", "--", name)
            for mod in ("dns", "tldextract"):
                if importlib.util.find_spec(mod) is None:
                    raise JobError(f"missing dependency in this Python environment: {mod}")
            checked_report(self.repo)

    def upstream_head(self):
        return self.text("rev-parse", "@{upstream}")

    def validate_pending(self, state):
        if (state.get("schema_version") != 1 or state.get("repo") != str(self.repo)
                or state.get("branch") != self.args.branch or state.get("remote") != self.args.remote):
            raise JobError("pending publication belongs to another repository or branch")
        base, commit = state["base"], state["commit"]
        for oid in (base, commit):
            if not isinstance(oid, str) or not re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", oid):
                raise JobError("invalid pending commit ID")
        if self.text("rev-list", "--parents", "-n", "1", commit).split() != [commit, base]:
            raise JobError("pending publication is not exactly one commit on its recorded base")
        paths = self.git("diff", "--name-only", "-z", base, commit).decode().split("\0")
        if not any(paths) or any(not generated(p) for p in paths if p):
            raise JobError("pending commit includes unexpected changes")
        report = json.loads(self.git("show", f"{commit}:{REPORT}"))
        if (report.get("snapshot_written") is not True or report.get("degraded") is not False
                or report.get("finished_at") != state.get("observed_at")
                or report.get("snapshot_sha256") != state.get("snapshot_sha256")
                or hashlib.sha256(self.git("show", f"{commit}:{OBS}")).hexdigest() != state.get("snapshot_sha256")):
            raise JobError("pending commit report does not match recovery state")
        return base, commit

    def push_pending(self):
        state = read_json(self.pending_path)
        base, commit = self.validate_pending(state)
        self.assert_main_clean()
        current = self.head()
        upstream = self.upstream_head()
        if current not in (base, commit) or upstream not in (base, commit):
            raise JobError("pending publication and branch have diverged; review Git state manually")
        if current == base:
            log(f"recovering prepared commit {commit}")
            self.git("merge", "--ff-only", "--no-edit", commit, capture=False)
        self.assert_main_clean(commit)
        # Set timeout/BatchMode only when the user's existing SSH command
        # configuration does not override it. Never change host-key policy.
        env = dict(self.env)
        if "GIT_SSH_COMMAND" not in env and "GIT_SSH" not in env:
            p = subprocess.run([self.git_path, "config", "--get", "core.sshCommand"],
                               cwd=self.repo, env=env, capture_output=True, timeout=10)
            if p.returncode == 1:
                env["GIT_SSH_COMMAND"] = ("ssh -o BatchMode=yes -o ConnectTimeout=20 "
                                         "-o ServerAliveInterval=15 -o ServerAliveCountMax=3")
        ref = f"refs/heads/{self.args.branch}"
        for n, delay in enumerate(RETRY_DELAYS, 1):
            if delay:
                log(f"retry push in {delay}s")
                time.sleep(delay)
            self.assert_main_clean(commit)
            log(f"push attempt {n}/{len(RETRY_DELAYS)}: {commit}")
            try:
                # Push exactly the prepared commit, not a mutable branch ref.
                self.git("push", "--porcelain", "--no-follow-tags", "--recurse-submodules=no", self.args.remote, f"{commit}:{ref}",
                         timeout=self.args.push_timeout, capture=False, env=env)
            except JobError as exc:
                log(str(exc))
                if n == len(RETRY_DELAYS):
                    raise JobError("push retries exhausted; committed observation retained, pending state preserved")
            else:
                self.pending_path.unlink()
                log("push successful; pending state cleared")
                return

    def step(self, root, script, *args, timeout):
        command = [self.python, str(root / script), *args]
        log(f"start {script}")
        run_process(command, root, self.env, timeout)
        log(f"complete {script}")

    def scan_and_prepare(self, base):
        temp = Path(tempfile.mkdtemp(prefix="worktree-", dir=self.state))
        root = temp / "checkout"
        added = False
        try:
            self.git("worktree", "add", "--detach", root, base, capture=False)
            added = True
            previous = checked_report(root)
            self.step(root, "dns_scanner.py", "-i", MASTER, "--tag", self.args.tag,
                      timeout=self.args.scan_timeout)
            report = checked_report(root)
            if (datetime.fromisoformat(report["finished_at"]) <= datetime.fromisoformat(previous["finished_at"])
                    or day(report["finished_at"]) != today() or report.get("tag") != self.args.tag):
                raise JobError("scanner did not produce a new observation for the current JST date/tag")
            self.step(root, "dns_diff.py", "--previous-ref", base, timeout=300)
            self.step(root, "build_dashboard.py", timeout=self.args.build_timeout)
            diff = read_json(root / DIFF)
            dashboard = read_json(root / PUBLIC / "dashboard.json")
            if diff["current"]["snapshot_sha256"] != report["snapshot_sha256"] or dashboard["current"]["snapshot_sha256"] != report["snapshot_sha256"]:
                raise JobError("generated diff or dashboard does not match observation")
            if diff["current"]["finished_at"] != report["finished_at"] or dashboard["current"]["observed_at"] != report["finished_at"]:
                raise JobError("generated data does not match observation time")
            self.git("add", "--", OBS, REPORT, DIFF, PUBLIC, root=root)
            paths = self.git("diff", "--cached", "--name-only", "-z", root=root).decode().split("\0")
            if not any(paths) or any(not generated(p) for p in paths if p):
                raise JobError("empty or unexpected generated commit")
            self.assert_main_clean(base)
            if self.upstream_head() != base:
                raise JobError("upstream tracking ref changed during observation")
            date = day(report["finished_at"])
            self.git("commit", "-m", f"6O daily observation {date}", root=root, capture=False)
            commit = self.text("rev-parse", "HEAD", root=root)
            # Persist recovery state BEFORE updating the user's branch. This
            # also covers a crash just before/after the fast-forward or push.
            pending = {"schema_version": 1, "repo": str(self.repo), "branch": self.args.branch,
                       "remote": self.args.remote, "base": base, "commit": commit,
                       "observed_at": report["finished_at"], "snapshot_sha256": report["snapshot_sha256"]}
            self.validate_pending(pending)
            atomic_json(self.pending_path, pending)
            self.push_pending()
        except BaseException:
            if added:
                try:
                    # Preserve the failed candidate report locally if the
                    # scanner wrote a new one; never publish it automatically.
                    candidate = root / REPORT
                    if candidate.exists() and candidate.read_bytes() != self.git("show", f"{base}:{REPORT}"):
                        (self.state / "last_failed_run_report.json").write_bytes(candidate.read_bytes())
                except (OSError, JobError):
                    pass
            raise
        finally:
            if added:
                try:
                    # This isolated worktree was created by this invocation;
                    # removing it never resets the user's real checkout.
                    self.git("worktree", "remove", "--force", root, capture=False)
                except JobError as exc:
                    log(f"temporary worktree cleanup failed: {root}: {exc}")
                    # Preserve directory for manual diagnosis.
                    root = None
            if root is not None:
                shutil.rmtree(temp, ignore_errors=True)

    def execute(self):
        with locked(self.state):
            self.preflight()
            if self.args.check:
                if self.pending_path.exists():
                    self.validate_pending(read_json(self.pending_path))
                    log("CHECK: pending publication exists; next regular invocation will retry it")
                elif self.head() != self.upstream_head():
                    raise JobError("local HEAD differs from upstream tracking ref; sync/review manually")
                else:
                    log("CHECK: local branch matches upstream tracking ref")
                report = checked_report(self.repo)
                log(f"CHECK: most recent observation={report['finished_at']}; today(JST)={today()}")
                log("CHECK successful; no DNS lookup, commit, push or fetch performed")
                return
            if self.pending_path.exists():
                self.push_pending()
            if self.args.push_only:
                log("push-only: no pending publication remains")
                return
            base = self.head()
            self.assert_main_clean(base)
            # Do not auto-publish unrelated local commits or pull/merge a
            # remote branch. Only the job's own pending commit is retried.
            if base != self.upstream_head():
                raise JobError("local HEAD differs from upstream tracking ref; sync/review manually")
            report = checked_report(self.repo)
            date = day(report["finished_at"])
            if date > today():
                raise JobError("last observation is in the future (JST)")
            if not self.args.force and date == today():
                log(f"observation already exists for {date}; skip DNS scan")
                return
            self.scan_and_prepare(base)
            log("daily observation and publication complete")


def parse_args(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--repo", type=Path, default=Path(__file__).absolute().parent)
    p.add_argument("--state-dir", type=Path, default=DEFAULT_STATE)
    p.add_argument("--git", default=shutil.which("git"), help="absolute path to existing git executable")
    p.add_argument("--branch", default="main")
    p.add_argument("--remote", default="origin")
    p.add_argument("--tag", default="6o-main")
    p.add_argument("--scan-timeout", type=int, default=5400, help="hard scan deadline (seconds)")
    p.add_argument("--build-timeout", type=int, default=1200)
    p.add_argument("--push-timeout", type=int, default=180)
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="validate local prerequisites; no DNS or Git network operations")
    mode.add_argument("--push-only", action="store_true", help="retry only this job's pending commit")
    mode.add_argument("--force", action="store_true", help="allow another observation today (will publish)")
    args = p.parse_args(argv)
    if not args.git or min(args.scan_timeout, args.build_timeout, args.push_timeout) <= 0:
        p.error("git and positive timeouts required")
    return args


def main(argv=None):
    try:
        # launchd's SIGTERM should unwind the worktree/child-process cleanup.
        signal.signal(signal.SIGTERM, lambda signum, frame: sys.exit(143))
        Job(parse_args(argv)).execute()
        return 0
    except (JobError, OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        log(f"ERROR: {exc}")
        return 1
    except KeyboardInterrupt:
        log("interrupted")
        return 130


if __name__ == "__main__":
    sys.exit(main())

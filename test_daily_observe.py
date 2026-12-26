"""Offline transaction tests; Git pushes go only to a temporary local bare repo."""
import contextlib
from datetime import datetime, timedelta
import hashlib
import io
import json
import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import daily_observe as d
import install_launchagent as installer


SCANNER = """import argparse, hashlib, json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo
p=argparse.ArgumentParser();p.add_argument('-i');p.add_argument('--tag');a=p.parse_args()
r=Path('data/observations.json')
v=json.loads(r.read_text());v['counter']+=1
r.write_text(json.dumps(v))
report={'schema_version':1,'snapshot_written':True,'degraded':False,
        'selection':{'ids':None,'categories':None,'limit':None},
        'snapshot_sha256':hashlib.sha256(r.read_bytes()).hexdigest(),
        'finished_at':datetime.now(ZoneInfo('Asia/Tokyo')).isoformat(),'tag':a.tag}
Path('data/last_scan.json').write_text(json.dumps(report))
"""
DIFFER = """import json
from pathlib import Path
r=json.loads(Path('data/last_scan.json').read_text())
Path('data/changes.json').write_text(json.dumps({'current':r}))
"""
BUILDER = """import json
from pathlib import Path
r=json.loads(Path('data/last_scan.json').read_text())
Path('docs/data/dashboard.json').write_text(json.dumps({'current':{'snapshot_sha256':r['snapshot_sha256'],'observed_at':r['finished_at']}}))
"""


class RepoTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="6o test ")
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.repo = root / "repo with spaces"; self.repo.mkdir()
        self.remote = root / "remote.git"
        self.state = root / "state with spaces"
        self.git_path = shutil.which("git")
        self.git("init", "--object-format=sha256", "-b", "main")
        self.git("init", "--bare", "--object-format=sha256", str(self.remote))
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test@example.invalid")
        for name, text in (("dns_scanner.py", SCANNER), ("dns_diff.py", DIFFER), ("build_dashboard.py", BUILDER)):
            (self.repo/name).write_text(text)
        (self.repo/"data").mkdir()
        (self.repo/"docs/data").mkdir(parents=True)
        (self.repo/d.MASTER).write_text("{}")
        (self.repo/d.DIFF).write_text("{}")
        (self.repo/"docs/data/dashboard.json").write_text("{}")
        (self.repo/d.OBS).write_text('{"counter":0}')
        r = {"schema_version":1,"snapshot_written":True,"degraded":False,
             "selection":{"ids":None,"categories":None,"limit":None},
             "snapshot_sha256":hashlib.sha256((self.repo/d.OBS).read_bytes()).hexdigest(),
             "finished_at":(datetime.now(d.JST)-timedelta(days=1)).isoformat(),"tag":"6o-main"}
        (self.repo/d.REPORT).write_text(json.dumps(r))
        (self.repo/"note.txt").write_text("original")
        self.git("add", ".")
        self.git("commit", "-m", "baseline")
        self.git("remote", "add", "origin", str(self.remote))
        self.git("push", "-u", "origin", "main")
        self.base = self.head()

    def git(self,*args,root=None):
        return subprocess.run([self.git_path,*args], cwd=root or self.repo, check=True,
                              capture_output=True, text=True).stdout.strip()

    def head(self):
        return self.git("rev-parse","HEAD")

    def remote_head(self):
        return self.git("--git-dir",str(self.remote),"rev-parse","refs/heads/main")

    def job(self,*extra):
        a=d.parse_args(["--repo",str(self.repo),"--state-dir",str(self.state),
                        "--git",self.git_path,*extra])
        return d.Job(a)

    @contextlib.contextmanager
    def offline(self):
        # Production preflight validates installed dnspython/tldextract. These
        # tests use deterministic fixture scripts, not DNS or third-party libs.
        with patch.object(d.importlib.util,"find_spec",return_value=True), patch.object(d,"RETRY_DELAYS",(0,0,0)), contextlib.redirect_stdout(io.StringIO()):
            yield

    def execute(self,*extra):
        with self.offline():
            self.job(*extra).execute()

    def test_success_sha256_and_same_day_skip(self):
        self.execute()
        current = self.head()
        self.assertNotEqual(self.base,current)
        self.assertEqual(len(current),64)
        self.assertEqual(current,self.remote_head())
        self.assertEqual(self.git("status","--porcelain"),"")
        self.assertFalse((self.state/"pending.json").exists())
        self.assertEqual(json.loads((self.repo/d.OBS).read_text())["counter"],1)
        self.assertFalse(any(self.state.glob("worktree-*")))
        self.execute()
        self.assertEqual(self.head(),current)
        self.assertEqual(self.remote_head(),current)

    def test_check_no_changes(self):
        self.execute("--check")
        self.assertEqual(self.head(),self.base)
        self.assertEqual(self.remote_head(),self.base)

    def test_dirty_refused(self):
        (self.repo/"note.txt").write_text("uncommitted")
        with self.assertRaisesRegex(d.JobError,"dirty"):
            self.execute()
        self.assertEqual(self.head(),self.base)

    def test_manual_ahead_refused(self):
        (self.repo/"note.txt").write_text("manual")
        self.git("add","note.txt");self.git("commit","-m","manual")
        with self.assertRaisesRegex(d.JobError,"upstream"):
            self.execute()
        self.assertEqual(self.remote_head(),self.base)

    def commit_fixture_change(self,name,contents):
        (self.repo/name).write_text(contents)
        self.git("add",name);self.git("commit","-m","fixture")
        self.git("push","origin","main")
        self.base=self.head()

    def test_scan_failure_keeps_main(self):
        self.commit_fixture_change("dns_scanner.py","raise SystemExit(2)")
        with self.assertRaises(d.JobError):
            self.execute()
        self.assertEqual(self.head(),self.base)
        self.assertEqual(self.remote_head(),self.base)
        self.assertEqual(self.git("status","--porcelain"),"")
        self.assertFalse((self.state/"pending.json").exists())
        self.assertFalse(any(self.state.glob("worktree-*")))

    def test_diff_failure_keeps_main(self):
        self.commit_fixture_change("dns_diff.py","raise SystemExit(1)")
        with self.assertRaises(d.JobError):
            self.execute()
        self.assertEqual(self.head(),self.base)
        self.assertEqual(self.remote_head(),self.base)
        self.assertEqual(json.loads((self.repo/d.OBS).read_text())["counter"],0)

    def test_push_retry_retains_observation(self):
        hook=self.remote/"hooks/pre-receive"
        hook.write_text("#!/bin/sh\nexit 1\n");hook.chmod(0o755)
        with self.assertRaisesRegex(d.JobError,"push retries exhausted"):
            self.execute()
        current=self.head()
        self.assertNotEqual(current,self.base)
        self.assertEqual(self.remote_head(),self.base)
        self.assertTrue((self.state/"pending.json").exists())
        self.assertEqual(json.loads((self.repo/d.OBS).read_text())["counter"],1)
        hook.unlink()
        self.execute("--push-only")
        self.assertEqual(self.head(),current)
        self.assertEqual(self.remote_head(),current)
        self.assertFalse((self.state/"pending.json").exists())
        self.execute()
        self.assertEqual(self.head(),current)

    def test_recover_pre_merge_crash(self):
        with patch.object(d.Job,"push_pending",side_effect=d.JobError("simulated interruption")):
            with self.assertRaisesRegex(d.JobError,"simulated"):
                self.execute()
        self.assertEqual(self.head(),self.base)
        self.assertEqual(self.remote_head(),self.base)
        pending=json.loads((self.state/"pending.json").read_text())
        self.execute("--push-only")
        self.assertEqual(self.head(),pending["commit"])
        self.assertEqual(self.remote_head(),pending["commit"])

    def test_lock_refuses_second(self):
        with d.locked(self.state):
            with self.assertRaisesRegex(d.JobError,"another"):
                self.execute("--check")

    def test_no_untracked_unrelated_commit(self):
        (self.repo/"my-local-notes.txt").write_text("not for public")
        self.execute()
        self.assertFalse(self.git("ls-files","--","my-local-notes.txt"))
        self.assertTrue((self.repo/"my-local-notes.txt").exists())

    def test_install_plist(self):
        (self.repo/"daily_observe.py").write_text("# fake")
        dest=self.state/"agent.plist"
        args=["--repo",str(self.repo),"--git",self.git_path,
              "--state-dir",str(self.state),"--log-dir",str(self.state/"logs"),
              "--output",str(dest),"--hour","5","--minute","30"]
        self.assertEqual(installer.main(args),0)
        p=plistlib.loads(dest.read_bytes())
        self.assertEqual(p["StartCalendarInterval"],{"Hour":5,"Minute":30})
        self.assertFalse(p["RunAtLoad"]);self.assertFalse(p["KeepAlive"])
        self.assertIn(str(self.repo.resolve()), p["ProgramArguments"])
        original=dest.read_bytes()
        self.assertNotEqual(installer.main(args),0)
        self.assertEqual(dest.read_bytes(),original)


if __name__=="__main__":unittest.main()

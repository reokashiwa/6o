"""Offline fixtures and CLI tests for dns_diff.py."""
import copy
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import dns_diff as d


SCRIPT = Path(d.__file__).resolve()


def q(name, records=(), status=None, chain=()):
    return {"status": status or ("ANSWER" if records else "NODATA"),
            "rcode": "NOERROR", "canonical_name": chain[-1]["target"] if chain else name,
            "records": list(records), "cname_chain": list(chain),
            "cname_records": list(chain), "dname_records": []}


def address(name, v6=(), relation="in_domain", status=None, a=("192.0.2.1",)):
    domain = ".".join(name.split(".")[-2:])
    return {"fqdn": name, "registered_domain": domain, "relation": relation,
            "a": q(name, a), "aaaa": q(name, v6, status),
            "ipv6_status": "unknown" if status in ("TIMEOUT", "SERVFAIL") else "present" if v6 else "absent",
            "canonical_names": [{"fqdn": name, "registered_domain": domain, "relation": relation}],
            "cname_targets": []}


def service(kind, names, domain="example.edu", preferences=None):
    rows = []
    for i, addr in enumerate(names):
        rec = {"target": addr["fqdn"], "address": addr}
        if kind == "mx":
            rec.update(preference=(preferences or [10] * len(names))[i], implicit=False)
        rows.append(rec)
    records = [r["target"] if kind == "ns" else {k: r[k] for k in ("target", "preference")} for r in rows]
    coverage = {s: sum(r["address"]["ipv6_status"] == s for r in rows)
                for s in ("present", "absent", "unknown")}
    coverage["targets"] = len(rows)
    positive = {r["address"]["relation"] for r in rows if r["address"]["ipv6_status"] == "present"}
    state = "present" if positive else "unknown" if coverage["unknown"] else "absent"
    scope = ("mixed" if len(positive) == 2 else next(iter(positive))) if positive else (
        "unknown" if state == "unknown" else "none")
    return {"domain": domain, "domain_source": "psl_from_web", "query": q(domain, records),
            "records": rows, "coverage": coverage, "mode": "explicit",
            "ipv6_status": state, "ipv6_scope": scope, "issues": []}


def entity():
    return {"name": "例示大学", "category": "private", "domain_policy": "derive_from_web",
            "web": address("www.example.edu"),
            "ns": service("ns", [address("ns.example.edu", ("2001:db8::1",)),
                                  address("ns.provider.example", ("2001:db8::2",), "out_of_domain")]),
            "mx": service("mx", [address("mx.example.edu")])}


def evs(b, a):
    return d.compare({"id1": b}, {"id1": a})


def kinds(events):
    return [e["type"] for e in events]


class DiffTests(unittest.TestCase):
    def setUp(self):
        self.b = entity()
        self.a = copy.deepcopy(self.b)

    def test_identical(self):
        self.assertEqual(evs(self.b, self.a), [])

    def test_gain_and_loss(self):
        self.a["web"] = address("www.example.edu", ("2001:db8::1",))
        self.assertIn("ipv6_gained", kinds(evs(self.b, self.a)))
        self.assertIn("ipv6_lost", kinds(evs(self.a, self.b)))

    def test_timeout_and_recovery_not_loss(self):
        self.b["web"] = address("www.example.edu", ("2001:db8::1",))
        self.a["web"] = address("www.example.edu", status="TIMEOUT")
        self.assertEqual(kinds(evs(self.b, self.a)), ["resolution_failed", "query_failed"])
        self.assertEqual(kinds(evs(self.a, self.b)), ["resolution_recovered", "query_recovered"])

    def test_partial_ns_failure_does_not_remove_rrset(self):
        self.a["ns"] = service("ns", [address("ns.example.edu", status="TIMEOUT"),
                                      address("ns.provider.example", ("2001:db8::2",), "out_of_domain")])
        self.assertEqual(kinds(evs(self.b, self.a)), ["scope_observation_changed", "query_failed"])

    def test_one_target_loses_v6_other_still_has_it(self):
        self.a["ns"] = service("ns", [address("ns.example.edu"),
                                      address("ns.provider.example", ("2001:db8::2",), "out_of_domain")])
        k = kinds(evs(self.b, self.a))
        self.assertIn("scope_changed", k)
        self.assertIn("address_changed", k)
        self.assertNotIn("ipv6_lost", k)

    def test_ns_root_query_failure(self):
        n = self.a["ns"]
        n.update(query=q(n["domain"], status="SERVFAIL"), mode="servfail", records=[],
                 coverage=None, ipv6_status="unknown", ipv6_scope="unknown")
        self.assertEqual(kinds(evs(self.b, self.a)), ["resolution_failed", "query_failed"])

    def test_mx_preference_change(self):
        self.a["mx"] = service("mx", [address("mx.example.edu")], preferences=[20])
        self.assertEqual(kinds(evs(self.b, self.a)), ["mx_changed"])

    def test_mx_null_transition(self):
        m = self.a["mx"]
        m.update(query=q(m["domain"], [{"target": ".", "preference": 0}]),
                 mode="null_mx", records=[], ipv6_status="not_applicable",
                 ipv6_scope="none", coverage=None)
        k = kinds(evs(self.b, self.a))
        self.assertEqual(k, ["ipv6_status_changed", "mx_changed", "mx_mode_changed"])

    def test_external_mx_domain_change(self):
        self.a["mx"] = service("mx", [address("mx.vendor.example", relation="out_of_domain")])
        events = evs(self.b, self.a)
        external = next(e for e in events if e["type"] == "external_domains_changed")
        self.assertEqual(external["added"], ["vendor.example"])
        self.assertNotIn("address_changed", kinds(events))

    def test_target_change(self):
        self.a["web"] = address("www.new.example", ("2001:db8::1",))
        self.assertEqual(kinds(evs(self.b, self.a)), ["service_target_changed"])

    def test_cname_chain_and_external_domain(self):
        w = self.a["web"]
        chain = [{"owner": w["fqdn"], "target": "web.cdn.example"}]
        w["a"] = q(w["fqdn"], ("192.0.2.1",), chain=chain)
        w["cname_targets"] = [{"fqdn": "web.cdn.example", "registered_domain": "cdn.example",
                               "relation": "out_of_domain"}]
        self.assertEqual(kinds(evs(self.b, self.a)), ["cname_changed", "external_domains_changed"])

    def test_rrset_order_not_change(self):
        self.b["web"]["a"]["records"] = ["192.0.2.1", "192.0.2.2"]
        self.a["web"]["a"]["records"] = ["192.0.2.2", "192.0.2.1"]
        self.a["ns"]["records"].reverse()
        self.a["ns"]["query"]["records"].reverse()
        self.assertEqual(evs(self.b, self.a), [])

    def test_address_change_is_not_ipv6_gain(self):
        self.a["web"]["a"]["records"] = ["192.0.2.5"]
        self.assertEqual(kinds(evs(self.b, self.a)), ["address_changed"])

    def test_add_remove_metadata_and_summary(self):
        self.a["name"] = "改称大学"
        b = {"id1": self.b, "id2": entity()}
        a = {"id1": self.a, "id3": entity()}
        events = d.compare(b, a)
        self.assertEqual(kinds(events), ["entity_metadata_changed", "entity_removed", "entity_added"])
        stats = d.summarize(events, b, a)
        self.assertEqual(stats["changed_entities"], 3)
        self.assertEqual(stats["added_entities"], 1)
        self.assertEqual(stats["removed_entities"], 1)

    def test_unconfigured(self):
        self.a["web"] = {"fqdn": None, "ipv6_status": "not_configured"}
        self.assertEqual(kinds(evs(self.b, self.a)), ["service_target_changed"])


def write_snapshot(root, data, date="2026-12-26"):
    p = root / d.SNAPSHOT_PATH
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"schema_version": 1, "results": data}), encoding="utf-8")
    report = {"schema_version": 1, "snapshot_sha256": hashlib.sha256(p.read_bytes()).hexdigest(),
              "snapshot_written": True, "degraded": False, "plan": {"entities": len(data)},
              "selection": {"ids": None, "categories": None, "limit": None},
              "started_at": date + "T10:00:00+09:00", "finished_at": date + "T10:15:00+09:00",
              "tag": "6o-main", "resolver": {"nameservers": ["192.0.2.53"]},
              "scanner_version": "1.0.0", "libraries": {}}
    (root / d.REPORT_PATH).write_text(json.dumps(report), encoding="utf-8")
    return report


class CliTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.b = {"id": entity()}
        self.a = copy.deepcopy(self.b)
        self.a["id"]["web"] = address("www.example.edu", ("2001:db8::1",))
        self.prev = self.root / "previous"
        self.cur = self.root / "current"
        write_snapshot(self.prev, self.b)
        write_snapshot(self.cur, self.a, "2026-12-27")
        self.result = self.root / "changes.json"
        self.args = ["--previous", str(self.prev / d.SNAPSHOT_PATH),
                     "--current", str(self.cur / d.SNAPSHOT_PATH),
                     "--previous-report", str(self.prev / d.REPORT_PATH),
                     "--current-report", str(self.cur / d.REPORT_PATH),
                     "-o", str(self.result)]

    def cli(self, *args, cwd=None):
        return subprocess.run([sys.executable, str(SCRIPT), *args], cwd=cwd or self.root,
                              capture_output=True, text=True)

    def test_file_cli_deterministic(self):
        r = self.cli(*self.args)
        self.assertEqual(r.returncode, 0, r.stderr)
        original = self.result.read_bytes()
        self.assertEqual(json.loads(original)["summary"]["by_type"]["ipv6_gained"], 1)
        self.assertEqual(self.cli(*self.args).returncode, 0)
        self.assertEqual(original, self.result.read_bytes())

    def test_dry_run(self):
        self.assertEqual(self.cli(*self.args, "--dry-run").returncode, 0)
        self.assertFalse(self.result.exists())

    def test_report_mismatch_protects_output(self):
        self.result.write_text("old output")
        (self.cur / d.SNAPSHOT_PATH).write_text("{}")
        self.assertNotEqual(self.cli(*self.args).returncode, 0)
        self.assertEqual(self.result.read_text(), "old output")

    def change_report(self, **changes):
        p = self.cur / d.REPORT_PATH
        report = json.loads(p.read_text())
        report.update(changes)
        p.write_text(json.dumps(report))

    def test_degraded_rejected(self):
        self.change_report(degraded=True, snapshot_written=False)
        r = self.cli(*self.args, "--allow-unverified")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("degraded", r.stderr)

    def test_partial_rejected(self):
        self.change_report(selection={"ids": None, "categories": None, "limit": 1})
        r = self.cli(*self.args)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("partial", r.stderr)

    def test_profile_changes(self):
        self.change_report(tag="other")
        self.assertNotEqual(self.cli(*self.args).returncode, 0)
        r = self.cli(*self.args, "--allow-profile-change")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(self.result.read_text())["warnings"], ["profile_changed:tag"])

    def test_backwards_time(self):
        self.change_report(finished_at="2026-12-25T10:15:00+09:00")
        self.assertIn("predates", self.cli(*self.args).stderr)

    def test_bare_requires_opt_in(self):
        args = self.args[:4] + self.args[-2:]
        self.assertNotEqual(self.cli(*args).returncode, 0)
        r = self.cli(*args, "--allow-unverified")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_protect_inputs(self):
        r = self.cli(*self.args, "-o", str(self.cur / d.SNAPSHOT_PATH))
        self.assertIn("overwrite", r.stderr)

    def test_cohort_guard(self):
        write_snapshot(self.cur, {"new-id": self.a["id"]}, "2026-12-27")
        self.assertIn("overlap", self.cli(*self.args).stderr)
        self.assertEqual(self.cli(*self.args, "--allow-cohort-change").returncode, 0)

    def git_case(self, fmt):
        repo = self.root / fmt
        repo.mkdir()
        env = dict(os.environ, GIT_AUTHOR_NAME="Test", GIT_AUTHOR_EMAIL="test@example.invalid",
                   GIT_COMMITTER_NAME="Test", GIT_COMMITTER_EMAIL="test@example.invalid")
        def git(*args):
            return subprocess.run(["git", *args], cwd=repo, env=env, check=True,
                                  capture_output=True, text=True).stdout.strip()
        git("init", "--object-format=" + fmt)
        write_snapshot(repo, self.b)
        git("add", "data")
        git("commit", "-m", "baseline")
        commit = git("rev-parse", "HEAD")
        write_snapshot(repo, self.a, "2026-12-27")
        r = self.cli("--previous-ref", "HEAD", cwd=repo)
        self.assertEqual(r.returncode, 0, r.stderr)
        data = json.loads((repo / d.OUTPUT_PATH).read_text())
        self.assertEqual(data["previous"]["commit"], commit)
        self.assertEqual(data["summary"]["by_type"]["ipv6_gained"], 1)

    def test_git_sha256(self):
        self.git_case("sha256")

    def test_git_sha1(self):
        self.git_case("sha1")


if __name__ == "__main__":
    unittest.main()

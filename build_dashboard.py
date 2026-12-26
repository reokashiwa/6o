#!/usr/bin/env python3
"""Build the static 6O dashboard from verified observations and Git history."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from zoneinfo import ZoneInfo

SERVICES = ("web", "ns", "mx")
STATES = ("present", "absent", "unknown", "not_applicable", "not_configured")
SCOPES = ("in_domain", "mixed", "out_of_domain", "unknown")
JST = ZoneInfo("Asia/Tokyo")
FILE_OBS = "data/observations.json"
FILE_REPORT = "data/last_scan.json"
FILE_CHANGES = "data/changes.json"


def load(raw):
    doc = json.loads(raw)
    if not isinstance(doc, dict):
        raise ValueError("expected JSON object")
    return doc


def date_time(value):
    d = datetime.fromisoformat(value)
    if d.tzinfo is None:
        raise ValueError("observation timestamp has no timezone")
    return d


def day(value):
    return date_time(value).astimezone(JST).date().isoformat()


def report_ok(r):
    if r.get("schema_version") != 1 or r.get("snapshot_written") is not True or r.get("degraded") is not False:
        raise ValueError("report is unsupported, degraded or snapshot not written")
    if not re.fullmatch(r"[0-9a-f]{64}", r.get("snapshot_sha256", "")):
        raise ValueError("invalid snapshot SHA-256")
    selection = r.get("selection")
    if not isinstance(selection, dict) or any(k not in selection or selection[k] is not None
                                               for k in ("ids", "categories", "limit")):
        raise ValueError("partial observation")
    if date_time(r["started_at"]) > date_time(r["finished_at"]):
        raise ValueError("invalid observation timestamps")
    stats = r["statistics"]
    if r["plan"]["entities"] != stats["overall"]["entities"]:
        raise ValueError("report entity count mismatch")
    if sum(v["entities"] for v in stats["by_category"].values()) != stats["overall"]["entities"]:
        raise ValueError("report category counts mismatch")
    for group in [stats["overall"], *stats["by_category"].values()]:
        for service in SERVICES:
            s = group[service]
            if any(type(s[k]) is not int or s[k] < 0 for k in STATES):
                raise ValueError("invalid statistics")
            if sum(s[k] for k in STATES) != group["entities"]:
                raise ValueError("inconsistent service counts")
            if s["determinate"] != s["present"] + s["absent"]:
                raise ValueError("inconsistent denominator")
            if service != "web" and sum(s["positive_scope"].values()) != s["present"]:
                raise ValueError("inconsistent scope counts")
    return r


def verify_snapshot(raw, report):
    if hashlib.sha256(raw).hexdigest() != report["snapshot_sha256"]:
        raise ValueError("observations.json does not match report SHA-256")
    doc = load(raw)
    if doc.get("schema_version") != 1 or not isinstance(doc.get("results"), dict):
        raise ValueError("unsupported observation schema")
    results = doc["results"]
    if len(results) != report["plan"]["entities"]:
        raise ValueError("observation entity count mismatch")
    totals = defaultdict(Counter)
    scopes = defaultdict(Counter)
    for uid, r in results.items():
        if not uid or not isinstance(r["name"], str):
            raise ValueError("invalid entity ID/name")
        cat = r["category"] or "unspecified"
        for s in SERVICES:
            state = r[s]["ipv6_status"]
            if state not in STATES:
                raise ValueError(f"{uid}: invalid status")
            for category in ("overall", cat):
                totals[category, s][state] += 1
                if s != "web" and state == "present":
                    scope = r[s]["ipv6_scope"]
                    if scope not in SCOPES:
                        raise ValueError(f"{uid}: invalid scope")
                    scopes[category, s][scope] += 1
    stats = report["statistics"]
    for category, group in [("overall", stats["overall"]), *stats["by_category"].items()]:
        for s in SERVICES:
            if any(group[s][st] != totals[category, s][st] for st in STATES):
                raise ValueError("report service counts disagree with snapshot")
            if s != "web" and Counter(group[s]["positive_scope"]) != scopes[category, s]:
                raise ValueError("report scope counts disagree with snapshot")
    return results


def verify_changes(c, r):
    if c.get("schema_version") != 1 or not isinstance(c.get("events"), list):
        raise ValueError("unsupported changes schema")
    now = c["current"]
    if (now.get("report_verified") is not True or
        now.get("snapshot_sha256") != r["snapshot_sha256"] or
        now.get("finished_at") != r["finished_at"] or
        now.get("started_at") != r["started_at"] or
        now.get("entities") != r["plan"]["entities"]):
        raise ValueError("changes.json does not match current observation; run dns_diff.py first")
    if c["summary"]["events"] != len(c["events"]):
        raise ValueError("changes event count mismatch")
    if c.get("previous", {}).get("report_verified") is not True:
        raise ValueError("previous report was not verified")
    return c


def compact_stats(r):
    groups = {"overall": r["statistics"]["overall"], **r["statistics"]["by_category"]}
    out = {}
    for name, group in groups.items():
        data = {"entities": group["entities"]}
        for service in SERVICES:
            s = group[service]
            data[service] = {k: s[k] for k in (*STATES, "determinate")}
            if service != "web":
                data[service]["positive_scope"] = {k: n for k, n in s["positive_scope"].items()}
            if service == "mx":
                data[service]["modes"] = s.get("modes", {})
        out[name] = data
    return out


def compact_address(a):
    def query(key):
        q = a.get(key)
        return {"status": q["status"], "records": q["records"],
                "canonical_name": q.get("canonical_name"),
                "chain": q.get("cname_chain", [])} if q else None
    return {"fqdn": a.get("fqdn"), "status": a["ipv6_status"],
            "relation": a.get("relation"), "registered_domain": a.get("registered_domain"),
            "a": query("a"), "aaaa": query("aaaa"),
            "external_domains": external_names(a)}


def external_names(a):
    return sorted({v.get("registered_domain") or v.get("fqdn")
                   for v in [a, *a.get("cname_targets", []), *a.get("canonical_names", [])]
                   if v.get("relation") == "out_of_domain" and (v.get("registered_domain") or v.get("fqdn"))})


def compact_entities(results):
    rows = []
    domain_counts = {s: defaultdict(lambda: [set(), set()]) for s in SERVICES}
    for uid, r in sorted(results.items()):
        web = compact_address(r["web"])
        row = {"id": uid, "name": r["name"], "category": r["category"] or "unspecified", "web": web}
        for s in ("ns", "mx"):
            v = r[s]
            hosts = []
            for rec in v["records"]:
                a = compact_address(rec["address"])
                a.update(target=rec["target"])
                if s == "mx":
                    a.update(preference=rec["preference"], implicit=rec["implicit"])
                hosts.append(a)
            row[s] = {"domain": v["domain"], "status": v["ipv6_status"],
                      "scope": v["ipv6_scope"], "mode": v["mode"],
                      "coverage": v["coverage"], "hosts": hosts,
                      "query_status": v["query"]["status"] if v["query"] else None,
                      "external_domains": sorted({d for a in hosts for d in a["external_domains"]})}
        for s in SERVICES:
            # Count unique entity IDs, not RRsets or hosts. "present" means this
            # domain appeared on a target with an AAAA advertisement, not the
            # provider's reachability nor ownership.
            for a in [web] if s == "web" else row[s]["hosts"]:
                for d in a["external_domains"]:
                    all_ids, v6_ids = domain_counts[s][d]
                    all_ids.add(uid)
                    if a["status"] == "present":
                        v6_ids.add(uid)
        rows.append(row)
    top = {}
    for s, counts in domain_counts.items():
        top[s] = sorted([{"domain": d, "entities": len(ids), "present_entities": len(v6)}
                         for d, (ids, v6) in counts.items()],
                        key=lambda v: (-v["entities"], v["domain"]))
    return rows, top


def quality(r):
    return {k: r.get(k) for k in ("duration_seconds", "unique_queries", "query_cache_hits",
                                  "query_error_rate", "query_statuses")}


def history_row(r, changes=None):
    return {"date": day(r["finished_at"]), "observed_at": r["finished_at"],
            "snapshot_sha256": r["snapshot_sha256"], "stats": compact_stats(r),
            "quality": quality(r),
            "change_summary": changes["summary"] if changes else None,
            "baseline": (changes["previous"].get("finished_at") == changes["current"].get("finished_at")
                         and changes["previous"].get("snapshot_sha256") == changes["current"].get("snapshot_sha256"))
                        if changes else None,
            "warnings": changes.get("warnings", []) if changes else []}


def profile(r):
    return {k: r.get(k) for k in ("tag", "resolver", "libraries", "scanner_version")}


def git(*args):
    p = subprocess.run(["git", *args], capture_output=True)
    if p.returncode:
        raise ValueError(p.stderr.decode(errors="replace").strip() or "git command failed")
    return p.stdout


def get_history(current_report, current_changes, limit):
    current = history_row(current_report, current_changes)
    days = {current["date"]: (current, current_changes)}
    # First-parent avoids merging duplicate runs on topic branches.
    commits = git("log", "--first-parent", f"-n{limit * 3}", "--format=%H", "--", FILE_REPORT, FILE_CHANGES).decode().splitlines()
    rejected = Counter()
    for commit in commits:
        try:
            old = report_ok(load(git("show", f"{commit}:{FILE_REPORT}")))
            if date_time(old["finished_at"]) > date_time(current_report["finished_at"]):
                rejected["newer_than_current"] += 1
                continue
            if profile(old) != profile(current_report):
                rejected["different_profile"] += 1
                continue
            d = day(old["finished_at"])
            if d in days and date_time(days[d][0]["observed_at"]) >= date_time(old["finished_at"]):
                continue
            try:
                changes = verify_changes(load(git("show", f"{commit}:{FILE_CHANGES}")), old)
            except (OSError, ValueError, KeyError, TypeError):
                changes = None
            days[d] = (history_row(old, changes), changes)
        except (OSError, ValueError, KeyError, TypeError):
            rejected["invalid_report"] += 1
    return [days[k] for k in sorted(days)[-limit:]], dict(rejected)


def atomic(path, doc):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as f:
        temp = Path(f.name)
        try:
            json.dump(doc, f, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        except BaseException:
            temp.unlink(missing_ok=True)
            raise
    try:
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def build(args):
    raw = args.observations.read_bytes()
    report = report_ok(load(args.report.read_bytes()))
    results = verify_snapshot(raw, report)
    changes = verify_changes(load(args.changes.read_bytes()), report)
    if args.no_git_history:
        history, skipped = [(history_row(report, changes), changes)], {}
    else:
        history, skipped = get_history(report, changes, args.history_days)
    current = history_row(report, changes)
    rows, domains = compact_entities(results)
    event_docs = {}
    for h, c in history[-args.event_days:]:
        if c is None:
            continue
        # Filename incorporates observation identity. A different observation on
        # the same date will not accidentally reuse a cached older event file.
        token = hashlib.sha256((h["observed_at"] + h["snapshot_sha256"] +
                                json.dumps(c, sort_keys=True, ensure_ascii=False)).encode()).hexdigest()[:16]
        name = h["date"] + "-" + token + ".json"
        h["events_file"] = "updates/" + name
        event_docs[name] = {"schema_version": 1, "observed_at": h["observed_at"],
                            "snapshot_sha256": h["snapshot_sha256"],
                            "baseline": h["baseline"], "warnings": h["warnings"],
                            "summary": c["summary"], "previous_observed_at": c["previous"].get("finished_at"),
                            "events": c["events"]}
    dashboard = {"schema_version": 1, "current": current,
                 "history": [h for h, _ in history], "history_excluded": skipped,
                 "entities": rows, "external_domains": domains,
                 "repository_url": args.repository_url}
    # This output directory is dedicated to public generated data; only files
    # matching our exact generated naming pattern are garbage-collected.
    for name, doc in event_docs.items():
        atomic(args.output / "updates" / name, doc)
    atomic(args.output / "dashboard.json", dashboard)
    for path in (args.output / "updates").glob("*.json"):
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}-[0-9a-f]{16}\.json", path.name) and path.name not in event_docs:
            path.unlink()
    print(json.dumps({"entities": len(rows), "date": current["date"],
                      "history_days": len(history), "update_files": len(event_docs),
                      "history_excluded": skipped, "dashboard_bytes": (args.output / "dashboard.json").stat().st_size},
                     ensure_ascii=False, indent=2))


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--observations", type=Path, default=Path(FILE_OBS))
    p.add_argument("--report", type=Path, default=Path(FILE_REPORT))
    p.add_argument("--changes", type=Path, default=Path(FILE_CHANGES))
    p.add_argument("--output", type=Path, default=Path("docs/data"))
    p.add_argument("--repository-url", default="https://github.com/reokashiwa/6o")
    p.add_argument("--history-days", type=int, default=365, help="maximum number of observed dates")
    p.add_argument("--event-days", type=int, default=30, help="maximum number of dates with event detail")
    p.add_argument("--no-git-history", action="store_true", help="current observation only")
    args = p.parse_args(argv)
    if not 1 <= args.event_days <= args.history_days <= 10000:
        p.error("require 1 <= event-days <= history-days <= 10000")
    try:
        protected = {p.resolve() for p in (args.observations, args.report, args.changes)}
        if any(p.is_relative_to(args.output.resolve()) for p in protected):
            raise ValueError("output directory must not contain raw input files")
        build(args)
        return 0
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

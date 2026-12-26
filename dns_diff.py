#!/usr/bin/env python3
"""6O — compare two DNS observation snapshots, without making DNS queries."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

VERSION = "1.0.0"
SERVICES = ("web", "ns", "mx")
SUCCESS = {"ANSWER", "NODATA", "NXDOMAIN"}
STATES = {"present", "absent", "unknown", "not_applicable", "not_configured"}
SNAPSHOT_PATH = "data/observations.json"
REPORT_PATH = "data/last_scan.json"
OUTPUT_PATH = "data/changes.json"


def stable(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def as_set(values):
    return [json.loads(v) for v in sorted({stable(v) for v in values})]


def difference(before, after):
    b, a = {stable(v) for v in before}, {stable(v) for v in after}
    return {"added": [json.loads(v) for v in sorted(a - b)],
            "removed": [json.loads(v) for v in sorted(b - a)]}


def read_json(raw, label):
    try:
        doc = json.loads(raw)
    except (ValueError, UnicodeError) as exc:
        raise ValueError(f"{label}: invalid JSON: {exc}") from exc
    if not isinstance(doc, dict):
        raise ValueError(f"{label}: JSON must be an object")
    return doc


def target(service, value):
    return value["fqdn" if service == "web" else "domain"]


def query_map(service, value):
    """Index queries by their actual qname and RR type, not array position."""
    queries = {}

    def put(name, rrtype, q):
        if q is None:
            return
        if not isinstance(q, dict) or not isinstance(q.get("status"), str):
            raise ValueError(f"invalid query {name} {rrtype}")
        for key in ("records", "cname_chain", "cname_records", "dname_records"):
            if not isinstance(q.get(key), list):
                raise ValueError(f"invalid {name} {rrtype} {key}")
        if not name:
            raise ValueError(f"query {rrtype} has no qname")
        key = (name, rrtype)
        if key in queries and queries[key] != q:
            raise ValueError(f"inconsistent duplicate query {name} {rrtype}")
        queries[key] = q

    def address(info):
        for rrtype in ("A", "AAAA"):
            put(info["fqdn"], rrtype, info[rrtype.lower()])

    if service == "web":
        if target(service, value) is not None:
            address(value)
    else:
        put(target(service, value), service.upper(), value["query"])
        for row in value["records"]:
            address(row["address"])
    return queries


def validate_snapshot(doc, label):
    if type(doc.get("schema_version")) is not int or doc["schema_version"] != 1:
        raise ValueError(f"{label}: unsupported observation schema")
    results = doc.get("results")
    if not isinstance(results, dict) or not results:
        raise ValueError(f"{label}: missing or empty results")
    for uid, record in results.items():
        try:
            if not uid or not isinstance(record["name"], str):
                raise ValueError("invalid identity")
            for service in SERVICES:
                value = record[service]
                if value["ipv6_status"] not in STATES:
                    raise ValueError(f"{service}: invalid IPv6 status")
                t = target(service, value)
                if t is not None and (not isinstance(t, str) or not t):
                    raise ValueError(f"{service}: invalid observation target")
                if (t is None) != (value["ipv6_status"] == "not_configured"):
                    raise ValueError(f"{service}: inconsistent target/status")
                if service != "web":
                    if not isinstance(value["records"], list):
                        raise ValueError(f"{service}: invalid records")
                    if t is not None and value["query"] is None:
                        raise ValueError(f"{service}: configured target has no query")
                    if value["ipv6_scope"] not in (
                        "in_domain", "out_of_domain", "mixed", "none", "unknown"
                    ):
                        raise ValueError(f"{service}: invalid scope")
                query_map(service, value)
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"{label}: {uid}: {exc}") from exc
    return results


def snapshot_info(raw, report_raw, label, commit=None):
    digest = hashlib.sha256(raw).hexdigest()
    results = validate_snapshot(read_json(raw, label), label)
    info = {"snapshot_sha256": digest, "entities": len(results),
            "commit": commit, "started_at": None, "finished_at": None,
            "tag": None, "report_verified": False}
    report = None
    if report_raw is not None:
        report = read_json(report_raw, label + " report")
        if report.get("schema_version") != 1 or report.get("snapshot_sha256") != digest:
            raise ValueError(f"{label}: report does not match snapshot SHA-256/schema")
        if report.get("snapshot_written") is not True or report.get("degraded") is not False:
            raise ValueError(f"{label}: report is degraded or snapshot was not written")
        selection = report.get("selection")
        if (not isinstance(selection, dict) or
                any(selection.get(k) is not None for k in ("ids", "categories", "limit"))):
            raise ValueError(f"{label}: partial or unverifiable observation selection")
        if report.get("plan", {}).get("entities") != len(results):
            raise ValueError(f"{label}: report entity count mismatch")
        for key in ("started_at", "finished_at", "tag"):
            info[key] = report.get(key)
        if not all(isinstance(info[k], str) and info[k]
                   for k in ("started_at", "finished_at")):
            raise ValueError(f"{label}: report timestamps missing")
        info["report_verified"] = True
    return results, info, report


def complete(queries):
    return bool(queries) and all(q["status"] in SUCCESS for q in queries.values())


def scope_complete(value):
    coverage = value.get("coverage")
    return isinstance(coverage, dict) and coverage.get("unknown") == 0


def external_domains(service, value):
    """All observed external registered domains, not provider/ownership claims."""
    infos = [value] if service == "web" else [r["address"] for r in value["records"]]
    names = set()
    for info in infos:
        for entry in [info, *info.get("cname_targets", []), *info.get("canonical_names", [])]:
            if entry.get("relation") == "out_of_domain":
                name = entry.get("registered_domain") or entry.get("fqdn")
                if name:
                    names.add(name)
    return sorted(names)


def compare(before, after):
    events = []

    def emit(kind, group, uid, record, service, old, new, **extra):
        events.append({"type": kind, "group": group, "entity_id": uid,
                       "name": record["name"], "category": record.get("category"),
                       "service": service, "before": old, "after": new, **extra})

    for uid in sorted(before.keys() | after.keys()):
        if uid not in before or uid not in after:
            record = after.get(uid, before.get(uid))
            side = {k: record.get(k) for k in ("name", "category", "domain_policy")}
            side["targets"] = {s: target(s, record[s]) for s in SERVICES}
            added = uid in after
            emit("entity_added" if added else "entity_removed", "inventory",
                 uid, record, None, None if added else side, side if added else None)
            continue
        b, a = before[uid], after[uid]
        for field in ("name", "category", "domain_policy"):
            if b.get(field) != a.get(field):
                emit("entity_metadata_changed", "inventory", uid, a, None,
                     b.get(field), a.get(field), field=field)
        for service in SERVICES:
            x, y = b[service], a[service]
            bt, at = target(service, x), target(service, y)

            def event(kind, group, old, new, **extra):
                emit(kind, group, uid, a, service, old, new, **extra)

            if bt != at:
                # Never infer a DNS change by comparing different qnames.
                event("service_target_changed", "inventory", bt, at,
                      before_ipv6_status=x["ipv6_status"], after_ipv6_status=y["ipv6_status"])
                continue
            if bt is None:
                continue
            source_field = "source" if service == "web" else "domain_source"
            if x.get(source_field) != y.get(source_field):
                event("target_source_changed", "inventory", x.get(source_field), y.get(source_field))
            old, new = x["ipv6_status"], y["ipv6_status"]
            if old != new:
                if new == "unknown":
                    kind, group = "resolution_failed", "observation"
                elif old == "unknown":
                    kind, group = "resolution_recovered", "observation"
                elif (old, new) == ("absent", "present"):
                    kind, group = "ipv6_gained", "ipv6"
                elif (old, new) == ("present", "absent"):
                    kind, group = "ipv6_lost", "ipv6"
                else:
                    kind, group = "ipv6_status_changed", "configuration"
                event(kind, group, old, new)
            if service != "web" and old == new == "present":
                bs, ns = x["ipv6_scope"], y["ipv6_scope"]
                if bs != ns:
                    reliable = scope_complete(x) and scope_complete(y) and "unknown" not in (bs, ns)
                    event("scope_changed" if reliable else "scope_observation_changed",
                          "configuration" if reliable else "observation", bs, ns)

            bq, aq = query_map(service, x), query_map(service, y)
            for name, rrtype in sorted(bq.keys() & aq.keys()):
                q, r = bq[(name, rrtype)], aq[(name, rrtype)]
                qs, rs = q["status"], r["status"]
                extra = {"qname": name, "rrtype": rrtype}
                if qs not in SUCCESS or rs not in SUCCESS:
                    if qs != rs:
                        kind = ("query_failed" if qs in SUCCESS else
                                "query_recovered" if rs in SUCCESS else "query_error_changed")
                        event(kind, "observation", qs, rs, **extra)
                    # A failed query's empty records do not mean removal.
                    continue
                if qs != rs:
                    event("dns_status_changed", "observation", qs, rs, **extra)
                old_rr, new_rr = as_set(q["records"]), as_set(r["records"])
                if old_rr != new_rr:
                    kind = {"NS": "ns_changed", "MX": "mx_changed",
                            "A": "address_changed", "AAAA": "address_changed"}[rrtype]
                    event(kind, "address" if rrtype in ("A", "AAAA") else "configuration",
                          old_rr, new_rr, **difference(old_rr, new_rr), **extra)
                # A chain is ordered. RRset ordering is not significant.
                old_alias = {"chain": q["cname_chain"], "records": as_set(q["cname_records"])}
                new_alias = {"chain": r["cname_chain"], "records": as_set(r["cname_records"])}
                if old_alias != new_alias:
                    event("cname_changed", "configuration", old_alias, new_alias, **extra)
                old_dn, new_dn = as_set(q["dname_records"]), as_set(r["dname_records"])
                if old_dn != new_dn:
                    event("dname_changed", "configuration", old_dn, new_dn, **extra)
                if q.get("canonical_name") != r.get("canonical_name") and old_alias == new_alias and old_dn == new_dn:
                    event("canonical_name_changed", "configuration",
                          q.get("canonical_name"), r.get("canonical_name"), **extra)
            if service == "mx" and bq.get((bt, "MX"), {}).get("status") in SUCCESS and aq.get((at, "MX"), {}).get("status") in SUCCESS:
                if x["mode"] != y["mode"]:
                    event("mx_mode_changed", "configuration", x["mode"], y["mode"])
            if complete(bq) and complete(aq):
                bd, ad = external_domains(service, x), external_domains(service, y)
                if bd != ad:
                    event("external_domains_changed", "configuration", bd, ad, **difference(bd, ad))
    return events


def summarize(events, before, after):
    def counts(field):
        return dict(sorted(Counter(e[field] or "entity" for e in events).items()))

    ids_by_type = defaultdict(set)
    for e in events:
        ids_by_type[e["type"]].add(e["entity_id"])
    return {"events": len(events), "changed_entities": len({e["entity_id"] for e in events}),
            "common_entities": len(before.keys() & after.keys()),
            "added_entities": len(after.keys() - before.keys()),
            "removed_entities": len(before.keys() - after.keys()),
            "by_type": counts("type"), "by_group": counts("group"),
            "by_service": counts("service"), "by_category": counts("category"),
            "entities_by_type": {k: len(v) for k, v in sorted(ids_by_type.items())}}


def atomic_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        try:
            json.dump(data, f, indent=2, ensure_ascii=False, sort_keys=True, allow_nan=False)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
    try:
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def git(*args):
    result = subprocess.run(["git", *args], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if result.returncode:
        raise ValueError(result.stderr.decode(errors="replace").strip() or "git command failed")
    return result.stdout


def parse_args(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    prev = p.add_mutually_exclusive_group()
    prev.add_argument("--previous", type=Path, help="previous snapshot JSON file")
    prev.add_argument("--previous-ref", help="previous Git commit/ref (default HEAD)")
    p.add_argument("--current", type=Path, default=Path(SNAPSHOT_PATH))
    p.add_argument("--previous-report", type=Path, help="override previous scan report")
    p.add_argument("--current-report", type=Path, help="current scan report")
    p.add_argument("-o", "--output", type=Path, default=Path(OUTPUT_PATH))
    p.add_argument("--dry-run", action="store_true", help="print summary, do not write changes")
    p.add_argument("--allow-unverified", action="store_true",
                   help="permit missing reports (not mismatched/degraded/partial reports)")
    p.add_argument("--allow-cohort-change", action="store_true",
                   help="allow less than 90%% previous cohort overlap")
    p.add_argument("--allow-profile-change", action="store_true",
                   help="allow differing observation site/settings, with warning")
    return p.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    try:
        current_report = args.current_report
        if current_report is None and args.current == Path(SNAPSHOT_PATH):
            current_report = Path(REPORT_PATH)
        protected = [args.current, current_report, args.previous, args.previous_report]
        if not args.dry_run and (args.output.resolve() in {p.resolve() for p in protected if p} or
                args.output.resolve() in {Path(SNAPSHOT_PATH).resolve(), Path(REPORT_PATH).resolve()}):
            raise ValueError("output would overwrite an input observation/report")
        if args.previous:
            previous_raw = args.previous.read_bytes()
            previous_report_raw = args.previous_report.read_bytes() if args.previous_report else None
            commit = None
        else:
            ref = args.previous_ref or "HEAD"
            commit = git("rev-parse", "--verify", "--end-of-options", ref + "^{commit}").decode().strip()
            previous_raw = git("show", f"{commit}:{SNAPSHOT_PATH}")
            if args.previous_report:
                previous_report_raw = args.previous_report.read_bytes()
            else:
                try:
                    previous_report_raw = git("show", f"{commit}:{REPORT_PATH}")
                except ValueError:
                    if not args.allow_unverified:
                        raise
                    previous_report_raw = None
        current_raw = args.current.read_bytes()
        current_report_raw = None
        if current_report:
            if args.current_report or current_report.exists() or not args.allow_unverified:
                current_report_raw = current_report.read_bytes()
        b, bi, br = snapshot_info(previous_raw, previous_report_raw, "previous", commit)
        a, ai, ar = snapshot_info(current_raw, current_report_raw, "current")
        warnings = []
        if not (bi["report_verified"] and ai["report_verified"]):
            if not args.allow_unverified:
                raise ValueError("both scan reports required; use --allow-unverified for bare snapshots")
            warnings.append("unverified_scan_report")
        overlap = len(b.keys() & a.keys()) / len(b)
        if overlap < 0.9:
            if not args.allow_cohort_change:
                raise ValueError("previous cohort overlap below 90%; review selection")
            warnings.append("low_cohort_overlap")
        if br and ar:
            # A change in query settings or observation point can change results.
            different = [k for k in ("tag", "resolver", "libraries", "scanner_version")
                         if br.get(k) != ar.get(k)]
            if different:
                if not args.allow_profile_change:
                    raise ValueError("observation profile differs: " + ", ".join(different))
                warnings.extend("profile_changed:" + k for k in different)
            from datetime import datetime
            if datetime.fromisoformat(ai["finished_at"]) < datetime.fromisoformat(bi["finished_at"]):
                raise ValueError("current observation predates previous observation")
        events = compare(b, a)
        summary = summarize(events, b, a)
        result = {"schema_version": 1, "diff_version": VERSION,
                  "previous": bi, "current": ai, "warnings": warnings,
                  "summary": summary, "events": events}
        print(json.dumps({"previous": bi, "current": ai, "warnings": warnings,
                          "summary": summary}, ensure_ascii=False, indent=2))
        if not args.dry_run:
            atomic_json(args.output, result)
        return 0
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

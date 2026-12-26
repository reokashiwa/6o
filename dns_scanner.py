#!/usr/bin/env python3
"""Project 6O — observe DNS advertisements, not IP/protocol reachability."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime
import hashlib
import importlib.metadata
import ipaddress
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import time
from zoneinfo import ZoneInfo

import dns.exception
import dns.message
import dns.name
import dns.rcode
import dns.rdatatype
import dns.resolver
import tldextract

SCHEMA = 1
SUCCESS = {"ANSWER", "NODATA", "NXDOMAIN"}
VERSION = "1.0.0"
JST = ZoneInfo("Asia/Tokyo")
# ICANN part of the bundled PSL; do not fetch/update it during a measurement.
EXTRACT = tldextract.TLDExtract(
    suffix_list_urls=(), cache_dir=None, include_psl_private_domains=False,
)


def now():
    return datetime.now(JST).isoformat()


def hostname(value):
    """Validate user inputs, normalize case, IDNs and a terminal DNS dot."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"expected a hostname, got {value!r}")
    value = value.strip().rstrip(".")
    try:
        ipaddress.ip_address(value)
    except ValueError:
        pass
    else:
        raise ValueError(f"expected DNS name, not IP literal: {value!r}")
    try:
        value = value.encode("idna").decode("ascii").lower()
    except UnicodeError as exc:
        raise ValueError(f"invalid DNS name: {value!r}") from exc
    labels = value.split(".")
    if len(value) > 253 or len(labels) < 2 or any(
        not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", x) for x in labels
    ):
        raise ValueError(f"expected a fully qualified hostname: {value!r}")
    return value


def dns_name(value):
    """Canonical DNS presentation string, including '.' for the root."""
    n = dns.name.from_text(value) if isinstance(value, str) else value
    return n.canonicalize().to_text(omit_final_dot=True) if n != dns.name.root else "."


def registered_domain(fqdn):
    if not fqdn or fqdn == ".":
        return None
    result = EXTRACT(fqdn)
    return result.top_domain_under_public_suffix or None


def relation(fqdn, reference):
    if not reference or not fqdn or fqdn == ".":
        return "unknown"
    fqdn, reference = fqdn.lower().rstrip("."), reference.lower().rstrip(".")
    return "in_domain" if fqdn == reference or fqdn.endswith("." + reference) else "out_of_domain"


@dataclass(frozen=True)
class Target:
    id: str
    name: str
    category: str | None
    web_fqdn: str | None
    ns_domain: str | None
    mx_domain: str | None
    domain_policy: str
    ns_source: str
    mx_source: str
    # Optional user-provided provenance for the web target.
    web_source: str | None


def optional_name(value):
    return None if value is None else hostname(value)


def load_targets(doc):
    """Accept 6O university master, general entity master, or legacy name:FQDN map."""
    if not isinstance(doc, dict):
        raise ValueError("input JSON must be an object")
    if "universities" in doc:
        if doc.get("schema_version") != 1:
            raise ValueError("unsupported university master schema")
        items = doc["universities"]
        kind = "university_master"
    elif "entities" in doc:
        items = doc["entities"]
        kind = "entity_master"
    elif all(isinstance(v, str) for v in doc.values()):
        items = doc
        kind = "legacy_mapping"
    else:
        raise ValueError("use a universities/entities master or a name:FQDN mapping")
    if not isinstance(items, dict):
        raise ValueError("entities/universities must be an object keyed by ID")
    targets = []
    skipped = []
    for uid, record in sorted(items.items()):
        if not isinstance(uid, str) or not uid.strip():
            raise ValueError("empty entity ID")
        if isinstance(record, str) and kind != "university_master":
            record = {"name": uid, "targets": {"web_fqdn": record}}
        if not isinstance(record, dict):
            raise ValueError(f"{uid}: invalid record")
        eligible = record.get("observation_eligible", True)
        if not isinstance(eligible, bool):
            raise ValueError(f"{uid}: observation_eligible must be boolean")
        if kind == "university_master" and "observation_eligible" not in record:
            raise ValueError(f"{uid}: missing observation_eligible")
        if not eligible:
            skipped.append(uid)
            continue
        t = record.get("targets")
        if not isinstance(t, dict):
            raise ValueError(f"{uid}: missing targets object")
        web = optional_name(t.get("web_fqdn"))
        ns = optional_name(t.get("ns_domain"))
        mx = optional_name(t.get("mx_domain"))
        policy = t.get("domain_policy", "derive_from_web")
        if policy not in ("derive_from_web", "manual_required"):
            raise ValueError(f"{uid}: unknown domain_policy: {policy}")
        base = registered_domain(web) if web and policy == "derive_from_web" else None
        ns_source = "explicit" if ns else "psl_from_web" if base else "not_configured"
        mx_source = "explicit" if mx else "psl_from_web" if base else "not_configured"
        ns = ns or base
        mx = mx or base
        if not (web or ns or mx):
            raise ValueError(f"{uid}: eligible but no query targets")
        name = record.get("name", uid)
        category = record.get("category")
        if not isinstance(name, str) or (category is not None and not isinstance(category, str)):
            raise ValueError(f"{uid}: invalid name/category")
        targets.append(Target(uid, name, category, web, ns, mx, policy,
                              ns_source, mx_source, t.get("web_source")))
    return targets, kind, skipped


def sorted_records(rrset, rrtype):
    if rrset is None:
        return []
    if rrtype in ("A", "AAAA"):
        values = {str(ipaddress.ip_address(r.address)) for r in rrset}
        return sorted(values, key=ipaddress.ip_address)
    if rrtype in ("NS", "CNAME"):
        return sorted({dns_name(r.target) for r in rrset})
    if rrtype == "MX":
        return [{"preference": p, "target": h}
                for p, h in sorted({(int(r.preference), dns_name(r.exchange)) for r in rrset})]
    raise ValueError(f"unsupported type {rrtype}")


def parse_aliases(response, qname):
    """Return the actual chain in this response and ALL CNAME RRsets in answer."""
    links = defaultdict(set)
    dnames = set()
    if response is not None:
        for rrset in response.answer:
            owner = dns_name(rrset.name)
            if rrset.rdtype == dns.rdatatype.CNAME:
                links[owner].update(dns_name(r.target) for r in rrset)
            elif rrset.rdtype == dns.rdatatype.DNAME:
                dnames.update((owner, dns_name(r.target)) for r in rrset)
    all_edges = [{"owner": o, "target": t} for o in sorted(links) for t in sorted(links[o])]
    chain = []
    current = qname
    seen = {current}
    problem = None
    while current in links:
        if len(links[current]) != 1:
            problem = "multiple_cname_targets"
            break
        nxt = next(iter(links[current]))
        chain.append({"owner": current, "target": nxt})
        if nxt in seen:
            problem = "cname_loop"
            break
        seen.add(nxt)
        current = nxt
    return chain, all_edges, [{"owner": o, "target": t} for o, t in sorted(dnames)], current, problem


def query_result(status, qname, rrtype, response=None, rrset=None, canonical=None, error_rcodes=()):
    chain, all_edges, dnames, terminal, problem = parse_aliases(response, qname)
    if canonical is None and response is not None:
        canonical = terminal
    result = {
        "status": status,
        "rcode": dns.rcode.to_text(response.rcode()) if response is not None else None,
        "canonical_name": canonical,
        "records": sorted_records(rrset, rrtype),
        "cname_chain": chain,
        "cname_records": all_edges,
        "dname_records": dnames,
    }
    if problem:
        result["alias_problem"] = problem
    if error_rcodes:
        result["error_rcodes"] = sorted(set(error_rcodes))
    return result


def rrset_ttls(response):
    if response is None:
        return []
    return sorted(
        [{"owner": dns_name(r.name), "type": dns.rdatatype.to_text(r.rdtype), "ttl": int(r.ttl),
          "section": section}
         for section, rrsets in (("answer", response.answer), ("authority", response.authority))
         for r in rrsets],
        key=lambda x: (x["section"], x["owner"], x["type"], x["ttl"]),
    )


class DNSObserver:
    """One recursive resolver configuration and one per-run cache."""

    def __init__(self, resolver, query_delay=0.1, tcp=False):
        self.resolver = resolver
        self.query_delay = query_delay
        self.tcp = tcp
        self.cache = {}
        self.telemetry = {}
        self.cache_hits = 0
        self.last_query_start = None

    def query(self, qname, rrtype):
        qname = dns_name(qname)
        key = (qname, rrtype)
        if key in self.cache:
            self.cache_hits += 1
            return self.cache[key]
        if self.last_query_start is not None:
            time.sleep(max(0, self.query_delay - (time.monotonic() - self.last_query_start)))
        self.last_query_start = time.monotonic()
        started = now()
        response = None
        canonical = None
        rrset = None
        status = "ERROR"
        error_rcodes = []
        error_kind = None
        error_detail = None
        server = None
        try:
            answer = self.resolver.resolve(dns.name.from_text(qname + "."), rrtype,
                                           search=False, raise_on_no_answer=False, tcp=self.tcp)
            response = answer.response
            server = str(answer.nameserver) if answer.nameserver else None
            rrset = answer.rrset
            canonical = dns_name(answer.canonical_name)
            status = "ANSWER" if rrset is not None and len(rrset) else "NODATA"
        except dns.resolver.NXDOMAIN as exc:
            status = "NXDOMAIN"
            responses = exc.responses()
            response = responses.get(dns.name.from_text(qname + "."))
            if response is None and len(responses) == 1:
                response = next(iter(responses.values()))
            error_kind = type(exc).__name__
        except dns.resolver.NoAnswer as exc:
            status = "NODATA"
            response = exc.response()
            error_kind = type(exc).__name__
        except dns.exception.Timeout as exc:
            status = "TIMEOUT"
            error_kind = type(exc).__name__
            error_detail = str(exc)
        except dns.resolver.NoNameservers as exc:
            status = "NO_NAMESERVERS"
            error_kind = type(exc).__name__
            error_detail = str(exc)
            for entry in exc.kwargs.get("errors", ()):
                if len(entry) >= 5:
                    resp = entry[4]
                    if resp is not None:
                        error_rcodes.append(dns.rcode.to_text(resp.rcode()))
                    elif isinstance(entry[3], str) and entry[3] in ("SERVFAIL", "REFUSED", "FORMERR", "NOTIMP"):
                        error_rcodes.append(entry[3])
            if error_rcodes and len(set(error_rcodes)) == 1 and error_rcodes[0] != "NOERROR":
                status = error_rcodes[0]
        except dns.exception.DNSException as exc:
            error_kind = type(exc).__name__
            error_detail = str(exc)
        result = query_result(status, qname, rrtype, response, rrset, canonical, error_rcodes)
        self.cache[key] = result
        self.telemetry[key] = {
            "qname": qname, "type": rrtype, "queried_at": started, "status": status,
            "server": server, "elapsed_ms": round((time.monotonic() - self.last_query_start) * 1000, 3),
            "ttls": rrset_ttls(response), "error_kind": error_kind, "error_detail": error_detail,
        }
        return result


def ipv6_status(query):
    if query["status"] == "ANSWER" and query["records"]:
        return "present"
    if query["status"] in ("NODATA", "NXDOMAIN"):
        return "absent"
    return "unknown"


def address_info(observer, fqdn, reference):
    a = observer.query(fqdn, "A")
    aaaa = observer.query(fqdn, "AAAA")
    targets = sorted({e["target"] for q in (a, aaaa) for e in q["cname_chain"]})
    canonicals = sorted({q["canonical_name"] for q in (a, aaaa) if q["canonical_name"]})
    return {
        "fqdn": fqdn, "registered_domain": registered_domain(fqdn),
        "relation": relation(fqdn, reference),
        "a": a, "aaaa": aaaa, "ipv6_status": ipv6_status(aaaa),
        "cname_targets": [{"fqdn": t, "registered_domain": registered_domain(t),
                           "relation": relation(t, reference)} for t in targets],
        "canonical_names": [{"fqdn": t, "registered_domain": registered_domain(t),
                             "relation": relation(t, reference)} for t in canonicals],
    }


def target_coverage(records):
    count = Counter(r["address"]["ipv6_status"] for r in records)
    total = len(records)
    present, absent, unknown = (count[x] for x in ("present", "absent", "unknown"))
    if present:
        overall = "present"
    elif unknown:
        overall = "unknown"
    else:
        overall = "absent"
    relations = {r["address"]["relation"] for r in records if r["address"]["ipv6_status"] == "present"}
    if not relations:
        scope = "unknown" if unknown else "none"
    elif relations == {"in_domain", "out_of_domain"}:
        scope = "mixed"
    elif len(relations) == 1:
        scope = next(iter(relations))
    else:
        scope = "unknown"
    return overall, scope, {"targets": total, "present": present, "absent": absent, "unknown": unknown}


def unavailable(domain, service, status, mode, source):
    return {"domain": domain, "domain_source": source, "mode": mode, "ipv6_status": status,
            "ipv6_scope": "unknown" if status in ("unknown", "not_configured") else "none",
            "records": [], "query": None, "coverage": None, "issues": []}


def check_ns(observer, domain, source):
    if not domain:
        return unavailable(None, "ns", "not_configured", "not_configured", source)
    query = observer.query(domain, "NS")
    result = unavailable(domain, "ns", "unknown", "unknown", source)
    result["query"] = query
    if query["status"] != "ANSWER":
        result["mode"] = query["status"].lower()
        if query["status"] in ("NODATA", "NXDOMAIN"):
            result.update(ipv6_status="absent", ipv6_scope="none")
        return result
    records = [{"target": fqdn, "address": address_info(observer, fqdn, domain)}
               for fqdn in query["records"] if fqdn != "."]
    overall, scope, coverage = target_coverage(records)
    issues = []
    if any(r["address"]["cname_targets"] for r in records):
        issues.append("ns_target_is_alias")
    if "." in query["records"]:
        issues.append("invalid_root_ns")
        if not records:
            overall, scope = "unknown", "unknown"
    result.update(mode="explicit", records=records, ipv6_status=overall,
                  ipv6_scope=scope, coverage=coverage, issues=issues)
    return result


def check_mx(observer, domain, source):
    if not domain:
        return unavailable(None, "mx", "not_configured", "not_configured", source)
    query = observer.query(domain, "MX")
    result = unavailable(domain, "mx", "unknown", "unknown", source)
    result["query"] = query
    if query["status"] == "NXDOMAIN":
        result.update(mode="nxdomain", ipv6_status="absent", ipv6_scope="none")
        return result
    if query["status"] == "NODATA":
        # RFC 5321 implicit MX. This is DNS advertisement, not proof of SMTP.
        records = [{"target": domain, "preference": 0, "implicit": True,
                    "address": address_info(observer, domain, domain)}]
        mode = "implicit"
        issues = []
    elif query["status"] == "ANSWER":
        if query["records"] == [{"preference": 0, "target": "."}]:
            result.update(mode="null_mx", ipv6_status="not_applicable", ipv6_scope="none")
            return result
        issues = ["invalid_null_mx"] if any(r["target"] == "." for r in query["records"]) else []
        mode = "explicit"
        records = [{"target": r["target"], "preference": r["preference"], "implicit": False,
                    "address": address_info(observer, r["target"], domain)}
                   for r in query["records"] if r["target"] != "."]
        if any(r["address"]["cname_targets"] for r in records):
            issues.append("mx_target_is_alias")
    else:
        result["mode"] = query["status"].lower()
        return result
    overall, scope, coverage = target_coverage(records)
    if "invalid_null_mx" in issues and overall != "present":
        overall, scope = "unknown", "unknown"
    result.update(mode=mode, records=records, ipv6_status=overall,
                  ipv6_scope=scope, coverage=coverage, issues=issues)
    return result


def scan_target(observer, target):
    if target.web_fqdn:
        # Same registrable domain is a naming relation, not an ownership assertion.
        reference = registered_domain(target.web_fqdn)
        web = address_info(observer, target.web_fqdn, reference)
        web["reference_domain"] = reference
        web["source"] = target.web_source
    else:
        web = {"fqdn": None, "ipv6_status": "not_configured"}
    return {"name": target.name, "category": target.category, "domain_policy": target.domain_policy,
            "web": web, "ns": check_ns(observer, target.ns_domain, target.ns_source),
            "mx": check_mx(observer, target.mx_domain, target.mx_source)}


def group_stats(results):
    values = list(results)
    stats = {"entities": len(values)}
    for service in ("web", "ns", "mx"):
        counts = Counter(r[service]["ipv6_status"] for r in values)
        stats[service] = {k: counts[k] for k in ("present", "absent", "unknown", "not_applicable", "not_configured")}
        n = counts["present"] + counts["absent"]
        stats[service]["determinate"] = n
        stats[service]["present_pct_determinate"] = round(100 * counts["present"] / n, 2) if n else None
        if service in ("ns", "mx"):
            stats[service]["positive_scope"] = dict(sorted(Counter(
                r[service]["ipv6_scope"] for r in values if r[service]["ipv6_status"] == "present"
            ).items()))
    stats["mx"]["modes"] = dict(sorted(Counter(r["mx"]["mode"] for r in values).items()))
    stats["mx"]["explicit_present"] = sum(r["mx"]["mode"] == "explicit" and r["mx"]["ipv6_status"] == "present" for r in values)
    stats["mx"]["implicit_present"] = sum(r["mx"]["mode"] == "implicit" and r["mx"]["ipv6_status"] == "present" for r in values)
    return stats


def summarize(results):
    cats = defaultdict(list)
    for value in results.values():
        cats[value["category"] or "unspecified"].append(value)
    return {"overall": group_stats(results.values()),
            "by_category": {cat: group_stats(rows) for cat, rows in sorted(cats.items())}}


def atomic_json(path, data):
    path = Path(path)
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


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("-i", "--input", required=True, type=Path)
    parser.add_argument("-o", "--output", type=Path)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--resolver", action="append", help="numeric recursive resolver IP (repeatable)")
    parser.add_argument("--timeout", type=float, default=2.0)
    parser.add_argument("--lifetime", type=float, default=4.0)
    parser.add_argument("--query-delay", type=float, default=0.1, help="minimum seconds between uncached query starts")
    parser.add_argument("--tcp", action="store_true")
    parser.add_argument("--tag", default=None, help="observation site label, recorded only in run report")
    parser.add_argument("--id", action="append", help="select permanent entity ID (repeatable)")
    parser.add_argument("--category", action="append", help="select category (repeatable)")
    parser.add_argument("--limit", type=int, help="first N selected IDs, for testing")
    parser.add_argument("--plan", action="store_true", help="list planned query targets without DNS queries")
    parser.add_argument("--dry-run", action="store_true", help="perform DNS observations without writing files")
    parser.add_argument("--max-error-rate", type=float, default=0.25,
                        help="fail closed if unique query error fraction exceeds threshold")
    parser.add_argument("--allow-degraded", action="store_true", help="publish even when error rate exceeds threshold")
    parser.add_argument("--force", action="store_true", help="allow replacing a snapshot with a different selection")
    args = parser.parse_args(argv)
    if (args.timeout <= 0 or args.lifetime < args.timeout or args.query_delay < 0 or
            not 0 <= args.max_error_rate <= 1 or (args.limit is not None and args.limit <= 0)):
        parser.error("invalid timeout/lifetime/query-delay/max-error-rate/limit")
    partial = args.id or args.category or args.limit is not None
    if partial and not (args.plan or args.dry_run) and (not args.output or not args.report):
        parser.error("partial observation requires explicit -o and --report (or --dry-run)")
    args.output = args.output or Path("data/observations.json")
    args.report = args.report or Path("data/last_scan.json")
    if len({args.input.resolve(), args.output.resolve(), args.report.resolve()}) != 3:
        parser.error("input, output and report paths must be different")
    return args


def main(argv=None):
    args = parse_args(argv)
    started = now()
    begin = time.monotonic()
    try:
        raw = args.input.read_bytes()
        targets, kind, skipped = load_targets(json.loads(raw))
        if args.id:
            missing = set(args.id) - {x.id for x in targets}
            if missing:
                raise ValueError(f"unknown or ineligible IDs: {sorted(missing)}")
            targets = [x for x in targets if x.id in args.id]
        if args.category:
            targets = [x for x in targets if x.category in args.category]
        if args.limit is not None:
            targets = targets[:args.limit]
        if not targets:
            raise ValueError("no selected observation targets")
        # Prevent accidentally overwriting a different cohort or partial snapshot.
        if args.output.exists() and not (args.plan or args.dry_run or args.force):
            previous = json.loads(args.output.read_text(encoding="utf-8"))
            if previous.get("schema_version") != SCHEMA or not isinstance(previous.get("results"), dict):
                raise ValueError("existing output is not a 6O DNS observation; use a different path")
            old_ids = set(previous["results"])
            new_ids = {x.id for x in targets}
            changed_selection = bool(args.id or args.category or args.limit is not None)
            if changed_selection and old_ids != new_ids:
                raise ValueError("partial selection differs from existing snapshot; use a different output")
            if old_ids and len(old_ids & new_ids) < 0.9 * len(old_ids):
                raise ValueError("cohort overlap below 90%; review input or explicitly --force")
        plan = {"entities": len(targets), "ineligible_input_entities": len(skipped),
                "unique_web_fqdns": len({x.web_fqdn for x in targets if x.web_fqdn}),
                "unique_ns_domains": len({x.ns_domain for x in targets if x.ns_domain}),
                "unique_mx_domains": len({x.mx_domain for x in targets if x.mx_domain}),
                "ns_not_configured": sum(x.ns_domain is None for x in targets),
                "mx_not_configured": sum(x.mx_domain is None for x in targets)}
        print(json.dumps({"plan": plan}, ensure_ascii=False, indent=2), flush=True)
        if args.plan:
            for t in targets:
                print(t.id, t.name, t.web_fqdn, t.ns_domain, t.mx_domain, sep="\t")
            return 0
        resolver = dns.resolver.Resolver(configure=not args.resolver)
        if args.resolver:
            resolver.nameservers = [str(ipaddress.ip_address(x)) for x in args.resolver]
        resolver.timeout = args.timeout
        resolver.lifetime = args.lifetime
        resolver.cache = None
        observer = DNSObserver(resolver, args.query_delay, args.tcp)
        results = {}
        for index, t in enumerate(targets, 1):
            value = scan_target(observer, t)
            results[t.id] = value
            print(f"[{index}/{len(targets)}]\t{t.id}\t{t.name}\t"
                  f"{value['web']['ipv6_status']}\t{value['ns']['ipv6_status']}\t"
                  f"{value['mx']['ipv6_status']}\t{t.web_fqdn or '-'}", flush=True)
        stats = summarize(results)
        counters = Counter(q["status"] for q in observer.cache.values())
        queries = len(observer.cache)
        errors = sum(v for k, v in counters.items() if k not in SUCCESS)
        fraction = errors / queries if queries else 1.0
        degraded = fraction > args.max_error_rate
        publish = not args.dry_run and (not degraded or args.allow_degraded)
        snapshot = {"schema_version": SCHEMA, "results": results}
        snapshot_bytes = (json.dumps(snapshot, ensure_ascii=False, indent=2, sort_keys=True,
                                     allow_nan=False) + "\n").encode("utf-8")
        report = {
            "schema_version": SCHEMA, "snapshot_sha256": hashlib.sha256(snapshot_bytes).hexdigest(), "scanner_version": VERSION, "started_at": started, "finished_at": now(),
            "duration_seconds": round(time.monotonic() - begin, 3), "tag": args.tag,
            "input": {"filename": str(args.input), "kind": kind, "sha256": hashlib.sha256(raw).hexdigest()},
            "resolver": {"nameservers": [str(x) for x in resolver.nameservers],
                         "timeout": args.timeout, "lifetime": args.lifetime, "tcp": args.tcp,
                         "query_delay": args.query_delay},
            "libraries": {"dnspython": importlib.metadata.version("dnspython"),
                          "tldextract": importlib.metadata.version("tldextract"),
                          "psl_policy": "bundled snapshot, ICANN suffixes only; no network update"},
            "plan": plan, "selection": {"ids": args.id, "categories": args.category, "limit": args.limit},
            "unique_queries": queries, "query_cache_hits": observer.cache_hits,
            "query_statuses": dict(sorted(counters.items())), "query_error_rate": fraction,
            "max_error_rate": args.max_error_rate, "degraded": degraded, "snapshot_written": publish,
            "statistics": stats, "query_telemetry": [v for _, v in sorted(observer.telemetry.items())],
        }
        print(json.dumps({"statistics": stats, "unique_queries": queries, "query_cache_hits": observer.cache_hits,
                          "query_statuses": counters, "degraded": degraded}, ensure_ascii=False, indent=2))
        if not args.dry_run:
            # Each file is replaced atomically. For degraded runs keep the previous snapshot.
            if publish:
                atomic_json(args.output, snapshot)
            atomic_json(args.report, report)
        if degraded and not args.allow_degraded:
            print("ERROR: DNS error rate above guard; snapshot not written", file=sys.stderr)
            return 2
        return 0
    except BrokenPipeError:
        return 1
    except (OSError, ValueError, TypeError, KeyError, dns.exception.DNSException) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Interrupted; incomplete observation not written", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())

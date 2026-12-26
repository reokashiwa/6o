#!/usr/bin/env python3
"""Build a versioned university directory from MEXT links and school codes."""
from __future__ import annotations

import argparse
import copy
import csv
import hashlib
import io
import json
import os
import re
import sys
import tempfile
import time
import unicodedata
from collections import Counter, defaultdict
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from zoneinfo import ZoneInfo

ROOT = "https://www.mext.go.jp/b_menu/link/1294885.htm"
CODES = "https://www.mext.go.jp/b_menu/toukei/mext_01087.html"
DEFAULT_PAGE = "https://www.mext.go.jp/b_menu/link/daigaku1.htm"
CATEGORIES = {"国立大学法人": "national", "公立大学": "public", "私立大学": "private"}
CAT_CODES = {"1": "national", "2": "public", "3": "private"}
REGIONS = ("北海道・東北地区", "茨城県・栃木県・群馬県", "埼玉県・千葉県・神奈川県",
           "東京都", "甲信越地区", "東海・北陸地区", "近畿地区", "中国・四国地区", "九州・沖縄地区")
BASE_FILES = {"national": "national_university.json", "public": "public_university.json",
              "private": "private_university.json"}
SCHEMA = 1


def norm(s):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", s))


def clean_name(s):
    # Remove the MEXT annotation only, including a broken/unclosed annotation.
    return re.split(r"[（(]\s*※", s, maxsplit=1)[0].strip(" \u3000\t\r\n")


def host(url):
    try:
        u = urlsplit(url)
        if u.scheme not in ("http", "https") or not u.hostname or u.username or u.password:
            return None
        h = u.hostname.encode("idna").decode("ascii").lower().rstrip(".")
        if "." not in h or not re.fullmatch(r"[a-z0-9.-]+", h):
            return None
        return h
    except (ValueError, UnicodeError):
        return None


def mext_url(url):
    return host(url) == "www.mext.go.jp" and urlsplit(url).scheme == "https"


def decode_html(b):
    for enc in ("utf-8-sig", "cp932"):
        try:
            return b.decode(enc)
        except UnicodeDecodeError:
            pass
    raise ValueError("cannot decode HTML")


class Page(HTMLParser):
    """Collect anchor text and region headings inside #contents only."""
    def __init__(self, html, url):
        super().__init__(convert_charrefs=True)
        self.url = url
        self.depth = 0
        self.found = False
        self.anchor = None
        self.heading = None
        self.title = None
        self.region = None
        self.links = []
        self.feed(html)
        if not self.found:
            raise ValueError(f"#contents missing: {url}")

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "div":
            if self.depth:
                self.depth += 1
            elif a.get("id") == "contents":
                self.depth = 1
                self.found = True
        if not self.depth:
            return
        if tag == "a":
            self.anchor = [a.get("href"), a.get("name"), []]
        elif tag in ("h1", "h2"):
            self.heading = [tag, []]

    def handle_data(self, data):
        if self.depth:
            if self.anchor:
                self.anchor[2].append(data)
            if self.heading:
                self.heading[1].append(data)

    def handle_endtag(self, tag):
        if not self.depth:
            return
        if tag == "a" and self.anchor:
            href, name, fragments = self.anchor
            label = "".join(fragments).strip()
            if name and "地区" in label:
                self.region = label.strip("＜＞<> ")
            if href is not None:
                url = urljoin(self.url, href)
                self.links.append((label, url, self.region))
            self.anchor = None
        elif self.heading and tag == self.heading[0]:
            label = "".join(self.heading[1]).strip()
            if tag == "h1":
                self.title = label
            elif "地区" in label:
                self.region = label
            self.heading = None
        if tag == "div":
            self.depth -= 1


class MextRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not mext_url(newurl):
            raise ValueError("redirect outside MEXT")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class Fetcher:
    def __init__(self, delay=0.5, timeout=30):
        self.delay, self.timeout = delay, timeout
        self.metadata = {}
        self.cache = {}
        self.opener = build_opener(MextRedirectHandler())

    def fetch(self, url):
        if url in self.cache:
            return self.cache[url]
        if not mext_url(url):
            raise ValueError(f"not an HTTPS MEXT URL: {url}")
        for attempt in range(3):
            try:
                # Only fetch MEXT, not university links.
                req = Request(url, headers={"User-Agent": "jpnu-ipv6-observatory/1.0 (university DNS research)"})
                with self.opener.open(req, timeout=self.timeout) as res:
                    if not mext_url(res.geturl()):
                        raise ValueError("redirect outside MEXT")
                    b = res.read(15_000_001)
                    if not b or len(b) > 15_000_000:
                        raise ValueError("empty or oversized response")
                    self.metadata[url] = {"sha256": hashlib.sha256(b).hexdigest(),
                                          "last_modified": res.headers.get("Last-Modified"),
                                          "etag": res.headers.get("ETag"), "bytes": len(b)}
                self.cache[url] = b
                time.sleep(self.delay)
                return b
            except (OSError, ValueError) as e:
                if attempt == 2:
                    raise RuntimeError(f"fetch failed: {url}: {e}") from e
                time.sleep(2 ** attempt)

    def page(self, url):
        return Page(decode_html(self.fetch(url)), url)


def single_link(page, label):
    urls = sorted({u for t, u, _ in page.links if norm(t) == norm(label) and mext_url(u)})
    if len(urls) != 1:
        raise ValueError(f"expected one link for {label}: {urls}")
    return urls[0]


def listing(label, url, category, region, source, *, historical_host=None):
    original_host = historical_host if historical_host is not None else host(url or "")
    resolved_url = url
    flags = []
    if original_host and original_host.endswith(".safelinks.protection.outlook.com"):
        # Safe Links parameters can include recipient/tracking metadata.
        # Preserve only the original wrapper and destination URL parameter.
        q = parse_qs(urlsplit(url or "").query)
        dests = q.get("url", [])
        dest = dests[0] if len(dests) == 1 else None
        if dest and host(dest):
            parts = urlsplit(url)
            url = urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode({"url": dest}), ""))
            resolved_url = dest
            flags.append("safelinks_unwrapped")
        else:
            resolved_url = None
            flags.append("safelinks_target_unknown")
    web = host(resolved_url or "") if historical_host is None or resolved_url else (
        None if "safelinks_target_unknown" in flags else historical_host)
    return {"listed_name": label, "name": clean_name(label), "category": category,
            "region": region, "source_url": source, "listed_url": url,
            "listed_fqdn": original_host, "web_fqdn": web, "flags": flags}


def parse_universities(page, category, region=None):
    result = []
    for label, url, cur_region in page.links:
        name = clean_name(label)
        if not ("大学" in name or "大學" in name):
            continue
        if "ウェブサイト" in name or not host(url) or host(url) == "www.mext.go.jp":
            continue
        result.append(listing(label, url, category, region or cur_region, page.url))
    return result


def crawl(fetcher, root_url):
    root = fetcher.page(root_url)
    pages = {}
    rows = []
    for label, cat in CATEGORIES.items():
        url = single_link(root, label)
        page = fetcher.page(url)
        if cat == "private":
            if norm(page.title or "") != norm("私立大学"):
                raise ValueError("unexpected private index title")
            for reg in REGIONS:
                reg_url = single_link(page, reg)
                reg_page = fetcher.page(reg_url)
                if norm(reg_page.title or "") != norm(f"私立大学（{reg}）"):
                    raise ValueError(f"unexpected regional page title: {reg_url}")
                records = parse_universities(reg_page, cat, reg)
                if not records:
                    raise ValueError(f"empty region: {reg}")
                pages[f"private/{reg}"] = len(records)
                rows.extend(records)
        else:
            expected = "国立大学" if cat == "national" else "公立大学"
            if norm(page.title or "") != norm(expected):
                raise ValueError(f"unexpected title: {url}")
            records = parse_universities(page, cat)
            pages[cat] = len(records)
            rows.extend(records)
    # Broadcast University has its own separate link on the root page.
    broadcast = [(t, u) for t, u, _ in root.links if norm(t) == "放送大学" and host(u) and host(u) != "www.mext.go.jp"]
    if len(broadcast) != 1:
        raise ValueError("expected one separate 放送大学 link")
    rows.append(listing(*broadcast[0], "other", None, root_url))
    pages["other/放送大学"] = 1
    return rows, pages


def discover_codes_url(fetcher, page_url):
    # Current published table: first CSV east, second university/JC/KOSEN, third west.
    # Validate the selected file's content below, so a changed layout fails closed.
    page = fetcher.page(page_url)
    csv_links = [u for t, u, _ in page.links if mext_url(u) and urlsplit(u).path.lower().endswith(".csv")]
    if len(csv_links) < 3:
        raise ValueError("school code CSV links missing")
    return csv_links[1]


def parse_codes(data):
    for enc in ("utf-8-sig", "cp932"):
        try:
            txt = data.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise ValueError("unknown school code CSV encoding")
    rr = list(csv.reader(io.StringIO(txt, newline="")))
    header_i = next((i for i, r in enumerate(rr[:10]) if "学校コード" in r and "学校名" in r), None)
    if header_i is None:
        raise ValueError("school code CSV header missing")
    cols = {norm(k): i for i, k in enumerate(rr[header_i])}
    required = ("学校コード", "学校種", "都道府県番号", "設置区分", "本分校", "学校名",
                "属性情報設定年月日", "属性情報廃止年月日", "移行後の学校コード")
    if not set(required) <= cols.keys():
        raise ValueError(f"school code CSV missing columns: {set(required) - cols.keys()}")
    output = {}
    for row in rr[header_i + 1:]:
        if not row or not any(row):
            continue
        if len(row) < len(cols):
            raise ValueError("truncated school code CSV row")
        def value(k):
            return row[cols[k]].strip()
        if not value("学校種").startswith("F1("):
            continue
        code = value("学校コード")
        if not re.fullmatch(r"F1\d{11}", code) or code in output:
            raise ValueError(f"invalid or duplicate university code: {code}")
        cat = CAT_CODES.get(value("設置区分")[:1])
        if not cat:
            raise ValueError(f"unexpected school category: {code}")
        output[code] = {"code": code, "name": value("学校名"), "category": cat,
                        "prefecture": value("都道府県番号"), "branch_status": value("本分校"),
                        "set_date": value("属性情報設定年月日"),
                        "closed_date": value("属性情報廃止年月日") or None,
                        "successor_code": value("移行後の学校コード") or None}
    if len(output) < 700:
        raise ValueError(f"school code CSV has too few university rows: {len(output)}")
    return output


def active_code(r):
    return r["branch_status"].startswith("1(") and r["closed_date"] is None


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def historical_rows(directory):
    rows = []
    for cat, filename in BASE_FILES.items():
        data = read_json(Path(directory) / filename)
        for name, fqdn in data.items():
            if not isinstance(fqdn, str) or not host("https://" + fqdn):
                raise ValueError(f"invalid legacy FQDN: {name}: {fqdn}")
            rows.append(listing(name, None, cat, None, None, historical_host=fqdn))
    return rows


def validate_counts(counts, previous, max_drop):
    for cat, minimum in (("national", 70), ("public", 70)):
        if counts.get(cat, 0) < minimum:
            raise ValueError(f"too few {cat} links: {counts.get(cat)}")
    if sum(v for k, v in counts.items() if k.startswith("private/")) < 500:
        raise ValueError("too few private university links")
    if previous:
        for k, v in previous.items():
            if k not in counts or counts[k] < v * (1 - max_drop):
                raise ValueError(f"page count dropped: {k}: {v} -> {counts.get(k, 0)}")


def corrected_school_name(school, corrections):
    if not school:
        return None
    correction = corrections.get(school["code"])
    if correction and school["name"] == correction["from"]:
        return correction["to"]
    return school["name"]


def group_records(rows, codes, aliases, include_code_only=True, name_corrections=None):
    """Match exact normalized names; never use a shared FQDN as an identity key."""
    aliases = {norm(k): norm(v) for k, v in aliases.items()}
    by_name = defaultdict(list)
    by_old_name = defaultdict(list)
    for c, r in codes.items():
        index = by_name if active_code(r) else by_old_name
        for name in {norm(r["name"]), norm(corrected_school_name(r, name_corrections or {}))}:
            index[name].append(c)
    groups = {}
    for row in rows:
        key = aliases.get(norm(row["name"]), norm(row["name"]))
        candidates = by_name.get(key, [])
        # An exact retired-name match is kept as historical, not merged into a successor.
        if not candidates:
            candidates = by_old_name.get(key, [])
        if len(candidates) > 1:
            narrowed = [c for c in candidates if codes[c]["category"] == row["category"]]
            if len(narrowed) == 1:
                candidates = narrowed
        code = candidates[0] if len(candidates) == 1 else None
        group_key = ("code", code) if code else ("name", key)
        g = groups.setdefault(group_key, {"school": codes.get(code), "listings": [], "issues": []})
        if len(candidates) > 1:
            g["issues"].append("ambiguous_school_code")
        g["listings"].append(row)
    if include_code_only:
        for c, r in codes.items():
            if active_code(r):
                groups.setdefault(("code", c), {"school": r, "listings": [], "issues": []})
    return groups


def make_record(group, old, date, override, display_name=None, history=None, supplemental=None):
    school = group["school"]
    listings = sorted(group["listings"], key=lambda r: (r["category"], r["listed_name"], r["listed_url"] or "", r["listed_fqdn"] or ""))
    cats = sorted({r["category"] for r in listings})
    issues = set(group["issues"])
    if school:
        category = school["category"]
        name = display_name or school["name"]
        code = school["code"]
        if any(c not in (category, "other") for c in cats):
            issues.add("listed_category_differs_from_school_code")
        if not active_code(school):
            issues.add("school_code_not_active")
    else:
        category = cats[0] if len(cats) == 1 else None
        name = listings[0]["name"]
        code = None
        issues.add("school_code_unmatched")
    if len(cats) > 1:
        issues.add("multiple_listing_categories")
    hosts = sorted({r["web_fqdn"] for r in listings if r["web_fqdn"]})
    web = hosts[0] if len(hosts) == 1 else None
    web_source = "mext_link" if web else None
    if supplemental:
        if not school or supplemental["expected_school_code"] != school["code"]:
            raise ValueError("supplemental website school code mismatch")
        supplemental_host = host(supplemental["url"])
        if not supplemental_host or not supplemental.get("evidence_urls") or not supplemental.get("confirmed_on"):
            raise ValueError("invalid or unverified supplemental website entry")
        if web is None:
            web = supplemental_host
            web_source = "official_website_supplement"
            issues.add("supplemental_website_used")
        elif web != supplemental_host:
            issues.add("supplemental_website_differs_from_mext")
    if len(hosts) > 1:
        issues.add("multiple_web_fqdns")
    if not listings:
        issues.add("no_mext_link")
    if web and web.endswith(".lg.jp"):
        issues.add("shared_government_domain")
    if any("safelinks_target_unknown" in r["flags"] for r in listings):
        issues.add("safelinks_target_unknown")
    if code is None and old and old.get("school_code"):
        # Keep last verified code if a link becomes unmatchable; do not pretend it was verified by this run.
        code = old["school_code"]
        issues.add("retained_previous_school_code")
    changes = list(dict.fromkeys((old or {}).get("school_code_history", []) + ([code] if code else [])))
    targets = {"web_fqdn": web, "web_source": web_source, "ns_domain": None, "mx_domain": None,
               "domain_policy": "derive_from_web" if web and not web.endswith(".lg.jp") else "manual_required"}
    if override:
        allowed = {"web_fqdn", "ns_domain", "mx_domain", "domain_policy"}
        if set(override) - allowed:
            raise ValueError(f"unknown target override keys: {set(override) - allowed}")
        targets.update(override)
        if "web_fqdn" in override:
            targets["web_source"] = "manual_target_override" if targets["web_fqdn"] else None
        for k in ("web_fqdn", "ns_domain", "mx_domain"):
            if targets[k] is not None and host("https://" + targets[k]) != targets[k]:
                raise ValueError(f"invalid target override {k}: {targets[k]}")
    history = history if history is not None else (old or {}).get("institution_history", {})
    if history.get("status") == "merged":
        issues.add("confirmed_merged_institution")
    elif history.get("status") == "predecessor_operated_jointly":
        issues.add("predecessor_operated_jointly")
    if supplemental and supplemental.get("shared_parent_domain"):
        issues.add("shared_parent_domain")
        if not override or "domain_policy" not in override:
            targets["domain_policy"] = "manual_required"
    if display_name and school and display_name != school["name"]:
        issues.add("school_code_name_corrected")
    return {"name": name, "category": category, "school_code": code,
            "school_code_history": changes, "school_code_record": school,
            "institution_history": history,
            "supplemental_website": supplemental,
            "observation_eligible": bool((listings or supplemental) and targets["web_fqdn"]
                                         and history.get("status") not in ("merged", "predecessor_operated_jointly")
                                         and (school is None or active_code(school))),
            "listed": bool(listings), "first_seen": (old or {}).get("first_seen", date),
            "unlisted_since": None if listings else ((old or {}).get("unlisted_since") or date),
            "mext": {"listings": listings}, "targets": targets, "issues": sorted(issues)}


def reconcile(previous, groups, codes, date, overrides, reserved_ids=()):
    output = copy.deepcopy(previous)
    old_names = defaultdict(set)
    old_codes = defaultdict(set)
    for uid, old in previous.items():
        old_names[norm(old["name"])].add(uid)
        for row in old.get("mext", {}).get("listings", []):
            old_names[norm(row["name"])].add(uid)
        for c in old.get("school_code_history", []):
            old_codes[c].add(uid)
        if old.get("school_code"):
            old_codes[old["school_code"]].add(uid)
    aliases = {norm(k): norm(v) for k, v in overrides.get("name_aliases", {}).items()}
    for alias, name in aliases.items():
        old_names[name].update(old_names.get(alias, set()))
    explicit_ids = overrides.get("identity_by_school_code", {})
    target_overrides = overrides.get("targets", {})
    used = set()
    next_id = max((int(x.removeprefix("jpnu-")) for x in set(previous) | set(reserved_ids)), default=0) + 1
    # Prioritize school codes and explicit identity mappings before name-only links.
    for key, group in sorted(groups.items(), key=lambda g: (g[0][0] != "code", g[0][1])):
        school = group["school"]
        code = school["code"] if school else None
        names = [norm(school["name"])] if school else []
        names += [norm(r["name"]) for r in group["listings"]]
        names += [aliases.get(n, n) for n in names]
        code_matches = old_codes.get(code, set())
        if code and code in explicit_ids:
            uid = explicit_ids[code]
            if uid not in previous:
                raise ValueError(f"identity override refers to unknown ID {uid}")
            candidates = {uid}
        elif code_matches:
            candidates = code_matches
        else:
            candidates = set().union(*(old_names.get(n, set()) for n in names))
            if code:
                # MEXT supplies explicit successor_code for some code changes.
                predecessors = {c for c, r in codes.items() if r["successor_code"] == code
                                and norm(r["name"]) == norm(school["name"])}
                migrated = set().union(*(old_codes.get(c, set()) for c in predecessors)) if predecessors else set()
                candidates |= migrated
                for uid in candidates:
                    prev_code = previous[uid].get("school_code")
                    if prev_code and prev_code != code and prev_code not in predecessors:
                        raise ValueError(f"school code conflict: {uid}: {prev_code} -> {code}; review identity_by_school_code")
        if len(candidates) > 1:
            raise ValueError(f"ambiguous permanent identity {key}: {sorted(candidates)}")
        uid = next(iter(candidates), None)
        if uid in used:
            raise ValueError(f"two groups map to {uid}; review identities before update")
        if uid is None:
            uid = f"jpnu-{next_id:06d}"
            next_id += 1
        used.add(uid)
        history = overrides.get("institution_history", {}).get(uid)
        if history:
            if history.get("expected_school_code") is not None and code != history["expected_school_code"]:
                raise ValueError(f"institution history code mismatch: {uid}")
            if history.get("expected_name") and norm(history["expected_name"]) not in names:
                raise ValueError(f"institution history name mismatch: {uid}")
        output[uid] = make_record(group, previous.get(uid), date, target_overrides.get(uid),
                                  corrected_school_name(school, overrides.get("school_name_corrections", {})),
                                  history, overrides.get("supplemental_websites", {}).get(uid))
    for uid, old in previous.items():
        if uid in used:
            continue
        rec = output[uid]
        if rec["listed"]:
            rec["unlisted_since"] = date
        rec["listed"] = False
        rec["observation_eligible"] = False
        rec["mext"]["listings"] = []
        rec["targets"] = {"web_fqdn": None, "web_source": None, "ns_domain": None, "mx_domain": None,
                          "domain_policy": "manual_required"}
        rec["issues"] = sorted(set(rec["issues"]) | {"no_mext_link", "not_in_current_inputs"})
        if rec.get("school_code") in codes:
            rec["school_code_record"] = codes[rec["school_code"]]
    return output


def apply_id_merges(previous, redirects, overrides, date):
    """Apply only explicit, verified duplicate-ID merges; never infer from hostname."""
    result = copy.deepcopy(previous)
    redirects = copy.deepcopy(redirects)
    for src, instruction in sorted(overrides.get("id_merges", {}).items()):
        dest = instruction["target_id"]
        code = instruction["school_code"]
        if src == dest or dest in redirects:
            raise ValueError(f"invalid merge target: {src} -> {dest}")
        if src in redirects:
            if redirects[src]["target_id"] != dest or redirects[src]["school_code"] != code or src in result:
                raise ValueError(f"merge conflicts with existing redirect: {src}")
            continue
        if src not in result or dest not in result:
            raise ValueError(f"unknown merge IDs: {src}, {dest}")
        a, b = result[src], result[dest]
        if (a["school_code"] != code or a["listed"] or not b["listed"] or
                b.get("school_code") not in (None, code) or
                norm(a["name"]) != norm(instruction["source_name"]) or
                norm(b["name"]) != norm(instruction["target_name"])):
            raise ValueError(f"merge verification failed: {src} -> {dest}")
        if src in overrides.get("targets", {}):
            raise ValueError(f"move target override from duplicate ID {src} before merge")
        if any(x.get("target_id") == src for x in redirects.values()):
            raise ValueError(f"merge would create chained ID redirects: {src}")
        b["school_code"] = code
        b["school_code_record"] = a["school_code_record"]
        b["school_code_history"] = list(dict.fromkeys(b.get("school_code_history", []) + a.get("school_code_history", []) + [code]))
        b["first_seen"] = min(a["first_seen"], b["first_seen"])
        redirects[src] = {"target_id": dest, "school_code": code, "reason": instruction["reason"],
                          "recorded_on": date, "source_name": a["name"]}
        del result[src]
    return result, redirects


def diff(old, new, redirects=None):
    out = []
    for uid, after in sorted(new.items()):
        before = old.get(uid)
        if before is None:
            out.append({"id": uid, "name": after["name"], "event": "added", "listed": after["listed"]})
            continue
        if before == after:
            continue
        fields = sorted(k for k in before.keys() | after.keys() if before.get(k) != after.get(k))
        event = ("unlisted" if before["listed"] and not after["listed"] else
                 "relisted" if not before["listed"] and after["listed"] else "changed")
        out.append({"id": uid, "name": after["name"], "event": event, "fields": fields})
    for uid in sorted(old.keys() - new.keys()):
        redirect = (redirects or {}).get(uid)
        if not redirect:
            raise ValueError(f"record disappeared without an ID redirect: {uid}")
        out.append({"id": uid, "name": old[uid]["name"], "event": "id_merged", "target_id": redirect["target_id"]})
    return out


def atomic_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        try:
            json.dump(data, f, indent=2, ensure_ascii=False, sort_keys=True)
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


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--all", action="store_true", help="crawl all MEXT university links (default)")
    mode.add_argument("-s", "--scrape", nargs="?", const=DEFAULT_PAGE, help="legacy single-page name -> FQDN export")
    p.add_argument("-o", "--output", type=Path)
    p.add_argument("--append", action="store_true", help="merge legacy single-page export only")
    p.add_argument("--root-url", default=ROOT)
    p.add_argument("--school-codes", type=Path, help="local CSV instead of automatic MEXT download")
    p.add_argument("--school-codes-url", help="explicit MEXT CSV instead of auto-discovery")
    p.add_argument("--school-codes-origin", help="original source URL for a local CSV")
    p.add_argument("--overrides", type=Path, default=Path("data/overrides.json"))
    p.add_argument("--baseline-dir", type=Path, help="import legacy JSON once, before the first crawl")
    p.add_argument("--baseline-date", help="historical observation date YYYY-MM-DD")
    p.add_argument("--baseline-only", action="store_true", help="import historical JSON but do not crawl live link pages")
    p.add_argument("--report", type=Path, default=Path("data/last_scrape.json"))
    p.add_argument("--dry-run", action="store_true", help="validate and report without writing files")
    p.add_argument("--apply-id-merges", action="store_true", help="apply explicitly confirmed duplicate-ID merges from overrides")
    p.add_argument("--reconcile-existing", action="store_true", help="reconcile saved MEXT listings against school codes, without live link crawl")
    p.add_argument("--max-drop", type=float, default=0.10, help="maximum allowed per-page decrease fraction")
    p.add_argument("--delay", type=float, default=0.5)
    args = p.parse_args(argv)
    args.output = args.output or Path("univ_list.json" if args.scrape else "data/universities.json")
    if args.append and not args.scrape:
        p.error("--append is for legacy -s mode only")
    if not 0 <= args.max_drop < 1 or args.delay < 0:
        p.error("invalid --max-drop or --delay")
    if args.baseline_dir and not args.baseline_date:
        p.error("--baseline-date is required with --baseline-dir")
    if args.baseline_only and not args.baseline_dir:
        p.error("--baseline-only requires --baseline-dir")
    if args.reconcile_existing and (args.scrape or args.baseline_dir or not args.output.exists()):
        p.error("--reconcile-existing requires an existing master, not -s or baseline import")
    if args.apply_id_merges and (args.scrape or args.baseline_dir or not args.output.exists()):
        p.error("--apply-id-merges requires an existing master")
    if args.school_codes and args.school_codes_url:
        p.error("choose a local CSV or a URL, not both")
    if args.output.resolve() == args.report.resolve() or args.output.resolve() == args.overrides.resolve():
        p.error("output, report and overrides must be distinct")
    now = datetime.now(ZoneInfo("Asia/Tokyo"))
    date = now.date().isoformat()
    fetcher = Fetcher(delay=args.delay)
    try:
        if args.scrape:
            page = fetcher.page(args.scrape)
            rows = parse_universities(page, "other")
            if not rows:
                raise ValueError("empty legacy page")
            result = {}
            for r in rows:
                if not r["web_fqdn"]:
                    continue
                if r["name"] in result and result[r["name"]] != r["web_fqdn"]:
                    raise ValueError(f"conflicting legacy name {r['name']}")
                result[r["name"]] = r["web_fqdn"]
            if args.output.exists():
                existing = read_json(args.output)
                if not isinstance(existing, dict) or not all(isinstance(v, str) for v in existing.values()):
                    raise ValueError("refusing to overwrite a non-legacy output")
                if args.append:
                    result = existing | result
            if not args.dry_run:
                atomic_json(args.output, result)
            print(f"legacy snapshot: {len(result)} entries")
            return 0
        old_master = read_json(args.output) if args.output.exists() else {"schema_version": SCHEMA, "universities": {}}
        if old_master.get("schema_version") != SCHEMA or not isinstance(old_master.get("universities"), dict):
            raise ValueError("output is not a supported university master; use a new output path")
        previous = old_master["universities"]
        original_previous = copy.deepcopy(previous)
        redirects = old_master.get("id_redirects", {})
        if args.baseline_dir and args.output.exists():
            raise ValueError("baseline import requires a new output path")
        overrides = read_json(args.overrides) if args.overrides.exists() else {}
        if not previous and any(overrides.get(k) for k in ("id_merges", "institution_history", "identity_by_school_code", "targets", "supplemental_websites")):
            raise ValueError("ID-specific overrides require the existing ID master; use an empty override file for a new ID space")
        csv_url = args.school_codes_url
        if args.school_codes:
            data = args.school_codes.read_bytes()
            csv_source = args.school_codes_origin or str(args.school_codes)
        else:
            csv_url = csv_url or discover_codes_url(fetcher, CODES)
            data = fetcher.fetch(csv_url)
            csv_source = csv_url
        codes = parse_codes(data)
        aliases = overrides.get("name_aliases", {})
        if args.apply_id_merges:
            previous, redirects = apply_id_merges(previous, redirects, overrides, date)
        baseline = None
        if args.baseline_dir:
            datetime.strptime(args.baseline_date, "%Y-%m-%d")
            if args.baseline_date > date:
                raise ValueError("baseline date is in the future")
            historical = historical_rows(args.baseline_dir)
            groups = group_records(historical, codes, aliases, include_code_only=False,
                                   name_corrections=overrides.get("school_name_corrections", {}))
            baseline = reconcile({}, groups, codes, args.baseline_date, overrides)
            previous = baseline
            original_previous = baseline
        if args.baseline_only:
            records, counts = previous, {}
        else:
            if args.reconcile_existing:
                rows = [r for item in previous.values() for r in item.get("mext", {}).get("listings", [])]
                counts = old_master.get("page_counts", {})
            else:
                rows, counts = crawl(fetcher, args.root_url)
            # Check previous successful live crawl page counts (not historical flat files).
            old_counts = old_master.get("page_counts", {})
            validate_counts(counts, old_counts, args.max_drop)
            if baseline:
                base_n = sum(r["listed"] for r in baseline.values())
                if len(rows) < base_n * (1-args.max_drop):
                    raise ValueError("live listing count too low relative to historical baseline")
            groups = group_records(rows, codes, aliases,
                                   name_corrections=overrides.get("school_name_corrections", {}))
            records = reconcile(previous, groups, codes, date, overrides, reserved_ids=redirects)
        master = {"schema_version": SCHEMA, "page_counts": counts, "universities": records,
                  "id_redirects": redirects}
        changes = diff(original_previous, records, redirects)
        report = {"observed_at": now.isoformat(), "baseline_date": args.baseline_date,
                  "baseline_only": args.baseline_only, "reconciled_existing": args.reconcile_existing,
                  "id_merges_applied": args.apply_id_merges, "id_redirect_count": len(redirects),
                  "school_codes": {"source": csv_source, "sha256": hashlib.sha256(data).hexdigest(),
                                   "university_rows": len(codes), "main_not_marked_closed": sum(map(active_code, codes.values()))},
                  "page_counts": counts, "sources": fetcher.metadata,
                  "records": len(records), "listed": sum(r["listed"] for r in records.values()),
                  "observation_eligible": sum(r.get("observation_eligible", False) for r in records.values()),
                  "eligible_mext": sum(r.get("observation_eligible", False) and r["listed"] for r in records.values()),
                  "eligible_supplemental": sum(r.get("observation_eligible", False) and not r["listed"] for r in records.values()),
                  "issues": dict(Counter(issue for r in records.values() for issue in r["issues"])),
                  "changes": changes}
        print(json.dumps({k: v for k, v in report.items() if k not in ("changes", "sources")}, ensure_ascii=False, indent=2))
        for c in changes:
            print(c["event"], c["id"], c["name"], c.get("target_id") or ",".join(c.get("fields", [])))
        if not args.dry_run:
            # Commit the master last, once all stages succeeded. Each file is written atomically.
            atomic_json(args.report, report)
            atomic_json(args.output, master)
        return 0
    except (OSError, ValueError, RuntimeError, KeyError, TypeError) as exc:
        print(f"ERROR: {exc}; master not updated", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

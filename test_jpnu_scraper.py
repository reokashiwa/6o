import csv
import io
import json
import tempfile
import unittest
from pathlib import Path

import jpnu_scraper as j

def school(code="F101110100010", name="例示大学", category="national", active=True, successor=None):
    return {"code": code, "name": name, "category": category, "prefecture": "01(北海道)",
            "branch_status": "1(本)" if active else "9(廃)", "set_date": "2021-01-20",
            "closed_date": None if active else "2025-05-01", "successor_code": successor}

def row(name="例示大学", url="https://www.example.ac.jp/", category="national"):
    return j.listing(name, url, category, None, j.ROOT)

def run(rows, codes, previous=None, overrides=None, include_code_only=True):
    overrides = overrides or {}
    return j.reconcile(previous or {}, j.group_records(rows, codes, overrides.get("name_aliases", {}), include_code_only),
                       codes, "2026-12-26", overrides)

class ScraperTests(unittest.TestCase):
    def test_parse_page_full_url_and_broken_annotation(self):
        html = '''<a href="https://bad.ac.jp/">無関係大学</a><div id="contents"><h1>公立大学</h1>
        <h2>関東・甲信越地区</h2><a href="https://www.example.ac.jp/a">例示大学（※例示大学</a>
        <a href="https://www.example.ac.jp/a">ウェブサイトへリンク）</a>
        <a href="https://test.ac.jp/">國學院大學</a></div>'''
        records = j.parse_universities(j.Page(html, j.DEFAULT_PAGE), "public")
        self.assertEqual([r["name"] for r in records], ["例示大学", "國學院大學"])
        self.assertEqual(records[0]["listed_url"], "https://www.example.ac.jp/a")
        self.assertEqual(records[0]["region"], "関東・甲信越地区")

    def test_safelinks(self):
        r = row(url="https://jpn01.safelinks.protection.outlook.com/?url=https%3A%2F%2Fexample.ac.jp%2F&data=private")
        self.assertEqual(r["web_fqdn"], "example.ac.jp")
        self.assertNotIn("private", r["listed_url"])
        self.assertIn("safelinks_unwrapped", r["flags"])

    def test_duplicate_category_and_shared_host(self):
        c1, c2 = school(), school("F101110100029", "別大学")
        codes = {c["code"]: c for c in (c1,c2)}
        records = run([row(), row(category="private"), row("別大学")], codes)
        self.assertEqual(len(records), 2)
        a = next(r for r in records.values() if r["name"] == "例示大学")
        self.assertEqual(len(a["mext"]["listings"]), 2)
        self.assertIn("multiple_listing_categories", a["issues"])

    def test_id_stable_on_name_and_hostname_change(self):
        c = school(); initial = run([row()], {c["code"]: c})
        newer = school(name="改称大学")
        second = run([row("改称大学", "https://new.ac.jp")], {c["code"]: newer}, initial)
        self.assertEqual(initial.keys(), second.keys())
        self.assertEqual(next(iter(second.values()))["targets"]["web_fqdn"], "new.ac.jp")

    def test_unlisting_and_relisting(self):
        c = school(); codes = {c["code"]: c}
        a = run([row()], codes)
        b = run([], codes, a)
        self.assertEqual(a.keys(), b.keys())
        self.assertFalse(next(iter(b.values()))["listed"])
        self.assertEqual(j.diff(a,b)[0]["event"],"unlisted")
        self.assertEqual(j.diff(b,run([row()],codes,b))[0]["event"],"relisted")

    def test_code_change_requires_explicit_identity(self):
        c = school(); a = run([row()], {c["code"]: c})
        d = school("F101110100029")
        with self.assertRaises(ValueError):
            run([row()], {d["code"]: d}, a)
        uid = next(iter(a))
        b = run([row()], {d["code"]: d}, a, {"identity_by_school_code": {d["code"]: uid}})
        self.assertEqual(a.keys(), b.keys())
        self.assertEqual(b[uid]["school_code_history"], [c["code"], d["code"]])

    def test_school_code_only_and_no_guess(self):
        c = school()
        a = run([row("不明大学")], {c["code"]: c})
        self.assertEqual(len(a), 2)
        self.assertEqual(sum(r["listed"] for r in a.values()), 1)
        self.assertTrue(any(r["school_code"] is None for r in a.values()))

    def test_no_change_is_stable(self):
        c = school()
        codes = {c["code"]: c}
        a = run([row()], codes)
        b = run([row()], codes, a)
        self.assertEqual(a,b)
        self.assertEqual(j.diff(a,b), [])

    def test_guard(self):
        pages = {"national": 86, "public": 102, **{"private/"+r: 70 for r in j.REGIONS}}
        j.validate_counts(pages, pages, .1)
        new = dict(pages); new["private/東京都"] = 20
        with self.assertRaises(ValueError):
            j.validate_counts(new, pages, .1)

    def test_confirmed_merge_preserves_baseline_id_and_reserves_duplicate(self):
        c = school(name="新名称大学")
        codes = {c["code"]: c}
        original = run([row("旧名称大学")], codes)
        dest = next(k for k,v in original.items() if v["listed"])
        src = next(k for k,v in original.items() if not v["listed"])
        overrides = {"name_aliases": {"旧名称大学": "新名称大学"},
                     "id_merges": {src: {"target_id":dest, "school_code":c["code"],
                                        "source_name":"新名称大学", "target_name":"旧名称大学", "reason":"confirmed"}}}
        merged, redirects = j.apply_id_merges(original, {}, overrides, "2026-12-26")
        self.assertEqual(set(merged), {dest})
        self.assertEqual(merged[dest]["school_code"], c["code"])
        self.assertEqual(redirects[src]["target_id"], dest)
        second, redirects2 = j.apply_id_merges(merged, redirects, overrides, "2026-12-27")
        self.assertEqual(second, merged)
        self.assertEqual(redirects2, redirects)
        groups = j.group_records([row("旧名称大学"), row("別大学")], codes, overrides["name_aliases"])
        result = j.reconcile(merged, groups, codes, "2026-12-26", overrides, reserved_ids=redirects)
        self.assertNotIn(src, result)
        self.assertTrue(any(d["event"] == "id_merged" for d in j.diff(original, result, redirects)))

    def test_code_name_correction_and_merged_institution_eligibility(self):
        c = school(name="新名?学")
        corrected = {"school_name_corrections": {c["code"]: {"from":"新名?学","to":"新名大学"}}}
        groups = j.group_records([row("新名大学")], {c["code"]:c}, {}, name_corrections=corrected["school_name_corrections"])
        a = j.reconcile({}, groups, {c["code"]:c}, "2026-12-26", corrected)
        uid = next(iter(a))
        self.assertEqual(a[uid]["name"], "新名大学")
        self.assertEqual(a[uid]["school_code_record"]["name"], "新名?学")
        corrected["institution_history"] = {uid:{"status":"merged"}}
        b = j.reconcile(a, groups, {c["code"]:c}, "2026-12-26", corrected)
        self.assertTrue(b[uid]["listed"])
        self.assertFalse(b[uid]["observation_eligible"])

    def test_supplemental_website_kept_separate_from_mext(self):
        c = school()
        codes = {c["code"]:c}
        initial = run([], codes)
        uid = next(iter(initial))
        supplement = {"expected_school_code":c["code"], "url":"https://example.ac.jp/",
                      "evidence_urls":["https://example.ac.jp/about/"], "confirmed_on":"2026-12-26"}
        overrides = {"supplemental_websites":{uid:supplement}}
        a = run([], codes, initial, overrides)
        self.assertFalse(a[uid]["listed"])
        self.assertEqual(a[uid]["mext"]["listings"], [])
        self.assertTrue(a[uid]["observation_eligible"])
        self.assertEqual(a[uid]["targets"]["web_source"], "official_website_supplement")
        self.assertEqual(a[uid]["targets"]["web_fqdn"], "example.ac.jp")
        b = run([row(url="https://example.ac.jp/")], codes, a, overrides)
        self.assertTrue(b[uid]["listed"])
        self.assertEqual(b[uid]["targets"]["web_source"], "mext_link")
        self.assertEqual(b[uid]["supplemental_website"], supplement)
        c2 = run([row(url="https://www.different.ac.jp/")], codes, b, overrides)
        self.assertIn("supplemental_website_differs_from_mext", c2[uid]["issues"])
        self.assertEqual(c2[uid]["targets"]["web_fqdn"], "www.different.ac.jp")

    def test_supplement_guard_and_predecessor(self):
        c = school()
        codes = {c["code"]:c}
        initial = run([], codes)
        uid = next(iter(initial))
        supplemental={"expected_school_code":"F101110100029","url":"https://example.ac.jp/",
                      "evidence_urls":["https://example.ac.jp/"],"confirmed_on":"2026-12-26"}
        with self.assertRaises(ValueError):
            run([], codes,initial,{"supplemental_websites":{uid:supplemental}})
        supplemental["expected_school_code"]=c["code"]
        supplemental["shared_parent_domain"]=True
        a=run([],codes,initial,{"supplemental_websites":{uid:supplemental},
                             "institution_history":{uid:{"status":"predecessor_operated_jointly"}}})
        self.assertFalse(a[uid]["observation_eligible"])
        self.assertEqual(a[uid]["targets"]["domain_policy"],"manual_required")
        self.assertIn("predecessor_operated_jointly",a[uid]["issues"])

    def test_explicit_closed_code_not_eligible(self):
        c=school(active=False)
        a=run([row()],{c["code"]:c})
        v=next(iter(a.values()))
        self.assertTrue(v["listed"])
        self.assertFalse(v["observation_eligible"])

    def test_atomic_json_and_source_integrity(self):
        with tempfile.TemporaryDirectory() as d:
            dest = Path(d)/"master.json"
            j.atomic_json(dest, {"日本": 1})
            self.assertEqual(json.loads(dest.read_text()), {"日本": 1})

if __name__ == "__main__":
    unittest.main()

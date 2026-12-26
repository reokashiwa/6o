"""Offline test data and tests for the 6O Pages generator."""
import copy
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from collections import Counter

import build_dashboard as b

SCRIPT = Path(b.__file__).resolve()


def query(name, records=(), status=None):
    return {"status": status or ("ANSWER" if records else "NODATA"), "rcode": "NOERROR",
            "records": list(records), "canonical_name": name, "cname_chain": [],
            "cname_records": [], "dname_records": []}


def address(name, v6=False, relation="in_domain", status=None):
    a = query(name, ["192.0.2.1"])
    aaaa = query(name, ["2001:db8::1"] if v6 else [], status)
    return {"fqdn": name, "relation": relation, "registered_domain": ".".join(name.split(".")[-2:]),
            "a": a, "aaaa": aaaa, "ipv6_status": "unknown" if status=="TIMEOUT" else "present" if v6 else "absent",
            "cname_targets": [], "canonical_names": []}


def entity(i, cat="private", web_v6=False, ns_v6=True, mx_v6=True):
    domain = f"university{i}.example"
    web = address("www."+domain, web_v6)
    def group(s, v6):
        a = address(s+".provider.example",v6,"out_of_domain")
        r = {"target": a["fqdn"], "address": a}
        if s=="mx":r.update(preference=10,implicit=False)
        return {"domain":domain, "ipv6_status":a["ipv6_status"],
                "ipv6_scope":"out_of_domain" if v6 else "none",
                "mode":"explicit","coverage":{"targets":1,"present":int(v6),"absent":int(not v6),"unknown":0},
                "query":query(domain,[a["fqdn"]] if s=="ns" else [{"target":a["fqdn"],"preference":10}]),
                "records":[r]}
    return {"name":f"テスト大学{i:03d}", "category":cat,"domain_policy":"derive_from_web",
            "web":web,"ns":group("ns",ns_v6),"mx":group("mx",mx_v6)}


def statistics(results):
    def group(values):
        values = list(values)
        out={"entities":len(values)}
        for s in b.SERVICES:
            c=Counter(v[s]["ipv6_status"] for v in values)
            out[s]={k:c[k] for k in b.STATES}
            out[s]["determinate"]=c["present"]+c["absent"]
            if s!="web":out[s]["positive_scope"]=dict(Counter(v[s]["ipv6_scope"] for v in values if v[s]["ipv6_status"]=="present"))
            if s=="mx":out[s]["modes"]=dict(Counter(v[s]["mode"] for v in values))
        return out
    return {"overall":group(results.values()),"by_category":{cat:group(v for v in results.values() if v["category"]==cat) for cat in sorted({v["category"] for v in results.values()})}}


def write_run(root, results, date="2026-12-26", previous=None, events=()):
    data=root/"data"
    data.mkdir(parents=True,exist_ok=True)
    snap=json.dumps({"schema_version":1,"results":results},ensure_ascii=False).encode()
    (data/"observations.json").write_bytes(snap)
    report={"schema_version":1,"snapshot_sha256":hashlib.sha256(snap).hexdigest(),
            "started_at":date+"T10:00:00+09:00","finished_at":date+"T10:14:19+09:00",
            "snapshot_written":True,"degraded":False,"selection":{"ids":None,"categories":None,"limit":None},
            "plan":{"entities":len(results)},"statistics":statistics(results),"tag":"test",
            "resolver":{"nameservers":["192.0.2.53"]},"libraries":{},"scanner_version":"1.0.0",
            "duration_seconds":859,"unique_queries":7400,"query_cache_hits":4306,
            "query_error_rate":6/7400,"query_statuses":{"ANSWER":5448,"NODATA":1896,"NXDOMAIN":50,"TIMEOUT":6},
            "query_telemetry":[{"private_test_value":"MUST_NOT_BE_PUBLISHED"}]}
    (data/"last_scan.json").write_text(json.dumps(report),encoding="utf-8")
    def info(r):
        return {"snapshot_sha256":r["snapshot_sha256"],"started_at":r["started_at"],"finished_at":r["finished_at"],
                "entities":r["plan"]["entities"],"report_verified":True}
    changes={"schema_version":1,"previous":info(previous or report),"current":info(report),"warnings":[],
             "events":list(events),"summary":{"events":len(events),"changed_entities":len({e["entity_id"] for e in events}),
             "entities_by_type":dict(Counter(e["type"] for e in events))}}
    (data/"changes.json").write_text(json.dumps(changes,ensure_ascii=False),encoding="utf-8")
    return report


def event(uid="id1",name="テスト大学001",typ="ipv6_gained",group="ipv6",service="web",old="absent",new="present"):
    return {"entity_id":uid,"name":name,"category":"private","type":typ,"group":group,"service":service,"before":old,"after":new}


class Tests(unittest.TestCase):
    def setUp(self):
        self.t=tempfile.TemporaryDirectory();self.addCleanup(self.t.cleanup)
        self.root=Path(self.t.name)
        self.entities={"id1":entity(1),"id2":entity(2,"national",True)}
        self.r=write_run(self.root,self.entities)
    def run_builder(self,*args):
        return subprocess.run([sys.executable,str(SCRIPT),*args],cwd=self.root,capture_output=True,text=True)
    def doc(self):
        return json.loads((self.root/"docs/data/dashboard.json").read_text())
    def git(self,*args):
        env=dict(os.environ,GIT_AUTHOR_NAME="Test",GIT_AUTHOR_EMAIL="test@example.invalid",GIT_COMMITTER_NAME="Test",GIT_COMMITTER_EMAIL="test@example.invalid")
        return subprocess.run(["git",*args],cwd=self.root,env=env,capture_output=True,text=True,check=True).stdout
    def test_baseline_and_data_minimization(self):
        p=self.run_builder("--no-git-history");self.assertEqual(p.returncode,0,p.stderr)
        d=self.doc();self.assertEqual(len(d["entities"]),2);self.assertEqual(d["current"]["stats"]["overall"]["web"]["present"],1)
        self.assertEqual(d["external_domains"]["ns"][0]["entities"],2)
        self.assertNotIn("MUST_NOT_BE_PUBLISHED",json.dumps(d));self.assertNotIn("192.0.2.53",json.dumps(d))
        self.assertTrue(d["history"][0]["baseline"]);self.assertTrue(d["history"][0]["events_file"])
        raw=(self.root/"docs/data/dashboard.json").read_bytes()
        self.assertEqual(self.run_builder("--no-git-history").returncode,0)
        self.assertEqual(raw,(self.root/"docs/data/dashboard.json").read_bytes())
    def test_bad_hash_leaves_output(self):
        self.assertEqual(self.run_builder("--no-git-history").returncode,0)
        output=(self.root/"docs/data/dashboard.json").read_bytes()
        p=self.root/"data/observations.json";p.write_bytes(p.read_bytes()+b" ")
        r=self.run_builder("--no-git-history");self.assertNotEqual(r.returncode,0);self.assertIn("SHA-256",r.stderr)
        self.assertEqual(output,(self.root/"docs/data/dashboard.json").read_bytes())
    def test_stale_diff(self):
        old=(self.root/"data/changes.json").read_bytes()
        write_run(self.root,self.entities,"2026-12-27")
        (self.root/"data/changes.json").write_bytes(old)
        p=self.run_builder("--no-git-history");self.assertNotEqual(p.returncode,0);self.assertIn("changes.json",p.stderr)
    def test_degraded_rejected(self):
        p=self.root/"data/last_scan.json";r=json.loads(p.read_text());r["degraded"]=True;p.write_text(json.dumps(r))
        self.assertNotEqual(self.run_builder("--no-git-history").returncode,0)
    def test_invalid_counts_rejected(self):
        p=self.root/"data/last_scan.json";r=json.loads(p.read_text());r["statistics"]["overall"]["web"]["present"]+=1;p.write_text(json.dumps(r))
        self.assertNotEqual(self.run_builder("--no-git-history").returncode,0)
    def test_history_sha256_and_updates(self):
        self.git("init","--object-format=sha256");self.git("add","data");self.git("commit","-m","baseline")
        new=copy.deepcopy(self.entities);new["id1"]["web"]=address("www.university1.example",True)
        write_run(self.root,new,"2026-12-27",self.r,[event()])
        r=self.run_builder();self.assertEqual(r.returncode,0,r.stderr)
        d=self.doc();self.assertEqual([h["date"] for h in d["history"]],["2026-12-26","2026-12-27"])
        self.assertEqual(d["current"]["stats"]["overall"]["web"]["present"],2)
        e=json.loads((self.root/"docs/data"/d["history"][-1]["events_file"]).read_text())
        self.assertEqual(e["events"][0]["type"],"ipv6_gained")
        self.assertEqual(self.run_builder("--history-days","1","--event-days","1").returncode,0)
        self.assertEqual(len(list((self.root/"docs/data/updates").glob("*.json"))),1)
    def test_profile_exclusion(self):
        self.git("init");self.git("add","data");self.git("commit","-m","baseline")
        write_run(self.root,self.entities,"2026-12-27",self.r)
        p=self.root/"data/last_scan.json";r=json.loads(p.read_text());r["tag"]="different";p.write_text(json.dumps(r))
        result=self.run_builder();self.assertEqual(result.returncode,0,result.stderr)
        d=self.doc();self.assertEqual(len(d["history"]),1);self.assertEqual(d["history_excluded"]["different_profile"],1)
    def test_unknown_and_unconfigured(self):
        self.entities["id1"]["web"]=address("www.university1.example",status="TIMEOUT")
        self.entities["id1"]["ns"].update(domain=None,ipv6_status="not_configured",ipv6_scope="unknown",mode="not_configured",records=[],coverage=None,query=None)
        write_run(self.root,self.entities)
        result=self.run_builder("--no-git-history");self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(self.doc()["entities"][0]["web"]["status"],"unknown")
        self.assertEqual(self.doc()["entities"][0]["ns"]["status"],"not_configured")

if __name__=="__main__":unittest.main()

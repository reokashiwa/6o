"""Offline tests using actual dnspython message/Answer objects and a fake resolver."""
import copy
import hashlib
import json
from pathlib import Path
import tempfile
import socket
import threading
import unittest
from unittest.mock import patch
import contextlib
import io

import dns.exception
import dns.message
import dns.rcode
import dns.rdataclass
import dns.rdatatype
import dns.resolver
import dns.rrset

import dns_scanner as s


def response(name, rrtype, rrsets=(), rcode=dns.rcode.NOERROR):
    q = dns.message.make_query(name + ".", rrtype)
    r = dns.message.make_response(q)
    r.set_rcode(rcode)
    for owner, ttl, typ, *values in rrsets:
        r.answer.append(dns.rrset.from_text(owner + ".", ttl, "IN", typ, *values))
    return q, dns.message.from_wire(r.to_wire())


class FixtureResolver:
    def __init__(self, mapping=None):
        self.mapping = mapping or {}
        self.calls = []
        self.nameservers = ["192.0.2.53"]

    def resolve(self, name, rrtype, **kwargs):
        name = s.dns_name(name)
        self.calls.append((name, rrtype))
        self.last_kwargs = kwargs
        fixture = self.mapping.get((name, rrtype), [])
        if isinstance(fixture, Exception):
            raise fixture
        if isinstance(fixture, tuple):
            rcode, data = fixture
        else:
            rcode, data = dns.rcode.NOERROR, fixture
        q, r = response(name, rrtype, data, rcode)
        if rcode == dns.rcode.NXDOMAIN:
            raise dns.resolver.NXDOMAIN(qnames=[q.question[0].name],
                                         responses={q.question[0].name: r})
        if rcode != dns.rcode.NOERROR:
            raise dns.resolver.NoNameservers(request=q, errors=[
                ("192.0.2.53", False, 53, dns.rcode.to_text(rcode), r)])
        return dns.resolver.Answer(q.question[0].name, dns.rdatatype.from_text(rrtype),
                                   dns.rdataclass.IN, r, "192.0.2.53", 53)


def obs(mapping=None):
    return s.DNSObserver(FixtureResolver(mapping), query_delay=0)


class InputTests(unittest.TestCase):
    def test_legacy_mapping_and_psl(self):
        t, kind, skipped = s.load_targets({"NAIST": "www.naist.jp.", "Uni":"WWW.example.ac.jp"})
        self.assertEqual(kind, "legacy_mapping")
        self.assertEqual(skipped, [])
        self.assertEqual(t[0].ns_domain, "naist.jp")
        self.assertEqual(t[1].mx_domain, "example.ac.jp")
        self.assertEqual(s.registered_domain("host.example.edu"), "example.edu")

    def test_master_selection_manual_policy(self):
        doc={"schema_version":1,"universities":{
            "u1":{"name":"A","category":"private","observation_eligible":True,
                  "listed":False,"targets":{"web_fqdn":"univ.example.ac.jp","domain_policy":"manual_required",
                                            "mx_domain":"mail.example.ac.jp","web_source":"official_website_supplement"}},
            "u2":{"name":"Old","observation_eligible":False,"targets":{"web_fqdn":"old.example.ac.jp"}},
        }}
        t, _, skipped = s.load_targets(doc)
        self.assertEqual(skipped, ["u2"])
        self.assertIsNone(t[0].ns_domain)
        self.assertEqual(t[0].mx_domain,"mail.example.ac.jp")
        self.assertEqual(t[0].mx_source,"explicit")

    def test_general_service_only_and_bad_input(self):
        t, _, _=s.load_targets({"entities":{"bank":{"name":"Bank","targets":{"ns_domain":"bank.example.com"}}}})
        self.assertIsNone(t[0].web_fqdn)
        self.assertEqual(t[0].ns_domain,"bank.example.com")
        for bad in ["https://example.com", "192.0.2.1", "a..example.com", "-a.example.com", "local"]:
            with self.assertRaises(ValueError):
                s.hostname(bad)

    def test_label_boundary(self):
        self.assertEqual(s.relation("ns.example.ac.jp", "example.ac.jp"), "in_domain")
        self.assertEqual(s.relation("example.ac.jp.attacker.net", "example.ac.jp"), "out_of_domain")
        self.assertEqual(s.relation("notexample.ac.jp", "example.ac.jp"), "out_of_domain")


class DNSObservationTests(unittest.TestCase):
    def test_udp_loopback_resolver(self):
        # No public network access: a real local DNS UDP endpoint.
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            try:
                sock.bind(("127.0.0.1", 0))
                sock.settimeout(2)
            except OSError as exc:
                self.skipTest(f"loopback sockets unavailable: {exc}")
            failures = []
            def serve():
                try:
                    for _ in range(2):
                        data, addr = sock.recvfrom(65535)
                        q = dns.message.from_wire(data)
                        rr = q.question[0]
                        r = dns.message.make_response(q)
                        typ = dns.rdatatype.to_text(rr.rdtype)
                        r.answer.append(dns.rrset.from_text(rr.name, 40, "IN", "CNAME", "edge.example.net."))
                        r.answer.append(dns.rrset.from_text("edge.example.net.", 30, "IN", typ,
                                                          "192.0.2.1" if typ == "A" else "2001:db8::1"))
                        sock.sendto(r.to_wire(), addr)
                except OSError as exc:
                    failures.append(exc)
            worker=threading.Thread(target=serve, daemon=True)
            worker.start()
            resolver=dns.resolver.Resolver(configure=False)
            resolver.nameservers=["127.0.0.1"]
            resolver.port=sock.getsockname()[1]
            resolver.timeout=1
            resolver.lifetime=2
            actual=s.address_info(s.DNSObserver(resolver,0),"www.example.com","example.com")
            worker.join(3)
            self.assertFalse(worker.is_alive())
            self.assertFalse(failures)
            self.assertEqual(actual["ipv6_status"],"present")
            self.assertEqual(actual["aaaa"]["cname_chain"][0]["target"],"edge.example.net")

    def test_actual_chain_and_stable_answers(self):
        q="www.example.ac.jp"
        chain=[(q,300,"CNAME","web.example.ac.jp."),
               ("web.example.ac.jp",25,"CNAME","d.example.net.")]
        a=chain+[("d.example.net",44,"A","192.0.2.2","192.0.2.1")]
        aaaa=chain+[("d.example.net",44,"AAAA","2001:db8::2","2001:db8::1")]
        o=obs({(q,"A"):a,(q,"AAAA"):aaaa})
        r=s.address_info(o,q,"example.ac.jp")
        self.assertEqual(r["a"]["records"],["192.0.2.1","192.0.2.2"])
        self.assertEqual(r["aaaa"]["records"],["2001:db8::1","2001:db8::2"])
        self.assertEqual(r["a"]["cname_chain"],[{"owner":q,"target":"web.example.ac.jp"},
                           {"owner":"web.example.ac.jp","target":"d.example.net"}])
        self.assertEqual(r["canonical_names"],[{"fqdn":"d.example.net","registered_domain":"example.net","relation":"out_of_domain"}])
        self.assertEqual(r["ipv6_status"],"present")
        self.assertTrue(o.telemetry[(q,"A")]["ttls"])
        # TTL variation and RR ordering do not change the stable record.
        a2=[(owner,ttl+20,typ,*reversed(vals)) for owner,ttl,typ,*vals in a]
        o2=obs({(q,"A"):a2,(q,"AAAA"):aaaa})
        self.assertEqual(s.address_info(o2,q,"example.ac.jp"),r)

    def test_per_type_distinct_chains(self):
        q="www.example.com"
        o=obs({(q,"A"):[(q,5,"CNAME","a.example.net."),("a.example.net",5,"A","192.0.2.1")],
               (q,"AAAA"):[(q,5,"CNAME","v6.example.org."),("v6.example.org",5,"AAAA","2001:db8::1")]})
        r=s.address_info(o,q,"example.com")
        self.assertEqual(r["a"]["canonical_name"],"a.example.net")
        self.assertEqual(r["aaaa"]["canonical_name"],"v6.example.org")

    def test_nodata_nxdomain_and_errors_distinct(self):
        q="www.example.com"
        cases=[([], "NODATA","absent"),((dns.rcode.NXDOMAIN,[]),"NXDOMAIN","absent"),
               (dns.exception.Timeout(),"TIMEOUT","unknown"),
               ((dns.rcode.SERVFAIL,[]),"SERVFAIL","unknown"),
               ((dns.rcode.REFUSED,[]),"REFUSED","unknown")]
        for fixture,status,iv6 in cases:
            with self.subTest(status=status):
                o=obs({(q,"AAAA"):fixture})
                r=o.query(q,"AAAA")
                self.assertEqual(r["status"],status)
                self.assertEqual(s.ipv6_status(r),iv6)
                self.assertFalse(o.resolver.last_kwargs["search"])

    def test_alias_to_nxdomain(self):
        q="www.example.com"
        o=obs({(q,"AAAA"):(dns.rcode.NXDOMAIN,[(q,300,"CNAME","gone.example.net.")])})
        r=o.query(q,"AAAA")
        self.assertEqual(r["status"],"NXDOMAIN")
        self.assertEqual(r["canonical_name"],"gone.example.net")
        self.assertEqual(r["cname_chain"],[{"owner":q,"target":"gone.example.net"}])

    def test_ns_mixed_and_partial(self):
        d="example.ac.jp"
        o=obs({(d,"NS"):[(d,30,"NS","ns.example.ac.jp.","ns.external.net.","ns2.external.net.")],
               ("ns.example.ac.jp","AAAA"):[("ns.example.ac.jp",10,"AAAA","2001:db8::1")],
               ("ns.external.net","AAAA"):[("ns.external.net",10,"AAAA","2001:db8::2")],
               ("ns2.external.net","AAAA"):dns.exception.Timeout()})
        r=s.check_ns(o,d,"psl_from_web")
        self.assertEqual(r["ipv6_status"],"present")
        self.assertEqual(r["ipv6_scope"],"mixed")
        self.assertEqual(r["coverage"],{"targets":3,"present":2,"absent":0,"unknown":1})
        self.assertEqual(len(r["records"]),3)

    def test_ns_no_positive_with_unknown(self):
        d="example.ac.jp"
        o=obs({(d,"NS"):[(d,30,"NS","ns.example.ac.jp.","ns.external.net.")],
               ("ns.external.net","AAAA"):dns.exception.Timeout()})
        self.assertEqual(s.check_ns(o,d,"explicit")["ipv6_status"],"unknown")

    def test_mx_preference_and_all_targets(self):
        d="example.ac.jp"
        o=obs({(d,"MX"):[(d,30,"MX","20 mx.example.ac.jp.","10 mx.external.net.")],
               ("mx.external.net","AAAA"):[("mx.external.net",100,"AAAA","2001:db8::2")]})
        r=s.check_mx(o,d,"explicit")
        self.assertEqual(r["ipv6_status"],"present")
        self.assertEqual(r["ipv6_scope"],"out_of_domain")
        self.assertEqual([x["preference"] for x in r["records"]],[10,20])
        self.assertEqual(r["records"][1]["address"]["ipv6_status"],"absent")

    def test_null_mx_never_query_root(self):
        d="example.ac.jp"
        o=obs({(d,"MX"):[(d,30,"MX","0 .")]})
        r=s.check_mx(o,d,"explicit")
        self.assertEqual(r["mode"],"null_mx")
        self.assertEqual(r["ipv6_status"],"not_applicable")
        self.assertEqual(o.resolver.calls,[(d,"MX")])

    def test_implicit_mx_and_mx_error(self):
        d="example.ac.jp"
        o=obs({(d,"AAAA"):[(d,30,"AAAA","2001:db8::1")]})
        r=s.check_mx(o,d,"explicit")
        self.assertEqual(r["mode"],"implicit")
        self.assertEqual(r["ipv6_status"],"present")
        o=obs({(d,"MX"):dns.exception.Timeout()})
        r=s.check_mx(o,d,"explicit")
        self.assertEqual(r["ipv6_status"],"unknown")
        self.assertEqual(o.resolver.calls,[(d,"MX")])

    def test_cache_shared_domains(self):
        t,_,_=s.load_targets({"A":"www.example.ac.jp","B":"www.example.ac.jp"})
        o=obs()
        r1=s.scan_target(o,t[0])
        calls=len(o.resolver.calls)
        r2=s.scan_target(o,t[1])
        self.assertEqual(len(o.resolver.calls),calls)
        self.assertGreater(o.cache_hits,0)
        self.assertEqual(r1["web"],r2["web"])

    def test_manual_required_no_ns_mx_queries(self):
        t,_,_=s.load_targets({"entities":{"A":{"targets":{"web_fqdn":"example.ac.jp","domain_policy":"manual_required"}}}})
        o=obs()
        r=s.scan_target(o,t[0])
        self.assertEqual(r["ns"]["ipv6_status"],"not_configured")
        self.assertEqual(r["mx"]["ipv6_status"],"not_configured")
        self.assertEqual(o.resolver.calls,[("example.ac.jp","A"),("example.ac.jp","AAAA")])


class CLITests(unittest.TestCase):
    def test_output_hash_stable_and_degraded_guard(self):
        with tempfile.TemporaryDirectory() as directory:
            d=Path(directory)
            input=d/"input.json"; output=d/"observations.json"; report=d/"report.json"
            input.write_text(json.dumps({"Org":"www.example.ac.jp"}))
            argv=["-i",str(input),"-o",str(output),"--report",str(report),"--query-delay","0"]
            good=FixtureResolver()
            with patch("dns_scanner.dns.resolver.Resolver",return_value=good), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(s.main(argv),0)
                original=output.read_bytes()
                self.assertEqual(json.loads(report.read_bytes())["snapshot_sha256"],hashlib.sha256(original).hexdigest())
                self.assertEqual(s.main(argv),0)
                self.assertEqual(output.read_bytes(),original)
            bad=FixtureResolver({("www.example.ac.jp","A"):dns.exception.Timeout(),
                                 ("www.example.ac.jp","AAAA"):dns.exception.Timeout(),
                                 ("example.ac.jp","NS"):dns.exception.Timeout(),
                                 ("example.ac.jp","MX"):dns.exception.Timeout()})
            with patch("dns_scanner.dns.resolver.Resolver",return_value=bad), contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(s.main(argv),2)
            self.assertEqual(output.read_bytes(),original)
            self.assertFalse(json.loads(report.read_bytes())["snapshot_written"])

if __name__ == "__main__":
    unittest.main()

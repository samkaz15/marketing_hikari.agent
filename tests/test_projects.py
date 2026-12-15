import unittest
from hikari.contracts import Rejected, Scope
from hikari.creative import Experiment, Knowledge, landing_page, shortlist
from hikari.demo import A, B, NOW, grant
from hikari.fixtures import TODAY, DUE, HOLIDAYS, contract, website, lp
from hikari.ledger import EMS, open_local, verify_audit
from hikari.pmo import Projects, capacity, procurement, remaining, review_change, schedule, sla


class ProjectTests(unittest.TestCase):
    def setUp(self):
        self.db = open_local()
        self.addCleanup(self.db.close)
        self.p = Projects(self.db)
        self.needs, self.tasks = website()

    def start(self, won=True, approval="ok", scope=A):
        return self.p.start(scope, "opp", contract(), self.tasks, NOW, won=won, approval=approval)

    def test_start_unique_and_exit_revokes_grants(self):
        for won, approval in [(False, "ok"), (True, None)]:
            with self.assertRaises(Rejected):
                self.start(won, approval)
        self.assertEqual(self.db.execute("SELECT count(*) FROM projects").fetchone()[0], 0)
        self.assertEqual(self.start(), self.start())
        with self.assertRaises(Rejected):
            self.start(scope=B)
        ems = EMS(self.db)
        ems.authorize(grant())
        self.assertEqual(ems.records("08", grant(), NOW), [])
        self.p.close(A, NOW, returned=["assets"], outstanding=[{"owner":"finance"}],
                     retain_until="2027-04-01", receipt="return")
        with self.assertRaisesRegex(Rejected, "closed"):
            ems.records("08", grant(), NOW)
        with self.assertRaises(Rejected):
            self.start()
        verify_audit(self.db)

    def test_amendment_versions(self):
        self.start()
        for version, consent in [(1,None), (1,"buyer"), (1,"stale")]:
            def amend():
                return self.p.amend(A, version, dict(contract(), hours=54), self.tasks, NOW,
                                    client_consent=consent, approval="yes", reason="extension")
            if consent == "buyer":
                self.assertEqual(amend()["revision"], 2)
            else:
                with self.assertRaises(Rejected):
                    amend()
        self.assertEqual(self.p.current(A)["contract"]["hours"], 54)
        self.assertEqual(review_change(contract(),"pages",2,2,4,5000,DUE)["added_cost"],20000)
        self.assertEqual(review_change(contract(),"film",1,0,4,5000,DUE)["decision"],"CHANGE_REVIEW")

    def test_dependency_rights_and_release(self):
        self.assertEqual(len(self.needs), 5)
        self.needs[3]["rights"] = None
        state = procurement(self.needs,self.tasks,TODAY)
        self.assertEqual(set(state["blocked"]), {"WEB-012","WEB-021","WEB-030","WEB-040","launch"})
        self.needs[3].update(rights="replacement",method="shoot",cost=5000)
        state = procurement(self.needs,self.tasks,TODAY)
        self.assertEqual(state["blocked"],["launch"])
        self.assertEqual(state["procurement_cost"],5000)

    def test_orphan_and_cycle(self):
        with self.assertRaises(Rejected):
            procurement(self.needs[:-1],self.tasks,TODAY)
        self.tasks["WEB-001"]["after"] = ["WEB-040"]
        with self.assertRaisesRegex(Rejected,"cycle"):
            procurement(self.needs,self.tasks,TODAY)

    def test_working_time_capacity_and_sla(self):
        self.assertEqual(remaining(TODAY,DUE,HOLIDAYS),3)
        self.assertEqual(remaining("2026-11-03",TODAY),-1)
        self.assertIsNone(remaining(TODAY,DUE,done=True))
        self.assertEqual(sla("2026-11-03T17:00:00+09:00",3,HOLIDAYS),"2026-11-05T11:00:00+09:00")
        c = capacity(160,dict(sales=20,admin=20,leave=8),84,56,pending=100,safety=5,
                     prospects=[(20,"0.4","estimate")])
        self.assertEqual([c[k] for k in ("available","planned","realized","bookable","forecast")],
                         [112,.75,.5,7,8])
        self.assertIsNone(capacity(0,{},0,0)["planned"])

    def test_owner_pool(self):
        rows = {k:dict(owner="x",due=DUE,left=h,after=[]) for k,h in [("a",7),("b",2)]}
        pool = {"x":{f"2026-11-0{d}":2 for d in (3,4,5,6)}}
        plan = schedule(rows,procurement([],rows,TODAY),TODAY,pool,HOLIDAYS)
        self.assertEqual([plan["a"][k] for k in ("available","shortage","unplanned")],[6,1,1])
        self.assertEqual(plan["b"]["unplanned"],2)


class CreativeTests(unittest.TestCase):
    def test_license_and_lp(self):
        item = dict(id="photo", reuse=True, license="a", expires=DUE, purposes=["web"],
                    version=1, cms="static", tags=["shop"],hours=8)
        self.assertEqual(shortlist([dict(item,reuse=False),item],TODAY,"web","static",["shop"])[0]["reasons"],[])
        self.assertEqual(landing_page(lp(),TODAY)["publication"],"DRAFT")
        for data, day in [(lp(),"2028-01-01"),(dict(lp(),ad_offer="other"),TODAY)]:
            with self.assertRaises(Rejected):
                landing_page(data,day)

    def test_experiment_repeat_and_conflict(self):
        test = Experiment("test",["a","b"],TODAY,DUE,20,"0.01")
        v = test.assign("one",TODAY)
        for _ in range(2):
            test.convert("one",v,TODAY)
        self.assertEqual(len(test.converted),1)
        with self.assertRaises(Rejected):
            test.assign("one",TODAY,"a" if v=="b" else "b")
        self.assertEqual(test.evaluate(DUE,measurement=True,margin=True,rights=True,
                                      within_budget=True)["status"],"MORE_DATA")

    def test_preregistered_comparison(self):
        experiment = Experiment("campaign",["a","b"],TODAY,DUE,100,"0.02",unit="company")
        for i in range(1000):
            v = experiment.assign(str(i),TODAY)
            if i%10 < (2 if v=="a" else 5):
                experiment.convert(str(i),v,TODAY)
        def decision(day,margin=True):
            return experiment.evaluate(day,measurement=True,margin=margin,rights=True,
                                       within_budget=True)["status"]
        self.assertEqual([decision(TODAY),decision(DUE),decision(DUE,False)],
                         ["MORE_DATA","ADOPT","REVIEW"])

    def test_aggregate_withdrawal_and_expiry(self):
        kb = Knowledge()
        keys = [kb.record(s,dict(result=res,permission="license",purpose="study",expires=DUE,
                    sample=50,evidence="private",counter="confounder",hypothesis="test",
                    condition="shop",reproducibility="LOW"))
                for s,res in zip([A,B,Scope("c","c")],["FAILURE","SUCCESS","UNKNOWN"])]
        def share(ids):
            return kb.share(ids,TODAY,"study",minimum=3,max_share="0.5",
                            reviewers=["PJ-13","HQ-08","MANAGER"],anonymized=True)
        with self.assertRaises(Rejected):
            share(keys[:2])
        group = share(keys)
        self.assertNotIn("private",str(kb.search(TODAY,"study")))
        self.assertFalse(kb.search("2026-12-01","study"))
        kb.use(group,"copy",TODAY,"study")
        self.assertEqual(kb.revoke(keys[1]),["copy"])
        self.assertFalse(kb.search(TODAY,"study"))

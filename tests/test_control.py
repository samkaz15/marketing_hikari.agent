import sqlite3
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier

from hikari.contracts import Rejected, digest
from hikari.control import Checks, Simulator
from hikari.demo import CHECKS, EXPIRY, NOW, intent
from hikari.ledger import open_local, verify_audit


def approve(sim, request, approval="approved", mode=2, **kw):
    params = dict(actor="MANAGER", reviewer="audit", author="creator", checks=CHECKS)
    sim.approve(approval, request, mode, NOW, EXPIRY, **{**params, **kw})


def configure(sim, request, ceiling=100, spent=70):
    for k in request.buckets:
        sim.configure(k, ceiling, spent, NOW)


class Control(unittest.TestCase):
    def setUp(self):
        self.db = open_local()
        self.addCleanup(self.db.close)
        self.sim = Simulator(self.db)
        self.request = intent()
        configure(self.sim, self.request)

    def hold(self):
        approve(self.sim, self.request)
        return self.sim.reserve("approved", self.request, NOW, CHECKS)

    def test_modes_and_review(self):
        for mode in (0, 1, 4, True):
            with self.assertRaises(Rejected):
                approve(self.sim, self.request, mode=mode)
        for args in ({"actor": "author"}, {"author": "MANAGER"}, {"reviewer": "creator"},
                     {"checks": Checks()}):
            with self.assertRaises(Rejected):
                approve(self.sim, self.request, **args)
        for action in ("CONTRACT", "NEGOTIATE", "REFUND", "COMPLAINT"):
            with self.assertRaisesRegex(Rejected, "manual_only"):
                approve(self.sim, replace(self.request, action=action), mode=3)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM operations").fetchone()[0], 0)

    def test_rejected_approval_mismatch(self):
        approve(self.sim, self.request)
        for diff in (dict(maximum=9), dict(version_hash=digest("replacement")),
                     dict(resource="other"), dict(account="other"), dict(occurrence=2)):
            with self.assertRaises(Rejected):
                self.sim.reserve("approved", replace(self.request, **diff), NOW, CHECKS)
        with self.assertRaisesRegex(Rejected, "expired"):
            self.sim.reserve("approved", self.request, EXPIRY, CHECKS)
        with self.assertRaises(Rejected):
            self.sim.reserve("approved", self.request, NOW, replace(CHECKS, audited=False))

    def test_exact_budget_and_failed_reservation_rollback(self):
        prior = intent("prior", 20)
        approve(self.sim, prior, "prior")
        self.sim.reserve("prior", prior, NOW, CHECKS)
        for n in [11, 10]:
            proposal = intent(f"new{n}", n)
            approve(self.sim, proposal, str(n))
            if n == 11:
                with self.assertRaisesRegex(Rejected, "over_limit"):
                    self.sim.reserve(str(n), proposal, NOW, CHECKS)
                self.assertTrue(all(self.sim.balance(k) == 10 for k in prior.buckets))
            else:
                self.sim.reserve(str(n), proposal, NOW, CHECKS)
                self.assertTrue(all(self.sim.balance(k) == 0 for k in prior.buckets))
                self.sim.simulate(proposal, NOW, CHECKS, "SUCCESS", actual=10, receipt="ok")
                self.assertTrue(all(self.sim.balance(k) == 0 for k in prior.buckets))

    def test_unset_parent_and_category(self):
        for item in [replace(self.request, category="ADS"), replace(self.request, channel="other")]:
            with self.assertRaisesRegex(Rejected, "unset_limit"):
                approve(self.sim, item)
        self.sim.configure(self.request.buckets[-1], 77, 70, NOW)
        approve(self.sim, self.request)
        with self.assertRaisesRegex(Rejected, "over_limit"):
            self.sim.reserve("approved", self.request, NOW, CHECKS)
        self.assertEqual(self.sim.balance(self.request.buckets[0]), 30)

    def test_stale_limit_version(self):
        approve(self.sim, self.request)
        self.sim.configure(self.request.buckets[0], 95, 70, NOW)
        with self.assertRaisesRegex(Rejected, "stale_generation"):
            self.sim.reserve("approved", self.request, NOW, CHECKS)

    def test_level_three_approved_occurrence_only(self):
        approve(self.sim, self.request, mode=3)
        self.sim.reserve("approved", self.request, NOW, CHECKS)
        with self.assertRaises(Rejected):
            self.sim.reserve("approved", replace(self.request, occurrence=2), NOW, CHECKS)
        self.sim.simulate(self.request, NOW, CHECKS, "SUCCESS", actual=5, receipt="receipt")
        self.assertEqual(self.sim.balance(self.request.buckets[0]), 25)
        with self.assertRaisesRegex(Rejected, "already_reserved"):
            self.sim.reserve("approved", self.request, NOW, CHECKS)

    def test_second_check_cancels_even_after_approval(self):
        for i, field in enumerate(CHECKS.__dataclass_fields__):
            item = intent(f"request-{i}")
            approve(self.sim, item, item.request)
            self.sim.reserve(item.request, item, NOW, CHECKS)
            with self.assertRaisesRegex(Rejected, "preflight_failed"):
                self.sim.simulate(item, NOW, replace(CHECKS, **{field: False}),
                                  "SUCCESS", actual=1, receipt="bad")
            self.assertEqual(self.sim._operation(item.key)["status"], "CANCELLED")
            self.assertEqual(self.sim.balance(item.buckets[0]), 30)

    def test_stop_generation_and_revocation(self):
        key = self.hold()
        for enabled in (True, False):
            self.sim.set_stop(self.request.gates[1], enabled, NOW, actor="MANAGER", reason="exercise")
        self.assertEqual(self.sim._operation(key)["status"], "CANCELLED")
        self.assertEqual(self.sim.balance(self.request.buckets[0]), 30)
        with self.assertRaisesRegex(Rejected, "stale_generation"):
            self.sim.reserve("approved", self.request, NOW, CHECKS)
        other = intent("other")
        approve(self.sim, other, "new")
        self.sim.reserve("new", other, NOW, CHECKS)
        self.sim.revoke("new", NOW, actor="MANAGER")
        with self.assertRaises(Rejected):
            self.sim.simulate(other, NOW, CHECKS, "SUCCESS", actual=5, receipt="no")

    def test_unknown_retains_budget_and_never_redispatches(self):
        key = self.hold()
        self.sim.simulate(self.request, NOW, CHECKS, "UNKNOWN")
        self.sim.set_stop("all", True, NOW, actor="MANAGER", reason="reconcile")
        self.assertEqual(self.sim.balance(self.request.buckets[0]), 22)
        with self.assertRaises(Rejected):
            self.sim.simulate(self.request, NOW, CHECKS, "SUCCESS", actual=8, receipt="second")
        with self.assertRaises(Rejected):
            self.sim.reconcile(key, NOW, "SUCCESS", 8, None, actor="MANAGER")
        self.sim.reconcile(key, NOW, "SUCCESS", 6, "proof", actor="MANAGER")
        self.assertEqual(self.sim.balance(self.request.buckets[0]), 24)
        with self.assertRaises(Rejected):
            self.sim.reconcile(key, NOW, "SUCCESS", 6, "proof", actor="MANAGER")

    def test_failure_charge_and_receipt(self):
        key = self.hold()
        for cost, proof in [(9, "too_much"), (3, None), (-1, "refund")]:
            with self.assertRaises(Rejected):
                self.sim.simulate(self.request, NOW, CHECKS, "FAILURE", actual=cost, receipt=proof)
        self.assertEqual(self.sim._operation(key)["status"], "HELD")
        self.sim.simulate(self.request, NOW, CHECKS, "FAILURE", actual=2, receipt="fee")
        self.assertEqual(self.sim.balance(self.request.buckets[0]), 28)

    def test_audit_write_failure_is_atomic(self):
        approve(self.sim, self.request)
        self.db.execute("""CREATE TRIGGER unavailable BEFORE INSERT ON audit
                        BEGIN SELECT RAISE(ABORT,'unavailable'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.sim.reserve("approved", self.request, NOW, CHECKS)
        self.assertIsNone(self.sim._operation(self.request.key))
        self.assertTrue(all(self.sim.balance(b) == 30 for b in self.request.buckets))

    def test_backup_restore_and_stopped_state(self):
        key = self.hold()
        self.sim.simulate(self.request, NOW, CHECKS, "UNKNOWN")
        self.sim.set_stop("all", True, NOW, actor="MANAGER", reason="recovery")
        signature = verify_audit(self.db)
        with closing(open_local()) as restored:
            self.db.backup(restored)
            recovered = Simulator(restored)
            self.assertEqual(verify_audit(restored), signature)
            self.assertEqual(recovered._operation(key)["status"], "UNKNOWN")
            self.assertEqual(recovered.balance(self.request.buckets[0]), 22)
            with self.assertRaisesRegex(Rejected, "stopped"):
                approve(recovered, intent("later"), "later")

    def test_concurrent_reservations_across_connections(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "synthetic.sqlite"
            with closing(open_local(path)) as db:
                sim = Simulator(db)
                configure(sim, intent(), 100, 90)
                for name in ("first", "second"):
                    approve(sim, intent(name), name)
            barrier = Barrier(2)

            def attempt(name):
                with closing(open_local(path)) as db:
                    sim = Simulator(db)
                    barrier.wait(timeout=5)
                    try:
                        sim.reserve(name, intent(name), NOW, CHECKS)
                        return "HELD"
                    except Rejected as err:
                        return str(err)

            with ThreadPoolExecutor(max_workers=2) as pool:
                self.assertCountEqual(pool.map(attempt, ["first", "second"]), ["HELD", "over_limit"])
            with closing(open_local(path)) as db:
                sim = Simulator(db)
                self.assertTrue(all(sim.balance(b) == 2 for b in self.request.buckets))
                verify_audit(db)

    def test_restore_missing_stop_generation_fails_closed(self):
        approve(self.sim, self.request)
        self.sim.set_stop("all", True, NOW, actor="MANAGER", reason="maintenance")
        with closing(open_local()) as restored:
            self.db.backup(restored)
            restored.execute("DELETE FROM gates WHERE scope='all'")
            recovered = Simulator(restored)
            with self.assertRaisesRegex(Rejected, "gate_integrity"):
                recovered.reserve("approved", self.request, NOW, CHECKS)
            with self.assertRaisesRegex(Rejected, "gate_integrity"):
                approve(recovered, intent("later"), "later")
            with self.assertRaisesRegex(Rejected, "gate_integrity"):
                recovered.set_stop("all", False, NOW, actor="MANAGER", reason="restore")
            self.assertIsNone(recovered._operation(self.request.key))

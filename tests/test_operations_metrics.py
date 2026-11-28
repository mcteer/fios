"""Tariff boundaries never reprice authoritative usage."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from backend.enrollment import Rejected
from backend.job_ledger import JobLedger, encoded
from backend.operations import Operations


class OperationsMetricsTests(unittest.TestCase):
    def test_tariff_import_and_settlement_are_exact_and_idempotent(self):
        with TemporaryDirectory() as directory:
            now = [1000]
            path = Path(directory) / "jobs.sqlite"
            JobLedger.initialize(path)
            jobs = JobLedger(path, wall=lambda: now[0])
            jobs.migrate()
            operations = Operations(jobs)
            profile = "a" * 64
            first = dict(profile=profile, version="before", start=1001, currency="USD",
                         input="0.01", output="0.03")
            second = first | dict(version="after", start=1010, input="0.02")
            with self.assertRaisesRegex(Rejected, "forbidden"):
                operations.import_tariffs("user", "local-operator", [first, second])
            with self.assertRaisesRegex(Rejected, "invalid_tariffs"):
                operations.import_tariffs("admin", "local-operator", [first | {"input": "NaN"}])
            self.assertEqual(operations.import_tariffs("admin", "local-operator", [first, second]), 2)
            self.assertEqual(operations.import_tariffs("admin", "local-operator", [first]), 0)
            with self.assertRaisesRegex(Rejected, "tariff_conflict"):
                operations.import_tariffs("admin", "local-operator", [first | {"input": "0.05"}])
            count = {"input": {"kind": "measured", "value": 10},
                     "output": {"kind": "estimated", "value": 1}}
            with jobs.transaction() as db:
                before = operations.price(db, profile, count, 1000)
                current = operations.price(db, profile, count, 1009)
                after = operations.price(db, profile, count, 1010)
            self.assertIsNone(before)
            self.assertEqual((current["amount"], current["version"], current["partial"]),
                             ("0.10", "before", True))
            self.assertEqual((after["amount"], after["version"]), ("0.20", "after"))

    def test_rate_boundary_prices_survive_receipt_replay_after_restart(self):
        with TemporaryDirectory() as directory:
            now = [1000]
            path = Path(directory) / "jobs.sqlite"
            JobLedger.initialize(path)
            jobs = JobLedger(path, wall=lambda: now[0])
            jobs.migrate()
            operations = Operations(jobs)
            usd, eur = "a" * 64, "b" * 64
            first = dict(profile=usd, version="first", start=1001, currency="USD", input="0.01", output="0.00")
            second = first | dict(version="second", start=1010, input="0.02")
            european = first | dict(profile=eur, currency="EUR")
            self.assertEqual(operations.import_tariffs("admin", "local-operator", [first, second, european]), 3)
            counts = dict(input=dict(kind="measured", value=10), output=dict(kind="measured", value=0))
            recorded = []
            for at, profile in ((1000, usd), (1009, usd), (1010, usd), (1011, eur)):
                now[0] = at
                intent = encoded(dict(resource_class="inference", profile=profile))
                job = jobs.submit_intent("operator", jobs.context(), f"attempt-{at}", intent, 60)["id"]
                with jobs.transaction() as db:
                    db.execute("UPDATE jobs SET usage=? WHERE id=?", (encoded(counts), job))
                    operations.record_usage(db, jobs.owned(db, "operator", job), counts)
                    jobs.transition(db, job, "succeeded", "completed")
                recorded.append(job)

            before = operations.snapshot("admin")["usage"]
            self.assertEqual(before["unpriced_attempts"], 1)
            self.assertEqual(before["tokens"]["input"]["measured"], 40)
            actual = {(entry["version"], entry["currency"]): entry["amount"] for entry in before["costs"]}
            self.assertEqual(actual, {("first", "USD"): "0.10", ("second", "USD"): "0.20", ("first", "EUR"): "0.10"})

            now[0] = 1020
            restarted = JobLedger(path, wall=lambda: now[0])
            operations = Operations(restarted)
            with restarted.transaction() as db:
                for job in recorded:
                    operations.record_usage(db, restarted.owned(db, "operator", job), counts)
            self.assertEqual(operations.snapshot("admin")["usage"], before)

    def test_legacy_usage_remains_unpriced_without_a_receipt_timestamp(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "jobs.sqlite"
            JobLedger.initialize(path)
            jobs = JobLedger(path, wall=lambda: 1000)
            job = jobs.submit("operator", dict(incarnation=jobs.context(), key="legacy",
                                               profile="fake-single-v1", tokens=100, deadline=200))["id"]
            counts = dict(input=dict(kind="measured", value=40), output=dict(kind="estimated", value=8))
            with jobs.transaction() as db:
                db.execute("UPDATE jobs SET usage=? WHERE id=?", (encoded(counts), job))
                jobs.transition(db, job, "succeeded", "completed")
            jobs.migrate()
            usage = Operations(jobs).snapshot("admin")["usage"]
            self.assertEqual(usage["attempts"], 1)
            self.assertEqual(usage["unpriced_attempts"], 1)
            self.assertEqual(usage["costs"], [])
            self.assertEqual(usage["tokens"]["input"]["measured"], 40)
            self.assertEqual(usage["tokens"]["output"]["estimated"], 8)

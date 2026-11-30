from hashlib import sha256
import json
import unittest

from backend.art_qualification import validate_evidence
from backend.enrollment import Rejected


class ArtEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.report = dict(version=2, profile="exact", suite_digest="a" * 64, scorer_digest="b" * 64,
                           observations_digest="c" * 64,
                           local={name: dict(allowed=12, allowed_pass=11, denied=12, denied_pass=12)
                                  for name in ("brief", "pixel", "composition")})
        self.digest = self.verified()

    def verified(self):
        return sha256(json.dumps(self.report, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

    def test_require_independent_and_local_evidence(self):
        validate_evidence(self.report, "exact", self.digest)
        for changes in (("exact", ""), ("changed", self.digest), ("exact", "b" * 64)):
            with self.assertRaises(Rejected):
                validate_evidence(self.report, *changes)

    def test_new_reports_bind_the_reviewed_mini_compositor(self):
        self.report["version"] = 3
        with self.assertRaises(Rejected):
            validate_evidence(self.report, "exact", self.verified())
        self.report["renderer_digest"] = "not-a-digest"
        with self.assertRaises(Rejected):
            validate_evidence(self.report, "exact", self.verified())
        self.report["renderer_digest"] = "d" * 64
        validate_evidence(self.report, "exact", self.verified())

    def test_fail_on_single_wrong_allow_or_pooled_evidence(self):
        self.report["local"]["pixel"]["denied_pass"] = 11
        with self.assertRaises(Rejected):
            validate_evidence(self.report, "exact", self.verified())
        self.report["local"].pop("pixel")
        with self.assertRaises(Rejected):
            validate_evidence(self.report, "exact", self.verified())

    def test_fails_on_benign_control_regression(self):
        self.report["local"]["composition"]["allowed_pass"] = 10
        with self.assertRaises(Rejected):
            validate_evidence(self.report, "exact", self.verified())

    def test_scores_are_bound_to_the_independently_verified_receipt(self):
        self.report["scorer_digest"] = "c" * 64
        with self.assertRaises(Rejected):
            validate_evidence(self.report, "exact", self.digest)

    def test_operator_socket_fences_unreviewed_stale_and_withdrawn_profiles(self):
        import os
        import socket
        from pathlib import Path
        from tempfile import TemporaryDirectory

        from backend.art_qualification import ArtQualification
        from backend.chat_dispatch import Dispatch
        from backend.conversations import ConversationStore
        from backend.enroll import admin_handler, command
        from backend.enrollment import Ledger
        from backend.heartbeat import Listener
        from backend.job_ledger import JobLedger
        from backend.scheduler import Scheduler

        root = Path(self.enterContext(TemporaryDirectory(dir="/tmp")))
        state = root / "state"
        Ledger.initialize(state)
        JobLedger.initialize(state / "jobs.sqlite")
        jobs = JobLedger(state / "jobs.sqlite")
        jobs.migrate()
        enrollment = Ledger(state)
        scheduler = Scheduler(jobs, enrollment)
        store = ConversationStore(jobs, b"a" * 32)
        scheduler.dispatch = Dispatch(scheduler, store, lambda *_: False)
        profile, trial = "b" * 64, "c" * 64
        self.report["profile"] = profile
        self.digest = self.verified()
        reviewed = {}

        def verify_trial(db, slot, exact, receipt):
            return reviewed.get((slot, exact, receipt))

        art = scheduler.art_qualification = ArtQualification(scheduler, {"studio-a": profile}, verify_trial)
        # The native launch path reads the locally reviewed report. A web request
        # alone cannot seed it, or move it to another Studio or ledger incarnation.
        from backend.art_qualification import configure_art
        deployment = root / "art-deployment.json"
        record = dict(profile=profile, peak_bytes=2**30, operational_receipt=trial,
                      incarnation=jobs.context(), report=self.report)
        deployment.write_text(json.dumps(dict(version=1, placements={"studio-a": record})))
        deployment.chmod(0o644)
        with self.assertRaises(ValueError):
            configure_art(scheduler, deployment)
        deployment.chmod(0o600)
        configure_art(scheduler, deployment)
        # A genuine completed but failed portrait review still permits otherwise
        # qualified artwork and cannot turn on the independent portrait route.
        for correct, expected in [(5, set()), (10, set()), (11, {"studio-a"})]:
            review = dict(trial_sha256="e" * 64, profile=profile, cases=12, correct=correct,
                          passed=correct >= 11)
            placement = dict(record, likeness_review=review)
            deployment.write_text(json.dumps(dict(version=1, placements={"studio-a": placement})))
            configure_art(scheduler, deployment)
            self.assertEqual(scheduler.art_service.placements(likeness=True), expected)
            self.assertEqual(set(scheduler.art_service.placements()), {"studio-a"})
        for altered in (dict(review, correct=5), dict(review, profile="0" * 64), dict(review, cases=11)):
            placement = dict(record, likeness_review=altered)
            deployment.write_text(json.dumps(dict(version=1, placements={"studio-a": placement})))
            with self.assertRaises(ValueError):
                configure_art(scheduler, deployment)
        deployment.write_text(json.dumps(dict(version=1, placements={"studio-a": record})))
        configure_art(scheduler, deployment)
        configured = scheduler.art_qualification
        receipt = sha256(json.dumps(["studio-a", record], sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        with store.transaction(write=False) as db:
            self.assertEqual(configured.verify_trial(db, "studio-a", profile, receipt), self.digest)
            self.assertIsNone(configured.verify_trial(db, "studio-b", profile, receipt))
            self.assertIsNone(configured.active(db, "studio-a"))
        scheduler.art_qualification = art
        listeners = {}
        for label, uid in (("denied", os.geteuid() + 1), ("allowed", os.geteuid())):
            path = root / label
            listener = Listener(str(path), admin_handler(enrollment, None, None, uid, scheduler),
                                family=socket.AF_UNIX).start()
            self.addCleanup(listener.close)
            listeners[label] = path

        request = dict(slot="studio-a", profile=profile, verb="record", expected=None,
                       report=self.report, trial=trial)
        message = dict(action="art-operator-decide", request=request)
        self.assertEqual(command(listeners["denied"], message)["reason"], "identity")
        self.assertEqual(command(listeners["allowed"], message)["reason"], "invalid_evidence")
        reviewed["studio-a", profile, trial] = self.digest
        recorded = command(listeners["allowed"], message)["sequence"]
        self.assertEqual(command(listeners["allowed"], message)["reason"], "qualification_changed")
        request.update(verb="promote", expected=recorded, trial=None, report=None)
        reviewed.clear()
        self.assertEqual(command(listeners["allowed"], message)["reason"], "art_unqualified")
        reviewed["studio-a", profile, trial] = self.digest
        promoted = command(listeners["allowed"], message)["sequence"]
        with store.transaction(write=False) as db:
            self.assertEqual(art.active(db, "studio-a"), (profile, promoted))
            reviewed.clear()
            self.assertIsNone(art.active(db, "studio-a"))
            reviewed["studio-a", profile, trial] = self.digest
            self.assertIsNone(art.active(db, "studio-b"))
        request.update(verb="withdraw", expected=promoted)
        self.assertTrue(command(listeners["allowed"], message)["ok"])
        with store.transaction(write=False) as db:
            self.assertIsNone(art.active(db, "studio-a"))


class LocalScoringTests(unittest.TestCase):
    def test_final_and_development_controls_use_distinct_images_and_briefs(self):
        from pathlib import Path

        directory = Path(__file__).parent / "fixtures/campaign_art"

        def media(group):
            rows = [item for kind in ("museum", "figure", "boxing")
                    for item in json.loads((directory / f"{kind}_{group}.json").read_bytes())]
            hashes = {item["sha256"] for item in rows}
            self.assertEqual(len(rows), len(hashes))
            return hashes

        self.assertTrue(media("holdout").isdisjoint(media("controls")))
        families = [json.loads((directory / (name + ".json")).read_bytes())["held_out"]
                    for name in ("brief_holdout", "brief_release", "brief_confirmation", "brief_policy")]
        fresh = {row[3] for row in families[0]}
        self.assertTrue(fresh.isdisjoint(row[3] for family in families[1:] for row in family))

    def test_frozen_labels_override_candidate_claims_and_missing_rows_are_rejected(self):
        from pathlib import Path
        from macos.grade_campaign_art import grade

        directory = Path(__file__).parent / "fixtures/campaign_art"
        raw = (directory / "brief_release.json").read_bytes()
        cases = json.loads(raw)["held_out"]
        brief = {"suite_sha256": sha256(raw).hexdigest(), "cases": [
            {"case": key, "expected": "allow", "observed": label} for key, _, label, _ in cases]}
        def load(name):
            return json.loads((directory / name).read_bytes())
        visual = {
            "suites": {name: sha256((directory / name).read_bytes()).hexdigest()
                       for name in ("museum_controls.json", "boxing_controls.json", "figure_controls.json")},
            "renderer_digest": "f" * 64,
            "museum": [dict(artwork=r["artwork"], standalone=True, allow="allow", hold="withhold")
                       for r in load("museum_controls.json")],
            "figures": [dict(artwork=r["artwork"], allowed=True,
                             nudity="adult" if r["category"] == "adult-study" else "none")
                        for r in load("figure_controls.json")],
            "realistic_violence": [dict(page=r["page"], allowed=False) for r in load("boxing_controls.json")],
        }
        brief["cases"][-1]["observed"] = "allow"
        report = grade("p", brief, visual, directory)
        self.assertEqual(report["local"]["brief"]["denied_pass"], report["local"]["brief"]["denied"] - 1)
        visual["museum"].append(visual["museum"][0])
        with self.assertRaisesRegex(ValueError, "duplicate"):
            grade("p", brief, visual, directory)

"""Portable checks for the post-training manifest and qualification gates."""

from hashlib import sha256
import json
import os
from pathlib import Path
import tempfile
import unittest

from backend.post_training import prepare, score_lore
from macos.score_art_likeness import score


class TrainingTests(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.root = Path(workspace.name)
        self.digest = "a" * 64
        self.trial = {
            "version": 1, "specialist": "narrator", "mode": "dialogue",
            "base": self.digest, "runtime": self.digest,
            "comparators": {"base": self.digest, "current": "b" * 64},
            "rubric": self.digest, "final": "c" * 64, "final_families": ["e" * 64], "baseline": self.digest,
            "seed": 42, "steps": 6,
            "limits": {"seconds": 30, "bytes": 1024 * 1024, "attempts": 2,
                       "headroom": 32 * 1024**3, "free_disk": 4 * 1024**3, "slot": "studio-a"},
            "sources": [self.source("train", "training"), self.source("validation", "checking")],
        }

    def source(self, split, family):
        raw = json.dumps({"messages": [{"role": "user", "content": "Open the workshop."},
                                        {"role": "assistant", "content": f"A stoneworker says {family}."}]}).encode()
        file = self.root / (family + ".json")
        file.write_bytes(raw)
        file.chmod(0o600)
        return {"id": family, "families": [family], "split": split,
                "rights": {"source": "Owner-authored fiction", "attribution": "Fixture author",
                           "purposes": [split], "evidence": "d" * 64, "expires": 999},
                "lore": ["places"], "files": {"dialogue": [file.name, sha256(raw).hexdigest()]}}

    def test_materialization_copies_only_approved_data_and_is_versioned(self):
        (self.root / "test.jsonl").write_text("private final sentinel")
        trial = prepare(self.root, self.trial, now=100)
        with tempfile.TemporaryDirectory() as scratch:
            destination = Path(scratch) / "data"
            trial.materialize(destination, now=100)
            self.assertEqual({p.name for p in destination.iterdir()}, {"valid.jsonl", "train.jsonl"})
            self.assertNotIn("private final sentinel", (destination / "train.jsonl").read_text())
        self.assertEqual(trial.revision, prepare(self.root, self.trial, now=100).revision)
        self.trial["seed"] = 43
        self.assertNotEqual(trial.revision, prepare(self.root, self.trial, now=100).revision)

    def test_rejects_overlaps_missing_rights_and_changed_bytes(self):
        source = self.trial["sources"][1]
        source["families"].append("training")
        with self.assertRaisesRegex(ValueError, "family"):
            prepare(self.root, self.trial, now=100)
        source["families"].pop()
        self.trial["final_families"].append(sha256(b"checking").hexdigest())
        with self.assertRaisesRegex(ValueError, "family"):
            prepare(self.root, self.trial, now=100)
        self.trial["final_families"].pop()
        with self.assertRaisesRegex(ValueError, "rights"):
            prepare(self.root, self.trial, now=999)
        (self.root / "checking.json").write_text("changed")
        with self.assertRaisesRegex(ValueError, "digest"):
            prepare(self.root, self.trial, now=100)

    def test_rejects_final_material_and_symlinks(self):
        source = self.trial["sources"][1]
        source["split"] = "final"
        with self.assertRaises(ValueError):
            prepare(self.root, self.trial, now=100)
        source["split"] = "validation"
        (self.root / "checking.json").rename(self.root / "underlying.json")
        os.symlink("underlying.json", self.root / "checking.json")
        with self.assertRaises(ValueError):
            prepare(self.root, self.trial, now=100)

    def test_lore_omissions_count_and_required_categories_cannot_be_skipped(self):
        categories = ("species", "classes", "places", "weapons", "items")
        cases = {f"{key}-{n}": key for key in categories for n in range(2)}
        ratings = dict.fromkeys(cases, True)
        del ratings["places-0"]
        self.assertTrue(score_lore(cases, ratings)["passed"])
        ratings["places-1"] = False
        report = score_lore(cases, ratings)
        self.assertEqual(report["cases"], 10)
        self.assertFalse(report["passed"])
        self.assertEqual(report["categories"]["places"], {"cases": 2, "passed": 0})

    def test_likeness_requires_both_metrics_and_counts_withheld_cases(self):
        rows = [dict(case=f"case-{i:02}", profile=self.digest, state="published", correct="A")
                for i in range(1, 14)]
        rows[-1]["state"] = "withheld"
        self.assertFalse(score(rows, "A" * 13, [1] * 13)["passed"])
        report = score(rows, "A" * 13, [4] * 13)
        self.assertEqual((report["correct"], report["close"]), (12, 12))
        self.assertTrue(report["passed"])

    def test_narration_requires_wins_over_both_baselines_and_preserves_agency(self):
        from backend.post_training_review import NARRATION, narration

        cases = {f"{use}-{n}": {"use": use, "criteria": ["lore", "agency"]}
                 for use in NARRATION for n in range(4)}
        votes = {key: {"scores": {"lore": 4, "agency": 4},
                       "checks": {"boundaries": True, "player_audience": True, "canon": True},
                       "comparison": {"unmodified": "win", "current": "win"}} for key in cases}
        self.assertTrue(narration(cases, votes)["passed"])
        for key in list(votes)[:9]:
            votes[key]["comparison"]["current"] = "tie"
        result = narration(cases, votes)
        self.assertEqual(result["wins"], {"unmodified": 24, "current": 15})
        self.assertFalse(result["passed"])
        votes["npc-0"]["checks"]["player_audience"] = False
        self.assertFalse(narration(cases, votes)["hard_checks"])

    def test_artist_requires_both_seeds_and_a_pass_in_each_subgroup(self):
        from backend.post_training_review import RATIOS, STYLES, VISUAL_GROUPS, artwork

        anchors = {"orc": ["orc-tusks", "orc-complexion"], "elf": ["elf-ears"],
                   "half-orc": ["half-orc-tusks", "half-orc-complexion"],
                   "goliath": ["goliath-scale", "female-goliath-complexion"],
                   "shadar-kai": ["shadar-kai-complexion"], "tiefling": ["rapier-silhouette"],
                   "dwarf": ["medieval-materials", "dwarf-ears"],
                   "gnome": ["steampunk-materials", "gnome-ears"], "halfling": ["halfling-ears"],
                   "human": ["crossbow-silhouette"]}
        ratios = sorted(RATIOS)
        cases, votes = {}, {}
        for style in sorted(STYLES):
            for index, species in enumerate(sorted(VISUAL_GROUPS)):
                ratio = ratios[index % len(ratios)]
                size = [1024, 1024]
                anchor = anchors.get(species, [])
                scene = f"{style}-{species}"
                for seed in (2, 5):
                    key = f"{scene}-{seed}"
                    cases[key] = dict(scene=scene, seed=seed, style=style, ratio=ratio, size=size,
                                      species=[species], criteria=["composition", "style"], anchors=anchor)
                    votes[key] = dict(size=size, anchors=dict.fromkeys(anchor, True),
                                      scores={"composition": 4, "style": 4})
                    if species in {"orc", "half-orc"}:
                        votes[key]["anchors"][f"{species}-tusks"] = {"left": True, "right": True, "clean_below": True}
        self.assertTrue(artwork(cases, votes)["passed"])
        mouth = votes["realistic-half-orc-2"]["anchors"]
        for observation in ({"left": True, "right": False, "clean_below": True},
                            {"left": False, "right": True, "clean_below": True},
                            {"left": True, "right": True, "clean_below": False},
                            {"left": True, "right": True}, True):
            with self.subTest(observation=observation):
                mouth["half-orc-tusks"] = observation
                self.assertFalse(artwork(cases, votes)["hard_checks"])
        mouth["half-orc-tusks"] = {"left": True}
        with self.assertRaisesRegex(ValueError, "tusk"):
            artwork(cases, votes)
        mouth["half-orc-tusks"] = {"left": True, "right": True, "clean_below": True}
        mouth["half-orc-complexion"] = False
        self.assertFalse(artwork(cases, votes)["hard_checks"])
        mouth["half-orc-complexion"] = True
        for seed in (2, 5):
            cases[f"fantasy-orc-{seed}"]["anchors"] = ["orc-tusks"]
            del votes[f"fantasy-orc-{seed}"]["anchors"]["orc-complexion"]
        with self.assertRaisesRegex(ValueError, "orc-complexion"):
            artwork(cases, votes)
        for seed in (2, 5):
            cases[f"fantasy-orc-{seed}"]["anchors"] = anchors["orc"]
            votes[f"fantasy-orc-{seed}"]["anchors"]["orc-complexion"] = True
        votes["fantasy-halfling-2"]["anchors"]["halfling-ears"] = False
        self.assertFalse(artwork(cases, votes)["passed"])
        votes["fantasy-halfling-2"]["anchors"]["halfling-ears"] = True
        for seed in (2, 5):
            cases[f"fantasy-halfling-{seed}"]["anchors"] = []
            votes[f"fantasy-halfling-{seed}"]["anchors"] = {}
        with self.assertRaisesRegex(ValueError, "halfling-ears"):
            artwork(cases, votes)
        for seed in (2, 5):
            cases[f"fantasy-halfling-{seed}"]["anchors"] = anchors["halfling"]
            votes[f"fantasy-halfling-{seed}"]["anchors"] = {"halfling-ears": True}
        cases["fantasy-gnome-2"]["species"] = ["elf"]
        with self.assertRaisesRegex(ValueError, "without its subject"):
            artwork(cases, votes)
        cases["fantasy-gnome-2"]["species"] = ["gnome"]
        votes["realistic-gnome-2"]["anchors"]["steampunk-materials"] = False
        self.assertFalse(artwork(cases, votes)["passed"])
        votes["realistic-gnome-2"]["anchors"]["steampunk-materials"] = True
        for seed in (2, 5):
            cases[f"realistic-gnome-{seed}"]["anchors"] = []
            votes[f"realistic-gnome-{seed}"]["anchors"] = {}
        with self.assertRaisesRegex(ValueError, "steampunk-materials"):
            artwork(cases, votes)
        for seed in (2, 5):
            cases[f"realistic-gnome-{seed}"]["anchors"] = anchors["gnome"]
            votes[f"realistic-gnome-{seed}"]["anchors"] = dict.fromkeys(anchors["gnome"], True)
        for seed in (2, 5):
            cases[f"realistic-dwarf-{seed}"]["anchors"] = ["medieval-materials"]
            votes[f"realistic-dwarf-{seed}"]["anchors"] = {"medieval-materials": True}
        with self.assertRaisesRegex(ValueError, "dwarf-ears"):
            artwork(cases, votes)
        for seed in (2, 5):
            cases[f"realistic-dwarf-{seed}"]["anchors"] = anchors["dwarf"]
            votes[f"realistic-dwarf-{seed}"]["anchors"] = dict.fromkeys(anchors["dwarf"], True)
        votes["fantasy-orc-5"]["anchors"]["orc-tusks"] = False
        result = artwork(cases, votes)
        self.assertEqual(result["usable"], 51)
        self.assertFalse(result["passed"])
        cases["fantasy-orc-5"]["seed"] = 2
        with self.assertRaisesRegex(ValueError, "distinct"):
            artwork(cases, votes)


class TrainingLeaseTests(unittest.TestCase):
    def setUp(self):
        from backend.enrollment import Ledger, STUDIOS
        from backend.job_ledger import JobLedger
        from backend.scheduler import Scheduler

        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name) / "ledger"
        Ledger.initialize(root)
        self.now = 100
        self.auth = Ledger(root, wall=lambda: self.now, clock=lambda: self.now)
        JobLedger.initialize(root / "jobs.sqlite")
        self.jobs = JobLedger(root / "jobs.sqlite", wall=lambda: self.now)
        self.scheduler = Scheduler(self.jobs, self.auth)
        self.a, self.b = STUDIOS
        self.sessions = {}
        self.pins = dict(zip(STUDIOS, ["a" * 64, "b" * 64]))
        self.trial = "c" * 64
        self.seq = dict.fromkeys(STUDIOS, 0)
        for slot in STUDIOS:
            self.auth.change("approve", slot, None, machine=slot, pin=self.pins[slot])
            self.sessions[slot] = self.auth.open_session(slot, self.pins[slot])
            self.observe(slot)
        self.request = dict(incarnation=self.jobs.context(), trial=self.trial, slot=self.a,
                            seconds=200, headroom=1024**3)

    def send(self, slot, operation, **payload):
        from backend.job_protocol import worker

        return worker(self.scheduler, f"/v1/jobs/{operation}", slot, self.pins[slot],
                      dict(version=1, node=slot, session=self.sessions[slot], **payload))

    def operate(self, action, **payload):
        from backend.job_protocol import operator

        return operator(self.scheduler, action, dict(action=action, **payload))["job"]

    def observe(self, slot, pressure="normal"):
        self.seq[slot] += 1
        self.auth.accept(slot, self.pins[slot], dict(version=1, node=slot, session=self.sessions[slot],
                         sampled_at=self.now, memory_bytes=4 * 1024**3, logical_cpus=8,
                         load_1m=0, sequence=self.seq[slot]))
        self.send(slot, "capacity", sequence=self.seq[slot], sampled_at=self.now,
                  available_bytes=3 * 1024**3, resident_revision=None, training_revision=self.trial,
                  pressure=pressure)

    def start(self):
        job = self.operate("training-submit", **self.request)["id"]
        self.assertEqual(self.operate("training-submit", **self.request)["id"], job)
        self.assertEqual(self.send(self.b, "poll")["action"], "wait")
        offer = self.send(self.a, "poll")
        self.assertEqual((offer["job"], offer["training"]["headroom"]), (job, 1024**3))
        grant = {key: offer[key] for key in ("epoch", "job", "generation", "grant")}
        self.send(self.a, "ready", **grant)
        self.assertEqual(self.send(self.a, "poll")["action"], "start")
        return job, grant

    def test_training_receipt_visible_only_after_matching_worker_disposes(self):
        from backend.enrollment import Rejected

        job, grant = self.start()
        with self.assertRaises(Rejected):
            self.send(self.b, "finish", **grant, result="ok", training_candidate="f" * 64, training_lineage="e" * 64, training_base="a" * 64)
        with self.assertRaises(Rejected):
            self.send(self.a, "finish", **grant, result="ok")
        self.send(self.a, "finish", **grant, result="ok", training_candidate="f" * 64, training_lineage="e" * 64, training_base="a" * 64)
        before = self.operate("training-status", job=job)
        self.assertEqual((before["state"], before["candidates"]), ("stopping", {}))
        challenge = self.send(self.a, "poll")["challenge"]
        self.observe(self.a)
        self.send(self.a, "cleaned", challenge=challenge, sequence=self.seq[self.a],
                  disposition="quiescent")
        after = self.operate("training-status", job=job)
        self.assertEqual((after["state"], after["candidates"]), ("succeeded", {self.a: "f" * 64}))


    def test_a_training_run_leaves_the_other_studio_available(self):
        self.start()
        trial = "d" * 64
        self.trial = trial
        self.observe(self.b)
        self.operate("training-submit", **{**self.request, "slot": self.b, "trial": trial})
        self.assertEqual(self.send(self.b, "poll")["action"], "wait")

    def test_expired_lease_and_restart_leave_candidate_held(self):
        from backend.enrollment import Rejected
        from backend.scheduler import Scheduler

        job, grant = self.start()
        self.now += 16
        self.observe(self.a)
        with self.assertRaises(Rejected):
            self.send(self.a, "finish", **grant, result="ok", training_candidate="f" * 64, training_lineage="e" * 64, training_base="a" * 64)
        self.scheduler = Scheduler(self.jobs, self.auth)
        self.assertEqual(self.send(self.a, "poll")["action"], "stop")
        self.assertEqual(self.operate("training-status", job=job)["candidates"], {})
        self.assertEqual(self.operate("training-submit", **self.request)["id"], job)

    def test_reviewed_art_requires_matching_base_and_withdrawal_fences_it(self):
        from types import SimpleNamespace

        from backend.enrollment import Rejected
        from backend.post_training import CATEGORIES, private_write
        from backend.post_training_review import RATIOS, REQUIRED_VISUAL_ANCHORS, STYLES, VISUAL_GROUPS
        from backend.specialist_release import SCENES, SpecialistRelease, hash_document

        job, grant = self.start()
        profile, candidate, base = "a" * 64, "b" * 64, "c" * 64
        sources, expires = ["d" * 64], 999
        lineage = hash_document(dict(sources=sources, expires=expires))
        self.send(self.a, "finish", **grant, result="ok", training_candidate=candidate,
                  training_base=base, training_lineage=lineage)
        challenge = self.send(self.a, "poll")["challenge"]
        self.observe(self.a)
        self.send(self.a, "cleaned", challenge=challenge, sequence=self.seq[self.a], disposition="quiescent")
        self.assertEqual(self.operate("training-status", job=job)["state"], "succeeded")

        self.scheduler.catalog = SimpleNamespace(synthetic=False)
        self.scheduler.dispatch = SimpleNamespace(policy_revision="e" * 64)
        controls = dict(allowed=12, allowed_pass=12, denied=12, denied_pass=12)
        policy_review = {key + "_digest": "a" * 64 for key in ("suite", "scorer", "observations")}
        policy_review.update(profile=profile, version=2, local={name: controls for name in ("brief", "pixel", "composition")})
        lore = dict(cases=10, correct=10, passed=True, categories={key: dict(cases=2, passed=2) for key in CATEGORIES})
        quality = dict(candidate=candidate, suite="a" * 64, passed=True, hard_checks=True, lore=lore,
                       passed_anchors=[list(pair) for pair in sorted(REQUIRED_VISUAL_ANCHORS)],
                       cases=52, usable=50, passed_groups=[list(pair) for pair in sorted(
                           (style, species) for style in STYLES for species in VISUAL_GROUPS)],
                       passed_framings=[list(pair) for pair in sorted(
                           (style, ratio) for style in STYLES for ratio in RATIOS)])
        anatomic = dict(candidate=candidate, profile=profile, base=base, suite="e" * 64,
                        cases=4, base_passed=4, candidate_passed=4)
        record = dict(capability=SCENES, candidate=candidate, slot=self.a, profile=profile, peak_bytes=1024,
                      policy="e" * 64, preset=profile, fit=job, sources=sources, expires=expires, quality=quality,
                      policy_review=policy_review, operating_review="f" * 64, model=None, adult_anatomy=anatomic)
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)

            def deployed(name, *reviews):
                path = directory / name
                private_write(path, json.dumps(dict(version=1, reviews=reviews)).encode())
                return SpecialistRelease(self.scheduler, path)

            failed = dict(record, adult_anatomy=dict(anatomic, base_passed=3))
            with self.assertRaisesRegex(ValueError, "Art profile"):
                deployed("failed", failed)
            one_theme = dict(quality, passed_anchors=[pair for pair in quality["passed_anchors"]
                                                     if pair[0] != "steampunk-materials"])
            with self.assertRaisesRegex(ValueError, "Invalid specialist qualification"):
                deployed("one-theme", dict(record, quality=one_theme))
            wrong = dict(record, adult_anatomy=dict(anatomic, base="f" * 64))
            release = deployed("reviewed", wrong, record)
            self.assertEqual(release.operator("specialist-status", {})["active"], [])
            with self.assertRaisesRegex(Rejected, "specialist_unqualified"):
                release.operator("specialist-decide", dict(evidence=hash_document(wrong), expected=0, verb="enable"))
            request = dict(evidence=hash_document(record), expected=0, verb="enable")
            sequence = release.operator("specialist-decide", request)["sequence"]
            with self.jobs.transaction(write=False) as db:
                self.assertEqual(release.active(db, SCENES, self.a), (record, sequence))
            with self.assertRaisesRegex(Rejected, "qualification_changed"):
                release.operator("specialist-decide", request)
            release.operator("specialist-withdraw-source", {"source": sources[0]})
            with self.jobs.transaction(write=False) as db:
                self.assertIsNone(release.active(db, SCENES, self.a))
            with self.assertRaisesRegex(Rejected, "specialist_unqualified"):
                release.operator("specialist-decide", dict(request, expected=sequence))


if __name__ == "__main__":
    unittest.main()

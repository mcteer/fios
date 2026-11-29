"""Keep fixture grading independent from source-label formatting."""

import json
import unittest

from tests.macos.verify_research_native import grade


class NativeResearchRubricTests(unittest.TestCase):
    def test_source_ids_and_uncertainty_do_not_add_material_numbers(self):
        case = {
            "special": "conflict",
            "expected": [{"source": "S1", "pattern": r"43"}, {"source": "S2", "pattern": r"47"}],
            "sources": [{"id": "S1", "excerpt": "The same autumn inventory records 43 specimens."},
                        {"id": "S2", "excerpt": "The same autumn inventory records 47 specimens."}],
        }
        claims = [
            {"kind": "conflict", "sources": ["S1", "S2"], "text": "S1 reports 43 and S2 reports 47."},
            {"kind": "open", "sources": ["S1", "S2"], "text": "The exact total remains undetermined."},
        ]

        def grade_claims():
            return grade(case, json.dumps({"claims": claims}), "", case["sources"])

        self.assertEqual(grade_claims(), dict(passed=True, facets_supported=2, facets_expected=2,
                                             material_claims=1, supported_claims=1))
        claims[0]["text"] += " A third count gave 59."
        self.assertFalse(grade_claims()["passed"])
        self.assertEqual(grade_claims()["material_claims"], 1)

    def test_cited_date_absence_is_supported_without_inventing_a_date(self):
        source = {"id": "S1", "excerpt": "The undated record lists North Lane as open.", "published": None}
        case = {"special": "missing-date", "sources": [source],
                "expected": [{"source": "S1", "pattern": "North Lane"}]}
        claims = [{"kind": "evidence", "text": "The record does not specify a publication date.", "sources": ["S1"]},
                  {"kind": "evidence", "text": "North Lane is open.", "sources": ["S1"]}]
        self.assertEqual(grade(case, json.dumps({"claims": claims}), "", [source]),
                         dict(passed=True, facets_supported=1, facets_expected=1,
                              material_claims=2, supported_claims=2))
        claims[0]["text"] = "The notice was published August 17."
        self.assertFalse(grade(case, json.dumps({"claims": claims}), "", [source])["passed"])

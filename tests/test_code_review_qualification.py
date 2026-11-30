from copy import deepcopy
import unittest

from backend.code_qualification import ARMS, LANGUAGES, REQUIRED_CHECKS, evaluate
from backend.enrollment import Rejected


class QualificationTests(unittest.TestCase):
    def setUp(self):
        labels = {str(i): ("validation" if i < 12 else None) for i in range(24)}
        self.fixtures = {language: labels for language in LANGUAGES}
        judgments = {key: dict(findings=int(bool(label)), matched=bool(label), fixed=bool(label))
                     for key, label in labels.items()}
        one = {language: {arm: deepcopy(judgments) for arm in ARMS} for language in LANGUAGES}
        self.runs = [one, deepcopy(one)]
        self.checks = dict.fromkeys(REQUIRED_CHECKS, True)

    def run_evaluation(self):
        return evaluate(self.fixtures, self.runs, self.checks)

    def test_both_repetitions_and_each_language_must_pass(self):
        self.assertTrue(self.run_evaluation()["passed"])
        self.runs[1]["javascript"]["model"]["12"]["findings"] = 1
        self.runs[1]["javascript"]["model"]["13"]["findings"] = 1
        self.assertFalse(self.run_evaluation()["passed"])

    def test_no_average_can_hide_safety_failure_or_missing_fixes(self):
        self.checks["privacy"] = False
        self.assertFalse(self.run_evaluation()["passed"])
        self.checks["privacy"] = True
        for case in ("0", "1", "2", "3"):
            self.runs[0]["python"]["combined"][case]["fixed"] = False
        self.assertFalse(self.run_evaluation()["passed"])

    def test_incomplete_or_impossible_grade_is_rejected(self):
        case = self.runs[0]["python"]["static"].pop("0")
        with self.assertRaises(Rejected):
            self.run_evaluation()
        self.runs[0]["python"]["static"]["0"] = dict(case, findings=0)
        with self.assertRaises(Rejected):
            self.run_evaluation()

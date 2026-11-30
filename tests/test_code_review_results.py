import json
import unittest

from agent.code_review import ReviewOutputError, findings, merge


class ReviewOutputTests(unittest.TestCase):
    def record(self, **overrides):
        return dict({
            "class": "input-validation", "severity": "medium", "first": 2, "last": 2,
            "risk": "The value can be outside the supported range.",
            "correction": "Check the value against the documented range.",
            "regression": "Check the upper and lower bounds.",
        }, **overrides)

    def test_exact_lines_and_combined_attribution_for_both_languages(self):
        for source in ("def size(value):\n    return value\n", "function size(value) {\nreturn value;\n}"):
            with self.subTest(source=source):
                static = findings([self.record(severity="high")], source, "static")
                model = findings(json.dumps([self.record(first=1, last=2)]), source, "model")
                report = merge(static, model)
                self.assertEqual(report["findings"][0]["origin"], "both")
                self.assertEqual(report["findings"][0]["first"], 1)
                self.assertEqual(report["findings"][0]["last"], 2)
                self.assertEqual(report["findings"][0]["severity"], "high")
                self.assertFalse(report["partial"])

    def test_empty_findings_and_bounded_partial_results(self):
        self.assertEqual(merge([], []), {"findings": [], "partial": False})
        records = [self.record(first=i, last=i) for i in range(1, 18)]
        report = merge(findings(records, "x\n" * 17, "static"), [])
        self.assertEqual(len(report["findings"]), 16)
        self.assertTrue(report["partial"])

    def test_malformed_and_out_of_range_reports_fail_closed(self):
        invalid = [
            "[] trailing", '[{"first":1,"first":2}]', " " * (16 * 1024 + 1),
            json.dumps([self.record(first=True)]), json.dumps([self.record(last=3)]),
            json.dumps([self.record(action="run")]), json.dumps([self.record(risk="\x00")]),
        ]
        for answer in invalid:
            with self.subTest(answer=answer[:80]), self.assertRaises(ReviewOutputError):
                findings(answer, "source\nmore\n", "model")

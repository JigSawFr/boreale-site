"""tools/check_lighthouse.py: scores, thresholds, the report. Lighthouse and the network are not run."""

import importlib.util
import unittest
from pathlib import Path

SPEC = importlib.util.spec_from_file_location("check_lighthouse", Path(__file__).resolve().parent.parent / "tools" / "check_lighthouse.py")
lh = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(lh)


def lhr(**scores):
    return {"categories": {c: {"score": scores.get(c.replace("-", "_"), 1.0), "auditRefs": [{"id": f"{c}-a", "weight": 1}]}
                           for c in lh.CATEGORIES},
            "audits": {f"{c}-a": {"score": scores.get(c.replace("-", "_"), 1.0), "title": f"{c} audit"} for c in lh.CATEGORIES}}


class ScoresTest(unittest.TestCase):
    def test_scores_are_percentages_and_a_missing_one_is_none(self):
        data = lhr(performance=0.774)
        data["categories"]["seo"]["score"] = None
        self.assertEqual(lh.scores(data), {"performance": 77, "accessibility": 100, "best-practices": 100, "seo": None})

    def test_below_names_the_categories_under_their_threshold(self):
        found = {"performance": 59, "accessibility": 100, "best-practices": 94, "seo": None}
        self.assertEqual(lh.below(found, lh.THRESHOLDS["phone"]), ["performance", "best-practices", "seo"])

    def test_the_better_of_two_runs_is_kept(self):
        a, b = lhr(performance=0.5), lhr(performance=0.8)
        self.assertIs(lh.best(a, b), b)
        self.assertIs(lh.best(b, a), b)

    def test_worst_audits_are_the_failed_ones(self):
        self.assertEqual(lh.worst_audits(lhr(seo=0.5), "seo"), ["seo audit (`seo-a`)"])
        self.assertEqual(lh.worst_audits(lhr(), "seo"), [])


class ReportTest(unittest.TestCase):
    def result(self, form, scores, error=""):
        under = lh.below(scores, lh.THRESHOLDS[form]) if scores else []
        return {"key": "atlas", "url": "https://atlas.boreale.dev/", "form": form, "scores": scores, "error": error,
                "under": under, "worst": {c: ["x"] for c in under}}

    def test_a_good_site_has_no_problem(self):
        good = {c: 100 for c in lh.CATEGORIES}
        report, problems = lh.render([self.result("phone", good), self.result("desktop", good)], lh.THRESHOLDS)
        self.assertEqual(problems, [])
        self.assertIn("None.", report)

    def test_a_low_score_and_a_page_not_measured_are_problems(self):
        low = {**{c: 100 for c in lh.CATEGORIES}, "accessibility": 80}
        report, problems = lh.render([self.result("phone", low), self.result("desktop", {}, "timeout")], lh.THRESHOLDS)
        self.assertEqual(len(problems), 2)
        self.assertIn("80 ⚠", report)
        self.assertIn("not measured", problems[1])

    def test_the_command_has_the_desktop_preset_only_for_desktop(self):
        self.assertIn("--preset=desktop", lh.command("lighthouse", "https://x/", "desktop", Path("o.json")))
        self.assertNotIn("--preset=desktop", lh.command("lighthouse", "https://x/", "phone", Path("o.json")))


if __name__ == "__main__":
    unittest.main()

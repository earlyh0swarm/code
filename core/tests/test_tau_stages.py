"""rules.md §1.6: a product stage (e.g. band powers) may omit tau; an H0 analysis may not (overnight seed run)."""
import unittest

from core import validate


class TauForStages(unittest.TestCase):
    def errs(self, quantity):
        return validate._tau_rule({"cmb": {"spectra": ["TT"]}}, "/knobs", False, None,
                                  stage=quantity.startswith("product:"))

    def test_stage_may_omit_tau(self):
        self.assertEqual(self.errs("product:cmb-bandpowers"), [])

    def test_h0_analysis_needs_tau(self):
        self.assertEqual([e["code"] for e in self.errs("H0")], ["knobs_missing_block"])

    def test_stage_tau_if_given_is_still_judged(self):
        e = validate._tau_rule({"cmb": {"tau": "lowl_EE_official"}}, "/knobs", False, None, stage=True)
        self.assertEqual([x["code"] for x in e], ["tau_not_allowed"])


if __name__ == "__main__":
    unittest.main()

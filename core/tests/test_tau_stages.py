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


class OfficialRoutes(unittest.TestCase):
    def test_prescribed_github_routes_are_not_personal(self):
        self.assertFalse(validate.is_personal_url(
            "https://raw.githubusercontent.com/IAEA-NDS/exfor_master/02d27ae6/exforall/A04/A0430.x4"))
        self.assertFalse(validate.is_personal_url(
            "https://github.com/earlyh0swarm/products/releases/download/c0001/p00-nuclear-rates-input"))
        self.assertTrue(validate.is_personal_url("https://raw.githubusercontent.com/someone/stuff/main/x.csv"))


class BbnRateForStages(unittest.TestCase):
    def test_stage_may_omit_dpg_rate(self):
        knobs = {"bbn": {"code": "other"}}
        self.assertEqual(validate._bbn_required_fields(knobs, "/knobs", set(), stage=True), [])
        self.assertEqual([e["code"] for e in validate._bbn_required_fields(knobs, "/knobs", set())],
                         ["knobs_missing_block"])


def test_ledger_attachment_route_is_not_personal():
    assert not validate.is_personal_url(
        "https://raw.githubusercontent.com/earlyh0swarm/earlyh0swarm.github.io/main/ledger/attachments/" + "0" * 64)
    assert validate.is_personal_url("https://raw.githubusercontent.com/someone/stuff/main/x.txt")

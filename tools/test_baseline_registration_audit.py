import unittest
from baseline_registration_audit import assess, PHASES


class RegistrationAudit(unittest.TestCase):
    def setUp(self):
        self.row = {"score_admin_lock": {"sample": "fixture"}, "resource_floors": {
            "BASELINE": {p: {"bytes": 10, "inodes": 0} for p in PHASES}}}

    def test_both_required(self):
        self.assertEqual(assess(self.row), [])
        for key in self.row:
            self.assertTrue(assess({key: self.row[key]}))

    def test_missing_role_or_phase(self):
        floors = self.row["resource_floors"]
        del floors["BASELINE"]["score_required_free"]
        self.assertTrue(assess(self.row))
        floors["RESEARCH"] = floors.pop("BASELINE")
        self.assertTrue(assess(self.row))

    def test_bad_floor(self):
        for v in (-1, False, None, "0"):
            self.row["resource_floors"]["BASELINE"]["live_required_free"]["inodes"] = v
            self.assertTrue(assess(self.row))

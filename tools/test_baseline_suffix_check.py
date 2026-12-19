import json
import tempfile
import unittest
from pathlib import Path
from baseline_suffix_check import digest, verify


class Guard(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        base = self.root / "remaining-23"
        unit = base / "unit-01"
        (unit / "batch").mkdir(parents=True)
        (unit / "logs").mkdir()
        freeze = unit / "batch/freeze.json"
        freeze.write_text("{}")
        plan = base / "ROUND.json"
        slots = [str(i) for i in range(23)]
        plan.write_text(json.dumps(dict(units=[dict(number=1, freeze_sha256=digest(freeze),
                                                     slots=[dict(slot=s) for s in slots])])))
        self.key = digest(plan)
        self.terminal = self.root / "SUPERVISION_TERMINAL.json"
        self.terminal.write_text(json.dumps(dict(stage="CLOSED", planned=23, completed=23,
                                                 round_sha256=self.key)))
        self.result = unit / "logs/BATCH_TERMINAL.json"
        row = dict(status="COMPLETED", patch_sha256="p", score=dict(
            status="PASS", exit_code=0, patch_sha256="p", scorer_invocations=1))
        self.result.write_text(json.dumps(dict(state="COMPLETED", slots=dict.fromkeys(slots, row))))

    def test_pass_and_stop(self):
        verify(self.root, self.key)
        self.terminal.write_text(self.terminal.read_text().replace("CLOSED", "STOPPED"))
        self.assertRaises(ValueError, verify, self.root, self.key)

    def test_wrong_round(self):
        self.assertRaises(ValueError, verify, self.root, "0"*64)

    def test_repeated_score(self):
        data = json.loads(self.result.read_text())
        data["slots"]["1"]["score"]["scorer_invocations"] = 2
        self.result.write_text(json.dumps(data))
        self.assertRaises(ValueError, verify, self.root, self.key)

"""Cross-component handoff checks; these do not call a paid provider."""

import json
from pathlib import Path
import tempfile
import unittest

from llm_pipeline.handoff import export_runs


class HandoffTest(unittest.TestCase):
    def test_exports_only_final_suites_and_preserves_identity(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            run = root / "run"
            run.mkdir()
            test = run / "test.py"
            test.write_text("def test_real(): pass\n")
            meta = {
                "status": "completed",
                "synthetic": False,
                "budget": {
                    "cases": 1,
                    "models": ["kimi"],
                    "repetitions": 1,
                    "revision_rounds": 1,
                },
            }
            (run / "run.json").write_text(json.dumps(meta))
            rows = [
                dict(
                    case_id="flask-01",
                    model="kimi",
                    repetition=0,
                    arm=arm,
                    round=1,
                    test_file=str(test),
                )
                for arm in "ABC"
            ]
            (run / "finals.json").write_text(json.dumps(rows))
            index = export_runs([run], root / "export")
            self.assertEqual(len(list((root / "export").glob("*.py"))), 3)
            self.assertEqual({r["arm"] for r in index}, set("ABC"))
            self.assertTrue(all(len(r["test_sha256"]) == 64 for r in index))
            with self.assertRaisesRegex(ValueError, "Duplicate final"):
                export_runs([run, run], root / "duplicate")
            self.assertFalse((root / "duplicate").exists())
            meta["status"] = "failed"
            (run / "run.json").write_text(json.dumps(meta))
            with self.assertRaisesRegex(ValueError, "completed"):
                export_runs([run], root / "failed")


if __name__ == "__main__":
    unittest.main()

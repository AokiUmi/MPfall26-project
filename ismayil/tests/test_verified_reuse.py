"""Imported draws retain their scheduled identity and must match exact requests."""

import json
from pathlib import Path
import tempfile
import unittest

from llm_pipeline.manifest import load_manifest
from llm_pipeline.replay import VerifiedReuseProvider, ReuseValidationError
from llm_pipeline.runner import run
from llm_pipeline.study import usage_cost


class FixtureConverse:
    name = "fixture-converse"

    def __init__(self):
        self.calls = 0

    def configuration(self):
        return {"reasoning_effort": "fixture-maximum", "region": "fixture"}

    def complete(self, model, messages, max_output_tokens):
        self.calls += 1
        text = f"def test_draw_{self.calls}():\n    assert True\n"
        return text, {
            "stopReason": "end_turn",
            "output": {"message": {"content": [{"text": text}]}},
            "usage": {"inputTokens": 10, "outputTokens": 100},
        }


class VerifiedReuseTest(unittest.TestCase):
    def setUp(self):
        path = Path(__file__).resolve().parents[1] / "examples/demo.json"
        self.cases, self.manifest_hash = load_manifest(path)

    def test_reuses_each_scheduled_draw_and_resume_without_new_api_calls(self):
        with tempfile.TemporaryDirectory() as temp:
            old, new = Path(temp) / "old", Path(temp) / "new"
            original = FixtureConverse()
            run(
                self.cases,
                self.manifest_hash,
                ["fixture"],
                original,
                old,
                repetitions=2,
            )
            live = FixtureConverse()
            reuse = VerifiedReuseProvider(live, [old])
            metadata = run(
                self.cases, self.manifest_hash, ["fixture"], reuse, new, repetitions=2
            )
            self.assertEqual(live.calls, 0)
            self.assertEqual(metadata["completed_physical_calls"], 8)
            self.assertEqual(metadata["reused_physical_calls"], 8)
            self.assertEqual(metadata["attempted_physical_calls"], 0)
            accounting = usage_cost(new)
            self.assertEqual(accounting["estimated_usd"], 0)
            self.assertGreater(accounting["equivalent_usd"], 0)
            rows = json.loads((new / "stages.json").read_text())
            originals = {
                r["repetition"]: Path(r["test_file"]).read_text()
                for r in rows
                if r["arm"] == "A" and r["round"] == 0
            }
            self.assertNotEqual(originals[0], originals[1])
            run(
                self.cases,
                self.manifest_hash,
                ["fixture"],
                reuse,
                new,
                repetitions=2,
                resume=True,
            )
            self.assertEqual(live.calls, 0)

    def test_changed_feedback_requires_a_new_response_and_tampering_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            old = Path(temp) / "old"
            run(self.cases, self.manifest_hash, ["fixture"], FixtureConverse(), old)
            live = FixtureConverse()
            reuse = VerifiedReuseProvider(live, [old])
            case_id = self.cases[0]["id"]
            context = dict(case_id=case_id, repetition=0, arm="C", round=1)
            stage = old / "model_00" / case_id / "rep_000/C/round_01"
            request = json.loads((stage / "request.json").read_text())
            changed = [dict(m) for m in request["messages"]]
            changed[-1]["content"] += "\nNew static feedback"
            text, raw = reuse.complete_stage("fixture", changed, 8192, context)
            self.assertEqual(live.calls, 1)
            self.assertNotIn("artifact_reuse", raw)
            (stage / "test_generated.py").write_text("def test_tampered(): pass\n")
            with self.assertRaises(ReuseValidationError) as error:
                reuse.complete_stage("fixture", request["messages"], 8192, context)
            self.assertFalse(error.exception.request_sent)
            self.assertEqual(live.calls, 1)


if __name__ == "__main__":
    unittest.main()

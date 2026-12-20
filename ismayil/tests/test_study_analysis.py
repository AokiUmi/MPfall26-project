"""Verify that broken suites cannot inflate the primary comparative result."""

import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

path = Path(__file__).resolve().parents[1] / "tools/analyze_study.py"
spec = importlib.util.spec_from_file_location("study_analysis", path)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class StudyAnalysisTest(unittest.TestCase):
    def test_unusable_suite_is_penalized_and_infrastructure_failure_is_missing(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            case = root / "case"
            (case / "exported").mkdir(parents=True)
            (case / "results").mkdir()
            index = []
            for arm in "ABC":
                row = dict(
                    case_id="case",
                    model="test-fixture",
                    repetition=0,
                    arm=arm,
                    label=arm,
                    OM001=0,
                    OM002=0,
                    patch_instances=0,
                    run=str(root / "generation"),
                )
                index.append(row)
                report = {
                    "repo": {"name": "fixture"},
                    "tests": {
                        "total": 2,
                        "passed": 1 if arm == "C" else 2,
                        "problem": None,
                        "pass_rate": 0.5 if arm == "C" else 1.0,
                    },
                    "workflow_mutation": {
                        "score": 1.0 if arm == "C" else 0.5,
                        "problem": None,
                        "total": 10,
                        "killed": 10 if arm == "C" else 5,
                        "survived": 0 if arm == "C" else 5,
                        "no_tests": 0,
                        "other": 0,
                        "timeout": 0,
                    },
                    "mutation": {"score": 1.0},
                    "coverage": {"line_percent": 100, "problem": None},
                }
                (case / "results" / f"case-{arm}.json").write_text(json.dumps(report))
            generation = root / "generation"
            generation.mkdir()
            detector = generation / "detector.json"
            detector.write_text(
                json.dumps(
                    {"findings": [{"rule_id": "STATE_PATCH", "status": "review"}]}
                )
            )
            (generation / "stages.json").write_text(
                json.dumps(
                    [
                        {
                            "arm": "C",
                            "round": 0,
                            "case_id": "case",
                            "repetition": 0,
                            "OM001": 0,
                            "OM002": 0,
                            "patch_instances": 1,
                            "detector_file": str(detector),
                        }
                    ]
                )
            )
            (case / "exported/mapping.json").write_text(json.dumps(index))
            result = module.analyze(root, draws=100)
            self.assertEqual(
                result["paired_contrasts"]["test-fixture:C-B"]["mean_difference"], -0.5
            )
            self.assertEqual(result["arms"]["C"]["raw_workflow_ceiling_suites"], 1)
            self.assertEqual(
                result["feedback_exposure"][
                    "paired_units_with_initial_warning_or_review"
                ],
                1,
            )
            self.assertEqual(
                result["feedback_exposure"][
                    "paired_units_with_initial_internal_mock_finding"
                ],
                0,
            )
            self.assertEqual(
                result["feedback_exposure"]["paired_units_with_only_state_review"], 1
            )
            report["workflow_mutation"]["problem"] = "infrastructure failure"
            (case / "results/case-C.json").write_text(json.dumps(report))
            result = module.analyze(root, draws=100)
            self.assertFalse(result["paired_contrasts"])
            self.assertEqual(result["arms"]["C"]["missing_primary_scores"], 1)


if __name__ == "__main__":
    unittest.main()

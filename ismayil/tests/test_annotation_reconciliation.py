"""Synthetic unit fixtures validate reconciliation; they are not study labels."""

import csv
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

path = Path(__file__).resolve().parents[1] / "tools/reconcile_annotations.py"
spec = importlib.util.spec_from_file_location("annotation_reconciliation", path)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def csv_file(path, columns, rows):
    with path.open("w", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)


class ReconciliationTest(unittest.TestCase):
    def test_preserves_disagreement_and_refuses_incomplete_review(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            packet = root / "packets/Q0001"
            packet.mkdir(parents=True)
            source = packet / "test_suite.py"
            source.write_text('patch("shop.fn")\n')
            detector = root / "detector.json"
            detector.write_text(
                json.dumps(
                    {
                        "findings": [
                            {
                                "line": 1,
                                "column": 1,
                                "target": "shop.fn",
                                "resolved_target": "shop.fn",
                                "rule_id": "OM001",
                                "test": "fixture",
                            }
                        ]
                    }
                )
            )
            (root / "PRIVATE_mapping.json").write_text(
                json.dumps(
                    [
                        {
                            "packet_id": "Q0001",
                            "status": "ready",
                            "case_id": "fixture",
                            "test_file": str(source),
                            "detector_file": str(detector),
                        }
                    ]
                )
            )
            label_columns = [
                "packet_id",
                "line",
                "column",
                "test_name",
                "patch_target",
                "label",
                "reason",
            ]
            inventory_columns = [
                "packet_id",
                "reviewer_name",
                "all_replacements_enumerated",
                "no_replacements",
                "notes",
            ]
            for reviewer, label, name in [
                ("a", "harmful", "Fixture A"),
                ("b", "legitimate", "Fixture B"),
            ]:
                csv_file(
                    root / f"reviewer_{reviewer}.csv",
                    label_columns,
                    [
                        {
                            "packet_id": "Q0001",
                            "line": 1,
                            "column": 1,
                            "patch_target": "shop.fn",
                            "label": label,
                            "reason": "Synthetic unit fixture",
                        }
                    ],
                )
                csv_file(
                    root / f"inventory_{reviewer}.csv",
                    inventory_columns,
                    [
                        {
                            "packet_id": "Q0001",
                            "reviewer_name": name,
                            "all_replacements_enumerated": "yes",
                            "no_replacements": "no",
                        }
                    ],
                )
            audit = module.reconcile(root, root / "output")
            self.assertEqual(audit["both_found"], 1)
            rows = module.read_csv(root / "output/adjudication.csv")
            self.assertEqual(
                (rows[0]["reviewer_a"], rows[0]["reviewer_b"]),
                ("harmful", "legitimate"),
            )
            self.assertEqual(rows[0]["final_label"], "")
            self.assertEqual(rows[0]["detector_rule"], "OM001")
            csv_file(root / "reviewer_b.csv", label_columns, [])
            csv_file(
                root / "inventory_b.csv",
                inventory_columns,
                [
                    {
                        "packet_id": "Q0001",
                        "reviewer_name": "Fixture B",
                        "all_replacements_enumerated": "yes",
                        "no_replacements": "yes",
                    }
                ],
            )
            audit = module.reconcile(root, root / "one-reviewer-missed")
            self.assertEqual(len(audit["inventory_disagreements"]), 1)
            row = module.read_csv(root / "one-reviewer-missed/adjudication.csv")[0]
            self.assertEqual(row["original_reviewer_a"], "harmful")
            self.assertEqual((row["reviewer_a"], row["reviewer_b"]), ("", ""))
            csv_file(
                root / "inventory_b.csv",
                inventory_columns,
                [
                    {
                        "packet_id": "Q0001",
                        "reviewer_name": "Fixture B",
                        "no_replacements": "yes",
                    }
                ],
            )
            with self.assertRaisesRegex(ValueError, "Incomplete inspection"):
                module.reconcile(root, root / "incomplete")
            self.assertFalse((root / "incomplete").exists())


if __name__ == "__main__":
    unittest.main()

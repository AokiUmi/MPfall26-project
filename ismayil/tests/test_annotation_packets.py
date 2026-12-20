"""Review updates must preserve human work and keep the private map out of ZIPs."""

import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
import zipfile

path = Path(__file__).resolve().parents[1] / "tools/prepare_annotations.py"
spec = importlib.util.spec_from_file_location("annotation_packets", path)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class AnnotationPacketTest(unittest.TestCase):
    def test_partial_updates_keep_ids_and_human_labels_private(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            study = root / "study"
            study.mkdir()
            out = root / "packets"
            manifest = root / "manifest.json"
            manifest.write_text(json.dumps({"cases": [{"id": "one"}, {"id": "two"}]}))
            (study / "study.json").write_text(
                json.dumps(
                    {
                        "manifest": str(manifest),
                        "manifest_sha256": "fixed",
                        "repetitions": 2,
                        "model": "fixture",
                    }
                )
            )

            def complete(case_id):
                folder = study / case_id
                folder.mkdir()
                source = folder / "source.py"
                source.write_text("def test_real(): assert True\n")
                case = dict(
                    target="fixture.real",
                    objective="Test real behavior",
                    boundaries=[],
                    environment="fixture",
                    context=[],
                    revision="0" * 40,
                    repository_url="fixture",
                )
                (folder / "run.json").write_text(
                    json.dumps({"status": "completed", "cases": [case]})
                )
                rows = [
                    dict(
                        case_id=case_id,
                        model="fixture",
                        repetition=r,
                        arm=a,
                        test_file=str(source),
                        detector_file="private-detector.json",
                    )
                    for r in range(2)
                    for a in "ABC"
                ]
                (folder / "finals.json").write_text(json.dumps(rows))

            complete("one")
            with self.assertRaisesRegex(ValueError, "3/6"):
                module.prepare(study, out)
            self.assertFalse(out.exists())
            self.assertEqual(module.prepare(study, out, allow_partial=True)["ready"], 3)
            mapping = json.loads((out / "PRIVATE_mapping.json").read_text())
            identities = {
                r["packet_id"]: (r["case_id"], r["repetition"], r["arm"])
                for r in mapping
            }
            sheet = out / "reviewer_b.csv"
            human = (
                sheet.read_text()
                + "P0001,1,1,test_real,fixture.real,uncertain,Human note\n"
            )
            sheet.write_text(human)
            complete("two")
            self.assertEqual(module.prepare(study, out, resume=True)["ready"], 6)
            updated = json.loads((out / "PRIVATE_mapping.json").read_text())
            self.assertEqual(
                identities,
                {
                    r["packet_id"]: (r["case_id"], r["repetition"], r["arm"])
                    for r in updated
                },
            )
            self.assertEqual(sheet.read_text(), human)
            with zipfile.ZipFile(out / "reviewer_b_packet.zip") as archive:
                self.assertFalse(
                    any(
                        "PRIVATE" in n or "reviewer_a" in n or "inventory_a" in n
                        for n in archive.namelist()
                    )
                )
                self.assertEqual(archive.read("reviewer_b.csv").decode(), human)


if __name__ == "__main__":
    unittest.main()

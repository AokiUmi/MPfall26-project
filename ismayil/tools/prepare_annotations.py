"""Prepare independent review packets with a fixed, blinded sampling schedule.

The schedule is selected from the study manifest, before considering outcomes.
--allow-partial --resume can add completed cases without renaming packets or
replacing existing reviewer sheets. PRIVATE files must not reach reviewers.
"""

import argparse
import csv
import hashlib
import json
from pathlib import Path
import random
import zipfile


LABEL_COLUMNS = [
    "packet_id",
    "line",
    "column",
    "test_name",
    "patch_target",
    "label",
    "reason",
]
INVENTORY_COLUMNS = [
    "packet_id",
    "reviewer_name",
    "all_replacements_enumerated",
    "no_replacements",
    "notes",
]
INSTRUCTIONS = """# Independent review

Your packet contains randomly named final test suites and their source contracts. READY.csv lists the suites currently available. Pending suites can be reviewed when a later packet update arrives. Retain your own CSV sheets between updates.

Nikola and Ismayil must work independently until both original inventories and labels are locked. Do not consult generated run directories, evaluation results, private mappings, detector output, or the other reviewer’s work. Packet names hide the condition; code may still suggest a testing strategy, so the blinding is procedural.

Read every available suite and its source contract. Independently enumerate every replacement instance, including patch/monkeypatch calls, fixtures, aliases, manual assignments and helpers that install mocks. Do not seed your inventory from detector output. Add one reviewer CSV row per instance with one-based line and column numbers at the start of the replacement call (including multiline calls), test name, target, harmful/legitimate/uncertain label and a behavioral reason. Count replacement call sites, not their runtime executions. Record fixtures or helpers only where they install replacements. Normal test inputs, real temporary files, and changing the working directory alone are not mock instances. Include dictionary/environment patch APIs as state replacements, and manual assignments that replace a callable or dependency. Complete the inventory row for every reviewed packet, including suites with no replacements. Mark all_replacements_enumerated=yes only after inspection; use no_replacements=yes for a suite with none, otherwise no. These blank sheets are preparation, not completed independent annotations.

After both sheets are locked, reconcile the union of instances and record missing-instance disagreements separately. Agree on canonical source locations and targets; never drop a detector miss. Preserve independent labels, adjudicate disagreements with reasons, and then match detector findings by location and replacement target. Build Nikola’s scorer input with its documented columns. Run agreement on original labels and precision/recall on adjudicated labels. Report uncertain labels, inventory disagreements, exclusions, and undefined metrics explicitly.
"""


def prepare(
    study,
    destination,
    seed=2026,
    allow_partial=False,
    resume=False,
    reviewer_names=("Nikola Zadorozhny", "Ismayil Abdullazade"),
    packet_prefix="P",
):
    study, destination = Path(study), Path(destination)
    config = json.loads((study / "study.json").read_text())
    manifest = json.loads(Path(config["manifest"]).read_text())
    if not packet_prefix.isalnum():
        raise ValueError("Packet prefix must be alphanumeric")
    rng = random.Random(seed)
    schedule = []
    for case in sorted(manifest["cases"], key=lambda c: c["id"]):
        repetition = rng.randrange(config["repetitions"])
        schedule.extend(
            dict(
                case_id=case["id"],
                model=config["model"],
                repetition=repetition,
                arm=arm,
            )
            for arm in "ABC"
        )
    rng.shuffle(schedule)
    for number, row in enumerate(schedule, 1):
        row["packet_id"] = f"{packet_prefix}{number:04d}"
    plan = {
        "seed": seed,
        "packet_prefix": packet_prefix,
        "manifest_sha256": config["manifest_sha256"],
        "schedule": schedule,
        "reviewer_names": list(reviewer_names),
    }
    ready, private = [], []
    for identity in schedule:
        root = study / identity["case_id"]
        meta_file = root / "run.json"
        meta = json.loads(meta_file.read_text()) if meta_file.exists() else {}
        if meta.get("status") != "completed" or not (root / "finals.json").exists():
            private.append(dict(identity, status="pending"))
            continue
        rows = json.loads((root / "finals.json").read_text())
        matches = [
            r
            for r in rows
            if all(
                r[k] == identity[k] for k in ("case_id", "model", "repetition", "arm")
            )
        ]
        if len(matches) != 1:
            raise ValueError(f"Final identity does not resolve uniquely: {identity}")
        row = matches[0]
        case = meta["cases"][0]
        content = Path(row["test_file"]).read_bytes()
        contract = {
            k: case[k]
            for k in (
                "target",
                "objective",
                "boundaries",
                "environment",
                "context",
                "revision",
                "repository_url",
            )
        }
        ready.append((identity["packet_id"], content, contract))
        private.append(
            dict(
                identity,
                status="ready",
                test_file=row["test_file"],
                detector_file=row["detector_file"],
                test_sha256=hashlib.sha256(content).hexdigest(),
                source_root=case.get("source_root"),
            )
        )
    if len(ready) != len(schedule) and not allow_partial:
        raise ValueError(
            f"Only {len(ready)}/{len(schedule)} suites are ready; use --allow-partial to start independent review early"
        )
    if resume:
        if json.loads((destination / "PRIVATE_review_plan.json").read_text()) != plan:
            raise ValueError(
                "Review plan changed; refusing to rename or replace reviewed packets"
            )
    else:
        destination.mkdir(parents=True, exist_ok=False)
        (destination / "PRIVATE_review_plan.json").write_text(
            json.dumps(plan, indent=2) + "\n"
        )
    for packet, content, contract in ready:
        folder = destination / "packets" / packet
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / "test_suite.py"
        if path.exists() and path.read_bytes() != content:
            raise ValueError(f"Previously exported suite changed: {packet}")
        path.write_bytes(content)
        (folder / "contract.json").write_text(json.dumps(contract, indent=2) + "\n")
    (destination / "PRIVATE_mapping.json").write_text(
        json.dumps(private, indent=2) + "\n"
    )
    with (destination / "READY.csv").open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=["packet_id", "status"])
        writer.writeheader()
        writer.writerows({k: r[k] for k in ("packet_id", "status")} for r in private)
    (destination / "REVIEW_INSTRUCTIONS.md").write_text(INSTRUCTIONS)
    guide = Path(__file__).resolve().parents[2] / "nikola/README.md"
    (destination / "LABELING_GUIDE.md").write_text(
        guide.read_text().split("<!-- end of labeling guide -->", 1)[0]
    )
    for reviewer, name in zip(("a", "b"), reviewer_names):
        labels = destination / f"reviewer_{reviewer}.csv"
        if not labels.exists():
            with labels.open("w", newline="") as f:
                writer = csv.DictWriter(f, fieldnames=LABEL_COLUMNS)
                writer.writeheader()
        inventory = destination / f"inventory_{reviewer}.csv"
        if not inventory.exists():
            with inventory.open("w", newline="") as f:
                writer = csv.DictWriter(f, fieldnames=INVENTORY_COLUMNS)
                writer.writeheader()
                writer.writerows(
                    {"packet_id": r["packet_id"], "reviewer_name": name}
                    for r in private
                )
        with zipfile.ZipFile(
            destination / f"reviewer_{reviewer}_packet.zip", "w", zipfile.ZIP_DEFLATED
        ) as archive:
            for path in [
                destination / "REVIEW_INSTRUCTIONS.md",
                destination / "LABELING_GUIDE.md",
                destination / "READY.csv",
                labels,
                inventory,
                *sorted((destination / "packets").rglob("*")),
            ]:
                if path.is_file():
                    archive.write(path, path.relative_to(destination))
    return {
        "ready": len(ready),
        "planned": len(schedule),
        "reviewer_names": list(reviewer_names),
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("study")
    p.add_argument("--out", required=True)
    p.add_argument("--allow-partial", action="store_true")
    p.add_argument("--resume", action="store_true")
    p.add_argument("--prefix", default="P")
    a = p.parse_args()
    print(
        json.dumps(
            prepare(
                a.study,
                a.out,
                allow_partial=a.allow_partial,
                resume=a.resume,
                packet_prefix=a.prefix,
            )
        )
    )

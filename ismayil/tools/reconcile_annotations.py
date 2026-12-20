"""Lock two completed independent inventories and prepare an adjudication sheet.

No labels are generated. Missing-instance disagreements remain explicit and are
excluded from label agreement; they are retained for final detector evaluation.
The output is compatible with Nikola's scorer after adjudication is completed.
"""

import argparse
from collections import defaultdict
import csv
import hashlib
import json
from pathlib import Path

from mock_detector.detector import canonical, source_index

LABELS = {"harmful", "legitimate", "uncertain"}


def read_csv(path, required=()):
    with Path(path).open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        if not set(required).issubset(reader.fieldnames or []):
            raise ValueError(f"Missing required columns in {path}")
        rows = list(reader)
    if any(None in row or any(value is None for value in row.values()) for row in rows):
        raise ValueError(f"Malformed CSV: {path}")
    return [{k: v.strip() for k, v in row.items()} for row in rows]


def reconcile(
    folder,
    destination,
    reviewer_a=None,
    reviewer_b=None,
    inventory_a=None,
    inventory_b=None,
):
    folder, destination = Path(folder), Path(destination)
    mapping = json.loads((folder / "PRIVATE_mapping.json").read_text())
    if any(row["status"] != "ready" for row in mapping):
        raise ValueError("The complete review sample is not ready yet")
    packets = {row["packet_id"]: row for row in mapping}
    paths = [
        Path(reviewer_a or folder / "reviewer_a.csv"),
        Path(reviewer_b or folder / "reviewer_b.csv"),
        Path(inventory_a or folder / "inventory_a.csv"),
        Path(inventory_b or folder / "inventory_b.csv"),
    ]
    indexes = {
        pid: source_index(row.get("source_root")) for pid, row in packets.items()
    }
    inventories, labels, names = [], [], []
    for label_path, inventory_path in zip(paths[:2], paths[2:]):
        inventory = read_csv(
            inventory_path,
            (
                "packet_id",
                "reviewer_name",
                "all_replacements_enumerated",
                "no_replacements",
            ),
        )
        if len(inventory) != len(packets) or {
            r.get("packet_id") for r in inventory
        } != set(packets):
            raise ValueError(
                f"Inventory must cover every packet exactly once: {inventory_path}"
            )
        people = {r.get("reviewer_name", "") for r in inventory}
        if len(people) != 1 or not next(iter(people)):
            raise ValueError("Each inventory must identify one real reviewer")
        names.append(next(iter(people)))
        by_packet = {r["packet_id"]: r for r in inventory}
        for row in inventory:
            if row.get("all_replacements_enumerated", "").lower() != "yes" or row.get(
                "no_replacements", ""
            ).lower() not in ("yes", "no"):
                raise ValueError(
                    f"Incomplete inspection attestation for {row['packet_id']}"
                )
        found = {}
        counts = defaultdict(int)
        for row in read_csv(
            label_path,
            ("packet_id", "line", "column", "patch_target", "label", "reason"),
        ):
            packet = row.get("packet_id")
            if (
                packet not in packets
                or row.get("label") not in LABELS
                or not row.get("reason")
                or not row.get("patch_target")
            ):
                raise ValueError(f"Invalid/incomplete independent label: {row}")
            line, column = int(row["line"]), int(row["column"])
            source = (
                (folder / "packets" / packet / "test_suite.py").read_text().splitlines()
            )
            if (
                line < 1
                or line > len(source)
                or column < 1
                or column > len(source[line - 1].encode("utf-8")) + 1
            ):
                raise ValueError(
                    f"Invalid one-based source location: {packet} {line}:{column}"
                )
            target = canonical(row["patch_target"], indexes[packet])
            key = (packet, line, column, target)
            if key in found:
                raise ValueError(f"Duplicate independent instance: {key}")
            found[key] = row
            counts[packet] += 1
        for packet, row in by_packet.items():
            if (counts[packet] == 0) != (row["no_replacements"].lower() == "yes"):
                raise ValueError(f"Inventory and instance sheet disagree for {packet}")
        inventories.append(by_packet)
        labels.append(found)
    if names[0] == names[1]:
        raise ValueError("Two different independent reviewers are required")
    first, second = labels
    rows = []
    matched = set()
    disagreement = []
    findings = {}
    for packet, identity in packets.items():
        for number, finding in enumerate(
            json.loads(Path(identity["detector_file"]).read_text())["findings"]
        ):
            findings[(packet, number)] = finding

    def matching(packet, line, column, target):
        candidates = []
        for key, f in findings.items():
            if (
                key in matched
                or key[0] != packet
                or f["line"] != line
                or f["column"] != column
            ):
                continue
            targets = {
                canonical(t, indexes[packet])
                for t in (f.get("target"), f.get("resolved_target"))
                if t
            }
            if target in targets:
                candidates.append((key, f))
        if len(candidates) > 1:
            raise ValueError(f"Ambiguous detector matching at {packet}:{line}:{column}")
        return candidates[0] if candidates else (None, None)

    for key in sorted(set(first) | set(second)):
        packet, line, column, target = key
        a, b = first.get(key), second.get(key)
        identity = packets[packet]
        detector_key, finding = matching(packet, line, column, target)
        if detector_key:
            matched.add(detector_key)
        both = a is not None and b is not None
        if not both:
            disagreement.append(
                {
                    "packet_id": packet,
                    "line": line,
                    "column": column,
                    "patch_target": target,
                    "found_by": names[0] if a else names[1],
                }
            )
        rows.append(
            {
                "case_id": identity["case_id"],
                "test_file": identity["test_file"],
                "packet_id": packet,
                "line": line,
                "column": column,
                "test_name": (a or b).get("test_name", ""),
                "patch_target": target,
                "reviewer_a": a["label"] if both else "",
                "reviewer_b": b["label"] if both else "",
                "original_reviewer_a": a["label"] if a else "",
                "original_reviewer_b": b["label"] if b else "",
                "reason_a": a["reason"] if a else "",
                "reason_b": b["reason"] if b else "",
                "final_label": a["label"] if both and a["label"] == b["label"] else "",
                "reason": "",
                "detector_rule": finding["rule_id"] if finding else "MISSED",
                "detector_resolved_target": finding.get("resolved_target") or ""
                if finding
                else "",
                "inventory_status": "both" if both else "one_reviewer_only",
            }
        )
    for key, finding in findings.items():
        if key in matched:
            continue
        packet = key[0]
        identity = packets[packet]
        rows.append(
            {
                "case_id": identity["case_id"],
                "test_file": identity["test_file"],
                "packet_id": packet,
                "line": finding["line"],
                "column": finding["column"],
                "test_name": finding.get("test") or "",
                "patch_target": finding.get("target")
                or finding.get("resolved_target")
                or "dynamic_target",
                "reviewer_a": "",
                "reviewer_b": "",
                "original_reviewer_a": "",
                "original_reviewer_b": "",
                "reason_a": "",
                "reason_b": "",
                "final_label": "",
                "reason": "",
                "detector_rule": finding["rule_id"],
                "detector_resolved_target": finding.get("resolved_target") or "",
                "inventory_status": "detector_only",
            }
        )
    columns = [
        "case_id",
        "test_file",
        "packet_id",
        "line",
        "column",
        "test_name",
        "patch_target",
        "reviewer_a",
        "reviewer_b",
        "original_reviewer_a",
        "original_reviewer_b",
        "reason_a",
        "reason_b",
        "final_label",
        "reason",
        "detector_rule",
        "detector_resolved_target",
        "inventory_status",
    ]
    destination.mkdir(parents=True, exist_ok=False)
    with (destination / "adjudication.csv").open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)
    audit = {
        "reviewers": names,
        "input_sha256": {
            str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in paths
        },
        "independent_instances": [len(first), len(second)],
        "both_found": len(set(first) & set(second)),
        "inventory_disagreements": disagreement,
        "detector_only": sum(r["inventory_status"] == "detector_only" for r in rows),
        "rows_needing_adjudication": sum(not r["final_label"] for r in rows),
        "status": "independent_inputs_locked; adjudication and scoring still required",
    }
    (destination / "audit.json").write_text(json.dumps(audit, indent=2) + "\n")
    (destination / "NEXT_STEPS.md").write_text("""# Adjudicate and score

The four independent input files are locked by their SHA-256 hashes in audit.json. Preserve them. Review every inventory disagreement, target/location mismatch, detector-only row and label disagreement. Similar locations with different target spellings can describe the same replacement: reconcile those rows manually while retaining the original inventories and labels.

Fill missing final_label and reason fields. Both-found rows with matching labels start with their consensus label; still check the detector match. Use harmful, legitimate or uncertain for actual replacements. Use not_a_mock only for a detector-only finding that is not a replacement. Never discard a human-identified detector miss; MISSED must have a blank resolved target. If an unresolved detector finding matches by location but not target text, resolve that match manually and document it.

The reviewer_a/reviewer_b columns contain a pair only when both independently enumerated the instance. One-reviewer-only and detector-only rows retain original labels separately and are excluded from label agreement. Report the inventory disagreement count alongside Cohen’s kappa; kappa alone does not describe missed-instance agreement. If the sample contains no harmful instances or no positive flags, report undefined recall or precision explicitly.

After adjudication, run python nikola/score.py PATH/adjudication.csv and its --agreement-only option. No study accuracy or agreement should be claimed from blank templates, incomplete inventories, model labels, or the simulated demo.
""")
    return audit


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("packets")
    p.add_argument("--out", required=True)
    p.add_argument("--reviewer-a")
    p.add_argument("--reviewer-b")
    p.add_argument("--inventory-a")
    p.add_argument("--inventory-b")
    a = p.parse_args()
    print(
        json.dumps(
            reconcile(
                a.packets,
                a.out,
                a.reviewer_a,
                a.reviewer_b,
                a.inventory_a,
                a.inventory_b,
            ),
            indent=2,
        )
    )

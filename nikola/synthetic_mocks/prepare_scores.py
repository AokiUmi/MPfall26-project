"""Run this before score.py to pick legitimate mocks from the original review
and match detector results to the expected labels.
"""

import argparse
import ast
import csv
import json
import sys
from collections import defaultdict
from pathlib import Path
from urllib.parse import urlsplit

from mock_detector import detector

from evaluate_review_packets import (
    DEFAULT_REPOS, call_location, match_findings, pinned_source_root, read_csv, sha256, write_rows,
)
from score import read_rows, validate_detector_row


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
REVIEW = HERE.parent / "review/Q0001-Q0040"
PACKETS = REVIEW / "packets"
TESTS = HERE / "tests"
ANNOTATIONS = HERE / "annotations.csv"
REVIEW_ANNOTATIONS = REVIEW / "annotation_file.csv"


def validate_locations(filename, source, rows):
    # catch stale line numbers before they can look like detector misses
    tree = ast.parse(source, filename=filename)
    calls = {
        function.name: {(node.lineno, node.col_offset + 1)
                        for node in ast.walk(function) if isinstance(node, ast.Call)}
        for function in tree.body if isinstance(function, ast.FunctionDef)
    }
    for row in rows:
        line, column = call_location(row)
        if (line, column) not in calls.get(row["test_name"], ()):
            raise ValueError(f"{filename}:{line}:{column}: "
                             f"no call in {row['test_name']} at the annotated location")


def select_controls(path, count):
    columns = ("packet_id", "case_id", "line", "column", "patch_target", "test_name",
               "reviewer_a", "reviewer_b", "label", "reason_a")
    by_packet = defaultdict(list)
    for row in read_csv(path, columns):
        if all(row[field] == "legitimate" for field in ("reviewer_a", "reviewer_b", "label")):
            by_packet[row["packet_id"]].append(row)

    # take one site per packet before taking a second from any packet
    positions = []
    for packet_id, rows in sorted(by_packet.items()):
        rows.sort(key=lambda row: (*call_location(row), row["patch_target"]))
        positions.extend((index, packet_id, row) for index, row in enumerate(rows))
    if len(positions) < count:
        raise ValueError(f"Requested {count} reviewed controls but only {len(positions)} qualify")
    return [row for _, _, row in sorted(positions, key=lambda item: item[:2])[:count]]


def scan_case(repos_dir, source_roots, case_id, filename, origin):
    contract_source = (PACKETS / case_id / "contract.json").read_bytes()
    contract = json.loads(contract_source)
    target, revision = contract["target"], contract["revision"]
    repo = Path(urlsplit(contract["repository_url"]).path).name.removesuffix(".git")
    if not repo.isidentifier() or not target.startswith(repo + "."):
        raise ValueError(f"{case_id}: repository name does not match the target package")
    key = (repo, revision)
    if key not in source_roots:
        source_roots[key] = pinned_source_root(repos_dir, repo, revision)
    # use the same target and boundaries as the original review packet
    test_file = ROOT / filename
    findings = detector.analyze(
        test_file, targets=[target], source_root=source_roots[key], boundaries=contract["boundaries"]
    )
    return {
        "case_id": case_id,
        "origin": origin,
        "test_file": filename,
        "target": target,
        "boundaries": contract["boundaries"],
        "source_revision": revision,
        "contract_sha256": sha256(contract_source),
        "test_sha256": sha256(test_file.read_bytes()),
        "findings": findings,
    }


def score_controls(selected, repos_dir, source_roots, reports, fields):
    by_packet = defaultdict(list)
    controls = []
    for reviewed in selected:
        packet_id = reviewed["packet_id"]
        if not (PACKETS / packet_id).is_dir() or Path(packet_id).name != packet_id:
            raise ValueError(f"Unknown review packet: {packet_id}")
        filename = (PACKETS / packet_id / "test_suite.py").relative_to(ROOT).as_posix()
        row = {field: reviewed.get(field, "") for field in fields}
        row.update(case_id=packet_id, test_file=filename, category="reviewed_control",
                   function_under_test=reviewed["case_id"], final_label=reviewed["label"],
                   reason=reviewed["reason_a"])
        controls.append(row)
        by_packet[packet_id].append(row)
    for packet_id, rows in by_packet.items():
        report = scan_case(repos_dir, source_roots, packet_id, rows[0]["test_file"], "reviewed")
        if any(row["function_under_test"] != report["target"] for row in rows):
            raise ValueError(f"{packet_id}: control target differs from packet contract")
        # only score the selected sites even though the whole suite was scanned
        match_findings(rows, report["findings"], exhaustive=False)
        reports.append(report)
    return controls


def prepare_scores(repos_dir, out, review_annotations, control_count):
    if out.exists():
        raise ValueError(f"Output directory already exists: {out}")

    # load the labels before there are any detector columns to validate
    rows = read_rows(ANNOTATIONS, agreement_only=True)
    selected = select_controls(review_annotations, control_count) if control_count else []
    by_test = defaultdict(list)
    for row in rows:
        by_test[row["case_id"], row["test_file"]].append(row)
    annotated_files = {filename for _, filename in by_test}
    test_files = {path.relative_to(ROOT).as_posix() for path in TESTS.glob("test_*.py")}
    if len(annotated_files) != len(by_test) or annotated_files != test_files:
        raise ValueError("Assign each test file to exactly one annotated case")

    reports = []
    source_roots = {}
    for (case_id, filename), test_rows in by_test.items():
        validate_locations(filename, (ROOT / filename).read_bytes(), test_rows)
        report = scan_case(repos_dir, source_roots, case_id, filename, "synthetic")
        if any(row["function_under_test"] != report["target"] for row in test_rows):
            raise ValueError(f"{case_id}: annotation target differs from packet contract")
        match_findings(test_rows, report["findings"])
        reports.append(report)

    fields = rows[0].keys()
    controls = score_controls(selected, repos_dir, source_roots, reports, fields)
    primary = rows
    if controls:
        # use the reviewed controls in place of the synthetic controls for this report
        primary = [row for row in rows if row["final_label"] in {"harmful", "uncertain"}] + controls
    for line, row in enumerate([*rows, *controls], start=2):
        validate_detector_row(row, line)

    report = {
        "python_version": list(sys.version_info[:3]),
        "detector_sha256": sha256(Path(detector.__file__).read_bytes()),
        "annotations_sha256": sha256(ANNOTATIONS.read_bytes()),
        "review_annotations_sha256": sha256(review_annotations.read_bytes()) if selected else None,
        "cases": reports,
    }
    out.mkdir(parents=True)
    (out / "findings.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    write_rows(out / "scored_annotations.csv", primary, fields)
    write_rows(out / "synthetic_only.csv", rows, fields)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repos-dir", type=Path, default=DEFAULT_REPOS,
                        help="Directory containing the clean, pinned benchmark checkouts")
    parser.add_argument("--review-annotations", type=Path, default=REVIEW_ANNOTATIONS,
                        help="Merged reviewer CSV for the original suites")
    parser.add_argument("--natural-controls", type=int, default=20,
                        help="Number of reviewed legitimate controls to reuse (0 for synthetic only)")
    parser.add_argument("--out", type=Path, required=True, help="New directory for the scored CSVs and raw findings")
    args = parser.parse_args()
    if args.natural_controls < 0:
        parser.error("--natural-controls must be nonnegative")
    try:
        prepare_scores(args.repos_dir, args.out, args.review_annotations, args.natural_controls)
    except (OSError, ValueError, SyntaxError, KeyError, csv.Error) as exc:
        parser.error(str(exc))
    print(f"Wrote findings.json, scored_annotations.csv, and synthetic_only.csv to {args.out}")


if __name__ == "__main__":
    main()

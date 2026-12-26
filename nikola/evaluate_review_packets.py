"""Run the static detector and match its findings to the existing reviewer labels."""

import argparse
from collections import defaultdict
import csv
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit

from mock_detector import detector

from score import LABELS, validate_detector_row


DEFAULT_REPOS = Path(__file__).resolve().parent / "review/source-repos"


def sha256(content):
    return hashlib.sha256(content).hexdigest()


def pinned_source_root(repos_dir, repo_name, revision):
    checkout = repos_dir / repo_name
    source_root = checkout / "src"
    if not (source_root / repo_name).is_dir():
        raise ValueError(f"Missing {repo_name} source checkout at {checkout}")

    def git(*args):
        result = subprocess.run(
            ["git", "-C", str(checkout), *args], capture_output=True, text=True
        )
        if result.returncode:
            raise ValueError(f"{checkout}: {result.stderr.strip()}")
        return result.stdout.strip()

    # use the source version named in the packet
    if git("rev-parse", "HEAD") != revision:
        raise ValueError(f"{checkout} must be checked out at packet revision {revision}")
    if git("status", "--porcelain", "--untracked-files=all", "--", "src"):
        raise ValueError(f"{checkout}/src has local changes. Use a clean pinned checkout.")
    return source_root


def get_findings(path, test_file, source_root, contract, metadata):
    # reuse a saved scan when its inputs still match
    if path.is_file():
        report = json.loads(path.read_text())
        if report.get("metadata") == metadata and isinstance(report.get("findings"), list):
            return report["findings"]
    findings = detector.analyze(
        test_file,
        targets=[contract["target"]],
        source_root=source_root,
        boundaries=contract["boundaries"],
    )
    report = {"metadata": metadata, "findings": findings}
    # finish writing the report before replacing the saved copy
    temp = NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False)
    temp_path = Path(temp.name)
    try:
        with temp:
            json.dump(report, temp, indent=2)
            temp.write("\n")
        temp_path.replace(path)
    finally:
        temp_path.unlink(missing_ok=True)
    return findings


def read_csv(path, required=()):
    with Path(path).open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        if not set(required).issubset(reader.fieldnames or []):
            raise ValueError(f"Missing required columns in {path}")
        rows = list(reader)
    if any(None in row or any(value is None for value in row.values()) for row in rows):
        raise ValueError(f"Malformed CSV: {path}")
    return [{k: v.strip() for k, v in row.items()} for row in rows]


def call_location(row):
    return int(row["line"]), int(row["column"])


def match_findings(rows, findings, *, exhaustive=True, source_imports=None):
    by_location = defaultdict(list)
    for finding in findings:
        by_location[finding["line"], finding["column"]].append(finding)
    annotation_counts = defaultdict(int)
    for row in rows:
        annotation_counts[call_location(row)] += 1

    for row in rows:
        location = call_location(row)
        remaining = by_location[location]
        target = row["patch_target"]
        if source_imports is not None:
            target = detector.canonical(target, source_imports)
        candidates = [
            finding for finding in remaining
            if target in (finding["target"], finding["resolved_target"])
        ]
        # match an unresolved target by location only when the site is unambiguous
        if source_imports is None and not candidates and annotation_counts[location] == len(remaining) == 1:
            finding = remaining[0]
            if finding["target"] is None and finding["resolved_target"] is None:
                candidates = [finding]
        if len(candidates) > 1:
            raise ValueError(f"Ambiguous finding at {row['test_file']}:{location}")
        if candidates:
            finding = candidates[0]
            remaining.remove(finding)
            row["detector_rule"] = finding["rule_id"]
            row["detector_resolved_target"] = finding["resolved_target"] or ""
        else:
            row["detector_rule"] = "MISSED"
            row["detector_resolved_target"] = ""
    remaining = [finding for matches in by_location.values() for finding in matches]
    if exhaustive and remaining:
        finding = remaining[0]
        location = f"{finding['file']}:{finding['line']}:{finding['column']}"
        raise ValueError(
            f"{len(remaining)} unmatched detector finding(s), first at {location} "
            f"({finding['rule_id']}, target={finding['target']!r}, "
            f"resolved_target={finding['resolved_target']!r}). "
            "Review the test and annotation inventory before scoring."
        )


def write_rows(path, rows, fields):
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def evaluate_packets(args):
    if args.out.exists():
        raise ValueError(f"Output directory already exists: {args.out}")

    packet_dir = args.packet_dir.resolve() / "packets"
    annotations = args.annotations or args.packet_dir / "annotation_file.csv"
    rows = read_csv(annotations, (
        "case_id", "packet_id", "test_file", "line", "column", "patch_target",
        "reviewer_a", "reviewer_b", "label",
    ))
    if not rows:
        raise ValueError(f"No mock labels in {annotations}")

    packets = {path.name for path in packet_dir.iterdir() if path.is_dir()}
    by_packet = defaultdict(list)
    sites = set()
    for row in rows:
        packet_id = row["packet_id"]
        site = (packet_id, *call_location(row), row["patch_target"])
        if packet_id not in packets or site in sites:
            raise ValueError(f"Unknown packet or duplicate site: {site}")
        if row["label"] not in LABELS:
            raise ValueError(f"Record a reviewer label before scoring: {site}")
        sites.add(site)
        # copy the existing label into the column score.py expects
        row["final_label"] = row.pop("label")
        if not (row["reviewer_a"] and row["reviewer_b"]):
            # a site found by one reviewer still counts for detector scoring
            row["reviewer_a"] = row["reviewer_b"] = ""
        by_packet[packet_id].append(row)

    args.findings_dir.mkdir(parents=True, exist_ok=True)
    detector_hash = sha256(Path(detector.__file__).read_bytes())
    sources = {}
    for packet_id in sorted(packets):
        # scan suites with no annotated mocks too
        packet = packet_dir / packet_id
        test_file = packet / "test_suite.py"
        contract_bytes = (packet / "contract.json").read_bytes()
        contract = json.loads(contract_bytes)
        repo = Path(urlsplit(contract["repository_url"]).path).name.removesuffix(".git")
        revision = contract["revision"]
        if not repo.isidentifier() or not contract["target"].startswith(repo + "."):
            raise ValueError(f"{packet_id}: repository name does not match the target package")
        source_key = (repo, revision)
        if source_key not in sources:
            source_root = pinned_source_root(args.repos_dir, repo, revision)
            sources[source_key] = source_root, detector.source_index(source_root)
        source_root, imports = sources[source_key]
        packet_rows = by_packet[packet_id]
        if any(row["case_id"] != contract["target"] for row in packet_rows):
            raise ValueError(f"{packet_id}: annotation target differs from packet contract")

        # only reuse findings made with the same tests and detector
        metadata = {
            "packet_id": packet_id,
            "test_file": str(test_file),
            "test_sha256": sha256(test_file.read_bytes()),
            "contract_sha256": sha256(contract_bytes),
            "detector_sha256": detector_hash,
            "python_version": list(sys.version_info[:3]),
        }
        findings = get_findings(args.findings_dir / f"{packet_id}.json", test_file, source_root, contract, metadata)
        match_findings(packet_rows, findings, source_imports=imports)

    for line, row in enumerate(rows, start=2):
        validate_detector_row(row, line)

    args.out.mkdir(parents=True)
    scored = args.out / "scored_annotations.csv"
    write_rows(scored, rows, rows[0].keys())
    return scored


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("packet_dir", type=Path, help="Folder containing the review packets")
    parser.add_argument("--annotations", type=Path, help="Merged reviewer CSV, defaults to annotation_file.csv")
    parser.add_argument("--repos-dir", type=Path, default=DEFAULT_REPOS)
    parser.add_argument("--findings-dir", type=Path, required=True, help="Folder for raw detector findings")
    parser.add_argument("--out", type=Path, required=True, help="New output directory for scoring")
    args = parser.parse_args()
    try:
        scored = evaluate_packets(args)
    except (OSError, SyntaxError, ValueError, KeyError, csv.Error) as exc:
        parser.error(str(exc))
    print(f"Wrote {scored}")


if __name__ == "__main__":
    main()

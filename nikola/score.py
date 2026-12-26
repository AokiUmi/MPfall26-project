"""Score an annotation CSV after matching detector findings to its rows."""

import argparse
import csv
from collections import Counter
from pathlib import Path


LABELS = ("harmful", "legitimate", "uncertain")
DETECTOR_RULES = {"OM001", "OM002", "BOUNDARY", "STATE_PATCH", "UNRESOLVED", "MISSED"}
IDENTITY_FIELDS = ("case_id", "test_file", "line", "column", "patch_target")
REQUIRED_FIELDS = (*IDENTITY_FIELDS, "reviewer_a", "reviewer_b", "final_label",
                   "detector_rule", "detector_resolved_target")


def read_rows(path, agreement_only):
    rows = []
    seen = set()
    with path.open(encoding="utf-8-sig", newline="") as source:
        reader = csv.DictReader(source)
        missing = set(REQUIRED_FIELDS) - set(reader.fieldnames or ())
        if missing:
            raise ValueError(f"Missing columns: {', '.join(sorted(missing))}")

        for raw in reader:
            line = reader.line_num
            if None in raw or any(value is None for value in raw.values()):
                raise ValueError(f"CSV line {line}: wrong number of cells")
            row = {key: value.strip() for key, value in raw.items()}
            # include the target since one call can replace several things
            key = tuple(row[field] for field in IDENTITY_FIELDS)
            if not all(key):
                raise ValueError(f"CSV line {line}: fill in all mock location fields")
            if key in seen:
                raise ValueError(f"CSV line {line}: duplicate mock location {key}")
            seen.add(key)

            # leave both reviewer cells blank for rows without a review pair
            first, second = row["reviewer_a"], row["reviewer_b"]
            if (first or second) and (first not in LABELS or second not in LABELS):
                raise ValueError(f"CSV line {line}: supply two valid reviewer labels or leave both blank")
            # reviewer agreement can be scored before the detector runs
            if not agreement_only:
                validate_detector_row(row, line)
            rows.append(row)
    if not rows:
        raise ValueError("The CSV has no annotation rows")
    return rows


def validate_detector_row(row, line):
    rule = row["detector_rule"]
    if rule not in DETECTOR_RULES:
        raise ValueError(f"CSV line {line}: enter a detector rule or MISSED")
    final = row["final_label"]
    # keep detector-only findings that reviewers ruled out as mocks
    if final == "not_a_mock":
        if row["reviewer_a"] or row["reviewer_b"] or rule == "MISSED":
            raise ValueError(f"CSV line {line}: not_a_mock requires a detector-only finding")
    elif final not in LABELS:
        raise ValueError(f"CSV line {line}: enter a valid final label")
    if rule == "MISSED" and row["detector_resolved_target"]:
        raise ValueError(f"CSV line {line}: leave the resolved target blank for MISSED")


def agreement(rows):
    pairs = [(row["reviewer_a"], row["reviewer_b"]) for row in rows if row["reviewer_a"]]
    total = len(pairs)
    matches = sum(first == second for first, second in pairs)
    first_counts = Counter(first for first, _ in pairs)
    second_counts = Counter(second for _, second in pairs)
    # estimate chance agreement from how often each reviewer used each label
    chance_numerator = sum(first_counts[label] * second_counts[label] for label in LABELS)
    denominator = total ** 2 - chance_numerator
    kappa = (matches * total - chance_numerator) / denominator if denominator else None
    return total, matches, kappa


def detector_counts(rows, positive_rules):
    counts = Counter()
    for row in rows:
        # skip uncertain labels when counting correct and incorrect flags
        if row["final_label"] == "uncertain":
            continue
        harmful = row["final_label"] == "harmful"
        flagged = row["detector_rule"] in positive_rules
        counts[harmful, flagged] += 1
    return counts[True, True], counts[False, True], counts[True, False]


def percent(numerator, denominator):
    return f"{numerator / denominator:.1%}" if denominator else "undefined"


def print_agreement(rows):
    total, matches, kappa = agreement(rows)
    print(f"Reviewer agreement: {matches}/{total} ({percent(matches, total)})")
    print(f"Cohen's kappa: {kappa:.3f}" if kappa is not None else "Cohen's kappa: undefined")


def print_detector_scores(rows):
    mocks = [row for row in rows if row["final_label"] != "not_a_mock"]
    # a matched patch can still have an unresolved target
    matched = sum(row["detector_rule"] != "MISSED" for row in mocks)
    resolved = sum(bool(row["detector_resolved_target"]) for row in mocks)
    uncertain = sum(row["final_label"] == "uncertain" for row in mocks)
    print(f"Mock instances: {len(mocks)}")
    print(f"Detector findings matched to mocks: {matched}/{len(mocks)}")
    print(f"Mocks with a detector-resolved target: {resolved}/{len(mocks)} ({percent(resolved, len(mocks))})")
    print(f"Uncertain final labels excluded from precision and recall: {uncertain}")
    print(f"Detector findings labeled as not a mock: {len(rows) - len(mocks)}")

    legitimate = [row for row in mocks if row["final_label"] == "legitimate"]
    # both rule sets use all harmful mocks as the recall denominator
    for rules in (("OM001",), ("OM001", "OM002")):
        true_positive, false_positive, false_negative = detector_counts(rows, rules)
        precision = percent(true_positive, true_positive + false_positive)
        recall = percent(true_positive, true_positive + false_negative)
        legitimate_flagged = sum(row["detector_rule"] in rules for row in legitimate)
        print(f"{' + '.join(rules)}: precision {precision}, recall {recall} "
              f"(TP={true_positive}, FP={false_positive}, FN={false_negative})")
        print(f"  Legitimate mocks flagged: {legitimate_flagged}/{len(legitimate)} "
              f"({percent(legitimate_flagged, len(legitimate))})")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv", type=Path, help="CSV with independent labels and matched detector findings")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--agreement-only", action="store_true",
                      help="compare the independent reviewer labels")
    mode.add_argument("--detector-only", action="store_true",
                      help="score detector findings without reviewer agreement")
    args = parser.parse_args()
    try:
        rows = read_rows(args.csv, args.agreement_only)
    except (OSError, ValueError, csv.Error) as exc:
        parser.error(str(exc))
    if not args.detector_only:
        if any(row.get("inventory_status") == "reviewer_a_only" for row in rows):
            parser.error("Reviewer A-only labels require --detector-only")
        print_agreement(rows)
    if not args.agreement_only:
        print_detector_scores(rows)


if __name__ == "__main__":
    main()

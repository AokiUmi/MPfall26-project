"""Score every test file in a folder and collect the results in one table.

    python -m mp_eval.run_all --tests-dir path/to/generated_tests

Test files are found in either layout:
    <case id>-<label>.py           e.g. flask-01-A.py
    <case id>/[test_]<label>.py    e.g. flask-01/test_good.py (the layout of examples/)
Each one is scored with mp_eval.evaluate; the reports go to results/<case>-<label>.json.
results/summary.csv is rebuilt from every report in the folder, so it also keeps earlier runs.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import csv
import hashlib
import json
import sys
from pathlib import Path

from .cases import ROOT, load_cases
from .evaluate import SCHEMA_VERSION, EvaluationError, evaluate, evaluation_fingerprint

SUMMARY_COLUMNS = [
    "case_id",
    "label",
    "tests_total",
    "tests_passed",
    "pass_rate",
    "line_percent",
    "branch_percent",
    "mutants_total",
    "mutants_killed",
    "mutants_timeout",
    "mutants_detected",
    "mutants_survived",
    "mutants_no_tests",
    "mutation_score",
    "workflow_mutation_score",
    "workflow_mutants_total",
    "runtime_seconds",
    "problem",
]


SKIP_FILES = {"conftest.py", "__init__.py"}


def _label_from_stem(stem: str) -> str:
    return (
        stem[len("test_") :]
        if stem.startswith("test_") and len(stem) > len("test_")
        else stem
    )


def find_test_files(
    tests_dir: Path, case_ids, labels=None, only_cases=None
) -> tuple[list[tuple[str, str, Path]], list[str]]:
    """Find test files in either layout. Returns (jobs, names of files that match no case).

    only_cases keeps the jobs of those cases; files of other known cases are left out silently.

    flat:    tests_dir/<case id>-<label>.py          e.g. flask-01-C.py      -> (flask-01, C)
    nested:  tests_dir/<case id>/[test_]<label>.py   e.g. flask-01/test_good.py -> (flask-01, good)
    """
    jobs, unmatched = [], []
    known = set(case_ids)
    # Longest ids first, so "flask-01" is not mistaken for a prefix of "flask-010".
    ordered = sorted(case_ids, key=len, reverse=True)

    for path in sorted(tests_dir.glob("*.py")):
        if path.name in SKIP_FILES:
            continue
        stem = path.stem
        case_id = next(
            (c for c in ordered if stem.startswith(c + "-") and len(stem) > len(c) + 1),
            None,
        )
        if case_id is None:
            unmatched.append(path.name)
        else:
            jobs.append((case_id, stem[len(case_id) + 1 :], path))

    for folder in sorted(p for p in tests_dir.iterdir() if p.is_dir()):
        if folder.name not in known:
            if any(folder.glob("*.py")):
                unmatched.append(folder.name + "/")
            continue
        for path in sorted(folder.glob("*.py")):
            if path.name not in SKIP_FILES:
                jobs.append((folder.name, _label_from_stem(path.stem), path))

    seen = {}
    for (
        case_id,
        label,
        path,
    ) in jobs:  # checked before filtering, so a clash is never hidden
        if (case_id, label) in seen:
            raise EvaluationError(
                f"two files give {case_id} {label}: {seen[(case_id, label)]} and {path}. Rename one of them."
            )
        seen[(case_id, label)] = path
    if labels:
        jobs = [job for job in jobs if job[1] in labels]
    if only_cases:
        jobs = [job for job in jobs if job[0] in only_cases]
    return jobs, unmatched


def _reusable(
    report: dict, case, path: Path, test_timeout=120, mutation_timeout=900
) -> bool:
    """A saved report is reused only if it scored this exact file against this exact case."""
    return (
        report.get("schema_version") == SCHEMA_VERSION
        and report.get("evaluation_fingerprint")
        == evaluation_fingerprint(case, test_timeout, mutation_timeout)
        and report.get("test_file") == str(path.resolve())
        and report.get("test_sha256") == hashlib.sha256(path.read_bytes()).hexdigest()
        and report.get("target") == case.target
        and (report.get("repo") or {}).get("commit") == case.repo.commit
    )


def summary_row(report: dict) -> dict:
    tests, cov, mut = report["tests"], report["coverage"], report["mutation"]
    problems = [
        p
        for p in (
            tests["problem"],
            cov["problem"],
            mut["problem"],
            report.get("workflow_mutation", {}).get("problem"),
        )
        if p
    ]
    return {
        "case_id": report["case_id"],
        "label": report["label"],
        "tests_total": tests["total"],
        "tests_passed": tests["passed"],
        "pass_rate": tests["pass_rate"],
        "line_percent": cov["line_percent"],
        "branch_percent": cov["branch_percent"],
        "mutants_total": mut["total"],
        "mutants_killed": mut["killed"],
        "mutants_timeout": mut["timeout"],
        "mutants_detected": mut["killed"] + mut["timeout"],
        "mutants_survived": mut["survived"],
        "mutants_no_tests": mut["no_tests"],
        "mutation_score": mut["score"],
        "workflow_mutation_score": report.get("workflow_mutation", {}).get("score"),
        "workflow_mutants_total": report.get("workflow_mutation", {}).get("total"),
        "runtime_seconds": report["runtime_seconds"]["total"],
        "problem": " | ".join(p.splitlines()[0] for p in problems),
    }


def _fmt(value) -> str:
    if value is None:
        return "-"
    if isinstance(value, float):
        return f"{value:.2f}"
    return str(value)


def print_table(rows: list[dict]) -> None:
    columns = [
        ("case", "case_id"),
        ("label", "label"),
        ("passed", None),
        ("line %", "line_percent"),
        ("branch %", "branch_percent"),
        ("mutants", None),
        ("score", "mutation_score"),
    ]
    lines = [[name for name, _ in columns]]
    for r in rows:
        lines.append(
            [
                r["case_id"],
                r["label"],
                f"{r['tests_passed']}/{r['tests_total']}",
                _fmt(r["line_percent"]),
                _fmt(r["branch_percent"]),
                f"{r['mutants_detected']}/{r['mutants_total']}",
                _fmt(r["mutation_score"]),
            ]
        )
    widths = [max(len(line[i]) for line in lines) for i in range(len(columns))]
    for n, line in enumerate(lines):
        print("  ".join(cell.ljust(w) for cell, w in zip(line, widths)).rstrip())
        if n == 0:
            print("  ".join("-" * w for w in widths))


def run_all(
    tests_dir,
    out_dir=None,
    *,
    cases_file=None,
    only_cases=None,
    labels=None,
    force=False,
    test_timeout=120,
    mutation_timeout=900,
    log=print,
    workers=1,
) -> tuple[list[dict], list[str]]:
    """Score every <case>-<label>.py in tests_dir. Returns (summary rows, error messages)."""
    tests_dir = Path(tests_dir)
    out_dir = Path(out_dir) if out_dir else ROOT / "results"
    if not tests_dir.is_dir():
        raise EvaluationError(f"tests folder not found: {tests_dir}")
    cases = load_cases(cases_file)
    unknown = sorted(set(only_cases or []) - set(cases))
    if unknown:
        raise EvaluationError(f"unknown case id(s): {', '.join(unknown)}")

    jobs, unmatched = find_test_files(tests_dir, list(cases), labels, only_cases)
    for name in unmatched:
        log(f"skip {name}: not named after a case id in cases.yaml")
    if not jobs:
        raise EvaluationError(
            f"no test files named <case>-<label>.py or <case>/<label>.py in {tests_dir}"
        )

    out_dir.mkdir(parents=True, exist_ok=True)
    rows, errors = [], []

    def work(item):
        i, (case_id, label, path) = item
        report_file = out_dir / f"{case_id}-{label}.json"
        prefix = f"[{i}/{len(jobs)}] {case_id} {label}"
        if report_file.exists() and not force:
            try:
                report = json.loads(report_file.read_text(encoding="utf-8"))
            except ValueError:
                report = {}
            if _reusable(report, cases[case_id], path, test_timeout, mutation_timeout):
                log(
                    f"{prefix}: unchanged since the last run, reusing {report_file.name} (use --force to redo)"
                )
                rows.append(summary_row(report))
                return
        try:
            report = evaluate(
                cases[case_id],
                path,
                label=label,
                test_timeout=test_timeout,
                mutation_timeout=mutation_timeout,
            )
        except Exception as exc:  # one broken file must not stop the batch
            message = (
                str(exc)
                if isinstance(exc, EvaluationError)
                else f"{type(exc).__name__}: {exc}"
            )
            errors.append(f"{case_id} {label}: {message}")
            log(f"{prefix}: error: {message}")
            return
        report_file.write_text(
            json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        row = summary_row(report)
        rows.append(row)
        note = f"  ({row['problem']})" if row["problem"] else ""
        log(
            f"{prefix}: score {_fmt(row['mutation_score'])}, {report['runtime_seconds']['total']}s{note}"
        )

    if workers < 1:
        raise EvaluationError("workers must be positive")
    if workers == 1:
        for item in enumerate(jobs, 1):
            work(item)
    else:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            list(pool.map(work, enumerate(jobs, 1)))

    write_summary(out_dir)
    rows.sort(key=lambda r: (r["case_id"], r["label"]))
    return rows, errors


def write_summary(out_dir: Path) -> list[dict]:
    """Rebuild summary.csv from every report in out_dir, including ones from earlier runs."""
    rows = []
    for report_file in sorted(Path(out_dir).glob("*.json")):
        try:
            report = json.loads(report_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if (
            isinstance(report, dict)
            and "schema_version" in report
            and "mutation" in report
        ):
            rows.append(summary_row(report))
    rows.sort(key=lambda r: (r["case_id"], str(r["label"])))
    with open(Path(out_dir) / "summary.csv", "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=SUMMARY_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    return rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--tests-dir",
        required=True,
        help="folder with <case>-<label>.py files or <case>/<label>.py subfolders",
    )
    parser.add_argument(
        "--out", help="folder for the reports (default: chiahua/results)"
    )
    parser.add_argument("--cases", nargs="+", metavar="ID", help="only these case ids")
    parser.add_argument(
        "--labels", nargs="+", metavar="LABEL", help="only these labels, e.g. A B C"
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=1,
        help="parallel suites, each in separate workspaces",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="score again even if a report already exists",
    )
    parser.add_argument("--cases-file", help="alternative cases.yaml")
    parser.add_argument("--test-timeout", type=int, default=120)
    parser.add_argument("--mutation-timeout", type=int, default=900)
    args = parser.parse_args(argv)

    try:
        rows, errors = run_all(
            args.tests_dir,
            args.out,
            cases_file=args.cases_file,
            only_cases=args.cases,
            labels=args.labels,
            force=args.force,
            test_timeout=args.test_timeout,
            mutation_timeout=args.mutation_timeout,
            workers=args.workers,
        )
    except EvaluationError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print()
    print_table(rows)
    out = Path(args.out) if args.out else ROOT / "results"
    total = len(write_summary(out))
    print(
        f"\n{len(rows)} file(s) in this run. {out / 'summary.csv'} lists all {total} report(s) in {out}."
    )
    if errors:
        print(
            f"{len(errors)} file(s) could not be scored:",
            *errors,
            sep="\n  ",
            file=sys.stderr,
        )
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

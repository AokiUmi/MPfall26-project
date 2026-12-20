"""Paired analysis of final suites, including unusable suites and ceiling effects."""

import argparse
from collections import defaultdict
import csv
import json
from pathlib import Path
import random
import statistics


def analyze(root, seed=2026, draws=10000):
    root = Path(root)
    observations = []
    problems = []
    grouped = defaultdict(dict)
    plan = (
        json.loads((root / "evaluation_plan.json").read_text())
        if (root / "evaluation_plan.json").exists()
        else {}
    )
    stage_cache = {}
    for mapping in sorted(root.glob("*/exported/mapping.json")):
        directory = mapping.parent.parent / "results"
        for row in json.loads(mapping.read_text()):
            report_path = directory / f"{row['case_id']}-{row['label']}.json"
            if not report_path.exists():
                problems.append(
                    {
                        "case_id": row["case_id"],
                        "label": row["label"],
                        "problem": "missing report",
                    }
                )
                continue
            report = json.loads(report_path.read_text())
            tests = report["tests"]
            workflow = report["workflow_mutation"]
            usable = (
                tests["total"] > 0
                and tests["passed"] == tests["total"]
                and not tests["problem"]
            )
            # Infrastructure failures remain missing even for unusable suites.
            score = (
                None
                if workflow["problem"] or workflow["score"] is None
                else (workflow["score"] if usable else 0.0)
            )
            record = {
                k: row[k]
                for k in (
                    "case_id",
                    "model",
                    "repetition",
                    "arm",
                    "OM001",
                    "OM002",
                    "patch_instances",
                )
            }
            initial = None
            if row.get("run"):
                stage_file = Path(row["run"]) / "stages.json"
                if stage_file.exists():
                    if str(stage_file) not in stage_cache:
                        stage_cache[str(stage_file)] = json.loads(
                            stage_file.read_text()
                        )
                    initial = next(
                        (
                            r
                            for r in stage_cache[str(stage_file)]
                            if r["arm"] == "C"
                            and r["round"] == 0
                            and r["repetition"] == row["repetition"]
                            and r["case_id"] == row["case_id"]
                        ),
                        None,
                    )
            initial_feedback = None
            initial_state_reviews = None
            if initial and Path(initial["detector_file"]).exists():
                initial_findings = json.loads(
                    Path(initial["detector_file"]).read_text()
                )["findings"]
                initial_feedback = sum(
                    f["status"] in ("warning", "review") for f in initial_findings
                )
                initial_state_reviews = sum(
                    f["rule_id"] == "STATE_PATCH" and f["status"] == "review"
                    for f in initial_findings
                )
            record.update(
                initial_feedback_findings=initial_feedback,
                initial_state_reviews=initial_state_reviews,
                initial_OM001=initial["OM001"] if initial else None,
                initial_OM002=initial["OM002"] if initial else None,
                initial_patch_instances=initial["patch_instances"] if initial else None,
                repo=report["repo"]["name"],
                usable=bool(usable),
                tests_total=tests["total"],
                tests_passed=tests["passed"],
                pass_rate=tests["pass_rate"],
                target_mutation_score=report["mutation"]["score"],
                workflow_mutation_score=workflow["score"],
                usable_workflow_score=score,
                workflow_mutants=workflow["total"],
                workflow_killed=workflow["killed"],
                workflow_survived=workflow["survived"],
                workflow_no_tests=workflow["no_tests"],
                workflow_other=workflow["other"],
                mutation_timeouts=workflow["timeout"],
                line_percent=report["coverage"]["line_percent"],
                problem=" | ".join(
                    filter(
                        None,
                        [
                            tests["problem"],
                            report["coverage"]["problem"],
                            workflow["problem"],
                        ],
                    )
                ),
            )
            observations.append(record)
            grouped[(row["model"], row["case_id"], row["repetition"])][row["arm"]] = (
                record
            )
            if record["problem"]:
                problems.append(
                    {k: record[k] for k in ("case_id", "arm", "repetition", "problem")}
                )
    contrasts = {}
    models = sorted({o["model"] for o in observations})
    rng = random.Random(seed)
    for model in models:
        for baseline in "AB":
            by_case = defaultdict(list)
            repos = {}
            for (m, case, rep), arms in grouped.items():
                if m != model or not all(a in arms for a in ("C", baseline)):
                    continue
                c, b = arms["C"], arms[baseline]
                if (
                    c["usable_workflow_score"] is None
                    or b["usable_workflow_score"] is None
                ):
                    continue
                by_case[case].append(
                    c["usable_workflow_score"] - b["usable_workflow_score"]
                )
                repos[case] = c["repo"]
            clusters = defaultdict(list)
            for case, values in by_case.items():
                clusters[repos[case]].append(statistics.mean(values))
            if clusters:
                effect = statistics.mean(statistics.mean(v) for v in clusters.values())
                samples = sorted(
                    statistics.mean(
                        statistics.mean(rng.choices(v, k=len(v)))
                        for v in clusters.values()
                    )
                    for _ in range(draws)
                )
                contrasts[f"{model}:C-{baseline}"] = {
                    "mean_difference": effect,
                    "ci95": [
                        samples[int(0.025 * draws)],
                        samples[min(draws - 1, int(0.975 * draws))],
                    ],
                    "paired_case_repetitions": sum(map(len, by_case.values())),
                    "cases": len(by_case),
                    "fully_repeated_cases": sum(
                        len(v) == plan.get("repetitions", 3) for v in by_case.values()
                    ),
                    "repos": len(clusters),
                    "case_repetition_counts": {c: len(v) for c, v in by_case.items()},
                }
    arms = {}
    for arm in "ABC":
        values = [o for o in observations if o["arm"] == arm]
        arms[arm] = {
            "suites": len(values),
            "fully_passing_suites": sum(o["usable"] for o in values),
            "usable_workflow_ceiling_suites": sum(
                o["usable"] and o["workflow_mutation_score"] == 1.0 for o in values
            ),
            "raw_workflow_ceiling_suites": sum(
                o["workflow_mutation_score"] == 1.0 for o in values
            ),
            "mutation_timeouts": sum(o["mutation_timeouts"] for o in values),
            "other_mutant_statuses": sum(o["workflow_other"] for o in values),
            "warnings_OM001": sum(o["OM001"] for o in values),
            "reviews_OM002": sum(o["OM002"] for o in values),
            "missing_primary_scores": sum(
                o["usable_workflow_score"] is None for o in values
            ),
        }
    initials = [
        o
        for o in observations
        if o["arm"] == "C" and o["initial_feedback_findings"] is not None
    ]
    mechanism = {
        "paired_units_with_initial_report": len(initials),
        "paired_units_with_initial_warning_or_review": sum(
            o["initial_feedback_findings"] > 0 for o in initials
        ),
        "paired_units_with_initial_internal_mock_finding": sum(
            o["initial_OM001"] + o["initial_OM002"] > 0 for o in initials
        ),
        "paired_units_with_only_state_review": sum(
            o["initial_feedback_findings"] > 0
            and o["initial_OM001"] + o["initial_OM002"] == 0
            for o in initials
        ),
        "note": "Descriptive exposure check; empty or state-only feedback is not by itself evidence of harmful callable-mock repair.",
    }
    return {
        "feedback_exposure": mechanism,
        "schema_version": "1.0",
        "expected_suites": plan.get("expected_suites"),
        "evaluated_suites": len(observations),
        "missing_suites": max(
            0, plan.get("expected_suites", len(observations)) - len(observations)
        ),
        "observations": observations,
        "arms": arms,
        "paired_contrasts": contrasts,
        "problems": problems,
        "bootstrap": {
            "draws": draws,
            "seed": seed,
            "unit": "case within repository; equal repository weights",
        },
        "limitations": [
            "Only three selected repositories; case bootstrap is not population-level uncertainty.",
            "Raw scores exclude failing tests; usable scores penalize unusable suites.",
            "Timeout mutants count as detected; equivalent mutants are not adjudicated.",
            "Human detector accuracy and agreement remain pending independent labels.",
        ],
    }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("evaluation")
    p.add_argument("--out", required=True)
    args = p.parse_args()
    result = analyze(args.evaluation)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "analysis.json").write_text(json.dumps(result, indent=2) + "\n")
    if result["observations"]:
        with (out / "observations.csv").open("w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(result["observations"][0]))
            writer.writeheader()
            writer.writerows(result["observations"])
    lines = [
        "# Expanded study results",
        "",
        f"Evaluated {len(result['observations'])} final suites; expected {result['expected_suites']}; missing {result['missing_suites']}. Infrastructure and test problems are retained in analysis.json.",
        "",
        "| Arm | Suites | Entire suite passes | Raw workflow score = 1 | Missing primary score |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    for arm, row in result["arms"].items():
        lines.append(
            f"| {arm} | {row['suites']} | {row['fully_passing_suites']} | {row['raw_workflow_ceiling_suites']} | {row['missing_primary_scores']} |"
        )
    lines += [
        "",
        "Paired differences use usable workflow mutation score, averaged within case and repository with equal repository weights.",
    ]
    for name, row in result["paired_contrasts"].items():
        lines += [
            "",
            f"- {name}: {row['mean_difference']:.4f}; 95% case-bootstrap interval [{row['ci95'][0]:.4f}, {row['ci95'][1]:.4f}]; {row['paired_case_repetitions']} pairs across {row['cases']} cases and {row['repos']} repositories.",
        ]
    lines += [
        "",
        f"Initial detector feedback was available for {result['feedback_exposure']['paired_units_with_initial_report']} paired units; {result['feedback_exposure']['paired_units_with_initial_warning_or_review']} had a warning or review; {result['feedback_exposure']['paired_units_with_initial_internal_mock_finding']} concerned target/internal replacement candidates. Empty or state-only feedback is not by itself evidence of harmful callable-mock repair.",
    ]
    lines += [
        "",
        "Mutant timeouts count as detected. Other statuses remain in the denominator without counting as detected; counts are retained in the CSV and JSON. These repeated mutant observations are not independent benchmark cases.",
        "",
        "A positive estimate alone does not establish a reliable improvement. Read the interval, missing results, pass rates, ceiling rate and selected-repository limitations together. Independent human annotations are still required for precision, recall and agreement.",
        "",
    ]
    (out / "RESULTS.md").write_text("\n".join(lines))


if __name__ == "__main__":
    main()

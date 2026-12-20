"""Paired A/B/C experiments with immutable, inspectable artifacts."""

import csv
import json
import platform
import os
import tempfile
import re
import time
from pathlib import Path

from mock_detector.detector import SCHEMA_VERSION, analyze

from . import __version__
from .manifest import digest
from .prompts import PROMPT_VERSION, request


def write_json(path, value):
    """Replace checkpoints atomically, so interruptions cannot truncate saved JSON."""
    path = Path(path)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=".checkpoint-",
            suffix=".tmp",
            delete=False,
        ) as file:
            temporary = Path(file.name)
            file.write(json.dumps(value, indent=2, ensure_ascii=False) + "\n")
            file.flush()
            os.fsync(file.fileno())
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def extract_code(text):
    # Accept exactly one fenced file, never guess which of several blocks to run.
    match = re.fullmatch(r"\s*```(?:python|py)?\s*\n(.*?)\n```\s*", text, re.DOTALL)
    if match and "```" not in match[1]:
        text = match[1]
    return text.strip() + "\n"


def inspect_test(path, case):
    report = {
        "schema_version": SCHEMA_VERSION,
        "files_scanned": 0,
        "findings": [],
        "errors": [],
    }
    try:
        report["findings"] = analyze(
            path,
            targets=[case["target"]],
            source_root=case["source_root"],
            boundaries=case["boundaries"],
        )
        report["files_scanned"] = 1
    except (SyntaxError, ValueError, OSError) as exc:
        report["errors"].append({"file": str(path), "message": str(exc)})
    return report


def plan(cases, models, repetitions, rounds, max_output_tokens):
    if (
        not models
        or len(models) != len(set(models))
        or any(not m.strip() for m in models)
    ):
        raise ValueError("Provide unique, nonempty model IDs")
    if repetitions < 1 or rounds < 0 or max_output_tokens < 16:
        raise ValueError(
            "repetitions must be positive, tokens >= 16, and rounds nonnegative"
        )
    pairs = len(cases) * len(models) * repetitions
    return {
        "cases": len(cases),
        "models": models,
        "repetitions": repetitions,
        "revision_rounds": rounds,
        "logical_calls_per_arm": rounds + 1,
        "logical_calls": pairs * 3 * (rounds + 1),
        "physical_calls": pairs * (1 + 3 * rounds),
        "max_output_tokens_per_call": max_output_tokens,
        "max_total_output_tokens": pairs * (1 + 3 * rounds) * max_output_tokens,
        "note": "Initial generation shared by A/B/C. No automatic retries or outcome-based selection.",
    }


def run(
    cases,
    manifest_hash,
    models,
    provider,
    out,
    repetitions=1,
    rounds=1,
    max_output_tokens=8192,
    include_unknown=False,
    resume=False,
):
    budget = plan(cases, models, repetitions, rounds, max_output_tokens)
    if provider.name == "synthetic-demo" and any(c["kind"] != "demo" for c in cases):
        raise ValueError(
            "Synthetic provider is restricted to explicitly marked demo cases"
        )
    out = Path(out).resolve()
    # Results must not alter the pinned checkout or be indexed as project source.
    for case in cases:
        if out.is_relative_to(Path(case["repository_root"])):
            raise ValueError("Write results outside benchmark/demo repository roots")
    import mock_detector.detector as detector

    metadata = {
        "schema_version": "1.0",
        "pipeline_version": __version__,
        "prompt_version": PROMPT_VERSION,
        "provider": provider.name,
        "provider_configuration": provider.configuration()
        if hasattr(provider, "configuration")
        else {},
        "synthetic": provider.name == "synthetic-demo",
        "python": platform.python_version(),
        "manifest_sha256": manifest_hash,
        "detector_schema_version": SCHEMA_VERSION,
        "detector_sha256": digest(Path(detector.__file__).read_bytes()),
        "pipeline_source_sha256": {
            p.name: digest(p.read_bytes())
            for p in sorted(Path(__file__).parent.glob("*.py"))
        },
        "budget": budget,
        "include_unknown_in_feedback": include_unknown,
        "cases": cases,
        "status": "running",
        "completed_physical_calls": 0,
        "attempted_physical_calls": 0,
        "reused_physical_calls": 0,
        "evaluation_status": "not_run",
    }
    if resume:
        saved = json.loads((out / "run.json").read_text(encoding="utf-8"))
        mutable = {
            "status",
            "completed_physical_calls",
            "attempted_physical_calls",
            "reused_physical_calls",
            "error",
        }
        if {k: v for k, v in metadata.items() if k not in mutable} != {
            k: v for k, v in saved.items() if k not in mutable
        }:
            raise ValueError(
                "Resume configuration/source/provider differs from saved run"
            )
        metadata["completed_physical_calls"] = saved["completed_physical_calls"]
        metadata["attempted_physical_calls"] = saved["attempted_physical_calls"]
        metadata["reused_physical_calls"] = saved.get("reused_physical_calls", 0)
    else:
        out.mkdir(parents=True, exist_ok=False)
    write_json(out / "run.json", metadata)
    rows = []
    try:
        for model_index, model in enumerate(models):
            for case in cases:
                for repetition in range(repetitions):
                    base = (
                        out
                        / f"model_{model_index:02d}"
                        / case["id"]
                        / f"rep_{repetition:03d}"
                    )

                    def stage(arm, iteration, previous=None, report=None):
                        location = base / arm / f"round_{iteration:02d}"
                        location.mkdir(parents=True, exist_ok=resume)
                        messages = request(case, arm, previous, report, include_unknown)
                        expected_request = {
                            "model": model,
                            "max_output_tokens": max_output_tokens,
                            "messages": messages,
                        }
                        if resume and (location / "stage.json").exists():
                            cached = json.loads((location / "request.json").read_text())
                            if cached != expected_request:
                                raise ValueError(f"Cached request changed: {location}")
                            code = extract_code((location / "response.txt").read_text())
                            if (location / "test_generated.py").read_text() != code:
                                raise ValueError(f"Cached test changed: {location}")
                            findings = inspect_test(
                                location / "test_generated.py", case
                            )
                            if findings != json.loads(
                                (location / "detector.json").read_text()
                            ):
                                raise ValueError(
                                    f"Cached detector report changed: {location}"
                                )
                            row = json.loads((location / "stage.json").read_text())
                            return code, findings, row
                        write_json(location / "request.json", expected_request)
                        metadata["attempted_physical_calls"] += 1
                        write_json(out / "run.json", metadata)
                        started = time.monotonic()
                        try:
                            if hasattr(provider, "complete_stage"):
                                response, raw = provider.complete_stage(
                                    model,
                                    messages,
                                    max_output_tokens,
                                    {
                                        "case_id": case["id"],
                                        "repetition": repetition,
                                        "arm": arm,
                                        "round": iteration,
                                    },
                                )
                            else:
                                response, raw = provider.complete(
                                    model, messages, max_output_tokens
                                )
                        except Exception as exc:
                            if getattr(exc, "request_sent", True) is False:
                                metadata["attempted_physical_calls"] -= 1
                            if hasattr(exc, "raw"):
                                write_json(location / "response.json", exc.raw)
                            write_json(
                                location / "error.json",
                                {
                                    "type": type(exc).__name__,
                                    "message": str(exc),
                                    "request_sent": getattr(exc, "request_sent", True),
                                    "elapsed_seconds": time.monotonic() - started,
                                },
                            )
                            raise
                        elapsed = time.monotonic() - started
                        if raw.get("artifact_reuse"):
                            metadata["reused_physical_calls"] += 1
                            metadata["attempted_physical_calls"] -= 1
                        metadata["completed_physical_calls"] += 1
                        write_json(location / "response.json", raw)
                        (location / "response.txt").write_text(
                            response, encoding="utf-8"
                        )
                        code = extract_code(response)
                        test_path = location / "test_generated.py"
                        test_path.write_text(code, encoding="utf-8")
                        findings = inspect_test(test_path, case)
                        write_json(location / "detector.json", findings)
                        row = {
                            "case_id": case["id"],
                            "kind": case["kind"],
                            "scope": case["scope"],
                            "model": model,
                            "repetition": repetition,
                            "arm": arm,
                            "round": iteration,
                            "test_file": str(test_path),
                            "source_root": case["source_root"],
                            "target": case["target"],
                            "detector_file": str(location / "detector.json"),
                            "syntax_valid": not bool(findings["errors"]),
                            "patch_instances": len(findings["findings"]),
                            "OM001": sum(
                                f["rule_id"] == "OM001" for f in findings["findings"]
                            ),
                            "OM002": sum(
                                f["rule_id"] == "OM002" for f in findings["findings"]
                            ),
                            "elapsed_seconds": elapsed,
                            "usage": raw.get("usage"),
                            "artifact_reuse": raw.get("artifact_reuse"),
                            "evaluation_status": "not_run",
                            "shared_initial": False,
                        }
                        write_json(location / "stage.json", row)
                        (location / "error.json").unlink(missing_ok=True)
                        # Persist progress after each successful request.
                        write_json(out / "run.json", metadata)
                        return code, findings, row

                    initial, initial_report, initial_row = stage("initial", 0)
                    states = {arm: (initial, initial_report) for arm in "ABC"}
                    for arm in "ABC":
                        rows.append(dict(initial_row, arm=arm, shared_initial=True))
                    for iteration in range(1, rounds + 1):
                        for arm in "ABC":
                            previous, feedback = states[arm]
                            code, report, row = stage(
                                arm,
                                iteration,
                                previous if arm != "A" else None,
                                feedback if arm == "C" else None,
                            )
                            states[arm] = code, report
                            rows.append(row)
        metadata["status"] = "completed"
    except Exception as exc:
        metadata.update(
            status="budget_stopped"
            if getattr(exc, "budget_stopped", False)
            else "failed",
            error={"type": type(exc).__name__, "message": str(exc)},
        )
        raise
    finally:
        write_json(out / "run.json", metadata)
        write_json(out / "stages.json", rows)
        finals = [r for r in rows if r["round"] == rounds]
        write_json(out / "finals.json", finals)
        if finals:
            # Structured usage remains in JSON; CSV is an evaluation handoff index.
            columns = [key for key in finals[0] if key != "usage"]
            with (out / "finals.csv").open("w", newline="", encoding="utf-8") as file:
                writer = csv.DictWriter(file, fieldnames=columns, extrasaction="ignore")
                writer.writeheader()
                writer.writerows(finals)
            # Compatible with Nikola's scorer. Humans must add missed instances
            # independently before measuring recall; this is only a starting sheet.
            columns = [
                "case_id",
                "test_file",
                "line",
                "column",
                "test_name",
                "function_under_test",
                "patch_target",
                "reviewer_a",
                "reviewer_b",
                "final_label",
                "reason",
                "detector_rule",
                "detector_resolved_target",
            ]
            with (out / "annotation_template.csv").open(
                "w", newline="", encoding="utf-8"
            ) as file:
                writer = csv.DictWriter(file, fieldnames=columns)
                writer.writeheader()
                for row in finals:
                    for finding in json.loads(Path(row["detector_file"]).read_text())[
                        "findings"
                    ]:
                        writer.writerow(
                            {
                                "case_id": row["case_id"],
                                "test_file": row["test_file"],
                                "line": finding["line"],
                                "column": finding["column"],
                                "test_name": finding["test"],
                                "function_under_test": row["target"],
                                "patch_target": finding["target"],
                                "detector_rule": finding["rule_id"],
                                "detector_resolved_target": finding["resolved_target"],
                            }
                        )
    return metadata

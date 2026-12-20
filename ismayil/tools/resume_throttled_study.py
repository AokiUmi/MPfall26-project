"""Audited operator recovery for explicit Bedrock rate-limit rejections.

Run only after an earlier study process has stopped. Frozen requests, prompts and
source are verified by the original runner. This never retries model output or an
ambiguous transport failure. The user authorized the finite paid study; this tool
only reschedules unprocessed rate-limit rejections, up to eight per call.
"""

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import threading

from llm_pipeline.manifest import load_manifest
from llm_pipeline.providers import BedrockConverseProvider
from llm_pipeline.runner import run
from llm_pipeline.replay import VerifiedReuseProvider
from llm_pipeline.study import usage_cost


from llm_pipeline.pacing import PacedProvider, Scheduler


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("study")
    parser.add_argument("--workers", type=int, default=3)
    parser.add_argument("--min-request-interval", type=float, default=20)
    args = parser.parse_args()
    if args.workers < 1 or args.min_request_interval < 1:
        parser.error(
            "Positive workers and an interval of at least one second are required"
        )
    out = Path(args.study).resolve()
    config = json.loads((out / "study.json").read_text())
    package = Path(__import__("llm_pipeline").__file__).parent
    hashes = {
        p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in package.glob("*.py")
    }
    if hashes != config["source_sha256"]:
        raise ValueError("Frozen generation code changed; refusing recovery")
    cases, manifest_hash = load_manifest(config["manifest"], max_context_chars=350000)
    if manifest_hash != config["manifest_sha256"]:
        raise ValueError("Manifest changed")
    lock = threading.Lock()
    log_path = out / "operator_attempts.jsonl"

    def log(row):
        row["utc"] = datetime.now(timezone.utc).isoformat()
        with lock, log_path.open("a") as f:
            f.write(json.dumps(row) + "\n")

    log(
        {
            "operator_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            "workers": args.workers,
            "initial_interval_seconds": args.min_request_interval,
            "outcome": "operator_start",
        }
    )
    scheduler = Scheduler(args.min_request_interval)

    def job(case):
        destination = out / case["id"]
        saved = destination / "run.json"
        if saved.exists():
            meta = json.loads(saved.read_text())
            if meta["status"] == "completed":
                return "already completed"
            error = meta.get("error", {})
            if error.get("type") == "ProviderResponseError" or (
                error.get("type") == "RuntimeError"
                and not error.get("message", "").startswith(
                    "Bedrock ThrottlingException:"
                )
            ):
                raise ValueError(
                    "Non-throttle provider failure requires explicit billing/output review"
                )
        provider = PacedProvider(
            BedrockConverseProvider(region=config["region"], timeout=600),
            scheduler,
            log,
            case["id"],
        )
        if config.get("reuse_from"):
            provider = VerifiedReuseProvider(
                provider, [Path(p) / case["id"] for p in config["reuse_from"]]
            )
        return run(
            [case],
            manifest_hash,
            [config["model"]],
            provider,
            destination,
            repetitions=config["repetitions"],
            rounds=1,
            max_output_tokens=config["max_output_tokens"],
            resume=saved.exists(),
        )["status"]

    failures = []
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = {pool.submit(job, c): c["id"] for c in cases}
        for future in as_completed(futures):
            case_id = futures[future]
            try:
                print(case_id + ": " + future.result(), flush=True)
            except Exception as exc:
                failures.append(
                    {"case_id": case_id, "type": type(exc).__name__, "error": str(exc)}
                )
                print(case_id + ": failed: " + str(exc), flush=True)
            (out / "operator_progress.json").write_text(
                json.dumps({"failures": failures, **usage_cost(out)}, indent=2) + "\n"
            )
    return bool(failures)


if __name__ == "__main__":
    raise SystemExit(main())

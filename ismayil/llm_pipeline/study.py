"""Run a finite, resumable multi-case study; preserve failures and every API response.

The output folder is outside all benchmark checkouts. There are no model retries,
no execution feedback, and no selection of a final suite by evaluation outcome.
"""

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import json
from pathlib import Path
import time
import threading
from datetime import datetime, timezone

from .pacing import PacedProvider, Scheduler
from .replay import VerifiedReuseProvider

from .manifest import load_manifest
from .providers import BedrockConverseProvider
from .runner import run


def usage_cost(directory):
    """Report incremental billing separately from equivalent full generation cost."""
    keys = (
        "inputTokens",
        "outputTokens",
        "cacheReadInputTokens",
        "cacheWriteInputTokens",
    )
    usage, new_usage = dict.fromkeys(keys, 0), dict.fromkeys(keys, 0)
    reused = 0
    for path in Path(directory).rglob("response.json"):
        raw = json.loads(path.read_text())
        data = raw.get("usage", {}) or {}
        reused += bool(raw.get("artifact_reuse"))
        for name in keys:
            usage[name] += data.get(name, 0)
            if not raw.get("artifact_reuse"):
                new_usage[name] += data.get(name, 0)

    def price(tokens):
        return round(
            sum(tokens[k] * p / 1e6 for k, p in zip(keys, (4.4, 22, 0.22, 5.5))), 6
        )

    return {
        "usage": usage,
        "new_usage": new_usage,
        "reused_responses": reused,
        "estimated_usd": price(new_usage),
        "equivalent_usd": price(usage),
        "pricing": "Kimi US Standard; excludes transport failures with unknown billing",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest")
    parser.add_argument("--out", required=True)
    parser.add_argument("--model", default="us.moonshotai.kimi-k3.1")
    parser.add_argument("--region", default="us-east-2")
    parser.add_argument("--repetitions", type=int, default=3)
    parser.add_argument("--workers", type=int, default=3)
    parser.add_argument("--max-output-tokens", type=int, default=32768)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--reuse-from", nargs="*", default=[])
    parser.add_argument("--request-interval", type=float, default=20)
    args = parser.parse_args()
    if args.workers < 1 or args.repetitions < 1 or args.request_interval < 1:
        parser.error("workers and repetitions must be positive")
    if args.model != "us.moonshotai.kimi-k3.1":
        parser.error(
            "This study freezes Kimi US Standard pricing and provider-default maximum reasoning"
        )
    cases, manifest_hash = load_manifest(args.manifest, max_context_chars=350000)
    out = Path(args.out).resolve()
    config = {k: v for k, v in vars(args).items() if k not in ("resume", "workers")}
    config["manifest_sha256"] = manifest_hash
    config["source_sha256"] = {
        p.name: hashlib.sha256(p.read_bytes()).hexdigest()
        for p in Path(__file__).parent.glob("*.py")
    }
    config["design"] = (
        "Paired A/B/C; shared initial; one revision; fixed final; no execution feedback; 3 arms per case/rep"
    )
    if args.resume:
        if json.loads((out / "study.json").read_text()) != config:
            raise ValueError(
                "Frozen study configuration or code changed; use a separate study directory"
            )
    else:
        out.mkdir(parents=True, exist_ok=False)
        (out / "study.json").write_text(json.dumps(config, indent=2) + "\n")
    scheduler = Scheduler(args.request_interval)
    audit_lock = threading.Lock()

    def audit(row):
        row["utc"] = datetime.now(timezone.utc).isoformat()
        with audit_lock, (out / "operator_attempts.jsonl").open("a") as file:
            file.write(json.dumps(row) + "\n")

    def job(case):
        destination = out / case["id"]
        meta_path = destination / "run.json"
        if meta_path.exists():
            if not args.resume:
                raise ValueError(f"Existing run: {destination}")
            # run() verifies source/configuration even when all calls are cached.
        provider = PacedProvider(
            BedrockConverseProvider(region=args.region, timeout=600),
            scheduler,
            audit,
            case["id"],
        )
        if args.reuse_from:
            provider = VerifiedReuseProvider(
                provider, [Path(p) / case["id"] for p in args.reuse_from]
            )
        return run(
            [case],
            manifest_hash,
            [args.model],
            provider,
            destination,
            repetitions=args.repetitions,
            rounds=1,
            max_output_tokens=args.max_output_tokens,
            resume=meta_path.exists(),
        )

    errors = []
    started = time.time()
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = {pool.submit(job, c): c["id"] for c in cases}
        for future in as_completed(futures):
            case_id = futures[future]
            try:
                result = future.result()
                print(
                    f"{case_id}: {result['status']}; {result['completed_physical_calls']} calls",
                    flush=True,
                )
            except Exception as exc:
                errors.append(
                    {"case_id": case_id, "error": str(exc), "type": type(exc).__name__}
                )
                print(f"{case_id}: failed: {type(exc).__name__}: {exc}", flush=True)
            (out / "progress.json").write_text(
                json.dumps(
                    {
                        "errors": errors,
                        "elapsed_seconds": time.time() - started,
                        **usage_cost(out),
                    },
                    indent=2,
                )
                + "\n"
            )
    return bool(errors)


if __name__ == "__main__":
    raise SystemExit(main())

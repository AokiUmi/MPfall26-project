import argparse
import json
import sys

from .manifest import load_manifest
from .budget import BudgetedProvider
from .providers import BedrockConverseProvider, BedrockOpenAIProvider, DemoProvider, OpenAIProvider
from .runner import plan, run


def main(argv=None):
    parser = argparse.ArgumentParser(description="Generate and revise tests without executing generated code")
    parser.add_argument("command", choices=["validate", "plan", "run"])
    parser.add_argument("manifest")
    parser.add_argument("--models", nargs="+", help="Provider-specific model IDs; Converse defaults to Nova 2 Lite")
    parser.add_argument("--provider", choices=["openai", "bedrock", "bedrock-converse"], default="openai")
    parser.add_argument("--region", help="AWS region for Bedrock key; falls back to AWS_REGION/AWS_DEFAULT_REGION")
    parser.add_argument("--repetitions", type=int, default=1)
    parser.add_argument("--rounds", type=int, default=1)
    parser.add_argument("--max-output-tokens", type=int, default=8192)
    parser.add_argument("--max-context-chars", type=int, default=120000)
    parser.add_argument("--include-unknown", action="store_true")
    parser.add_argument("--offline-demo", action="store_true", help="Synthetic smoke data; never real experimental evidence")
    parser.add_argument("--out", help="New results directory outside input repositories")
    parser.add_argument("--resume", action="store_true", help="Reuse completed stages; explicitly retry unfinished requests")
    parser.add_argument("--max-cost-usd", type=float, help="Estimated standard-tier spending ceiling for a new run")
    parser.add_argument("--input-price-per-million", type=float)
    parser.add_argument("--output-price-per-million", type=float)
    parser.add_argument("--cache-read-price-per-million", type=float)
    parser.add_argument("--cache-write-price-per-million", type=float)
    parser.add_argument("--already-spent-usd", type=float, default=0)
    args = parser.parse_args(argv)
    defaults = {"openai": "gpt-5.2-2025-12-11", "bedrock": "us.openai.gpt-5.4",
                "bedrock-converse": "us.amazon.nova-2-lite-v1:0"}
    models = args.models or [defaults[args.provider]]
    try:
        cases, manifest_hash = load_manifest(args.manifest, args.max_context_chars)
        budget = plan(cases, models, args.repetitions, args.rounds, args.max_output_tokens)
        if args.command == "validate":
            print(json.dumps({"valid": True, "case_ids": [c["id"] for c in cases],
                              "benchmark_cases": sum(c["kind"] == "benchmark" for c in cases),
                              "demo_cases": sum(c["kind"] == "demo" for c in cases)}, indent=2))
        elif args.command == "plan":
            print(json.dumps(budget, indent=2))
        else:
            if not args.out:
                parser.error("run requires --out (a new directory)")
            if args.offline_demo:
                provider = DemoProvider()
            elif args.provider == "bedrock":
                provider = BedrockOpenAIProvider(args.region)
            elif args.provider == "bedrock-converse":
                provider = BedrockConverseProvider(args.region)
            else:
                provider = OpenAIProvider()
            prices = (args.max_cost_usd, args.input_price_per_million, args.output_price_per_million)
            if any(value is not None for value in prices):
                if not all(value is not None for value in prices):
                    raise ValueError("Cost guard requires budget and both per-million token prices")
                if args.resume:
                    raise ValueError("Cost-guarded resume needs billing reconciliation; start a new budgeted run")
                provider = BudgetedProvider(provider, *prices, args.cache_read_price_per_million,
                                            args.cache_write_price_per_million, args.already_spent_usd)
            metadata = run(cases, manifest_hash, models, provider, args.out,
                           args.repetitions, args.rounds, args.max_output_tokens, args.include_unknown, args.resume)
            print(json.dumps({"status": metadata["status"], "synthetic": metadata["synthetic"],
                              "physical_calls": metadata["completed_physical_calls"], "output": args.out}, indent=2))
    except (ValueError, OSError, KeyError, TypeError, RuntimeError) as exc:
        print(f"Pipeline error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())

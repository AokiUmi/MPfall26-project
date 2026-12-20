"""Reuse a paid response only at the same scheduled stage and identical request.

No outcome metrics are consulted. A response from one repetition may never stand
in for another. Re-inspection uses the current detector; changed C feedback must
produce a new request and therefore a new response.
"""

import copy
import hashlib
import json
from pathlib import Path

from .runner import extract_code


class ReuseValidationError(ValueError):
    request_sent = False


class VerifiedReuseProvider:
    def __init__(self, provider, source_runs):
        self.provider = provider
        self.source_runs = [Path(p).resolve() for p in source_runs]
        self.name = provider.name

    def configuration(self):
        return {
            **self.provider.configuration(),
            "artifact_reuse": {
                "policy": "same-stage-and-byte-equivalent-request; never select by outcomes",
                "source_runs": [str(p) for p in self.source_runs],
            },
        }

    def complete(self, *args):
        raise ReuseValidationError(
            "Verified response reuse requires an explicit scheduled stage identity"
        )

    def complete_stage(self, model, messages, max_output_tokens, context):
        expected = {
            "model": model,
            "messages": messages,
            "max_output_tokens": max_output_tokens,
        }
        candidates = []
        for root in self.source_runs:
            meta_file = root / "run.json"
            if not meta_file.exists():
                continue
            meta = json.loads(meta_file.read_text())
            if meta.get("synthetic") or meta.get("provider") != self.name:
                raise ReuseValidationError(
                    "Response reuse requires a non-synthetic run from the same provider"
                )
            previous_configuration = meta.get("provider_configuration", {})
            current_configuration = self.provider.configuration()
            if any(
                previous_configuration.get(k) != current_configuration.get(k)
                for k in ("region", "endpoint", "reasoning_effort", "authentication")
            ):
                raise ReuseValidationError(
                    "Provider region, endpoint, reasoning, or authentication differs"
                )
            models = meta["budget"]["models"]
            if model not in models:
                continue
            stage = (
                root
                / f"model_{models.index(model):02d}"
                / context["case_id"]
                / f"rep_{context['repetition']:03d}"
                / context["arm"]
                / f"round_{context['round']:02d}"
            )
            if not (stage / "stage.json").exists():
                continue
            saved = json.loads((stage / "stage.json").read_text())
            if any(saved[k] != v for k, v in dict(context, model=model).items()):
                raise ReuseValidationError(f"Cached stage identity changed: {stage}")
            if json.loads((stage / "request.json").read_text()) != expected:
                continue
            raw = json.loads((stage / "response.json").read_text())
            if raw.get("artifact_reuse"):
                continue
            if raw.get("stopReason") not in ("end_turn", "stop_sequence"):
                raise ReuseValidationError(
                    "Only original, complete Bedrock responses can be imported"
                )
            text = (stage / "response.txt").read_text()
            raw_text = "\n".join(
                p["text"]
                for p in raw.get("output", {}).get("message", {}).get("content", [])
                if "text" in p
            )
            if raw_text != text or (
                stage / "test_generated.py"
            ).read_text() != extract_code(text):
                raise ReuseValidationError(
                    f"Cached response/test was modified: {stage}"
                )
            candidates.append((stage, text, raw))
        if len(candidates) > 1:
            raise ReuseValidationError(
                "Multiple source artifacts for the same stage; refusing to choose a response"
            )
        if candidates:
            stage, text, raw = candidates[0]
            raw = copy.deepcopy(raw)
            raw["artifact_reuse"] = {
                "source_response": str(stage / "response.json"),
                "source_response_sha256": hashlib.sha256(
                    (stage / "response.json").read_bytes()
                ).hexdigest(),
                "request_sha256": hashlib.sha256(
                    json.dumps(expected, sort_keys=True).encode()
                ).hexdigest(),
                "stage": context,
                "billed_in_this_run": False,
            }
            if "pipeline_cost_estimate" in raw:
                raw["artifact_reuse"]["source_pipeline_cost_estimate"] = raw.pop("pipeline_cost_estimate")
            return text, raw
        return self.provider.complete(model, messages, max_output_tokens)

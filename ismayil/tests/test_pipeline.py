import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from llm_pipeline.__main__ import main
from llm_pipeline.budget import BudgetedProvider
from llm_pipeline.manifest import load_manifest
from llm_pipeline.prompts import request
from llm_pipeline.providers import BedrockConverseProvider, BedrockOpenAIProvider, DemoProvider, OpenAIProvider, ProviderResponseError
from llm_pipeline.runner import extract_code, inspect_test, plan, run


EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "demo.json"


class RecordingProvider(DemoProvider):
    def __init__(self):
        self.calls = []

    def complete(self, model, messages, max_output_tokens):
        self.calls.append((model, messages))
        return super().complete(model, messages, max_output_tokens)


class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.cases, self.manifest_hash = load_manifest(EXAMPLE)

    def test_paired_budget_feedback_isolation_and_artifacts(self):
        provider = RecordingProvider()
        output = self.root / "results"
        metadata = run(self.cases, self.manifest_hash, ["m1", "m2"], provider, output,
                       repetitions=2, rounds=2)
        self.assertEqual(len(provider.calls), 28)  # 2 models * 2 repetitions * (1 + 3*2)
        self.assertEqual(metadata["budget"]["logical_calls"], 36)
        self.assertEqual(metadata["completed_physical_calls"], 28)
        finals = json.loads((output / "finals.json").read_text())
        self.assertEqual(len(finals), 12)
        self.assertTrue(all(row["round"] == 2 for row in finals))
        for row in finals:
            self.assertTrue(Path(row["test_file"]).is_file())
            self.assertEqual(row["evaluation_status"], "not_run")
            self.assertEqual(row["OM001"], 0 if row["arm"] == "C" else 1)
        for offset in range(0, 28, 7):
            initial = provider.calls[offset][1]
            for round_index in range(2):
                a, b, c = [provider.calls[offset + 1 + round_index*3 + i][1] for i in range(3)]
                self.assertEqual(a, initial)
                self.assertNotIn("static_detector_feedback", b[-1]["content"])
                self.assertIn("previous_test_file", b[-1]["content"])
                self.assertIn("static_detector_feedback", c[-1]["content"])
        self.assertEqual(metadata["status"], "completed")
        self.assertTrue((output / "finals.csv").exists())
        with self.assertRaises(FileExistsError):
            run(self.cases, self.manifest_hash, ["m1"], provider, output)

    def test_syntax_failure_is_recorded_and_sent_to_guided_arm(self):
        class InvalidFirst(RecordingProvider):
            def complete(self, model, messages, max_output_tokens):
                if not self.calls:
                    self.calls.append((model, messages))
                    return "def broken(", {"usage": {"output_tokens": 3}}
                return super().complete(model, messages, max_output_tokens)
        provider = InvalidFirst()
        run(self.cases, self.manifest_hash, ["m"], provider, self.root / "results")
        guided_task = json.loads(provider.calls[3][1][-1]["content"].split("\n\n", 1)[1])
        self.assertTrue(guided_task["static_detector_feedback"]["errors"])
        self.assertEqual(guided_task["static_detector_feedback"]["findings"], [])

    def test_failure_preserves_artifacts_and_does_not_retry(self):
        class FailProvider(RecordingProvider):
            def complete(self, model, messages, max_output_tokens):
                if self.calls:
                    raise RuntimeError("rate limit")
                return super().complete(model, messages, max_output_tokens)
        provider = FailProvider()
        output = self.root / "results"
        with self.assertRaisesRegex(RuntimeError, "rate limit"):
            run(self.cases, self.manifest_hash, ["m"], provider, output)
        metadata = json.loads((output / "run.json").read_text())
        self.assertEqual(metadata["status"], "failed")
        self.assertEqual(metadata["completed_physical_calls"], 1)
        self.assertEqual(len(list(output.rglob("error.json"))), 1)
        self.assertEqual(len(list(output.rglob("test_generated.py"))), 1)

    def test_resume_reuses_complete_stages_and_rejects_configuration_drift(self):
        class FailOnce(RecordingProvider):
            def complete(self, model, messages, max_output_tokens):
                if len(self.calls) == 2:
                    self.calls.append((model, messages))
                    raise RuntimeError("interrupted")
                return super().complete(model, messages, max_output_tokens)
        provider = FailOnce()
        output = self.root / "results"
        with self.assertRaises(RuntimeError):
            run(self.cases, self.manifest_hash, ["m"], provider, output)
        with self.assertRaisesRegex(ValueError, "differs"):
            run(self.cases, self.manifest_hash, ["different"], provider, output, resume=True)
        provider = RecordingProvider()
        metadata = run(self.cases, self.manifest_hash, ["m"], provider, output, resume=True)
        self.assertEqual(len(provider.calls), 2)
        self.assertEqual(metadata["completed_physical_calls"], 4)
        self.assertEqual(metadata["attempted_physical_calls"], 5)
        self.assertEqual(metadata["status"], "completed")
        self.assertTrue((output / "annotation_template.csv").is_file())
        with patch.object(provider, "complete", side_effect=AssertionError("should not call")):
            run(self.cases, self.manifest_hash, ["m"], provider, output, resume=True)

    def test_incomplete_provider_response_is_preserved_as_failure(self):
        class Incomplete(RecordingProvider):
            def complete(self, *args):
                raise ProviderResponseError("incomplete", {"status": "incomplete", "usage": {"output_tokens": 100}})
        output = self.root / "results"
        with self.assertRaisesRegex(RuntimeError, "incomplete"):
            run(self.cases, self.manifest_hash, ["m"], Incomplete(), output)
        saved = json.loads(next(output.rglob("response.json")).read_text())
        self.assertEqual(saved["usage"]["output_tokens"], 100)
        self.assertFalse(list(output.rglob("test_generated.py")))

    def test_feedback_filter_retains_uncertainty_and_logs_boundaries(self):
        findings = [{"status": status, "rule_id": status} for status in
                    ["warning", "review", "allowed", "unknown"]]
        report = {"schema_version": "1.0", "findings": findings, "errors": []}
        text = request(self.cases[0], "C", "test", report)[1]["content"]
        data = json.loads(text.split("\n\n", 1)[1])
        self.assertEqual([f["status"] for f in data["static_detector_feedback"]["findings"]],
                         ["warning", "review"])
        self.assertIn("uncertain", text)
        text = request(self.cases[0], "C", "test", report, True)[1]["content"]
        self.assertIn('"rule_id": "unknown"', text)
        self.assertNotIn('"rule_id": "allowed"', text)

        stable = request(self.cases[0], "C", "test", report)
        relocated = dict(report, findings=[dict(f, file="/different/run/test.py") for f in findings])
        self.assertEqual(stable, request(self.cases[0], "C", "test", relocated))

    def test_boundary_resolution_uses_real_detector(self):
        path = self.root / "test_generated.py"
        path.write_text('from unittest.mock import patch\n'
                        'with patch("store.checkout.fetch_price"): pass\n'
                        'with patch("store.checkout.member_discount"): pass\n')
        report = inspect_test(path, self.cases[0])
        self.assertEqual([f["rule_id"] for f in report["findings"]], ["BOUNDARY", "OM002"])

    def test_manifest_rejects_missing_files_traversal_duplicates_and_oversized_context(self):
        original = json.loads(EXAMPLE.read_text())
        original["cases"][0]["repository_root"] = self.cases[0]["repository_root"]
        manifest = self.root / "manifest.json"
        for files in [["missing.py"], ["../outside.py"], ["store/pricing.py", "store/pricing.py"]]:
            original["cases"][0]["context_files"] = files
            manifest.write_text(json.dumps(original))
            with self.assertRaises((ValueError, FileNotFoundError)):
                load_manifest(manifest)
        with self.assertRaisesRegex(ValueError, "context exceeds"):
            load_manifest(EXAMPLE, 1)

    def test_full_pin_and_clean_checkout_required_for_benchmark(self):
        repo = self.root / "project"
        repo.mkdir()
        (repo / "module.py").write_text("def total(): return 1\n")
        def git(*args):
            return subprocess.check_output(["git", "-C", str(repo), *args], text=True).strip()
        git("init", "-q")
        git("add", "module.py")
        git("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-qm", "fixture")
        data = {"schema_version": "1.0", "cases": [{
            "id": "pinned", "kind": "benchmark", "scope": "module",
            "repository_root": "project", "source_root": ".", "target": "module.total",
            "context_files": ["module.py"], "objective": "Test total",
            "repository_url": "https://example.invalid/project", "environment": "Python 3.12, pytest",
            "revision": "HEAD",
        }]}
        manifest = self.root / "manifest.json"
        manifest.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, "40-character"):
            load_manifest(manifest)
        data["cases"][0]["revision"] = git("rev-parse", "HEAD")
        manifest.write_text(json.dumps(data))
        cases, sha = load_manifest(manifest)
        self.assertEqual(len(cases), 1)
        with self.assertRaisesRegex(ValueError, "restricted"):
            run(cases, sha, ["m"], DemoProvider(), self.root / "results")
        (repo / "module.py").write_text("def total(): return 2\n")
        with self.assertRaisesRegex(ValueError, "clean"):
            load_manifest(manifest)

    def test_output_cannot_contaminate_source_checkout(self):
        with self.assertRaisesRegex(ValueError, "outside"):
            run(self.cases, self.manifest_hash, ["m"], DemoProvider(),
                Path(self.cases[0]["repository_root"]) / "results")

    def test_zero_rounds_and_budget_validation(self):
        output = self.root / "results"
        run(self.cases, self.manifest_hash, ["m"], DemoProvider(), output, rounds=0)
        finals = json.loads((output / "finals.json").read_text())
        self.assertEqual(len(finals), 3)
        self.assertTrue(all(row["shared_initial"] for row in finals))
        with self.assertRaises(ValueError):
            plan(self.cases, ["m", "m"], 1, 1, 1)
        with self.assertRaises(ValueError):
            plan(self.cases, ["m"], 0, 1, 1)

    def test_bedrock_region_key_and_request_routing(self):
        with patch.dict("os.environ", {}, clear=True):
            with self.assertRaisesRegex(ValueError, "region"):
                BedrockOpenAIProvider()
            with self.assertRaisesRegex(ValueError, "AWS_BEARER_TOKEN_BEDROCK"):
                BedrockOpenAIProvider("us-east-1")
        with patch.dict("os.environ", {"AWS_BEARER_TOKEN_BEDROCK": "test-placeholder"}, clear=True):
            provider = BedrockOpenAIProvider("us-east-1")
            self.assertEqual(provider.configuration()["region"], "us-east-1")
            with self.assertRaises(ValueError):
                BedrockOpenAIProvider("us-east-1.example.com")
        class Response:
            def __enter__(self):
                return self
            def __exit__(self, *args):
                pass
            def read(self):
                return json.dumps({"status": "completed", "output": [{"type": "message", "content": [
                    {"type": "output_text", "text": "def test_ok(): assert True"}]}]}).encode()
        with patch("urllib.request.urlopen", return_value=Response()) as transport:
            provider.complete("us.openai.gpt-5.4", [{"role": "user", "content": "task"}], 100)
            req = transport.call_args.args[0]
            self.assertEqual(req.full_url, "https://bedrock-runtime.us-east-1.amazonaws.com/openai/v1/responses")
            self.assertEqual(json.loads(req.data)["model"], "us.openai.gpt-5.4")
            self.assertFalse(json.loads(req.data)["store"])
            self.assertEqual(req.get_header("Authorization"), "Bearer test-placeholder")

    def test_openai_response_contract_and_incomplete_response(self):
        class Response:
            def __init__(self, value):
                self.value = json.dumps(value).encode()
            def __enter__(self):
                return self
            def __exit__(self, *args):
                pass
            def read(self):
                return self.value
        raw = {"status": "completed", "model": "resolved-model", "usage": {"output_tokens": 9},
               "output": [{"type": "message", "content": [{"type": "output_text", "text": "def test_x(): assert 1"}]}]}
        with patch.dict("os.environ", {"OPENAI_API_KEY": "test-placeholder"}):
            provider = OpenAIProvider()
        with patch("urllib.request.urlopen", return_value=Response(raw)) as transport:
            code, result = provider.complete("requested-model", [{"role": "user", "content": "task"}], 100)
            payload = json.loads(transport.call_args.args[0].data)
            self.assertFalse(payload["store"])
            self.assertEqual(payload["model"], "requested-model")
            self.assertEqual(payload["max_output_tokens"], 100)
            self.assertEqual(result["usage"]["output_tokens"], 9)
            self.assertIn("test_x", code)
        with patch("urllib.request.urlopen", return_value=Response({"status": "incomplete", "id": "r1"})):
            with self.assertRaisesRegex(RuntimeError, "incomplete"):
                provider.complete("m", [], 100)

    def test_code_extraction_and_missing_key(self):
        self.assertEqual(extract_code("```python\ndef test_x(): pass\n```"), "def test_x(): pass\n")
        multiple = "```python\nx=1\n```\n```python\ny=2\n```"
        self.assertEqual(extract_code(multiple), multiple + "\n")
        with patch.dict("os.environ", {}, clear=True):
            with self.assertRaisesRegex(ValueError, "OPENAI_API_KEY"):
                OpenAIProvider()

    def test_cli_validates_and_plans_without_credentials(self):
        with patch.dict("os.environ", {}, clear=True), patch("builtins.print"):
            self.assertEqual(main(["validate", str(EXAMPLE)]), 0)
            self.assertEqual(main(["plan", str(EXAMPLE)]), 0)
            self.assertEqual(main(["run", str(EXAMPLE), "--out", str(self.root / "live")]), 2)

    def test_converse_payload_usage_and_binary_response_preservation(self):
        client = Mock()
        client.converse.return_value = {
            "stopReason": "end_turn", "usage": {"inputTokens": 10, "outputTokens": 5},
            "output": {"message": {"content": [
                {"reasoningContent": {"redactedContent": b"opaque"}},
                {"text": "def test_total(): assert 1 == 1"},
            ]}},
        }
        provider = BedrockConverseProvider("us-east-2", client=client)
        code, raw = provider.complete("us.moonshotai.kimi-k3.1", [
            {"role": "system", "content": "Only Python"},
            {"role": "user", "content": "Test the real target"},
        ], 4096)
        payload = client.converse.call_args.kwargs
        self.assertEqual(payload["system"], [{"text": "Only Python"}])
        self.assertEqual(payload["messages"], [{"role": "user", "content": [{"text": "Test the real target"}]}])
        self.assertEqual(payload["inferenceConfig"], {"maxTokens": 4096})
        self.assertEqual(raw["usage"]["outputTokens"], 5)
        self.assertIn("test_total", code)
        self.assertEqual(raw["output"]["message"]["content"][0]["reasoningContent"]["redactedContent"]["encoding"], "base64")
        self.assertEqual(provider.configuration()["authentication"], "IAM/SigV4")

    def test_converse_rejects_incomplete_or_empty_outputs(self):
        client = Mock()
        provider = BedrockConverseProvider("us-east-2", client=client)
        for reason in ["max_tokens", "guardrail_intervened", "tool_use", "content_filtered"]:
            client.converse.return_value = {"stopReason": reason, "usage": {"outputTokens": 100}}
            with self.assertRaises(ProviderResponseError) as raised:
                provider.complete("model", [], 100)
            self.assertEqual(raised.exception.raw["usage"]["outputTokens"], 100)
        client.converse.return_value = {"stopReason": "end_turn", "output": {"message": {"content": []}}}
        with self.assertRaisesRegex(ProviderResponseError, "no test text"):
            provider.complete("model", [], 100)
        with self.assertRaises(ValueError):
            BedrockConverseProvider("us-east-2.invalid", client=client)

    def test_converse_does_not_retry_and_redacts_credentials_in_errors(self):
        class AccessError(Exception):
            response = {"Error": {"Code": "AccessDeniedException", "Message": "Denied for fake-secret"}}
        client = Mock()
        client.converse.side_effect = AccessError()
        provider = BedrockConverseProvider("us-east-2", client=client)
        with patch.dict("os.environ", {"AWS_SECRET_ACCESS_KEY": "fake-secret"}):
            with self.assertRaisesRegex(RuntimeError, r"Denied for \[REDACTED\]"):
                provider.complete("model", [], 100)
        client.converse.assert_called_once()

    def test_cost_guard_blocks_requests_and_reconciles_usage(self):
        provider = Mock(name="provider")
        provider.name = "bedrock-converse-iam"
        provider.configuration.return_value = {}
        provider.complete.return_value = ("test", {"usage": {"inputTokens": 100, "outputTokens": 50}})
        guarded = BudgetedProvider(provider, 0.02, 4.4, 22, 0.22, 5.5)
        _, raw = guarded.complete("model", [{"content": "task"}], 100)
        self.assertAlmostEqual(guarded.spent, 0.00154)
        self.assertEqual(raw["pipeline_cost_estimate"]["budget_usd"], 0.02)
        with self.assertRaisesRegex(RuntimeError, "stopped before request"):
            guarded.complete("model", [{"content": "x" * 100000}], 100)
        provider.complete.assert_called_once()
        with self.assertRaises(ValueError):
            BudgetedProvider(provider, float("nan"), 4.4, 22)

    def test_cost_guard_accounts_for_cache_and_failed_response(self):
        provider = Mock()
        provider.name = "bedrock-converse-iam"
        provider.configuration.return_value = {}
        raw = {"usage": {"inputTokens": 7, "outputTokens": 4096,
                         "cacheReadInputTokens": 0, "cacheWriteInputTokens": 16491}}
        provider.complete.side_effect = ProviderResponseError("max_tokens", raw)
        guarded = BudgetedProvider(provider, 1, 4.4, 22, 0.22, 5.5, 0.1)
        with self.assertRaises(ProviderResponseError):
            guarded.complete("model", [{"content": "x" * 70000}], 4096)
        self.assertAlmostEqual(guarded.spent, 0.2808433)
        self.assertAlmostEqual(raw["pipeline_cost_estimate"]["request_usd"], 0.1808433)

    def test_selected_context_includes_original_source_and_rejects_unknown_symbols(self):
        original = json.loads(EXAMPLE.read_text())
        original["cases"][0]["repository_root"] = self.cases[0]["repository_root"]
        original["cases"][0]["context_symbols"] = {"store/pricing.py": ["member_discount"]}
        manifest = self.root / "selected.json"
        manifest.write_text(json.dumps(original))
        cases, _ = load_manifest(manifest)
        selected = cases[0]["context"][1]
        self.assertIn("def member_discount", selected["content"])
        self.assertNotIn("def fetch_price", selected["content"])
        self.assertIn("Original lines", selected["content"])
        original["cases"][0]["context_symbols"]["store/pricing.py"] = ["missing"]
        manifest.write_text(json.dumps(original))
        with self.assertRaisesRegex(ValueError, "symbol not found"):
            load_manifest(manifest)

    def test_budget_block_does_not_count_as_a_physical_request(self):
        class ConfiguredDemo(DemoProvider):
            def configuration(self):
                return {}
        provider = BudgetedProvider(ConfiguredDemo(), 0.00001, 4.4, 22)
        output = self.root / "results"
        with self.assertRaisesRegex(RuntimeError, "stopped before request"):
            run(self.cases, self.manifest_hash, ["model"], provider, output)
        metadata = json.loads((output / "run.json").read_text())
        self.assertEqual(metadata["status"], "budget_stopped")
        self.assertEqual(metadata["attempted_physical_calls"], 0)
        self.assertEqual(metadata["completed_physical_calls"], 0)


if __name__ == "__main__":
    unittest.main()

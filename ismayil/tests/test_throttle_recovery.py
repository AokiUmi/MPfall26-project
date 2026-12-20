"""Only explicit pre-generation throttles may be rescheduled by the operator."""

import importlib.util
from pathlib import Path
import unittest

path = Path(__file__).resolve().parents[1] / "tools/resume_throttled_study.py"
spec = importlib.util.spec_from_file_location("throttle_operator", path)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class FakeScheduler:
    def __init__(self):
        self.throttles = 0

    def wait(self):
        pass

    def throttled(self):
        self.throttles += 1


class RecoveryTest(unittest.TestCase):
    def test_throttle_is_logged_and_exact_request_is_rescheduled(self):
        class Provider:
            name = "fixture"

            def __init__(self):
                self.calls = []

            def configuration(self):
                return {"reasoning": "maximum"}

            def complete(self, *args):
                self.calls.append(args)
                if len(self.calls) == 1:
                    raise RuntimeError("Bedrock ThrottlingException: busy")
                return "code", {"usage": {}}

        raw = Provider()
        scheduler = FakeScheduler()
        log = []
        provider = module.PacedProvider(raw, scheduler, log.append, "case")
        self.assertEqual(
            provider.complete(
                "model", [{"role": "user", "content": "same request"}], 32768
            )[0],
            "code",
        )
        self.assertEqual(raw.calls[0], raw.calls[1])
        self.assertEqual(scheduler.throttles, 1)
        self.assertEqual(log[0]["request_sha256"], log[1]["request_sha256"])
        self.assertEqual(
            [r["outcome"] for r in log], ["explicit_throttle", "response_received"]
        )
        self.assertEqual(provider.configuration(), {"reasoning": "maximum"})

    def test_transport_failure_is_not_retried(self):
        class Provider:
            name = "fixture"
            calls = 0

            def complete(self, *args):
                self.calls += 1
                raise RuntimeError("connection interrupted; billing unknown")

        raw = Provider()
        scheduler = FakeScheduler()
        provider = module.PacedProvider(raw, scheduler, lambda _: None, "case")
        with self.assertRaisesRegex(RuntimeError, "billing unknown"):
            provider.complete("model", [], 32768)
        self.assertEqual(raw.calls, 1)
        self.assertEqual(scheduler.throttles, 0)




class CapacityTest(unittest.TestCase):
    def test_low_disk_space_stops_before_sending_a_request(self):
        from types import SimpleNamespace
        from unittest.mock import patch

        class Provider:
            name = "fixture"

            def complete(self, *args):
                raise AssertionError("must not send")

        provider = module.PacedProvider(
            Provider(), FakeScheduler(), lambda _: None, "case"
        )
        with patch(
            "llm_pipeline.pacing.shutil.disk_usage",
            return_value=SimpleNamespace(free=0),
        ):
            with self.assertRaises(RuntimeError) as error:
                provider.complete("model", [], 32768)
        self.assertFalse(error.exception.request_sent)


if __name__ == "__main__":
    unittest.main()

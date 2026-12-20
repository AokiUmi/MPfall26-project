"""Pacing and audited retries for explicit pre-generation Bedrock throttles only."""

import hashlib
import json
import threading
import time
import shutil
from pathlib import Path


class LocalCapacityError(RuntimeError):
    request_sent = False


class PacedProvider:
    def __init__(self, provider, scheduler, log, identity):
        self.provider, self.scheduler, self.log, self.identity = (
            provider,
            scheduler,
            log,
            identity,
        )
        self.name = provider.name

    def configuration(self):
        return self.provider.configuration()

    def complete(self, model, messages, max_output_tokens):
        request_hash = hashlib.sha256(
            json.dumps(
                {
                    "model": model,
                    "messages": messages,
                    "max_output_tokens": max_output_tokens,
                },
                sort_keys=True,
            ).encode()
        ).hexdigest()
        for attempt in range(1, 9):
            self.scheduler.wait()
            if shutil.disk_usage(Path.cwd()).free < 32 * 1024 * 1024:
                raise LocalCapacityError(
                    "Less than 32 MiB disk space remains; no model request was sent"
                )
            try:
                result = self.provider.complete(model, messages, max_output_tokens)
            except RuntimeError as exc:
                if not str(exc).startswith("Bedrock ThrottlingException:"):
                    raise
                self.scheduler.throttled()
                self.log(
                    dict(
                        case_id=self.identity,
                        request_sha256=request_hash,
                        attempt=attempt,
                        outcome="explicit_throttle",
                        message=str(exc),
                    )
                )
                if attempt == 8:
                    raise
            else:
                self.log(
                    dict(
                        case_id=self.identity,
                        request_sha256=request_hash,
                        attempt=attempt,
                        outcome="response_received",
                        usage=result[1].get("usage"),
                    )
                )
                return result


class Scheduler:
    def __init__(self, interval):
        self.interval = interval
        self.next_request = 0
        self.lock = threading.Lock()

    def wait(self):
        while True:
            with self.lock:
                delay = self.next_request - time.monotonic()
                if delay <= 0:
                    self.next_request = time.monotonic() + self.interval
                    return
            time.sleep(min(30, delay))

    def throttled(self):
        with self.lock:
            self.interval = min(60, self.interval * 1.25)
            self.next_request = max(self.next_request, time.monotonic() + 60)

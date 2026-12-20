"""OpenAI Responses transport plus an explicitly synthetic offline smoke provider."""

import json
import base64
import os
import re
import urllib.error
import urllib.request


class ProviderResponseError(RuntimeError):
    def __init__(self, message, raw):
        super().__init__(message)
        self.raw = raw


class OpenAIProvider:
    name = "openai-responses"
    endpoint = "https://api.openai.com/v1/responses"
    include_store = True

    def __init__(self, timeout=120):
        self.key = os.environ.get("OPENAI_API_KEY")
        if not self.key:
            raise ValueError("Set OPENAI_API_KEY to run live experiments; never commit it")
        self.timeout = timeout

    def configuration(self):
        return {"endpoint": self.endpoint, "reasoning_effort": "provider_default"}

    def complete(self, model, messages, max_output_tokens):
        payload = {"model": model, "input": messages,
                   "max_output_tokens": max_output_tokens}
        if self.include_store:
            payload["store"] = False
        request = urllib.request.Request(
            self.endpoint,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Authorization": "Bearer " + self.key, "Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                raw = json.load(response)
        except urllib.error.HTTPError as exc:
            # Do not echo response bodies or credentials into logs.
            raise RuntimeError(f"{self.name} HTTP {exc.code}; no automatic retry was made") from None
        except (urllib.error.URLError, TimeoutError) as exc:
            raise RuntimeError(f"{self.name} transport failed; request may have been billed; no retry") from exc
        if raw.get("status") != "completed":
            raise ProviderResponseError(
                f"{self.name} response {raw.get('id')} is {raw.get('status')}; not a complete test", raw)
        chunks = [part["text"] for item in raw.get("output", [])
                  if item.get("type") == "message" for part in item.get("content", [])
                  if part.get("type") == "output_text"]
        if not chunks or not "".join(chunks).strip():
            raise ProviderResponseError("Model returned no test text (possibly a refusal)", raw)
        return "\n".join(chunks), raw


class BedrockOpenAIProvider(OpenAIProvider):
    """Bedrock's documented OpenAI-compatible Responses API, using a Bedrock key."""

    name = "bedrock-openai-responses"
    # AWS documents support for store:false on its compatible Responses endpoint.
    include_store = True

    def __init__(self, region=None, timeout=120):
        self.region = region or os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION")
        if not self.region or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)+", self.region):
            raise ValueError("Bedrock requires --region or AWS_REGION for the API key's region")
        self.key = os.environ.get("AWS_BEARER_TOKEN_BEDROCK")
        if not self.key:
            raise ValueError("Set AWS_BEARER_TOKEN_BEDROCK as an environment secret for Bedrock")
        self.endpoint = f"https://bedrock-runtime.{self.region}.amazonaws.com/openai/v1/responses"
        self.timeout = timeout

    def configuration(self):
        return {**super().configuration(), "region": self.region}


class BedrockConverseProvider:
    """Bedrock Converse with explicit IAM/SigV4 signing and no SDK retries."""

    name = "bedrock-converse-iam"

    def __init__(self, region=None, timeout=300, client=None):
        self.region = region or os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION")
        if not self.region or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)+", self.region):
            raise ValueError("Converse requires --region or AWS_REGION")
        if client is not None:
            self.client = client
            return
        try:
            import boto3
            from botocore.config import Config
        except ImportError:
            raise ValueError("Install the optional Bedrock SDK: pip install -e './ismayil[bedrock]'") from None
        session = boto3.Session(
            aws_access_key_id=os.environ.get("AWS_ACCESS_KEY_ID"),
            aws_secret_access_key=os.environ.get("AWS_SECRET_ACCESS_KEY"),
            aws_session_token=os.environ.get("AWS_SESSION_TOKEN"),
            region_name=self.region,
        )
        self.client = session.client("bedrock-runtime", config=Config(
            signature_version="v4", connect_timeout=15, read_timeout=timeout,
            retries={"total_max_attempts": 1},
        ))

    def configuration(self):
        return {"region": self.region, "endpoint": f"https://bedrock-runtime.{self.region}.amazonaws.com",
                "authentication": "IAM/SigV4", "reasoning_effort": "provider_default",
                "sdk_total_max_attempts": 1}

    def complete(self, model, messages, max_output_tokens):
        system, conversation = [], []
        for message in messages:
            if message["role"] == "system":
                system.append({"text": message["content"]})
            elif message["role"] in {"user", "assistant"}:
                conversation.append({"role": message["role"], "content": [{"text": message["content"]}]})
            else:
                raise ValueError(f"Unsupported Converse role: {message['role']}")
        payload = {"modelId": model, "messages": conversation,
                   "inferenceConfig": {"maxTokens": max_output_tokens}}
        if system:
            payload["system"] = system
        try:
            raw = self.client.converse(**payload)
        except Exception as exc:
            # Boto exceptions are optional dependencies; keep public failures uniform.
            response = getattr(exc, "response", {})
            code = response.get("Error", {}).get("Code", type(exc).__name__)
            message = response.get("Error", {}).get("Message", "Bedrock SDK request failed")
            for name in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN", "AWS_BEARER_TOKEN_BEDROCK"):
                if os.environ.get(name):
                    message = message.replace(os.environ[name], "[REDACTED]")
            raise RuntimeError(f"Bedrock {code}: {message}; no automatic retry") from None
        # Some reasoning blocks contain bytes. Preserve them as explicit base64 objects.
        def encode_binary(value):
            if isinstance(value, bytes):
                return {"encoding": "base64", "data": base64.b64encode(value).decode("ascii")}
            raise TypeError(f"Unexpected Bedrock response type: {type(value).__name__}")
        raw = json.loads(json.dumps(raw, default=encode_binary))
        if raw.get("stopReason") not in {"end_turn", "stop_sequence"}:
            raise ProviderResponseError(f"Bedrock stopped with {raw.get('stopReason')}; incomplete test", raw)
        parts = raw.get("output", {}).get("message", {}).get("content", [])
        text = "\n".join(part["text"] for part in parts if "text" in part)
        if not text.strip():
            raise ProviderResponseError("Bedrock returned no test text", raw)
        return text, raw


class DemoProvider:
    """Fixed responses test plumbing; they are not model-generated evidence."""

    name = "synthetic-demo"

    def complete(self, model, messages, max_output_tokens):
        guided = "static_detector_feedback" in messages[-1]["content"]
        if guided:
            code = '''from unittest.mock import patch
from store.checkout import checkout_total

def test_member_total():
    with patch("store.checkout.fetch_price", return_value=20):
        assert checkout_total("member", 2) == 30

def test_guest_total():
    with patch("store.checkout.fetch_price", return_value=20):
        assert checkout_total("guest", 2) == 40

def test_invalid_quantity():
    import pytest
    with pytest.raises(ValueError):
        checkout_total("member", 0)
'''
        else:
            code = '''from unittest.mock import patch
from store.checkout import checkout_total

def test_member_total():
    with patch("store.checkout.checkout_total", return_value=30) as total:
        assert total("member", 2) == 30
'''
        return code, {"provider": self.name, "model": model, "synthetic": True,
                      "usage": None, "output_text": code}

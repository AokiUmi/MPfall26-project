"""Conservative per-request spending guard for a new, uncached pilot run."""

import math


class CostBudgetExceeded(RuntimeError):
    request_sent = False
    budget_stopped = True


class BudgetedProvider:
    def __init__(self, provider, max_cost_usd, input_price, output_price,
                 cache_read_price=None, cache_write_price=None, already_spent=0):
        cache_read_price = input_price if cache_read_price is None else cache_read_price
        cache_write_price = 2 * input_price if cache_write_price is None else cache_write_price
        values = (max_cost_usd, input_price, output_price, cache_read_price, cache_write_price)
        if any(not math.isfinite(v) or v <= 0 for v in values):
            raise ValueError("Cost budget and per-million token prices must be finite and positive")
        self.provider = provider
        self.name = provider.name
        self.maximum = max_cost_usd
        self.input_price = input_price
        self.output_price = output_price
        if not math.isfinite(already_spent) or not 0 <= already_spent < max_cost_usd:
            raise ValueError("Already-spent amount must be nonnegative and below budget")
        self.spent = already_spent
        self.cache_read_price = cache_read_price
        self.cache_write_price = cache_write_price
        self.already_spent = already_spent
        self.calls = 0

    def configuration(self):
        return {**self.provider.configuration(), "cost_guard": {
            "max_cost_usd": self.maximum, "input_price_per_million": self.input_price,
            "output_price_per_million": self.output_price,
            "cache_read_price_per_million": self.cache_read_price,
            "cache_write_price_per_million": self.cache_write_price,
            "already_spent_usd": self.already_spent,
            "reservation": "UTF-8 input bytes plus 2048 overhead tokens; full output limit",
            "assumptions": "Byte-based tokenizer; standard tier; supplied cache rates; no tools",
        }}

    def complete(self, model, messages, max_output_tokens):
        # Reserve one token per input byte, plus role/framing overhead. This is
        # deliberately much higher than typical source-code token counts.
        input_bound = sum(len(m["content"].encode("utf-8")) for m in messages) + 2048
        reservation = (input_bound * max(self.input_price, self.cache_read_price, self.cache_write_price)
                       + max_output_tokens * self.output_price) / 1_000_000
        if self.spent + reservation > self.maximum:
            raise CostBudgetExceeded(f"Cost guard stopped before request: spent ${self.spent:.4f}, "
                                     f"reservation ${reservation:.4f}, budget ${self.maximum:.2f}")
        self.calls += 1
        # Reserve even when a transport failure leaves billing uncertain.
        self.spent += reservation
        try:
            text, raw = self.provider.complete(model, messages, max_output_tokens)
        except Exception as exc:
            if hasattr(exc, "raw"):
                self.reconcile(exc.raw, reservation)
            raise
        self.reconcile(raw, reservation)
        return text, raw

    def reconcile(self, raw, reservation):
        usage = raw.get("usage", {})
        input_tokens = usage.get("input_tokens", usage.get("inputTokens"))
        output_tokens = usage.get("output_tokens", usage.get("outputTokens"))
        if input_tokens is None or output_tokens is None:
            raise RuntimeError("Cost guard cannot reconcile missing token usage; stopping")
        actual = (input_tokens * self.input_price + output_tokens * self.output_price
                  + usage.get("cacheReadInputTokens", 0) * self.cache_read_price
                  + usage.get("cacheWriteInputTokens", 0) * self.cache_write_price) / 1_000_000
        self.spent += actual - reservation
        raw["pipeline_cost_estimate"] = {
            "request_usd": round(actual, 8), "cumulative_usd": round(self.spent, 8),
            "budget_usd": self.maximum, "not_an_aws_invoice": True,
        }

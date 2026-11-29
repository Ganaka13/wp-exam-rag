"""Anthropic Messages API adapter (different protocol from OpenAI)."""

from __future__ import annotations

from collections.abc import Iterator

import httpx

from ..base import ChatMessage, LLMProvider, LLMResult, ProviderError, TokenUsage
from ..http import iter_sse_json, post_json

API_VERSION = "2023-06-01"


class AnthropicLLM(LLMProvider):
    name = "anthropic"
    is_remote = True

    def __init__(
        self,
        api_key: str | None,
        model: str | None,
        base_url: str | None = None,
        *,
        timeout: float = 120.0,
        max_retries: int = 3,
        temperature: float = 0.2,
        max_tokens: int = 2048,
        cost_in_per_1m: float | None = None,
        cost_out_per_1m: float | None = None,
    ):
        super().__init__(model=model, timeout=timeout, max_retries=max_retries)
        if not api_key:
            raise ProviderError("anthropic: LLM_API_KEY is required")
        if not model:
            raise ProviderError("anthropic: LLM_MODEL is required")
        self.api_key = api_key
        self.base_url = (base_url or "https://api.anthropic.com").rstrip("/")
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.cost_in_per_1m = cost_in_per_1m
        self.cost_out_per_1m = cost_out_per_1m
        self.last_usage = TokenUsage()
        self.last_model = model

    def _headers(self) -> dict[str, str]:
        return {
            "x-api-key": self.api_key or "",
            "anthropic-version": API_VERSION,
            "content-type": "application/json",
        }

    def _body(self, messages: list[ChatMessage], stream: bool, options: dict) -> dict:
        system_parts = [m.content for m in messages if m.role == "system"]
        convo = [{"role": m.role, "content": m.content} for m in messages if m.role != "system"]
        if not convo:
            convo = [{"role": "user", "content": " "}]
        body = {
            "model": options.get("model") or self.model,
            "max_tokens": options.get("max_tokens", self.max_tokens),
            "temperature": options.get("temperature", self.temperature),
            "messages": convo,
            "stream": stream,
        }
        if system_parts:
            body["system"] = "\n\n".join(system_parts)
        return body

    def _cost(self, usage: TokenUsage) -> float | None:
        if self.cost_in_per_1m is None and self.cost_out_per_1m is None:
            return None
        return round(
            (usage.prompt_tokens / 1_000_000) * (self.cost_in_per_1m or 0.0)
            + (usage.completion_tokens / 1_000_000) * (self.cost_out_per_1m or 0.0),
            6,
        )

    def complete(self, messages: list[ChatMessage], **options) -> LLMResult:
        with httpx.Client(timeout=self.timeout) as client:
            payload = post_json(
                client,
                f"{self.base_url}/v1/messages",
                headers=self._headers(),
                json_body=self._body(messages, False, options),
                max_retries=self.max_retries,
                provider=self.name,
            )
        blocks = payload.get("content") or []
        text = "".join(block.get("text", "") for block in blocks if block.get("type") == "text")
        if not text and payload.get("stop_reason") == "max_tokens":
            text = "".join(block.get("text", "") for block in blocks)
        usage_raw = payload.get("usage") or {}
        usage = TokenUsage(
            prompt_tokens=int(usage_raw.get("input_tokens") or 0),
            completion_tokens=int(usage_raw.get("output_tokens") or 0),
        )
        usage.total_tokens = usage.prompt_tokens + usage.completion_tokens
        self.last_usage = usage
        self.last_model = payload.get("model") or self.model
        return LLMResult(
            text=text,
            provider=self.name,
            model=self.last_model,
            usage=usage,
            finish_reason=payload.get("stop_reason"),
            cost_usd=self._cost(usage),
        )

    def stream(self, messages: list[ChatMessage], **options) -> Iterator[str]:
        self.last_usage = TokenUsage()
        with httpx.Client(timeout=self.timeout) as client:
            with client.stream(
                "POST",
                f"{self.base_url}/v1/messages",
                headers=self._headers(),
                json=self._body(messages, True, options),
            ) as resp:
                if resp.status_code >= 400:
                    detail = resp.read().decode("utf-8", "replace")[:400]
                    raise ProviderError(f"anthropic streaming error HTTP {resp.status_code}: {detail}")
                for event in iter_sse_json(resp):
                    etype = event.get("type")
                    if etype == "content_block_delta":
                        text = (event.get("delta") or {}).get("text")
                        if text:
                            yield text
                    elif etype == "message_start":
                        usage = (event.get("message") or {}).get("usage") or {}
                        self.last_usage = TokenUsage(
                            prompt_tokens=int(usage.get("input_tokens") or 0),
                            completion_tokens=int(usage.get("output_tokens") or 0),
                        )
                    elif etype == "message_delta":
                        usage = event.get("usage") or {}
                        self.last_usage.completion_tokens = int(
                            usage.get("output_tokens") or self.last_usage.completion_tokens
                        )
                        self.last_usage.total_tokens = (
                            self.last_usage.prompt_tokens + self.last_usage.completion_tokens
                        )

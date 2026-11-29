"""Google Gemini adapter (API key sent via header, never in the URL/logs)."""

from __future__ import annotations

from collections.abc import Iterator

import httpx

from ..base import ChatMessage, LLMProvider, LLMResult, ProviderError, TokenUsage
from ..http import iter_sse_json, post_json


class GeminiLLM(LLMProvider):
    name = "gemini"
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
            raise ProviderError("gemini: LLM_API_KEY is required")
        if not model:
            raise ProviderError("gemini: LLM_MODEL is required")
        self.api_key = api_key
        self.base_url = (base_url or "https://generativelanguage.googleapis.com/v1beta").rstrip("/")
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.cost_in_per_1m = cost_in_per_1m
        self.cost_out_per_1m = cost_out_per_1m
        self.last_usage = TokenUsage()
        self.last_model = model

    def _headers(self) -> dict[str, str]:
        return {"Content-Type": "application/json", "x-goog-api-key": self.api_key or ""}

    def _body(self, messages: list[ChatMessage], options: dict) -> dict:
        system_parts = [m.content for m in messages if m.role == "system"]
        contents = []
        for message in messages:
            if message.role == "system":
                continue
            contents.append(
                {
                    "role": "model" if message.role == "assistant" else "user",
                    "parts": [{"text": message.content}],
                }
            )
        body: dict = {
            "contents": contents or [{"role": "user", "parts": [{"text": " "}]}],
            "generationConfig": {
                "temperature": options.get("temperature", self.temperature),
                "maxOutputTokens": options.get("max_tokens", self.max_tokens),
            },
        }
        if system_parts:
            body["systemInstruction"] = {"parts": [{"text": "\n\n".join(system_parts)}]}
        return body

    def _cost(self, usage: TokenUsage) -> float | None:
        if self.cost_in_per_1m is None and self.cost_out_per_1m is None:
            return None
        return round(
            (usage.prompt_tokens / 1_000_000) * (self.cost_in_per_1m or 0.0)
            + (usage.completion_tokens / 1_000_000) * (self.cost_out_per_1m or 0.0),
            6,
        )

    @staticmethod
    def _extract_text(payload: dict) -> str:
        candidates = payload.get("candidates") or []
        if not candidates:
            return ""
        parts = ((candidates[0].get("content") or {}).get("parts")) or []
        return "".join(part.get("text", "") for part in parts)

    def _usage(self, payload: dict) -> TokenUsage:
        meta = payload.get("usageMetadata") or {}
        prompt = int(meta.get("promptTokenCount") or 0)
        completion = int(meta.get("candidatesTokenCount") or 0)
        return TokenUsage(
            prompt_tokens=prompt,
            completion_tokens=completion,
            total_tokens=int(meta.get("totalTokenCount") or prompt + completion),
        )

    def complete(self, messages: list[ChatMessage], **options) -> LLMResult:
        model = options.get("model") or self.model
        url = f"{self.base_url}/models/{model}:generateContent"
        with httpx.Client(timeout=self.timeout) as client:
            payload = post_json(
                client,
                url,
                headers=self._headers(),
                json_body=self._body(messages, options),
                max_retries=self.max_retries,
                provider=self.name,
            )
        usage = self._usage(payload)
        self.last_usage = usage
        self.last_model = model
        return LLMResult(
            text=self._extract_text(payload),
            provider=self.name,
            model=model,
            usage=usage,
            finish_reason=((payload.get("candidates") or [{}])[0]).get("finishReason"),
            cost_usd=self._cost(usage),
        )

    def stream(self, messages: list[ChatMessage], **options) -> Iterator[str]:
        model = options.get("model") or self.model
        url = f"{self.base_url}/models/{model}:streamGenerateContent?alt=sse"
        self.last_usage = TokenUsage()
        with httpx.Client(timeout=self.timeout) as client:
            with client.stream("POST", url, headers=self._headers(), json=self._body(messages, options)) as resp:
                if resp.status_code >= 400:
                    detail = resp.read().decode("utf-8", "replace")[:400]
                    raise ProviderError(f"gemini streaming error HTTP {resp.status_code}: {detail}")
                for event in iter_sse_json(resp):
                    text = self._extract_text(event)
                    if text:
                        yield text
                    if event.get("usageMetadata"):
                        self.last_usage = self._usage(event)

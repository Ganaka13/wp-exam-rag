"""OpenAI-compatible chat adapter (OpenAI, DeepSeek, OpenRouter, Mistral, vLLM, ...)."""

from __future__ import annotations

from collections.abc import Iterator

import httpx

from ..base import ChatMessage, LLMProvider, LLMResult, ProviderError, TokenUsage
from ..http import bearer_headers, iter_sse_json, post_json


def _chat_url(base_url: str) -> str:
    base = base_url.rstrip("/")
    if base.endswith("/chat/completions"):
        return base
    return f"{base}/chat/completions"


def _embedding_url(base_url: str) -> str:
    base = base_url.rstrip("/")
    if base.endswith("/embeddings"):
        return base
    return f"{base}/embeddings"


def _usage(payload: dict | None) -> TokenUsage:
    usage = (payload or {}).get("usage") or {}
    prompt = int(usage.get("prompt_tokens") or 0)
    completion = int(usage.get("completion_tokens") or 0)
    return TokenUsage(
        prompt_tokens=prompt,
        completion_tokens=completion,
        total_tokens=int(usage.get("total_tokens") or prompt + completion),
    )


class OpenAICompatibleLLM(LLMProvider):
    name = "openai_compatible"
    is_remote = True

    def __init__(
        self,
        base_url: str | None,
        api_key: str | None,
        model: str | None,
        *,
        label: str = "openai_compatible",
        timeout: float = 120.0,
        max_retries: int = 3,
        temperature: float = 0.2,
        max_tokens: int = 2048,
        cost_in_per_1m: float | None = None,
        cost_out_per_1m: float | None = None,
        extra_body: dict | None = None,
    ):
        super().__init__(model=model, timeout=timeout, max_retries=max_retries)
        if not base_url:
            raise ProviderError(f"{label}: LLM_BASE_URL is required")
        if not model:
            raise ProviderError(f"{label}: LLM_MODEL is required")
        self.name = label
        self.base_url = base_url
        self.api_key = api_key
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.cost_in_per_1m = cost_in_per_1m
        self.cost_out_per_1m = cost_out_per_1m
        self.extra_body = dict(extra_body or {})
        self.last_usage = TokenUsage()
        self.last_model = model

    def _headers(self) -> dict[str, str]:
        return bearer_headers(self.api_key)

    def _options(self, options: dict) -> dict:
        return {
            "temperature": options.get("temperature", self.temperature),
            "max_tokens": options.get("max_tokens", self.max_tokens),
        }

    def _cost(self, usage: TokenUsage) -> float | None:
        if self.cost_in_per_1m is None and self.cost_out_per_1m is None:
            return None
        return round(
            (usage.prompt_tokens / 1_000_000) * (self.cost_in_per_1m or 0.0)
            + (usage.completion_tokens / 1_000_000) * (self.cost_out_per_1m or 0.0),
            6,
        )

    def complete(self, messages: list[ChatMessage], **options) -> LLMResult:
        body = {
            "model": options.get("model") or self.model,
            "messages": [m.__dict__ for m in messages],
            "stream": False,
            **self._options(options),
            **self.extra_body,
        }
        with httpx.Client(timeout=self.timeout) as client:
            payload = post_json(
                client,
                _chat_url(self.base_url or ""),
                headers=self._headers(),
                json_body=body,
                max_retries=self.max_retries,
                provider=self.name,
            )
        try:
            choice = payload["choices"][0]
            message = choice["message"]
            text = message.get("content") or ""
        except (KeyError, IndexError, TypeError) as exc:
            raise ProviderError(f"{self.name}: unexpected response shape: {str(payload)[:400]}") from exc
        if not text.strip() and (message.get("reasoning_content") or "").strip():
            raise ProviderError(
                f"{self.name}: the model returned only reasoning tokens (content is empty). "
                "Disable thinking for this model, e.g. "
                'LLM_EXTRA_BODY={"thinking": {"type": "disabled"}}, or raise LLM_MAX_OUTPUT_TOKENS.'
            )
        usage = _usage(payload)
        self.last_usage = usage
        self.last_model = payload.get("model") or self.model
        return LLMResult(
            text=text,
            provider=self.name,
            model=self.last_model,
            usage=usage,
            finish_reason=choice.get("finish_reason"),
            cost_usd=self._cost(usage),
        )

    def stream(self, messages: list[ChatMessage], **options) -> Iterator[str]:
        body = {
            "model": options.get("model") or self.model,
            "messages": [m.__dict__ for m in messages],
            "stream": True,
            "stream_options": {"include_usage": True},
            **self._options(options),
            **self.extra_body,
        }
        self.last_usage = TokenUsage()
        with httpx.Client(timeout=self.timeout) as client:
            with client.stream(
                "POST", _chat_url(self.base_url or ""), headers=self._headers(), json=body
            ) as resp:
                if resp.status_code >= 400:
                    detail = resp.read().decode("utf-8", "replace")[:400]
                    raise ProviderError(f"{self.name} streaming error HTTP {resp.status_code}: {detail}")
                for event in iter_sse_json(resp):
                    for choice in event.get("choices") or []:
                        delta = choice.get("delta") or {}
                        content = delta.get("content")
                        if content:
                            yield content
                    if event.get("usage"):
                        self.last_usage = _usage(event)
                        self.last_model = event.get("model") or self.model


class OpenAICompatibleEmbedding:
    """Embeddings through the OpenAI-compatible `/embeddings` endpoint."""

    name = "openai_compatible"
    is_remote = True

    def __init__(
        self,
        base_url: str | None,
        api_key: str | None,
        model: str | None,
        dim: int = 1024,
        *,
        timeout: float = 120.0,
        max_retries: int = 3,
        batch_size: int = 32,
    ):
        if not base_url:
            raise ProviderError("Embedding: EMBEDDING_BASE_URL is required for openai_compatible")
        if not model:
            raise ProviderError("Embedding: EMBEDDING_MODEL is required")
        self.base_url = base_url
        self.api_key = api_key
        self.model = model
        self.dim = dim
        self.timeout = timeout
        self.max_retries = max_retries
        self.batch_size = batch_size
        self.last_usage = TokenUsage()

    def embed(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        with httpx.Client(timeout=self.timeout) as client:
            for start in range(0, len(texts), self.batch_size):
                batch = texts[start : start + self.batch_size]
                payload = post_json(
                    client,
                    _embedding_url(self.base_url),
                    headers=bearer_headers(self.api_key),
                    json_body={"model": self.model, "input": batch},
                    max_retries=self.max_retries,
                    provider="embedding",
                )
                data = sorted(payload.get("data") or [], key=lambda item: item.get("index", 0))
                if len(data) != len(batch):
                    raise ProviderError(
                        f"embedding API returned {len(data)} vectors for {len(batch)} inputs"
                    )
                vectors.extend([list(map(float, item["embedding"])) for item in data])
                usage = payload.get("usage") or {}
                tokens = int(usage.get("total_tokens") or usage.get("prompt_tokens") or 0)
                self.last_usage = self.last_usage.add(
                    TokenUsage(prompt_tokens=tokens, total_tokens=tokens)
                )
        if vectors:
            self.dim = len(vectors[0])
        return vectors

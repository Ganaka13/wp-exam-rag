"""Provider factories: all configuration comes from Settings/env, never hardcoded."""

from __future__ import annotations

from ..config import Settings, get_settings
from .base import ChatMessage, EmbeddingProvider, LLMProvider, LLMResult, ProviderError, Reranker, TokenUsage
from .embedding.hash_embedding import HashEmbedding, LocalSentenceTransformerEmbedding
from .llm.anthropic import AnthropicLLM
from .llm.gemini import GeminiLLM
from .llm.offline import OfflineLLM
from .llm.openai_compatible import OpenAICompatibleEmbedding, OpenAICompatibleLLM
from .reranker.rerankers import APIReranker, CrossEncoderReranker, NoopReranker

LLM_PROVIDERS = {"openai_compatible", "anthropic", "gemini", "offline"}
EMBEDDING_PROVIDERS = {"hash", "openai_compatible", "local"}
RERANK_PROVIDERS = {"none", "api", "local"}


def _secret(secret) -> str | None:
    return secret.get_secret_value() if secret else None


def create_llm(settings: Settings | None = None) -> LLMProvider:
    settings = settings or get_settings()
    provider = (settings.llm_provider or "openai_compatible").lower()
    common = dict(
        timeout=settings.llm_timeout_seconds,
        max_retries=settings.llm_max_retries,
        temperature=settings.llm_temperature,
        max_tokens=settings.llm_max_output_tokens,
        cost_in_per_1m=settings.llm_input_cost_per_1m,
        cost_out_per_1m=settings.llm_output_cost_per_1m,
        extra_body=settings.llm_extra_body,
    )
    if provider == "openai_compatible":
        return OpenAICompatibleLLM(
            settings.llm_base_url, _secret(settings.llm_api_key), settings.llm_model, **common
        )
    if provider == "anthropic":
        return AnthropicLLM(_secret(settings.llm_api_key), settings.llm_model, settings.llm_base_url, **common)
    if provider == "gemini":
        return GeminiLLM(_secret(settings.llm_api_key), settings.llm_model, settings.llm_base_url, **common)
    if provider == "offline":
        return OfflineLLM(settings.llm_model)
    raise ProviderError(f"Unknown LLM_PROVIDER '{provider}'. Supported: {sorted(LLM_PROVIDERS)}")


def create_embedding(settings: Settings | None = None) -> EmbeddingProvider:
    settings = settings or get_settings()
    provider = (settings.embedding_provider or "hash").lower()
    if provider == "hash":
        return HashEmbedding(dim=settings.embedding_dim)
    if provider == "local":
        return LocalSentenceTransformerEmbedding(
            model=settings.embedding_model or "Qwen/Qwen3-Embedding-4B",
            dim=settings.embedding_dim,
            batch_size=settings.embedding_batch_size,
            device=settings.embedding_device,
            dtype=settings.embedding_dtype,
            max_seq_length=settings.embedding_max_seq_length,
            query_prompt=settings.embedding_query_prompt,
        )
    if provider == "openai_compatible":
        return OpenAICompatibleEmbedding(
            settings.embedding_base_url,
            _secret(settings.embedding_api_key),
            settings.embedding_model,
            settings.embedding_dim,
            timeout=settings.llm_timeout_seconds,
            max_retries=settings.llm_max_retries,
            batch_size=settings.embedding_batch_size,
        )
    raise ProviderError(f"Unknown EMBEDDING_PROVIDER '{provider}'. Supported: {sorted(EMBEDDING_PROVIDERS)}")


def create_reranker(settings: Settings | None = None) -> Reranker:
    settings = settings or get_settings()
    provider = (settings.rerank_provider or "none").lower()
    if provider == "none":
        return NoopReranker()
    if provider == "api":
        return APIReranker(
            settings.rerank_base_url,
            _secret(settings.rerank_api_key),
            settings.rerank_model,
        )
    if provider == "local":
        return CrossEncoderReranker(
            settings.rerank_model or "BAAI/bge-reranker-v2-m3",
            device=settings.rerank_device,
            dtype=settings.rerank_dtype,
            max_length=settings.rerank_max_length,
        )
    raise ProviderError(f"Unknown RERANK_PROVIDER '{provider}'. Supported: {sorted(RERANK_PROVIDERS)}")


__all__ = [
    "ChatMessage",
    "LLMResult",
    "TokenUsage",
    "create_embedding",
    "create_llm",
    "create_reranker",
]

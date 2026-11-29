"""Provider interfaces. Every provider is replaceable; nothing here is vendor-locked."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterator
from dataclasses import dataclass, field

from ..models import TokenUsage


class ProviderError(RuntimeError):
    """Provider/API failure with a user-actionable message."""


@dataclass
class ChatMessage:
    role: str  # system | user | assistant
    content: str


@dataclass
class LLMResult:
    text: str
    provider: str
    model: str | None = None
    usage: TokenUsage = field(default_factory=TokenUsage)
    finish_reason: str | None = None
    cost_usd: float | None = None
    raw: dict | None = None


class LLMProvider(ABC):
    name: str = "base"
    is_remote: bool = True

    def __init__(self, model: str | None = None, timeout: float = 120.0, max_retries: int = 3):
        self.model = model
        self.timeout = timeout
        self.max_retries = max_retries

    @abstractmethod
    def complete(self, messages: list[ChatMessage], **options) -> LLMResult:
        ...

    @abstractmethod
    def stream(self, messages: list[ChatMessage], **options) -> Iterator[str]:
        ...

    def embed_not_supported(self) -> None:
        raise ProviderError(f"{self.name} does not implement embeddings")


class EmbeddingProvider(ABC):
    name: str = "base"
    is_remote: bool = False

    def __init__(self, model: str | None = None, dim: int = 1024):
        self.model = model
        self.dim = dim

    @abstractmethod
    def embed(self, texts: list[str]) -> list[list[float]]:
        ...

    def embed_one(self, text: str) -> list[float]:
        vectors = self.embed([text])
        if not vectors:
            raise ProviderError("embedding provider returned no vector")
        return vectors[0]

    # Documents and queries are embedded differently by instruction-aware models
    # (e.g. Qwen3-Embedding). Providers that are not instruction-aware inherit the
    # plain text behaviour below.
    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return self.embed(texts)

    def embed_query(self, text: str) -> list[float]:
        return self.embed_one(text)


class Reranker(ABC):
    name: str = "none"
    is_remote: bool = False

    def __init__(self, model: str | None = None):
        self.model = model

    @abstractmethod
    def rerank(self, query: str, documents: list[str], top_n: int | None = None) -> list[tuple[int, float]]:
        """Return (document index, score) sorted best-first."""

"""Reranker adapters (optional stage)."""

from __future__ import annotations

import httpx

from ..base import ProviderError, Reranker
from ..http import bearer_headers, post_json


class NoopReranker(Reranker):
    name = "none"
    is_remote = False

    def rerank(self, query: str, documents: list[str], top_n: int | None = None) -> list[tuple[int, float]]:
        ranked = [(index, 1.0 - index * 0.001) for index in range(len(documents))]
        return ranked[:top_n] if top_n else ranked


class APIReranker(Reranker):
    """Cohere/Jina-compatible `/rerank` endpoint."""

    name = "api"
    is_remote = True

    def __init__(
        self,
        base_url: str | None,
        api_key: str | None,
        model: str | None,
        *,
        timeout: float = 60.0,
        max_retries: int = 2,
    ):
        super().__init__(model=model)
        if not base_url:
            raise ProviderError("Reranker: RERANK_BASE_URL is required for provider=api")
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.timeout = timeout
        self.max_retries = max_retries

    def _url(self) -> str:
        return self.base_url if self.base_url.endswith("/rerank") else f"{self.base_url}/rerank"

    def rerank(self, query: str, documents: list[str], top_n: int | None = None) -> list[tuple[int, float]]:
        if not documents:
            return []
        body: dict = {"query": query, "documents": documents}
        if self.model:
            body["model"] = self.model
        if top_n:
            body["top_n"] = top_n
        with httpx.Client(timeout=self.timeout) as client:
            payload = post_json(
                client,
                self._url(),
                headers=bearer_headers(self.api_key),
                json_body=body,
                max_retries=self.max_retries,
                provider="reranker",
            )
        items = payload.get("results") or payload.get("data") or []
        ranked: list[tuple[int, float]] = []
        for item in items:
            index = item.get("index")
            score = item.get("relevance_score", item.get("score"))
            if index is None or score is None:
                continue
            ranked.append((int(index), float(score)))
        if not ranked:
            raise ProviderError(f"reranker API returned no usable results: {str(payload)[:300]}")
        ranked.sort(key=lambda pair: pair[1], reverse=True)
        return ranked[:top_n] if top_n else ranked


class CrossEncoderReranker(Reranker):
    """Local cross-encoder (e.g. BAAI/bge-reranker-v2-m3), optional dependency."""

    name = "local"
    is_remote = False

    def __init__(
        self,
        model: str | None = "BAAI/bge-reranker-v2-m3",
        device: str = "auto",
        dtype: str = "bfloat16",
        max_length: int = 512,
    ):
        super().__init__(model=model)
        self.device = device
        self.dtype = dtype
        self.max_length = max_length
        self._model = None

    def _load(self):
        if self._model is not None:
            return self._model
        try:
            import torch
            from sentence_transformers import CrossEncoder
        except ImportError as exc:  # pragma: no cover - optional dependency
            raise ProviderError(
                "Local reranker requires sentence-transformers and torch: "
                "uv pip install -e '.[local-embeddings]'"
            ) from exc
        device = self.device
        if device == "auto":
            device = "cuda" if torch.cuda.is_available() else "cpu"
        model_kwargs = {}
        if self.dtype and self.dtype != "float32":
            dtype_map = {"bfloat16": torch.bfloat16, "float16": torch.float16}
            model_kwargs["torch_dtype"] = dtype_map.get(self.dtype, torch.bfloat16)
        try:
            self._model = CrossEncoder(
                self.model,
                device=device,
                max_length=self.max_length,
                model_kwargs=model_kwargs,
                local_files_only=True,
            )
        except Exception:
            self._model = CrossEncoder(
                self.model,
                device=device,
                max_length=self.max_length,
                model_kwargs=model_kwargs,
            )
        return self._model

    def rerank(self, query: str, documents: list[str], top_n: int | None = None) -> list[tuple[int, float]]:
        if not documents:
            return []
        model = self._load()
        scores = model.predict([(query, doc) for doc in documents])
        ranked = sorted(enumerate(scores), key=lambda pair: float(pair[1]), reverse=True)
        ranked = [(int(index), float(score)) for index, score in ranked]
        return ranked[:top_n] if top_n else ranked

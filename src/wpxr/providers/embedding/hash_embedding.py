"""Embedding adapters: deterministic hash baseline, local model, remote API."""

from __future__ import annotations

import hashlib
import math
import re

from ..base import EmbeddingProvider, ProviderError

_WORD_RE = re.compile(r"[0-9A-Za-z\u00c0-\u024f]+|[\u4e00-\u9fff]")


class HashEmbedding(EmbeddingProvider):
    """Deterministic feature hashing over word unigrams/bigrams + char 3-grams.

    Offline, dependency-free and fast. It captures lexical overlap but NOT semantics;
    it is a development/test baseline, never the recommended production embedder.
    """

    name = "hash"
    is_remote = False

    def __init__(self, dim: int = 1024, model: str | None = "hash-baseline"):
        super().__init__(model=model, dim=dim)

    def _features(self, text: str) -> list[str]:
        tokens = _WORD_RE.findall(text.lower())[:4000]
        features = list(tokens)
        features += [f"{a}_{b}" for a, b in zip(tokens, tokens[1:], strict=False)]
        joined = " ".join(tokens)
        features += [joined[i : i + 3] for i in range(0, min(len(joined), 8000) - 2)]
        return features

    def embed(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for text in texts:
            vec = [0.0] * self.dim
            for feature in self._features(text):
                digest = hashlib.blake2b(feature.encode("utf-8"), digest_size=8).digest()
                index = int.from_bytes(digest[:4], "big") % self.dim
                sign = 1.0 if digest[4] & 1 else -1.0
                vec[index] += sign
            norm = math.sqrt(sum(value * value for value in vec))
            vectors.append([value / norm for value in vec] if norm else vec)
        return vectors


class LocalSentenceTransformerEmbedding(EmbeddingProvider):
    """Local instruction-aware embedding model (Qwen3-Embedding, BGE-M3, ...).

    Requires the optional extra: `uv pip install -e '.[local-embeddings]'`.
    Weights are downloaded on first use (Qwen3-Embedding-4B: ~8 GB) and cached by
    huggingface_hub, outside the repository.
    """

    name = "local"
    is_remote = False

    def __init__(
        self,
        model: str | None = "Qwen/Qwen3-Embedding-4B",
        dim: int = 2560,
        batch_size: int = 8,
        device: str = "auto",
        dtype: str = "bfloat16",
        max_seq_length: int = 1024,
        query_prompt: str | None = None,
    ):
        super().__init__(model=model, dim=dim)
        self.batch_size = batch_size
        self.device = device
        self.dtype = dtype
        self.max_seq_length = max_seq_length
        self.query_prompt = query_prompt
        self._encoder = None

    def _load(self):
        if self._encoder is not None:
            return self._encoder
        try:
            import torch
            from sentence_transformers import SentenceTransformer
        except ImportError as exc:  # pragma: no cover - optional dependency
            raise ProviderError(
                "Local embeddings require sentence-transformers and torch: "
                "uv pip install -e '.[local-embeddings]'"
            ) from exc
        device = self.device
        if device == "auto":
            device = "cuda" if torch.cuda.is_available() else "cpu"
        model_kwargs = {}
        if self.dtype and self.dtype != "float32":
            dtype_map = {"bfloat16": torch.bfloat16, "float16": torch.float16, "float32": torch.float32}
            model_kwargs["torch_dtype"] = dtype_map.get(self.dtype, torch.bfloat16)
        try:
            # After the first download, load purely from the local HF cache (no network).
            encoder = SentenceTransformer(
                self.model, device=device, model_kwargs=model_kwargs, local_files_only=True
            )
        except Exception:
            encoder = SentenceTransformer(self.model, device=device, model_kwargs=model_kwargs)
        if self.max_seq_length:
            encoder.max_seq_length = self.max_seq_length
        self._encoder = encoder
        return encoder

    def _encode(self, texts: list[str], *, query: bool) -> list[list[float]]:
        encoder = self._load()
        kwargs: dict = {
            "batch_size": self.batch_size,
            "normalize_embeddings": True,
            "show_progress_bar": False,
            "convert_to_numpy": True,
        }
        if query:
            if self.query_prompt:
                prompt = self.query_prompt
                if "Query:" in prompt:
                    prompt = prompt.split("Query:")[0].rstrip() + "\nQuery: "
                kwargs["prompt"] = prompt
            elif "query" in (getattr(encoder, "prompts", None) or {}):
                kwargs["prompt_name"] = "query"
        try:
            vectors = encoder.encode(texts, **kwargs)
        except TypeError:
            # Older sentence-transformers without the `prompt` kwarg.
            kwargs.pop("prompt", None)
            vectors = encoder.encode(texts, **kwargs)
        result = [list(map(float, vector)) for vector in vectors]
        if result:
            self.dim = len(result[0])
        return result

    def embed(self, texts: list[str]) -> list[list[float]]:
        return self._encode(texts, query=False)

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return self._encode(texts, query=False)

    def embed_query(self, text: str) -> list[float]:
        vectors = self._encode([text], query=True)
        if not vectors:
            raise ProviderError("embedding provider returned no vector")
        return vectors[0]

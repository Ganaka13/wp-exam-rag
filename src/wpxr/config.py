"""Configuration (env / .env driven). Secrets are never logged or serialised."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_EMPTY_TO_NONE = (
    "llm_base_url",
    "llm_api_key",
    "llm_model",
    "embedding_base_url",
    "embedding_api_key",
    "embedding_model",
    "rerank_base_url",
    "rerank_api_key",
    "rerank_model",
    "qdrant_api_key",
    "qdrant_url",
    "llm_input_cost_per_1m",
    "llm_output_cost_per_1m",
    "embedding_query_prompt",
    "query_rewrite_model",
)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_name: str = "WP-Exam-RAG"
    data_dir: Path = Path("data")
    sources_dir: Path = Path("sources")

    # LLM
    llm_provider: str = "openai_compatible"
    llm_base_url: str | None = None
    llm_api_key: SecretStr | None = None
    llm_model: str | None = None
    llm_temperature: float = 0.2
    llm_max_output_tokens: int = 2048
    llm_context_window: int = 128_000
    llm_timeout_seconds: float = 120.0
    llm_max_retries: int = 3
    llm_stream: bool = True
    llm_requests_per_minute: int = 60
    llm_input_cost_per_1m: float | None = None
    llm_output_cost_per_1m: float | None = None
    # Extra JSON body fields for OpenAI-compatible requests, e.g.
    # LLM_EXTRA_BODY={"thinking": {"type": "disabled"}}
    llm_extra_body: dict[str, Any] = Field(default_factory=dict)

    # Embedding
    embedding_provider: str = "hash"
    embedding_model: str | None = "BAAI/bge-m3"
    embedding_base_url: str | None = None
    embedding_api_key: SecretStr | None = None
    embedding_dim: int = 1024
    embedding_batch_size: int = 32
    embedding_device: str = "auto"
    embedding_dtype: str = "bfloat16"
    embedding_max_seq_length: int = 1024
    embedding_query_prompt: str | None = None

    # Reranker
    rerank_provider: str = "none"
    rerank_model: str | None = None
    rerank_base_url: str | None = None
    rerank_api_key: SecretStr | None = None
    rerank_device: str = "auto"
    rerank_dtype: str = "bfloat16"
    rerank_max_length: int = 512

    # Storage / retrieval
    vector_backend: str = "local"
    qdrant_url: str | None = "http://localhost:6333"
    qdrant_api_key: SecretStr | None = None
    qdrant_collection: str = "wpxr_chunks"
    retrieval_top_k: int = 40
    rerank_top_k: int = 8
    hybrid_alpha: float = 0.5
    max_context_tokens: int = 16_000

    # Query rewriting for long exam prompts: none | heuristic | llm
    query_rewrite_provider: str = "heuristic"
    query_rewrite_model: str | None = None
    query_rewrite_min_chars: int = 900
    query_rewrite_max_subqueries: int = 4
    # merge_then_rerank | rerank_per_query
    retrieval_fusion_mode: str = "merge_then_rerank"

    # Rights / privacy
    allow_external_api_by_default: bool = False
    private_mode: bool = False

    # HTTP collection
    fetch_user_agent: str = "WP-Exam-RAG/0.1 (+local research; set FETCH_USER_AGENT)"
    fetch_timeout_seconds: float = 60.0
    fetch_max_retries: int = 3
    fetch_rate_limit_rps: float = 1.0
    fetch_respect_robots: bool = True

    # Server
    host: str = "127.0.0.1"
    port: int = 8000

    @field_validator(*_EMPTY_TO_NONE, mode="before")
    @classmethod
    def _blank_to_none(cls, value):
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("retrieval_fusion_mode")
    @classmethod
    def _check_fusion_mode(cls, value: str) -> str:
        if value not in {"merge_then_rerank", "rerank_per_query"}:
            raise ValueError(
                "RETRIEVAL_FUSION_MODE must be 'merge_then_rerank' or 'rerank_per_query'"
            )
        return value

    @field_validator("query_rewrite_provider")
    @classmethod
    def _check_rewrite_provider(cls, value: str) -> str:
        if value not in {"none", "heuristic", "llm"}:
            raise ValueError("QUERY_REWRITE_PROVIDER must be 'none', 'heuristic' or 'llm'")
        return value

    @field_validator("vector_backend")
    @classmethod
    def _check_vector_backend(cls, value: str) -> str:
        if value not in {"local", "qdrant"}:
            raise ValueError("VECTOR_BACKEND must be 'local' or 'qdrant'")
        return value

    # --- derived paths --------------------------------------------------
    @property
    def raw_dir(self) -> Path:
        return self.data_dir / "raw"

    @property
    def processed_dir(self) -> Path:
        return self.data_dir / "processed"

    @property
    def index_dir(self) -> Path:
        return self.data_dir / "index"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "metadata" / "catalog.db"

    @property
    def reports_dir(self) -> Path:
        return self.data_dir / "reports"

    @property
    def eval_dir(self) -> Path:
        """Evaluation-only material (e.g. WPK papers for DeepEval); never ingested."""
        return self.data_dir / "eval"

    @property
    def vectors_path(self) -> Path:
        return self.index_dir / "vectors.npz"

    def ensure_dirs(self) -> None:
        for path in (
            self.data_dir,
            self.raw_dir,
            self.processed_dir,
            self.index_dir,
            self.db_path.parent,
            self.reports_dir,
            self.eval_dir,
        ):
            path.mkdir(parents=True, exist_ok=True)

    # --- safety ---------------------------------------------------------
    def secret_values(self) -> list[str]:
        values: list[str] = []
        for secret in (self.llm_api_key, self.embedding_api_key, self.rerank_api_key, self.qdrant_api_key):
            if isinstance(secret, SecretStr):
                raw = secret.get_secret_value()
                if raw:
                    values.append(raw)
        return values

    def public_dict(self) -> dict:
        """Safe to expose through the API / logs: no secrets, no filesystem internals."""
        return {
            "app_name": self.app_name,
            "llm": {
                "provider": self.llm_provider,
                "model": self.llm_model,
                "base_url": self.llm_base_url,
                "api_key_configured": bool(self.llm_api_key and self.llm_api_key.get_secret_value()),
                "temperature": self.llm_temperature,
                "max_output_tokens": self.llm_max_output_tokens,
                "extra_body_keys": sorted(self.llm_extra_body),
                "context_window": self.llm_context_window,
                "stream": self.llm_stream,
            },
            "embedding": {
                "provider": self.embedding_provider,
                "model": self.embedding_model,
                "dim": self.embedding_dim,
                "device": self.embedding_device,
                "dtype": self.embedding_dtype,
                "max_seq_length": self.embedding_max_seq_length,
                "query_prompt_configured": bool(self.embedding_query_prompt),
                "api_key_configured": bool(
                    self.embedding_api_key and self.embedding_api_key.get_secret_value()
                ),
            },
            "rerank": {
                "provider": self.rerank_provider,
                "model": self.rerank_model,
                "api_key_configured": bool(
                    self.rerank_api_key and self.rerank_api_key.get_secret_value()
                ),
            },
            "retrieval": {
                "vector_backend": self.vector_backend,
                "retrieval_top_k": self.retrieval_top_k,
                "rerank_top_k": self.rerank_top_k,
                "hybrid_alpha": self.hybrid_alpha,
                "max_context_tokens": self.max_context_tokens,
            },
            "privacy": {
                "private_mode": self.private_mode,
                "allow_external_api_by_default": self.allow_external_api_by_default,
            },
        }


_settings: Settings | None = None


def get_settings(refresh: bool = False) -> Settings:
    global _settings
    if _settings is None or refresh:
        _settings = Settings()
    return _settings

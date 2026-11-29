"""Vector stores: local numpy store (default) or Qdrant (optional).

Vectors are only ever computed for chunks whose rights allow it. When a remote
embedding provider is configured, denied chunks simply have no vector and remain
retrievable through BM25 only.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path

import numpy as np

from ..config import Settings, get_settings
from ..logging import get_logger

log = get_logger(__name__)


class VectorStore(ABC):
    is_remote: bool = False
    name: str = "base"

    @abstractmethod
    def upsert(self, ids: list[str], vectors: list[list[float]]) -> None: ...

    @abstractmethod
    def search(
        self, vector: list[float], limit: int = 40, allowed_ids: set[str] | None = None
    ) -> list[tuple[str, float]]: ...

    @abstractmethod
    def delete(self, ids: list[str]) -> None: ...

    @abstractmethod
    def count(self) -> int: ...

    @abstractmethod
    def clear(self) -> None: ...


class LocalVectorStore(VectorStore):
    """Single-process numpy store persisted as .npz (fine for <= ~100k chunks)."""

    name = "local"

    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._ids: list[str] = []
        self._matrix: np.ndarray | None = None
        self._dirty = False
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            data = np.load(self.path, allow_pickle=False)
            self._ids = [str(x) for x in data["ids"].tolist()]
            matrix = data["vectors"].astype(np.float32)
            if matrix.shape[0] != len(self._ids):
                raise ValueError("vector/id count mismatch")
            self._matrix = matrix
        except (OSError, ValueError, KeyError) as exc:
            log.warning("could not load vector store %s (%s); starting empty", self.path, exc)
            self._ids = []
            self._matrix = None

    def save(self) -> None:
        if not self._dirty:
            return
        ids = np.array(self._ids, dtype=np.str_)
        vectors = self._matrix if self._matrix is not None else np.zeros((0, 0), dtype=np.float32)
        tmp = self.path.with_suffix(".tmp.npz")
        np.savez(tmp, ids=ids, vectors=vectors)
        tmp.replace(self.path)
        self._dirty = False

    def _normalize(self, vector: list[float]) -> np.ndarray:
        arr = np.asarray(vector, dtype=np.float32)
        norm = float(np.linalg.norm(arr))
        return arr / norm if norm else arr

    def upsert(self, ids: list[str], vectors: list[list[float]]) -> None:
        if not ids:
            return
        if len(ids) != len(vectors):
            raise ValueError("ids and vectors must have the same length")
        new_matrix = np.vstack([self._normalize(v) for v in vectors]).astype(np.float32)
        if self._matrix is None or not self._ids:
            self._ids = list(ids)
            self._matrix = new_matrix
            self._dirty = True
            return
        positions = {chunk_id: pos for pos, chunk_id in enumerate(self._ids)}
        append_ids: list[str] = []
        append_vectors: list[np.ndarray] = []
        for row, chunk_id in enumerate(ids):
            if chunk_id in positions:
                self._matrix[positions[chunk_id]] = new_matrix[row]
            else:
                append_ids.append(chunk_id)
                append_vectors.append(new_matrix[row])
        if append_ids:
            self._ids.extend(append_ids)
            self._matrix = np.vstack([self._matrix, np.vstack(append_vectors)]).astype(np.float32)
        self._dirty = True

    def search(
        self, vector: list[float], limit: int = 40, allowed_ids: set[str] | None = None
    ) -> list[tuple[str, float]]:
        if self._matrix is None or not self._ids:
            return []
        query = self._normalize(vector)
        if query.shape[0] != self._matrix.shape[1]:
            raise ValueError(
                f"embedding dimension mismatch: query {query.shape[0]} vs index {self._matrix.shape[1]}. "
                "The embedding model changed; run `wpxr index --rebuild`."
            )
        scores = self._matrix @ query
        if allowed_ids is not None:
            if not allowed_ids:
                return []
            mask = np.array([cid in allowed_ids for cid in self._ids])
            if not mask.any():
                return []
            indices = np.flatnonzero(mask)
            scores = scores[indices]
        else:
            indices = np.arange(len(self._ids))
        top = min(limit, len(indices))
        order = np.argpartition(-scores, top - 1)[:top]
        order = order[np.argsort(-scores[order])]
        return [(self._ids[int(indices[i])], float(scores[i])) for i in order]

    def delete(self, ids: list[str]) -> None:
        if not ids or self._matrix is None:
            return
        drop = set(ids)
        keep = [pos for pos, cid in enumerate(self._ids) if cid not in drop]
        self._ids = [self._ids[pos] for pos in keep]
        self._matrix = self._matrix[keep] if keep else None
        self._dirty = True

    def count(self) -> int:
        return len(self._ids)

    def clear(self) -> None:
        self._ids = []
        self._matrix = None
        self._dirty = True
        if self.path.exists():
            self.path.unlink()


class QdrantVectorStore(VectorStore):
    """Qdrant backend. Filtering is applied client-side after an over-fetch."""

    name = "qdrant"
    is_remote = True

    def __init__(self, url: str | None, collection: str, api_key: str | None = None, dim: int = 1024):
        try:
            from qdrant_client import QdrantClient
            from qdrant_client.http import models as qmodels
        except ImportError as exc:  # pragma: no cover - optional dependency
            from ..providers.base import ProviderError

            raise ProviderError("Qdrant backend requires: uv pip install -e '.[qdrant]'") from exc
        if not url:
            from ..providers.base import ProviderError

            raise ProviderError("QDRANT_URL is required when VECTOR_BACKEND=qdrant")
        self._qmodels = qmodels
        self.client = QdrantClient(url=url, api_key=api_key, timeout=30.0)
        self.collection = collection
        self.dim = dim
        self._ensure_collection()

    def _ensure_collection(self) -> None:
        from qdrant_client.http.exceptions import UnexpectedResponse

        try:
            self.client.get_collection(self.collection)
        except (UnexpectedResponse, ValueError):
            self.client.recreate_collection(
                collection_name=self.collection,
                vectors_config=self._qmodels.VectorParams(
                    size=self.dim, distance=self._qmodels.Distance.COSINE
                ),
            )

    def upsert(self, ids: list[str], vectors: list[list[float]]) -> None:
        points = [
            self._qmodels.PointStruct(id=_qdrant_id(chunk_id), vector=vector, payload={"chunk_id": chunk_id})
            for chunk_id, vector in zip(ids, vectors, strict=False)
        ]
        for start in range(0, len(points), 256):
            self.client.upsert(collection_name=self.collection, points=points[start : start + 256])

    def search(
        self, vector: list[float], limit: int = 40, allowed_ids: set[str] | None = None
    ) -> list[tuple[str, float]]:
        over_fetch = limit * 3 if allowed_ids else limit
        hits = self.client.search(collection_name=self.collection, query_vector=vector, limit=over_fetch)
        results = []
        for hit in hits:
            chunk_id = (hit.payload or {}).get("chunk_id")
            if chunk_id is None:
                continue
            if allowed_ids is not None and chunk_id not in allowed_ids:
                continue
            results.append((str(chunk_id), float(hit.score)))
        return results[:limit]

    def delete(self, ids: list[str]) -> None:
        if not ids:
            return
        self.client.delete(
            collection_name=self.collection,
            points_selector=self._qmodels.PointIdsList(points=[_qdrant_id(cid) for cid in ids]),
        )

    def count(self) -> int:
        return int(self.client.count(collection_name=self.collection, exact=True).count)

    def clear(self) -> None:
        self.client.delete_collection(self.collection)
        self._ensure_collection()


def _qdrant_id(chunk_id: str) -> str:
    """Qdrant accepts UUID strings; our chunk ids are UUIDv5 strings."""
    return chunk_id


def build_vector_store(settings: Settings | None = None) -> VectorStore:
    settings = settings or get_settings()
    if settings.vector_backend == "qdrant":
        api_key = settings.qdrant_api_key.get_secret_value() if settings.qdrant_api_key else None
        return QdrantVectorStore(
            settings.qdrant_url, settings.qdrant_collection, api_key, dim=settings.embedding_dim
        )
    return LocalVectorStore(settings.vectors_path)

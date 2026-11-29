"""Local FastAPI backend (search, ask, streaming, catalog, stats)."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field

from .. import __version__
from ..config import Settings, get_settings
from ..models import DocumentType
from ..providers.base import ProviderError
from ..registry import SourceRegistry
from ..store.db import Database, SearchFilters

FRONTEND = Path(__file__).resolve().parents[3] / "frontend" / "index.html"


class AskRequest(BaseModel):
    question: str = Field(min_length=2, max_length=4000)
    module: str | None = None
    source: str | None = None
    document_type: DocumentType | None = None
    law: str | None = None
    language: str | None = None
    exam_year: int | None = None
    exam_date: str | None = None
    use_rerank: bool = True


class SearchRequest(AskRequest):
    top_k: int | None = Field(default=None, ge=1, le=100)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    app = FastAPI(title="WP-Exam-RAG", version=__version__, docs_url="/api/docs", openapi_url="/api/openapi.json")
    registry = SourceRegistry(settings.sources_dir, settings)
    db = Database(settings.db_path)
    db.init_schema()

    def pipeline():
        from ..rag.pipeline import RAGPipeline

        return RAGPipeline(settings=settings, db=db, registry=registry)

    def filters(payload: AskRequest) -> SearchFilters:
        return SearchFilters(
            source_id=payload.source,
            document_type=str(payload.document_type) if payload.document_type else None,
            module=payload.module,
            exam_year=payload.exam_year,
            law_name=payload.law,
            language=payload.language,
        )

    @app.get("/api/health")
    def health() -> dict:
        return {"status": "ok", "version": __version__, "stats": db.stats()}

    @app.get("/api/config")
    def config() -> dict:
        return settings.public_dict()

    @app.get("/api/sources")
    def sources() -> list[dict]:
        return registry.summary()

    @app.get("/api/documents")
    def documents(source: str | None = None, doc_type: str | None = None, limit: int = 100) -> list[dict]:
        return db.list_documents(source_id=source, document_type=doc_type, limit=min(limit, 500))

    @app.get("/api/stats")
    def stats() -> dict:
        return db.stats()

    @app.get("/api/laws/{law_slug}/versions")
    def law_versions(law_slug: str) -> dict:
        return {"law_slug": law_slug, "versions": db.law_versions(law_slug)}

    @app.post("/api/search")
    def search(payload: SearchRequest) -> dict:
        try:
            chunks = pipeline().search(
                payload.question,
                filters=filters(payload),
                top_k=payload.top_k,
                use_rerank=payload.use_rerank,
                exam_year=payload.exam_year,
                exam_date=payload.exam_date,
            )
        except (ProviderError, ValueError) as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        return {
            "query": payload.question,
            "results": [
                {
                    "chunk_id": item.chunk.chunk_id,
                    "label": item.chunk.law_name or item.chunk.title,
                    "section": item.chunk.section,
                    "absatz": item.chunk.absatz,
                    "exam_year": item.chunk.exam_year,
                    "document_type": str(item.chunk.document_type),
                    "score": item.score,
                    "scores": item.scores,
                    "text": item.chunk.text,
                    "source_url": item.chunk.source_url,
                }
                for item in chunks
            ],
        }

    @app.post("/api/ask")
    def ask(payload: AskRequest) -> dict:
        try:
            answer = pipeline().ask(
                payload.question,
                filters=filters(payload),
                exam_year=payload.exam_year,
                exam_date=payload.exam_date,
                language=payload.language,
                use_rerank=payload.use_rerank,
            )
        except ProviderError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        return answer.model_dump()

    @app.post("/api/ask/stream")
    def ask_stream(payload: AskRequest) -> StreamingResponse:
        def event_source():
            for event in pipeline().ask_stream(
                payload.question,
                filters=filters(payload),
                exam_year=payload.exam_year,
                exam_date=payload.exam_date,
                language=payload.language,
                use_rerank=payload.use_rerank,
            ):
                yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
            yield "data: [DONE]\n\n"

        return StreamingResponse(
            event_source(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        if FRONTEND.exists():
            return FileResponse(FRONTEND)
        raise HTTPException(status_code=404, detail="frontend/index.html not found")

    return app

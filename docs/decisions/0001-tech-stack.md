# ADR 0001 — Tech stack and storage

Status: accepted (2026-11-28)

## Context

Local-first RAG for a single user (later: other self-hosters). Requirements: German
legal text with exact paragraph lookups, hybrid retrieval, legal version snapshots,
rights-aware external API usage, no local LLM, minimal operational overhead. The brief
lists Python/FastAPI/Qdrant/SQLite/React as *candidates*, not constraints.

The development machine enforces Windows Application Control: unsigned compiled
extensions (`lxml`, `PyMuPDF`) are blocked. The stack must work with pure-Python
dependencies.

## Decision

1. **Python 3.12 + `uv`**, `src/` layout, Typer CLI, Pydantic v2 settings/models.
2. **SQLite** for documents, chunks, versions, fetch log, usage log.
   `sqlite3` FTS5 (`unicode61 remove_diacritics 2`) provides BM25 with zero services.
3. **Vector store**: default local `.npz` numpy store (cosine), with a Qdrant adapter
   selected by `VECTOR_BACKEND=qdrant`. Metadata filters are resolved in SQL, so the
   vector store only needs ids + vectors.
4. **XML**: stdlib `xml.etree.ElementTree` instead of `lxml` (no compiled dependency,
   no external entity resolution). **PDF**: `pypdf` instead of PyMuPDF; PyMuPDF remains
   an optional extra.
5. **HTML**: BeautifulSoup with `html.parser`.
6. **Web UI**: dependency-free `frontend/index.html` rather than Next.js. The API is
   the product surface; a framework can be added once the features stabilise.
7. **Providers**: hand-written adapters + factories (no LangChain/LlamaIndex) because
   the pipeline is small, the rights gate must be explicit, and protocol differences
   (OpenAI/Anthropic/Gemini) are real.

## Consequences

Positive: one-file deployment, no Docker requirement, tests run offline, every gate is
inspectable, no framework version churn.

Negative: numpy store is O(n) per query and single-process; FTS5 is not a German
linguistic analyzer; Qdrant path is untested in CI; larger corpora will need the Qdrant
backend and a real embedding model.

Revisit when: corpus > ~100k chunks, multi-user deployment, or measured retrieval
quality below target.

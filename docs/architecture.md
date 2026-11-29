# Architecture

Status: Phase 0–3 MVP. This document is the reference for design decisions and known
limits. It is updated when behaviour changes, not aspirational.

## 1. Goals and non-goals

**Goals**
- Local-first knowledge base; remote LLM only, no local LLM required.
- Verifiable answers: every substantive claim links to a source chunk and locator.
- Legal-version honesty: never present current law as historically applicable law.
- Rights-aware: unknown-rights documents never leave the machine by default.
- Replaceable providers (LLM, embeddings, reranker) and replaceable stores.

**Non-goals (v1)**
- Being a general chatbot, legal advice, or an official WPK solution source.
- Crawling paywalled/licensed material, bypassing robots.txt or DRM.
- Multi-user accounts, Kubernetes, Postgres/Elasticsearch.
- Perfect PDF layout reconstruction (tables/figures remain best-effort).

## 2. Component map

```text
sources/*.yaml ──► registry.py ──► policy: hosts, rights, licenses
                                      │
collectors/ (laws, WPK, EUR-Lex, manifests)  ← robots.txt, rate limit, conditional GET
                                      │
                            data/raw/<source>/...  + SQLite documents/fetch_log
                                      │
ingestion/ (gii XML, HTML, PDF) ──► chunking ──► data/processed/<doc>/{chunks.jsonl,document.json}
                                      │
                         SQLite: chunks + FTS5 BM25 + law_versions
                                      │
              embeddings (local | hash | API) ──► data/index/vectors.npz | Qdrant
                                      │
rag/hybrid_search (exact + BM25 + CJK substring + dense, weighted RRF)
                                      │
                     optional reranker ──► context_builder (rights gate, budget)
                                      │
                      LLM adapter (OpenAI-compatible | Anthropic | Gemini | offline)
                                      │
                        answer + [S1..Sn] + warnings + usage log
```

Entry points: `wpxr` CLI (`src/wpxr/cli.py`), FastAPI (`src/wpxr/api/app.py`), and the
single-page UI (`frontend/index.html`).

## 3. Package layout

| Path | Responsibility |
|---|---|
| `src/wpxr/config.py` | env/.env settings, derived paths, secret-safe public dict |
| `src/wpxr/registry.py` | YAML source/licence registry; **all** policy decisions |
| `src/wpxr/collectors/` | policy-gated HTTP fetchers, dedupe, checkpoints |
| `src/wpxr/ingestion/` | gii XML, HTML, PDF parsing; chunking; versioning; pipeline |
| `src/wpxr/store/db.py` | SQLite schema, FTS5, filters, versions, usage log |
| `src/wpxr/store/vector_store.py` | numpy store (default) / Qdrant adapter |
| `src/wpxr/providers/` | LLM / embedding / reranker adapters + factories |
| `src/wpxr/rag/` | query planning, hybrid retrieval, context, generation |
| `src/wpxr/legal/` | citation parsing/formatting |
| `src/wpxr/importer.py` | BYOD import and per-document rights override |

## 4. Storage model

**SQLite (`data/metadata/catalog.db`)**
- `documents`: one row per snapshot/import; SHA-256, rights flags, law/exam metadata.
- `chunks`: text + structural locator (`law_name`, `section`, `absatz`, `page_*`),
  `is_indexable` (0 for parent chunks), rights flags copied from the document.
- `chunks_fts`: FTS5 (`unicode61 remove_diacritics 2`) over chunk text/law/section.
  Only `is_indexable=1` chunks are inserted.
- `law_versions`: `(law_slug, sha256)` snapshots with `valid_from`/`valid_to` + evidence.
- `fetch_log`: URL checkpoints (ETag, Last-Modified, hash) for incremental collection.
- `document_permissions`: explicit user acknowledgements for external API transfer.
- `usage_log`: provider/model/operation/tokens/cost per call.
- `ingest_log`: ingestion outcomes for traceability.

**Vectors**: `data/index/vectors.npz` (ids + float32 matrix, cosine via dot product)
by default. Qdrant is optional (`VECTOR_BACKEND=qdrant`). Embedding model identity is
stored per chunk (`embedding_model = "<provider>:<model>"`), so a model switch can be
detected; a dimension mismatch raises an actionable error instead of mixing spaces.

## 5. Chunking

| Type | Strategy |
|---|---|
| Law | One chunk per Absatz; non-indexed parent chunk per norm holds the full text (small-to-big). Text always prefixed with `HGB § 253 – Titel`. Footnotes kept on the parent. |
| Exam | One chunk per Aufgabe; long tasks split into overlapping windows with a non-indexed parent. Carries `exam_year`, `exam_session`, `question_number`, `page_start/end`. |
| Textbook/other | Heading-aware windowing (max 1600 chars, ~150 overlap) with heading path preserved. |

IDs are deterministic (`uuid5(document_id, structural_path, key)`), so re-ingestion is
idempotent and citations remain stable.

## 6. Retrieval

1. **Query plan** (`rag/query.py`): language guess, citation parsing, ZH/EN→DE glossary
   expansion (curated, explicitly non-authoritative).
2. **Candidates**:
   - exact legal lookup on `(law_name, section, absatz)` — weight 10,
   - BM25 via FTS5 (columns weighted 1.0/2.0/4.0 for text/law/section),
   - CJK substring fallback (`LIKE`) because FTS5 is not CJK-segmenting,
   - dense cosine search (optional; degraded gracefully with a diagnostic reason).
3. **Fusion**: weighted RRF (`k=60`); dense weight = `HYBRID_ALPHA * 2`.
4. **Rerank** (optional): API or local cross-encoder; failures fall back to fusion order.
5. **Fusion mode**: `merge_then_rerank` (default) merges candidates then reranks once;
   `rerank_per_query` reranks each rewritten sub-query independently and rank-fuses the
   results (`RETRIEVAL_FUSION_MODE`).
6. **Context**: parent expansion for short child chunks, dedupe, token budget, source
   numbering `[S1..Sn]`, and the rights gate (see §7).

Metadata filters: `source_id`, `document_type`, `module`, `exam_year`, `exam_session`,
`language`, `law_name`, `valid_on`, `document_ids`, `external_api_required`.

## 7. Rights enforcement (two gates)

**Gate 1 — collection**: `Fetcher` requires an allowed host from the registry, checks
robots.txt (cached per host), rate-limits per host, retries with backoff, and records
ETag/Last-Modified. `user-import` has no allowed hosts, so it cannot fetch anything.

**Gate 2 — external API** (`SourceRegistry.is_external_api_allowed`):
- `PRIVATE_MODE=true` → deny everything remote.
- explicit per-document override → that value (requires `--acknowledge`).
- `official_work | open_license | public_domain` **and** licence grants → allow.
- otherwise → `ALLOW_EXTERNAL_API_BY_DEFAULT` (default `false`).

Remote embeddings only receive allowed chunks (the rest stay BM25-searchable), and the
index report states how many were withheld. Remote LLM context is filtered in
`build_context`, which emits a warning when something was withheld. Nothing about
rights is silent.

## 8. Legal versioning

Reality: `gesetze-im-internet.de` publishes only the *consolidated current* text and no
`valid_from`. Therefore:

- Every harvest is stored as a separate snapshot (`document_id` includes the SHA-256).
- `law_versions` keeps the GII `builddate` and `standangabe` verbatim as evidence.
- When a newer snapshot arrives, the old one gets `valid_to = retrieval timestamp` and
  the evidence string is appended with `valid_to inferred from retrieval of newer
  snapshot` — an inference, labelled as such.
- `resolve_law_version(slug, date)` treats a missing `valid_from` as
  `retrieved_at`-bounded: a snapshot cannot be claimed for a date before it was
  observed.
- `resolve_applicable_date(exam_year, exam_date)` requires an explicit `--exam-date`;
  a year alone produces a warning, never a silent assumption.
- When no archived version covers a requested date, retrieval proceeds but the answer
  carries a warning that the historical version is **not** verified.

Historical gap: `recht.bund.de` / BGBl. acquisition is not implemented (no verified
machine interface yet). This is the main open accuracy gap.

## 9. Failure modes and degradation

| Failure | Behaviour |
|---|---|
| No LLM configured | Falls back to `OfflineLLM`, answer labelled as extractive, warning emitted |
| No vectors / embedding error | BM25 + exact lookup only, diagnostic reason recorded |
| Reranker error | Fusion order kept, warning logged |
| FTS parse error | Empty BM25 result, logged (no crash) |
| PDF without text layer | Explicit error pointing to the OCR roadmap item |
| Rights veto | Chunk skipped from context/embeddings + visible warning |
| Dimension mismatch after model change | Error telling the user to run `wpxr index --rebuild` |

## 10. Known limitations

1. Exam segmentation is heuristic. WPK papers with an unusual layout (points-overview
   pages, sub-question numbering) may fall back to one document-level part.
2. PDF tables/figures are flattened; OCR is not implemented.
3. Only 3 WPK exam documents were ingested during development validation; the full
   archive (~170 PDFs across 2004–2026) has not been regression-tested.
   Embeddings use Qwen3-Embedding-4B (2560 dims, GPU bf16, ~8 GB VRAM); CPU-only
   deployments should switch to the 0.6B variant or accept much slower indexing.
4. BM25 uses SQLite FTS5, not a German linguistic analyzer (no stemming/compound
   splitting). Compound terms rely on prefix matching and exact lookups.
5. Qdrant backend is implemented but was **not** integration-tested against a live
   container in this environment.
6. No embedding of parent chunks; small-to-big expansion is textual, not semantic.
7. The web UI has no authentication and binds to `127.0.0.1` by default. Do not expose
   it publicly without adding auth and TLS.
8. `wpxr ask_stream` uses real provider streaming; the UI consumes SSE. Token usage for
   the offline provider is estimated.

## 11. Decisions

See `docs/decisions/`: 0001 tech stack, 0002 rights policy, 0003 legal-version honesty.

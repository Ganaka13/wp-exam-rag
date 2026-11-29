# AGENTS.md — long-term development constraints

This file is binding for any AI agent or contributor working on this repository.

## Project identity

**WP-Exam-RAG** — local-first RAG study system for the German Wirtschaftsprüferexamen.
Python 3.12 + FastAPI + SQLite/FTS5 + numpy/Qdrant + remote LLM APIs.

Read first: `sow.txt` is the original brief; `docs/architecture.md` is the current
design; `docs/roadmap.md` is the plan. When they disagree, the code + this file win, and
the docs must be updated.

## Absolute rules

1. **Never fabricate data.** No invented URLs, ISBNs, law paragraph texts, court
   citations, exam solutions, download counts or test results. If unverified, write
   `unknown`/`null` and mark `needs_verification`.
2. **Rights first.** Unknown rights ⇒ `redistribution_allowed=false`,
   `external_api_allowed=false`. Never upload unknown-rights content to a remote API.
   Never bypass paywalls, logins, DRM, CAPTCHAs or robots.txt.
3. **No secrets in code, logs, tests or Git.** Only `.env` (git-ignored) and env vars.
   Add new secrets to `Settings` as `SecretStr` and to the redaction allowlist.
4. **No silent degradation.** Every fallback (offline LLM, BM25-only retrieval, withheld
   chunks, missing history) must produce a warning visible in the CLI/UI/API response.
5. **No legal-version guessing.** Exam year ≠ applicable law date. Missing history is
   reported, not filled with current law.
6. **Citation or silence.** Answers must cite `[S1..Sn]`; if retrieval is empty, say so.
7. **Do not commit harvested corpora, indexes, databases or study data.** `data/` is
   git-ignored. Tests use project-authored fixtures only.
8. **Keep the MVP runnable.** Do not add Postgres, Redis, Elasticsearch, Kubernetes,
   agent frameworks or a JS build step without an accepted ADR.

## Workflow

```bash
uv sync --extra dev --extra pdf
uv run pytest -q                     # must stay green, offline
uv run ruff check src tests
uv run python -m wpxr --help
uv run python scripts/dev_seed.py --laws HGB --limit 1
```

- Every behavioural change needs a test. Every rights/policy change needs a test *and*
  a doc update.
- New source: update `sources/official_sources.yaml` (+ `licenses.yaml` if needed),
  record `verified_at` and the exact HTTP evidence.
- New chunker/parser: keep deterministic ids (`uuid5`), add fixture tests.
- New provider: implement the ABC in `src/wpxr/providers/base.py`, add an adapter test
  with `respx` (no real network), wire it in `providers/factory.py`, document it in
  `docs/api-providers.md`.
- Schema change: extend `SCHEMA` in `store/db.py` with `CREATE TABLE IF NOT EXISTS` /
  additive columns, plus a note in `docs/architecture.md`.

## Conventions

- Absolute imports from `wpxr`, `from __future__ import annotations`, type hints.
- German legal terminology stays German; user-facing text may be German/English/Chinese.
- Errors: `PolicyError` for rights/host violations, `ProviderError` for API issues,
  `IngestError`/`PdfUnavailableError` for parsing; all messages must be actionable.
- No `print()` in library code (CLI may use `rich`).
- Keep SQL in `store/db.py`; no ad-hoc SQL in CLI/API.

## Rights-sensitive files (read before touching)

- `src/wpxr/registry.py` — the policy engine.
- `src/wpxr/collectors/base.py` — the fetch gate.
- `src/wpxr/rag/context_builder.py` — the external-API gate.
- `src/wpxr/rag/indexer.py` — the embedding gate.
- `src/wpxr/importer.py` — BYOD opt-in flow.

Any change here requires `tests/test_registry_policy.py`, `tests/test_indexer_rights.py`,
`tests/test_retrieval.py::test_context_filters_denied_chunks_for_remote_llm` and
`tests/test_importer.py` to pass unchanged (or be strengthened, never weakened).

## Definition of done

- Tests pass offline; new behaviour covered.
- `ruff` clean.
- Docs/roadmap updated (status + limitations, no marketing).
- `README.md` quickstart still accurate.
- No new secret, corpus file or generated artifact in `git status`.
- If something could not be verified in this environment, say so explicitly in the
  final summary and in `docs/roadmap.md`.

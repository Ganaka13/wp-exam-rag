# WP-Exam-RAG

Local-first retrieval-augmented generation (RAG) study system for the German
**Wirtschaftsprüferexamen** — with mandatory source citations, legal-version awareness
and a strict rights/privacy policy.

> Status: **Phase 0–3 MVP** (source inventory, collectors, ingestion, hybrid retrieval,
> cited answers, minimal web UI). See [`docs/roadmap.md`](docs/roadmap.md).

* [Deutsch](README.de.md) · [简体中文](README.zh-CN.md)

---

## What this is (and is not)

**It is** a system that builds a *verifiable* knowledge base from official German sources
(statutes, EU law, WPK exam papers) plus documents you lawfully import, and answers
questions with paragraph-level citations.

**It is not** a generic chatbot and not a replacement for a commercial WP course. Answers
are AI-generated study support — no legal or tax advice, and no official WPK solutions
(WPK does not publish solutions for the archived papers).

## Core principles

| Principle | Implementation |
|---|---|
| Local-first | Documents, SQLite catalog, vector index and usage logs stay in `data/` |
| No local LLM required | LLM access via API provider adapters (OpenAI-compatible, Anthropic, Gemini) |
| No vendor lock-in | Separate config for LLM, embeddings and reranker |
| Rights-aware | Deny-by-default `external_api_allowed`; unknown rights never auto-uploaded |
| Citation-first | Every answer carries `[S1]…[Sn]` + `§ / Abs. / Satz / page` + source URL |
| Legal versions | Snapshots with `valid_from`/`valid_to`, explicit warnings when history is missing |
| Open code, private data | `data/` is git-ignored; only code, schemas and source *metadata* are public |

## Quickstart

Requirements: Python 3.12+, [uv](https://docs.astral.sh/uv/). Optional: Docker for Qdrant.

```bash
uv sync --extra dev --extra pdf          # create .venv and install
cp .env.example .env                     # configure your LLM API (optional for search)
uv run wpxr init                         # data dirs + SQLite schema
uv run wpxr sources                      # show the verified source registry
uv run wpxr collect laws --laws HGB,BGB,ESTG --dry-run
uv run wpxr collect laws --laws HGB,BGB,EStG
uv run wpxr collect wpk --range 2019-2023 --limit 3
uv run wpxr ingest --all                 # parse -> chunks
uv run wpxr index                        # embeddings (hash baseline by default)
uv run wpxr ask "Wie ist § 253 Abs. 3 HGB anzuwenden?" --exam-date 2012-11-28
uv run wpxr serve                        # http://127.0.0.1:8000
```

No API key yet? `LLM_PROVIDER=offline` gives an extractive, clearly labelled preview
without any network call. For real answers configure e.g.:

```dotenv
# DeepSeek (verified working; note: deepseek-flash is reasoning-only and returns
# empty content within small token budgets -> use deepseek-v4-pro)
LLM_PROVIDER=openai_compatible
LLM_BASE_URL=https://api.deepseek.com/v1
LLM_API_KEY=sk-...
LLM_MODEL=deepseek-v4-pro
LLM_MAX_OUTPUT_TOKENS=8192

# or OpenAI
# LLM_BASE_URL=https://api.openai.com/v1
# LLM_MODEL=gpt-4.1-mini

# Local embeddings (GPU strongly recommended for the 4B model)
EMBEDDING_PROVIDER=local
EMBEDDING_MODEL=Qwen/Qwen3-Embedding-4B
EMBEDDING_DIM=2560
EMBEDDING_DEVICE=cuda
EMBEDDING_DTYPE=bfloat16
EMBEDDING_BATCH_SIZE=8
EMBEDDING_MAX_SEQ_LENGTH=1024
EMBEDDING_QUERY_PROMPT=Instruct: Given a German legal or exam question, retrieve the relevant statutory provisions and exam material. Query:
```

First-time setup for local embeddings (NVIDIA example, CUDA 12.6):

```bash
uv pip install torch --index-url https://download.pytorch.org/whl/cu126
uv pip install "sentence-transformers>=4.1" "transformers>=4.51"
uv run python -m wpxr index --rebuild     # downloads ~8 GB model weights on first run
```

Qwen3-Embedding-4B: 2560 dimensions, ~8 GB VRAM in bf16, ~10-15 chunks/s on an
RTX 3080. Query instructions are applied to queries only; documents are embedded raw.
After changing the embedding model you must run `wpxr index --rebuild`.

> Put the key in `.env` only. `.env.example` must stay value-free (it is tracked).
> `LLM_MODEL=` blank + a key means every ask falls back to offline mode.

## Verified data sources

| Source | What is verified | Rights |
|---|---|---|
| [gesetze-im-internet.de](https://www.gesetze-im-internet.de/) | `gii-toc.xml` (200, XML), `/{slug}/xml.zip` (200, ZIP containing one gii-norm XML), robots.txt empty | `official_work` (UrhG § 5) → redistribution + external API allowed |
| [WPK Examensklausuren](https://www.wpk.de/karriere/examen/klausuren/) | 5 archive ranges (200), PDFs `WPK-Klausuren--YYYY--Termin_N--SUBJECT[_paper].pdf`, robots.txt permits the path | **unknown** → no redistribution, no external API by default |
| [WPK Rechtsvorschriften](https://www.wpk.de/karriere/examen/rechtsvorschriften/) | 8 framework PDFs (curricula, Referenzrahmen, WPO/WiPrPrüfV copies) | unknown |
| [EUR-Lex / CELLAR](https://publications.europa.eu/resource/celex/32014R0537) | `Accept: application/xhtml+xml` + `Accept-Language: deu` → 200 German XHTML | EU reuse policy → allowed with attribution |

Not yet verified / explicitly out of scope for automated collection: BMF, BFH,
recht.bund.de, IDW standards, textbooks, open-access repositories. These use curated
manifests or BYOD import — no invented links, see [`sources/`](sources/).

Details: [`docs/data-sources.md`](docs/data-sources.md).

## Commands

```text
wpxr init                     initialise data dirs + DB
wpxr sources [--validate]     source/licence registry
wpxr collect laws --laws HGB,BGB | --all [--dry-run] [--limit N]
wpxr collect wpk [--range 2019-2023] [--limit N]
wpxr collect wpk-regulations
wpxr collect eurlex [--celex 32014R0537] [--include-unverified]
wpxr collect manifest --manifest sources/manifests/bmf.yaml
wpxr import <file> --type textbook [--external-api --acknowledge]
wpxr ingest --all | --document-id ID [--force]
wpxr index [--rebuild]
wpxr search "..." [--law HGB --module 4 --exam-year 2012 --json]
wpxr ask "..." [--exam-date 2012-11-28] [--lang zh] [--stream] [--json]
wpxr documents / rights / stats
wpxr law-versions hgb / law-compare hgb 2012-01-01 2026-01-01
wpxr verify-sources --network      writes reports/source_inventory.csv
wpxr collect wpk --range 2019-2023 --limit 5 --eval-only   # eval data, NOT the KB
wpxr serve
```

## Architecture (short)

```text
Collectors (policy-gated HTTP)  ->  data/raw/<source>/...
        -> Parsers (gii XML, HTML, PDF)  -> Chunking (parent/child, legal absatz, exam parts)
        -> SQLite (documents, chunks, FTS5 BM25, law_versions, usage_log, fetch_log)
        -> Embeddings (local / API / hash baseline) -> local npz index or Qdrant
        -> Hybrid retrieval (exact citation + BM25 + CJK substring + dense, weighted RRF)
        -> optional reranker -> context builder (rights gate, token budget)
        -> LLM API adapter -> answer + [S1..Sn] citations + warnings
```

Evaluation (retrieval + DeepEval on WPK papers):
[`docs/evaluation.md`](docs/evaluation.md).

Full details and design decisions: [`docs/architecture.md`](docs/architecture.md),
[`docs/decisions/`](docs/decisions/).

## Rights & privacy (summary)

* Code is Apache-2.0. **Data is not covered by that license.**
* Publicly accessible ≠ freely reusable. Unknown rights stay `unknown`.
* WPK exam PDFs and imported textbooks are stored locally but are **not** sent to remote
  LLM/embedding APIs unless you explicitly run
  `wpxr rights --document-id <id> --external-api --acknowledge`.
* Remote embedding providers only ever receive chunks with `external_api_allowed=1`;
  everything else remains BM25-searchable (and is counted in the index report).
* `PRIVATE_MODE=true` blocks every remote LLM call.
* API keys live only in `.env` / environment; logs are redacted; `.env` is git-ignored.

Read [`docs/copyright-policy.md`](docs/copyright-policy.md) and
[`PRIVACY.md`](PRIVACY.md) before publishing an index or sharing a corpus.

## Legal-version honesty

`gesetze-im-internet.de` only publishes the *currently consolidated* text and provides no
`valid_from`. The project therefore:

1. stores `standangabe` ("Zuletzt geändert durch …") and GII `builddate` verbatim,
2. snapshots every harvest and closes older snapshots with an explicitly *inferred*
   `valid_to` (retrieval timestamp, marked as inferred),
3. refuses to claim historical applicability: asking about 2012 with only 2026 snapshots
   produces a visible warning and never presents current law as the 2012 law.

A second, explicit exam date is required for date-filtered retrieval
(`--exam-date`); the exam year alone is not treated as the applicable-law date.

## Development

```bash
uv sync --extra dev --extra pdf
uv run pytest
uv run ruff check src tests
uv run python scripts/dev_seed.py --laws HGB --limit 1   # small end-to-end smoke test
```

```
src/wpxr/
  collectors/   policy-gated fetchers (laws, WPK, EUR-Lex, manifests)
  ingestion/    XML/HTML/PDF parsers, chunking, legal versioning, pipeline
  store/        SQLite catalog + FTS5, local/Qdrant vector stores
  providers/    LLM, embedding, reranker adapters + factories
  rag/          query planning, hybrid retrieval, reranking, context, generation
  legal/        citation parsing/formatting
  api/          FastAPI backend (search, ask, SSE stream, catalog, stats)
frontend/       dependency-free single-page UI
sources/        machine-readable source & licence registry (public, no data)
evaluation/     retrieval/exam benchmarks (no answer leakage)
```

### Windows note

If Windows Application Control blocks newly created `python.exe` or DLLs (error 4551,
developer mode policies, Smart App Control), `uv sync` may fail to create `.venv`, and
compiled wheels such as `lxml`/`PyMuPDF` may fail to import. Observed workarounds:

1. Install the signed python.org build (`winget install Python.Python.3.12`) and create
the venv from it:
   ```powershell
   py -3.12 -m venv .venv
   uv pip install --python .venv\Scripts\python.exe -e ".[dev,pdf]"
   .\.venv\Scripts\python.exe -m wpxr --help
   ```
   The project has no mandatory compiled dependencies; PDF parsing uses pure-Python
   `pypdf`, XML uses the stdlib. `python -m wpxr` works without the console-script
   shim (which may itself be blocked).
2. If even that is blocked, install into the uv-managed interpreter with
   `--break-system-packages` and run from the repository root with
   `PYTHONPATH=src python -m wpxr`.
3. On such machines use `wpxr.cmd` (repo root) instead of `wpxr.exe`.

## License

Code: [Apache-2.0](LICENSE). See [COPYRIGHT.md](COPYRIGHT.md) for the data policy.

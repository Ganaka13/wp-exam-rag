# Roadmap

Status legend: `[x]` done and tested, `[~]` implemented but not validated end-to-end,
`[ ]` not started. Each phase ends with tests and a README/progress update.

## Phase 0 — Source research

- [x] Machine-readable registry (`sources/official_sources.yaml`, `licenses.yaml`)
- [x] License/rights policy with deny-by-default
- [x] Live verification of gesetze-im-internet (TOC + 28 law slugs), WPK exam archive
      (5 ranges), WPK framework docs, EUR-Lex/CELLAR
- [x] `sources/textbooks.yaml` and `open_access.yaml` as explicit *unverified* research lists
- [x] `wpxr verify-sources --network` → `reports/source_inventory.csv`
- [x] BMF Einkommensteuer-Handbuch 2025: 29 paragraph pages
- [x] BMF Umsatzsteuer-Handausgabe 2024 (30 pages) + AO-Handbuch 2026/AEAO (30 pages)
- [x] BFH decisions-online: 10 recent decisions collected via manifest
- [ ] Verify recht.bund.de bulk access (needed for historical law versions)
- [ ] Verify OAPEN/DOAB/EconStor API endpoints and per-item licences
- [ ] Legal review of WPK exam-paper reuse terms

## Phase 1 — WP-Data-Collector

- [x] Policy-gated HTTP client: host allowlist, robots.txt, rate limit, retries,
      conditional GET, SHA-256, checkpoints (`fetch_log`)
- [x] German law collector (XML zip, incremental, slug map)
- [x] WPK exam collector (5 archive ranges, filename metadata)
- [x] WPK framework-document collector
- [x] EUR-Lex collector via CELLAR (CELEX list, German XHTML)
- [x] Manifest collector for sources without a crawlable index
- [x] Dry-run, limit, force, structured JSON reports
- [x] CLI + unit tests (policy, host checks, sanitised URLs)
- [~] Full WPK archive run (~170 PDFs): only 3 documents validated so far
- [ ] Resume/partial download recovery for interrupted large downloads
- [ ] Optional `--since` incremental window (currently ETag-based only)

## Phase 2 — Document ingestion

- [x] gii-norm XML parser (stdlib, no compiled deps): jurabk, enbez, titel,
      Gliederung path, Absätze, list items, Fußnoten, `standangabe`, `builddate`
- [x] HTML/XHTML extraction (EUR-Lex, WPK pages)
- [x] PDF text extraction via `pypdf`; running header/page-number removal;
      hyphenation joining
- [x] Exam segmentation (numeric `1.` headings + `Aufgabe/Frage`, TOC filtering)
- [x] Legal chunking: Absatz-level children + non-indexed norm parents
- [x] Exam chunking: Aufgabe-level + windows, page ranges
- [x] Generic heading-aware chunking
- [x] Law snapshot versioning (`law_versions`, inferred `valid_to` labelled)
- [x] Idempotent ingestion, JSONL export (`data/processed/...`)
- [ ] OCR for scanned PDFs (PaddleOCR) — explicitly not faked
- [ ] Table/figure extraction (currently flattened text)
- [ ] Layout-aware exam parsing for papers with points-overview pages
- [ ] Table of contents / footnote cross-reference graph
- [ ] IDW standard parser (needs a lawfully obtained sample; none in repo)

## Phase 3 — RAG MVP

- [x] SQLite catalog + FTS5 BM25 (German diacritics normalised)
- [x] Local numpy vector store; optional Qdrant adapter `[~]` (not tested against a
      running container here)
- [x] Local instruction-aware embeddings (Qwen3-Embedding-4B, 2560 dims, GPU bf16)
      with query-only instruction prompts
- [x] Exact legal lookup (`law_name`/`section`/`absatz`) fused via weighted RRF
- [x] CJK substring fallback for Chinese queries
- [x] ZH/EN→DE glossary expansion (curated, non-authoritative)
- [x] Optional API/local reranker
- [x] Rights-aware context builder with source numbering and token budget
- [x] LLM adapters: OpenAI-compatible, Anthropic, Gemini, offline
- [x] Cited answers (`[S1..Sn]`), warnings, usage/cost logging
- [x] CLI (`ask`, `search`, `stats`) and FastAPI + SSE + single-page UI
- [x] Tests: 79 passing, no network
- [ ] Qdrant integration test (compose service)
- [ ] True token-level streaming for the offline provider (currently chunked)
- [ ] Query expansion via LLM (opt-in, cost-aware)

## Phase 4 — Exam-specific features

- [x] Exam metadata in chunks (year, session, module, question number, pages)
- [ ] Exam question browser + filters in UI
- [ ] Question↔answer linking with provenance (`official`, `publisher`, `user`, `ai`)
- [ ] Mock exam mode with timing
- [ ] AI-generated practice questions with source grounding
- [ ] Knowledge-point mapping to curriculum
- [ ] Error notebook / spaced repetition
- [ ] Oral exam simulator

## Phase 5 — Web UI

- [x] Minimal single-page chat with language/module/year/date filters, streaming,
      citations and warnings
- [ ] Document/source management views
- [ ] Law version viewer and comparison
- [ ] Study dashboard and progress
- [ ] Auth + TLS guidance for non-localhost deployment

## Phase 6 — Evaluation & open source

- [x] Retrieval benchmark harness (recall@k, MRR) with project-authored questions
- [x] WPK eval-only collection (`--eval-only`, never ingested) + DeepEval harness
      (`evaluation/deepeval_wpk.py`, metrics without golden answers)
- [x] EU-adopted IFRS (CELEX 32023R1803) ingested: 8,638 chunks
- [x] BMF EStH 2025 (29 pages), BFH (10 decisions), Wikibooks BWL (4 pages)
- [x] 9-case DeepEval baseline (Faithfulness 0.97, Contextual 0.27, GEval 0.57)
- [x] Full WPK eval archive: 1,064 cases; 20-case baseline (Contextual 0.21, GEval 0.62)
- [x] Exam benchmark harness (citation hit rate; leakage guard stub)
- [ ] Retrieval quality measurement on a labelled set (needs real corpus)
- [ ] Legal-citation accuracy and historical-version accuracy measurement
- [ ] Hallucination checks (citation-support verification)
- [ ] Docker Compose (Qdrant present; app image `[~]`)
- [ ] GitHub Actions (lint + tests)
- [ ] Multilingual README polish and contribution guide
- [ ] Independent legal/privacy review before publishing a corpus

## Immediate next milestones

1. Run the full WPK archive collection + ingestion and fix layout outliers.
2. Add `recht.bund.de`/BGBl. historical snapshots (or clearly scope v1 to current law).
3. Validate Qdrant + a real embedding model (BGE-M3) on 10k+ chunks.
4. Build the exam-answer provenance model before promising "official solutions".
5. Only then publish the repository publicly (code + registry, never the corpus).

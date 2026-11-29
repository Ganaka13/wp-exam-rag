# Evaluation

Two different things are measured, and they must not be mixed:

1. **Retrieval quality** (`evaluation/retrieval_benchmark.py`) — free, no LLM.
2. **Answer grounding / honesty** (`evaluation/deepeval_wpk.py`) — LLM-judged, costs money.

WPK exam papers are used **only as evaluation input**, never ingested into the
knowledge base. `wpxr collect wpk --eval-only` stores them under `data/eval/`, writes a
manifest and does not create document/chunk rows.

## 1. Retrieval benchmark

```bash
wpxr collect laws --laws HGB,BGB,GmbHG,AO,EStG
wpxr ingest --all && wpxr index
python evaluation/retrieval_benchmark.py --k 5
```

Question file: `evaluation/test_questions.jsonl` — questions + expected
law/section/absatz, **no reference answers** (leakage guard). Metrics: recall@k, MRR.

Last local run (28 laws, 11.9k indexed chunks, `hash` embeddings): **recall@5 = 1.0,
MRR = 1.0** on 5 project-authored questions. This only proves the plumbing works for
exact-citation queries, not semantic quality; re-run with a real embedding model.

## 2. WPK-only evaluation set

```bash
# rights: WPK papers stay out of the DB and out of the public repo
wpxr collect wpk --range 2019-2023 --limit 5 --eval-only
python evaluation/build_wpk_eval.py
```

Outputs `evaluation/datasets/wpk_exam_cases.jsonl` (git-ignored, contains exam text):

```json
{
  "id": "wpk-2026-t1-m1-a1",
  "input": "WPK-Prüfungsaufgabe 2026 Termin 1 Modul 1 – Aufgabe 1: ...",
  "expected_output": null,
  "metadata": {"exam_year": 2026, "module": "1", "source_url": "...", "external_api_allowed": false}
}
```

Why no `expected_output`: WPK does not publish official solutions. Inventing one would
contaminate the benchmark. Use metrics that work without golden answers.

## 3. DeepEval run

```bash
uv pip install "deepeval>=2.0"        # or: uv sync --extra eval
python evaluation/deepeval_wpk.py --limit 2 --allow-exam-content
```

`--allow-exam-content` is mandatory: with a remote judge, the exam task text leaves the
machine. WPK material is unknown-rights, so this is an explicit, per-run opt-in (the
same principle as `wpxr rights … --acknowledge`).

Metrics and what they mean here:

| Metric | Question it answers | Caveat |
|---|---|---|
| AnswerRelevancy | Does the answer address the task? | Doesn't judge legal correctness |
| Faithfulness | Is every claim supported by retrieved excerpts? | 1.0 can still be a bad answer if retrieval is irrelevant |
| ContextualRelevancy | Was the retrieved context on-topic? | Low score = retrieval problem, not answer problem |
| GEval "Citation & legal-version honesty" | Are `[S#]` used correctly, are missing law versions flagged, is it labelled as AI study support? | Rubric-based, judge-model dependent |

Answers are cached in `evaluation/datasets/wpk_answers.jsonl`, so metric experiments do
not re-pay for the RAG call. Delete the file to regenerate answers.

### Latest run (2026-11-28, Qwen3-Embedding-4B + bge-reranker-v2-m3, DeepSeek `deepseek-v4-pro`)

Eval set: **298 cases** from WPK 2019–2023 + 2026 (module 1–4), built with
`evaluation/build_wpk_eval.py`. Two PDFs have no text layer and were skipped (OCR gap).
Exam PDFs are **not** in the knowledge base; the eval script refuses to run if they are.

| Case | Answer Relevancy | Faithfulness | Contextual Relevancy | GEval citation/version honesty |
|---|---|---|---|---|
| `wpk-2023-Termin2-m1-…-a1` (Schuldenkonsolidierung, HGB) | n/a* | 1.000 | 0.375 | 0.500 |
| `wpk-2023-Termin1-m4-…-a5` (Kopfhörer, UStG) | n/a* | 1.000 | 0.261 | 0.600 |

\* AnswerRelevancy asks the judge for a long JSON list of statements; with long answers and
a reasoning judge the response is truncated (`Invalid JSON: EOF ...`). It is reported as
unavailable rather than fabricated. Use a non-reasoning judge or a smaller answer for this
metric.

What changed and why:

- **Dense weight fixed**: dense-only hits (e.g. `HGB § 303`) used to fall out of the
  candidate list because BM25's weight dominated. Dense now gets weight 2.0 vs BM25 1.0
  (`HYBRID_ALPHA` scales it); §303 is in the top-2 after reranking.
- **Local reranker enabled** (`BAAI/bge-reranker-v2-m3`, bf16, ~1.1 GB, fits next to the
  4B embedding model at ~9.2 GB VRAM). First call downloads/loads (~3 min); later calls
  are ~0.2–2 s.
- **Long exam prompts are condensed** for retrieval only (`rag/query.py`): heading,
  opening sentences and frequent content words instead of 4–8k characters of narrative.
- **Citation guard**: citations in the answer that are absent from the retrieved
  excerpts are flagged as unverified (e.g. `HGB § 253` in a §303 consolidation answer).
  Faithfulness does not catch this; the guard makes it visible.
- **Prompt hardening**: paragraphs not present in the excerpts must not be cited as
  `[S#]`; gaps must be named instead of filled with general knowledge.

Remaining diagnosis: Contextual Relevancy is still low. Module 2 (BWL/VWL) has no
textbook corpus at all; IFRS tasks have no IFRS text; and long tasks span several
legal issues, so 8 excerpts cannot cover everything. Next: collect
`32023R1803` (EU-adopted IFRS), BMF Steuerhandbuch, and add a BWL/VWL textbook.

### 9-case baseline (2026-11-29, corpus: 28 laws + IFRS 2023/1803 + BMF EStH + BFH + Wikibooks)

Answer model: `deepseek-v4-pro` (thinking disabled). Judge: `deepseek-flash` (thinking disabled).
Metrics: Faithfulness, ContextualRelevancy, GEval (AnswerRelevancy omitted: its long JSON
output truncates with long answers and would report `n/a`).

| Case | Module | Faithfulness | Contextual Relevancy | GEval |
|---|---|---|---|---|
| IFRS-Konzernabschluss I | 1 | 0.811 | 0.167 | 0.600 |
| Schuldenkonsolidierung HGB | 1 | 1.000 | 0.438 | 0.600 |
| Währungsumrechnung HGB | 1 | 0.913 | 0.286 | 0.700 |
| Statische Investitionsrechnung | 2 | 1.000 | 0.000 | 0.800 |
| Ausgangsfall (Wirtschaftsrecht) | 3 | n/a | 0.160 | 0.700 |
| Hochbau AG (Wirtschaftsrecht) | 3 | 1.000 | 0.103 | 0.600 |
| Kopfhörer „Alex“ (USt) | 4 | 1.000 | 0.471 | 0.300 |
| Personengesellschaften (ESt/GewSt) | 4 | 1.000 | 0.714 | 0.400 |
| Verbindliche Auskunft (AO) | 4 | 1.000 | 0.067 | 0.400 |
| **Mean (n=8/9/9)** | | **0.966** | **0.267** | **0.567** |

Diagnosis:

- **Faithfulness is high** — answers stay consistent with retrieved excerpts.
- **Contextual Relevancy is the bottleneck** (0.27): a 4–8k character exam task spans
  several issues; 8 excerpts cannot cover all of them. Tax tasks (0.07–0.71) vary most.
- **GEval 0.57**: often correct but still cites paragraphs outside the excerpts; the
  citation guard now flags these as warnings instead of hiding them.
- Module 2 remains weak (0.0 context): Wikibooks provides only basic fundamentals,
  not WP-level cost accounting/investment content.

### 20-case baseline (2026-11-29, full WPK archive 2004–2026)

Eval set now has **1,064 unique cases** from 361 eval-only PDFs (23 years, modules 1–4;
5 scanned PDFs skipped). Sample: 20 cases, 5 per module, years 2019–2026.
Answer model `deepseek-v4-pro` (thinking disabled), judge `deepseek-flash` (thinking disabled).
Metrics: ContextualRelevancy + GEval (Faithfulness was 0.966 on the earlier 9-case run).

| Module | Contextual Relevancy | GEval citation/version honesty |
|---|---|---|
| 1 — Prüfungswesen (IFRS/ISA/HGB) | 0.072 | 0.66 |
| 2 — BWL/VWL (OER only) | 0.186 | 0.66 |
| 3 — Wirtschaftsrecht | 0.361 | 0.56 |
| 4 — Steuerrecht (EStH + UStH + AO-Handbuch) | 0.237 | 0.60 |
| **Overall (n=20)** | **0.214** | **0.620** |

Interpretation:

- Module 3 is strongest (statutes + BGB/HGB text align well with the tasks).
- Module 1 stays weak despite IFRS `32023R1803`: 2026 tasks combine IFRS, ISA [DE] 315
  and audit judgment; 8 excerpts cannot cover them, and ISA/IDW standards are not in
  the corpus (copyright).
- Module 4 is better than before the handbooks but still limited: UStH/AO pages are
  huge and a single chunk covers only a slice of a multi-part tax task.
- GEval 0.62: answers are mostly grounded but still cite paragraphs not present in the
  excerpts; the citation guard exposes this in warnings instead of hiding it.

### Query rewriting (optional, 2026-11-29)

Long exam prompts can be rewritten by a cheap model into 2–4 German sub-queries:

```powershell
# experiment only; default stays heuristic
$env:QUERY_REWRITE_PROVIDER="llm"
$env:QUERY_REWRITE_MODEL="deepseek-flash"
python evaluation/query_rewrite_ab.py --limit 10 --judge-model deepseek-flash
```

Implementation: `src/wpxr/rag/rewrite.py` (none | heuristic | llm), cached by
model+prompt version+question under `data/index/query_rewrite_cache.json`, falls back to
the heuristic on any error. Retrieval runs each sub-query and merges with score sums
(`HybridRetriever.retrieve_multi`); the original question is still used for generation.

Example sub-queries produced for a 2023 consolidation task:

```text
- Schuldenkonsolidierung HGB unverzinsliches Darlehen Mutter Tochter Bewertung ...
- Abzinsung unverzinsliche Forderung Verbindlichkeit HGB Marktzins 3,5 % Laufzeit 2 Jahre
- Konzernabschluss Schuldenkonsolidierung Buchungen 31.12.2022 ... Vortragsbuchungen
```

20-case ablation (2026 modules 1–4, judge `deepseek-flash`, judge input 1,500 chars):

| Arm | Query | Fusion | ContextualRelevancy | Latency |
|---|---|---|---|---|
| A | heuristic | merge → one rerank | 0.236 | 2.00 s |
| B | LLM sub-queries | merge → one rerank | **0.324** | 3.31 s |
| C | LLM sub-queries | rerank each → rank fusion | 0.321 | 1.80 s |

Δ(B−A) = **+0.087**; Δ(C−A) = **+0.085**. Per module:

| Module | A heuristic | B LLM+merge | C LLM+per-query |
|---|---|---|---|
| 1 — Prüfungswesen | 0.172 | 0.205 | **0.217** |
| 2 — BWL/VWL | 0.166 | 0.174 | **0.177** |
| 3 — Wirtschaftsrecht | 0.334 | 0.469 | **0.478** |
| 4 — Steuerrecht | 0.273 | **0.446** | 0.414 |

Reading: the gain comes from **rewriting**, not from per-sub-query reranking. C is
marginally worse than B overall (module 4 in particular) and adds complexity, so
`RETRIEVAL_FUSION_MODE=merge_then_rerank` stays the default. This deployment enables
`QUERY_REWRITE_PROVIDER=llm` in `.env`; the code default remains `heuristic` so a fresh
clone never makes extra API calls.

Caveats: (a) 20 cases only, judge input truncated to 1,500 chars; (b) the corpus was
expanded (UStH/AO 30→60 pages each) **during** the run — BM25 saw the new pages, dense
did not until the following index rebuild, so numbers are indicative and should be
re-run on a frozen corpus. One rewrite returned no queries and fell back to heuristic
(by design).

## 4. Test-data rules

- Never ingest eval PDFs (`--eval-only` exists for that reason).
- Never commit `evaluation/datasets/` or `data/eval/` (exam text, rights unknown).
- Keep `expected_output` empty unless you have a lawfully usable official solution.
- Separate "open-book retrieval" (context provided) from "closed-book solving" when
  reporting results; otherwise numbers are not comparable.

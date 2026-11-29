#!/usr/bin/env python
"""A/B: heuristic vs LLM query rewriting for long WPK exam prompts.

Both arms use the same retrieval, embedding and reranker; only the retrieval query
changes. ContextualRelevancy is judged by the configured (cheap) judge model.
No answers are generated, so the comparison isolates retrieval.

Usage:
    python evaluation/query_rewrite_ab.py --limit 10 \
        --judge-model deepseek-flash --rewrite-model deepseek-flash
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "evaluation"))

from deepeval.metrics import ContextualRelevancyMetric  # noqa: E402
from deepeval.test_case import LLMTestCase  # noqa: E402
from deepeval_wpk import judge_model  # noqa: E402

from wpxr.config import get_settings  # noqa: E402
from wpxr.rag.pipeline import RAGPipeline  # noqa: E402
from wpxr.rag.rewrite import HeuristicRewriter, LLMRewriter  # noqa: E402


def load_cases(path: Path) -> list[dict]:
    if not path.exists():
        raise SystemExit(f"no case file: {path}")
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cases", default="evaluation/datasets/wpk_exam_cases.jsonl")
    parser.add_argument("--limit", type=int, default=10)
    parser.add_argument("--only-id", default=None)
    parser.add_argument("--judge-model", default="deepseek-flash")
    parser.add_argument("--rewrite-model", default="deepseek-flash")
    parser.add_argument("--output", default="evaluation/datasets/query_rewrite_ab.json")
    args = parser.parse_args()

    cases = load_cases(Path(args.cases))
    if args.only_id:
        wanted = {part.strip() for part in args.only_id.split(",") if part.strip()}
        cases = [case for case in cases if case["id"] in wanted]
    cases = cases[: args.limit]
    if not cases:
        raise SystemExit("no cases selected")

    settings = get_settings()
    settings = settings.model_copy(update={"query_rewrite_model": args.rewrite_model})
    pipeline = RAGPipeline(settings)
    judge = judge_model(settings, args.judge_model)
    metric = ContextualRelevancyMetric(threshold=0.5, model=judge, async_mode=False, verbose_mode=False)

    heuristic = HeuristicRewriter()
    llm = LLMRewriter(settings, max_subqueries=settings.query_rewrite_max_subqueries)

    rows = []
    for case in cases:
        record = {"id": case["id"], "module": case["metadata"].get("module"), "arms": {}}
        for label, rewriter in (("heuristic", heuristic), ("llm", llm)):
            pipeline.rewriter = rewriter
            started = time.time()
            hits = pipeline.search(case["input"], use_rerank=True)
            contexts = [hit.chunk.text[:3000] for hit in hits]
            latency = time.time() - started
            test_case = LLMTestCase(
                input=case["input"],
                actual_output="(retrieval-only A/B; no answer generated)",
                retrieval_context=contexts,
            )
            try:
                metric.measure(test_case)
                score, reason = metric.score, metric.reason
            except Exception as exc:  # noqa: BLE001
                score, reason = None, f"{type(exc).__name__}: {exc}"
            subqueries = []
            if isinstance(rewriter, LLMRewriter):
                subqueries = rewriter.rewrite(case["input"]).subqueries
            record["arms"][label] = {
                "score": score,
                "reason": reason,
                "latency_s": round(latency, 2),
                "top_labels": [
                    f"{hit.chunk.law_name or ''} § {hit.chunk.section or ''}".strip()
                    for hit in hits[:5]
                ],
                "subqueries": subqueries,
            }
        rows.append(record)
        print(
            f"{case['id']}: heuristic={record['arms']['heuristic']['score']} "
            f"llm={record['arms']['llm']['score']}",
            flush=True,
        )

    def mean(label: str) -> float | None:
        values = [
            row["arms"][label]["score"]
            for row in rows
            if isinstance(row["arms"][label]["score"], (int, float))
        ]
        return round(statistics.mean(values), 4) if values else None

    summary = {
        "cases": len(rows),
        "judge_model": args.judge_model,
        "rewrite_model": args.rewrite_model,
        "heuristic_mean": mean("heuristic"),
        "llm_mean": mean("llm"),
        "delta": (
            round(mean("llm") - mean("heuristic"), 4)
            if mean("llm") is not None and mean("heuristic") is not None
            else None
        ),
    }
    out = Path(args.output)
    if not out.is_absolute():
        out = ROOT / out
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"summary": summary, "results": rows}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

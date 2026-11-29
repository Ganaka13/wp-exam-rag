"""Exam-answer benchmark (calls the configured LLM API; costs money).

Usage:
    python evaluation/exam_benchmark.py --questions evaluation/test_questions.jsonl --limit 5

What it measures
- citation hit rate: does the answer cite the expected law/paragraph?
- context hit rate: was the expected paragraph retrieved at all?
- refusal rate: does the model say the context is insufficient when it is?
- leakage guard: fails if a benchmark question id or its expected answer marker is
  already present in the local corpus (i.e. answers were ingested into retrieval).

It does NOT judge answer quality; that needs human rubric scoring.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from wpxr.config import get_settings  # noqa: E402
from wpxr.rag.pipeline import RAGPipeline  # noqa: E402
from wpxr.store.db import SearchFilters  # noqa: E402


def load_questions(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def leakage_check(db, questions: list[dict]) -> list[str]:
    problems = []
    for question in questions:
        if question.get("answer_marker"):
            row = db.conn.execute(
                "SELECT chunk_id FROM chunks WHERE text LIKE ? LIMIT 1",
                (f"%{question['answer_marker']}%",),
            ).fetchone()
            if row:
                problems.append(f"answer marker for {question.get('id')} found in corpus ({row['chunk_id']})")
    return problems


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--questions", default="evaluation/test_questions.jsonl")
    parser.add_argument("--limit", type=int, default=5)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    settings = get_settings()
    pipeline = RAGPipeline(settings)
    questions = load_questions(Path(args.questions))[: args.limit]

    problems = leakage_check(pipeline.db, questions)
    if problems:
        print("LEAKAGE GUARD FAILED:", *problems, sep="\n  ")
        return 2
    if settings.llm_provider == "offline":
        print("note: LLM_PROVIDER=offline -> answers are extractive, not a quality measure")

    rows = []
    citation_hits = 0
    context_hits = 0
    refusals = 0
    for question in questions:
        answer = pipeline.ask(
            question["question"], filters=SearchFilters(module=question.get("module"))
        )
        cited = any(
            (c.law_name or "").upper() == (question.get("expected_law") or "").upper()
            and (not question.get("expected_section") or c.section == str(question["expected_section"]))
            for c in answer.citations
        )
        context = any(
            (chunk.law_name or "").upper() == (question.get("expected_law") or "").upper()
            and (not question.get("expected_section") or chunk.section == str(question["expected_section"]))
            for chunk in pipeline.last_context.used_chunks
        ) if pipeline.last_context else False
        refusal = any(
            token in (answer.answer or "").lower()
            for token in ("nicht ausreichend", "keine ausreichenden", "not sufficient", "信息不足", "keine quellen")
        )
        citation_hits += int(cited)
        context_hits += int(context)
        refusals += int(refusal)
        rows.append(
            {
                "id": question.get("id"),
                "citation_hit": cited,
                "context_hit": context,
                "refusal": refusal,
                "provider": answer.provider,
                "model": answer.model,
                "tokens": answer.usage.total_tokens,
                "cost_usd": answer.cost_usd,
                "warnings": answer.warnings,
                "citations": [c.label for c in answer.citations],
                "answer": answer.answer,
            }
        )

    n = len(questions) or 1
    summary = {
        "questions": len(questions),
        "citation_hit_rate": round(citation_hits / n, 4),
        "context_hit_rate": round(context_hits / n, 4),
        "refusal_rate": round(refusals / n, 4),
        "total_tokens": sum(row["tokens"] for row in rows),
        "total_cost_usd": round(sum(row["cost_usd"] or 0 for row in rows), 6),
        "note": "Answer quality is not automatically scored; review outputs manually.",
    }
    if args.json:
        print(json.dumps({"summary": summary, "results": rows}, ensure_ascii=False, indent=2))
    else:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        for row in rows:
            print(f"{row['id']}: citation={row['citation_hit']} context={row['context_hit']} refusal={row['refusal']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

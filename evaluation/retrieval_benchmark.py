"""Retrieval benchmark (no LLM, no API cost).

Usage:
    python evaluation/retrieval_benchmark.py --questions evaluation/test_questions.jsonl --k 5

Notes
- The question file contains *questions and expected locators only*; no reference
  answers. This avoids answer leakage into the retrieval corpus.
- Run `wpxr collect`, `wpxr ingest`, `wpxr index` first.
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


def matches(chunk, question: dict) -> bool:
    if question.get("expected_law") and (chunk.law_name or "").upper() != question["expected_law"].upper():
        return False
    if question.get("expected_section") and chunk.section != str(question["expected_section"]):
        return False
    if question.get("expected_absatz") and chunk.absatz not in {None, str(question["expected_absatz"])}:
        return False
    return True


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--questions", default="evaluation/test_questions.jsonl")
    parser.add_argument("--k", type=int, default=5)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    settings = get_settings()
    pipeline = RAGPipeline(settings)
    questions = load_questions(Path(args.questions))
    rows = []
    reciprocal_ranks = []
    hits = 0
    for question in questions:
        results = pipeline.search(
            question["question"],
            # module applies to exam papers; statutes are not module-tagged
            filters=SearchFilters(),
            top_k=args.k,
            use_rerank=False,
        )
        rank = None
        for index, item in enumerate(results, start=1):
            if matches(item.chunk, question):
                rank = index
                break
        reciprocal_ranks.append(1.0 / rank if rank else 0.0)
        hits += 1 if rank else 0
        rows.append(
            {
                "id": question.get("id"),
                "question": question["question"],
                "hit": bool(rank),
                "rank": rank,
                "top": [
                    {
                        "label": item.chunk.law_name,
                        "section": item.chunk.section,
                        "absatz": item.chunk.absatz,
                        "score": round(item.score, 6),
                    }
                    for item in results
                ],
            }
        )

    summary = {
        "questions": len(questions),
        "k": args.k,
        f"recall@{args.k}": round(hits / len(questions), 4) if questions else 0.0,
        "mrr": round(sum(reciprocal_ranks) / len(reciprocal_ranks), 4) if questions else 0.0,
    }
    if args.json:
        print(json.dumps({"summary": summary, "results": rows}, ensure_ascii=False, indent=2))
    else:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        for row in rows:
            mark = "OK " if row["hit"] else "MISS"
            print(f"{mark} {row['id']} rank={row['rank']} {row['question'][:70]}")
    return 0 if hits == len(questions) else 1


if __name__ == "__main__":
    raise SystemExit(main())

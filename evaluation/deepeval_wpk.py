#!/usr/bin/env python
"""Run DeepEval metrics on WPK exam cases (no golden answers).

Pipeline answers are cached in `evaluation/datasets/wpk_answers.jsonl` so metric
experiments do not re-run (and re-pay for) the RAG query.

Metrics used (all work without expected_output):
  * AnswerRelevancy  – is the answer responsive to the exam task?
  * Faithfulness     – is every claim supported by the retrieved excerpts?
  * ContextualRelevancy – did retrieval bring relevant material at all?
  * GEval "Citation & legal-version honesty" – cites only provided sources, flags
    missing law versions, does not invent paragraphs/solutions.

Usage:
    python evaluation/build_wpk_eval.py
    python evaluation/deepeval_wpk.py --limit 2

Requires: pip install "deepeval>=2.0" (optional extra `eval`).
Uses the configured LLM (LLM_PROVIDER=openai_compatible) as judge via its
OpenAI-compatible endpoint. This costs money; use --limit.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

os.environ.setdefault("DEEPEVAL_TELEMETRY_OPT_OUT", "true")
# deepseek-v4-pro is a reasoning model; metric prompts can take >90s.
os.environ.setdefault("DEEPEVAL_PER_ATTEMPT_TIMEOUT_SECONDS_OVERRIDE", "180")

from wpxr.config import get_settings  # noqa: E402
from wpxr.rag.pipeline import RAGPipeline  # noqa: E402


def load_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def judge_model(settings, override: str | None = None):
    """DeepEval judge backed by our OpenAI-compatible adapter.

    Using the adapter (instead of deepeval's GPTModel) lets us pass provider-specific
    body fields such as {"thinking": {"type": "disabled"}}. Without that, DeepSeek
    reasoning models burn the whole token budget on reasoning and return no content.
    """
    import asyncio

    import httpx
    from deepeval.models import DeepEvalBaseLLM

    class OpenAICompatJudge(DeepEvalBaseLLM):
        def __init__(self, cfg):
            self.cfg = cfg
            self.model_name = override or cfg.llm_model or "unknown"
            self.base_url = (cfg.llm_base_url or "").rstrip("/")
            self.api_key = cfg.llm_api_key.get_secret_value() if cfg.llm_api_key else None
            super().__init__(self.model_name)

        def load_model(self):
            return self

        def get_model_name(self):
            return self.model_name

        def _call(self, prompt: str) -> str:
            body = {
                "model": self.model_name,
                "messages": [{"role": "user", "content": prompt}],
                "temperature": 0,
                "max_tokens": 4096,
                **(self.cfg.llm_extra_body or {}),
            }
            headers = {"Content-Type": "application/json"}
            if self.api_key:
                headers["Authorization"] = f"Bearer {self.api_key}"
            resp = httpx.post(
                f"{self.base_url}/chat/completions", headers=headers, json=body, timeout=600
            )
            if resp.status_code >= 400:
                raise RuntimeError(f"judge API HTTP {resp.status_code}: {resp.text[:300]}")
            payload = resp.json()
            return ((payload.get("choices") or [{}])[0].get("message") or {}).get("content") or ""

        def generate(self, prompt: str, schema=None):
            text = self._call(prompt)
            if schema is not None:
                try:
                    return schema.model_validate_json(text)
                except Exception:
                    start = text.find("{")
                    end = text.rfind("}")
                    if start != -1 and end > start:
                        return schema.model_validate_json(text[start : end + 1])
                    raise
            return text

        async def a_generate(self, prompt: str, schema=None):
            return await asyncio.to_thread(self.generate, prompt, schema)

        def get_model_name(self):  # noqa: F811 - DeepEval API
            return self.model_name

    if not settings.llm_api_key or not settings.llm_model:
        raise SystemExit("Configure LLM_API_KEY + LLM_MODEL first (judge model = your LLM).")
    return OpenAICompatJudge(settings)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cases", default="evaluation/datasets/wpk_exam_cases.jsonl")
    parser.add_argument("--answers", default="evaluation/datasets/wpk_answers.jsonl")
    parser.add_argument("--limit", type=int, default=2)
    parser.add_argument("--only-id", default=None, help="Comma-separated case ids to run")
    parser.add_argument(
        "--judge-model", default=None, help="Override judge model (default: LLM_MODEL)"
    )
    parser.add_argument(
        "--metrics",
        default="answer_relevancy,faithfulness,contextual_relevancy,geval",
        help="Comma-separated subset: answer_relevancy,faithfulness,contextual_relevancy,geval",
    )
    parser.add_argument("--output", default="evaluation/datasets/deepeval_wpk_results.json")
    parser.add_argument("--exam-date", default=None, help="Optional legal cut-off date (ISO)")
    parser.add_argument(
        "--allow-exam-in-kb",
        action="store_true",
        help="Allow the knowledge base to contain WPK exam papers (breaks leakage guarantees)",
    )
    parser.add_argument(
        "--allow-exam-content",
        action="store_true",
        help="Required: confirms that WPK exam text may be sent to the remote judge/LLM API",
    )
    args = parser.parse_args()

    try:
        from deepeval.metrics import (
            AnswerRelevancyMetric,
            ContextualRelevancyMetric,
            FaithfulnessMetric,
            GEval,
        )
        from deepeval.test_case import LLMTestCase, LLMTestCaseParams
    except ImportError:
        print('DeepEval is not installed. Install with: uv pip install "deepeval>=2.0"')
        return 1

    cases = load_jsonl(Path(args.cases))
    if args.only_id:
        wanted = {part.strip() for part in args.only_id.split(",") if part.strip()}
        cases = [case for case in cases if case["id"] in wanted]
    cases = cases[: args.limit]
    if not cases:
        print("No cases. Run: python evaluation/build_wpk_eval.py")
        return 1

    settings = get_settings()
    if settings.llm_provider != "offline" and not args.allow_exam_content:
        print(
            "Refusing to run: WPK exam content would be sent to a remote API.\n"
            "WPK papers have unknown rights and external transfer is disabled by default.\n"
            "Re-run with --allow-exam-content only if you have verified this is permitted for you."
        )
        return 2
    print("WARNING: exam text is sent to the configured remote judge/LLM API (explicit opt-in given).")
    pipeline = RAGPipeline(settings)
    exam_docs = pipeline.db.list_documents(source_id="wpk-exams", limit=5)
    if exam_docs and not args.allow_exam_in_kb:
        raise SystemExit(
            "The knowledge base contains WPK exam papers "
            f"({len(exam_docs)} documents). This leaks evaluation material into retrieval.\n"
            "Remove them from the catalog or re-run with --allow-exam-in-kb if you really mean it."
        )
    model = judge_model(settings, args.judge_model)

    answers_path = Path(args.answers)
    cached = {row["id"]: row for row in load_jsonl(answers_path)}

    selected = {part.strip() for part in args.metrics.split(",") if part.strip()}
    metrics = []
    if "answer_relevancy" in selected:
        metrics.append(
            AnswerRelevancyMetric(threshold=0.7, model=model, async_mode=False, verbose_mode=False)
        )
    if "faithfulness" in selected:
        metrics.append(
            FaithfulnessMetric(threshold=0.7, model=model, async_mode=False, verbose_mode=False)
        )
    if "contextual_relevancy" in selected:
        metrics.append(
            ContextualRelevancyMetric(threshold=0.5, model=model, async_mode=False, verbose_mode=False)
        )
    if "geval" in selected:
        metrics.append(GEval(
            name="Citation & legal-version honesty",
            criteria=(
                "Bewerte, ob die Antwort (a) ausschließlich auf die bereitgestellten Auszüge gestützt ist "
                "und [S1], [S2] usw. korrekt zitiert, (b) keine Paragraphen, Urteile oder IDW-Standards "
                "erfindet, (c) den maßgeblichen Rechtsstand klar benennt und fehlende historische Fassungen "
                "ausdrücklich als nicht belegt kennzeichnet, (d) die Antwort als KI-Lernskizze und nicht als "
                "offizielle Musterlösung kennzeichnet."
            ),
            evaluation_params=[
                LLMTestCaseParams.INPUT,
                LLMTestCaseParams.ACTUAL_OUTPUT,
                LLMTestCaseParams.RETRIEVAL_CONTEXT,
            ],
            threshold=0.7,
            model=model,
            async_mode=False,
        ))
    if not metrics:
        raise SystemExit("No metrics selected.")

    results = []
    for case in cases:
        case_id = case["id"]
        row = cached.get(case_id)
        if row is None:
            print(f"[{case_id}] running RAG pipeline ...")
            answer = pipeline.ask(
                case["input"],
                exam_year=case["metadata"].get("exam_year"),
                exam_date=args.exam_date,
            )
            contexts = [c.text for c in (pipeline.last_context.used_chunks if pipeline.last_context else [])]
            row = {
                "id": case_id,
                "input": case["input"],
                "actual_output": answer.answer,
                "retrieval_context": contexts,
                "citations": [c.label for c in answer.citations],
                "warnings": answer.warnings,
                "metadata": case["metadata"],
            }
            answers_path.parent.mkdir(parents=True, exist_ok=True)
            with answers_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        else:
            print(f"[{case_id}] using cached answer")

        test_case = LLMTestCase(
            input=row["input"],
            actual_output=row["actual_output"],
            retrieval_context=row["retrieval_context"],
            additional_metadata=case["metadata"],
        )
        scores = {}
        for metric in metrics:
            try:
                metric.measure(test_case)
                scores[metric.__name__] = {
                    "score": metric.score,
                    "passed": metric.is_successful(),
                    "reason": metric.reason,
                }
            except Exception as exc:  # noqa: BLE001 - judge API errors must not abort the set
                scores[metric.__name__] = {"error": f"{type(exc).__name__}: {exc}"}
        results.append({"id": case_id, "scores": scores})

    summary = {}
    for metric_name in {name for row in results for name in row["scores"]}:
        values = [
            row["scores"][metric_name]["score"]
            for row in results
            if isinstance(row["scores"].get(metric_name, {}).get("score"), (int, float))
        ]
        summary[metric_name] = {
            "mean": round(sum(values) / len(values), 4) if values else None,
            "n": len(values),
        }
    payload = {"summary": summary, "results": results, "judge_model": args.judge_model or settings.llm_model}
    out = Path(args.output)
    if not out.is_absolute():
        out = ROOT / out
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

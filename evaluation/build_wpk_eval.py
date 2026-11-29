#!/usr/bin/env python
"""Build a DeepEval case set from evaluation-only WPK exam PDFs.

These cases are **never** added to the knowledge base. They exist to measure the
pipeline on unseen exam tasks. Because WPK publishes no official solutions, cases
carry no `expected_output`; use metrics that work without golden answers
(AnswerRelevancy, Faithfulness, ContextualRelevancy, rubric-based GEval).

Usage:
    wpxr collect wpk --range 2019-2023 --limit 5 --eval-only
    python evaluation/build_wpk_eval.py
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from wpxr.config import get_settings  # noqa: E402
from wpxr.ingestion.exam_parser import segment_exam  # noqa: E402
from wpxr.ingestion.pdf_parser import extract_pdf  # noqa: E402

MAX_INPUT_CHARS = 8000


def load_manifest(path: Path) -> list[dict]:
    if not path.exists():
        return []
    rows: dict[str, dict] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        item = json.loads(line)
        key = item.get("source_url") or item.get("local_path") or item.get("document_id")
        if key:
            rows[key] = item
    return list(rows.values())


def build_cases(manifest: list[dict], max_input_chars: int = MAX_INPUT_CHARS) -> list[dict]:
    cases: list[dict] = []
    for item in manifest:
        local = Path(item["local_path"])
        if not local.exists():
            print(f"skip missing file: {local}")
            continue
        try:
            text, pages = extract_pdf(local)
        except Exception as exc:  # noqa: BLE001
            print(f"skip unparsable PDF {local.name}: {exc}")
            continue
        parts = segment_exam(pages)
        session_tag = "".join(
            part.capitalize() for part in str(item.get("exam_session") or "?").split()
        )
        doc_tag = (item.get("document_id") or "")[:8]
        base_id = (
            f"wpk-{item.get('exam_year')}-{session_tag}-m{item.get('module')}-{doc_tag}"
            if doc_tag
            else f"wpk-{item.get('exam_year')}-{session_tag}-m{item.get('module')}"
        )
        for index, part in enumerate(parts, start=1):
            body = part.text.strip()
            if len(body) < 200:
                continue
            number = part.number or f"doc{index}"
            heading = part.title.strip() or "Prüfungsaufgabe"
            prompt = (
                f"WPK-Prüfungsaufgabe {item.get('exam_year')} {item.get('exam_session') or ''} "
                f"Modul {item.get('module') or '?'} – Aufgabe {number}: {heading}\n\n{body}"
            ).strip()
            cases.append(
                {
                    "id": f"{base_id}-a{number}",
                    "input": prompt[:max_input_chars],
                    "expected_output": None,
                    "retrieval_context": None,
                    "metadata": {
                        "exam_year": item.get("exam_year"),
                        "exam_session": item.get("exam_session"),
                        "module": item.get("module"),
                        "question_number": part.number,
                        "title": part.title,
                        "page_start": part.page_start,
                        "page_end": part.page_end,
                        "source_url": item.get("source_url"),
                        "local_pdf": str(local),
                        "document_id": item.get("document_id"),
                        "rights_status": item.get("rights_status"),
                        "external_api_allowed": item.get("external_api_allowed"),
                        "truncated": len(prompt) > max_input_chars,
                        "note": "No official solution exists; evaluate grounding and honesty, not exact wording.",
                    },
                }
            )
    return cases


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", default=None)
    parser.add_argument("--out", default="evaluation/datasets/wpk_exam_cases.jsonl")
    parser.add_argument("--max-input-chars", type=int, default=MAX_INPUT_CHARS)
    parser.add_argument("--limit", type=int, default=None)
    args = parser.parse_args()

    settings = get_settings()
    manifest_path = Path(args.manifest) if args.manifest else settings.eval_dir / "wpk-exams" / "manifest.jsonl"
    manifest = load_manifest(manifest_path)
    if not manifest:
        print(f"No eval manifest at {manifest_path}")
        print("Run: wpxr collect wpk --range 2019-2023 --limit 5 --eval-only")
        return 1
    cases = build_cases(manifest, args.max_input_chars)
    deduped: dict[str, dict] = {}
    for case in cases:
        deduped.setdefault(case["id"], case)
    cases = list(deduped.values())
    if args.limit:
        cases = cases[: args.limit]
    out = Path(args.out)
    if not out.is_absolute():
        out = ROOT / out
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8") as fh:
        for case in cases:
            fh.write(json.dumps(case, ensure_ascii=False) + "\n")
    print(f"wrote {len(cases)} cases -> {out}")
    years = sorted({c['metadata']['exam_year'] for c in cases if c['metadata']['exam_year']})
    print(f"years: {years} | modules: {sorted({c['metadata']['module'] for c in cases if c['metadata']['module']})}")
    print("Reminder: exam papers remain unknown-rights; do not publish these files.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

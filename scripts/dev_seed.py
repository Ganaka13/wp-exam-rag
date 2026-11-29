#!/usr/bin/env python
"""End-to-end smoke test: collect two laws, ingest, index, retrieve.

Nothing is committed to Git; everything lands in `data/`. Safe to re-run.

    python scripts/dev_seed.py --laws HGB,BGB --limit 2
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from wpxr.cli import console  # noqa: E402
from wpxr.collectors.base import CollectorContext  # noqa: E402
from wpxr.collectors.german_laws import GermanLawsCollector  # noqa: E402
from wpxr.config import get_settings  # noqa: E402
from wpxr.ingestion.pipeline import IngestError, IngestionPipeline  # noqa: E402
from wpxr.rag.indexer import Indexer  # noqa: E402
from wpxr.rag.pipeline import RAGPipeline  # noqa: E402
from wpxr.store.db import SearchFilters  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--laws", default="HGB")
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--skip-collect", action="store_true")
    parser.add_argument("--question", default="Wie ist § 253 Abs. 3 HGB anzuwenden?")
    args = parser.parse_args()

    settings = get_settings()
    settings.ensure_dirs()
    console.print(f"data dir: {settings.data_dir.resolve()}")

    if not args.skip_collect:
        with CollectorContext(settings) as ctx:
            report = GermanLawsCollector(
                ctx, laws=[s for s in args.laws.split(",") if s.strip()]
            ).collect(limit=args.limit)
        console.print(
            f"collected: downloaded={report.downloaded} unchanged={report.unchanged} "
            f"failed={report.failed} policy_skips={report.skipped_policy}"
        )

    pipeline = IngestionPipeline(settings)
    try:
        results = pipeline.ingest_pending()
    except IngestError as exc:
        console.print(f"[red]ingest failed: {exc}[/red]")
        return 1
    console.print(f"ingested {sum(1 for r in results if r.status == 'ingested')} document(s)")

    indexer = Indexer(settings)
    report = indexer.index()
    console.print(f"embedded {report.embedded} chunks, vectors={report.total_vectors}")

    rag = RAGPipeline(settings)
    hits = rag.search(args.question, filters=SearchFilters(law_name="HGB"), top_k=3)
    console.print(f"\nretrieval check for: {args.question}")
    for rank, hit in enumerate(hits, start=1):
        label = f"{hit.chunk.law_name} § {hit.chunk.section}"
        console.print(f"  {rank}. {label} Abs. {hit.chunk.absatz or '-'} score={hit.score:.4f}")
    if not hits:
        console.print("[yellow]no hits - check ingestion/indexing[/yellow]")
        return 1
    console.print("\nNext: configure .env with an LLM API and run `wpxr ask ...`")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

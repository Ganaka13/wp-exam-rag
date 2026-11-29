"""WP-Exam-RAG command line interface."""

from __future__ import annotations

import json
from pathlib import Path

import typer
from rich.console import Console
from rich.markdown import Markdown
from rich.panel import Panel
from rich.table import Table

from . import __version__
from .config import Settings, get_settings
from .logging import setup_logging
from .models import DocumentType
from .providers.base import ProviderError
from .registry import PolicyError, SourceRegistry
from .store.db import Database, SearchFilters

app = typer.Typer(
    add_completion=False,
    help="WP-Exam-RAG: local-first RAG for the German Wirtschaftspruefer exam.",
    no_args_is_help=True,
)
console = Console()
err_console = Console(stderr=True)


def _settings() -> Settings:
    settings = get_settings()
    setup_logging(secrets=settings.secret_values())
    return settings


def _fail(message: str, code: int = 1) -> None:
    err_console.print(f"[bold red]Fehler:[/bold red] {message}")
    raise typer.Exit(code)


def _filters(
    source: str | None,
    doc_type: str | None,
    module: str | None,
    law: str | None,
    exam_year: int | None,
    language: str | None,
) -> SearchFilters:
    return SearchFilters(
        source_id=source,
        document_type=doc_type,
        module=module,
        law_name=law,
        exam_year=exam_year,
        language=language,
    )


@app.command()
def version() -> None:
    """Print version and configured providers (no secrets)."""
    settings = _settings()
    console.print(f"WP-Exam-RAG {__version__}")
    console.print_json(json.dumps(settings.public_dict(), ensure_ascii=False))


@app.command()
def init() -> None:
    """Create data directories and the metadata database."""
    settings = _settings()
    settings.ensure_dirs()
    db = Database(settings.db_path)
    db.init_schema()
    db.close()
    console.print(f"[green]Initialised[/green] data dir: {settings.data_dir.resolve()}")
    console.print(f"Database: {settings.db_path}")
    console.print("\nNext steps:")
    console.print("  1. wpxr collect laws --laws HGB,BGB")
    console.print("  2. wpxr ingest --all")
    console.print("  3. wpxr index")
    console.print("  4. cp .env.example .env  (configure LLM provider)  then  wpxr ask \"...\"")


@app.command("sources")
def sources(json_out: bool = typer.Option(False, "--json"), validate: bool = typer.Option(False, "--validate")) -> None:
    """List the machine-readable source registry."""
    settings = _settings()
    registry = SourceRegistry(settings.sources_dir, settings)
    rows = registry.summary()
    if json_out:
        console.print_json(json.dumps(rows, ensure_ascii=False))
        return
    table = Table(title="Sources", show_lines=False)
    for column in ("id", "status", "license", "rights_status", "external_api", "laws", "verified_at"):
        table.add_column(column)
    for row in rows:
        table.add_row(
            row["id"],
            row["status"],
            row["license"],
            str(row["rights_status"]),
            "yes" if row["external_api_allowed"] else "no",
            str(row["laws"]),
            str(row["verified_at"] or "—"),
        )
    console.print(table)
    problems = 0
    if validate:
        for row in rows:
            if row["status"] == "verified" and row["verified_at"] is None:
                err_console.print(f"[yellow]verified source without verified_at: {row['id']}[/yellow]")
                problems += 1
            if row["status"] == "verified" and not row["endpoints"]:
                err_console.print(f"[yellow]verified source without endpoints: {row['id']}[/yellow]")
                problems += 1
            if row["rights_status"] == "unknown" and row["redistribution_allowed"]:
                err_console.print(f"[red]unknown rights but redistribution allowed: {row['id']}[/red]")
                problems += 1
        console.print(f"\nValidation: {problems} problem(s)")
        if problems:
            raise typer.Exit(1)


@app.command("collect")
def collect(
    target: str = typer.Argument(..., help="laws | wpk | wpk-regulations | eurlex | manifest"),
    laws: str | None = typer.Option(None, "--laws", help="Comma-separated law abbreviations, e.g. HGB,BGB"),
    all_laws: bool = typer.Option(False, "--all", help="Collect every law listed in gii-toc.xml"),
    ranges: str | None = typer.Option(None, "--range", help="Comma-separated WPK archive ranges"),
    celex: str | None = typer.Option(None, "--celex", help="Comma-separated CELEX ids"),
    include_unverified: bool = typer.Option(False, "--include-unverified"),
    manifest: Path | None = typer.Option(None, "--manifest", help="YAML manifest for curated sources"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Discover only, download nothing"),
    eval_only: bool = typer.Option(
        False,
        "--eval-only",
        help="Store under data/eval/ for evaluation only; never ingest into the knowledge base",
    ),
    limit: int | None = typer.Option(None, "--limit"),
    force: bool = typer.Option(False, "--force", help="Ignore conditional GET cache"),
) -> None:
    """Download verified official sources (respects robots.txt and rights policy)."""
    settings = _settings()
    from .collectors.base import CollectorContext
    from .collectors.eurlex import EurLexCollector
    from .collectors.german_laws import GermanLawsCollector
    from .collectors.manifest import ManifestCollector
    from .collectors.wpk import WpkExamCollector, WpkRegulationsCollector

    with CollectorContext(settings) as ctx:
        if target == "laws":
            collector = GermanLawsCollector(
                ctx,
                laws=[s for s in (laws or "").split(",") if s.strip()],
                include_all=all_laws,
            )
        elif target == "wpk":
            collector = WpkExamCollector(ctx, ranges=[s for s in (ranges or "").split(",") if s.strip()])
        elif target == "wpk-regulations":
            collector = WpkRegulationsCollector(ctx)
        elif target == "eurlex":
            collector = EurLexCollector(
                ctx,
                celex_ids=[s for s in (celex or "").split(",") if s.strip()],
                include_unverified=include_unverified,
            )
        elif target == "manifest":
            if not manifest:
                _fail("--manifest is required for target=manifest")
            collector = ManifestCollector(ctx, manifest)
        else:
            _fail(f"unknown target '{target}'")

        try:
            report = collector.collect(dry_run=dry_run, limit=limit, force=force, eval_only=eval_only)
        except (PolicyError, ValueError, OSError) as exc:
            _fail(str(exc))

    table = Table(title=f"Collection report: {report.source_id}")
    for column in ("metric", "value"):
        table.add_column(column)
    for key in ("discovered", "downloaded", "unchanged", "skipped_policy", "failed", "bytes_total"):
        table.add_row(key, str(getattr(report, key)))
    console.print(table)
    if report.errors or any(i.get("status") == "failed" for i in report.items):
        for item in report.items:
            if item.get("status") == "failed":
                err_console.print(f"[red]{item['url']}[/red]: {item.get('error')}")
    console.print(f"Report: {settings.reports_dir}")


@app.command("ingest")
def ingest(
    document_id: str | None = typer.Option(None, "--document-id"),
    all_docs: bool = typer.Option(False, "--all"),
    limit: int | None = typer.Option(None, "--limit"),
    force: bool = typer.Option(False, "--force"),
) -> None:
    """Parse downloaded documents into chunks (PDF/XML/HTML)."""
    settings = _settings()
    from .ingestion.pdf_parser import PdfUnavailableError
    from .ingestion.pipeline import IngestError, IngestionPipeline

    pipeline = IngestionPipeline(settings)
    results = []
    try:
        if document_id:
            results.append(pipeline.ingest_document(document_id, force=force))
        elif all_docs or limit:
            results = pipeline.ingest_pending(limit=limit, force=force)
        else:
            _fail("specify --all, --limit N or --document-id ID")
    except (IngestError, PdfUnavailableError, PolicyError) as exc:
        _fail(str(exc))

    errors = [r for r in results if r.status == "error"]
    for result in results:
        if result.status == "error":
            err_console.print(f"[red]{result.document_id}[/red]: {result.error}")
        else:
            console.print(f"{result.document_id}: {result.status} ({result.chunks} chunks)")
    if errors:
        raise typer.Exit(1)


@app.command("index")
def index(
    rebuild: bool = typer.Option(False, "--rebuild", help="Drop all vectors and re-embed"),
    limit: int | None = typer.Option(None, "--limit"),
) -> None:
    """Compute embeddings and store them in the vector index."""
    settings = _settings()
    from .rag.indexer import Indexer

    try:
        indexer = Indexer(settings)
        report = indexer.index(rebuild=rebuild, limit=limit)
    except (ProviderError, RuntimeError, ValueError) as exc:
        _fail(str(exc))
    console.print(
        f"Embedded [bold]{report.embedded}[/bold] chunks "
        f"({report.provider}:{report.model}); vectors in index: {report.total_vectors}"
    )
    if report.skipped_rights:
        console.print(f"[yellow]{report.skipped_rights} chunks skipped for rights reasons[/yellow]")
    for warning in report.warnings:
        console.print(f"[yellow]{warning}[/yellow]")


@app.command("search")
def search(
    question: str = typer.Argument(...),
    source: str | None = typer.Option(None, "--source"),
    doc_type: str | None = typer.Option(None, "--doc-type"),
    module: str | None = typer.Option(None, "--module", help="Only exam papers carry a module (1-4)"),
    law: str | None = typer.Option(None, "--law"),
    exam_year: int | None = typer.Option(None, "--exam-year"),
    exam_date: str | None = typer.Option(None, "--exam-date"),
    language: str | None = typer.Option(None, "--lang"),
    no_rerank: bool = typer.Option(False, "--no-rerank"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Retrieve chunks only (no LLM call, no cost)."""
    settings = _settings()
    from .rag.pipeline import RAGPipeline

    pipeline = RAGPipeline(settings)
    chunks = pipeline.search(
        question,
        filters=_filters(source, doc_type, module, law, exam_year, language),
        use_rerank=not no_rerank,
        exam_year=exam_year,
        exam_date=exam_date,
    )
    if json_out:
        console.print_json(
            json.dumps(
                [
                    {
                        "chunk_id": c.chunk.chunk_id,
                        "label": c.chunk.law_name or c.chunk.title,
                        "score": c.score,
                        "scores": c.scores,
                        "text": c.chunk.text[:600],
                    }
                    for c in chunks
                ],
                ensure_ascii=False,
            )
        )
        return
    if not chunks:
        console.print("[yellow]No results. Did you run `wpxr index`?[/yellow]")
        return
    for rank, item in enumerate(chunks, start=1):
        header = f"{rank}. {item.chunk.law_name or ''} {('§ ' + item.chunk.section) if item.chunk.section else ''} ".strip()
        if item.chunk.exam_year:
            header += f"[Klausur {item.chunk.exam_year} {item.chunk.exam_session or ''}]"
        console.print(Panel(item.chunk.text[:700], title=header or item.chunk.title or "Treffer", subtitle=f"score={item.score:.4f}"))


@app.command("ask")
def ask(
    question: str = typer.Argument(...),
    source: str | None = typer.Option(None, "--source"),
    doc_type: str | None = typer.Option(None, "--doc-type"),
    module: str | None = typer.Option(None, "--module"),
    law: str | None = typer.Option(None, "--law"),
    exam_year: int | None = typer.Option(None, "--exam-year"),
    exam_date: str | None = typer.Option(None, "--exam-date"),
    language: str | None = typer.Option(None, "--lang"),
    no_rerank: bool = typer.Option(False, "--no-rerank"),
    stream: bool = typer.Option(False, "--stream"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Ask a question and get a cited answer from the configured LLM API."""
    settings = _settings()
    from .rag.pipeline import RAGPipeline

    pipeline = RAGPipeline(settings)
    filters = _filters(source, doc_type, module, law, exam_year, language)
    if stream:
        for event in pipeline.ask_stream(
            question,
            filters=filters,
            exam_year=exam_year,
            exam_date=exam_date,
            language=language,
            use_rerank=not no_rerank,
        ):
            if event["type"] == "token":
                console.print(event["text"], end="", markup=False, highlight=False)
            elif event["type"] == "error":
                _fail(event["error"])
            elif event["type"] == "done":
                console.print()
                answer = event["answer"]
                for warning in answer["warnings"]:
                    console.print(f"[yellow]! {warning}[/yellow]")
        return

    answer = pipeline.ask(
        question,
        filters=filters,
        exam_year=exam_year,
        exam_date=exam_date,
        language=language,
        use_rerank=not no_rerank,
    )
    if json_out:
        console.print_json(answer.model_dump_json())
        return
    console.print(Markdown(answer.answer))
    if answer.citations:
        table = Table(title="Quellen")
        table.add_column("#")
        table.add_column("Fundstelle")
        table.add_column("URL")
        for index, citation in enumerate(answer.citations, start=1):
            table.add_row(f"S{index}", citation.label, citation.source_url or "")
        console.print(table)
    for warning in answer.warnings:
        console.print(f"[yellow]! {warning}[/yellow]")
    console.print(
        f"\n[dim]provider={answer.provider} model={answer.model} "
        f"tokens={answer.usage.total_tokens} cost_usd={answer.cost_usd} "
        f"external_api={answer.external_api_used}[/dim]"
    )


@app.command("documents")
def documents(
    source: str | None = typer.Option(None, "--source"),
    doc_type: str | None = typer.Option(None, "--type"),
    law_slug: str | None = typer.Option(None, "--law-slug"),
    limit: int = typer.Option(100, "--limit"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """List documents in the local catalog."""
    settings = _settings()
    db = Database(settings.db_path)
    db.init_schema()
    docs = db.list_documents(source_id=source, document_type=doc_type, law_slug=law_slug, limit=limit)
    if json_out:
        console.print_json(json.dumps(docs, ensure_ascii=False))
        return
    table = Table(title=f"Documents ({len(docs)})")
    for column in ("id", "type", "source", "title", "chunks", "external_api"):
        table.add_column(column, overflow="fold")
    for doc in docs:
        table.add_row(
            doc["document_id"][:8],
            doc["document_type"],
            doc["source_id"],
            (doc["title"] or "")[:70],
            str(doc.get("chunk_count") or 0),
            "yes" if doc["external_api_allowed"] else "no",
        )
    console.print(table)


@app.command("import")
def import_document(
    path: Path = typer.Argument(..., exists=True),
    document_type: str = typer.Option("textbook", "--type"),
    title: str | None = typer.Option(None, "--title"),
    language: str = typer.Option("de", "--lang"),
    external_api: bool = typer.Option(False, "--external-api", help="Allow remote API transfer"),
    acknowledge: bool = typer.Option(False, "--acknowledge", help="Confirm you hold the rights"),
) -> None:
    """Import a document you acquired legally (BYOD, no download)."""
    settings = _settings()
    from .importer import ImportError_, import_file

    try:
        doc = import_file(
            path,
            document_type=DocumentType(document_type),
            title=title,
            language=language,
            settings=settings,
            external_api_allow=external_api,
            acknowledge=acknowledge,
        )
    except (ImportError_, ValueError) as exc:
        _fail(str(exc))
    console.print(f"Imported [bold]{doc.document_id}[/bold]: {doc.title}")
    console.print(f"License: {doc.license} | external API: {'yes' if doc.external_api_allowed else 'no'}")
    console.print("Next: wpxr ingest --document-id " + doc.document_id)


@app.command("rights")
def rights(
    document_id: str | None = typer.Option(None, "--document-id"),
    external_api: bool = typer.Option(False, "--external-api", help="Allow remote API transfer"),
    acknowledge: bool = typer.Option(False, "--acknowledge"),
    note: str | None = typer.Option(None, "--note"),
    list_docs: bool = typer.Option(False, "--list"),
) -> None:
    """Inspect or change per-document external API permission."""
    settings = _settings()
    db = Database(settings.db_path)
    db.init_schema()
    if list_docs or not document_id:
        docs = db.list_documents(limit=500)
        table = Table(title="Document permissions")
        for column in ("id", "source", "license", "rights", "external_api", "title"):
            table.add_column(column, overflow="fold")
        for doc in docs:
            table.add_row(
                doc["document_id"][:8],
                doc["source_id"],
                doc["license"],
                str(doc["rights_status"]),
                "yes" if doc["external_api_allowed"] else "no",
                (doc["title"] or "")[:50],
            )
        console.print(table)
        console.print("\nChange: wpxr rights --document-id <id> --external-api --acknowledge")
        return
    from .importer import ImportError_, set_permission

    try:
        doc = set_permission(
            document_id,
            external_api,
            acknowledge=acknowledge,
            note=note,
            settings=settings,
            db=db,
        )
    except ImportError_ as exc:
        _fail(str(exc))
    console.print(
        f"{doc['document_id']}: external_api_allowed={doc['external_api_allowed']} "
        f"(license={doc['license']}, rights={doc['rights_status']})"
    )


@app.command("law-versions")
def law_versions(law_slug: str = typer.Argument(...), json_out: bool = typer.Option(False, "--json")) -> None:
    """Show archived snapshots of one law (from local harvests only)."""
    settings = _settings()
    db = Database(settings.db_path)
    db.init_schema()
    rows = db.law_versions(law_slug)
    if json_out:
        console.print_json(json.dumps(rows, ensure_ascii=False))
        return
    if not rows:
        console.print(f"[yellow]No archived versions for '{law_slug}'.[/yellow]")
        return
    table = Table(title=f"Law versions: {law_slug}")
    for column in ("version", "valid_from", "valid_to", "retrieved_at", "evidence"):
        table.add_column(column, overflow="fold")
    for row in rows:
        table.add_row(
            str(row["version"] or "—"),
            str(row["valid_from"] or "unknown"),
            str(row["valid_to"] or "current"),
            str(row["retrieved_at"] or ""),
            (row["evidence"] or "")[:80],
        )
    console.print(table)


@app.command("law-compare")
def law_compare(law_slug: str, date_a: str, date_b: str) -> None:
    """Compare which snapshot was archived for two dates (metadata only)."""
    settings = _settings()
    from .ingestion.versioning import compare_versions

    db = Database(settings.db_path)
    db.init_schema()
    result = compare_versions(db, law_slug, date_a, date_b)
    console.print_json(json.dumps(result, ensure_ascii=False, default=str))


@app.command("stats")
def stats(json_out: bool = typer.Option(False, "--json")) -> None:
    """Corpus and API usage statistics."""
    settings = _settings()
    db = Database(settings.db_path)
    db.init_schema()
    data = db.stats()
    if json_out:
        console.print_json(json.dumps(data, ensure_ascii=False))
        return
    console.print_json(json.dumps(data, ensure_ascii=False))


@app.command("serve")
def serve(
    host: str | None = typer.Option(None, "--host"),
    port: int | None = typer.Option(None, "--port"),
    reload: bool = typer.Option(False, "--reload"),
) -> None:
    """Run the local FastAPI server + minimal web UI."""
    import uvicorn

    settings = _settings()
    uvicorn.run(
        "wpxr.api.app:create_app",
        factory=True,
        host=host or settings.host,
        port=port or settings.port,
        reload=reload,
    )


@app.command("verify-sources")
def verify_sources(
    network: bool = typer.Option(False, "--network", help="Perform live HTTP checks"),
    timeout: float = typer.Option(20.0, "--timeout"),
) -> None:
    """Write reports/source_inventory.csv from the registry (optionally live-checked)."""
    settings = _settings()
    from .scripts_verify import verify_registry

    try:
        rows = verify_registry(settings, network=network, timeout=timeout)
    except Exception as exc:  # noqa: BLE001
        _fail(str(exc))
    out = settings.reports_dir / "source_inventory.csv"
    import csv

    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(rows[0]) if rows else ["source_id"])
        writer.writeheader()
        writer.writerows(rows)
    console.print(f"Wrote {out} ({len(rows)} source/endpoint rows)")


if __name__ == "__main__":  # pragma: no cover
    app()

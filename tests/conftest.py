"""Shared pytest fixtures. No test performs network I/O."""

from __future__ import annotations

import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from wpxr.config import Settings  # noqa: E402
from wpxr.ingestion.chunking import chunk_law  # noqa: E402
from wpxr.ingestion.xml_parser import parse_gii_law  # noqa: E402
from wpxr.models import DocumentRecord, DocumentType, RightsStatus  # noqa: E402
from wpxr.registry import SourceRegistry  # noqa: E402
from wpxr.store.db import Database  # noqa: E402

FIXTURES = Path(__file__).parent / "fixtures"
SOURCES = ROOT / "sources"


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        _env_file=None,
        data_dir=tmp_path / "data",
        sources_dir=SOURCES,
        llm_provider="offline",
        embedding_provider="hash",
        embedding_dim=64,
        embedding_batch_size=4,
        rerank_provider="none",
        vector_backend="local",
        retrieval_top_k=10,
        rerank_top_k=5,
        fetch_rate_limit_rps=1000,
    )


@pytest.fixture
def db(settings: Settings) -> Iterator[Database]:
    database = Database(settings.db_path)
    database.init_schema()
    yield database
    database.close()


@pytest.fixture
def registry(settings: Settings) -> SourceRegistry:
    return SourceRegistry(settings.sources_dir, settings)


@pytest.fixture
def law_xml() -> bytes:
    return (FIXTURES / "hgb_253.xml").read_bytes()


@pytest.fixture
def parsed_law(law_xml: bytes):
    return parse_gii_law(law_xml, source_file="BJNR000000001.xml")


@pytest.fixture
def law_document(parsed_law) -> DocumentRecord:
    return DocumentRecord(
        document_id="doc-hgb-test",
        title="Handelsgesetzbuch",
        document_type=DocumentType.LAW,
        source_id="gesetze-im-internet",
        source_url="https://www.gesetze-im-internet.de/hgb/xml.zip",
        source_authority="Bundesministerium der Justiz",
        language="de",
        retrieved_at="2026-11-28T00:00:00+00:00",
        sha256="a" * 64,
        local_path=str(FIXTURES / "hgb_253.xml"),
        media_type="application/zip",
        license="official-work-de",
        rights_status=RightsStatus.OFFICIAL_WORK,
        redistribution_allowed=True,
        external_api_allowed=True,
        law_name="HGB",
        law_slug="hgb",
        version=parsed_law.version,
    )


@pytest.fixture
def exam_document() -> DocumentRecord:
    return DocumentRecord(
        document_id="doc-exam-test",
        title="WPK Examensklausur 2026 - Termin 1 - BWL/VWL - Aufgabe 1",
        document_type=DocumentType.EXAM_QUESTION,
        source_id="wpk-exams",
        source_url="https://www.wpk.de/fileadmin/documents/Karriere/Examen/WPK-Klausuren--2026--Termin_1--BWL-VWL_1.pdf",
        source_authority="Wirtschaftsprueferkammer",
        language="de",
        retrieved_at="2026-11-28T00:00:00+00:00",
        sha256="b" * 64,
        license="wpk-exam-paper",
        rights_status=RightsStatus.UNKNOWN,
        redistribution_allowed=False,
        external_api_allowed=False,
        exam_year=2026,
        exam_session="Termin 1",
        module="2",
    )


@pytest.fixture
def seeded_corpus(db: Database, law_document, parsed_law):
    db.upsert_document(law_document)
    chunks = chunk_law(law_document, parsed_law, max_chars=250)
    db.replace_chunks(law_document.document_id, chunks)
    return law_document, chunks


class RecordingEmbedding:
    """Remote-looking embedding provider used to test the rights gate."""

    name = "recording"
    is_remote = True
    model = "recording-model"

    def __init__(self, dim: int = 8):
        self.dim = dim
        self.seen: list[str] = []

    def embed(self, texts: list[str]) -> list[list[float]]:
        self.seen.extend(texts)
        return [[1.0] + [0.0] * (self.dim - 1) for _ in texts]

    def embed_one(self, text: str) -> list[float]:
        return self.embed([text])[0]

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return self.embed(texts)

    def embed_query(self, text: str) -> list[float]:
        return self.embed_one(text)


class FakeRemoteLLM:
    name = "fake-remote"
    is_remote = True
    model = "fake-model"

    def __init__(self, text: str = "Antwort mit [S1]."):
        self.text = text
        self.calls: list[list] = []
        from wpxr.models import TokenUsage

        self.last_usage = TokenUsage(prompt_tokens=10, completion_tokens=5, total_tokens=15)
        self.last_model = self.model

    def complete(self, messages, **options):
        from wpxr.models import TokenUsage
        from wpxr.providers.base import LLMResult

        self.calls.append(messages)
        return LLMResult(
            text=self.text,
            provider=self.name,
            model=self.model,
            usage=TokenUsage(prompt_tokens=10, completion_tokens=5, total_tokens=15),
            cost_usd=0.0,
        )

    def stream(self, messages, **options):
        self.calls.append(messages)
        yield self.text


class FakeLocalLLM(FakeRemoteLLM):
    name = "fake-local"
    is_remote = False

"""End-to-end pipeline behaviour with fake/offline providers (no network)."""

import pytest
from conftest import FakeLocalLLM, FakeRemoteLLM

from wpxr.providers.base import ProviderError
from wpxr.rag.pipeline import RAGPipeline
from wpxr.store.db import SearchFilters


def _pipeline(settings, db, registry, llm=None) -> RAGPipeline:
    from wpxr.providers.embedding.hash_embedding import HashEmbedding
    from wpxr.providers.reranker.rerankers import NoopReranker
    from wpxr.store.vector_store import LocalVectorStore

    settings.ensure_dirs()
    return RAGPipeline(
        settings=settings,
        db=db,
        registry=registry,
        llm=llm or FakeLocalLLM(),
        embedding=HashEmbedding(dim=settings.embedding_dim),
        reranker=NoopReranker(),
        vector_store=LocalVectorStore(settings.vectors_path),
    )


def test_offline_pipeline_returns_citations(settings, db, registry, seeded_corpus):
    pipeline = _pipeline(settings, db, registry)
    answer = pipeline.ask("Wie sind Rückstellungen nach § 253 Abs. 2 HGB zu bewerten?")
    assert answer.answer.startswith("Antwort mit [S1]")
    assert answer.citations
    assert any(c.law_name == "HGB" and c.section == "253" for c in answer.citations)
    assert answer.external_api_used is False
    assert "[S1]" in answer.sources_markdown
    usage = db.usage_stats()
    assert usage["calls"] == 1


def test_exam_year_without_date_warns(settings, db, registry, seeded_corpus):
    pipeline = _pipeline(settings, db, registry)
    answer = pipeline.ask("§ 253 HGB", exam_year=2012)
    assert answer.legal_date is None
    assert any("Prüfungsjahr 2012" in warning for warning in answer.warnings)


def test_private_mode_blocks_remote_llm(settings, db, registry, seeded_corpus):
    settings.private_mode = True
    pipeline = _pipeline(settings, db, registry, llm=FakeRemoteLLM())
    with pytest.raises(ProviderError, match="PRIVATE_MODE"):
        pipeline.ask("§ 253 HGB")


def test_remote_llm_never_receives_denied_documents(settings, db, registry, seeded_corpus, exam_document):
    from wpxr.ingestion.chunking import chunk_exam
    from wpxr.ingestion.exam_parser import ExamPart

    db.upsert_document(exam_document)
    db.replace_chunks(
        exam_document.document_id,
        chunk_exam(
            exam_document,
            [ExamPart(number="1", kind="aufgabe", title="Kostenrechnung", text="Kostenrechnung " * 30)],
        ),
    )
    llm = FakeRemoteLLM()
    pipeline = _pipeline(settings, db, registry, llm=llm)
    answer = pipeline.ask("Kostenrechnung Aufgabe 1")
    sent = "\n".join(message.content for message in llm.calls[0])
    assert "Kostenrechnung" in sent  # the query itself is fine
    # ... but no exam chunk text (denied) may appear in the prompt
    assert "Kostenrechnung " * 5 not in sent
    assert any("Rechtefreigabe" in warning for warning in answer.warnings)
    assert answer.external_api_used is True


def test_streaming_events(settings, db, registry, seeded_corpus):
    pipeline = _pipeline(settings, db, registry)
    events = list(pipeline.ask_stream("§ 253 Abs. 3 HGB"))
    assert events[0]["type"] == "sources"
    assert any(event["type"] == "token" for event in events)
    assert events[-1]["type"] == "done"
    assert events[-1]["answer"]["citations"]


def test_streaming_provider_error_is_reported(settings, db, registry, seeded_corpus):
    class FailingLLM(FakeRemoteLLM):
        def stream(self, messages, **options):
            raise ProviderError("quota exceeded")
            yield  # pragma: no cover

    pipeline = _pipeline(settings, db, registry, llm=FailingLLM())
    events = list(pipeline.ask_stream("§ 253 HGB"))
    assert events[-1] == {"type": "error", "error": "quota exceeded"}


def test_search_only_makes_no_llm_call(settings, db, registry, seeded_corpus):
    llm = FakeRemoteLLM()
    pipeline = _pipeline(settings, db, registry, llm=llm)
    results = pipeline.search("Rückstellungen", filters=SearchFilters(law_name="HGB"))
    assert results
    assert llm.calls == []


def test_exam_question_warning(settings, db, registry, exam_document):
    from wpxr.ingestion.chunking import chunk_exam
    from wpxr.ingestion.exam_parser import ExamPart

    db.upsert_document(exam_document)
    db.replace_chunks(
        exam_document.document_id,
        chunk_exam(exam_document, [ExamPart(number="1", kind="aufgabe", title="Aufgabe", text="Text " * 50)]),
    )
    pipeline = _pipeline(settings, db, registry)
    answer = pipeline.ask("Aufgabe 1", filters=SearchFilters(source_id="wpk-exams"))
    assert any("Musterlösung" in warning for warning in answer.warnings)
    assert all(citation.document_id == exam_document.document_id for citation in answer.citations)
    assert answer.citations[0].label.startswith("Aufgabe 1")


def test_unsupported_citations_are_flagged(settings, db, registry, seeded_corpus):
    from conftest import FakeLocalLLM

    llm = FakeLocalLLM(text="Das ergibt sich aus § 999 HGB und § 253 Abs. 3 HGB [S1].")
    pipeline = _pipeline(settings, db, registry, llm=llm)
    answer = pipeline.ask("Wie ist § 253 Abs. 3 HGB anzuwenden?")
    assert any("NICHT enthalten" in warning for warning in answer.warnings)
    assert any("HGB § 999" in warning for warning in answer.warnings)
    assert not any("HGB § 253" in warning for warning in answer.warnings)

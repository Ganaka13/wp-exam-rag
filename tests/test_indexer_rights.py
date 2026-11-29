"""Embedding indexer must not upload denied chunks to a remote provider."""

from conftest import RecordingEmbedding

from wpxr.ingestion.chunking import chunk_exam
from wpxr.ingestion.exam_parser import ExamPart
from wpxr.rag.indexer import Indexer
from wpxr.store.vector_store import LocalVectorStore


def test_remote_embedding_only_sees_allowed_chunks(settings, db, seeded_corpus, exam_document):
    db.upsert_document(exam_document)
    exam_chunks = chunk_exam(
        exam_document,
        [ExamPart(number="1", kind="aufgabe", title="Geheim", text="VERTRAULICHER-PRUEFUNGSTEXT " * 20)],
    )
    db.replace_chunks(exam_document.document_id, exam_chunks)

    embedding = RecordingEmbedding(dim=8)
    store = LocalVectorStore(settings.vectors_path)
    report = Indexer(settings=settings, db=db, embedding=embedding, store=store).index(rebuild=True)

    assert report.skipped_rights > 0
    assert report.warnings
    assert not any("VERTRAULICHER" in text for text in embedding.seen)
    assert report.embedded == len(embedding.seen)
    # denied chunks stay in the catalog for BM25
    assert db.count_chunks() > report.embedded


def test_local_embedding_gets_everything(settings, db, seeded_corpus):
    from wpxr.providers.embedding.hash_embedding import HashEmbedding

    embedding = HashEmbedding(dim=8)
    store = LocalVectorStore(settings.vectors_path)
    report = Indexer(settings=settings, db=db, embedding=embedding, store=store).index(rebuild=True)
    assert report.skipped_rights == 0
    assert report.embedded == db.conn.execute("SELECT COUNT(*) FROM chunks WHERE is_indexable = 1").fetchone()[0]

"""SQLite catalog: FTS5 BM25, exact law lookup, filters, parent exclusion."""

from wpxr.store.db import SearchFilters, build_fts_query


def test_fts_query_is_sanitised():
    assert build_fts_query("Was ist § 253 HGB?") == '"was" OR "ist" OR "253" OR "hgb"'
    malicious = build_fts_query('"; DROP TABLE chunks; --')
    assert "DROP TABLE" not in malicious
    assert malicious == '"drop"* OR "table"* OR "chunks"*'
    assert build_fts_query("") == ""


def test_bm25_finds_german_term(seeded_corpus, db):
    hits = db.search_bm25("Rückstellungen", limit=5)
    assert hits
    chunks = db.get_chunks([cid for cid, _ in hits])
    assert any("Rückstellungen" in chunks[cid].text for cid, _ in hits)


def test_exact_law_lookup_matches_paragraph_and_absatz(seeded_corpus, db):
    hits = db.exact_law_lookup("HGB", section="253")
    assert len(hits) >= 3
    absatz_hits = db.exact_law_lookup("HGB", section="253", absatz="3")
    assert absatz_hits
    chunk = db.get_chunks([absatz_hits[0][0]])[absatz_hits[0][0]]
    assert chunk.absatz == "3"
    assert chunk.section == "253"


def test_exact_lookup_is_case_insensitive(seeded_corpus, db):
    assert db.exact_law_lookup("hgb", section="254")


def test_parent_chunks_are_not_indexed(seeded_corpus, db):
    parents = [
        row["chunk_id"]
        for row in db.conn.execute("SELECT chunk_id FROM chunks WHERE is_indexable = 0")
    ]
    assert parents
    for chunk_id, _ in db.search_bm25("Vermögensgegenstände", limit=50):
        assert chunk_id not in parents
    indexed = db.filter_chunk_ids(SearchFilters(source_id="gesetze-im-internet"))
    assert indexed is not None
    assert not (set(parents) & indexed)


def test_filters_by_law_year_and_source(seeded_corpus, db):
    assert db.filter_chunk_ids(SearchFilters(law_name="HGB"))
    assert db.filter_chunk_ids(SearchFilters(law_name="BGB")) == set()
    assert db.filter_chunk_ids(SearchFilters(exam_year=2012)) == set()
    assert db.filter_chunk_ids(SearchFilters(source_id="gesetze-im-internet"))


def test_usage_and_stats(seeded_corpus, db):
    from wpxr.models import TokenUsage

    db.log_usage(
        "openai_compatible",
        "m",
        "ask",
        TokenUsage(prompt_tokens=10, completion_tokens=5, total_tokens=15),
        0.01,
    )
    stats = db.stats()
    assert stats["documents"] >= 1
    assert stats["chunks"] >= 3
    assert stats["usage"]["calls"] == 1
    assert stats["usage"]["total_tokens"] == 15


def test_delete_document_cleans_fts(seeded_corpus, db):
    doc, _ = seeded_corpus
    db.delete_document(doc.document_id)
    assert db.count_chunks() == 0
    assert db.search_bm25("Rückstellungen") == []

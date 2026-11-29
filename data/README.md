# data/ is git-ignored: harvested documents, indexes and study records must never be
# committed. This README is the only tracked file in the directory.

data/
├── raw/<source_id>/...        downloads exactly as fetched (zip/pdf/xhtml)
├── processed/<document_id>/   chunks.jsonl + document.json (inspectable, regenerable)
├── index/vectors.npz          local embedding index (ids + float32 matrix)
├── metadata/catalog.db        SQLite: documents, chunks, FTS5, versions, logs
└── reports/                   collection/report JSON (also git-ignored)

Rules
- Back up what you cannot re-download. Statutes and EU law can be re-collected;
  licensed textbooks and your notes cannot.
- `data/` may contain copyrighted material (WPK exams, BYOD textbooks). Do not commit,
  share or upload it.
- Deleting `data/` and re-running `wpxr collect`/`ingest`/`index` rebuilds an
  official-source-only corpus.
- `data/metadata/catalog.db` contains your usage log (questions truncated to 200 chars).

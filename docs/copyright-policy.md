# Copyright & rights policy

This project separates three things that are often conflated:

1. **Source code** – Apache-2.0, freely reusable.
2. **Source registry metadata** (URLs, licence notes, verification dates) – public.
3. **Content** (statutes, exam papers, textbooks, judgments, indexes, study records) –
   **not** covered by the code licence and frequently not redistributable.

> Public accessibility is not a licence.
> A personal copy does not automatically permit processing by a third-party API.

## 1. Legal anchors (Germany/EU)

| Norm | Relevance | Consequence here |
|---|---|---|
| UrhG § 5 Abs. 1 | Statutes, ordinances, official decrees are not protected | Consolidated federal law may be stored, redistributed and processed (attribution of the official source anyway) |
| UrhG § 5 Abs. 2 | Other official works may be protected | WPK curricula, guidance, annotated editions are **not** automatically free |
| UrhG § 44b (Text und Data Mining) | TDM exception for research | Narrow; does not create a redistribution right and has commercial/reservation caveats |
| UrhG § 53 | Private copies | Supports local private study copies, not publication or uploading to third parties |
| UrhG § 60a–60h | Education/science exceptions | Institutional, purpose-bound; not a general publication licence |
| EU Decision 2011/833/EU | EUR-Lex reuse | Reuse allowed with source acknowledgement; third-party content excluded |
| Database rights (Suigeneris) | Structured collections | Do not republish a publisher's database structure |
| GDPR | Personal data in exam answers/notes | Keep private; do not publish study records |

This is an engineering policy, not legal advice. Obtain legal review before publishing
any corpus publicly.

## 2. Per-source defaults

| Source | Rights status | Redistribution | External API | Notes |
|---|---|---|---|---|
| gesetze-im-internet.de | `official_work` | yes | yes | UrhG § 5 Abs. 1 |
| EUR-Lex / CELLAR | `open_license` (EU reuse) | yes (attribution) | yes | cite CELEX + date |
| WPK exam PDFs | `unknown` | **no** | **no** | publicly accessible, no reuse licence found |
| WPK curricula/referentials | `unknown` | no | no | same as above |
| IDW standards | `licensed` | no | no | BYOD only, never collected |
| Textbooks / commercial | `licensed`/BYOD | no | no | user's own copy, user's own risk |
| User imports | `user_declared` | no | no (opt-in) | requires explicit `--acknowledge` |

Rules are enforced in code, not just documented:
`SourceRegistry.rights()` never lets a source be more permissive than its licence, and
unknown rights force both flags to `false`.

## 3. External API transfer (the real risk)

Sending a document excerpt to an LLM API is a transmission to a third party. Defaults:

- `ALLOW_EXTERNAL_API_BY_DEFAULT=false`
- only `official_work`, `open_license`, `public_domain` documents with a licence grant
  are eligible for remote LLM/embedding/reranker calls;
- everything else stays local and BM25-searchable;
- remote embeddings only receive eligible chunks (report states how many were skipped);
- the context builder drops ineligible chunks and warns the user;
- `PRIVATE_MODE=true` blocks all remote calls, including for open-licence documents.

Explicit override (recorded with timestamp and note in `document_permissions`):

```bash
wpxr rights --document-id <id> --external-api --acknowledge --note "my licence allows this"
wpxr rights --document-id <id>          # inspect
```

You must only use this if your licence/source actually permits third-party processing.
Exam papers are not automatically eligible just because you can read them online.

## 4. What may be published on GitHub

**Allowed**
- source code, tests, docs, config templates;
- the source registry (URLs, licence notes, verification metadata);
- project-authored fixtures and synthetic test questions;
- explicitly redistributable open data with attribution;
- derived statistics about *how many* documents exist (not their content).

**Forbidden**
- commercial textbook or training-material PDFs/EPUBs;
- WPK exam PDFs or extracted task texts (redistribution not cleared);
- copyrighted IDW standards or publisher annotations;
- harvested chunks/JSONL, vector indexes, SQLite catalogs;
- API keys, `.env`, logs containing keys;
- user notes, exam attempts, error collections, personal data.

Practical guardrails: `.gitignore` excludes `data/`, `*.db`, `*.npz`; the collector never
writes outside `data/`; no corpus file is tracked by Git in this repository.

## 5. Audit trail

Every document row records:
`source_url`, `source_authority`, `license`, `rights_status`,
`redistribution_allowed`, `external_api_allowed`, `retrieved_at`, `sha256`,
`local_path`, plus `fetch_log` (ETag/Last-Modified/bytes/status) and
`document_permissions` (explicit overrides). This makes it possible to answer
"where did this text come from, when, and under what permission?" without guessing.

## 6. Takedown / removal

If you are a rights holder and believe content was collected improperly:

1. Delete the local artifact: `wpxr documents --source <id>` to identify it, then remove
   the document ID from the catalog and the file under `data/raw/...`.
2. Remove the source from `sources/official_sources.yaml` or set
   `rights_status: unknown` + both flags `false`.
3. Open an issue with the document ID and the reason.

No investigation is required before removal: the default is to err on the side of the
rights holder.

## 7. Attribution

- Statutes: cite `gesetze-im-internet.de` and include the snapshot/version evidence.
- EU law: cite CELEX id and the EUR-Lex/CELLAR source.
- Every generated answer lists `[S1..Sn]` with source URL and (if known) the applicable
  version window.

## 8. Known gaps

- WPK exam papers and WPK framework documents: no licence statement found. Treat as
  "all rights reserved, private study only" until clarified.
- `recht.bund.de`/BGBl. historical texts: reuse status of the consolidated versions is
  clear (official works), but no machine interface is implemented yet.
- The glossary (`resources/glossary.yaml`) is project-authored; it is not an official
  WPK/IDW terminology list.

# Privacy

## What stays local

- Harvested documents (`data/raw/…`), parsed chunks (`data/processed/…`),
  SQLite catalog (`data/metadata/catalog.db`), vectors (`data/index/…`).
- Usage log (provider, model, token counts, cost, truncated question).
- Your study records (future phases): questions asked, answers, error notebook.

Nothing is uploaded by default. There is no telemetry, no analytics, no crash reporting.

## What leaves the machine

Only if you configure a remote provider:

1. **LLM prompts** — the user question + retrieved excerpts that are allowed by the
   rights policy + system instruction. Not the whole knowledge base.
2. **Embedding requests** — chunk texts with `external_api_allowed=true` (during
   indexing) and the query (during retrieval). Denied chunks are never sent.
3. **Reranker requests** — query + candidate excerpts, same eligibility rule.

Provider-side retention, training use and jurisdiction depend on the provider you
choose. Read their terms; this project cannot enforce them.

## Controls

| Control | Effect |
|---|---|
| `PRIVATE_MODE=true` | Blocks every remote LLM call (and makes remote providers unusable) |
| `ALLOW_EXTERNAL_API_BY_DEFAULT=false` | Unknown-rights material never leaves the machine |
| `wpxr rights --document-id … --external-api --acknowledge` | Explicit, logged, per-document opt-in |
| `wpxr search` | Retrieval only, no LLM call |
| `LLM_PROVIDER=offline` | No network at all |
| Local embedding / reranker | Document text never leaves the machine |

## Data you should not put in the system

- Client/employer confidential material (unless your provider agreement allows it).
- Third-party personal data.
- Licensed content whose terms forbid third-party processing — even with local
  embeddings, the LLM step may still transmit excerpts.

## Logging

- Server logs go to stderr; JSON mode available via the logging setup.
- Secrets are redacted; questions are truncated to 200 characters in `usage_log`.
- To delete usage history: remove `usage_log` rows from the SQLite database
  (`DELETE FROM usage_log;`). No automatic rotation is implemented yet.

## GDPR note

If you deploy this for others, you become the controller for the data you store and for
transfers to your chosen LLM provider. Provide a privacy notice, a legal basis, and a
data processing agreement with the provider. This document is not legal advice.

## Contact

Open an issue in the repository (without personal data) for privacy questions.

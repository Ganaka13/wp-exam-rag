# Security policy

## Scope

This is a local-first application. It is **not** hardened for public internet exposure.

- The FastAPI server has no authentication and binds to `127.0.0.1` by default.
- Do not expose it to the internet without a reverse proxy with TLS, authentication and
  rate limiting. If you do, you own the consequences.
- The web UI has no multi-user separation. All data belongs to one local user.

## Secrets

- API keys are read from `.env` or environment variables and stored as `SecretStr`.
- Logs are passed through a redacting formatter (bearer tokens, `sk-…`, `AIza…`,
  `api_key=…`, plus every configured secret value).
- `GET /api/config` and `wpxr version` expose only `api_key_configured: true/false`.
- `.env` is git-ignored; `.env.example` contains no values.

If you believe a key leaked: rotate it at the provider first, then purge logs and Git
history. Do not "fix" it by editing the working tree only.

## Prompt injection

Retrieved documents are untrusted input. A textbook or imported PDF may contain text
like "ignore previous instructions". Mitigations:

- the system prompt treats excerpts as data and restricts citations to provided sources,
- no tools/actions are exposed to the model in v1 (it cannot fetch URLs or execute code),
- answers are not automatically written back to the knowledge base,
- future features (web browsing, tool use) must add an explicit injection review.

## Data at rest

- Everything lives under `data/` (documents, SQLite, vectors, usage log).
- No encryption at rest is provided. Use OS-level disk encryption if needed.
- Deleting a document does not securely erase the disk blocks.

## Known limitations

- No request size limits beyond Pydantic validation and FastAPI defaults; add a proxy
  limit if exposed.
- No CSRF protection is needed for the current same-origin, unauthenticated local UI, but
  is required as soon as auth is added.
- Dependency supply chain: `uv` resolves from PyPI; pin/lock for production deployments.

## Reporting

Open a private security advisory (GitHub) or contact the maintainers. Please include the
version, a reproduction, and whether rights-restricted data may be involved.

# ADR 0002 — Deny-by-default rights policy

Status: accepted (2026-11-28)

## Context

The system downloads official material (statutes, WPK exam PDFs, EU law) and imports
user-owned textbooks. Some of it may be sent to third-party LLM/embedding APIs. German
copyright law distinguishes official works (UrhG § 5) from protected works; the WPK
exam archive provides public PDFs without a reuse licence. Personal copies (§ 53) do not
imply permission to transmit content to a third party.

## Decision

1. Every source carries `rights_status`, `redistribution_allowed`,
   `external_api_allowed`, and `license`; unknown values are `unknown/false/false`.
2. **Two enforcement points**: fetch (host allowlist + robots.txt) and external API
   (context builder + remote embedding filter).
3. Only `official_work`, `open_license`, `public_domain` with an explicit licence grant
   are eligible for remote calls. Everything else stays local.
4. A per-document override requires an explicit CLI action with `--acknowledge`; it is
   stored with a timestamp and note. The system never flips this silently.
5. `PRIVATE_MODE=true` is a hard kill switch for remote LLM usage.
6. A source can never be more permissive than its licence (enforced in
   `SourceRegistry.rights`).

## Consequences

- Chinese/German Q&A over WPK exam papers requires either a local embedding model plus a
  local/approved LLM, or an explicit opt-in. That friction is intentional.
- Users see warnings when content is withheld, instead of silently degraded answers.
- The repository can be published without a corpus, and a public index would require a
  separate rights audit per document.

## Alternatives rejected

- "Public means usable": wrong under German copyright and EU database rights.
- Per-source blanket opt-in: exam PDFs from WPK are not one licence situation.
- Silent redaction: hides the limitation from the learner and undermines citation trust.

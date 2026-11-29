# ADR 0003 — Legal-version honesty over completeness

Status: accepted (2026-11-28)

## Context

WP exam questions from 2004–2015 must be answered under the law in force *at the exam
date* (which is not simply the exam year). The primary machine-readable source,
gesetze-im-internet.de, publishes only the **currently consolidated** text: no
historical snapshots and no `valid_from`.

The dangerous failure mode is an LLM confidently applying 2026 tax rates to a 2012
question.

## Decision

1. Store the current text as a **snapshot** identified by SHA-256 + GII `builddate` +
   verbatim `standangabe`.
2. When a newer snapshot is harvested, close the older one at the *retrieval timestamp*
   and label that `valid_to` as inferred in `law_versions.evidence`.
3. `resolve_law_version(slug, date)` treats a missing `valid_from` as bounded below by
   the retrieval date: a snapshot cannot be asserted for earlier dates.
4. Require an explicit `--exam-date` for date-filtered retrieval. A year alone produces
   a warning; it never becomes a silent assumption.
5. When no archived version covers the requested date, continue with available text but
   emit a prominent warning that the historical version is not verified.
6. Never synthesize amendment history, tax rates or paragraph texts.

## Consequences

- v1 honestly covers only "current law" plus whatever snapshots accumulate over time.
- Exam-date questions about the past will often answer with a warning — by design.
- Closing the gap requires integrating recht.bund.de/BGBl. or a licensed historical
  database; that is a Phase 1/2 roadmap item, not a prompt-engineering problem.
- Evaluation must include a "historical accuracy" metric, not just answer fluency.

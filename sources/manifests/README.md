# Curated document manifests
#
# Some official sources (BMF, BFH, recht.bund.de, university servers) do not expose a
# verified, stable document listing that we may crawl. For those sources the user lists
# individual URLs here. Every entry must be fetched successfully once before it earns
# `verified_at`; unverified entries are rejected by the collector unless --force-unverified
# is passed (which only logs a warning and still enforces rights defaults).
#
# Example:
#
# source_id: bmf
# documents:
#   - url: https://www.bundesfinanzministerium.de/.../some-schreiben.pdf
#     title: "BMF-Schreiben vom ..."
#     document_type: administrative_guidance
#     language: de
#     license: official-work-de
#     verified_at: "2026-11-28"
#     notes: "Optional. Rights default to the license registry."

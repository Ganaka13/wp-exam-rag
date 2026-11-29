# Data sources (Phase 0 inventory)

Machine-readable source of truth: `sources/official_sources.yaml`, `sources/licenses.yaml`.
Live inventory report: `wpxr verify-sources --network` → `reports/source_inventory.csv`.

Everything below was checked on **2026-11-28** from this machine. Nothing is listed as
verified unless a request actually succeeded.

## Verified

### 1. Gesetze im Internet (federal statutes)

| Item | Value |
|---|---|
| Index | `https://www.gesetze-im-internet.de/gii-toc.xml` → 200, `application/xml` |
| Document | `https://www.gesetze-im-internet.de/{slug}/xml.zip` → 200, `application/zip` |
| Payload | one UTF-8 `gii-norm` XML per zip (HGB: 218,961 bytes zip → 1,120,900 bytes XML) |
| robots.txt | present, no `Disallow` rules |
| Rights | official works (UrhG § 5 Abs. 1) → local storage, redistribution and external API allowed |
| Coverage | 28 core laws mapped to verified slugs (HGB, BGB, GmbHG, AktG, GenG, PublG, AO, EStG, EStDV, KStG, KStDV, UStG, UStDV, GewStG, GewStDV, AStG, UmwStG, UmwG, ErbStG, ErbStDV, BewG, GrEStG, FGO, WPO, WiPrPrüfV, WPAnrV, InsO, StaRUG) |

**Slug gotchas** (verified by HTTP 200, easy to get wrong):
`AO → ao_1977`, `KStG → kstg_1977`, `UStG → ustg_1980`, `UStDV → ustdv_1980`,
`UmwStG → umwstg_2006`, `UmwG → umwg_1995`, `ErbStG → erbstg_1974`,
`GrEStG → grestg_1983`, `EStDV → estdv_1955`, `GewStDV → gewstdv_1955`,
`WPO → wipro` ("Gesetz über eine Berufsordnung der Wirtschaftsprüfer"),
`WiPrPrüfV → wiprpr_fv`, `WPAnrV → wpanrv`.

**Limitation:** only the currently consolidated version. No `valid_from`, no history.

### 2. WPK exam papers

| Item | Value |
|---|---|
| Archives | `/karriere/examen/klausuren/{2004-2008,2009-2013,2014-2018,2019-2023,2024-2028}/` → 200 |
| PDF pattern | `/fileadmin/documents/Karriere/Examen/WPK-Klausuren--YYYY--Termin_N--SUBJECT[_paper][_variant][_vBP].pdf` |
| Observed | 45 PDFs in 2024–2028 (2024–2026 Termin 1/2); 40+ in 2019–2023 |
| robots.txt | `Disallow` entries do **not** cover `/fileadmin/documents/Karriere/` |
| Rights | **unknown**: public PDFs, no reuse licence found on the archive pages |

Filename metadata parsed into: `exam_year`, `exam_session` (Termin 1/2 + Juni/August),
`module` (1 Prüfungswesen, 2 BWL/VWL, 3 Wirtschaftsrecht, 4 Steuerrecht), `paper`,
`exam_method` (WP/vBP). **No official solutions are published there** — the project never
claims to have them.

### 3. WPK framework documents

`/karriere/examen/rechtsvorschriften/` → 200, 8 PDFs: WPO, WiPrPrüfV, WPAnrV,
Gebührenordnung, IDW/WPK-Konkretisierung § 4 WiPrPrüfV, Referenzrahmen (2 versions),
Curricula 2006, Abschlussprüferrichtlinie. Rights unknown; treated like exam papers.
Prefer the GII XML for WPO/WiPrPrüfV.

### 4. EUR-Lex / CELLAR

| Item | Value |
|---|---|
| Endpoint | `https://publications.europa.eu/resource/celex/{CELEX}` |
| Headers | `Accept: application/xhtml+xml`, `Accept-Language: deu` |
| Result | 200, `application/xhtml+xml`, 344,169 bytes for `32014R0537` (German) |
| Rights | EU reuse policy (Decision 2011/833/EU), attribution required |
| Acts listed | 32002R1606, 32006L0043, 32013L0034, 32014R0537, 32022L2464, 32023R1803 |

**Important:** the browser-facing `eur-lex.europa.eu/legal-content/.../HTML/` endpoint
answers `202` with an empty body to non-browser clients. It is **not** scraped or
bypassed; CELLAR is the official machine interface.

## Reachable but not implemented (no verified listing interface)

| Source | Status | Why |
|---|---|---|
| BMF (`bundesfinanzministerium.de`) | homepage 200 | no stable document listing verified; use a curated manifest |
| BFH (`bundesfinanzhof.de`) | not verified | decision database/citation format unchecked |
| recht.bund.de | homepage 200 | bulk/API interface unverified; needed for historical law versions |
| IDW | copyrighted | BYOD only; never harvested |
| Textbooks / commercial | copyrighted | BYOD only; no ISBNs or editions invented |
| OAPEN, DOAB, EconStor, SSOAR, BASE, SpringerOpen, FernUni | not verified | no API endpoint verified; listed as research targets |

## Collection rules

1. Only hosts listed in `allowed_hosts` for a source are fetched.
2. robots.txt is fetched and honoured (fail-open only when robots.txt is unreachable,
   which is logged).
3. Per-host rate limit (`FETCH_RATE_LIMIT_RPS`, default 1/s), retries with backoff,
   `Retry-After` respected.
4. Conditional GET (`ETag`/`Last-Modified`) → unchanged documents are skipped.
5. SHA-256 recorded per download; identical content is not stored twice per source.
6. No login walls, paywalls, DRM or CAPTCHA circumvention. No scraping of the EUR-Lex
   browser UI.
7. `--dry-run` performs discovery only (note: WPK/EUR-Lex discovery itself fetches index
   pages; law discovery with `--laws` uses the registry only).

## Incremental updates

`fetch_log` stores URL, ETag, Last-Modified, SHA-256, HTTP status, bytes and attempts.
Re-running `wpxr collect …` is incremental by default; `--force` re-downloads.
After collection, `wpxr ingest --all` is idempotent and `wpxr index` embeds only chunks
whose `embedding_model` differs from the current provider key.

## Verification workflow (Phase 0 maintenance)

```bash
wpxr sources --validate                 # static invariants
wpxr verify-sources --network           # live HTTP checks -> reports/source_inventory.csv
```

When adding a source: record `verified_at`, exact URL, HTTP status, content type and the
rights reasoning. If any of those is unknown, keep `status: needs_verification` and
`rights_status: unknown`. Never add a guessed URL or ISBN.

## Added 2026-11-29

| Source | What was verified | Rights | Ingested |
|---|---|---|---|
| EUR-Lex `32023R1803` | 200, `application/xhtml+xml`, 13.3 MB German XHTML (EU-adopted IFRS) | EU reuse policy | 1 doc, 8,638 chunks |
| BMF Einkommensteuer-Handbuch 2025 (`esth.bundesfinanzministerium.de`) | root 200 (886 KB TOC); 29 curated paragraph pages via manifest (EStG §§1–50a) | official work (UrhG §5) | 29 docs |
| BMF Umsatzsteuer-Handausgabe 2024 (`usth.bundesfinanzministerium.de`) | root 200 (359 KB TOC); 30 curated UStG paragraph pages | official work | 30 docs |
| BMF AO-Handbuch 2026 with AEAO (`ao.bundesfinanzministerium.de`) | root 200 (1.44 MB TOC); 30 curated AO paragraph pages | official work | 30 docs |
| BFH `entscheidungen-online` | list page 200; 10 recent decision URLs via manifest | official work | 10 docs |
| Wikibooks DE (Statistik, Mikroökonomie, Betriebswirtschaft, Internes Rechnungswesen) | 200 with a descriptive User-Agent (Wikimedia policy); CC BY-SA 4.0 | open license, attribution + share-alike | 4 docs |

**Caveats**

- The BMF handbook is a tax commentary/administrative guidance, not a statute. It is
  stored with `official-work-de`; third-party content inside the pages must still be
  checked before redistribution.
- Wikibooks is basic OER, not WP-exam-level; it covers module-2 fundamentals only.
- OpenStax PDFs were **not** used: the accounting/economics titles are CC BY-NC-SA, and
  the CDN rejects direct downloads without a signed URL. Do not treat them as available
  just because the book page is public.
- `esth/` (with path) returns 404; use the root `https://esth.bundesfinanzministerium.de/`.
- BMF/BFH are fetched via curated manifests (`sources/manifests/`), not crawled.

## ISA [DE] / IDW standards — checked 2026-11-29

| Candidate | Result | Decision |
|---|---|---|
| IAASB 2025 Handbook (`iaasb.org/publications/2025-handbook-...`) | page 200; digital access, "Copyright © IFAC, all rights reserved"; no free PDF download link on the page | **not ingested** — free access is not a redistribution licence, and we do not scrape the digital handbook |
| Individual ISA pages (e.g. ISA 570 revised) | publication pages exist, but copyright is reserved; no clear reuse grant | not ingested |
| IDW "ISA (DE)" product page (`idw.de/idw/verlautbarungen/isa-de/`) | 200, but it is a product page (paid German translation) | **BYOD only**; no free full text |
| IDW Prüfungsstandards / WP Handbuch | paid, copyrighted | BYOD only |

Consequence: module-1 ISA/IDW questions still have no authoritative corpus. Do not
"fill" this with random summaries; either buy the standards and import them locally
(`wpxr import … --type audit_standard`), or accept lower scores for those tasks.

## USt/AO handbooks expanded

`bmf_usth_2024.yaml` and `bmf_ao_2026.yaml` were expanded from 30 to **60 paragraph
pages** each (still curated, not crawled). The AO handbook includes the AEAO
(Anwendungserlass), which is the official administrative interpretation.

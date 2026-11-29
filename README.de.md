# WP-Exam-RAG

Lokales RAG-Lernsystem für das deutsche **Wirtschaftsprüferexamen** – mit
Quellenzwang, Rechtsstands-Bewusstsein und strenger Rechte-/Datenschutzpolitik.

> Status: **Phase 0–3 MVP**. Details: [`docs/roadmap.md`](docs/roadmap.md).

* [English](README.md) · [简体中文](README.zh-CN.md)

## Was das System ist

Es baut aus amtlichen Quellen (Gesetze, EU-Recht, WPK-Klausuren) und selbst
eingebrachten Dokumenten eine überprüfbare Wissensbasis und beantwortet Fragen mit
Paragraph- und Seitenangaben.

Es ist **kein** allgemeiner Chatbot, keine Rechtsberatung und keine Quelle offizieller
WPK-Musterlösungen (die WPK veröffentlicht im Klausurarchiv keine Lösungen).

## Kernprinzipien

| Prinzip | Umsetzung |
|---|---|
| Local-first | Dokumente, SQLite-Katalog, Vektorindex, Nutzungslog bleiben in `data/` |
| Kein lokales LLM nötig | LLM ausschließlich über API-Adapter (OpenAI-kompatibel, Anthropic, Gemini) |
| Kein Vendor-Lock-in | LLM, Embedding und Reranker getrennt konfigurierbar |
| Rechtebewusst | `external_api_allowed` standardmäßig `false`; unbekannte Rechte werden nicht hochgeladen |
| Quellenzwang | Jede Antwort mit `[S1]…[Sn]`, Paragraph/Absatz/Seite und Quell-URL |
| Rechtsstände | Snapshots mit `valid_from`/`valid_to`; fehlende Historie wird ausgewiesen |
| Offener Code, private Daten | `data/` ist git-ignoriert; veröffentlicht werden nur Code, Schemas und Quellen-Metadaten |

## Schnellstart

```bash
uv sync --extra dev --extra pdf
cp .env.example .env
uv run wpxr init
uv run wpxr collect laws --laws HGB,BGB,EStG --dry-run
uv run wpxr collect laws --laws HGB,BGB,EStG
uv run wpxr collect wpk --range 2024-2028 --limit 5
uv run wpxr ingest --all
uv run wpxr index
uv run wpxr ask "Wie ist § 253 Abs. 3 HGB anzuwenden?" --exam-date 2012-11-28
uv run wpxr serve      # http://127.0.0.1:8000
```

Ohne API-Key: `LLM_PROVIDER=offline` liefert eine klar gekennzeichnete, rein
extrahierende Vorschau ohne Netzwerkzugriff.

## Verifizierte Quellen (2026-11-28)

| Quelle | Prüfung | Rechte |
|---|---|---|
| gesetze-im-internet.de | `gii-toc.xml` (200), `/{slug}/xml.zip` (200), robots.txt ohne Sperren | amtliches Werk (UrhG § 5) → Weitergabe + externe API erlaubt |
| WPK-Klausuren | 5 Archivseiten (200), 45 PDFs in 2024–2028, robots.txt erlaubt den Pfad | **unbekannt** → keine Weitergabe, keine externe API |
| WPK-Rechtsvorschriften | 8 Framework-PDFs | unbekannt |
| EUR-Lex / CELLAR | CELEX 32014R0537 → 200, deutsches XHTML | EU-Reuse-Politik → erlaubt mit Quellenangabe |

Nicht automatisiert erhoben (kein verifizierter Index): BMF, BFH, recht.bund.de, IDW,
Lehrbücher, Open-Access-Repos. Dafür gibt es kuratierte Manifeste bzw. BYOD-Import.
Details: [`docs/data-sources.md`](docs/data-sources.md).

## Rechte & Datenschutz (Kurzfassung)

* Code: Apache-2.0. **Daten sind davon nicht erfasst.**
* Öffentlich zugänglich ≠ frei nutzbar. Unbekannte Rechte bleiben `unknown`.
* WPK-Klausuren und importierte Lehrbücher werden nur lokal gespeichert und **nicht**
  an externe LLM-/Embedding-APIs gesendet, außer du gibst es explizit frei:
  `wpxr rights --document-id <id> --external-api --acknowledge`
* Remote-Embeddings erhalten nur freigegebene Chunks; der Rest bleibt BM25-durchsuchbar.
* `PRIVATE_MODE=true` blockiert jeden externen LLM-Aufruf.
* API-Keys stehen nur in `.env`/Umgebungsvariablen; Logs werden redigiert.

Siehe [`docs/copyright-policy.md`](docs/copyright-policy.md) und [`PRIVACY.md`](PRIVACY.md).

## Rechtsstände – bewusste Ehrlichkeit

`gesetze-im-internet.de` veröffentlicht nur die **aktuell konsolidierte** Fassung und
liefert kein `valid_from`. Daher:

1. `standangabe` („Zuletzt geändert durch …“) und GII-`builddate` werden wörtlich
   gespeichert.
2. Jede Erhebung ist ein Snapshot; ältere Snapshots werden mit einem als *abgeleitet*
   markierten `valid_to` (Abrufzeitpunkt) geschlossen.
3. Ein Prüfungsjahr allein bestimmt **nicht** den Rechtsstand. Ohne `--exam-date` gibt
   es eine Warnung; fehlende Historie wird niemals durch aktuelles Recht ersetzt.

## Entwicklung

```bash
uv run pytest -q          # 79 Tests, offline
uv run ruff check src tests
uv run python scripts/dev_seed.py --laws HGB --limit 1
```

Struktur, Grenzen und Designentscheidungen: [`docs/architecture.md`](docs/architecture.md)
und [`docs/decisions/`](docs/decisions/).

## Lizenz

Code: [Apache-2.0](LICENSE). Datenpolitik: [COPYRIGHT.md](COPYRIGHT.md).

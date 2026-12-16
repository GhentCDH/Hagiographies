# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

Hagiographies is a PostgreSQL database of hagiographic texts, manuscripts and editions. It is curated through a Mathesar admin UI and exported to SQLite, with a file explorer for the scanned images on the network share. Developed by Ghent Centre for Digital Humanities.

**The PostgreSQL database is the single source of truth.** Researchers edit and extend it directly in Mathesar. The servers are QAS (`gcdhpsqlqas1`) and PRD (`gcdhpsqlprd1.ugent.be`), both VPN-only.

The original Excel workbook import was a one-off initial load (July 2026). The importer (`utils/importer/`) and its recipes were removed in October 2026 and remain in git history. Do not resurrect them: a re-import would overwrite curated data.

## Common Commands

All commands use `just` (a command runner). Run `just --list` to see all recipes; they are grouped by prefix (`container_`, `db_`, `files_`, `mathesar_`, `pg_`, `util_`). Most run in Docker containers; the `db_` migration recipes and the `files_` dev recipes run on the **host**.

```sh
just container_rebuild        # build and start all Docker containers
just container_up / container_down  # start/stop containers without rebuilding

just db_migrate_status        # which schema migrations are applied / pending
just db_migrate_dry_run       # report what migrating would do
just db_migrate               # apply pending migrations from db/migrations/ (PG_DATABASE_URL)
just db_migrate_prd           # apply pending migrations to PRD (PG_DATABASE_URL_PRD)
just db_local_migrate         # apply pending migrations to the local Docker Postgres
just db_clone_qas             # copy the remote DB's public schema into the local Docker Postgres (destructive, local only)
just db_scratch               # throwaway hagiographies_scratch copy of the local DB with all migrations applied
just db_diagram               # data/hagiographies_model.svg from the SQLModel classes (all tables)
just db_iiif_sync             # repair IIIF manifest/viewer link pairs after hand edits (no network; --dry-run; _prd / db_local_ variants)
just db_iiif_check            # sync, then fetch IIIF manifests (≤1 req/s per host), record the result and cache OK manifests (--only all|unchecked|failed, --proxy, --dry-run)
just db_iiif_cache_import F   # import browser-fetched manifests (NDJSON) into hagio_admin.iiif_manifest_cache

just pg_export_sqlite         # dump PostgreSQL → data/hagiographies_full_export.sqlite via Dataflow (dataflow/config.json)
just pg_export_sqlite_dry_run # validate the Dataflow config, write nothing

just mathesar_bootstrap       # create mathesar_django DB + admin user + DB connection (idempotent; local Docker only)
just mathesar_summaries       # apply record summaries (utils/mathesar/.../record_summaries.json)
just mathesar_display         # apply column display metadata (column_display.json)

just files_run / files_dev    # file explorer backend (:3000) / Vite dev server
just files_up / files_logs    # file explorer container on :9161
just util_open                # open the gateway (Mathesar) in the browser

just front_serve              # decomposed browser over the SQLite export on :9162 (front/, host)
just front_config             # regenerate front/app/config.generated.js from the Mathesar JSON
just front_compose            # front/dist/hagiographies.html (+ .sqlite, SHA256SUMS, README.md/.txt); --release for a deposit
just data_release X.Y.Z       # PRD → SQLite → viewer, then commit + tag vX.Y.Z + GitHub release in GhentCDH/fluid-hagiographies (temp dir; --source qas, --no-push, --note)
```

The import and reset recipes were removed in October 2026: `pg_validate`, `pg_import`, `pg_reimport`, `pg_schema_create`, `pg_schema_drop`, `pg_reset`, `reinit` and `iiif_*`. Do not re-add them.

**Which database a recipe hits:**
- **`db_*` host recipes** use `PG_DATABASE_URL` from `.env` (via direnv). The exceptions are `db_local_*`/`db_scratch*`, which use the local Docker Postgres, and `db_migrate_prd`, which uses `PG_DATABASE_URL_PRD`.
- **`utils`-container recipes** (`db_diagram`, `mathesar_*`) use `PG_DATABASE_URL`. That is `dev.env`'s local Docker Postgres unless a local `.env` overrides it.
- **`pg_export_sqlite`** does **not** follow `.env`. `dataflow/config.json` hard-codes the DSN, currently the local Docker `postgres:5432`. Make sure that DSN points at an up-to-date database before exporting (e.g. after `db_clone_qas`).

Gateway (Caddy) runs on port 9160 and reverse-proxies the Mathesar admin UI (port 8000).

## Schema Changes: `db/migrations/` Is the Source of Truth

The schema evolves through numbered SQL migrations in `db/migrations/`, applied by `just db_migrate`.
- **`000_init.sql`** is a frozen baseline: the `public` schema as it stood on 2026-07-29. On a database that already has it, the runner records it as applied without executing it.
- **Immutability:** a migration cannot change once applied. The runner stores a checksum and refuses to continue if a file changed; add a new migration instead.
- **Bookkeeping** lives in the **`hagio_admin`** schema, not `public`, so that `public` holds research data only. Editors are never granted `USAGE` on it. See `db/README.md`.
- **Admin helpers live in `hagio_admin` as well,** even when they act on `public`: the guarded rename functions (`hagio_admin.rename_table/_column/_constraint/_index/_sequence`, migration 018) and the file-explorer trigger functions. Anything in `public` shows up in Mathesar for the researchers. New rename migrations should reuse these helpers.

**Mathesar edits the schema too.** Setting a column's type in its UI is DDL, usually to a domain in its own `mathesar_types` schema. The runner tracks files, not schema state, so it cannot detect such changes. Reproduce each one as a new migration (see `004_manuscript_link_url_uri.sql`):
- Guard it both against already being applied and against `mathesar_types` not existing.
- Use Mathesar's `msar.cast_to_<type>()`.

Consequences:
- `utils/utilities/src/utilities/model.py` (SQLModel) **mirrors the `public` schema after migrations 000–068**: tables, columns, types, nullability, FKs, unique constraints, indexes, comments, and constraint/index/sequence *names* were verified identical (October 2026, re-checked November 2026). The one exception is the url columns (`manuscript_link_url`, `edition_link_url`, `text__repertory_url`): they are the `mathesar_types.uri` domain on QAS/PRD, but text in the model. **Every new migration that touches `public` must update `model.py` in the same change and re-run `just db_diagram`.** To check them, build one throwaway DB from the migrations and one from `SQLModel.metadata.create_all`, then diff their `information_schema`. Never use the model to create or alter a real database.
- `db/` is a standalone package (`psycopg`, no SQLModel). It runs on the **host** (`uv run --project db`), because the `utils` container's DNS cannot reliably reach the UGent servers or PyPI.
- A one-off 2026-07 backfill populated `shelfmark`, `folio_or_page_range`, `codex` and `publication` from the workbook. Its code was removed in October 2026 (git history); do not resurrect it.

## Architecture

### Docker Services (compose.yml)

- **postgres** — PostgreSQL 17, local copy (refresh with `db_clone_qas`)
- **mathesar** — Mathesar admin UI (port 8000), browses/edits the PostgreSQL data
- **utils** — Python utilities container (no long-running process; used for one-off tasks via `docker compose run`)
- **file-explorer** — managed file explorer over the network share (port 9161; `file-explorer/`, Rust/Axum + Svelte)
- **gateway** — Caddy reverse proxy (port 9160 → Mathesar)

### Code layout

- **`db/`** — migration runner (`hagio_db.migrate`) and `migrations/*.sql`; runs on the host.
- **`file-explorer/`** — web app for finding, renaming, moving and uploading the scanned manuscript/edition images on the UGent share. It also copies working links into `codex_link.codex_link_url`/`edition_link.edition_link_url`, and tracks them in `hagio_admin.codex_link_reference`/`edition_link_reference`. The Rust app reads those tables (`src/undo.rs`), and the trigger functions read the url columns by name. A rename of either must replace the functions in the same migration (see 050, 061) and update the Rust app, which is deployed together with the migration. Its tables (`file`, `directory`, `*_link_reference`, …) live in `hagio_admin` (migrations 013–017). See `file-explorer/README.md`.
- **`utils/`** — three standalone Python sub-packages run in the `utils` container (`docker compose run -w /app/<pkg>`):
  - **`utilities/`** — SQLModel model (`model.py`, mirrors the migrated `public` schema), engine config (`db.py`), env config (`config.py`).
  - **`mathesar/`** (`mathesar_tools`) — Mathesar JSON-RPC scripts: `mathesar-connect-db`, `mathesar-record-summaries` (`record_summaries.json`) and `mathesar-column-display` (`column_display.json`).
  - **`documenter/`** — SVG entity diagram from the SQLModel classes.
- **`dataflow/`** — Dataflow config for the SQLite export.
- **`front/`** — static browser over the SQLite export, deposited next to it on a research data repository as its human-readable metadata.
  - Built from Pihka (git submodule `front/vendor/pihka`, **never edited**) in UGent house style (Panno + Arial only).
  - The decomposed version (`front/index.html`, no build step) is what you edit. `front/tools/compose.py` inlines it into one `hagiographies.html` that works from `file://`.
  - `front/app/prepare.js` reshapes the in-memory copy: it hides restricted `files.m-patch.ugent.be` and placeholder links, unwraps IIIF manifests and adds derived columns. Its `PUBLIC_FILTER_SQL` part (the link removal) is also applied by `compose.py`, then VACUUM, to the copy it embeds and deposits, so the published `.sqlite` never contains those URLs.
  - It reads `public` column names. A rename must update `front/app/prepare.js`, `front/app/config.js` and `front_config`, like the other name-based consumers.
  - See `front/README.md` and `front/TASKS.md`.
- **Data releases** go to the separate repo **GhentCDH/fluid-hagiographies** (`front/tools/data_release.py`): `hagiographies.sqlite`, `docs/hagiographies.html` (GitHub Pages), `SHA256SUMS`, `README.md` = `README.txt`, `CHANGELOG.md`, plus `CITATION.cff`/`.zenodo.json` from the data paper. Built in a temp dir: **no data is ever committed to this repo.** The version must equal `front/app/dataset.js`. Data licence CC BY-SA 4.0.
- **`scripts/`** — `backup_prd.sh`, `backup_qas.sh` and `clone_prd_to_qas.sh`.

### Data model

`model.py` and the diagram describe `public` after all migrations. Mathesar can still change a live database's schema outside the migrations (see above), so check the live DB when it matters.

Naming rules (relabelling, migrations 018–051, October 2026). Follow them for every new table or column:
- **Characters:** lowercase snake_case only. No hyphens, no capitals, so nothing ever needs quoting.
- **Tables:** singular. **Many-to-many junction tables are `<a>__<b>`**: `edition__edition`, `edition__manuscript`, `manuscript__manuscript`, `text__repertory`. A lookup that types a junction is `<junction>_type` (`manuscript__manuscript_type`). `__` is used nowhere else.
- **Primary key:** `<table>_id`. **Foreign key:** `<referenced_table>_id`, or `<role>_<referenced>_id` when a table has several FKs to the same target (`origin_diocese_id`, `consulted_edition_id`, `related_manuscript_id`, `reecriture_of_text_id`). FKs are never table-prefixed. They store the integer id; Mathesar shows the linked row's label through record summaries.
- **Content columns:** prefixed with their table (`codex_height`, `text_title`, `edition__manuscript_note`).
- **Lookup value column:** named after its table (`text_form.text_form`); the lookup's note column is `<table>_note`.
- **Entity name columns:** `<table>_unique_identifier` for row codes (text, manuscript, codex, edition, publication) and `<table>_name` for human names.

Uniqueness (migrations 051–059, 063–064; the same rules are in `model.py`):
- **`*_unique_identifier` columns** (text, manuscript, codex, publication, edition) are unique regardless of case and surrounding spaces. Each has three objects:
  - a `UNIQUE` constraint `<table>_<col>_key`;
  - `CHECK (col = btrim(col))`;
  - a unique index on `lower(col)` (`<table>_<col>_lower_key`).

  `model.py` builds them via `unique_identifier_rules()`. `edition` has them too (063).
- **Many-to-many junctions** allow each pair only once:
  - `edition__manuscript` (edition, manuscript);
  - `edition__edition` (edition, consulted edition), which also may not reference itself (064);
  - `manuscript__manuscript` (manuscript, related, type), which also may not reference itself;
  - `text__repertory` (text, repertory, url).
- **Parked migrations** live in `db/migrations/pending/` (currently none). The runner ignores that folder. Each file is blocked by production data and names the blocking rows; see its README to activate one.
- **Constraint migrations are data-gated:** they list the offending rows and refuse instead of guessing. The only data they change themselves is lossless cleanup: whitespace trims, an empty duplicate codex, and junction rows fully covered by a twin.
- **Notes** are singular (`…_note`, `…_general_note`). **One concept, one word:** `institution`, `destinatary`, `_end`, `confidence`.

Other conventions:
- Columns loaded from the workbook carry a PostgreSQL column comment naming their original Excel column (provenance only).
- Identifier formats: `text.text_unique_identifier` = `BHL`/`NO_BHL` prefix + `_` + uid (e.g. `BHL_29`, `NO_BHL_ALPER`); `manuscript.manuscript_unique_identifier` = prefix + `_` + copy id (e.g. `BHL_29-4`); `edition.edition_unique_identifier` (e.g. `BHL_29-A`).
- `manuscript` and `edition` have no title. It lives on `text` (`text_title`) via `text_id`, which is nullable on both.
- Renaming anything in `public` breaks name-based consumers: `record_summaries.json`, `column_display.json`, the SQLite export, `front/app/prepare.js` + `front/app/config.js`, and the trigger functions mentioned above. Update them in the same change.

Entities:
- **Text** — dating, réécriture (`reecriture_of_text_id` self-FK), author FK, creation/destinatary geography FKs. Lookups: TextForm, TextSourceType, TextSourceSubtype, DatingConfidence.
- **Author** — lookup AuthorMilieu.
- Geography — **Location**, **Archdiocese**, **Diocese**, **Institution** (each with an optional `location_id`).
- **Codex** — the physical codex (table since 002; columns hoisted from manuscript in 009).
  - Fields: shelfmark, holding institution, location, height/width, dating, preservation status, type, origin/provenance FKs, vernacular region, Légendiers/composite flags, notes.
  - Lookups: **CodexHoldingInstitution**, **CodexPreservationStatus**, **CodexType**, OriginConfidence, ProvenanceConfidence, VernacularRegion.
  - Copy count and "multiple copies" are derived: `count(*)` over its manuscripts.
- **Manuscript** — one text copy in a codex: `codex_id`, `text_id`, `manuscript_unique_identifier`, `manuscript_folio_or_page_range`.
- **CodexLink** (`codex_link`) — typed URLs describing the whole codex: catalogue descriptions, Légendiers entries, IIIF manifests, scans. Lookup: CodexLinkType. Unique per (codex, type, url). Until migration 061 these lived on the manuscript, repeated once per text copy.
  - 'IIIF manifest' links hold the bare manifest URL, never a viewer URL, once per codex (065). The same manifest on several codices is allowed but reported.
  - Each manifest has an 'IIIF viewer' link: `https://theseusviewer.org/?iiif-content=<manifest>` (066). It replaced the projectmirador.org embed links.
  - `codex_link_checked_at` / `codex_link_check_note` (067) are written by `just db_iiif_check` (`db/src/hagio_db/iiif_check.py`), never by researchers. `codex_link_note` stays theirs.
  - Editing a link's URL or type clears its check result. This is done by the trigger `hagio_admin.reset_codex_link_check` (068), which, like the file explorer's triggers, is not in `model.py`.
  - `just db_iiif_sync` (`iiif_sync.py`) repairs the pairs after hand edits; the manifest is the source of truth. The justfile's IIIF section is the how-to.
  - The manifests themselves are cached in `hagio_admin.iiif_manifest_cache` (069). It holds the full jsonb, version, label and canvas count, is keyed by URL and has no FK. The check fills it and re-fetches with ETag/Last-Modified. Gallica refuses non-browser clients, so its manifests are fetched in a browser and loaded with `just db_iiif_cache_import FILE` (NDJSON).
- **ManuscriptLink** (`manuscript_link`) — copy-level URLs, typed by ManuscriptLinkType. Created empty in 062; the researchers define the types.
- **ManuscriptManuscript** (`manuscript__manuscript`) — manuscript↔manuscript relations, typed by **ManuscriptManuscriptType** ('Based on exemplar' / 'Exemplar of').
- **Publication** (003, hoisted in 010) — `publication_unique_identifier`, `publication_year`, `publication_full_reference`.
- **Edition** — `publication_id`, page numbers, reprint (self-FK `reprint_of_edition_id`), collation, notes. Related tables:
  - **EditionLink** (EditionLinkType).
  - Junctions **EditionManuscript** (`edition__manuscript`) and **EditionEdition** (`edition__edition`).
- **Repertory** and **TextRepertory** (`text__repertory`, unique on text + repertory + url) — hand-curated.

### Mathesar Admin

Mathesar (`mathesar/mathesar:0.12.0`) is the curation interface; it edits PostgreSQL directly. It keeps its own Django metadata DB (`mathesar_django`), separate from the research database.
- Editors use the `hagiographies_editor` role: they can edit data but not change the schema (migrations 007/008).
- Record summaries and column display options are configured via JSON-RPC by `utils/mathesar/` (`just mathesar_summaries`, `just mathesar_display`). Re-run both if table OIDs change.

### Data Flow

```
Mathesar Admin ──(curation)──▶ PostgreSQL (source of truth; schema via db/migrations/) ──[Dataflow]──▶ data/hagiographies_full_export.sqlite ──[front_compose]──▶ front/dist/hagiographies.html
file-explorer ──(links into codex_link / edition_link; hagio_admin.file*)──▶ PostgreSQL
```

## Key Details

- `data/` is mostly gitignored. The schema diagram (`data/hagiographies_model(.svg)`) is tracked.
- Python version: 3.13, managed with UV.
- Environment config:
  - `dev.env` — shared by all services and loaded by `just`.
  - `.env` — host overrides via direnv: `PG_DATABASE_URL` for the `db_*` recipes, `PG_DATABASE_URL_PRD`.

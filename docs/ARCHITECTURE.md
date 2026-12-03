# Architecture

How Raisonné works: how the code is put together. File paths are relative to the repository root;
code is in `src/raisonne/`.

## The big picture

A command-line pipeline turns configuration into a catalog, and the catalog into a static site.

```mermaid
flowchart LR
    toml["collections/*.toml<br/>movements, artists,<br/>catalogues raisonnés"] --> pipe
    findings["findings<br/>(cited decisions)"] --> pipe
    apis["Wikidata · Commons ·<br/>Europeana · Wikipedia"] <-->|http.py<br/>cache, rate limit| pipe
    pipe["pipeline<br/>python -m raisonne update"] --> cat[("data/catalog/ (one file per artist)")]
    pipe --> side["data/factcheck.json<br/>data/contributions.json<br/>data/coverage.json<br/>data/places.json"]
    cat --> site["site/ (private)<br/>site-public/ (publishable)"]
    cat <--> review["review app<br/>(the owner)"]
```

Everything is plain files: no database, no server. The explorer is static HTML/JS that opens from disk.

## Pipeline

`python -m raisonne update` runs the steps in order (`cmd_update` in `__main__.py`); each is also its own
command, and `--skip` leaves steps out. Every step loads the catalog (`data/catalog/`, one file per artist), changes it and saves it.

| Step | Module | What it does |
|---|---|---|
| `seed` | `discover/seed_csv.py` | Records from CSVs a collection names (the original exhibition list) |
| `discover` | `discover/` | Every work of each artist with `discover = true`: Wikidata (`wikidata_artist.py`), Commons categories (`commons_artist.py`), Europeana (`europeana.py`), Wikipedia lists (`wikipedia_list.py`), the Van Gogh Museum (`vgm.py`, an approved source) |
| `apply-findings` | `findings.py`, `suggestions.py` | Applies cited decisions from `data/web_findings.json` and `collections/<id>/findings/*.json` |
| `match` | `match.py` | Links seed records to Wikidata items, accepting only near-certain matches |
| `images` | `images/` | Image candidates from Commons; `tiers.py` ranks them by size |
| `commons-data` | `commons_data.py` | Commons structured data and captions; artwork dates from file pages |
| `enrich` | `enrich.py` | Descriptions, subjects, history, facets, titles in every language, dates at Wikidata's precision; painter profiles (`data/artist_profiles.json`) |
| `places` | `places.py` | Coordinates for where works were made and where they hang (`data/places.json`) |
| `check` | `dates.py`, `factcheck.py` | Structured dates, impossible years corrected; the fact check (`data/factcheck.json`) |
| `contribute` | `contribute.py` | Inaccuracies in sources, kept for submitting back (`data/contributions.json`) |
| `gaps` | `coverage.py` | What is missing: works without images (`data/gaps.json`), catalogue numbers held and missing (`data/coverage.json`) |
| `site` | `site.py`, `journeys.py` | Builds the explorer |

The pipeline is meant to be re-run at any time: it is idempotent (a second run changes nothing but
timestamps) and never overwrites a confirmed record.

## Records

`model.py` defines a `Work`: one record per work, in `data/catalog/<artist>.json`.

- **Identity.** `id` is stable and says where the record came from: `wd-Q296…` (a Wikidata item),
  `commons-<page id>`, `eu-…` (Europeana), `wplist-<artist>-<code>-<number>` (a Wikipedia list row),
  `bm-<n>` (the exhibition seed). Duplicates are folded into one record (`catalog.consolidate`), which lists
  the ids it absorbed in `merged_from`.
- **Facts.** Titles (with every language's titles in `title_alt`), `year` and `date`, medium, size, holder,
  `catalogue_numbers` (`{"W": ["575"]}`), description, subjects, history (owners, collections, exhibitions
  with dates), facets (kind, materials, movement, genre, place made).
- **Images and links.** `images[]` are candidates (URL, size, license verbatim, author, credit, how found);
  `links[]` are pages about the work (museum pages, Google Arts & Culture), linked and never fetched.
- **Provenance.** `provenance[field] = {source, checked_at}` for every looked-up field. Sources rank
  `human > csv > wikidata > museum > europeana > commons > audio_tour > web > llm`; a weaker source never
  replaces a stronger one's value (`catalog.merge`), and a person's value is never overwritten.
- **Status.** `auto_accepted` (shown, counts as accepted), `needs_review` (waits for a decision) or
  `confirmed` (checked by a person). Code cannot set `confirmed`: `Work.set_status` raises if it tries, and
  only the review app (`review.py`, `review_server.py`) confirms. A confirmed record's fields are frozen.

## Decisions: what is accepted automatically

The owner prefers automation, so anything near-certain is accepted without review:

- **Matching** (`match.py`): exactly one strong Wikidata candidate (exact title plus agreeing year or size;
  or agreeing holder, size and year whatever the title). Two strong candidates or none: `needs_review`.
- **Folding** (`catalog.py`): records sharing a Wikidata item; a Commons record whose file states it
  represents an item; records with the same image file. Never records whose catalogue numbers differ.
- **Findings** (`findings.py`, `suggestions.py`): a finding is a cited decision about one record:
  ```json
  {"target": "wplist-claude-monet-w-575", "source": "llm", "source_url": "https://…", "checked_at": "2026-12-01",
   "suggest": {"kind": "keep", "reason": "…", "correct": {"year": "1880"}, "drop_images": ["…"]}}
  ```
  Kinds: `same_as` (it is Wikidata item Q…), `keep` (its own work, optionally filling empty fields),
  `not_a_work` (excluded). Claude's own judgements are `source: llm`: applied automatically and flagged,
  never confirmed, replaced by any stronger source later. Values read on other web pages are `web` and wait
  for the owner. One decision per record; a later file's decision replaces an earlier one.

## Dates

`dates.py` is the only date parser (`match.parse_years` wraps it). A record keeps:

- `year`: the date as the source writes it ("c. 1903", "1885–87", "1890s", "March-April 1885"), shown in
  the explorer;
- `date`: the same date structured, `{earliest, latest, precision, circa, uncertain}`, with a day or month
  kept when Wikidata or Commons states one;
- `year_alt`: other sources' years that disagree. When the fact check finds `year` impossible for the
  painter and exactly one alternative is possible, that alternative replaces it; the old value is kept as
  `rejected` with the evidence that replaced it, so a re-run never brings it back.

## Fact checking and contributing back

`factcheck.py` checks the catalog against itself: dates after the painter's death or before age 8 (strong:
the record goes to review unless a decision has weighed it), sizes outside 2–600 cm, one image or item on two
painters, possible duplicates, place made against the title, painter facts between Wikipedias. Findings
appear in the viewer as "Fact check" notes.

`contribute.py` turns what the fact check and the date rules learned into `data/contributions.json`: each
inaccuracy addressed to where the wrong value lives (from the field's provenance: a Wikidata item, the
Wikipedia list page, a Commons file), with what the source says, what we propose when we know it, the
evidence and a confidence. Wikidata date corrections carry prepared QuickStatements lines. The owner sets
each entry's status (`submitted`, `accepted`, `rejected`); the pipeline keeps it and marks entries no longer
found `obsolete`. Nothing is edited on any site automatically.

## Completeness

Each artist can name catalogues raisonnés in the collection file (`catalogues = [{code, wikidata_id, size}]`).
Numbers come from Wikidata (`P528` qualified by `P972`, `wikidata.catalogue_numbers`) and from Wikipedia
list rows (`wikipedia_list.py`, which knows several table layouts). `coverage.py` reports per catalogue the
numbers held, numbers claimed by two records, and the missing numbers when the size is known.

## Images

Images are never copied. `images/commons.py` reads sizes and licenses from Commons' `extmetadata` verbatim;
Europeana records point to the provider's image. `tiers.py` ranks by long edge (basic, good, excellent).
`links.py` takes museum page URLs from Wikidata and never fetches them (several museums block automated
clients). The explorer loads thumbnails and zoom images straight from the source.

## The explorer

`site.py` copies `explorer/` (`index.html`, `app.js`, `map.js`, `style.css`) into `site/` and writes the data
next to it: `collections.js` (the index: movements, counts, painters, cover) and one `data-<collection>.js`
per movement. `app.js` holds the views (wall, painter pages, timeline, unseen works, viewer with
OpenSeadragon deep zoom, image versions, download and slideshow) with all state in the URL hash and
preferences in the browser's local storage; `map.js` holds the map and
journeys (MapLibre with OpenFreeMap tiles). Journeys come from `journeys.py`: guided ones are data files in
`collections/<id>/journeys/`, painter ones are generated.

Two editions from the same code: `site` (private, everything) and `site --public` (`site-public/`):
`site.copyright_hold` withholds images of works whose artist died less than 80 years ago or whose copyright a
source notes, internal notes are dropped, and a credits page lists every image with author, credit and license.

## Network access

All requests go through `http.py`: a descriptive User-Agent, a per-host rate limit, retries with back-off
for 5xx answers and dropped connections, `robots.txt` checks where asked, and a disk cache in `.cache/http/`
(one JSON file per URL; secrets such as API keys are redacted before caching). `wikidata.py` is the shared
Wikidata layer (SPARQL, label languages, units to centimetres). The cache does not expire yet: keeping the
catalog current (re-reading only pages whose revision changed) is designed but not built yet.

## AI jobs (optional)

`ai/` can send triage and description jobs to the Claude Message Batches API (`jobs.py` builds requests and
turns answers into `llm` findings; `batch.py` submits, tracks and collects, logging to `data/ai/batches.json`).
Dry run unless `--submit`; the API key lives in the git-ignored `.env`. Most triage is now done in working
sessions instead and recorded as findings files.

## Configuration

`collections/<id>.toml` describes a collection (`kind`: movement, exhibition or museum; name, title,
description, `title_langs`) and its artists (Wikidata id, Commons category, `discover`, `wikipedia_lists`,
`catalogues`). `collections/<id>/` holds that collection's `findings/`, `journeys/` and `sources/`
(reference documents, not committed). `config.py` reads them. Adding a movement or an artist is a new
entry there, not new code.

## Tests

`pytest` runs the suite in `tests/` (one file per area). Tests use fake HTTP sessions and small fixtures;
none touch the network. Every rule that accepts something automatically has a test, including that nothing
can set `confirmed`, and a wrong decision found in review becomes a new test.

## Repository layout

```
collections/          collection configs (*.toml) and their findings, journeys, sources
data/                 catalog/ (one file per artist) and the other generated data (committed: the history of the catalog)
docs/                 this document
src/raisonne/       the package (pipeline, explorer template, review app)
tests/                the test suite
site/, site-public/   built explorers (not committed)
.cache/               API response cache (not committed)
```

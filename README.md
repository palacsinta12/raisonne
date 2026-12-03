# Raisonné

A catalog of artists' complete works, linked to the best legitimate high-resolution images of them, and an
explorer to look at those works up close: deep zoom, timelines, maps, journeys and each work's history.

It started with the Catalan painter Joaquim Mir, grew to the whole of Catalan Modernisme, and now adds
other movements one at a time: Post-Impressionism (Van Gogh, Toulouse-Lautrec, Seurat, Cézanne, Gauguin,
Signac, Bernard) and Impressionism (Monet, Sisley, Caillebotte, Pissarro, and more to come).

**The catalog stores metadata and links only, never copies of images.** Images are shown from their
sources (Wikimedia Commons, Europeana), with their licenses and credits exactly as the sources state them.
Corrections, missing works and takedown requests: [open an issue](https://github.com/palacsinta12/raisonne/issues).

## What it does

- **Finds every work of an artist** through official APIs (Wikidata, Wikimedia Commons, Europeana) and
  Wikipedia's lists of paintings, and measures completeness against the artist's catalogue raisonné
  (Van Gogh's JH, Monet's Wildenstein, Sisley's Daulte...): which numbers are held, which are missing.
- **Merges duplicates and matches records** with near-certain rules only; everything else waits for review.
- **Keeps where every value came from.** Each field records its source and when it was read, and each
  record has a status: `auto_accepted`, `needs_review` or `confirmed`. Only a person can confirm.
- **Checks itself.** A fact check flags impossible dates, sizes in the wrong unit, one image on two
  painters, possible duplicates. Impossible dates are corrected from another source when exactly one
  possible value exists.
- **Gives back.** Every inaccuracy found in a source is stored, addressed to where it lives (a Wikidata
  item, a Wikipedia list, a Commons file), with evidence, ready to be submitted by hand
  (`data/contributions.json`). Nothing edits any site automatically.
- **Builds an explorer**: a static site with a wall of works, painter pages, a timeline, a map of where
  works were painted and where they hang now, guided journeys, and a deep-zoom viewer showing each work's
  facts, history (owners, collections, exhibitions) and every available image version, a download button
  (the file comes straight from its source, with its license) and a full-screen slideshow of any view.

## Quick start

Requires conda (or any Python 3.12 environment).

```
conda env create -f environment.yml
conda activate modernisme
pytest                                  # the test suite
python -m raisonne update             # the whole pipeline (slow the first time: it fills .cache/)
python -m raisonne site               # rebuild the explorer only
```

Then open `site/index.html` in a browser. No server is needed.

Other commands:

```
python -m raisonne <step>             # seed | discover --artist NAME | apply-findings | match | images |
                                        #   commons-data | enrich | places | check | contribute | gaps | site
python -m raisonne update --skip discover images      # leave steps out
python -m raisonne update --from enrich                # resume a stopped run at a step
python -m raisonne report [-v]        # catalog summary
python -m raisonne site --public      # the publishable edition -> site-public/ (see below)
python -m raisonne.review_server      # local review app: decide what the pipeline could not
python -m raisonne screensaver        # Windows: site/Raisonné.scr (right-click, Install)
```

## Adding an artist or a movement

Collections live in `collections/*.toml`. A new artist or movement is configuration, not code:

```toml
[[artists]]
name = "Gustave Caillebotte"
wikidata_id = "Q295144"
discover = true
wikipedia_lists = [{ page = "List of paintings by Gustave Caillebotte", code = "B" }]
catalogues = [ { code = "B", wikidata_id = "Q113997009" } ]   # Berhaut 1994
```

Then `python -m raisonne discover --artist "Gustave Caillebotte"` and `python -m raisonne update --skip discover`.
A new Wikipedia list layout may need the list reader (`src/raisonne/discover/wikipedia_list.py`) to learn it.

## Two editions of the explorer

- `site/` (private): every image, research and fact-check notes. For the owner; never published.
- `site-public/` (`site --public`): the only build that may be published. Works whose artist died less than
  80 years ago, or whose copyright a source notes, are shown without images; internal notes are left out;
  a credits page lists every image with its author, credit and license.

## Sources and etiquette

Official APIs first (Wikidata, Wikimedia Commons, Europeana, Wikipedia), with a descriptive User-Agent,
per-host rate limits, a response cache in `.cache/`, and `robots.txt` respected. Museum websites are
linked, never scraped; a museum site is read only after it has been approved as a source and its terms and
`robots.txt` allow it. Licenses are recorded verbatim; nothing is called public domain on our own judgment.

## Documentation

- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): how the system works: pipeline, data model, decisions,
  dates, fact checking, images and the explorer.

## Licence

Code: MIT (see [LICENSE](LICENSE)). Data written by the project (`data/*.json`, `collections/`): CC BY-SA 4.0,
because parts are read from Wikipedia; most facts come from Wikidata (CC0). Images are not part of the
repository: each keeps the license its source states, recorded with it and shown in the explorer.

## Status

December 2026: about 18,600 works across three movements (Catalan Modernisme, Post-Impressionism,
Impressionism), about 15,800 with an image. Work in progress; next come more Impressionists, then Modernisme
architecture and decorative arts.

"""Pipeline CLI.

    python -m raisonne update    # the whole pipeline: seed, discover, apply-findings, match, images,
                                   #   enrich, gaps, site (--skip discover ... to leave steps out)
    python -m raisonne seed      # load each exhibition's seed CSV into the catalog
    python -m raisonne discover --artist "Joaquim Mir"   # all works by an artist (collections/*.toml)
    python -m raisonne match     # match records to Wikidata
    python -m raisonne images    # Commons image candidates for matched records
    python -m raisonne apply-findings  # merge data/web_findings.json (web search results)
    python -m raisonne gaps      # write data/gaps.json: what still needs searching
    python -m raisonne report    # counts by status and quality tier
    python -m raisonne enrich    # artist profiles + work descriptions/history (Wikidata, Wikipedia)
    python -m raisonne commons-data  # Commons structured data and captions for Commons-only records
    python -m raisonne check     # fact-checking pass -> data/factcheck.json (strong findings: needs_review)
    python -m raisonne places    # map places from Wikidata -> data/places.json
    python -m raisonne site      # build the explorer into site/ (open site/index.html)
    python -m raisonne ai triage|describe [--pilot N] [--submit]   # AI batch jobs (dry run by default)
    python -m raisonne ai status | ai collect BATCH_ID | ai collect '*'
    python -m raisonne.review ID # owner-only confirmation
"""
from __future__ import annotations

import argparse
import sys
import time
from collections import Counter

import json

from . import catalog, findings, links, wikidata
from .discover import commons_artist, europeana, vgm, wikidata_artist, wikipedia_list
from .discover.seed_csv import load_seed
from .http import Http
from .images import commons
from .images.tiers import best, tier
from .match import catalogue_numbers_agree, match_work
from .model import NO_SOURCE, Status


def cmd_discover(http: Http, artist: str) -> None:
    info = wikidata.load_artist_info().get(artist)
    if info is None:
        raise SystemExit(f"{artist!r} is in no collection; add it to a collections/*.toml file first")
    collection = info["home"]
    works = catalog.load()
    before = len(works)
    cands = wikidata.works_by_artist(http, info["wikidata_id"])
    nums = wikidata.catalogue_numbers(http, info["wikidata_id"], info.get("catalogues", []))
    for c in cands:
        c["catalogue_numbers"] = nums.get(c["wikidata_id"], {})
        catalog.merge(works, wikidata_artist.record_from_candidate(artist, c, collection))
    print(f"wikidata: {len(cands)} works")
    dup = wikidata_artist.duplicate_notes(cands)
    for qid, note in dup.items():
        w = works.get(f"wd-{qid}") or next((x for x in works.values() if x.wikidata_id == qid), None)
        if w is not None and note not in w.notes:
            w.notes.append(note)
    print(f"wikidata: {len(dup)} items share an inventory number with another item")
    if info.get("commons_category"):
        extra = commons_artist.discover(http, artist, info["commons_category"], cands, collection)
        for w in extra:
            catalog.merge(works, w)
        print(f"commons without wikidata item: {len(extra)} records")
    from . import config
    if "europeana" in config.get(collection).sources:   # a collection lists the sources it uses
        eu = europeana.discover(http, artist, collection, wikidata.artist_names(http, info["wikidata_id"]))
        for w in eu:
            catalog.merge(works, w)
        print(f"europeana: {len(eu)} records")
    if info.get("wikipedia_lists"):   # rows with catalogue numbers no record holds yet (web, needs_review)
        codes = [c["code"] for c in info.get("catalogues", [])]
        wl = wikipedia_list.discover(http, artist, info["wikipedia_lists"], codes, works, collection)
        for w in wl:
            catalog.merge(works, w)
        print(f"wikipedia lists: {len(wl)} records with new catalogue numbers")
    if "vangoghmuseum" in info.get("museum_sources", []):   # F/JH numbers from the museum's object pages
        vg, numbered = vgm.discover(http, works, collection)
        for w in vg:
            catalog.merge(works, w)
        print(f"van gogh museum: {numbered} records given F/JH numbers, {len(vg)} new records")
    dedupe(http, works)
    catalog.save(works)
    print(f"catalog: {before} -> {len(works)} records")


def dedupe(http: Http, works: dict) -> None:
    """One record per object: duplicate Wikidata items, then Commons files already on a record."""
    artists = wikidata.load_artists()
    for artist in {w.artist for w in works.values() if w.artist in artists}:
        groups = wikidata_artist.duplicate_groups(wikidata.works_by_artist(http, artists[artist]))
        for removed, kept in catalog.fold_duplicate_items(works, groups):
            print(f"merged duplicate item {removed} into {kept}")
        left = [g for g in groups if g["conflict"]]
        for g in left:
            print(f"duplicate items with conflicting size/year left for review: {', '.join(g['qids'])}")
    for removed, kept in catalog.fold_same_file(works):
        print(f"merged {removed} into {kept} (same Commons file)")


def cmd_enrich(http: Http) -> None:
    from . import enrich
    works = catalog.load()
    n = enrich.enrich_works(http, works)
    t = enrich.enrich_titles(http, works)   # all-language titles; display title in the collection's languages
    catalog.save(works)
    print(f"works enriched: {n}; titles updated: {t}")
    profiles = enrich.artist_profiles(http, wikidata.load_artists())
    enrich.save_profiles(profiles)
    print(f"artist profiles: {len(profiles)} ({sum(1 for p in profiles.values() if p.get('bio'))} with a bio)")


def cmd_commons_data(http: Http) -> None:
    from . import commons_data
    works = catalog.load()
    todo = [w for w in works.values() if commons_data.page_id(w) and not w.excluded]
    log = commons_data.apply(works, commons_data.file_entities(http, todo))
    from . import dates, enrich
    log["artwork dates"] = commons_data.artwork_dates(http, works, dates.life_of(enrich.load_profiles()))
    catalog.save(works)
    print(f"commons data: {log}")


def cmd_check(http: Http) -> None:
    from . import enrich, factcheck, places as places_mod
    works, profiles = catalog.load(), enrich.load_profiles()
    pd = places_mod.load()
    from . import dates
    print(f"dates: {dates.apply(works, dates.life_of(profiles))}")   # before the fact check (SPEC: Dates)
    found = factcheck.check_works(works, profiles, pd.get("titles"))
    n = factcheck.apply(works, found)
    catalog.save(works)
    # Wikipedia lead sentences (en, ca) for each painter, to compare their years with Wikidata's
    artists = wikidata.load_artists()
    ents = enrich._get_entities(http, list(artists.values()), "labels|descriptions|claims|sitelinks")
    leads = {}
    for name, qid in artists.items():
        links = ents.get(qid, {}).get("sitelinks", {})
        for lang in ("en", "ca"):
            if f"{lang}wiki" in links:
                s = enrich.wikipedia_summary(http, links[f"{lang}wiki"]["title"], lang)
                if s:
                    leads.setdefault(name, {})[lang] = s["text"]
    names = {p["id"]: (p["name"], p["lat"], p["lon"]) for p in pd.get("places", [])}
    claims = {}
    for name, rows in pd.get("artists", {}).items():
        for r in rows:
            if r["kind"] in ("born", "died"):
                claims.setdefault(name, {}).setdefault(r["kind"], [])
                if names.get(r["place"]) not in claims[name][r["kind"]]:
                    claims[name][r["kind"]].append(names.get(r["place"]))
    art = factcheck.check_artists({n: p for n, p in profiles.items() if n in artists}, leads, claims)
    src = catalog.ROOT / "data" / "factcheck_sources.json"
    extra = json.loads(src.read_text(encoding="utf-8"))["entries"] if src.exists() else []
    factcheck.save(found, art, extra)
    strong = sum(f["severity"] == "strong" for f in found)
    print(f"fact check: {len(found)} findings on works ({strong} strong -> needs_review), "
          f"{len(art)} about painters, {len(extra)} from reading sources; {n} records noted")


def cmd_places(http: Http) -> None:
    from . import places
    data = places.build(http, catalog.load(), wikidata.load_artists())
    places.save(data)
    print(f"places: {len(data['places'])} ({data['stats']})")


def cmd_site(http: Http, public: bool = False) -> None:
    """The private explorer (site/, every image), or with --public the publishable edition (site-public/)."""
    from . import site
    out = site.build(site.PUBLIC_OUT if public else site.OUT, public=public)
    print(f"explorer{' (public edition)' if public else ''}: {out['works']} works ({out['with_image']} with an image), "
          f"{out['journeys']} journeys, collections {', '.join(out['collections'])} -> {out['path']}")
    for artist, (n, until) in sorted(out.get("withheld", {}).items()):
        print(f"  images withheld (copyright): {artist}, {n} works" + (f", until {until}" if until else ", death year unknown or a copyright note"))
    for p in out["problems"]:
        print(f"  journey problem: {p}")


def cmd_ai(args) -> None:
    from .ai import batch, jobs
    if args.ai_cmd == "status":
        for e in batch.status():
            print(f"{e['id']}  {e['job']:8} {e['status']:10} {e['requests']:4} requests  est ${e['estimate_usd']}"
                  + (f"  cost ${e['cost_usd']}" if "cost_usd" in e else "") + (f"  {e.get('counts')}" if e.get("counts") else ""))
        if not batch.api_key():
            print("(no ANTHROPIC_API_KEY: showing the local log only)")
        return
    if args.ai_cmd == "collect":
        if args.batch_id in ("*", "all"):
            done = batch.collect_pending()
            if not done:
                print("nothing to collect: no ended batch is waiting (see ai status)")
                return
        else:
            done = [batch.collect(args.batch_id)]
        for e in done:
            print(f"{e['id']} ({e['job']}): findings: {e['findings_file']}  usage: {e['usage']}  cost: ${e['cost_usd']}")
            if e.get("eval"):
                print(f"  agreement with earlier decisions: {e['eval']['agree']} agree, {len(e['eval']['disagree'])} differ")
                for d in e["eval"]["disagree"]:
                    print("    ", d)
            for err in e["errors"]:
                print("  error:", err)
        if len(done) > 1:
            print(f"collected {len(done)} batches, total cost ${round(sum(e['cost_usd'] for e in done), 4)}"
                  f" (estimated ${round(sum(e['estimate_usd'] for e in done), 3)})")
        print("next: python -m raisonne apply-findings && python -m raisonne match && python -m raisonne site")
        return
    model = args.model
    if model not in jobs.PRICES:
        raise SystemExit(f"unknown model {model!r}; one of {', '.join(jobs.PRICES)}")
    path, reqs, est = batch.dry_run(args.ai_cmd, args.pilot, model, getattr(args, "images", False),
                                    getattr(args, "eval", False))
    print(f"{args.ai_cmd}: {est['requests']} requests -> {path.name}")
    print(f"  input tokens {est['input_tokens']:,} ({est['token_count']}), output ~{est['output_tokens_est']:,}")
    print(f"  estimated cost with the Batch API ({model}): ${est['usd']} (${est['usd_per_request']} per request)")
    if not args.submit:
        print("  dry run: nothing sent. Add --submit to send this batch.")
        return
    if not batch.api_key():
        raise SystemExit("no ANTHROPIC_API_KEY in the environment or .env; nothing sent")
    print(f"  submitted batch(es) {', '.join(batch.submit(args.ai_cmd, path, reqs, model, est))}; check with: python -m raisonne ai status")


def cmd_seed(http: Http) -> None:
    from . import config
    works = catalog.load()
    for c in config.load_collections():
        if c.seed_csv:
            for w in load_seed(config.ROOT / c.seed_csv, c.id):
                catalog.merge(works, w)
    catalog.save(works)
    print(f"{len(works)} records")


UPDATE_STEPS = ("seed", "discover", "apply-findings", "match", "images", "commons-data", "enrich", "places", "check", "contribute", "gaps", "site")


def cmd_update(http: Http, skip: list[str] | None = None, start: str | None = None) -> None:
    """The whole pipeline in the right order, for every collection and every discovering artist.
    `start` resumes a stopped run at that step: each step saves when it ends, and every network answer is
    cached, so the earlier steps need not run again."""
    from . import config
    skip = set(skip or []) | set(UPDATE_STEPS[:UPDATE_STEPS.index(start)] if start else [])
    steps = {"seed": cmd_seed, "apply-findings": cmd_apply_findings, "match": cmd_match, "images": cmd_images,
             "enrich": cmd_enrich, "gaps": cmd_gaps, "places": cmd_places, "check": cmd_check, "commons-data": cmd_commons_data, "site": cmd_site,
             "contribute": cmd_contribute}
    for step in UPDATE_STEPS:
        if step in skip:
            print(f"== {step}: skipped")
            continue
        print(f"== {step} (resume from here: update --from {step})")
        t0 = time.monotonic()
        if step == "discover":
            for name, info in config.artists().items():
                if info["discover"]:
                    print(f"-- {name}")
                    cmd_discover(http, name)
        else:
            steps[step](http)
        print(f"== {step} done in {time.monotonic() - t0:.0f} s")


def cmd_match(http: Http) -> None:
    works = catalog.load()
    artists = wikidata.load_artists()
    dedupe(http, works)
    # Items folded into another record (duplicates) are not separate candidates any more.
    merged = {m.removeprefix("wd-") for w in works.values() for m in w.merged_from if m.startswith("wd-")}
    cache: dict[str, list[dict]] = {}
    for w in list(works.values()):
        if w.status is Status.CONFIRMED or w.artist not in artists or w.id.startswith("wd-"):
            continue
        if (w.suggestion or {}).get("applied") == "auto":
            continue   # already decided (an applied llm suggestion): matching must not reopen or merge it
        qid = artists[w.artist]
        if qid not in cache:
            cache[qid] = [c for c in wikidata.works_by_artist(http, qid) if c["wikidata_id"] not in merged]
        # never a candidate: an excluded item (a series, not a work) or one whose numbers differ from this record's
        match_work(w, [c for c in cache[qid] if catalogue_numbers_agree(w, works.get(f"wd-{c['wikidata_id']}"))
                       and not getattr(works.get(f"wd-{c['wikidata_id']}"), "excluded", None)])
        top = w.match_candidates[0] if w.match_candidates else None
        print(f"{w.id:8} {w.status.value:14} {w.wikidata_id or '-':11} "
              f"top={top['wikidata_id'] + ' ' + str(top['score']) if top else '-'}")
    for removed, kept in catalog.consolidate(works):
        print(f"merged {removed} into {kept}")
    catalog.save(works)


def cmd_images(http: Http) -> None:
    works = catalog.load()
    artists = wikidata.load_artists()
    needed = {artists[w.artist] for w in works.values() if w.wikidata_id and w.artist in artists}
    by_qid: dict[str, dict] = {}
    for qid in needed:
        for c in wikidata.works_by_artist(http, qid):  # served from cache after `match`
            by_qid[c["wikidata_id"]] = c
    searched = 0
    for w in works.values():
        if not w.wikidata_id or w.wikidata_id not in by_qid:
            continue
        cand = by_qid[w.wikidata_id]
        imgs = commons.images_for_files(http, cand["images"]) if cand["images"] else []
        if cand["commons_category"]:
            imgs += commons.images_in_category(http, cand["commons_category"])
        for img in imgs:
            w.add_image(img)
        b = best(w.images)
        if w.status is not Status.CONFIRMED and w.artist and (b is None or tier(b) == "basic"):
            found = [img for inv in cand["inventory"]
                     for img in commons.search_by_inventory(http, inv, w.artist) if w.add_image(img)]
            if found:
                searched += 1
                note = ("Commons search by inventory number found image(s) not linked from Wikidata; "
                        "check they show this work: " + ", ".join(i.source_page or i.url for i in found))
                if note not in w.notes:
                    w.notes.append(note)  # reviewer hint; inventory + artist name is strong enough to keep status
        if w.images and w.image_note == NO_SOURCE and w.status is not Status.CONFIRMED:
            w.set("image_note", None, "commons")
    page_links = links.links_for(http, [w.wikidata_id for w in works.values() if w.wikidata_id])
    for w in works.values():
        for link in page_links.get(w.wikidata_id, []):
            w.add_link(link)
    print(f"commons inventory search: images added to {searched} records")
    print(f"commons credits (author, credit line) filled: {commons.fill_credits(http, works.values())} images")
    print(f"lender/other page links: {sum(len(v) for v in page_links.values())}")
    from . import config
    print(f"catalogue raisonné page links added: {links.catalogue_links(works.values(), config.artists())}")
    for w in works.values():
        if not w.images and not w.image_note and w.wikidata_id and w.status is not Status.CONFIRMED:
            w.set("image_note", NO_SOURCE, "commons")
    print(report_line(works))
    catalog.save(works)


def report_line(works) -> str:
    tiers = Counter((tier(best(w.images)) if best(w.images) else "none") for w in works.values())
    return f"best image tier: {dict(tiers)}"


def cmd_apply_findings(http: Http) -> None:
    works = catalog.load()
    for line in findings.apply(works, findings.load()):
        print(line)
    catalog.save(works)


def cmd_screensaver(http: Http) -> None:
    """The Windows screensaver, next to the private explorer (SPEC: Screensaver)."""
    from . import screensaver, site
    out = screensaver.build(site.OUT)
    print(f"screensaver: {out}")
    print("  Right-click it and choose Install (keep it in the explorer's folder, next to index.html).")
    print(f"  Settings in Windows' screensaver dialog opens '{out.with_suffix('.ini').name}' (written on first use).")


def cmd_contribute(http: Http) -> None:
    """Inaccuracies in our sources, kept for submitting back: data/contributions.json (SPEC: Contributing back)."""
    from . import contribute, factcheck
    from . import config
    works = catalog.load()
    found = contribute.collect(works, factcheck.load()) + contribute.number_disagreements(http, works, config.artists())
    items = contribute.merge(found, contribute.load())
    contribute.save(items)
    print(f"contributions: {contribute.summary(items)}")


def cmd_gaps(http: Http) -> None:
    g = findings.gaps(catalog.load())
    path = catalog.ROOT / "data" / "gaps.json"
    path.write_text(json.dumps({"gaps": g}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"{len(g)} gaps ({sum(x['exhibition'] for x in g)} exhibition works) -> {path.name}")
    from . import config, coverage
    cov = coverage.build(catalog.load(), config.artists())
    cpath = catalog.ROOT / "data" / "coverage.json"
    cpath.write_text(json.dumps(cov, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for line in coverage.summary(cov):
        print(line)


def cmd_report(http: Http, verbose: bool = False) -> None:
    works = catalog.load()
    print("records:", len(works))
    print("status:", dict(Counter(w.status.value for w in works.values())))
    print("collections:", dict(Counter(c for w in works.values() for c in w.collections)))
    print(report_line(works))
    if not verbose:
        return
    for w in sorted(works.values(), key=lambda w: w.id):
        b = best(w.images)
        print(f"{w.id:8} {w.status.value:14} {w.wikidata_id or '-':11} "
              f"{(tier(b) or '-') if b else '-':9} {w.artist} - {w.title_de or w.title_original}")


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="python -m raisonne", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    for name in ("seed", "match", "images", "apply-findings", "gaps", "enrich", "places", "check", "commons-data", "contribute", "screensaver"):
        sub.add_parser(name)
    sub.add_parser("site", help="build the private explorer (site/)").add_argument(
        "--public", action="store_true", help="build the publishable edition instead (site-public/, copyright gate)")
    sub.add_parser("discover").add_argument("--artist", required=True)
    sub.add_parser("report").add_argument("-v", "--verbose", action="store_true")
    up = sub.add_parser("update", help="run the whole pipeline: " + " -> ".join(UPDATE_STEPS))
    up.add_argument("--from", dest="start", choices=UPDATE_STEPS, help="resume a stopped run at this step")
    up.add_argument("--skip", nargs="*", default=[], choices=UPDATE_STEPS, help="steps to leave out (e.g. discover)")
    ai = sub.add_parser("ai", help="AI jobs via the Claude Message Batches API (dry run unless --submit)")
    ai_sub = ai.add_subparsers(dest="ai_cmd", required=True)
    for name in ("triage", "describe"):
        j = ai_sub.add_parser(name)
        j.add_argument("--pilot", type=int, help="only this many requests")
        j.add_argument("--model", default="claude-opus-5-5")
        j.add_argument("--submit", action="store_true", help="send the batch (costs money)")
        if name == "triage":
            j.add_argument("--images", action="store_true", help="send the record's and the top candidates' images")
            j.add_argument("--eval", action="store_true", help="include records already decided, to measure agreement")
    ai_sub.add_parser("status")
    ai_sub.add_parser("collect").add_argument("batch_id", help="a batch id, or * / all for every ended batch not yet collected")
    args = p.parse_args(argv)
    sys.stdout.reconfigure(line_buffering=True)  # progress shows as it happens, also when written to a log file
    if args.cmd == "ai":
        cmd_ai(args)
        return 0
    http = Http()
    if args.cmd == "update":
        cmd_update(http, args.skip, args.start)
    elif args.cmd == "discover":
        cmd_discover(http, args.artist)
    elif args.cmd == "report":
        cmd_report(http, args.verbose)
    elif args.cmd == "site":
        cmd_site(http, args.public)
    else:
        {"seed": cmd_seed, "match": cmd_match, "images": cmd_images,
         "apply-findings": cmd_apply_findings, "gaps": cmd_gaps, "enrich": cmd_enrich,
         "places": cmd_places, "check": cmd_check, "commons-data": cmd_commons_data, "site": cmd_site,
         "contribute": cmd_contribute, "screensaver": cmd_screensaver}[args.cmd](http)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

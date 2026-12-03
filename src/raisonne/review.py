"""Manual review: the ONLY place a record becomes `confirmed`. Run by the owner in a terminal:

    python -m raisonne.review ID                  show the record, its candidates and images
    python -m raisonne.review ID --candidate N    take Wikidata candidate N as the match, then confirm
    python -m raisonne.review ID --no-match       record that no Wikidata item exists, then confirm
    python -m raisonne.review ID --confirm        confirm the record as it is

Confirming asks you to type 'yes'. After choosing a candidate, run `python -m raisonne images`.
"""
from __future__ import annotations

import argparse
import sys

from . import catalog
from .images.tiers import tier
from . import suggestions
from .model import Status, Work, now_iso


def show(work: Work) -> None:
    print(f"{work.id}  [{work.status.value}]  {work.artist} - {work.title_de or work.title_original}")
    print(f"  year {work.year}  dims {work.dimensions_cm}  lender {work.lender}")
    print(f"  wikidata {work.wikidata_id or '-'}  collections {', '.join(work.collections)}")
    for n, c in enumerate(work.match_candidates, 1):
        label = next(iter(c["labels"].values()), "?")
        print(f"  candidate {n}: {c['wikidata_id']}  score {c['score']}  {label}")
        print(f"      {', '.join(c['reasons'])}  https://www.wikidata.org/wiki/{c['wikidata_id']}")
    for img in sorted(work.images, key=lambda i: -max(i.width_px or 0, i.height_px or 0)):
        print(f"  image {img.width_px}x{img.height_px} {tier(img) or '-':9} {img.license_text} "
              f"({img.via})\n      {img.source_page or img.url}")
    for link in work.links:
        print(f"  link ({link['kind']}): {link['url']}")
    for note in work.notes:
        print(f"  NOTE: {note}")
    if work.image_note:
        print(f"  note: {work.image_note}")


def choose_candidate(work: Work, n: int) -> None:
    if not 1 <= n <= len(work.match_candidates):
        raise ValueError(f"{work.id} has {len(work.match_candidates)} candidates")
    work.set("wikidata_id", work.match_candidates[n - 1]["wikidata_id"], "human")


def choose_no_match(work: Work) -> None:
    work.set("wikidata_id", None, "human")


class DecisionError(ValueError):
    pass


def apply_decision(work: Work, decision: dict) -> str:
    """One reviewer action from the review page. Returns a short log line.

    actions: candidate (n) | no_match | confirm (answer must be 'yes') | exclude (reason)
             | include | remove_from_exhibition | note (text) | reopen (reason, answer 'yes')
             | accept_suggestion | reject_suggestion
    """
    action = decision.get("action")
    if action == "reopen":
        if work.status is not Status.CONFIRMED:
            raise DecisionError(f"{work.id} is not confirmed")
        reason = str(decision.get("reason", "")).strip()
        if not reason or str(decision.get("answer", "")) != "yes":
            raise DecisionError("reopen needs a reason and answer 'yes'")
        work.status = Status.NEEDS_REVIEW  # deliberate: a person withdraws their own confirmation
        work.provenance["status"] = {"source": "human", "checked_at": now_iso()}
        work.notes.append(f"owner: reopened: {reason} [{now_iso()}]")
        return f"{work.id}: reopened"
    if work.status is Status.CONFIRMED and action not in {"note"}:
        raise DecisionError(f"{work.id} is confirmed; only notes can be added (or reopen it)")
    if action in {"accept_suggestion", "reject_suggestion"}:
        s = work.suggestion
        if not s or (s.get("applied") and action == "accept_suggestion"):
            raise DecisionError(f"{work.id} has no open suggestion")
        what = suggestions.describe(s)
        if action == "reject_suggestion":
            work.suggestion = None
            if s.get("applied") == "auto":  # undo an automatically applied suggestion
                if s["kind"] == "not_a_work" and work.provenance.get("excluded", {}).get("source") == "llm":
                    work.excluded = None
                    work.provenance.pop("excluded", None)
                if s["kind"] == "same_as" and work.provenance.get("wikidata_id", {}).get("source") == "llm":
                    work.wikidata_id = None
                    work.provenance.pop("wikidata_id", None)
                work.set_status(Status.NEEDS_REVIEW)
            work.notes.append(f"owner: rejected suggestion ({what}) [{now_iso()}]")
            return f"{work.id}: suggestion rejected"
        work.suggestion = None
        work.notes.append(f"owner: accepted suggestion ({what}) [{now_iso()}]")
        suggestions.apply(work, s, "human")
        if s["kind"] == "same_as":  # folded into that item's record by catalog.consolidate()
            return f"{work.id}: same as {s['wikidata_id']}"
        if s["kind"] == "not_a_work":
            return f"{work.id}: excluded"
        confirm(work, "yes")
        return f"{work.id}: kept as its own work and confirmed"
    if action == "candidate":
        try:
            choose_candidate(work, int(decision["n"]))
        except (KeyError, ValueError) as e:
            raise DecisionError(str(e)) from e
        return f"{work.id}: match -> {work.wikidata_id}"
    if action == "no_match":
        choose_no_match(work)
        return f"{work.id}: no wikidata match"
    if action == "confirm":
        if work.excluded:
            raise DecisionError(f"{work.id} is excluded; include it before confirming")
        if not confirm(work, str(decision.get("answer", ""))):
            raise DecisionError("confirmation needs answer 'yes'")
        return f"{work.id}: confirmed"
    if action == "exclude":
        reason = str(decision.get("reason", "")).strip()
        if not reason:
            raise DecisionError("exclude needs a reason")
        work.set("excluded", reason, "human")
        return f"{work.id}: excluded ({reason})"
    if action == "include":
        work.set("excluded", None, "human")
        return f"{work.id}: included"
    if action == "remove_from_exhibition":
        exhibition = work.exhibited_in
        work.set("exhibited_in", None, "human")
        if exhibition in work.collections:
            work.collections.remove(exhibition)
        return f"{work.id}: removed from exhibition"
    if action == "note":
        text = str(decision.get("text", "")).strip()
        if not text:
            raise DecisionError("empty note")
        work.notes.append(f"owner: {text} [{now_iso()}]")
        return f"{work.id}: note added"
    raise DecisionError(f"unknown action {action!r}")


def confirm(work: Work, reviewer_answer: str) -> bool:
    if reviewer_answer.strip().lower() != "yes":
        return False
    work.status = Status.CONFIRMED  # deliberate: the single human-gated assignment
    work.provenance["status"] = {"source": "human", "checked_at": now_iso()}
    return True


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="python -m raisonne.review", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("id")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--candidate", type=int, metavar="N")
    g.add_argument("--no-match", action="store_true")
    g.add_argument("--confirm", action="store_true")
    args = p.parse_args(argv)

    works = catalog.load()
    work = works.get(args.id)
    if work is None:
        print(f"no record {args.id!r}")
        return 1
    show(work)
    if not (args.candidate or args.no_match or args.confirm):
        return 0
    if work.status is Status.CONFIRMED:
        print("already confirmed")
        return 1
    if not sys.stdin.isatty():
        print("refusing: confirmation needs an interactive terminal")
        return 1
    if args.candidate:
        choose_candidate(work, args.candidate)
        print(f"match -> {work.wikidata_id}")
    elif args.no_match:
        choose_no_match(work)
        print("match -> none")
    if confirm(work, input(f"Confirm {work.id}? Type 'yes': ")):
        catalog.save(works)
        print("confirmed")
        return 0
    print("not confirmed; nothing saved")
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

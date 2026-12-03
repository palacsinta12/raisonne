"""Make the public repository: a fresh git repository holding one commit of the current committed files.

    python tools/snapshot.py DEST [--author "Name <email>"] [--message "..."]

Copies the files committed at HEAD (never git-ignored or uncommitted ones: `.env`, `.cache/`, `site/`,
`site-public/`, catalogue PDFs) into DEST, which must not exist, leaves out the private files (PRIVATE),
rewrites the lines that refer to them (PUBLIC_EDITS), and commits once there. This repository's history
is not copied (SPEC: Publishing the repository). `--author` sets the commit's author and committer (use
GitHub's noreply address); without it, the identity in your git config is used.
Nothing is pushed: create the GitHub repository yourself, then in DEST run
`git remote add origin <url>` and `git push -u origin main`.
"""
from __future__ import annotations

import argparse
import io
import re
import subprocess
import sys
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# Kept private (owner, 2026-12-03): the specification with its dated decision record, and the rules for Claude Code.
PRIVATE = ("SPEC.md", "CLAUDE.md")

# The public copy's wording where a file refers to the private ones. Every `old` must be found, so a
# changed sentence stops the snapshot instead of leaving a dead link.
PUBLIC_EDITS = {
    "README.md": [
        ("- [SPEC.md](SPEC.md): the specification and the project's running record: every decision, with its date.\n", ""),
        ("- [CLAUDE.md](CLAUDE.md): the standing rules for working on the project with Claude Code.\n", ""),
        ("Work in progress; see SPEC.md for milestones and what comes next\n"
         "(more Impressionists, then Modernisme architecture and decorative arts).",
         "Work in progress; next come more Impressionists, then Modernisme\n"
         "architecture and decorative arts."),
    ],
    "docs/ARCHITECTURE.md": [
        ("How Raisonné works. [SPEC.md](../SPEC.md) is the source of truth for *what* to build and why;\n"
         "this document explains *how* the code is put together.",
         "How Raisonné works: how the code is put together."),
        ("is designed in SPEC and not built.", "is designed but not built yet."),
        ("SPEC.md, CLAUDE.md    specification and decision record; rules for working with Claude Code\n", ""),
    ],
}


def public_copy(dest: Path) -> None:
    """Remove the private files from `dest` and apply PUBLIC_EDITS; fail if any edit no longer applies
    or a Markdown file still links to a private one."""
    for name in PRIVATE:
        (dest / name).unlink(missing_ok=True)
    for name, edits in PUBLIC_EDITS.items():
        path = dest / name
        text = path.read_text(encoding="utf-8").replace("\r\n", "\n")
        for old, new in edits:
            if old not in text:
                raise SystemExit(f"{name}: text to rewrite not found, update PUBLIC_EDITS: {old[:60]!r}")
            text = text.replace(old, new)
        path.write_text(text, encoding="utf-8", newline="\n")
    for path in dest.rglob("*.md"):
        text = path.read_text(encoding="utf-8")
        for name in PRIVATE:
            if f"({name})" in text or f"(../{name})" in text:
                raise SystemExit(f"{path.relative_to(dest)} still links to {name}")


def git(*args: str, cwd: Path = ROOT) -> bytes:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True).stdout


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("dest", type=Path)
    p.add_argument("--message", default="Public snapshot")
    p.add_argument("--author", help="\"Name <email>\" for the commit, e.g. GitHub's noreply address")
    args = p.parse_args(argv)
    dest = args.dest.resolve()
    if dest.exists():
        sys.exit(f"{dest} already exists; give a new folder")
    if dest.is_relative_to(ROOT):
        sys.exit("give a folder outside this repository")
    who: list[str] = []
    if args.author:
        m = re.fullmatch(r"\s*(.+?)\s*<([^<>\s]+@[^<>\s]+)>\s*", args.author)
        if not m:
            sys.exit('--author must look like "Name <email>"')
        who = ["-c", f"user.name={m[1]}", "-c", f"user.email={m[2]}"]
    if git("status", "--porcelain", "--untracked-files=no").strip():
        print("note: uncommitted changes are not included (the snapshot is HEAD)")

    head = git("rev-parse", "--short", "HEAD").decode().strip()
    dest.mkdir(parents=True)
    with tarfile.open(fileobj=io.BytesIO(git("archive", "--format=tar", "HEAD"))) as tar:
        tar.extractall(dest, filter="data")
    public_copy(dest)
    git("init", "-q", "-b", "main", cwd=dest)
    git("add", "-A", cwd=dest)
    git(*who, "commit", "-q", "-m", args.message, cwd=dest)
    files = len(git("ls-files", cwd=dest).splitlines())
    author = git("log", "-1", "--format=%an <%ae>", cwd=dest).decode().strip()
    print(f"{dest}: {files} files from {head}, one commit by {author}. Not pushed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

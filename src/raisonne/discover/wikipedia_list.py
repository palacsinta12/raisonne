"""Works listed in Wikipedia's lists of an artist's works (SPEC: Completeness against catalogues raisonnés).

The collection file names the lists per artist (`wikipedia_lists = ["List of works by Vincent van Gogh", ...]`).
Each table row gives an image file, title, date, holder, place made, medium and size, and catalogue numbers
("F 1<br>JH 81"). A row becomes a record only when it carries a number of one of the artist's catalogues
that no record holds yet. Values are read on Wikipedia, so they are `web` and the record waits in
needs_review (CLAUDE.md); a row whose image file is already on a record is folded into it by `dedupe`.
"""
from __future__ import annotations

import re

from ..http import Http
from ..images.commons import images_for_files
from ..model import Status, Work

API = "https://en.wikipedia.org/w/api.php"
NUM = re.compile(r"\b(F|JH|W|R|D|H)\s*((?:Juv\.|Add\.)?\s*\d+[a-z]?(?:[/-]\d+)?[rv]?)", re.I)


def wikitext(http: Http, page: str) -> tuple[str, str]:
    r = http.get_json(API, {"action": "parse", "page": page, "prop": "wikitext", "format": "json",
                            "formatversion": "2", "redirects": "1"})
    return r["parse"]["title"], r["parse"]["wikitext"]


def _plain(cell: str) -> str:
    """Wikitext cell -> plain text: links to their label, templates and markup dropped."""
    t = re.sub(r"\{\{ill\|[^|}]*\|[^}]*?lt=([^|}]*)[^}]*\}\}", r"\1", cell)
    t = re.sub(r"\{\{abbr\|([^|}]*)\|[^}]*\}\}", r"\1", t)   # {{abbr|Cat. no.|Catalogue number}} -> Cat. no.
    t = re.sub(r"\{\{[^{}]*\}\}", "", t)
    t = re.sub(r"\[\[(?:[^|\]]*\|)?([^\]]*)\]\]", r"\1", t)
    t = re.sub(r"\[https?://[^\s\]]+\s*([^\]]*)\]", r"\1", t)   # external link: its label, or nothing
    t = re.sub(r"<br\s*/?>", "; ", t)
    t = re.sub(r"<[^>]+>|'''?|&nbsp;", " ", t)
    return re.sub(r"\s+", " ", t).strip(" ;")


def _cells(row: str) -> list[str]:
    out = []
    for line in row.split("\n"):
        line = line.strip()
        if line.startswith("|") and not line.startswith(("|}", "|-", "|+")):
            body = line[1:]
            # "style=...|value": drop cell attributes
            parts = body.split("||")
            for p in parts:
                if "|" in p and "[[" not in p.split("|", 1)[0] and "=" in p.split("|", 1)[0]:
                    p = p.split("|", 1)[1]
                out.append(p.strip())
        elif out and line and not line.startswith(("!", "{|", "|}")):
            out[-1] += "\n" + line   # a cell continued on the next line
    return out


def _short_row(cells: list[str], code: str | None) -> dict | None:
    """The four-column layout (Seurat): Image | Year<br>Title | Location | No.<br>H x W<br>link, where No.
    is a bare number of the catalogue the page cites (`code`, e.g. Courthion 1980)."""
    m = re.search(r"\[\[(?:File|Image):([^|\]]+)", cells[0])
    if not m:
        return None
    year, _, title = cells[1].partition("<br>")
    place = None
    # Signac: the original title is the image caption (''Les meules. Guise''); the second cell then holds
    # Year<br>Place<br>''English title''
    caption = re.search(r"\|\s*''([^'\]]+)''\s*\]\]", cells[0])
    if caption:
        bits = re.split(r"<br\s*/?>", cells[1])
        year, title = bits[0], caption.group(1)
        place = _plain(bits[1]) if len(bits) > 2 else None
    parts = re.split(r"<br\s*/?>", cells[3])
    num = re.fullmatch(r"\s*0*(\d+[a-z]?)\s*", parts[0]) if parts else None
    size = re.search(r"(\d+(?:[.,]\d+)?)\s*[x×]\s*(\d+(?:[.,]\d+)?)", cells[3])
    return {"file": m.group(1).strip(), "title": _plain(re.sub(r"\{\{sfn[^}]*\}\}", "", title)) or None,
            "date": _plain(year) or None, "holder": _plain(cells[2]) or None, "place": place, "medium": None,
            "size": f"{size.group(1)} x {size.group(2)}".replace(",", ".") if size else None,
            "numbers": {code: [num.group(1)]} if (num and code) else {}}


ROLES = (("title_en", ("english title",)), ("title", ("title", "name")), ("date", ("year", "date")), ("holder", ("location", "collection", "museum")),
         ("place", ("created", "place")), ("numbers", ("no.", "cat", "number")), ("size", ("dimension", "size", "medium", "h x w", "h × w")))


def _roles(headers: list[str]) -> dict[int, str] | None:
    """Column index -> role, from a table's header row, when the image and the title are separate columns
    (Cézanne: Image | Title | Year | Dimensions | Location | Cat. No.), or one column "Image<br />Title"
    (Monet: Image/Title | Year | Location | Dimensions | Cat. no.<br />Medium). Caillebotte's lists call the
    title column "Name" and the size column "H x W (cm)"; Pissarro's has "French Title" and "English Title" columns
    and "H × W (cm)". None for other layouts."""
    # '!scope="col" class="unsortable"| Image': drop header cell attributes
    names = [_plain(h.split("|", 1)[1] if "|" in h and "=" in h.split("|", 1)[0] else h).lower() for h in headers]
    # Monet's layout only (Van Gogh's "Image, Title" tables keep the generic reader, which also reads the medium)
    combined = (bool(names) and "image" in names[0] and "title" in names[0]
                and any("medium" in n and ("no." in n or "cat" in n) for n in names))
    if len(names) < 5 or not (combined or (names[0] == "image" and ("title" in names[1] or names[1] == "name"))):
        return None
    out = {0: "image_title" if combined else "image"}
    for i, n in enumerate(names[1:], 1):
        role = next((r for r, keys in ROLES if any(k in n for k in keys)), None)
        if role and role not in out.values():
            out[i] = role
    # Pissarro: "French Title" and "English Title" columns; a table with only "English Title" uses it as the title
    if "title_en" in out.values() and "title" not in out.values():
        out = {i: ("title" if r == "title_en" else r) for i, r in out.items()}
    return out if ({"numbers"} if combined else {"title", "numbers"}) <= set(out.values()) else None


def _numbers(text: str, codes: list[str] | None, slash: dict[str, str] | None = None) -> dict[str, list[str]]:
    """Catalogue numbers in a cell. `slash` maps a code to the catalogue of the number after a slash
    (Gauguin: "W. 274/299" is Wildenstein 1964 no. 274 and Wildenstein 2002 no. 299)."""
    if codes:
        alt = "|".join(re.escape(c) for c in sorted(codes, key=len, reverse=True))
        # "W. 561", "W 561" and "W.1" (Monet's list writes the number straight after the dot)
        pat = re.compile(rf"\b({alt})(?:\.\s*|\s+)((?:Juv\.|Add\.)\s*\d+|\d[\w./-]*)")
    else:
        pat = NUM
    out: dict[str, list[str]] = {}
    for code, n in pat.findall(_plain(text).replace(";", " ; ")):
        n = re.sub(r"\s+", " ", n).strip(" .;,")
        key = next((c for c in (codes or []) if c.lower() == code.lower()), code.upper())
        pairs = [(key, n)]
        if slash and key in slash and "/" in n:
            first, second = n.split("/", 1)
            pairs = [(key, first), (slash[key], second)]
        for k, v in pairs:
            if v and v not in out.setdefault(k, []):
                out[k].append(v)
    return out


def _header_rows(table: str, roles: dict[int, str], codes: list[str] | None, slash: dict | None = None,
                 code: str | None = None) -> list[dict]:
    """Rows of a table placed by its header. `code`: the catalogue of a bare number in the numbers column
    (Caillebotte: "Cat No" holds Berhaut numbers such as 33a; one row reads "Private collection|159", a
    missing cell separator, so the number after the last pipe is read)."""
    rows = []
    for block in re.split(r"\n\|-[^\n]*", table)[1:]:
        cells = _cells(block)
        if len(cells) < len(roles):
            continue
        get = {role: cells[i] for i, role in roles.items() if i < len(cells)}
        if "image_title" in get:   # Monet: the title is the image caption, or the whole cell without an image
            cell = get["image_title"]
            caption = re.search(r"\|\s*(''.*?'')\s*\]\]\s*$", cell, re.S)
            get["image"] = cell
            get["title"] = caption.group(1) if caption else ("" if re.search(r"\[\[(?:File|Image):", cell) else cell)
        m = re.search(r"\[\[(?:File|Image):([^|\]]+)", get.get("image", ""))
        numbers = _numbers(get.get("numbers", ""), codes, slash)
        if not numbers and code:
            bare = re.fullmatch(r"\s*0*(\d+[a-z]?)\s*", get.get("numbers", "").rsplit("|", 1)[-1])
            if bare:
                numbers = {code: [bare.group(1)]}
        # Monet's "Cat. no.<br />Medium" column: "W.5<br />Oil on wood"; lines holding a number are not the medium
        medium = None
        if "image_title" in get:
            lines = [_plain(b).strip(" |}") for b in re.split(r"<br\s*/?>", get.get("numbers", ""))[1:]]
            medium = "; ".join(t for t in lines if t and not _numbers(t, codes)) or None
        if not m and not numbers:
            continue
        # Caillebotte: "''English''<br />''(French)''" -> "English (French)"
        title = re.sub(r"\s*;\s*\(", " (", _plain(re.sub(r"\{\{sfn[^}]*\}\}", "", get.get("title", ""))))
        en = _plain(re.sub(r"\{\{sfn[^}]*\}\}", "", get.get("title_en", "")))
        if en and title and en != title:   # Pissarro: "English (French)", as Caillebotte's list writes it
            title = f"{en} ({title})"
        elif en:
            title = en
        sz = _plain(get.get("size", ""))
        size = re.search(r"(\d+(?:[.,]\d+)?)\s*[x×]\s*(\d+(?:[.,]\d+)?)", sz)
        rows.append({"file": m.group(1).strip() if m else None,
                     "title": title or None,
                     "date": _plain(get.get("date", "")) or None, "holder": _plain(get.get("holder", "")) or None,
                     "place": _plain(get.get("place", "")) or None, "medium": medium,
                     "size": f"{size.group(1)} x {size.group(2)}".replace(",", ".") if size else None,
                     "numbers": numbers})
    return rows


def parse_rows(text: str, code: str | None = None, codes: list[str] | None = None, slash: dict | None = None) -> list[dict]:
    """All table rows that carry an image or a catalogue number: {file, title, date, holder, place, medium,
    size, numbers: {code: [n]}}. Layouts: a header row naming separate Image and Title columns (columns are
    placed by their names; numbers of `codes`), image and title in one cell, and the four-column layout
    with a bare number of the catalogue `code`."""
    rows = []
    for table in re.findall(r"\{\|.*?\n\|\}", text, re.S):
        head = re.findall(r"^!(.*)$", table.split("\n|-", 2)[1] if table.count("\n|-") >= 2 and not re.search(r"^!", table.split("\n|-", 1)[0], re.M) else table.split("\n|-", 1)[0], re.M)
        headers = [h.strip() for line in head for h in line.split("!!")]
        roles = _roles(headers)
        if roles and codes:
            rows += _header_rows(table, roles, codes, slash, code)
            text = text.replace(table, "")
    for block in re.split(r"\n\|-[^\n]*", text):
        cells = _cells(block)
        if len(cells) == 4:
            r = _short_row(cells, code)
            if r:
                rows.append(r)
            continue
        if len(cells) < 5:
            continue
        m = re.search(r"\[\[(?:File|Image):([^|\]]+)", cells[0])
        file = m.group(1).strip() if m else None
        if m and len(cells) >= 6 and not re.search(r"''", cells[0]):
            title_cell, rest = cells[1], cells[2:]        # Image | Title | Date | Location | Created | No.
        else:
            title_cell, rest = cells[0], cells[1:]        # Image+Title | Date | Location | Created | Medium | No.
        if m and title_cell is cells[0]:
            inner = re.search(r"\|(''.*?''|\{\{ill.*?\}\})\|", cells[0])
            title_cell = inner.group(1) if inner else ""
        numbers: dict[str, list[str]] = {}
        for code, n in NUM.findall(" ".join(rest[-2:])):
            n = re.sub(r"\s+", " ", n).strip()
            if n not in numbers.setdefault(code.upper(), []):
                numbers[code.upper()].append(n)
        if not file and not numbers:
            continue
        medium_cell = rest[3] if len(rest) >= 5 else ""
        med = _plain(medium_cell)
        size = re.search(r"(\d+(?:[.,]\d+)?\s*[x×]\s*\d+(?:[.,]\d+)?)\s*cm", med)
        rows.append({"file": file, "title": _plain(title_cell) or None, "date": _plain(rest[0]) or None,
                     "holder": _plain(rest[1]) or None, "place": _plain(rest[2]) or None,
                     "medium": (med[:size.start()].strip(" ;") if size else med) or None,
                     "size": size.group(1).replace(",", ".").replace("×", "x") if size else None,
                     "numbers": numbers})
    return rows


def held_numbers(works: dict[str, Work], artist: str) -> dict[str, set[str]]:
    out: dict[str, set[str]] = {}
    for w in works.values():
        if w.artist == artist and not w.excluded:
            for code, ns in w.catalogue_numbers.items():
                out.setdefault(code, set()).update(ns)
    return out


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def discover(http: Http, artist: str, pages: list[str], codes: list[str], works: dict[str, Work],
             collection: str) -> list[Work]:
    """Records for list rows with a number (of `codes`) that no record of the artist holds yet."""
    held = held_numbers(works, artist)
    out: list[Work] = []
    for entry in pages:   # "List of ..." or {page = "List of ...", code = "C"} for a bare-number column
        page, code, slash = (entry, None, None) if isinstance(entry, str) else (entry["page"], entry.get("code"), entry.get("slash"))
        title, text = wikitext(http, page)
        url = "https://en.wikipedia.org/wiki/" + title.replace(" ", "_")
        for r in parse_rows(text, code, codes, slash):
            new = {c: [n for n in r["numbers"].get(c, []) if n not in held.get(c, set())] for c in codes}
            if not any(new.values()) or any(set(r["numbers"].get(c, [])) & held.get(c, set()) for c in codes):
                continue   # no new number, or a number some record already holds
            key = next(f"{c}-{r['numbers'][c][0]}" for c in codes if r["numbers"].get(c))
            w = Work(id=f"wplist-{_slug(artist)}-{_slug(key)}", artist=artist, collections=[collection])
            for name, value in (("title_original", r["title"]), ("year", r["date"]), ("lender", r["holder"]),
                                ("medium", r["medium"]), ("dimensions_cm", r["size"]), ("created_in", r["place"])):
                if value:
                    w.set(name, value, "web")
            w.catalogue_numbers = {c: ns for c, ns in r["numbers"].items() if c in codes}
            w.add_link({"url": url, "kind": "reference", "source": "web", "via": f"web: {url}"})
            w.notes.append(f"Wikipedia, {title}: row with {', '.join(f'{c} {n}' for c, ns in r['numbers'].items() for n in ns)}"
                           + (f"; image file '{r['file']}'" if r["file"] else "") + f" [{url}]")
            w.set_status(Status.NEEDS_REVIEW)
            if r["file"]:
                w._file = r["file"]   # resolved to an Image below, in one batch
            out.append(w)
            for c, ns in w.catalogue_numbers.items():
                held.setdefault(c, set()).update(ns)
    files = [w._file for w in out if getattr(w, "_file", None)]
    by_name = {}
    for img in images_for_files(http, files, via="wikipedia list"):
        by_name[img.source_page.rsplit("File:", 1)[-1].replace("_", " ") if img.source_page else img.url] = img
    for w in out:
        f = getattr(w, "_file", None)
        if f:
            img = by_name.get(f.replace("_", " "))
            if img:
                w.add_image(img)
            del w._file
    return out

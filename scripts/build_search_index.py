#!/usr/bin/env python3
"""Build the client-side search index (search/) from data/<vol>/<lang>/ JSON.

The viewer renders one page at a time, so the browser's own Ctrl+F never sees
more than the ~30 blocks currently on screen. viewer/search.js searches the whole
volume instead, against the flat per-block index this script emits.

Two kinds of artefact:

  search/<vol>-<lang>.json   full text of one volume in one language (16 files),
                             fetched lazily the first time the reader searches.
  search/titles.json         chapter titles, page titles and section headings for
                             ALL volumes in both languages (~80 KB gzipped), so
                             the "all volumes" toggle has something to show
                             immediately while the big shards stream in.

Math is kept verbatim as TeX inside its \\( \\) / \\[ \\] delimiters: the panel
MathJax-typesets result snippets, so a theorem reads as a theorem. search.js
masks the math spans at match time (length-preservingly) so a query like "math"
does not hit every \\mathscr in the corpus.

Why not under data/: scripts/sync_data.sh rsyncs --delete into data/<vol>/, which
would wipe anything generated there. search/ is a sibling of read/ — generated,
committed, and rebuilt by the same pre-commit hook.

Idempotent: search/ is wiped and regenerated on every run. Run after any data/
change:

    scripts/build_search_index.py

Or let the pre-commit hook do it (recreate on a fresh clone — see also
scripts/build_static_pages.py and scripts/stamp_version.sh, which document the
other halves of the same hook):

    if git diff --cached --name-only | grep -qE '^(data/|scripts/build_(static_pages|search_index)\\.py)'; then
      scripts/build_static_pages.py || exit 1
      scripts/build_search_index.py || exit 1
      git add index.html about.html read sitemap.xml robots.txt llms.txt search
    fi
"""
import html
import json
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "search"

# Same volume set (and same order) as the static-page builder; the order is the
# volume index used by titles.json rows.
VOLS = ["sga1", "sga2", "sga3", "sga4", "sga4.5", "sga5", "sga6", "sga7"]
LANGS = ["fr", "en"]

TAG_RE = re.compile(r"<[^>]+>")
WS_RE = re.compile(r"\s+")
ALPHA_RE = re.compile(r"[^a-z]")
# A theorem block's html opens with its own printed head ("Proposition 1"); that
# already becomes the result row's title, so drop it from the indexed text and
# snippets start on the statement itself. The head holds only <span>s, so the
# non-greedy match cannot swallow a nested block.
THM_HEAD_RE = re.compile(r'<div class="thm-head">.*?</div>', re.S)


def index_text(s):
    """Block html → plain text, math left as raw TeX in its \\( \\) / \\[ \\] delimiters.

    Deliberately unlike build_static_pages.clean_text(), which strips the
    delimiters: search snippets are typeset, so the delimiters must survive.
    """
    s = THM_HEAD_RE.sub(" ", s or "")
    s = TAG_RE.sub(" ", s)
    return WS_RE.sub(" ", html.unescape(s)).strip()


# The corpus carries 70-odd block types — one per LaTeX environment the sources
# happened to use, including one-offs like "theoremedepurete", "propositionblah"
# and "remarquestar". The panel only offers four buckets, so each type is mapped
# to a single letter by longest-prefix match on its letters-only form; the shard
# ships a `kinds` string parallel to `types` and search.js just indexes into it.
#   h heading   s statement   n note/example   P proof   f footnote   t other text
KIND_PREFIXES = [
    ("heading", "h"),
    ("proof", "P"),
    ("footnote", "f"),
    ("theorem", "s"), ("prop", "s"), ("corollaire", "s"), ("corollary", "s"),
    ("lemme", "s"), ("lemma", "s"), ("definition", "s"), ("scholi", "s"),
    ("conjecture", "s"), ("enonce", "s"), ("enunciation", "s"), ("assertion", "s"),
    ("variante", "s"), ("reformulation", "s"), ("probleme", "s"), ("problem", "s"),
    ("regle", "s"), ("construction", "s"), ("verification", "s"), ("complement", "s"),
    ("cas", "s"),
    ("contre", "n"), ("remarque", "n"), ("remark", "n"), ("exemple", "n"),
    ("example", "n"), ("exercice", "n"), ("exercise", "n"), ("notation", "n"),
    ("rappel", "n"), ("commentaire", "n"), ("application", "n"),
]


def kind_of(block_type):
    # "sub"/"sup" only qualify the numbering ("sublemme", "supproposition"), so
    # peel them off before matching; "theoreme" is reached via the "theorem" key.
    t = ALPHA_RE.sub("", (block_type or "").lower())
    while t.startswith("sub") or t.startswith("sup"):
        t = t[3:]
    for prefix, kind in KIND_PREFIXES:
        if t.startswith(prefix):
            return kind
    return "t"


def head_of(block):
    """The block's printed label — "Proposition 1", "Définition 2".

    Headings deliberately get none: their label *is* their text, so repeating it
    here would both double-score them at match time and print a badge that just
    restates the snippet.
    """
    title = (block.get("title") or "").strip()
    label = (block.get("label") or "").strip()
    return (title + " " + label).strip() if title else ""


def load(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def dump(path, obj):
    path.write_text(
        json.dumps(obj, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return path.stat().st_size


def chapter_files(vol, lang):
    """Chapter JSON paths in manifest order, so the index reads in book order."""
    manifest = load(ROOT / "data" / vol / "fr" / "manifest.json")
    base = ROOT / "data" / vol / lang / "chapters"
    out = []
    for ch in manifest.get("chapters", []):
        p = base / (ch["id"] + ".json")
        if p.exists():
            out.append(p)
    return out


def chapter_marker(chapter):
    """"EXPOSÉ III" — the printed chapter marker, as the viewer's pager builds it."""
    alias = (chapter.get("alias") or "").strip()
    number = (chapter.get("number") or "").strip()
    return (alias + " " + number).strip() if number else alias


def build_shard(vol, lang, label):
    """One volume in one language: every block, plus the footnotes.

    Rows are [pageIdx, blockIdx, typeIdx, id, head, text]:
      pageIdx   index into `pages` (interned — the same page id repeats per block);
                `ptitles` and `pmarks` are parallel to `pages`, so a result row can
                name its location without also loading the volume's manifest
      blockIdx  position in the page's blocks array. This is exactly the
                data-block-index the viewer stamps on each .cell, so a block with
                no id of its own is still reachable. -1 marks a footnote.
      typeIdx   index into `types` (and into `kinds`, one bucket letter per type)
      id        the block's anchor id ("" when it has none)
      head      printed label, used for the result row title and for ranking
      text      plain text with math kept as TeX
    """
    pages, ptitles, pmarks, page_ix = [], [], [], {}
    types, type_ix = [], {}
    rows = []

    def intern(value, table, ix):
        if value not in ix:
            ix[value] = len(table)
            table.append(value)
        return ix[value]

    for path in chapter_files(vol, lang):
        chapter = load(path)
        marker = chapter_marker(chapter)
        for n, page in enumerate(chapter.get("pages", [])):
            pi = intern(page["id"], pages, page_ix)
            if pi == len(ptitles):     # first time we see this page
                # A chapter's landing page carries the chapter title, not its own.
                ptitles.append(index_text(page.get("title") or "")
                               or (index_text(chapter.get("title") or "") if n == 0 else page["id"]))
                pmarks.append(marker)
            for i, block in enumerate(page.get("blocks", [])):
                text = index_text(block.get("html"))
                if len(text) < 2:      # empty divs, pure-symbol equations
                    continue
                rows.append([pi, i,
                             intern(block.get("type") or "paragraph", types, type_ix),
                             block.get("id") or "", head_of(block), text])
            for note in page.get("footnotes", []):
                text = index_text(note.get("html"))
                if len(text) < 2:
                    continue
                rows.append([pi, -1, intern("footnote", types, type_ix),
                             note.get("id") or "",
                             ("note " + (note.get("number") or "")).strip(), text])

    return {"v": 1, "vol": vol, "lang": lang, "label": label,
            "pages": pages, "ptitles": ptitles, "pmarks": pmarks, "types": types,
            "kinds": "".join(kind_of(t) for t in types), "blocks": rows}


def build_titles(labels):
    """Chapter titles, page titles and section headings for every volume.

    Small enough to fetch up front when the reader turns on "all volumes", so
    cross-volume results appear before the multi-megabyte shards land. Rows are
    [volIdx, langIdx, pageId, id, text]; langIdx indexes LANGS.
    """
    rows = []
    for vi, vol in enumerate(VOLS):
        for li, lang in enumerate(LANGS):
            for path in chapter_files(vol, lang):
                chapter = load(path)
                pages = chapter.get("pages") or []
                if pages:
                    title = index_text(chapter.get("title") or "")
                    if title:
                        rows.append([vi, li, pages[0]["id"], "", title])
                for page in pages:
                    title = index_text(page.get("title") or "")
                    if title:
                        rows.append([vi, li, page["id"], "", title])
                    for block in page.get("blocks", []):
                        if block.get("type") != "heading":
                            continue
                        text = index_text(block.get("html"))
                        if text:
                            rows.append([vi, li, page["id"], block.get("id") or "", text])
    return {"v": 1, "langs": LANGS,
            "vols": [{"id": v, "label": labels[v], "href": "volumes/" + v + ".html"} for v in VOLS],
            "rows": rows}


def main():
    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir()

    labels, total, blocks = {}, 0, 0
    for vol in VOLS:
        cfg = load(ROOT / "data" / vol / "config.json")
        # "SGA 4½" — the short volume name, already in every config for the <title>.
        labels[vol] = cfg["languages"]["fr"].get("pageTitle") or vol
        for lang in LANGS:
            shard = build_shard(vol, lang, labels[vol])
            size = dump(OUT / ("%s-%s.json" % (vol, lang)), shard)
            total += size
            blocks += len(shard["blocks"])
            print("  %-11s %s  %6d blocks  %6.1f KB"
                  % (vol, lang, len(shard["blocks"]), size / 1024.0))

    titles = build_titles(labels)
    size = dump(OUT / "titles.json", titles)
    total += size
    print("  %-11s %s  %6d rows    %6.1f KB" % ("titles", "  ", len(titles["rows"]), size / 1024.0))
    print("search/: %d files, %d blocks, %.1f MB total (served gzipped, ~4-5x smaller)"
          % (len(VOLS) * len(LANGS) + 1, blocks, total / 1048576.0))


if __name__ == "__main__":
    sys.exit(main())

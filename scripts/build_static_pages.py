#!/usr/bin/env python3
"""Build the landing page (index.html), the About page (about.html), the glossary
(glossary.html) and the static text edition (read/) from data/<vol>/<lang>/ JSON,
plus sitemap.xml, robots.txt and llms.txt.

index.html, about.html and glossary.html are generated, not hand-written:
index.html's per-volume cards (French title, English title, source edition) all
come from data/<vol>/config.json, and glossary.html is the whole of
data/glossary.json, so neither can drift from the data. Edit the configs — or
ROOT_CSS / GLOSSARY_CSS / build_root_index / build_about / build_glossary here —
never the HTML itself.

Why: the interactive viewer renders everything client-side from JSON, so search
engines and AI crawlers (which mostly don't execute JS) see empty shells. This
script emits one plain-HTML page per section (the same block HTML the viewer
shows, MathJax-rendered via the vendored libs), each with a real <title>, meta
description, canonical URL, fr/en hreflang pair, prev/next links and a deep
link back into the viewer.

Idempotent: read/ is wiped and regenerated on every run, and the output is a pure
function of data/. Run after any data/ change:

    scripts/build_static_pages.py

Or let the pre-commit hook do it (recreate on a fresh clone — see also
scripts/stamp_version.sh, which documents the other half of the same hook):

    if git diff --cached --name-only | grep -qE '^(data/|scripts/build_static_pages\\.py)'; then
      scripts/build_static_pages.py || exit 1
      git add index.html about.html glossary.html read sitemap.xml robots.txt llms.txt
    fi

The same hook has a third block for scripts/build_search_index.py, which rebuilds
the client-side search index from the same data.
"""
import html
import json
import re
import shutil
import sys
import unicodedata
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parent.parent
SITE = "https://grothendiecksga.com"
OUT = ROOT / "read"

# slug == directory under data/ ; shell == the interactive viewer page
VOLS = ["sga1", "sga2", "sga3", "sga4", "sga4.5", "sga5", "sga6", "sga7"]

GTAG = """<script async src="https://www.googletagmanager.com/gtag/js?id=G-YG9NQFLT3B"></script>
<script>
  window.dataLayer = window.dataLayer || [];
  function gtag(){dataLayer.push(arguments);}
  gtag('js', new Date());
  gtag('config', 'G-YG9NQFLT3B');
</script>"""

# Standalone reader styling: index.html palette + the content-block rules the
# viewer uses (viewer.css), minus the two-pane layout. Proofs stay expanded
# (no .collapsed rule) — there is no UI to toggle them here.
CSS = """
  :root { --accent:#7a1f1f; --bg:#fbfaf7; --border:#ddd9cf; --text:#1d1d1b; --muted:#6b675e; }
  * { box-sizing: border-box; }
  html, body { margin:0; padding:0; }
  body { font-family:"Palatino Linotype","Book Antiqua",Palatino,Georgia,serif;
         background:var(--bg); color:var(--text); line-height:1.55; }
  .crumbs { font-size:.85rem; color:var(--muted); padding:1rem 1.2rem; }
  .crumbs a { color:var(--accent); text-decoration:none; }
  main { max-width:46rem; margin:0 auto; padding:0 1.2rem 3rem; }
  h1 { font-size:1.5rem; line-height:1.3; }
  h1 .author, h2 .author { display:block; font-size:.85rem; font-weight:400;
    font-style:italic; color:var(--muted); margin-top:.4rem; }
  a { color:var(--accent); }
  .thm { margin:1.1rem 0; padding:.1rem 0; }
  .thm-head { font-variant:small-caps; }
  .thm-name, .thm-num { font-weight:700; }
  .thm-title { font-weight:400; font-style:italic; }
  .thm-plain .thm-body { font-style:italic; }
  .thm-plain { border-left:3px solid var(--accent); padding-left:.9rem; }
  .thm-remark { border-left:3px solid #b9b3a3; padding-left:.9rem; }
  .thm-body { margin-top:.15rem; }
  .thm-body p:first-child { display:inline; }
  .proof { margin:.9rem 0; }
  .proof-head { color:var(--muted); font-style:italic; }
  .proof-name { font-style:italic; }
  .proof-toggle { display:none; }
  .proof-body { margin:.3rem 0 .3rem .5rem; padding-left:.7rem; border-left:1px dotted #c9c4b6; }
  ol.enumerate, ol.enumerate-i, ol.enumerate-a, ul.itemize { margin:.5rem 0 .5rem 1.2rem; }
  .item-label { font-weight:600; margin-right:.3rem; }
  .footnote-ref sup { color:var(--accent); }
  #footnotes { margin-top:3rem; border-top:1px solid var(--border); padding-top:.6rem;
    font-size:.85rem; color:#333; }
  #footnotes ol { margin:0; padding-left:1.4rem; }
  #footnotes li { margin:.25rem 0; }
  #footnotes .backref { margin-left:.3rem; text-decoration:none; }
  dl.bibliography dt { float:left; clear:left; margin-right:.5rem; font-weight:600; }
  dl.bibliography dd { margin:0 0 .4rem 2.6rem; }
  .smallcaps { font-variant:small-caps; }
  table { border-collapse:collapse; }
  td, th { padding:.15rem .5rem; }
  mjx-container[display="true"], mjx-container[jax="SVG"][display="true"] {
    display:block; overflow-x:auto; overflow-y:hidden; max-width:100%; }
  .pager { display:flex; justify-content:space-between; gap:1rem; margin:2.5rem 0 0;
    padding-top:1rem; border-top:1px solid var(--border); font-size:.9rem; }
  .viewer-link { margin-top:1.2rem; font-size:.85rem; color:var(--muted); }
  ol.toc-chapters { padding-left:1.2rem; }
  ol.toc-chapters > li { margin:.8rem 0; }
  ol.toc-sections { list-style:none; padding-left:1rem; font-size:.95rem; }
  ol.toc-sections li { margin:.2rem 0; }
  .toc-author { font-size:.85rem; font-style:italic; color:var(--muted); }
"""

# Landing page (/index.html) styling — same palette as the reader above, but a
# card list instead of a text column, so it carries none of the theorem/proof
# rules. Each card shows two tiers: French title and English title (from
# config.languages.en.bookTitle). The source edition (config.version) is the
# long, rarely-needed line, so it moves into a tooltip behind the ⓘ button in
# the card's top-right corner — still in the HTML for crawlers, out of the way
# for readers.
ROOT_CSS = """
  :root { --accent:#7a1f1f; --bg:#fbfaf7; --sidebar-bg:#f1efe9; --border:#ddd9cf; --text:#1d1d1b; --muted:#6b675e; }
  * { box-sizing: border-box; }
  html, body { margin: 0; padding: 0; }
  body {
    font-family: "Palatino Linotype", "Book Antiqua", Palatino, Georgia, serif;
    background: var(--bg); color: var(--text); line-height: 1.55;
  }
  header { background: var(--accent); color: #fff; padding: 2.5rem 1.5rem; text-align: center; }
  header h1 { margin: 0 0 .4rem; font-size: 1.8rem; letter-spacing: .02em; }
  header .sitename { margin: 0; font-size: 1.05rem; opacity: .85; font-style: italic; }
  main { max-width: 760px; margin: 0 auto; padding: 2.5rem 1.5rem; }
  ul.volumes { list-style: none; margin: 0; padding: 0; }
  li.volume { position: relative; border: 1px solid var(--border); border-radius: 6px; margin-bottom: 1rem; background: #fff; }
  li.volume a, li.volume .vol-wrap { display: block; padding: 1.1rem 3.4rem 1.1rem 1.4rem; text-decoration: none; color: var(--text); }
  li.volume a:hover { background: var(--sidebar-bg); }
  .vol-num { display: block; font-weight: 700; color: var(--accent); font-size: .85rem; letter-spacing: .05em; text-transform: uppercase; margin-bottom: .2rem; }
  .vol-title { display: block; font-size: 1.1rem; }
  .vol-title-en { display: block; font-size: .98rem; font-style: italic; color: var(--muted); margin-top: .15rem; }
  /* ⓘ button + its tooltip: siblings, not nested, so the button's accessible
     name stays the label and the edition line is only its description. Shown on
     :hover for the mouse and on :focus for keyboard and touch (a tap focuses).
     The glyph is bare — no border, no fill — because it sits inside a card that
     is already a box, and the tooltip adds a second one. It keeps a 1.7rem
     invisible hit area so it stays a comfortable touch target. The tooltip
     opens upward from the button's top-right corner, so it never covers the
     titles of the card it belongs to. */
  .vol-info { position: absolute; top: .75rem; right: .75rem; display: flex; align-items: center;
    justify-content: center; width: 1.7rem; height: 1.7rem; padding: 0; cursor: help;
    border: 0; background: none; color: #b3ada0; transition: color .12s; }
  .vol-info:hover, .vol-info:focus-visible { color: var(--accent); }
  .vol-info:focus-visible { outline: 2px solid var(--accent); outline-offset: 1px; border-radius: 50%; }
  .vol-info svg { display: block; width: 16px; height: 16px; fill: currentColor; }
  .vol-edition { position: absolute; bottom: calc(100% - .55rem); right: .75rem; z-index: 3;
    width: max-content; max-width: min(24rem, 66vw); padding: .5rem .7rem;
    font-family: inherit; font-size: .78rem; line-height: 1.45; text-align: left; color: var(--muted);
    border: 1px solid var(--border); border-radius: 6px; background: #fff;
    box-shadow: 0 2px 10px rgba(0,0,0,.1);
    opacity: 0; visibility: hidden; pointer-events: none; transition: opacity .12s, visibility .12s; }
  .vol-info:hover ~ .vol-edition, .vol-info:focus ~ .vol-edition { opacity: 1; visibility: visible; }
  footer { max-width: 760px; margin: 0 auto; padding: 0 1.5rem 3.5rem; }
  .colophon { display: flex; align-items: center; justify-content: space-between; gap: 1.5rem;
    border-top: 1px solid var(--border); padding-top: 1.3rem; }
  .colophon p { margin: 0; max-width: 36em; color: var(--muted); font-size: .85rem; }
  .colophon a { color: var(--accent); text-underline-offset: .15em; }
  /* Square buttons echoing the volume cards above: same border, radius and paper. */
  .links { display: flex; gap: .5rem; flex-shrink: 0; }
  .links a { display: flex; align-items: center; justify-content: center; width: 2.2rem; height: 2.2rem;
    border: 1px solid var(--border); border-radius: 6px; background: #fff; color: var(--accent);
    transition: background-color .12s, border-color .12s, color .12s; }
  .links a:hover, .links a:focus-visible { background: var(--accent); border-color: var(--accent); color: #fff; }
  .links a:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
  .links svg { display: block; width: 18px; height: 18px; fill: currentColor; }
  @media (max-width: 30rem) {
    .colophon { flex-direction: column; align-items: flex-start; gap: 1.1rem; }
  }
"""

# /about.html — appended to CSS (the reader's text column), not a replacement: the
# page is prose, so it wants the same 46rem measure and crumbs as a section page.
# Only the two-language split needs rules of its own.
ABOUT_CSS = """
  main h1 { margin-bottom: .2rem; }
  main h2 { font-size: 1.1rem; margin: 1.8rem 0 .4rem; }
  section.lang { padding-top: .5rem; }
  section.lang + section.lang { margin-top: 2.5rem; padding-top: 1.5rem;
    border-top: 1px solid var(--border); }
  .contact { font-size: .95rem; }
  .credits { margin-top: 2.5rem; font-size: .82rem; color: var(--muted); }
"""

# /glossary.html — appended to CSS, like ABOUT_CSS, so the page inherits the
# palette, the serif stack and .crumbs. Wider than the reader's 46rem prose
# measure, because an entry is not a paragraph: it is a headword and a gloss side
# by side, and at 46rem the two columns fight over the citation line.
GLOSSARY_CSS = """
  main { max-width: 52rem; }
  main h1 { margin-bottom: .2rem; }
  .g-intro { margin: .3rem 0 1rem; color: var(--muted); font-size: .95rem; }

  /* Filter, count and the A–Z row travel with the reader: 559 entries is many
     screens, and a search box that scrolls away is a search box you scroll back
     up to. */
  .g-tools { position: sticky; top: 0; z-index: 2; background: var(--bg);
    margin-bottom: .4rem; padding: .7rem 0 .55rem; border-bottom: 1px solid var(--border); }
  .g-filter { display: flex; align-items: center; gap: .7rem; margin: 0; }
  .g-filter input { flex: 1 1 auto; min-width: 0; font: inherit; font-size: .95rem;
    padding: .4rem .6rem; color: var(--text); background: #fff;
    border: 1px solid var(--border); border-radius: 6px; }
  .g-filter input:focus-visible { outline: 2px solid var(--accent); outline-offset: 1px; }
  .g-count { flex: 0 0 auto; font-size: .8rem; color: var(--muted); font-variant-numeric: tabular-nums; }
  .g-az { display: flex; flex-wrap: wrap; gap: .1rem; margin-top: .5rem; }
  .g-az a { min-width: 1.4rem; padding: .1rem 0; text-align: center; border-radius: 3px;
    font-size: .82rem; text-decoration: none; color: var(--accent); }
  .g-az a:hover, .g-az a:focus-visible { background: var(--accent); color: #fff; }
  /* A letter with nothing left is greyed and made unclickable rather than
     removed, so the row does not reflow on every keystroke. */
  .g-az a.is-empty { color: #c4bfb2; pointer-events: none; }

  .g-part > h2 { margin: 2.3rem 0 .3rem; font-size: .82rem; font-weight: 400;
    letter-spacing: .09em; text-transform: uppercase; color: var(--muted); }
  .g-group > h3 { margin: 1.5rem 0 .1rem; padding-bottom: .1rem; font-size: 1.15rem;
    color: var(--accent); border-bottom: 1px solid var(--border); }

  /* Headword left, gloss right, so the eye can run down the French column
     without reading the English. Below 34rem there is no room for two columns
     and the pair stacks — which is what a <dl> does unaided. */
  .glossary { margin: 0; }
  .g-entry { display: grid; grid-template-columns: minmax(0, 14rem) minmax(0, 1fr);
    gap: 0 1.2rem; padding: .5rem 0; border-top: 1px solid #ece9e1; }
  .g-group > dl > .g-entry:first-child { border-top: 0; }
  .g-entry dt, .g-entry dd { margin: 0; }
  .g-entry dt { font-weight: 600; }
  .g-entry:target dt { color: var(--accent); }
  /* Clear the sticky tools bar, so a letter jump or a #t-etale deep link does not
     land its target underneath it. */
  .g-group, .g-entry { scroll-margin-top: 6rem; }
  .g-pos { margin-left: .35rem; font-size: .78rem; font-weight: 400; font-style: italic; color: var(--muted); }
  .g-forms { display: block; font-size: .82rem; font-weight: 400; font-style: italic; color: var(--muted); }
  /* The arrow is the entire legend — it says "renders as" without a column head. */
  .g-en::before { content: "\\2192"; margin-right: .4rem; color: var(--muted); }
  .g-alt { display: block; font-size: .85rem; color: var(--muted); }
  .g-note { margin: .3rem 0 0; font-size: .85rem; color: var(--muted); }
  .g-seen { margin: .3rem 0 0; font-size: .78rem; }
  .g-seen a, .g-seen .g-dead { white-space: nowrap; }
  .g-seen a { text-decoration: none; border-bottom: 1px solid rgba(122,31,31,.28); }
  .g-seen a:hover { border-bottom-color: var(--accent); }
  .g-seen .g-dead { color: var(--muted); }
  .g-empty { margin: 2rem 0; color: var(--muted); font-style: italic; }

  /* .g-entry and .g-group carry a display of their own, which outranks the UA
     stylesheet's [hidden] rule — without this the filter would hide nothing. */
  [hidden] { display: none !important; }

  @media (max-width: 34rem) {
    .g-entry { grid-template-columns: 1fr; gap: 0; }
    .g-entry dd { margin-left: .9rem; }
    .g-filter { flex-wrap: wrap; }
  }
"""

# Cross-references in the text point at anchors that live on other pages of the
# volume (the viewer resolves them via its anchor index). If a clicked anchor
# is not on this page, hand over to the viewer, which can.
XREF_JS = """
document.addEventListener('click', function (e) {
  var a = e.target.closest && e.target.closest('a[href^="#"]');
  if (!a) return;
  var id = decodeURIComponent(a.getAttribute('href').slice(1));
  if (id && !document.getElementById(id)) {
    e.preventDefault();
    location.href = '__VIEWER__#' + id;
  }
});
"""

UI = {
    "fr": {"home": "Accueil", "textedition": "Édition texte", "viewer": "Lire dans le visualiseur bilingue (fr · en)",
           "toc": "Table des matières", "prev": "Précédent", "next": "Suivant",
           "fronly": "(non traduit — version française)",
           "sitedesc": "Édition en ligne bilingue (texte intégral français et traduction anglaise) du Séminaire de Géométrie Algébrique du Bois-Marie de A. Grothendieck et collaborateurs : SGA 1, 2, 3, 4, 4½, 5, 6 et 7."},
    "en": {"home": "Home", "textedition": "Text edition", "viewer": "Read in the bilingual viewer (fr · en)",
           "toc": "Table of contents", "prev": "Previous", "next": "Next",
           "fronly": "(not translated — French version)",
           "sitedesc": "Bilingual online edition (full French text and English translation) of the Séminaire de Géométrie Algébrique du Bois-Marie by A. Grothendieck and collaborators: SGA 1, 2, 3, 4, 4½, 5, 6 and 7."},
}
SITE_NAME = "Séminaire de Géométrie Algébrique du Bois-Marie"

TAG_RE = re.compile(r"<[^>]+>")
WS_RE = re.compile(r"\s+")
MATH_DELIM_RE = re.compile(r"\\[()\[\]]")


def clean_text(s):
    """HTML → plain text suitable for <title>/meta description (TeX kept raw)."""
    s = TAG_RE.sub(" ", s or "")
    s = html.unescape(s)
    s = MATH_DELIM_RE.sub("", s)
    return WS_RE.sub(" ", s).strip()


def truncate(s, n):
    if len(s) <= n:
        return s
    cut = s[: n - 1].rsplit(" ", 1)[0]
    return cut + "…"


def safe_pid(pid):
    # sga4.5 uses ':' in page ids; ':' is unsafe as a filename on some systems.
    # '_' does not occur in any id, so the mapping is unambiguous.
    return pid.replace(":", "_")


def esc(s):
    return html.escape(s or "", quote=True)


def jsonld(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")


def load(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def has_content(page):
    return bool(page and (page.get("blocks") or (page.get("html") or "").strip()))


def page_body_html(page, lang):
    """The same content the viewer shows: block HTML, then footnotes."""
    if page.get("blocks"):
        body = "\n".join((b.get("html") or "") for b in page["blocks"])
    else:
        body = page.get("html") or ""
    fns = page.get("footnotes") or []
    if fns:
        items = "".join(
            '<li id="%s">%s <a class="backref" href="#%sref">↩</a></li>'
            % (esc(f.get("id") or ""), f.get("html") or "", esc(f.get("id") or ""))
            for f in fns
        )
        body += '\n<section id="footnotes"><ol>%s</ol></section>' % items
    # A cross-reference into another volume is written relative to the viewer
    # page ("sga1.html#IX.4.10", next to volumes/sga4.html); repoint it from here.
    return XVOL_HREF_RE.sub(r"\1%svolumes/\2" % REL_PAGE, body)


XVOL_HREF_RE = re.compile(r'(<a class="ref" href=")(sga[0-9.]+\.html)')


def chapter_label(ch):
    alias = (ch.get("alias") or "").strip()
    num = (ch.get("number") or "").strip() if ch.get("number") else ""
    if alias and num:
        return alias.title() + " " + num
    return num or ""


def split_book_title(book):
    """'SGA 1 — Revêtements étales…' → ('SGA 1', 'Revêtements étales…').

    Falls back to (book, book) when the em dash is absent."""
    if "—" not in book:
        return book, book
    short, rest = book.split("—", 1)
    return short.strip(), rest.strip()


# The site icon, as three links: the .ico carries a hinted 16px frame for
# non-SVG clients, icon.svg is what modern browsers scale, apple-touch-icon.png
# is the home-screen tile. sizes="32x32" on the .ico is what makes Chrome prefer
# the SVG. All three are relative to root, like every other asset here, so the
# pages keep working from a file:// preview. Built by scripts/build_icons.js.
ICON_LINKS = (
    '<link rel="icon" href="%sassets/favicon.ico" sizes="32x32">\n'
    '<link rel="icon" href="%sassets/icon.svg" type="image/svg+xml">\n'
    '<link rel="apple-touch-icon" href="%sassets/apple-touch-icon.png">'
)


def head_html(lang, title, desc, canon, alts, ogtype, ld, extra="", css=None, ogdesc=None,
              root=""):
    lines = [
        "<!DOCTYPE html>",
        '<html lang="%s">' % lang,
        "<head>",
        '<meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        GTAG,
        "<title>%s</title>" % esc(title),
        '<meta name="description" content="%s">' % esc(desc),
        '<link rel="canonical" href="%s">' % esc(canon),
    ]
    for hl, url in alts:
        lines.append('<link rel="alternate" hreflang="%s" href="%s">' % (hl, esc(url)))
    lines += [
        '<meta property="og:site_name" content="%s">' % esc(SITE_NAME),
        '<meta property="og:type" content="%s">' % ogtype,
        '<meta property="og:title" content="%s">' % esc(title),
        '<meta property="og:description" content="%s">' % esc(ogdesc or desc),
        '<meta property="og:url" content="%s">' % esc(canon),
        '<meta property="og:locale" content="%s">' % ("fr_FR" if lang == "fr" else "en_US"),
        ICON_LINKS % (root, root, root),
        "<style>%s</style>" % (css or CSS),
    ]
    if ld:
        lines.append('<script type="application/ld+json">%s</script>' % jsonld(ld))
    if extra:
        lines.append(extra)
    lines.append("</head>")
    return "\n".join(lines)


# Hop from a page back up to the site root, by where the page is written. Every
# in-page link and asset src is built from this rather than being root-absolute
# ("/…"), so the pages resolve from a file:// preview or a copied-out directory,
# not only from the deployed domain root. Canonical/og:url/hreflang stay absolute.
# index.html and about.html are already at the root and link to each other by name.
REL_HUB = "../"          # read/index.html
REL_PAGE = "../../../"   # read/<vol>/<lang>/<page>.html


def mathjax_html(mj, root):
    cfg = {
        "loader": {"load": ["[custom]/xypic.js"], "paths": {"custom": root + "viewer/vendor/xyjax"}},
        "tex": {
            "packages": {"[+]": (mj or {}).get("packages") or ["xypic", "ams", "color", "mathtools"]},
            "inlineMath": [["\\(", "\\)"]],
            "displayMath": [["\\[", "\\]"]],
            "tags": "none",
            "macros": (mj or {}).get("macros") or {},
        },
        "options": {"enableMenu": False},
    }
    return (
        "<script>window.MathJax = %s;</script>\n" % json.dumps(cfg, ensure_ascii=False)
        + '<script src="%sviewer/vendor/mathjax/tex-svg-full.js" async id="MathJax-script"></script>' % root
    )


def crumbs_html(lang, vol_short, vol_toc_rel, chlabel, ui, root):
    parts = [
        '<a href="%sindex.html">%s</a>' % (root, ui["home"]),
        '<a href="%sread/">%s</a>' % (root, ui["textedition"]),
        '<a href="%s">%s</a>' % (vol_toc_rel, esc(vol_short)),
    ]
    if chlabel:
        parts.append(esc(chlabel))
    return '<nav class="crumbs">%s</nav>' % " › ".join(parts)


def build_volume(slug, counters):
    ddir = ROOT / "data" / slug
    cfg = load(ddir / "config.json")
    manifest = load(ddir / "fr" / "manifest.json")
    shell = "%svolumes/%s.html" % (REL_PAGE, slug)
    mj = cfg.get("mathjax")
    langs = [cfg["baseLang"]] + cfg["rightLangs"]

    # chapter JSON per lang (en mirrors fr ids; missing/empty en pages are skipped)
    chapters = {}
    for lang in langs:
        chapters[lang] = {}
        for ch in manifest["chapters"]:
            p = ddir / lang / "chapters" / ("%s.json" % ch["id"])
            try:
                chapters[lang][ch["id"]] = {pg["id"]: pg for pg in load(p)["pages"]}
            except FileNotFoundError:
                chapters[lang][ch["id"]] = {}

    # ordered (chapter, page_id) sequence, from the manifest
    seq = [(ch, pid) for ch in manifest["chapters"] for pid in ch["page_ids"]]

    urls = []  # (loc, {hreflang: url}) for the sitemap
    for lang in langs:
        ui = UI[lang]
        lcfg = cfg["languages"][lang]
        short, book = lcfg["pageTitle"], lcfg["bookTitle"]
        vol_dir = OUT / slug / lang
        vol_dir.mkdir(parents=True, exist_ok=True)
        present = [(ch, pid) for ch, pid in seq if has_content(chapters[lang][ch["id"]].get(pid))]
        pos = {pid: i for i, (_, pid) in enumerate(present)}

        for ch, pid in present:
            page = chapters[lang][ch["id"]][pid]
            chlabel = chapter_label(ch)
            ptitle = clean_text(page.get("title") or "") or pid
            title = " · ".join(x for x in [chlabel if pid != ch["id"] else None, ptitle] if x)
            title += " — " + short
            desc_bits = [book]
            if chlabel:
                desc_bits.append(chlabel)
            if pid != ch["id"]:
                desc_bits.append(ptitle)
            desc = ", ".join(desc_bits) + ". "
            for b in page.get("blocks") or []:
                if b.get("type") != "heading":
                    t = clean_text(b.get("html") or "")
                    if len(t) > 60:
                        desc += t
                        break
            desc = truncate(desc, 250)

            canon = "%s/read/%s/%s/%s.html" % (SITE, slug, lang, safe_pid(pid))
            alts, alt_map = [], {}
            for al in langs:
                if has_content(chapters[al][ch["id"]].get(pid)):
                    u = "%s/read/%s/%s/%s.html" % (SITE, slug, al, safe_pid(pid))
                    alts.append((al, u))
                    alt_map[al] = u
            if "fr" in alt_map:
                alts.append(("x-default", alt_map["fr"]))

            ld = {
                "@context": "https://schema.org",
                "@type": "Chapter",
                "name": title,
                "url": canon,
                "inLanguage": lang,
                "isPartOf": {
                    "@type": "Book",
                    "name": book,
                    "url": "%s/read/%s/%s/" % (SITE, slug, lang),
                    "author": "A. Grothendieck et al.",
                },
            }
            if ch.get("author"):
                ld["author"] = re.sub(r"^par\s+", "", ch["author"])
            if lang != "fr" and "fr" in alt_map:
                ld["translationOfWork"] = {"@id": alt_map["fr"]}

            i = pos[pid]
            prev_p = present[i - 1] if i > 0 else None
            next_p = present[i + 1] if i + 1 < len(present) else None
            pager = '<nav class="pager"><span>%s</span><span>%s</span><span>%s</span></nav>' % (
                '<a href="%s.html" rel="prev">← %s</a>' % (safe_pid(prev_p[1]), ui["prev"]) if prev_p else "",
                '<a href="./">%s</a>' % ui["toc"],
                '<a href="%s.html" rel="next">%s →</a>' % (safe_pid(next_p[1]), ui["next"]) if next_p else "",
            )
            viewer = '<p class="viewer-link"><a href="%s#%s">%s</a></p>' % (shell, esc(pid), ui["viewer"])

            doc = "\n".join([
                head_html(lang, title, desc, canon, alts, "article", ld, mathjax_html(mj, REL_PAGE),
                          root=REL_PAGE),
                "<body>",
                crumbs_html(lang, short, "./", chlabel, ui, REL_PAGE),
                "<main>",
                page_body_html(page, lang),
                pager,
                viewer,
                "</main>",
                "<script>%s</script>" % XREF_JS.replace("__VIEWER__", shell),
                "</body>",
                "</html>",
            ])
            (vol_dir / (safe_pid(pid) + ".html")).write_text(doc, encoding="utf-8")
            counters["pages"] += 1
            urls.append((canon, alt_map))

        # ---- volume TOC (read/<slug>/<lang>/index.html)
        items = []
        for ch in manifest["chapters"]:
            chlabel = chapter_label(ch)
            first = next((pid for pid in ch["page_ids"] if has_content(chapters[lang][ch["id"]].get(pid))), None)
            ctitle = clean_text(ch.get("title") or "")
            label_html = ("<strong>%s</strong> — " % esc(chlabel)) if chlabel else ""
            if first:
                head = '<a href="%s.html">%s%s</a>' % (safe_pid(first), label_html, esc(ctitle))
            else:
                fr_first = next((pid for pid in ch["page_ids"] if has_content(chapters["fr"][ch["id"]].get(pid))), None)
                head = '%s%s <a href="../fr/%s.html">%s</a>' % (
                    label_html, esc(ctitle), safe_pid(fr_first or ""), ui["fronly"]) if fr_first else label_html + esc(ctitle)
            if ch.get("author"):
                head += ' <span class="toc-author">%s</span>' % esc(ch["author"])
            secs = "".join(
                '<li><a href="%s.html">%s</a></li>' % (safe_pid(pid), esc(clean_text(chapters[lang][ch["id"]][pid].get("title") or pid)))
                for pid in ch["page_ids"]
                if pid != ch["id"] and has_content(chapters[lang][ch["id"]].get(pid))
            )
            items.append("<li>%s%s</li>" % (head, ('<ol class="toc-sections">%s</ol>' % secs) if secs else ""))

        canon = "%s/read/%s/%s/" % (SITE, slug, lang)
        alts = [(al, "%s/read/%s/%s/" % (SITE, slug, al)) for al in langs]
        alts.append(("x-default", "%s/read/%s/fr/" % (SITE, slug)))
        ld = {
            "@context": "https://schema.org", "@type": "Book",
            "name": book, "url": canon, "inLanguage": lang,
            "author": "A. Grothendieck et al.",
            "isPartOf": {"@type": "CreativeWorkSeries", "name": SITE_NAME, "url": SITE + "/"},
        }
        title = "%s — %s" % (book, ui["toc"])
        doc = "\n".join([
            head_html(lang, title, truncate("%s. %s" % (book, ui["sitedesc"]), 250), canon, alts,
                      "website", ld, root=REL_PAGE),
            "<body>",
            crumbs_html(lang, short, "./", "", ui, REL_PAGE),
            "<main>",
            "<h1>%s</h1>" % esc(book),
            '<p class="viewer-link"><a href="%s">%s</a></p>' % (shell, ui["viewer"]),
            '<ol class="toc-chapters">%s</ol>' % "".join(items),
            "</main>",
            "</body>",
            "</html>",
        ])
        (vol_dir / "index.html").write_text(doc, encoding="utf-8")
        counters["tocs"] += 1
        urls.append((canon, {al: u for al, u in alts if al != "x-default"}))
    return urls


GENERATED_BANNER = "<!-- Generated by scripts/build_static_pages.py from data/<vol>/config.json — do not edit by hand. -->"

# Who to write to, and where the sources live. Used by the index.html colophon
# and by the About page, which says the same thing at length.
ORG_URL = "https://github.com/MathTranslation"
ORG_MAIL = "mathtranslation@googlegroups.com"

# Visible page heading; SITE_NAME sits under it as the smaller French work title.
# Distinct from ROOT_TITLE, which is the SEO-live <title>/og:title.
ROOT_H1 = "English translation of Grothendieck's SGA"

ROOT_TITLE = "SGA - French original and English translation"
ROOT_DESC = ("Édition en ligne bilingue du Séminaire de Géométrie Algébrique du Bois-Marie (SGA 1–7) de "
             "A. Grothendieck et collaborateurs : texte intégral français et traduction anglaise, en lecture "
             "parallèle. Bilingual online edition of Grothendieck's SGA seminars: full French text with "
             "English translation.")
ROOT_OGDESC = "Texte intégral français et traduction anglaise de SGA 1, 2, 3, 4, 4½, 5, 6 et 7, en lecture parallèle."

# index.html colophon. Two marks rather than a link list: the copy already names
# the mailing address, so About and GitHub only need to be reachable, not
# described. Both are 16×16 Octicons (info, mark-github) — same grid and mass, so
# they read as a pair. A solid info disc was tried first and outweighed the
# octocat next to it.
ICON_ABOUT = ('<svg viewBox="0 0 16 16" aria-hidden="true">'
              '<path d="M0 8a8 8 0 1 1 16 0A8 8 0 0 1 0 8Zm8-6.5a6.5 6.5 0 1 0 0 13 6.5 6.5 0 0 0 '
              '0-13ZM6.5 7.75A.75.75 0 0 1 7.25 7h1a.75.75 0 0 1 .75.75v2.75h.25a.75.75 0 0 1 0 '
              '1.5h-2a.75.75 0 0 1 0-1.5h.25v-2h-.25a.75.75 0 0 1-.75-.75ZM8 6a1 1 0 1 1 0-2 1 1 0 0 1 0 2Z"/>'
              "</svg>")
ICON_GITHUB = ('<svg viewBox="0 0 16 16" aria-hidden="true">'
               '<path d="M8 0C3.58 0 0 3.58 0 8c0 3.54 2.29 6.53 5.47 7.59.4.07.55-.17.55-.38 '
               '0-.19-.01-.82-.01-1.49-2.01.37-2.53-.49-2.69-.94-.09-.23-.48-.94-.82-1.13-.28-.15-.68-.52-.01-.53.63-.01 '
               '1.08.58 1.23.82.72 1.21 1.87.87 2.33.66.07-.52.28-.87.51-1.07-1.78-.2-3.64-.89-3.64-3.95 '
               '0-.87.31-1.59.82-2.15-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 2.2.82.64-.18 1.32-.27 2-.27s1.36.09 '
               '2 .27c1.53-1.04 2.2-.82 2.2-.82.44 1.1.16 1.92.08 2.12.51.56.82 1.27.82 2.15 0 3.07-1.87 '
               '3.75-3.65 3.95.29.25.54.73.54 1.48 0 1.07-.01 1.93-.01 2.2 0 .21.15.46.55.38A8.013 8.013 0 '
               '0016 8c0-4.42-3.58-8-8-8z"/></svg>')
# Octicons book-16 — same 16×16 grid and visual mass as the two above, so the
# three marks read as one row rather than a set of near-misses.
ICON_BOOK = ('<svg viewBox="0 0 16 16" aria-hidden="true">'
             '<path d="M0 1.75A.75.75 0 0 1 .75 1h4.253c1.227 0 2.317.59 3 1.501A3.743 3.743 0 0 1 '
             '11.006 1h4.245a.75.75 0 0 1 .75.75v10.5a.75.75 0 0 1-.75.75h-4.507a2.25 2.25 0 0 '
             '0-1.591.659l-.622.621a.75.75 0 0 1-1.06 0l-.622-.621A2.25 2.25 0 0 0 5.258 13H.75a.75.75 '
             '0 0 1-.75-.75Zm7.251 10.324.004-5.073-.002-2.253A2.25 2.25 0 0 0 5.003 2.5H1.5v9h3.757a3.75 '
             '3.75 0 0 1 1.994.574ZM8.755 4.75l-.004 7.322a3.752 3.752 0 0 1 1.992-.572H14.5v-9h-3.495a2.25 '
             '2.25 0 0 0-2.25 2.25Z"/></svg>')

# Titles are bilingual because the page is; the copy itself stays English, as the
# <h1> does. The glossary mark is a slot rather than a fixture: a build with no
# data/glossary.json writes no glossary.html, and must not link to one. Order is
# About · Glossary · GitHub — the two internal pages first, the off-site link last.
FOOTER = """<footer>
  <div class="colophon">
    <p>An open-source project, free for everyone. Corrections and suggestions are welcome —
    write to <a href="mailto:%(mail)s">%(mail)s</a>.</p>
    <nav class="links" aria-label="Project">
      <a href="about.html" title="About / À propos" aria-label="About / À propos">%(about)s</a>%(glossary)s
      <a href="%(org)s" title="MathTranslation on GitHub" aria-label="MathTranslation on GitHub">%(github)s</a>
    </nav>
  </div>
</footer>"""

GLOSSARY_MARK = ('\n      <a href="glossary.html" title="Glossary / Glossaire"'
                 ' aria-label="Glossary / Glossaire">%s</a>' % ICON_BOOK)


def build_root_index(cfgs, has_glossary):
    """index.html — landing page, one card per volume.

    Every visible string comes from data/<vol>/config.json: the French and
    English bookTitle and the `version` (source edition) line. Both languages
    are emitted into the HTML — no toggle, no runtime fetch — so crawlers that
    don't run JS still see the full bilingual list."""
    cards = []
    books = []
    for i, slug in enumerate(VOLS):
        cfg = cfgs[slug]
        langs = cfg["languages"]
        fr_book, en_book = langs["fr"]["bookTitle"], langs["en"]["bookTitle"]
        short = langs["fr"]["pageTitle"]
        _, fr_title = split_book_title(fr_book)
        _, en_title = split_book_title(en_book)
        version = (cfg.get("version") or "").strip()
        parts = [
            '<span class="vol-num">%s</span>' % esc(short),
            '<span class="vol-title" lang="fr">%s</span>' % esc(fr_title),
            '<span class="vol-title-en" lang="en">%s</span>' % esc(en_title),
        ]
        card = '<a href="volumes/%s.html">\n      %s\n    </a>' % (slug, "\n      ".join(parts))
        if version:
            eid = "edition-%s" % slug
            card += (
                '\n    <button type="button" class="vol-info" aria-describedby="%s"'
                ' aria-label="Source edition / Édition source">%s</button>'
                '\n    <span class="vol-edition" role="tooltip" id="%s">%s</span>'
                % (eid, ICON_ABOUT, eid, esc(version))
            )
        cards.append('<li class="volume">%s</li>' % card)
        book = {
            "@type": "Book", "name": fr_book, "alternateName": en_book,
            "url": "%s/volumes/%s.html" % (SITE, slug), "inLanguage": ["fr", "en"],
            "author": "A. Grothendieck et al.",
        }
        if version:
            book["isBasedOn"] = version
        books.append({"@type": "ListItem", "position": i + 1, "item": book})

    ld = {
        "@context": "https://schema.org",
        "@graph": [
            {
                "@type": "WebSite", "name": SITE_NAME, "alternateName": "SGA", "url": SITE + "/",
                "inLanguage": ["fr", "en"],
                "about": {"@type": "CreativeWorkSeries", "name": SITE_NAME, "author": "A. Grothendieck et al."},
            },
            {"@type": "ItemList", "name": SITE_NAME, "itemListElement": books},
        ],
    }
    extra = '<link rel="alternate" type="text/plain" href="%s/llms.txt">' % SITE
    head = head_html("fr", ROOT_TITLE, ROOT_DESC, SITE + "/", [], "website", ld,
                     extra=extra, css=ROOT_CSS, ogdesc=ROOT_OGDESC)
    doc = "\n".join([
        head.replace("<!DOCTYPE html>", "<!DOCTYPE html>\n" + GENERATED_BANNER, 1),
        "<body>",
        "<header>",
        '  <h1 lang="en">%s</h1>' % esc(ROOT_H1),
        '  <p class="sitename" lang="fr">%s</p>' % esc(SITE_NAME),
        "</header>",
        "<main>",
        '  <ul class="volumes">',
        "\n".join("    " + c for c in cards),
        "  </ul>",
        "</main>",
        FOOTER % {"mail": ORG_MAIL, "about": ICON_ABOUT, "org": ORG_URL, "github": ICON_GITHUB,
                  "glossary": GLOSSARY_MARK if has_glossary else ""},
        "</body>",
        "</html>",
        "",
    ])
    (ROOT / "index.html").write_text(doc, encoding="utf-8")


ABOUT_TITLE = "About / À propos — Séminaire de Géométrie Algébrique du Bois-Marie (SGA)"
ABOUT_DESC = ("Who maintains this bilingual SGA edition, which source text each volume is built from "
              "(arXiv LaTeX for SGA 1 and 2, Dan Miller's typesetting for SGA 4½, scanned print editions "
              "for the rest), and how the English translation was produced.")


def build_about(has_glossary):
    """about.html — provenance and contact, English then French.

    One page carries both languages (rather than an fr/en pair like read/) because
    it is short and the two halves say the same thing; the <html lang> is English
    and the French half is marked lang="fr" so crawlers segment it correctly."""
    ld = {
        "@context": "https://schema.org",
        "@type": "AboutPage",
        "name": "About / À propos",
        "url": SITE + "/about.html",
        "inLanguage": ["en", "fr"],
        "mainEntity": {
            "@type": "Organization",
            "name": "MathTranslation",
            "url": ORG_URL,
            "email": ORG_MAIL,
        },
        "about": {"@type": "CreativeWorkSeries", "name": SITE_NAME, "author": "A. Grothendieck et al."},
    }
    head = head_html("en", ABOUT_TITLE, ABOUT_DESC, SITE + "/about.html", [], "website", ld,
                     css=CSS + ABOUT_CSS)
    # Not GENERATED_BANNER: this page's copy lives in build_about, not in the configs.
    banner = "<!-- Generated by scripts/build_static_pages.py (build_about) — do not edit by hand. -->"
    en = [
        '<section class="lang" lang="en">',
        "<h1>About this project</h1>",
        "<p>This is an open-source project, available for free for everyone. It is maintained by the "
        '<a href="%s">MathTranslation</a> organization. Corrections and suggestions '
        'are very welcome — write to <a href="mailto:%s" class="contact">%s</a>.</p>' % (ORG_URL, ORG_MAIL, ORG_MAIL),
        "<h2>Sources</h2>",
        "<p>SGA 1 and SGA 2 are built from the LaTeX sources published on arXiv "
        '(<a href="https://arxiv.org/abs/math/0206203">math/0206203</a> and '
        '<a href="https://arxiv.org/abs/math/0511279">math/0511279</a>). SGA 4½ is built from the '
        'LaTeX edition typeset by Dan Miller (<a href="https://github.com/NomiL/sga4.5">NomiL/sga4.5</a>). '
        "The remaining volumes were transcribed from scanned PDFs of the published editions — the "
        "Springer <i>Lecture Notes in Mathematics</i> volumes, and for SGA 3 the revised 2008–2011 "
        're-edition. The exact edition used for each volume is listed on the <a href="index.html">home page</a>.</p>',
        "<h2>Translation</h2>",
        "<p>The English translation was produced with Claude Opus 4.8 and ChatGPT 5.6 Sol. The French "
        "text is the reference: where the two disagree, trust the French. We plan to re-translate the "
        "corpus for better quality as stronger models are released.</p>",
        '<p>Terminology is held to one rendering across all eight volumes; the whole list is on the '
        '<a href="glossary.html">glossary page</a>.</p>' if has_glossary else "",
        "</section>",
    ]
    fr = [
        '<section class="lang" lang="fr">',
        "<h1>À propos de ce projet</h1>",
        "<p>Ce projet est libre et open source, disponible gratuitement pour tous. Il est maintenu par l'organisation "
        '<a href="%s">MathTranslation</a>. Toute correction ou suggestion est '
        'la bienvenue à <a href="mailto:%s" class="contact">%s</a>.</p>' % (ORG_URL, ORG_MAIL, ORG_MAIL),
        "<h2>Sources</h2>",
        "<p>SGA 1 et SGA 2 sont composés à partir des sources LaTeX publiées sur arXiv "
        '(<a href="https://arxiv.org/abs/math/0206203">math/0206203</a> et '
        '<a href="https://arxiv.org/abs/math/0511279">math/0511279</a>). SGA 4½ reprend l\'édition LaTeX '
        'composée par Dan Miller (<a href="https://github.com/NomiL/sga4.5">NomiL/sga4.5</a>). Les autres '
        "volumes ont été transcrits à partir des PDF numérisés des éditions publiées — les volumes Springer "
        "<i>Lecture Notes in Mathematics</i>, et pour SGA 3 la réédition révisée 2008–2011. L'édition exacte "
        'de chaque volume est indiquée sur la <a href="index.html">page d\'accueil</a>.</p>',
        "<h2>Traduction</h2>",
        "<p>La traduction anglaise a été réalisée avec Claude Opus 4.8 et ChatGPT 5.6 Sol. Le texte français "
        "fait foi : en cas de divergence, c'est lui qui prime. Nous prévoyons de retraduire l'ensemble du "
        "corpus à mesure que paraîtront des modèles plus performants.</p>",
        "<p>La terminologie est unifiée sur l'ensemble des huit volumes ; la liste complète se trouve "
        'sur la <a href="glossary.html">page du glossaire</a>.</p>' if has_glossary else "",
        "</section>",
    ]
    doc = "\n".join([
        head.replace("<!DOCTYPE html>", "<!DOCTYPE html>\n" + banner, 1),
        "<body>",
        '<nav class="crumbs"><a href="index.html">Accueil / Home</a></nav>',
        "<main>",
        "\n".join(p for p in en if p),
        "\n".join(p for p in fr if p),
        '<p class="credits">Mathematics is rendered with '
        '<a href="https://www.mathjax.org/">MathJax 3</a> (Apache-2.0) and '
        '<a href="https://github.com/sonoisa/XyJax-v3">XyJax-v3</a> (MIT), both bundled with the viewer.</p>',
        "</main>",
        "</body>",
        "</html>",
        "",
    ])
    (ROOT / "about.html").write_text(doc, encoding="utf-8")


# ---------------------------------------------------------------------------
# /glossary.html
#
# data/glossary.json is the cross-book FR→EN terminology list maintained upstream
# in sga-data (scripts/glossary_*.py) and copied in verbatim by
# scripts/sync_data.sh. It is input only: writing to it from here would survive
# exactly until the next sync. Upstream renders the same data as a Markdown table
# (sga-data/glossary/GLOSSARY.md); this is the reader's view of it.

GLOSSARY_PATH = ROOT / "data" / "glossary.json"


def load_glossary():
    """The entry list from data/glossary.json, or [] when the file is absent.

    Absent is a legitimate state, not an error: the file arrives with
    scripts/sync_data.sh, so a clone that has not synced yet must still be able to
    rebuild index.html and read/. Every consumer of the list — the page, the
    sitemap entry, the llms.txt section, the footer mark — is skipped together in
    that case, so a build without the data ships no link to a page it did not
    write."""
    if not GLOSSARY_PATH.exists():
        print("glossary: data/glossary.json missing — glossary.html skipped", file=sys.stderr)
        return []
    return load(GLOSSARY_PATH).get("entries") or []


def sort_key_fr(term):
    """Accent-insensitive French collation key, with the raw headword as tiebreak.

    Reproduces sort_key_fr from sga-data/scripts/glossary_lib.py — the order the
    upstream GLOSSARY.md is already in — rather than importing it: sga-data is a
    submodule of *data*, and nothing in scripts/ has ever imported code from it. A
    cross-repo import is a build that breaks whenever the submodule is not checked
    out; this is two lines.

    NFKD, not NFD: compatibility decomposition is what folds the script ℓ of
    «ℓ-adique» onto a plain l, which is the only place a reader would look for it.
    Stripping the combining marks then files «étale» under E rather than after Z,
    and lowercasing files the capitalised headwords («Théorème», «Conjecture»)
    among their lowercase neighbours instead of in a block ahead of them. The raw
    headword is the second component so entries that fold to the same key keep a
    fixed order no matter what order they arrive in."""
    folded = unicodedata.normalize("NFKD", term.lower())
    return ("".join(c for c in folded if not unicodedata.combining(c)), term)


NONWORD_RE = re.compile(r"[^a-z0-9]+")


def glossary_slug(entry):
    """Stable fragment id for one entry: «étale» → t-etale.

    Built from the same folded key as the sort, so it is plain ASCII and does not
    move when an accent does. The category prefix is what keeps it unique: nine
    words («théorème», «proposition», «lemme», …) are both a mathematical term and
    a theorem-kind heading, and the two sections would otherwise claim the same
    id."""
    stem = NONWORD_RE.sub("-", sort_key_fr(entry["fr"])[0]).strip("-")
    return ("h-" if entry["category"] == "heading" else "t-") + stem


def glossary_cite_html(cite, shorts, targets, unresolved):
    """One `seen` citation → a deep link into the viewer, or plain text.

    The syntax is `book:anchorId` or `book:pageId#blockIndex` (sga-data's
    glossary_lib). Split on the *first* ':' only — sga4.5's page ids carry one of
    their own, so `sga4.5:VIII:1#71` is page `VIII:1` of sga4.5 — and drop the
    `#N` suffix, which is a block ordinal inside the page that the viewer's
    resolveHash() has no way to target.

    What is left is exactly what that function accepts as a hash: a page id, or a
    key of the volume's anchor_index. A couple of the citations name ids that no
    longer exist upstream, so they render as text. An unresolvable hash does not
    fail visibly in the viewer — it silently lands the reader on the volume's
    default page — and a reference they can look up by hand beats a link that lies.

    quote(safe="") rather than a bare fragment: the ids are all [-.0-9:A-Za-z]
    today, and percent-encoding round-trips through the viewer's
    decodeURIComponent unchanged, so nothing upstream can ever add a character
    that breaks out of the href."""
    vol, _, rest = cite.partition(":")
    target = rest.split("#", 1)[0]
    label = "%s %s" % (shorts.get(vol, vol), target)
    if target not in targets.get(vol, ()):
        unresolved.append(cite)
        return '<span class="g-dead">%s</span>' % esc(label)
    return '<a href="volumes/%s.html#%s">%s</a>' % (vol, quote(target, safe=""), esc(label))


def glossary_entry_html(e, shorts, targets, unresolved):
    """One entry as a dt/dd pair wrapped in its own div.

    <dl> is the element a glossary is for, and a <dl> whose children are <div>s is
    the HTML5 way to make one term and its description addressable as a unit —
    which is what the filter shows and hides, what GLOSSARY_CSS lays out as two
    columns, and what carries the id so a single term can be linked to. A <table>
    was the other candidate and cannot hold a 500-character usage note on a phone.

    The class names are load-bearing twice: the stylesheet positions from them and
    the filter builds each entry's search text from .g-fr/.g-pos/.g-forms/.g-en/
    .g-alt/.g-note — deliberately not .g-seen, so typing "sga3" does not silently
    become a volume filter.

    Citations are deduplicated on the part before the '#': a few entries cite two
    different blocks of the same page, which collapse to the same link once the
    block ordinal is dropped. dict.fromkeys keeps the upstream order."""
    dt = ['<span class="g-fr">%s</span>' % esc(e["fr"])]
    if e.get("pos"):
        dt.append('<span class="g-pos">%s</span>' % esc(e["pos"]))
    if e.get("fr_forms"):
        dt.append('<span class="g-forms">%s</span>' % esc(", ".join(e["fr_forms"])))
    dd = ['<span class="g-en">%s</span>' % esc(e["en"])]
    if e.get("en_accept"):
        dd.append('<span class="g-alt">also %s</span>' % esc(", ".join(e["en_accept"])))
    if e.get("note"):
        dd.append('<p class="g-note">%s</p>' % esc(e["note"]))
    seen = list(dict.fromkeys(c.split("#", 1)[0] for c in e.get("seen") or []))
    if seen:
        dd.append('<p class="g-seen">%s</p>' % " · ".join(
            glossary_cite_html(c, shorts, targets, unresolved) for c in seen))
    return ('<div class="g-entry" id="%s"><dt lang="fr">%s</dt><dd>%s</dd></div>'
            % (glossary_slug(e), "".join(dt), "".join(dd)))


# The filter is progressive enhancement in both directions: the form is emitted
# hidden and this is what reveals it, and every entry is already on the page and
# in the crawler's index whether it runs or not. Self-contained IIFE, no
# dependencies, no fetch — the data it filters is the DOM it was served, which is
# also why nothing here needs a scripts/stamp_version.sh cache-buster.
GLOSSARY_JS = """
(function () {
  var form = document.querySelector('.g-filter');
  // Not g-q: the letter sections take the ids g-a … g-v, so a search box called
  // g-q would collide with the Q section and getElementById would hand this input
  // back to the A–Z greying loop below — leaving Q lit no matter what.
  var input = document.getElementById('g-query');
  if (!form || !input || !''.normalize) return;
  var slice = function (s) { return Array.prototype.slice.call(document.querySelectorAll(s)); };
  var entries = slice('.g-entry'), groups = slice('.g-group'),
      parts = slice('.g-part'), jumps = slice('.g-az a');
  var count = document.querySelector('.g-count');
  var empty = document.querySelector('.g-empty');

  // Fold to a comparison form: NFKD splits every letter from its accents, the
  // range drops the combining marks, lowercase does the rest — so "etale" finds
  // «étale» and "Faisceau" finds «faisceau». NFKD rather than NFD because
  // compatibility decomposition is also what maps the script ℓ of «ℓ-adique»
  // onto a plain l; the build-time sort key folds identically, on purpose.
  function fold(s) {
    return s.normalize('NFKD').replace(/[\\u0300-\\u036f]/g, '').toLowerCase();
  }

  // One folded haystack per entry, built once. Read out of the DOM rather than
  // off a data- attribute: the same text in an attribute would add ~100 kB to a
  // page that already carries it in the markup.
  var hay = entries.map(function (el) {
    var bits = el.querySelectorAll('.g-fr, .g-pos, .g-forms, .g-en, .g-alt, .g-note');
    var s = '';
    for (var i = 0; i < bits.length; i++) s += bits[i].textContent + ' ';
    return fold(s);
  });

  function apply(q) {
    // Every whitespace-separated word must occur somewhere in the entry, in any
    // order, so "etale morphisme" finds «morphisme étale».
    var words = fold(q).split(/\\s+/).filter(Boolean);
    var shown = 0, i, j, ok;
    for (i = 0; i < entries.length; i++) {
      ok = true;
      for (j = 0; j < words.length; j++) {
        if (hay[i].indexOf(words[j]) < 0) { ok = false; break; }
      }
      entries[i].hidden = !ok;
      if (ok) shown++;
    }
    // Roll the state up so no letter heading and no section heading is left
    // standing over nothing.
    for (i = 0; i < groups.length; i++) {
      groups[i].hidden = !groups[i].querySelector('.g-entry:not([hidden])');
    }
    for (i = 0; i < parts.length; i++) {
      parts[i].hidden = !parts[i].querySelector('.g-group:not([hidden])');
    }
    for (i = 0; i < jumps.length; i++) {
      var sec = document.getElementById(jumps[i].getAttribute('href').slice(1));
      jumps[i].className = (sec && sec.hidden) ? 'is-empty' : '';
    }
    count.textContent = words.length ? shown + ' / ' + entries.length
                                     : entries.length + ' entries';
    empty.hidden = shown > 0;
  }

  // Coalesced to one pass per frame rather than debounced on a timer: the work is
  // a few hundred substring tests and always lands inside the frame, so a delay
  // would buy nothing and make the list feel like it lags the keystroke.
  var frame = 0;
  input.addEventListener('input', function () {
    if (frame) cancelAnimationFrame(frame);
    frame = requestAnimationFrame(function () { frame = 0; apply(input.value); });
  });
  input.addEventListener('keydown', function (e) {
    if (e.key === 'Escape' && input.value) { input.value = ''; apply(''); }
  });
  form.addEventListener('submit', function (e) { e.preventDefault(); });

  apply('');
  form.hidden = false;
})();
"""

GLOSSARY_TITLE = "Glossary français → English — SGA (Séminaire de Géométrie Algébrique du Bois-Marie)"
# The counts come from the data, like index.html's cards: a hand-written "521
# terms" in a meta description is a number that goes stale in silence.
GLOSSARY_DESC = ("The French→English terminology of this bilingual edition of Grothendieck's SGA, in one "
                 "page: %d mathematical terms and %d theorem-kind headings, with accepted variants, "
                 "usage notes and exemplar occurrences linked into the text.")
GLOSSARY_OGDESC = ("Glossaire français → anglais du SGA : %d termes mathématiques et %d intitulés "
                   "d'énoncés, avec variantes acceptées et occurrences liées.")


def build_glossary(entries, cfgs, manifests):
    """glossary.html — the whole bilingual term list, rendered at build time.

    Every entry is in the HTML for the same reason read/ exists: the page has to
    be complete for a crawler that runs no JS and for a reader whose JS failed.
    The filter box only ever hides rows that were already served, so there is
    nothing to fetch at runtime and nothing to cache-bust."""
    if not entries:
        return 0
    shorts = {s: cfgs[s]["languages"]["fr"]["pageTitle"] for s in VOLS}
    # Everything the viewer's resolveHash() will accept, per volume: the manifest
    # anchor index plus the page ids themselves (it tries pageToChapter first).
    targets = {}
    for slug in VOLS:
        m = manifests[slug]
        t = set(m.get("anchor_index") or {})
        for ch in m["chapters"]:
            t.update(ch["page_ids"])
        targets[slug] = t
    unresolved = []

    terms = sorted((e for e in entries if e["category"] == "term"), key=lambda e: sort_key_fr(e["fr"]))
    headings = sorted((e for e in entries if e["category"] == "heading"), key=lambda e: sort_key_fr(e["fr"]))

    # Letter groups keyed on the folded sort key, not the raw first character, or
    # the group headings would disagree with the order inside them: «étale»
    # belongs under E and «Théorème» under T. Built from the data, so the A–Z row
    # carries the letters that have entries and not the five that never will.
    groups, order = {}, []
    for e in terms:
        k = sort_key_fr(e["fr"])[0][:1]
        if k not in "abcdefghijklmnopqrstuvwxyz":
            k = "0"
        if k not in groups:
            groups[k] = []
            order.append(k)
        groups[k].append(e)

    az = "".join('<a href="#g-%s">%s</a>' % (k, esc(k.upper())) for k in order)
    tsecs = "\n".join(
        '<section class="g-group" id="g-%s"><h3>%s</h3><dl class="glossary">\n%s\n</dl></section>'
        % (k, esc(k.upper()),
           "\n".join(glossary_entry_html(e, shorts, targets, unresolved) for e in groups[k]))
        for k in order)
    hsec = ('<section class="g-group"><dl class="glossary">\n%s\n</dl></section>'
            % "\n".join(glossary_entry_html(e, shorts, targets, unresolved) for e in headings))

    canon = SITE + "/glossary.html"
    # DefinedTerm for the mathematical terms only. The theorem-kind headings are a
    # typesetting convention («Proposition» → "Proposition"), not terms of the
    # subject, and claiming otherwise would put non-terms in front of anything
    # that reads this set as vocabulary.
    ld = {
        "@context": "https://schema.org",
        "@type": "DefinedTermSet",
        "name": "SGA translation glossary (français → English)",
        "url": canon,
        "inLanguage": ["fr", "en"],
        "about": {"@type": "CreativeWorkSeries", "name": SITE_NAME, "author": "A. Grothendieck et al."},
        "hasDefinedTerm": [
            {"@type": "DefinedTerm", "name": e["fr"], "inLanguage": "fr",
             "description": e["en"] + ((" — " + e["note"]) if e.get("note") else ""),
             "url": "%s#%s" % (canon, glossary_slug(e))}
            for e in terms],
    }
    head = head_html("en", GLOSSARY_TITLE, GLOSSARY_DESC % (len(terms), len(headings)), canon, [],
                     "website", ld, css=CSS + GLOSSARY_CSS,
                     ogdesc=GLOSSARY_OGDESC % (len(terms), len(headings)))
    banner = ("<!-- Generated by scripts/build_static_pages.py (build_glossary) from "
              "data/glossary.json — do not edit by hand. -->")
    doc = "\n".join([
        head.replace("<!DOCTYPE html>", "<!DOCTYPE html>\n" + banner, 1),
        "<body>",
        '<nav class="crumbs"><a href="index.html">Accueil / Home</a></nav>',
        "<main>",
        "<h1>Glossaire / Glossary</h1>",
        '<p class="g-intro" lang="en">Showing the mathematical terms used for the translation.</p>',
        '<div class="g-tools">',
        '  <form class="g-filter" role="search" hidden>',
        '    <input id="g-query" type="search" autocomplete="off" spellcheck="false"'
        ' aria-label="Search" placeholder="Search">',
        '    <span class="g-count" role="status"></span>',
        "  </form>",
        '  <nav class="g-az" aria-label="Jump to letter / Aller à la lettre">%s</nav>' % az,
        "</div>",
        '<p class="g-empty" hidden>No match / Aucun résultat</p>',
        '<section class="g-part">',
        tsecs,
        "</section>",
        '<section class="g-part">',
        "<h2>Theorem-kind headings / Intitulés d'énoncés</h2>",
        hsec,
        "</section>",
        "</main>",
        "<script>%s</script>" % GLOSSARY_JS,
        "</body>",
        "</html>",
        "",
    ])
    (ROOT / "glossary.html").write_text(doc, encoding="utf-8")
    if unresolved:
        # Upstream drift, not a bug here: the ids were valid when the citation was
        # recorded. Named so a data sync that breaks more of them is visible.
        print("glossary: %d citation(s) unresolved, rendered as plain text: %s"
              % (len(unresolved), ", ".join(sorted(set(unresolved)))), file=sys.stderr)
    return len(entries)


def build_hub(vol_titles, has_glossary):
    """read/index.html — bilingual hub + short prose about the edition."""
    rows = []
    for slug in VOLS:
        short, rest = split_book_title(vol_titles[slug]["fr"])
        rows.append(
            '<li><strong>%s</strong> — %s<br><a href="%s/fr/">Texte français</a> · '
            '<a href="%s/en/">English translation</a> · <a href="%svolumes/%s.html">fr ∥ en</a></li>'
            % (esc(short), esc(rest), slug, slug, REL_HUB, slug)
        )
    canon = SITE + "/read/"
    ld = {
        "@context": "https://schema.org", "@type": "CreativeWorkSeries",
        "name": SITE_NAME, "url": SITE + "/", "author": "A. Grothendieck et al.",
        "inLanguage": ["fr", "en"],
    }
    doc = "\n".join(line for line in [
        head_html("fr", "SGA — Édition texte / Text edition", UI["fr"]["sitedesc"], canon, [],
                  "website", ld, root=REL_HUB),
        "<body>",
        '<nav class="crumbs"><a href="%sindex.html">Accueil / Home</a></nav>' % REL_HUB,
        "<main>",
        "<h1>Édition texte / Text edition</h1>",
        "<p>%s</p>" % esc(UI["fr"]["sitedesc"]),
        '<p lang="en">%s The French text is the reference; the English translation is machine-assisted '
        "and reviewed section by section. Each page below is plain HTML (math rendered with MathJax) and "
        "links into the side-by-side bilingual viewer.</p>" % esc(UI["en"]["sitedesc"]),
        '<ul class="volumes" style="list-style:none;padding:0">%s</ul>'
        % "".join('<li style="margin:.9rem 0">%s</li>' % r[4:-5] for r in rows),
        ('<p>Les termes français et leur rendu anglais : <a href="%sglossary.html">glossaire '
         'français → English</a>.</p>' % REL_HUB) if has_glossary else "",
        "</main>",
        "</body>",
        "</html>",
    ] if line)
    (OUT / "index.html").write_text(doc, encoding="utf-8")


def build_sitemap(urls):
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" xmlns:xhtml="http://www.w3.org/1999/xhtml">',
    ]
    for loc, alt_map in urls:
        lines.append("<url><loc>%s</loc>" % esc(loc))
        if alt_map and len(alt_map) > 1:
            for al, u in sorted(alt_map.items()):
                lines.append('<xhtml:link rel="alternate" hreflang="%s" href="%s"/>' % (al, esc(u)))
            if "fr" in alt_map:
                lines.append('<xhtml:link rel="alternate" hreflang="x-default" href="%s"/>' % esc(alt_map["fr"]))
        lines.append("</url>")
    lines.append("</urlset>")
    (ROOT / "sitemap.xml").write_text("\n".join(lines), encoding="utf-8")


# AI agents that fetch pages to answer user queries or build search indexes: allowed.
AI_SEARCH_AGENTS = [
    "OAI-SearchBot",       # OpenAI search index
    "ChatGPT-User",        # OpenAI, user-triggered fetches
    "Claude-SearchBot",    # Anthropic search index
    "Claude-User",         # Anthropic, user-triggered fetches
    "PerplexityBot",       # Perplexity search index
    "Perplexity-User",     # Perplexity, user-triggered fetches
    "DuckAssistBot",       # DuckDuckGo AI answers
    "MistralAI-User",      # Mistral, user-triggered fetches
]

# Crawlers that collect pages as LLM training data: not allowed.
AI_TRAINING_AGENTS = [
    "GPTBot",                        # OpenAI training
    "ClaudeBot",                     # Anthropic training
    "anthropic-ai",                  # Anthropic (legacy token)
    "Google-Extended",               # Gemini training (does not affect Google Search)
    "Applebot-Extended",             # Apple Intelligence training (Applebot search still allowed)
    "Meta-ExternalAgent",            # Meta AI training
    "FacebookBot",                   # Meta (legacy token)
    "CCBot",                         # Common Crawl (primary source of training corpora)
    "Bytespider",                    # ByteDance
    "cohere-ai",
    "cohere-training-data-crawler",
    "AI2Bot",                        # Allen Institute for AI
    "Diffbot",
    "omgili",                        # webz.io data reseller
    "omgilibot",
    "PanguBot",                      # Huawei
    "Timpibot",
    "img2dataset",
]


def build_robots():
    lines = ["# AI search / assistant agents (answering user queries): welcome."]
    lines += ["User-agent: %s" % ua for ua in AI_SEARCH_AGENTS]
    lines += ["Allow: /", ""]
    lines += ["# AI training-data crawlers: not allowed."]
    lines += ["User-agent: %s" % ua for ua in AI_TRAINING_AGENTS]
    lines += ["Disallow: /", ""]
    lines += ["# Everyone else (including classic search engines)."]
    lines += ["User-agent: *", "Allow: /", ""]
    lines += ["Sitemap: %s/sitemap.xml" % SITE]
    (ROOT / "robots.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")


def build_llms(vol_titles, counters, glossary):
    lines = [
        "# %s (SGA)" % SITE_NAME,
        "",
        "> Complete bilingual online edition of the SGA seminars (A. Grothendieck and collaborators, "
        "1960–1969): full French text and English translation of SGA 1, 2, 3, 4, 4½, 5, 6 and 7 — "
        "%d sections across %d chapters. Static HTML under /read/ (math as raw TeX in \\( \\) / \\[ \\] "
        "delimiters); an interactive side-by-side bilingual viewer at /volumes/sga<N>.html." % (
            counters["pages"], counters["chapters"]),
        "",
        "## Volumes (static text edition)",
        "",
    ]
    for slug in VOLS:
        short, rest = split_book_title(vol_titles[slug]["fr"])
        lines.append("- [%s](%s/read/%s/fr/): %s — [English](%s/read/%s/en/)"
                     % (short, SITE, slug, rest, SITE, slug))
    if glossary:
        terms = sum(1 for e in glossary if e["category"] == "term")
        lines += [
            "",
            "## Glossary (français → English)",
            "",
            "- [Glossary](%s/glossary.html): the canonical English rendering of every French term used "
            "across the eight volumes — %d mathematical terms and %d theorem-kind headings, with "
            "accepted variants, usage notes and exemplar occurrences linked into the text. This is the "
            "terminology the translation is held to; prefer it over an ad-hoc rendering."
            % (SITE, terms, len(glossary) - terms),
        ]
    lines += [
        "",
        "## Data API (CORS-open JSON)",
        "",
        "- Per-volume manifest: %s/data/<vol>/fr/manifest.json (vol ∈ %s)" % (SITE, ", ".join(VOLS)),
        "- Chapter content: %s/data/<vol>/<lang>/chapters/<chapterId>.json (lang ∈ fr, en); "
        "each page is a list of HTML blocks with stable ids." % SITE,
    ]
    if glossary:
        lines.append("- Glossary: %s/data/glossary.json — one record per term, "
                     "{fr, en, category, en_accept?, fr_forms?, pos?, note?, seen[]}; a `seen` entry "
                     "cites an occurrence as `book:anchorId` or `book:pageId#blockIndex`." % SITE)
    lines += [
        "- Full-text search index: %s/search/<vol>-<lang>.json — one flat record per block, "
        "[pageIndex, blockIndex, typeIndex, anchorId, printedLabel, text], with math kept as "
        "raw TeX; %s/search/titles.json holds every chapter/section title across all volumes."
        % (SITE, SITE),
        "",
        "## Viewer",
        "",
        "- Side-by-side bilingual reading: %s/volumes/sga4.html#I-1 (hash = section or anchor id)" % SITE,
        "",
        "## About",
        "",
        "- [About / À propos](%s/about.html): open-source project maintained by the MathTranslation "
        "organization (%s, corrections to %s). SGA 1 and 2 are set from the arXiv LaTeX sources "
        "(math/0206203, math/0511279), SGA 4½ from Dan Miller's typesetting (github.com/NomiL/sga4.5), "
        "the other volumes transcribed from scanned print editions. The English translation was produced "
        "with Claude Opus 4.8 and ChatGPT 5.6 Sol; the French text is the reference."
        % (SITE, ORG_URL, ORG_MAIL),
        "",
    ]
    (ROOT / "llms.txt").write_text("\n".join(lines), encoding="utf-8")


def main():
    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir()
    counters = {"pages": 0, "tocs": 0, "chapters": 0}
    glossary = load_glossary()
    urls = [(SITE + "/", None), (SITE + "/read/", None), (SITE + "/about.html", None)]
    if glossary:
        urls.append((SITE + "/glossary.html", None))
    urls += [("%s/volumes/%s.html" % (SITE, s), None) for s in VOLS]
    # The fr manifest is read once and kept: build_glossary needs the same anchor
    # index to turn a `seen` citation into a viewer link that actually resolves.
    cfgs, vol_titles, manifests = {}, {}, {}
    for slug in VOLS:
        cfg = load(ROOT / "data" / slug / "config.json")
        cfgs[slug] = cfg
        vol_titles[slug] = {l: d["bookTitle"] for l, d in cfg["languages"].items()}
        manifests[slug] = load(ROOT / "data" / slug / "fr" / "manifest.json")
        counters["chapters"] += len(manifests[slug]["chapters"])
        urls += build_volume(slug, counters)
    build_root_index(cfgs, bool(glossary))
    build_about(bool(glossary))
    n_gloss = build_glossary(glossary, cfgs, manifests)
    build_hub(vol_titles, bool(glossary))
    build_sitemap(urls)
    build_robots()
    build_llms(vol_titles, counters, glossary)
    print("index.html (%d volumes); read/: %d section pages, %d TOC pages (+hub); "
          "glossary.html: %d entries; sitemap.xml: %d URLs; robots.txt, llms.txt written."
          % (len(VOLS), counters["pages"], counters["tocs"], n_gloss, len(urls)))


if __name__ == "__main__":
    sys.exit(main())

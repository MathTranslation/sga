#!/usr/bin/env python3
"""Build the landing page (index.html), the About page (about.html) and the static
text edition (read/) from data/<vol>/<lang>/ JSON, plus sitemap.xml, robots.txt
and llms.txt.

index.html and about.html are generated, not hand-written: index.html's per-volume
cards (French title, English title, source edition) all come from
data/<vol>/config.json, and its "exposé of the day" card from
data/summaries.json, so they cannot drift from the data. Edit the configs — or
ROOT_CSS / build_root_index / build_about here — never the HTML itself.

Why: the interactive viewer renders everything client-side from JSON, so search
engines and AI crawlers (which mostly don't execute JS) see empty shells. This
script emits one plain-HTML page per section (the same block HTML the viewer
shows, MathJax-rendered via the vendored libs), each with a real <title>, meta
description, canonical URL, fr/en hreflang pair, prev/next links and a deep
link back into the viewer.

Idempotent: read/ is wiped and regenerated on every run; output is deterministic
apart from which exposé index.html features, drawn from the build date (set
SGA_BUILD_DATE to pin it). Run after any data/ change:

    scripts/build_static_pages.py

Or let the pre-commit hook do it (recreate on a fresh clone — see also
scripts/stamp_version.sh, which documents the other half of the same hook):

    if git diff --cached --name-only | grep -qE '^(data/|scripts/build_static_pages\\.py)'; then
      scripts/build_static_pages.py || exit 1
      git add index.html about.html read sitemap.xml robots.txt llms.txt
    fi

The same hook has a third block for scripts/build_search_index.py, which rebuilds
the client-side search index from the same data.
"""
import hashlib
import html
import json
import os
import re
import shutil
import sys
from datetime import date
from pathlib import Path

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

# The "exposé of the day" card, above the volume list. Same paper and border as a
# volume card, with an accent edge so it reads as the one thing on the page that
# changes. Its two languages are stacked in the markup and one is hidden by
# [data-lang] once the script has run; with no script both show, which is the
# same bilingual pairing the volume cards use. Only emitted when there is a card
# to style.
#
# The card leads with the summary, not the title: the summary is the reason to
# open the exposé, the title is only its name. So the head line carries both what
# the card is and which exposé it is (kicker · reference, one register, two
# weights), the summary follows as the body, and the title comes last as the
# label of the "read more" link — small and set to the right, because by then it
# is a way out of the card rather than part of the reading. The separator hangs
# off the kicker rather than leading the reference so a wrap leaves it at the end
# of a line, not the start of one.
FEATURED_CSS = """
  .featured { border: 1px solid var(--border); border-left: 4px solid var(--accent); border-radius: 6px;
    background: #fff; padding: 1.1rem 1.4rem 1.2rem; margin-bottom: 1.6rem; }
  .feat-head { display: flex; justify-content: space-between; align-items: baseline; gap: .6rem;
    flex-wrap: wrap; margin-bottom: .5rem; }
  .feat-heading { display: flex; align-items: baseline; flex-wrap: wrap; gap: 0 .45rem; min-width: 0; }
  .feat-kicker { font-weight: 700; color: var(--accent); font-size: .85rem; letter-spacing: .05em; text-transform: uppercase; }
  .feat-kicker::after { content: "·"; margin-left: .45rem; color: var(--muted); font-weight: 400; }
  .feat-ref { font-size: .8rem; color: var(--muted); letter-spacing: .05em; text-transform: uppercase; }
  .feat-actions { display: flex; gap: .4rem; flex-shrink: 0; }
  .feat-btn { font: inherit; font-size: .78rem; color: var(--muted); background: var(--sidebar-bg);
    border: 1px solid var(--border); border-radius: 4px; padding: .15rem .55rem; cursor: pointer; }
  .feat-btn:hover, .feat-btn:focus-visible { color: var(--text); border-color: var(--muted); }
  .feat-summary { font-size: 1.05rem; }
  .feat-summary p { margin: 0; }
  .feat-summary p + p { margin-top: .6rem; }
  .feat-summary + .feat-summary { margin-top: .6rem; }
  .feat-link { display: block; margin-top: .9rem; text-align: right; text-decoration: none; color: var(--text); }
  .feat-more { display: block; font-size: .85rem; }
  .feat-more + .feat-more { margin-top: .25rem; }
  .feat-cta { font-weight: 700; color: var(--accent); }
  .feat-title { font-style: italic; color: var(--muted); }
  .feat-link:hover .feat-cta, .feat-link:focus-visible .feat-cta { text-decoration: underline; }
  .feat-link:hover .feat-title, .feat-link:focus-visible .feat-title { color: var(--text); }
  .featured[data-lang="en"] [lang="fr"], .featured[data-lang="fr"] [lang="en"] { display: none; }
  /* Below this the two no longer fit on one line, so stack them on purpose
     rather than let them wrap and strand the separator at a line end. */
  @media (max-width: 30rem) {
    .feat-heading { flex-direction: column; }
    .feat-kicker::after { content: none; }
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

PARA_RE = re.compile(r"\n\s*\n")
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
    return body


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
    '<link rel="icon" href="%sfavicon.ico" sizes="32x32">\n'
    '<link rel="icon" href="%sicon.svg" type="image/svg+xml">\n'
    '<link rel="apple-touch-icon" href="%sapple-touch-icon.png">'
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
    shell = "%s%s.html" % (REL_PAGE, slug)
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

# The day the landing page's featured exposé is drawn for. Build date, not a data
# mtime: the visitor's own date takes over as soon as the script below runs, so
# this only has to be a plausible "today" for the crawler and the no-script
# reader. Override with SGA_BUILD_DATE=YYYY-MM-DD for a reproducible build.
BUILD_DATE = os.environ.get("SGA_BUILD_DATE") or date.today().isoformat()

# Titles are bilingual because the page is; the copy itself stays English, as the
# <h1> does.
FOOTER = """<footer>
  <div class="colophon">
    <p>An open-source project, free for everyone. Corrections and suggestions are welcome —
    write to <a href="mailto:%s">%s</a>.</p>
    <nav class="links" aria-label="Project">
      <a href="about.html" title="About / À propos" aria-label="About / À propos">%s</a>
      <a href="%s" title="MathTranslation on GitHub" aria-label="MathTranslation on GitHub">%s</a>
    </nav>
  </div>
</footer>""" % (ORG_MAIL, ORG_MAIL, ICON_ABOUT, ORG_URL, ICON_GITHUB)


# ---------------------------------------------------------------------------
# Exposé of the day
#
# data/summaries.json (synced from sga-data by scripts/sync_data.sh, which also
# repoints its hrefs at this site's sgaN.html#page layout) carries one short
# bilingual hook per exposé, hand-written for a reader who does not yet know why
# the exposé matters. The landing page features one a day.
#
# Which one is a pure function of the date, so every visitor on a given day sees
# the same exposé: the date string seeds a small PRNG that draws three distinct
# entries — the first is the card, the other two are what ↻ cycles to. The card
# is rendered here, at build time, for the build's own date; the script below
# re-draws it for the visitor's date. Both must agree on the build date, so the
# PRNG (FNV-1a → mulberry32) is implemented twice, once in each language, in
# uint32 arithmetic that mirrors JS's Math.imul / >>> semantics exactly.

SUMMARIES_PATH = ROOT / "data" / "summaries.json"


def load_summaries():
    """(featurable entries, content stamp). Only fully authored entries can be
    featured — a skeleton refresh upstream may add an exposé whose summaries are
    still being written. No file (a clone that has not synced yet) → no card."""
    if not SUMMARIES_PATH.exists():
        return [], ""
    raw = SUMMARIES_PATH.read_bytes()
    entries = [e for e in json.loads(raw)["entries"]
               if (e.get("summary_fr") or "").strip() and (e.get("summary_en") or "").strip()]
    return entries, hashlib.sha1(raw).hexdigest()[:8]


def fnv1a(s):
    h = 2166136261
    for ch in s:
        h = ((h ^ ord(ch)) * 16777619) & 0xFFFFFFFF
    return h


def mulberry32(seed):
    state = [seed & 0xFFFFFFFF]

    def rnd():
        state[0] = (state[0] + 0x6D2B79F5) & 0xFFFFFFFF
        a = state[0]
        t = ((a ^ (a >> 15)) * (1 | a)) & 0xFFFFFFFF
        t = ((t + ((t ^ (t >> 7)) * (61 | t))) & 0xFFFFFFFF) ^ t
        return ((t ^ (t >> 14)) & 0xFFFFFFFF) / 4294967296.0
    return rnd


def daily_picks(entries, day, n=3):
    """n distinct indices into entries, drawn from the date alone."""
    rnd = mulberry32(fnv1a(day))
    picks = []
    while len(picks) < min(n, len(entries)):
        k = int(rnd() * len(entries))
        if k not in picks:
            picks.append(k)
    return picks


# Both languages go into the HTML, like the volume cards' title pair: the card
# stays readable — and indexable — with the script inert. The "read more" line
# repeats per language rather than pairing one label with two titles, so the
# [data-lang] rule hides label and title together and the no-script state reads
# as two whole lines instead of one mixed-language run.
def featured_html(entry):
    def more(lang, cta, title):
        return ('      <span class="feat-more" lang="%s"><span class="feat-cta">%s</span> '
                '<span class="feat-title">%s</span></span>' % (lang, cta, esc(title)))

    # A summary is written as blank-line-separated paragraphs, so each language
    # is a block of <p>, not one: run together they would read as a single
    # unbroken column. The script rebuilds the same shape when it redraws.
    def summary(lang, text):
        paras = [p.strip() for p in PARA_RE.split(text.strip()) if p.strip()]
        return "\n".join(
            ['    <div class="feat-summary" lang="%s">' % lang]
            + ["      <p>%s</p>" % esc(p) for p in paras]
            + ["    </div>"])

    return "\n".join([
        '  <section class="featured" aria-label="Featured exposé / Exposé en vedette">',
        '    <div class="feat-head">',
        '      <span class="feat-heading">',
        '        <span class="feat-kicker">Exposé of the day / Exposé du jour</span>',
        '        <span class="feat-ref">%s · Exposé %s</span>'
        % (esc(entry["book_label"]), esc(entry["number"])),
        "      </span>",
        '      <span class="feat-actions">',
        '        <button type="button" class="feat-btn" id="feat-lang" hidden>FR</button>',
        '        <button type="button" class="feat-btn" id="feat-shuffle" hidden>↻ another</button>',
        "      </span>",
        "    </div>",
        summary("fr", entry["summary_fr"]),
        summary("en", entry["summary_en"]),
        '    <a class="feat-link" href="%s">' % esc(entry["href"]),
        more("fr", "Lire la suite →", entry["title_fr"]),
        more("en", "Read more →", entry["title_en"]),
        "    </a>",
        "  </section>",
    ])


# The summaries are written with inline TeX (\( … \)), so the landing page needs
# MathJax as much as the text pages do — the same vendored library, but a
# narrower configuration: this one card, no xymatrix (hence no XyJax) and no
# display math. Startup typesetting is off because the card holds two languages
# and shows one: MathJax takes its font metrics from the element it typesets,
# and a display:none half measures as nothing, so the script below hands it only
# whichever half is visible.
FEATURED_MJ = {
    "tex": {"inlineMath": [["\\(", "\\)"]], "tags": "none"},
    "options": {"enableMenu": False},
    "startup": {"typeset": False},
}
FEATURED_MATHJAX = (
    "<script>window.MathJax = %s;</script>\n" % json.dumps(FEATURED_MJ)
    + '<script src="viewer/vendor/mathjax/tex-svg-full.js" async id="MathJax-script"></script>'
)


# Refines the card that is already on the page; it never builds it. Three things
# the build cannot do: draw for the visitor's date rather than the build's,
# narrow the bilingual card to one language (remembered per browser), and offer
# the two buttons. A failed fetch or an old browser therefore costs nothing —
# the server-rendered bilingual card stands as built. ?date=YYYY-MM-DD previews
# another day. __STAMP__ is the summaries.json content hash: GitHub Pages serves
# with max-age=600 and no header control, so the URL has to change when the file
# does (same reasoning as scripts/stamp_version.sh).
#
# Raw, so that a backslash written here reaches the browser as one: the escapes
# in this string belong to JavaScript, not to Python.
FEATURED_JS = r"""
(function () {
  'use strict';
  var box = document.querySelector('.featured');
  if (!box || !box.querySelector) return;
  var linkEl = box.querySelector('.feat-link'),
      refEl = box.querySelector('.feat-ref'),
      kickerEl = box.querySelector('.feat-kicker'),
      langBtn = document.getElementById('feat-lang'),
      shufBtn = document.getElementById('feat-shuffle');

  var TXT = {
    en: { kicker: 'Exposé of the day', shuffle: '↻ another',
          lang: 'FR', langTitle: 'Passer au français' },
    fr: { kicker: 'Exposé du jour', shuffle: '↻ un autre',
          lang: 'EN', langTitle: 'Read in English' }
  };
  var lang = 'en';
  try { lang = localStorage.getItem('sgaFeatLang') === 'fr' ? 'fr' : 'en'; } catch (e) {}

  // The summaries carry inline TeX. Only the language on show is typeset — the
  // hidden one is left as source and typeset when it is shown (MathJax measures
  // font metrics off the element, and a display:none one has none), and every
  // redraw below writes TeX back over the output, so both paint() and show()
  // have to hand the card over again. Chained on startup.promise, and retried
  // while there is none: the library is loaded async and is usually not there
  // yet on the first pass.
  var mjWaits = 0;
  function typeset() {
    var els = ['.feat-summary', '.feat-more'].map(function (sel) {
      return box.querySelector(sel + '[lang="' + lang + '"]');
    }).filter(Boolean);
    if (!els.length) return;
    if (!window.MathJax || !MathJax.startup || !MathJax.startup.promise) {
      if (mjWaits++ < 40) setTimeout(typeset, 150);
      return;
    }
    MathJax.startup.promise = MathJax.startup.promise
      .then(function () { return MathJax.typesetPromise(els); })
      .catch(function (e) { console.warn('MathJax typeset', e); });
  }

  function paint() {
    var t = TXT[lang];
    box.setAttribute('data-lang', lang);
    kickerEl.textContent = t.kicker;
    langBtn.textContent = t.lang;
    langBtn.setAttribute('title', t.langTitle);
    shufBtn.textContent = t.shuffle;
    typeset();
  }
  paint();
  langBtn.hidden = false;          // works on the server-rendered card already
  langBtn.addEventListener('click', function () {
    lang = lang === 'fr' ? 'en' : 'fr';
    try { localStorage.setItem('sgaFeatLang', lang); } catch (e) {}
    paint();
  });

  // Blank lines separate paragraphs, as in the built card: textContent alone
  // would collapse them into one block.
  function fill(el, text) {
    while (el.firstChild) el.removeChild(el.firstChild);
    String(text).trim().split(/\n\s*\n/).forEach(function (para) {
      if (!para.trim()) return;
      var p = document.createElement('p');
      p.textContent = para.trim();
      el.appendChild(p);
    });
  }

  function show(e) {
    linkEl.setAttribute('href', e.href);
    refEl.textContent = e.book_label + ' · Exposé ' + e.number;
    box.querySelector('.feat-more[lang="fr"] .feat-title').textContent = e.title_fr;
    box.querySelector('.feat-more[lang="en"] .feat-title').textContent = e.title_en;
    fill(box.querySelector('.feat-summary[lang="fr"]'), e.summary_fr);
    fill(box.querySelector('.feat-summary[lang="en"]'), e.summary_en);
    typeset();
  }

  function fnv1a(s) {
    var h = 2166136261;
    for (var i = 0; i < s.length; i++) { h ^= s.charCodeAt(i); h = Math.imul(h, 16777619); }
    return h >>> 0;
  }
  function mulberry32(a) {
    return function () {
      a |= 0; a = a + 0x6D2B79F5 | 0;
      var t = Math.imul(a ^ a >>> 15, 1 | a);
      t = t + Math.imul(t ^ t >>> 7, 61 | t) ^ t;
      return ((t ^ t >>> 14) >>> 0) / 4294967296;
    };
  }
  function today() {
    var d = new Date();
    return d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') +
           '-' + String(d.getDate()).padStart(2, '0');
  }

  if (!window.fetch) return;
  fetch('data/summaries.json?v=__STAMP__')
    .then(function (r) { return r.ok ? r.json() : null; })
    .catch(function () { return null; })
    .then(function (doc) {
      // Same predicate as load_summaries(), to the whitespace: the two draw by
      // index into this list, so a filter that differed by one entry would put
      // them on different exposés.
      var entries = ((doc && doc.entries) || []).filter(function (e) {
        return (e.summary_fr || '').trim() && (e.summary_en || '').trim();
      });
      if (!entries.length) return;
      var day = null;
      try { day = new URLSearchParams(location.search).get('date'); } catch (e) {}
      var rnd = mulberry32(fnv1a(day || today())), picks = [], cur = 0;
      while (picks.length < Math.min(3, entries.length)) {
        var k = Math.floor(rnd() * entries.length);
        if (picks.indexOf(k) < 0) picks.push(k);
      }
      show(entries[picks[0]]);
      shufBtn.hidden = false;
      shufBtn.addEventListener('click', function () {
        cur = (cur + 1) % picks.length;
        show(entries[picks[cur]]);
      });
    });
})();
"""


def build_root_index(cfgs):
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
        card = '<a href="%s.html">\n      %s\n    </a>' % (slug, "\n      ".join(parts))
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
            "url": "%s/%s.html" % (SITE, slug), "inLanguage": ["fr", "en"],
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
    entries, stamp = load_summaries()
    featured = featured_html(entries[daily_picks(entries, BUILD_DATE)[0]]) if entries else ""

    extra = '<link rel="alternate" type="text/plain" href="%s/llms.txt">' % SITE
    if featured:
        extra += "\n" + FEATURED_MATHJAX
    head = head_html("fr", ROOT_TITLE, ROOT_DESC, SITE + "/", [], "website", ld,
                     extra=extra, css=ROOT_CSS + (FEATURED_CSS if featured else ""),
                     ogdesc=ROOT_OGDESC)
    doc = "\n".join([
        head.replace("<!DOCTYPE html>", "<!DOCTYPE html>\n" + GENERATED_BANNER, 1),
        "<body>",
        "<header>",
        '  <h1 lang="en">%s</h1>' % esc(ROOT_H1),
        '  <p class="sitename" lang="fr">%s</p>' % esc(SITE_NAME),
        "</header>",
        "<main>",
    ] + ([featured] if featured else []) + [
        '  <ul class="volumes">',
        "\n".join("    " + c for c in cards),
        "  </ul>",
        "</main>",
        FOOTER,
    ] + (["<script>%s</script>" % FEATURED_JS.replace("__STAMP__", stamp)] if featured else []) + [
        "</body>",
        "</html>",
        "",
    ])
    (ROOT / "index.html").write_text(doc, encoding="utf-8")
    return len(entries)


ABOUT_TITLE = "About / À propos — Séminaire de Géométrie Algébrique du Bois-Marie (SGA)"
ABOUT_DESC = ("Who maintains this bilingual SGA edition, which source text each volume is built from "
              "(arXiv LaTeX for SGA 1 and 2, Dan Miller's typesetting for SGA 4½, scanned print editions "
              "for the rest), and how the English translation was produced.")


def build_about():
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
        "</section>",
    ]
    doc = "\n".join([
        head.replace("<!DOCTYPE html>", "<!DOCTYPE html>\n" + banner, 1),
        "<body>",
        '<nav class="crumbs"><a href="index.html">Accueil / Home</a></nav>',
        "<main>",
        "\n".join(en),
        "\n".join(fr),
        '<p class="credits">Mathematics is rendered with '
        '<a href="https://www.mathjax.org/">MathJax 3</a> (Apache-2.0) and '
        '<a href="https://github.com/sonoisa/XyJax-v3">XyJax-v3</a> (MIT), both bundled with the viewer.</p>',
        "</main>",
        "</body>",
        "</html>",
        "",
    ])
    (ROOT / "about.html").write_text(doc, encoding="utf-8")


def build_hub(vol_titles):
    """read/index.html — bilingual hub + short prose about the edition."""
    rows = []
    for slug in VOLS:
        short, rest = split_book_title(vol_titles[slug]["fr"])
        rows.append(
            '<li><strong>%s</strong> — %s<br><a href="%s/fr/">Texte français</a> · '
            '<a href="%s/en/">English translation</a> · <a href="%s%s.html">fr ∥ en</a></li>'
            % (esc(short), esc(rest), slug, slug, REL_HUB, slug)
        )
    canon = SITE + "/read/"
    ld = {
        "@context": "https://schema.org", "@type": "CreativeWorkSeries",
        "name": SITE_NAME, "url": SITE + "/", "author": "A. Grothendieck et al.",
        "inLanguage": ["fr", "en"],
    }
    doc = "\n".join([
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
        "</main>",
        "</body>",
        "</html>",
    ])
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


def build_llms(vol_titles, counters):
    lines = [
        "# %s (SGA)" % SITE_NAME,
        "",
        "> Complete bilingual online edition of the SGA seminars (A. Grothendieck and collaborators, "
        "1960–1969): full French text and English translation of SGA 1, 2, 3, 4, 4½, 5, 6 and 7 — "
        "%d sections across %d chapters. Static HTML under /read/ (math as raw TeX in \\( \\) / \\[ \\] "
        "delimiters); an interactive side-by-side bilingual viewer at /sga<N>.html." % (
            counters["pages"], counters["chapters"]),
        "",
        "## Volumes (static text edition)",
        "",
    ]
    for slug in VOLS:
        short, rest = split_book_title(vol_titles[slug]["fr"])
        lines.append("- [%s](%s/read/%s/fr/): %s — [English](%s/read/%s/en/)"
                     % (short, SITE, slug, rest, SITE, slug))
    lines += [
        "",
        "## Data API (CORS-open JSON)",
        "",
        "- Per-volume manifest: %s/data/<vol>/fr/manifest.json (vol ∈ %s)" % (SITE, ", ".join(VOLS)),
        "- Chapter content: %s/data/<vol>/<lang>/chapters/<chapterId>.json (lang ∈ fr, en); "
        "each page is a list of HTML blocks with stable ids." % SITE,
        "- Full-text search index: %s/search/<vol>-<lang>.json — one flat record per block, "
        "[pageIndex, blockIndex, typeIndex, anchorId, printedLabel, text], with math kept as "
        "raw TeX; %s/search/titles.json holds every chapter/section title across all volumes."
        % (SITE, SITE),
        "",
        "## Viewer",
        "",
        "- Side-by-side bilingual reading: %s/sga4.html#I-1 (hash = section or anchor id)" % SITE,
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
    urls = [(SITE + "/", None), (SITE + "/read/", None), (SITE + "/about.html", None)]
    urls += [("%s/%s.html" % (SITE, s), None) for s in VOLS]
    cfgs, vol_titles = {}, {}
    for slug in VOLS:
        cfg = load(ROOT / "data" / slug / "config.json")
        cfgs[slug] = cfg
        vol_titles[slug] = {l: d["bookTitle"] for l, d in cfg["languages"].items()}
        counters["chapters"] += len(load(ROOT / "data" / slug / "fr" / "manifest.json")["chapters"])
        urls += build_volume(slug, counters)
    featurable = build_root_index(cfgs)
    build_about()
    build_hub(vol_titles)
    build_sitemap(urls)
    build_robots()
    build_llms(vol_titles, counters)
    print("index.html (%d volumes, %s); read/: %d section pages, %d TOC pages (+hub); "
          "sitemap.xml: %d URLs; robots.txt, llms.txt written."
          % (len(VOLS),
             "%d exposés featurable" % featurable if featurable
             else "no data/summaries.json — daily card omitted",
             counters["pages"], counters["tocs"], len(urls)))


if __name__ == "__main__":
    sys.exit(main())

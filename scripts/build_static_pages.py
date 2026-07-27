#!/usr/bin/env python3
"""Build the landing page (index.html) and the static text edition (read/) from
data/<vol>/<lang>/ JSON, plus sitemap.xml, robots.txt and llms.txt.

index.html is generated, not hand-written: its per-volume cards (French title,
English title, source edition) all come from data/<vol>/config.json, so they
cannot drift from the data. Edit the configs — or ROOT_CSS / build_root_index
here — never index.html itself.

Why: the interactive viewer renders everything client-side from JSON, so search
engines and AI crawlers (which mostly don't execute JS) see empty shells. This
script emits one plain-HTML page per section (the same block HTML the viewer
shows, MathJax-rendered via the vendored libs), each with a real <title>, meta
description, canonical URL, fr/en hreflang pair, prev/next links and a deep
link back into the viewer.

Idempotent: read/ is wiped and regenerated on every run; output is
deterministic (no timestamps). Run after any data/ change:

    scripts/build_static_pages.py

Or let the pre-commit hook do it (recreate on a fresh clone — see also
scripts/stamp_version.sh, which documents the other half of the same hook):

    if git diff --cached --name-only | grep -qE '^(data/|scripts/build_static_pages\\.py)'; then
      scripts/build_static_pages.py || exit 1
      git add index.html read sitemap.xml robots.txt llms.txt
    fi
"""
import html
import json
import re
import shutil
import sys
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
# rules. Each card stacks three tiers: French title, English title (from
# config.languages.en.bookTitle) and the source edition (config.version).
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
  main { max-width: 760px; margin: 0 auto; padding: 2.5rem 1.5rem 4rem; }
  ul.volumes { list-style: none; margin: 0; padding: 0; }
  li.volume { border: 1px solid var(--border); border-radius: 6px; margin-bottom: 1rem; background: #fff; }
  li.volume a, li.volume .vol-wrap { display: block; padding: 1.1rem 1.4rem; text-decoration: none; color: var(--text); }
  li.volume a:hover { background: var(--sidebar-bg); }
  .vol-num { display: block; font-weight: 700; color: var(--accent); font-size: .85rem; letter-spacing: .05em; text-transform: uppercase; margin-bottom: .2rem; }
  .vol-title { display: block; font-size: 1.1rem; }
  .vol-title-en { display: block; font-size: .98rem; font-style: italic; color: var(--muted); margin-top: .15rem; }
  .vol-edition { display: block; font-size: .78rem; color: var(--muted);
    margin-top: .5rem; padding-top: .45rem; border-top: 1px solid var(--border); }
  footer { text-align: center; color: var(--muted); font-size: .85rem; padding: 2rem 1.5rem; }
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


def head_html(lang, title, desc, canon, alts, ogtype, ld, extra="", css=None, ogdesc=None):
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
        '<link rel="icon" href="data:,">',
        "<style>%s</style>" % (css or CSS),
    ]
    if ld:
        lines.append('<script type="application/ld+json">%s</script>' % jsonld(ld))
    if extra:
        lines.append(extra)
    lines.append("</head>")
    return "\n".join(lines)


def mathjax_html(mj):
    cfg = {
        "loader": {"load": ["[custom]/xypic.js"], "paths": {"custom": "/viewer/vendor/xyjax"}},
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
        + '<script src="/viewer/vendor/mathjax/tex-svg-full.js" async id="MathJax-script"></script>'
    )


def crumbs_html(lang, vol_short, vol_toc_rel, chlabel, ui):
    parts = [
        '<a href="/">%s</a>' % ui["home"],
        '<a href="/read/">%s</a>' % ui["textedition"],
        '<a href="%s">%s</a>' % (vol_toc_rel, esc(vol_short)),
    ]
    if chlabel:
        parts.append(esc(chlabel))
    return '<nav class="crumbs">%s</nav>' % " › ".join(parts)


def build_volume(slug, counters):
    ddir = ROOT / "data" / slug
    cfg = load(ddir / "config.json")
    manifest = load(ddir / "fr" / "manifest.json")
    shell = "/%s.html" % slug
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
                head_html(lang, title, desc, canon, alts, "article", ld, mathjax_html(mj)),
                "<body>",
                crumbs_html(lang, short, "./", chlabel, ui),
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
            head_html(lang, title, truncate("%s. %s" % (book, ui["sitedesc"]), 250), canon, alts, "website", ld),
            "<body>",
            crumbs_html(lang, short, "./", "", ui),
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

# Visible page heading; SITE_NAME sits under it as the smaller French work title.
# Distinct from ROOT_TITLE, which is the SEO-live <title>/og:title.
ROOT_H1 = "English translation of Grothendieck's SGA"

ROOT_TITLE = "Séminaire de Géométrie Algébrique du Bois-Marie (SGA) — édition bilingue fr · en"
ROOT_DESC = ("Édition en ligne bilingue du Séminaire de Géométrie Algébrique du Bois-Marie (SGA 1–7) de "
             "A. Grothendieck et collaborateurs : texte intégral français et traduction anglaise, en lecture "
             "parallèle. Bilingual online edition of Grothendieck's SGA seminars: full French text with "
             "English translation.")
ROOT_OGDESC = "Texte intégral français et traduction anglaise de SGA 1, 2, 3, 4, 4½, 5, 6 et 7, en lecture parallèle."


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
        if version:
            parts.append('<span class="vol-edition">%s</span>' % esc(version))
        cards.append('<li class="volume"><a href="%s.html">\n      %s\n    </a></li>'
                     % (slug, "\n      ".join(parts)))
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
        "<footer>Bilingual viewer of Séminaire de Géométrie Algébrique du Bois-Marie (SGA), "
        "by Grothendieck et al.<br>",
        '<a href="read/">Édition texte statique / Static text edition</a></footer>',
        "</body>",
        "</html>",
        "",
    ])
    (ROOT / "index.html").write_text(doc, encoding="utf-8")


def build_hub(vol_titles):
    """read/index.html — bilingual hub + short prose about the edition."""
    rows = []
    for slug in VOLS:
        short, rest = split_book_title(vol_titles[slug]["fr"])
        rows.append(
            '<li><strong>%s</strong> — %s<br><a href="%s/fr/">Texte français</a> · '
            '<a href="%s/en/">English translation</a> · <a href="/%s.html">fr ∥ en</a></li>'
            % (esc(short), esc(rest), slug, slug, slug)
        )
    canon = SITE + "/read/"
    ld = {
        "@context": "https://schema.org", "@type": "CreativeWorkSeries",
        "name": SITE_NAME, "url": SITE + "/", "author": "A. Grothendieck et al.",
        "inLanguage": ["fr", "en"],
    }
    doc = "\n".join([
        head_html("fr", "SGA — Édition texte / Text edition", UI["fr"]["sitedesc"], canon, [], "website", ld),
        "<body>",
        '<nav class="crumbs"><a href="/">Accueil / Home</a></nav>',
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
        "",
        "## Viewer",
        "",
        "- Side-by-side bilingual reading: %s/sga4.html#I-1 (hash = section or anchor id)" % SITE,
        "",
    ]
    (ROOT / "llms.txt").write_text("\n".join(lines), encoding="utf-8")


def main():
    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir()
    counters = {"pages": 0, "tocs": 0, "chapters": 0}
    urls = [(SITE + "/", None), (SITE + "/read/", None)]
    urls += [("%s/%s.html" % (SITE, s), None) for s in VOLS]
    cfgs, vol_titles = {}, {}
    for slug in VOLS:
        cfg = load(ROOT / "data" / slug / "config.json")
        cfgs[slug] = cfg
        vol_titles[slug] = {l: d["bookTitle"] for l, d in cfg["languages"].items()}
        counters["chapters"] += len(load(ROOT / "data" / slug / "fr" / "manifest.json")["chapters"])
        urls += build_volume(slug, counters)
    build_root_index(cfgs)
    build_hub(vol_titles)
    build_sitemap(urls)
    build_robots()
    build_llms(vol_titles, counters)
    print("index.html (%d volumes); read/: %d section pages, %d TOC pages (+hub); "
          "sitemap.xml: %d URLs; robots.txt, llms.txt written."
          % (len(VOLS), counters["pages"], counters["tocs"], len(urls)))


if __name__ == "__main__":
    sys.exit(main())

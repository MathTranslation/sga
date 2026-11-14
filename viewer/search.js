/* Full-text search over the volume being read — and, on demand, all eight.

   The viewer renders one page at a time into #panes, so the browser's own Ctrl+F
   never sees more than the blocks currently on screen. This module searches the
   whole volume against the flat per-block index built by
   scripts/build_search_index.py (search/<vol>-<lang>.json), and jumps to the hit.

   It couples to viewer.js exactly the way comments.js does — through the shared
   config promise and the DOM, never through an export:

     * window.TVConfigPromise gives us the same resolved config object viewer.js
       boots on (dataPath, assetVersion, baseLang). .then() does not consume a
       promise, so chaining it a second time here is free.
     * the manifest is re-fetched at the byte-identical URL viewer.js already
       used, so it is an HTTP cache hit, not a second download.
     * results navigate by clicking a synthetic <a href="#..."> so the viewer's
       own router resolves the page, and land on the block via the
       data-block-index that buildRow() stamps on every cell.

   Two things the index format buys us, both handled in fold()/maskMath() below:
   math is stored as raw TeX so result snippets can be MathJax-typeset, and the
   TeX control sequences are masked out at match time (length-preservingly) so
   searching "math" does not hit every \mathscr in the corpus — while the
   identifiers inside them (Spec, Hom, ...) stay searchable. */
(function () {
  'use strict';

  var CFG = null;
  var elPanes = document.getElementById('panes');
  var elSidebar = document.getElementById('sidebar');

  var MIN_QUERY = 2;       // shorter queries would match most of the corpus
  var PAGE_SIZE = 40;      // rows rendered before "show more"
  var SNIP_LEN = 260;
  var MAX_MATH_SNIP = 400; // a longer formula (an xymatrix diagram) is elided, not typeset
  var DEBOUNCE = 160;

  // Result weighting per block kind — the letters the shard's `kinds` string maps
  // each of the corpus's 70-odd block types onto (see build_search_index.py).
  var KIND_W = { h: 6, s: 4, n: 1, t: 0, P: -2, f: -3 };

  var state = {
    q: '',
    kind: '',                  // '' all | 's' statements | 'h' headings | 'P' proofs
    langs: null,               // ['fr'] | ['en'] | ['fr','en']
    allVols: false,
    results: [],
    shown: 0,
    sel: -1
  };

  var manifestP = null;        // Promise<{sections, anchorIndex, pageIds}>
  var manifestData = null;
  var titlesP = null;
  var titlesData = null;
  var shardP = {};             // "vol|lang" -> Promise<shard>
  var shardOf = {};            // "vol|lang" -> shard, once resolved
  var pending = 0;             // shard fetches in flight

  // ------------------------------------------------------------ utilities ----

  function esc(s) {
    return String(s).replace(/[&<>"]/g, function (c) {
      return c === '&' ? '&amp;' : c === '<' ? '&lt;' : c === '>' ? '&gt;' : '&quot;';
    });
  }

  function once(type, fn) {
    document.addEventListener(type, function handler() {
      document.removeEventListener(type, handler);
      fn();
    });
  }

  function isNarrow() { return window.matchMedia('(max-width: 800px)').matches; }

  // Typeset result snippets. Same shape as viewer.js's typeset(): chain through
  // MathJax's startup promise so we never race the async library load and
  // concurrent typesets serialize. markWideMath() is deliberately NOT applied —
  // the panel is narrow by design and .srch-math scrolls instead.
  function typeset(el) {
    if (window.MathJax && MathJax.startup && MathJax.startup.promise) {
      MathJax.startup.promise = MathJax.startup.promise
        .then(function () { return MathJax.typesetPromise([el]); })
        .catch(function (e) { console.warn('search: MathJax typeset', e); });
    } else if (window.MathJax && MathJax.typesetPromise) {
      MathJax.typesetPromise([el]).catch(function (e) { console.warn('search: MathJax', e); });
    } else {
      setTimeout(function () { typeset(el); }, 200);
    }
  }

  // --------------------------------------------------------------- folding ----

  /* Case- and accent-folding that is strictly 1:1 on characters, so an offset in
     the folded string is the same offset in the original — which is what lets a
     snippet slice the ORIGINAL text (math and accents intact) using match
     positions found in the folded one. normalize('NFD') and toLowerCase() are
     both length-changing in the general case, so neither can be used here. */
  var FOLD_MAP = {
    'à': 'a', 'á': 'a', 'â': 'a', 'ä': 'a', 'å': 'a', 'ã': 'a', 'ā': 'a', 'ă': 'a', 'ą': 'a', 'æ': 'a',
    'è': 'e', 'é': 'e', 'ê': 'e', 'ë': 'e', 'ē': 'e', 'ĕ': 'e', 'ė': 'e', 'ę': 'e', 'ě': 'e',
    'ì': 'i', 'í': 'i', 'î': 'i', 'ï': 'i', 'ĩ': 'i', 'ī': 'i', 'ĭ': 'i', 'į': 'i', 'ı': 'i',
    'ò': 'o', 'ó': 'o', 'ô': 'o', 'ö': 'o', 'õ': 'o', 'ō': 'o', 'ŏ': 'o', 'ő': 'o', 'ø': 'o', 'œ': 'o',
    'ù': 'u', 'ú': 'u', 'û': 'u', 'ü': 'u', 'ũ': 'u', 'ū': 'u', 'ŭ': 'u', 'ů': 'u', 'ű': 'u', 'ų': 'u',
    'ç': 'c', 'ć': 'c', 'ĉ': 'c', 'ċ': 'c', 'č': 'c', 'ñ': 'n', 'ń': 'n', 'ņ': 'n', 'ň': 'n',
    'ý': 'y', 'ÿ': 'y', 'ŷ': 'y', 'š': 's', 'ś': 's', 'ŝ': 's', 'ş': 's', 'ß': 's',
    'ž': 'z', 'ź': 'z', 'ż': 'z', 'ł': 'l', 'ĺ': 'l', 'ļ': 'l', 'ľ': 'l', 'ř': 'r', 'ŕ': 'r',
    'ť': 't', 'ţ': 't', 'ď': 'd', 'đ': 'd', 'ğ': 'g', 'ĝ': 'g', 'ġ': 'g', 'ģ': 'g', 'ĥ': 'h', 'ħ': 'h',
    ' ': ' ', ' ': ' ', ' ': ' ', ' ': ' ', ' ': ' ', ' ': ' ',
    '‘': "'", '’': "'", 'ʼ': "'", '“': '"', '”': '"',
    '‐': '-', '‑': '-', '‒': '-', '–': '-', '—': '-', '−': '-'
  };
  var FOLD_RE = /[A-Z-￿]/g;

  function foldChar(c) {
    var lc = c.toLowerCase();
    if (lc.length !== 1) lc = c;         // never let a fold change the length
    return FOLD_MAP[lc] || lc;
  }

  function fold(s) { return String(s).replace(FOLD_RE, foldChar); }

  // ---------------------------------------------------------- math masking ----

  /* Tokens that open or close a math region. `\\` is matched FIRST and on
     purpose: a TeX line break with an offset — "\\[-2mm]", which occurs in 112
     blocks of the corpus — would otherwise be read as a display-math opener and
     swallow the rest of the block. \begin{...}/\end{...} are here because 98
     blocks write display math as a bare AMS environment with no \[ \] around it,
     which MathJax renders (processEnvironments) and we must therefore treat as
     math too. */
  var EDGE_TOK = /\\\\|\\\(|\\\)|\\\[|\\\]|\\begin\{[a-zA-Z*]+\}|\\end\{[a-zA-Z*]+\}/g;

  // Everything blanked out INSIDE a math region.
  var MASK_TOK = /\\\\|\\[a-zA-Z]+\*?|\\[^a-zA-Z]|[{}$&^_~%#]/g;

  // Commands whose braced argument is markup, not readable content, so it is
  // blanked along with the command. \text, \mathrm, \operatorname and friends are
  // deliberately absent — their arguments are exactly what we want to keep.
  var BLANK_ARG = {
    begin: 1, end: 1, label: 1, tag: 1, ref: 1, eqref: 1, cite: 1, hspace: 1,
    vspace: 1, raisebox: 1, rule: 1, kern: 1, phantom: 1, hphantom: 1, vphantom: 1
  };

  var SPACES = '          ';
  function blanks(n) {
    while (SPACES.length < n) SPACES += SPACES;
    return SPACES.slice(0, n);
  }

  // Index just past a balanced {...} group starting at or after i, else i.
  function skipGroup(s, i) {
    var j = i, depth = 0, c;
    while (j < s.length && s.charAt(j) === ' ') j++;
    if (s.charAt(j) !== '{') return i;
    for (; j < s.length; j++) {
      c = s.charAt(j);
      if (c === '{') depth++;
      else if (c === '}' && !--depth) return j + 1;
    }
    return s.length;
  }

  /* [start, end) of every math region, in ORIGINAL-text coordinates — the single
     source of truth for "what is a formula", shared by maskMath() (which must not
     let TeX leak into the match text) and snippet() (which must not cut a formula
     in half or open a <mark> inside one). Having one scanner is what keeps those
     two in agreement. */
  function mathRegions(s) {
    if (s.indexOf('\\') < 0) return [];
    EDGE_TOK.lastIndex = 0;
    var regions = [], m, tok, start = -1, envDepth = 0;
    while ((m = EDGE_TOK.exec(s))) {
      tok = m[0];
      if (tok === '\\\\') continue;                   // a line break, not a delimiter
      if (start < 0) {
        if (tok === '\\(' || tok === '\\[') { start = m.index; envDepth = 0; }
        else if (tok.indexOf('\\begin') === 0) { start = m.index; envDepth = 1; }
      } else if (envDepth) {                          // bare AMS environment
        if (tok.indexOf('\\begin') === 0) envDepth++;
        else if (tok.indexOf('\\end') === 0 && !--envDepth) {
          regions.push([start, m.index + tok.length]);
          start = -1;
        }
      } else if (tok === '\\)' || tok === '\\]') {
        regions.push([start, m.index + 2]);
        start = -1;
      }
    }
    if (start >= 0) regions.push([start, s.length]);  // unterminated: treat as math
    return regions;
  }

  // Blank every TeX control sequence and structural character in one region,
  // char for char, leaving the bare identifiers inside it ("Spec", "Hom") intact.
  function maskRegion(seg) {
    MASK_TOK.lastIndex = 0;
    var out = [], last = 0, m, tok, end;
    while ((m = MASK_TOK.exec(seg))) {
      tok = m[0];
      out.push(seg.slice(last, m.index));
      end = m.index + tok.length;
      if (tok.charAt(0) === '\\' && BLANK_ARG[tok.slice(1)]) end = skipGroup(seg, end);
      out.push(blanks(end - m.index));
      last = end;
      MASK_TOK.lastIndex = end;
    }
    out.push(seg.slice(last));
    return out.join('');
  }

  /* Prose kept verbatim, formulas reduced to their bare identifiers:

       "Soit \(\mathrm{Spec} A\) affine"  ->  "Soit       Spec  A   affine"

     so "spec" finds it but "math" does not hit \mathscr/\mathrm/\mathbf. The
     result is the same length as the input, which is what keeps a match offset
     usable as an index into the ORIGINAL text when building the snippet. */
  function maskMath(s) {
    var regions = mathRegions(s);
    if (!regions.length) return s;
    var out = [], last = 0, i;
    for (i = 0; i < regions.length; i++) {
      out.push(s.slice(last, regions[i][0]));
      out.push(maskRegion(s.slice(regions[i][0], regions[i][1])));
      last = regions[i][1];
    }
    out.push(s.slice(last));
    return out.join('');
  }

  function regionAt(regions, pos) {
    for (var i = 0; i < regions.length; i++) {
      if (pos > regions[i][0] && pos < regions[i][1]) return regions[i];
      if (regions[i][0] >= pos) break;
    }
    return null;
  }

  // ------------------------------------------------------------ data paths ----

  function dataPath() {
    var p = (CFG && CFG.dataPath) || 'data/';
    return p.charAt(p.length - 1) === '/' ? p : p + '/';
  }

  // 'data/sga4.5/' -> 'sga4.5'; the generic template mounts plain 'data/' and has
  // no volume of its own, in which case there is no shard to load.
  function volSlug() {
    var parts = dataPath().replace(/\/+$/, '').split('/');
    var last = parts[parts.length - 1] || '';
    return last === 'data' ? '' : last;
  }

  // search/ is a sibling of data/, so mirror whatever prefix dataPath carries.
  function searchBase() {
    var parts = dataPath().replace(/\/+$/, '').split('/');
    if (volSlug()) parts.pop();
    parts[parts.length - 1] = 'search';
    return parts.join('/') + '/';
  }

  function volHref(vol) { return vol + '.html'; }

  function fetchJSON(url) {
    if (CFG && CFG.assetVersion) url += '?v=' + CFG.assetVersion;
    return fetch(url).then(function (r) {
      if (!r.ok) throw new Error('HTTP ' + r.status + ' for ' + url);
      return r.json();
    });
  }

  /* The base-language manifest, for the instant tier: section titles to search
     before the full-text shard lands, and anchor_index for "jump to IV.3.2".
     Same URL viewer.js fetched at boot, so this resolves from cache. */
  function loadManifest() {
    if (!manifestP) {
      manifestP = fetchJSON(dataPath() + CFG.baseLang + '/manifest.json')
        .then(function (m) {
          var sections = [];
          (m.toc || []).forEach(function (t) {
            if (t.title) {
              sections.push({ pageId: t.page_id, id: t.anchor || '',
                              label: t.label || '', title: String(t.title) });
            }
          });
          manifestData = { sections: sections, anchorIndex: m.anchor_index || {} };
          return manifestData;
        })
        .catch(function (e) { console.warn('search: manifest', e); return null; });
    }
    return manifestP;
  }

  function loadTitles() {
    if (!titlesP) {
      titlesP = fetchJSON(searchBase() + 'titles.json')
        .then(function (t) { titlesData = t; return t; })
        .catch(function (e) { console.warn('search: titles', e); return null; });
    }
    return titlesP;
  }

  function loadShard(vol, lang) {
    var key = vol + '|' + lang;
    if (!shardP[key]) {
      if (!vol) return Promise.resolve(null);
      pending++;
      render();
      shardP[key] = fetchJSON(searchBase() + vol + '-' + lang + '.json')
        .then(function (s) { shardOf[key] = s; return s; })
        .catch(function (e) { console.warn('search: shard ' + key, e); return null; })
        .then(function (s) { pending--; if (!panel.hidden) search(); return s; });
    }
    return shardP[key];
  }

  // Folded + math-masked block text, and folded "label + anchor id", both
  // memoized per shard: the first query over sga3 pays ~200 ms, every later one
  // is a bare indexOf scan.
  function recMatch(shard, i) {
    var a = shard._m || (shard._m = new Array(shard.blocks.length));
    if (a[i] === undefined) a[i] = maskMath(fold(shard.blocks[i][5]));
    return a[i];
  }

  // Masked as well as folded: a section heading's printed label is its own title,
  // which carries math just like the body ("Catégories clivées sur \(\mathscr{E}\)").
  function recHead(shard, i) {
    var a = shard._h || (shard._h = new Array(shard.blocks.length));
    if (a[i] === undefined) {
      a[i] = maskMath(fold(shard.blocks[i][4] + ' ' + shard.blocks[i][3]));
    }
    return a[i];
  }

  // --------------------------------------------------------------- matching ----

  function parseQuery(raw) {
    var terms = [], re = /"([^"]*)"|(\S+)/g, m, t;
    while ((m = re.exec(raw))) {
      t = fold(m[1] !== undefined ? m[1] : m[2]).replace(/\s+/g, ' ').trim();
      if (t) terms.push(t);
    }
    return { raw: raw.trim(), folded: fold(raw.replace(/"/g, '')).replace(/\s+/g, ' ').trim(),
             terms: terms };
  }

  function isWordStart(s, p) {
    if (p === 0) return true;
    var c = s.charAt(p - 1);
    return !(c >= 'a' && c <= 'z') && !(c >= '0' && c <= '9');
  }

  function countOcc(s, t, cap) {
    var n = 0, i = s.indexOf(t);
    while (i >= 0 && n < cap) { n++; i = s.indexOf(t, i + t.length); }
    return n;
  }

  /* Score one record against the query. Returns null when any term is missing
     (terms are ANDed). `body` is the folded+masked text, `head` the folded
     printed label; hits are [start, end) offsets into the ORIGINAL body text. */
  function score(q, body, head, kind, hasId) {
    var s = 0, hits = [], i, term, pB, pM;
    for (i = 0; i < q.terms.length; i++) {
      term = q.terms[i];
      pB = body.indexOf(term);
      pM = head.indexOf(term);
      if (pB < 0 && pM < 0) return null;
      if (pM >= 0) s += 10;
      if (pB >= 0) {
        // Prefix match, not whole-word: French inflects (morphisme/morphismes,
        // étale/étales) and there is no stemmer.
        s += isWordStart(body, pB) ? 6 : 2;
        if (pB < 150) s += 2;
        s += countOcc(body, term, 4);
        hits.push([pB, pB + term.length]);
      }
    }
    if (q.terms.length > 1) {
      if (body.indexOf(q.folded) >= 0) s += 12;      // the terms are adjacent
      if (head.indexOf(q.folded) >= 0) s += 8;
    }
    s += KIND_W[kind] || 0;
    if (hasId) s += 2;                                // citable, so linkable
    s -= Math.min(body.length / 1500, 3);             // length normalisation
    return { score: s, hits: hits };
  }

  function scanShard(shard, q, out) {
    var blocks = shard.blocks, kinds = shard.kinds, i, r, kind, sc;
    for (i = 0; i < blocks.length; i++) {
      r = blocks[i];
      kind = kinds.charAt(r[2]);
      if (state.kind && kind !== state.kind) continue;
      sc = score(q, recMatch(shard, i), recHead(shard, i), kind, !!r[3]);
      if (!sc) continue;
      out.push({
        vol: shard.vol, volLabel: shard.label, lang: shard.lang,
        pageId: shard.pages[r[0]], pageTitle: shard.ptitles[r[0]],
        pageMark: shard.pmarks[r[0]], blockIdx: r[1], id: r[3], head: r[4],
        text: r[5], kind: kind, score: sc.score, hits: sc.hits, order: r[0] * 1000 + (r[1] + 1)
      });
    }
  }

  // Titles-only rows, used for any volume whose full-text shard has not arrived
  // yet: the current volume's manifest sections, or titles.json for the others.
  function scanTitles(rows, q, out) {
    if (state.kind && state.kind !== 'h') return;
    for (var i = 0; i < rows.length; i++) {
      var row = rows[i];
      var folded = maskMath(fold(row.title));   // titles carry math too
      var sc = score(q, folded, folded, 'h', !!row.id);
      if (!sc) continue;
      out.push({
        vol: row.vol, volLabel: row.volLabel, lang: row.lang, pageId: row.pageId,
        pageTitle: row.title, pageMark: '', blockIdx: -1, id: row.id, head: '',
        text: row.title, kind: 'h', score: sc.score - 2, hits: sc.hits, order: i
      });
    }
  }

  function manifestRows() {
    if (!manifestData) return [];
    var vol = volSlug(), label = (CFG.languages && CFG.languages[CFG.baseLang] &&
                                  CFG.languages[CFG.baseLang].pageTitle) || vol;
    return manifestData.sections.map(function (s) {
      return { vol: vol, volLabel: label, lang: CFG.baseLang, pageId: s.pageId,
               id: s.id, title: (s.label ? s.label + ' ' : '') + s.title };
    });
  }

  function titleRows(vol) {
    if (!titlesData) return [];
    var vi = -1, i;
    for (i = 0; i < titlesData.vols.length; i++) {
      if (titlesData.vols[i].id === vol) { vi = i; break; }
    }
    if (vi < 0) return [];
    var out = [];
    titlesData.rows.forEach(function (r) {
      if (r[0] !== vi) return;
      var lang = titlesData.langs[r[1]];
      if (state.langs.indexOf(lang) < 0) return;
      out.push({ vol: vol, volLabel: titlesData.vols[vi].label, lang: lang,
                 pageId: r[2], id: r[3], title: r[4] });
    });
    return out;
  }

  function activeVols() {
    var vol = volSlug();
    if (!state.allVols) return vol ? [vol] : [];
    if (!titlesData) return vol ? [vol] : [];
    return titlesData.vols.map(function (v) { return v.id; });
  }

  /* One result per (volume, page, block): the same block matched in both
     languages is one hit, shown from whichever side scored higher. */
  function dedupe(list) {
    var byKey = {}, out = [], i, item, key, prev;
    for (i = 0; i < list.length; i++) {
      item = list[i];
      key = item.vol + '|' + item.pageId + '|' + item.blockIdx + '|' + item.id;
      prev = byKey[key];
      if (!prev) { byKey[key] = item; out.push(item); }
      else if (item.score > prev.score) { prev.dup = true; byKey[key] = item; out.push(item); }
      else { item.dup = true; }
    }
    return out.filter(function (x) { return !x.dup; });
  }

  function search() {
    var q = parseQuery(state.q);
    state.sel = -1;
    if (!q.terms.length || q.folded.length < MIN_QUERY) {
      state.results = [];
      state.shown = 0;
      render();
      return;
    }
    var out = [], vols = activeVols(), vol = volSlug();
    vols.forEach(function (v) {
      state.langs.forEach(function (lang) {
        var shard = shardOf[v + '|' + lang];
        if (shard) scanShard(shard, q, out);
        else if (v === vol && lang === CFG.baseLang) scanTitles(manifestRows(), q, out);
        else if (v !== vol) scanTitles(titleRows(v).filter(function (r) {
          return r.lang === lang;
        }), q, out);
      });
    });
    out = dedupe(out);
    out.sort(function (a, b) {
      return b.score - a.score || a.order - b.order;
    });
    state.results = out;
    state.shown = Math.min(PAGE_SIZE, out.length);
    render();
  }

  // -------------------------------------------------------------- snippets ----

  function markUp(text, a, b, hits) {
    var ranges = [], i, x, y, out = '', pos = a;
    for (i = 0; i < hits.length; i++) {
      x = Math.max(hits[i][0], a);
      y = Math.min(hits[i][1], b);
      if (x < y) ranges.push([x, y]);
    }
    ranges.sort(function (p, q) { return p[0] - q[0]; });
    for (i = 0; i < ranges.length; i++) {
      if (ranges[i][1] <= pos) continue;
      if (ranges[i][0] < pos) ranges[i][0] = pos;
      out += esc(text.slice(pos, ranges[i][0])) +
             '<mark>' + esc(text.slice(ranges[i][0], ranges[i][1])) + '</mark>';
      pos = ranges[i][1];
    }
    return out + esc(text.slice(pos, b));
  }

  /* A window around the first hit. Escaping happens per slice AFTER the offsets
     are applied — escaping first would shift every offset past an "&". */
  function snippet(text, hits) {
    var regions = mathRegions(text), i, center = -1, r;
    for (i = 0; i < hits.length; i++) {
      if (!regionAt(regions, hits[i][0])) { center = hits[i][0]; break; }
    }
    if (center < 0) center = hits.length ? hits[0][0] : 0;

    var s = Math.max(0, center - 70);
    var e = Math.min(text.length, s + SNIP_LEN);
    if (s > 0) {                                   // start on a word boundary
      i = text.indexOf(' ', s);
      if (i >= 0 && i - s < 30) s = i + 1;
    }
    if (e < text.length) {
      i = text.lastIndexOf(' ', e);
      if (i > s && e - i < 30) e = i;
    }
    // Never split a formula: grow the window outwards past any region the edges
    // landed inside.
    r = regionAt(regions, s); if (r) s = r[0];
    r = regionAt(regions, e); if (r) e = r[1];
    if (e <= s) { s = 0; e = Math.min(text.length, SNIP_LEN); }

    var html = s > 0 ? '… ' : '', cur = s, a, b;
    for (i = 0; i < regions.length; i++) {
      if (regions[i][1] <= s || regions[i][0] >= e) continue;
      a = Math.max(regions[i][0], s);
      b = Math.min(regions[i][1], e);
      if (a > cur) html += markUp(text, cur, a, hits);
      html += (b - a > MAX_MATH_SNIP)
        ? '<span class="srch-math-cut">[…]</span>'
        : '<span class="srch-math">' + esc(text.slice(a, b)) + '</span>';
      cur = b;
    }
    if (cur < e) html += markUp(text, cur, e, hits);
    return html + (e < text.length ? ' …' : '');
  }

  // ------------------------------------------------------------- rendering ----

  var panel, input, listEl, statusEl;

  function statusText() {
    var vol = volSlug(), waiting = pending > 0;
    if (!state.q.trim()) {
      return waiting ? 'Loading the index…'
                     : 'Search ' + (state.allVols ? 'all volumes' : 'this volume') +
                       ' — theorems, definitions, any phrase.';
    }
    if (parseQuery(state.q).folded.length < MIN_QUERY) return 'Type at least two characters.';
    var n = state.results.length;
    var txt = n === 1 ? '1 result' : n + ' results';
    if (waiting) txt += ' · still loading full text…';
    else if (!shardOf[vol + '|' + state.langs[0]] && vol) txt += ' · section titles only';
    return txt;
  }

  function rowHTML(hit, i) {
    var loc = '';
    if (state.allVols) loc += '<span class="srch-vol">' + esc(hit.volLabel) + '</span> ';
    if (hit.pageMark) loc += '<span class="srch-mark">' + esc(hit.pageMark) + '</span> ';
    loc += esc(hit.pageTitle || hit.pageId);
    var meta = '';
    if (hit.head) meta += '<span class="srch-badge">' + esc(hit.head) + '</span>';
    if (state.langs.length > 1) meta += '<span class="srch-lang">' + esc(hit.lang.toUpperCase()) + '</span>';
    var body = '<span class="srch-loc">' + loc + '</span>' + meta +
               '<span class="srch-snip">' + snippet(hit.text, hit.hits) + '</span>';
    // Same volume: a button, so our handler owns the no-id and hidden-column
    // cases. Other volumes: a real link — the viewer's router only intercepts
    // href="#…", so this navigates normally and the target page resolves the anchor.
    if (hit.vol === volSlug()) {
      return '<button type="button" class="srch-row" data-i="' + i + '">' + body + '</button>';
    }
    return '<a class="srch-row" href="' + esc(volHref(hit.vol)) + '#' +
           encodeURIComponent(hit.id || hit.pageId) + '">' + body + '</a>';
  }

  function render() {
    if (!panel || panel.hidden) return;
    statusEl.textContent = statusText();
    var html = '', i;
    for (i = 0; i < state.shown; i++) html += rowHTML(state.results[i], i);
    if (state.shown < state.results.length) {
      html += '<button type="button" class="srch-more" data-act="more">Show ' +
              Math.min(PAGE_SIZE, state.results.length - state.shown) + ' more</button>';
    }
    if (!html && state.q.trim() && parseQuery(state.q).folded.length >= MIN_QUERY && !pending) {
      html = '<p class="srch-empty">No match in ' +
             (state.allVols ? 'any volume' : 'this volume') + '.</p>';
    }
    listEl.innerHTML = html;
    if (html.indexOf('srch-math') >= 0) typeset(listEl);
    syncChips();
  }

  function select(delta) {
    if (!state.results.length) return;
    var rows = listEl.querySelectorAll('.srch-row');
    if (!rows.length) return;
    state.sel = Math.max(0, Math.min(rows.length - 1, state.sel + delta));
    rows.forEach(function (r) { r.classList.remove('srch-cur'); });
    rows[state.sel].classList.add('srch-cur');
    rows[state.sel].scrollIntoView({ block: 'nearest' });
  }

  // ------------------------------------------------------------ navigation ----

  var panesReady = !!(elPanes && elPanes.dataset && elPanes.dataset.pageId);
  document.addEventListener('panes:rendered', function () { panesReady = true; });

  // Navigate through a synthetic anchor click so the viewer's delegated
  // a[href^="#"] router resolves page + anchor for us (comments.js does the same).
  function navTo(hash) {
    var a = document.createElement('a');
    a.href = hash;
    a.style.display = 'none';
    document.body.appendChild(a);
    a.click();
    a.remove();
  }

  function scrollToHit(hit) {
    var el = hit.id ? document.getElementById(hit.id) : null;
    if (!el && hit.blockIdx >= 0) {
      var side = hit.lang === CFG.baseLang ? 'left' : 'right';
      el = elPanes.querySelector('.cell-' + side + '[data-block-index="' + hit.blockIdx + '"]') ||
           elPanes.querySelector('.cell-left[data-block-index="' + hit.blockIdx + '"]');
    }
    if (!el) return;
    // The canonical cell may be in a hidden column (mode-left / mode-right); fall
    // back to its row, exactly as viewer.js's scrollToAnchor does.
    var target = el.getClientRects().length ? el : (el.closest('.align-row') || el);
    target.scrollIntoView({ block: 'center' });
    target.classList.add('target-flash');
    setTimeout(function () { target.classList.remove('target-flash'); }, 1300);
  }

  function goToHit(hit) {
    // Clicking before viewer.js has its manifest would take navigate() down a
    // path where state.manifest is still null; wait for the first render instead.
    if (!panesReady) { once('panes:rendered', function () { goToHit(hit); }); return; }
    if (isNarrow()) closePanel();
    // renderAligned dispatches panes:rendered and only THEN scrolls (viewer.js
    // scrollToAnchor / scrollTop = 0), so defer a tick to land last.
    var reveal = function () { setTimeout(function () { scrollToHit(hit); }, 0); };
    if (elPanes.dataset.pageId === hit.pageId) { reveal(); return; }
    once('panes:rendered', reveal);          // register BEFORE navigating
    navTo('#' + encodeURIComponent(hit.id || hit.pageId));
  }

  // ------------------------------------------------------------------ panel ----

  var KIND_CHIPS = [['', 'All'], ['s', 'Statements'], ['h', 'Sections'], ['P', 'Proofs']];

  function buildPanel() {
    var p = document.createElement('aside');
    p.id = 'srch-panel';
    p.className = 'srch-ui';
    p.hidden = true;
    p.setAttribute('aria-label', 'Search');
    p.innerHTML =
      '<div class="srch-head">' +
        '<input id="srch-q" type="search" autocomplete="off" autocapitalize="off" ' +
               'spellcheck="false" placeholder="Search this volume…">' +
        '<button type="button" class="srch-x" aria-label="Close">✕</button>' +
      '</div>' +
      '<div class="srch-tools">' +
        '<div class="srch-chips" data-group="kind">' +
          KIND_CHIPS.map(function (c) {
            return '<button type="button" class="cmt-btn" data-kind="' + c[0] + '">' + c[1] + '</button>';
          }).join('') +
        '</div>' +
        '<div class="srch-chips" data-group="lang">' +
          '<button type="button" class="cmt-btn" data-langs="fr">FR</button>' +
          '<button type="button" class="cmt-btn" data-langs="en">EN</button>' +
          '<button type="button" class="cmt-btn" data-langs="fr,en">FR·EN</button>' +
        '</div>' +
        '<label class="srch-all"><input type="checkbox" class="srch-allbox"> ' +
          'All volumes <span class="srch-hint">(loads ~4 MB)</span></label>' +
      '</div>' +
      '<div class="srch-status" role="status" aria-live="polite"></div>' +
      '<div class="srch-list"></div>';
    // Inside #layout, not <body>: see #srch-panel in viewer.css.
    (document.getElementById('layout') || document.body).appendChild(p);

    input = p.querySelector('#srch-q');
    listEl = p.querySelector('.srch-list');
    statusEl = p.querySelector('.srch-status');

    p.querySelector('.srch-x').addEventListener('click', closePanel);
    p.querySelector('.srch-tools').addEventListener('click', onTool);
    p.querySelector('.srch-allbox').addEventListener('change', onAllVols);
    listEl.addEventListener('click', onListClick);
    input.addEventListener('input', onInput);
    input.addEventListener('keydown', onInputKey);
    return p;
  }

  var debounceTimer;
  function onInput() {
    state.q = input.value;
    clearTimeout(debounceTimer);
    debounceTimer = setTimeout(search, DEBOUNCE);
  }

  function onInputKey(e) {
    if (e.key === 'ArrowDown') { e.preventDefault(); select(1); }
    else if (e.key === 'ArrowUp') { e.preventDefault(); select(-1); }
    else if (e.key === 'Enter') {
      var rows = listEl.querySelectorAll('.srch-row');
      var row = rows[state.sel >= 0 ? state.sel : 0];
      if (row) { e.preventDefault(); row.click(); }
    }
  }

  function onTool(e) {
    var b = e.target.closest('button[data-kind], button[data-langs]');
    if (!b) return;
    if (b.hasAttribute('data-kind')) {
      state.kind = b.getAttribute('data-kind');
      store('srchKind', state.kind);
    } else {
      state.langs = b.getAttribute('data-langs').split(',');
      store('srchLangs', state.langs.join(','));
      loadActiveShards();
    }
    search();
  }

  function onAllVols(e) {
    state.allVols = e.target.checked;
    store('srchAll', state.allVols ? '1' : '0');
    input.placeholder = state.allVols ? 'Search all volumes…' : 'Search this volume…';
    if (state.allVols) loadTitles().then(function () { loadActiveShards(); search(); });
    else search();
  }

  function onListClick(e) {
    var more = e.target.closest('button[data-act="more"]');
    if (more) {
      state.shown = Math.min(state.shown + PAGE_SIZE, state.results.length);
      render();
      return;
    }
    var row = e.target.closest('button.srch-row');
    if (row) goToHit(state.results[+row.getAttribute('data-i')]);
  }

  function loadActiveShards() {
    activeVols().forEach(function (v) {
      state.langs.forEach(function (lang) { loadShard(v, lang); });
    });
  }

  function syncChips() {
    panel.querySelectorAll('button[data-kind]').forEach(function (b) {
      b.classList.toggle('cmt-primary', b.getAttribute('data-kind') === state.kind);
    });
    panel.querySelectorAll('button[data-langs]').forEach(function (b) {
      b.classList.toggle('cmt-primary', b.getAttribute('data-langs') === state.langs.join(','));
    });
  }

  function openPanel() {
    if (!panel.hidden) { input.focus(); input.select(); return; }
    var cmt = document.getElementById('cmt-panel');       // the two panels share the slot
    if (cmt) cmt.hidden = true;
    if (isNarrow() && elSidebar) elSidebar.classList.remove('open');
    panel.hidden = false;
    loadManifest().then(function () { if (!panel.hidden) search(); });
    loadActiveShards();
    if (state.allVols) loadTitles().then(function () { loadActiveShards(); });
    render();
    input.focus();
    input.select();
  }

  /* Focus must not stay inside a hidden element: it is wrong for assistive tech,
     and it would leave the "/" shortcut dead (the handler ignores keys typed into
     an input, so the still-focused query box would swallow every "/"). */
  function closePanel() {
    if (!panel || panel.hidden) return;
    panel.hidden = true;
    if (panel.contains(document.activeElement)) {
      var toggle = document.getElementById('srch-toggle');
      if (toggle) toggle.focus(); else document.activeElement.blur();
    }
  }

  function store(key, value) { try { localStorage.setItem(key, value); } catch (_) {} }
  function recall(key) { try { return localStorage.getItem(key); } catch (_) { return null; } }

  // ------------------------------------------------------------------- boot ----

  function boot(cfg) {
    CFG = cfg;
    panel = buildPanel();

    state.kind = recall('srchKind') || '';
    if (!/^(|s|h|P)$/.test(state.kind)) state.kind = '';
    var langs = (recall('srchLangs') || '').split(',').filter(function (l) {
      return l === cfg.baseLang || (cfg.rightLangs || []).indexOf(l) >= 0;
    });
    // Default to whatever the reader currently has on screen.
    if (!langs.length) {
      langs = document.body.classList.contains('mode-right')
        ? [(cfg.rightLangs || [cfg.baseLang])[0]] : [cfg.baseLang];
    }
    state.langs = langs;
    state.allVols = recall('srchAll') === '1';
    panel.querySelector('.srch-allbox').checked = state.allVols;
    if (state.allVols) input.placeholder = 'Search all volumes…';

    var toggle = document.getElementById('srch-toggle');
    if (toggle) toggle.addEventListener('click', function () {
      if (panel.hidden) openPanel(); else closePanel();
    });
    // Symmetric with openPanel() hiding #cmt-panel — no edit to comments.js.
    var cmtToggle = document.getElementById('cmt-toggle');
    if (cmtToggle) cmtToggle.addEventListener('click', closePanel);
  }

  /* "/" and Cmd/Ctrl+K open the panel, Escape closes it. No conflict with the
     viewer's ←/→ pager: that handler only acts on the arrow keys, bails on any
     modifier, and bails when the target is an input — which the query box is.
     Note we do NOT bail on shiftKey for "/": on a French AZERTY keyboard "/" is
     Shift+":" and e.key is still "/". */
  document.addEventListener('keydown', function (e) {
    if (!panel) return;
    if (e.key === 'Escape' && !panel.hidden) { e.preventDefault(); closePanel(); return; }
    if ((e.metaKey || e.ctrlKey) && !e.altKey && (e.key === 'k' || e.key === 'K')) {
      e.preventDefault();
      openPanel();
      return;
    }
    if (e.metaKey || e.ctrlKey || e.altKey) return;
    var t = e.target;
    if (t && (t.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName || ''))) return;
    if (e.key === '/') { e.preventDefault(); openPanel(); }
  });

  if (window.TVConfigPromise && typeof window.TVConfigPromise.then === 'function') {
    // Our own catch: viewer.js's rejection handler covers its chain, not ours.
    window.TVConfigPromise.then(boot).catch(function (e) {
      console.warn('search: config unavailable', e);
    });
  }
})();

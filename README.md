# sga

Bilingual online edition of the Séminaire de Géométrie Algébrique du Bois-Marie
(SGA 1–7), served at https://grothendiecksga.com (GitHub Pages).

- `index.html`, `sga<N>.html` — interactive side-by-side fr/en viewer (viewer/ +
  per-volume JSON under `data/<vol>/`).
- `read/` — **generated** static text edition (one crawlable HTML page per
  section, fr + en), plus `sitemap.xml`, `robots.txt`, `llms.txt`. Rebuild with
  `scripts/build_static_pages.py` after any `data/` change (the pre-commit hook
  does this automatically; see `scripts/stamp_version.sh` for recreating hooks
  on a fresh clone). Don't edit files under `read/` by hand.
- `scripts/sync_data.sh` — pulls viewer data from the transcription repos
  (clobbers `data/`, including `config.json` edits).

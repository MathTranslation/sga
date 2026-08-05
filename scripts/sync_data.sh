#!/usr/bin/env bash
# Sync per-volume viewer JSON from sga-data/<vol>/data/ into data/<vol>/, plus
# the bilingual term list into data/glossary.json.
# Mirrors the source: files deleted or changed in sga-data are deleted/updated in data/.
#
# proposals.json is excluded: it is sga-data's agent→reviewer workflow file, read
# by translation-viewer's proposals.js, which this site's viewer/ does not carry.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
VOLUMES=(sga1 sga2 sga3 sga4 sga4.5 sga5 sga6 sga7)

for v in "${VOLUMES[@]}"; do
  src="$ROOT/sga-data/$v/data/"
  dst="$ROOT/data/$v/"
  if [[ ! -d "$src" ]]; then
    echo "WARN: missing $src — skipped" >&2
    continue
  fi
  mkdir -p "$dst"
  rsync -a --delete --exclude='proposals.json' --exclude='.DS_Store' "$src" "$dst"
  echo "$v: $(find "$dst" -type f | wc -l | tr -d ' ') files"
done

# sga-data names its own viewer pages "SGA N reviewer"; this site is the public
# reading edition, where the volume is just "SGA N". pageTitle reaches the
# reader twice — viewer.js sets document.title from it, and
# build_static_pages.py uses it for read/ titles, breadcrumbs and the landing
# cards — so strip the suffix here, at the one point both consumers read. Doing
# it by hand in data/ would only last until the next rsync. Text substitution,
# not a JSON round-trip, to keep the diff to the one line that changes.
python3 - "$ROOT" <<'PY'
import pathlib, re, sys

root = pathlib.Path(sys.argv[1])
pat = re.compile(r'("pageTitle"\s*:\s*"[^"]*?) reviewer"')
for cfg in sorted(root.glob("data/*/config.json")):
    old = cfg.read_text(encoding="utf-8")
    new, n = pat.subn(r'\1"', old)
    if n:
        cfg.write_text(new, encoding="utf-8")
        print("%s: dropped 'reviewer' from %d pageTitle(s)" % (cfg.parent.name, n))
PY

# glossary.json — the bilingual term list (fr → en, category, exemplar citations),
# maintained upstream by sga-data/scripts/glossary_*.py. Copied verbatim: unlike the
# per-volume JSON it carries nothing that points at a page layout, so there is nothing
# to repoint. GLOSSARY.md and candidates/ stay upstream — the first is a generated
# human view of this file, the second is mining scratch.
if [[ -f "$ROOT/sga-data/glossary/glossary.json" ]]; then
  cp "$ROOT/sga-data/glossary/glossary.json" "$ROOT/data/glossary.json"
  # Also proves what landed in data/ is valid JSON of the shape readers expect.
  python3 -c 'import json,sys; print("glossary: %d entries" % len(json.load(open(sys.argv[1]))["entries"]))' \
          "$ROOT/data/glossary.json"
else
  echo "WARN: missing sga-data/glossary/glossary.json — data/glossary.json left as is" >&2
fi

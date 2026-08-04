#!/usr/bin/env bash
# Sync per-volume viewer JSON from sga-data/<vol>/data/ into data/<vol>/, plus
# the exposé summaries into data/summaries.json.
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

# summaries.json — one beginner-facing bilingual hook per exposé, written and
# validated upstream by sga-data/scripts/build_summaries.py. It feeds the
# landing page's "exposé of the day" card (build_static_pages.py reads it from
# data/, like everything else the card needs).
#
# The one thing that cannot cross unchanged is href: sga-data mounts each volume
# in its own directory (sga1/paper.html#I), this site mounts them at the root
# (sga1.html#I). Rewriting it here — not at render time — keeps the copy in data/
# self-consistent, so anything reading it gets links that work on this site.
# Text substitution again, not a JSON round-trip: data/summaries.json is
# committed, and keeping upstream's formatting keeps its diff to the entries that
# actually changed.
if [[ -f "$ROOT/sga-data/summaries.json" ]]; then
  python3 - "$ROOT" <<'PY'
import json, pathlib, re, sys

root = pathlib.Path(sys.argv[1])
src = root / "sga-data" / "summaries.json"
dst = root / "data" / "summaries.json"

text, n = re.subn(r'("href"\s*:\s*")([^"/]+)/paper\.html#', r'\1\2.html#',
                  src.read_text(encoding="utf-8"))
entries = json.loads(text)["entries"]        # also proves the rewrite kept it valid JSON
if n != len(entries):
    # Upstream changed the href shape: the unrewritten ones would 404 here.
    print("WARN: %d of %d summaries href(s) repointed — check sga-data's href format"
          % (n, len(entries)), file=sys.stderr)
dst.write_text(text, encoding="utf-8")
print("summaries: %d exposés, %d href(s) repointed to this site's layout"
      % (len(entries), n))
PY
else
  echo "WARN: missing sga-data/summaries.json — data/summaries.json left as is" >&2
fi

#!/usr/bin/env bash
# Manual / laptop run of the daily pipeline during the preview phase (before ada is set up).
# Same steps as hub.run daily, without the server sandbox: Claude runs with --restricted (no shell),
# Codex in its own workspace sandbox. Does NOT commit or push; see the end for the publish commands.
#
#   tools/local_daily.sh [YYYY-MM-DD]        # default: today (Europe/Zurich)
set -euo pipefail
cd "$(dirname "$0")/.."
export PATH="$HOME/.nvm/versions/node/v22.23.4/bin:$PATH"
D=${1:-$(TZ=Europe/Zurich date +%F)}
LAST=$(ls data/daily/*.json | sort | tail -1 | xargs -n1 basename | sed 's/.json$//')
[ -f "data/daily/$D.json" ] && { echo "issue for $D exists"; exit 0; }
ANNOUNCED=$(python3 -c "
import datetime as dt; from hub.run import arxiv_announced
print(1 if arxiv_announced(dt.date.fromisoformat('$D')) else 0)")
echo "date $D, previous issue $LAST, arXiv announced today: $ANNOUNCED"
ARGS=(--date "$D" --since "$LAST"); [ "$ANNOUNCED" = 1 ] || ARGS+=(--no-arxiv)
python3 -m hub.collect "${ARGS[@]}"
python3 -m hub.discover --date "$D" --engine claude --days 3 || echo "discovery failed (continuing)"
python3 -m hub.fulltext --date "$D"
python3 -m hub.curate --date "$D" --engine claude
python3 -m hub.factcheck --date "$D" --engine codex || echo "FACT-CHECK FAILED"
python3 -m hub.site --out .work/site-check | tail -1
python3 - "$D" <<'EOF'
import json, sys
d = json.load(open(f"data/daily/{sys.argv[1]}.json"))
print("lede:", d["lede"])
print("core:", sum(len(g["items"]) for g in d["groups"]), "groups:", len(d["groups"]), "adjacent:", len(d["adjacent"]))
print("validator warnings:", d["meta"]["warnings"])
print("fact-check:", (d["meta"].get("factcheck") or {}).get("model", "MISSING"))
EOF
echo "publish with: git add data/candidates/$D.json data/daily/$D.json data/stories.json data/discovery && git commit -m 'Daily issue $D' && git push"

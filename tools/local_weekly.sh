#!/usr/bin/env bash
# Manual / laptop run of the weekly newsletter (Saturday) during the preview phase. Does NOT push.
#   tools/local_weekly.sh [YYYY-Www]        # default: the current ISO week
set -euo pipefail
cd "$(dirname "$0")/.."
export PATH="$HOME/.nvm/versions/node/v22.23.4/bin:$PATH"
W=${1:-$(TZ=Europe/Zurich date +%G-W%V)}
[ -f "data/weekly/$W.json" ] && { echo "weekly $W exists"; exit 0; }
python3 -m hub.weekly --week "$W" --engine claude
python3 -m hub.site --out .work/site-check | tail -1
echo "publish with: git add data/weekly/$W.json && git commit -m 'Weekly newsletter $W' && git push"

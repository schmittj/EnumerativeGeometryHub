"""Re-run the validator on the stored agent outputs of a tree (after validator changes).

    python3 tools/revalidate.py data/backtest/claude
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from hub.common import read_json  # noqa: E402
from hub.curate import run  # noqa: E402

tree = ROOT / sys.argv[1]
issues = sorted((tree / "daily").glob("*.json"))
jobs = {p.stem: ROOT / read_json(p)["meta"]["job"] for p in issues}
secs = {p.stem: read_json(p)["meta"]["seconds"] for p in issues}
(tree / "stories.json").unlink(missing_ok=True)
for p in issues:
    p.unlink()
for d in sorted(jobs):
    iss = run(d, jobs[d].name.split("-")[0], tree, from_job=jobs[d])
    iss["meta"]["seconds"] = secs[d]
    import json
    (tree / "daily" / f"{d}.json").write_text(json.dumps(iss, ensure_ascii=False, indent=1) + "\n")

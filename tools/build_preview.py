"""Build the prototype preview: one site per backtest engine plus a landing page with the comparison.

    python3 tools/build_preview.py            # -> _site/ (claude/, codex/, index.html)
"""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from hub.site import build, md  # noqa: E402

OUT = ROOT / "_site"
VARIANTS = [("claude-v3", "Claude Opus 5.5, fact-checked by GPT-6.3 Astra"), ("codex-v3", "GPT-6.3 Astra")]


def main():
    import shutil
    if OUT.exists():
        shutil.rmtree(OUT)
    for key, name in VARIANTS:
        build(ROOT / "data" / "backtest" / key, OUT / key, f"Prototype · backtest curated by {name}")
    report = subprocess.run([sys.executable, str(ROOT / "tools" / "compare.py"), "data/backtest/claude-v3", "data/backtest/codex-v3"],
                            cwd=ROOT, capture_output=True, text=True).stdout
    notes = (ROOT / "docs" / "PREVIEW.md").read_text() if (ROOT / "docs" / "PREVIEW.md").exists() else ""
    page = f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Prototype preview</title><link rel="stylesheet" href="claude-v3/static/style.css"><link rel="stylesheet" href="claude-v3/static/katex/katex.min.css">
<style>table{{border-collapse:collapse;font-family:system-ui,sans-serif;font-size:.78rem}}td,th{{border-bottom:1px solid var(--line);padding:.2rem .4rem;text-align:left;vertical-align:top}}</style></head>
<body><main><h1>Enumerative Geometry &amp; Moduli Digest: prototype</h1>
<p>Backtest over the arXiv announcements of 3–16 December 2026 (10 days) and the newsletter for week 50, with identical inputs and prompts for both models:</p>
<ul><li><a href="claude-v3/">Recommended: curated by Claude Opus 5.5, fact-checked by GPT-6.3 Astra</a></li><li><a href="codex-v3/">Curated by GPT-6.3 Astra alone</a></li></ul>
<div class="prose">{md(notes)}</div>
<details class="fold"><summary>Comparison data</summary><div class="prose">{__import__('markdown').markdown(report, extensions=['tables'])}</div></details>
</main><script defer src="claude-v3/static/katex/katex.min.js"></script><script defer src="claude-v3/static/katex/contrib/auto-render.min.js"></script><script defer src="claude-v3/static/site.js"></script></body></html>"""
    (OUT / "index.html").write_text(page)
    print(f"preview in {OUT}")


if __name__ == "__main__":
    main()

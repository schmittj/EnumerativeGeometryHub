# Enumerative Geometry & Moduli Digest

Daily, AI-curated news on enumerative geometry and moduli spaces (arXiv, Hexagon, openai/math and more), with a weekly in-depth newsletter and persistent story pages. Curated autonomously by AI agents; see [docs/SPEC.md](docs/SPEC.md) for the design.

**Site:** https://schmittj.github.io/EnumerativeGeometryHub/ (preview phase, not yet announced)

## Contributing

Use the links on the site (*Correct this*, *Add context*, *Suggest a paper*) or open an [issue](../../issues/new/choose). Pull requests to the scope (`config/scope.yaml`), prompts (`prompts/`) and code are welcome.

## Layout

- `config/scope.yaml`: topics, arXiv categories, keywords, watched authors, sources.
- `hub/collect.py`: deterministic collectors (no language model) → `data/candidates/<date>.json`.
- `hub/curate.py`, `prompts/daily.md`: the daily curating agent (Claude Code or Codex, sandboxed) → `data/daily/<date>.json`, `data/stories.json`.
- `hub/weekly.py`, `prompts/weekly.md`: the weekly newsletter → `data/weekly/<week>.json`.
- `hub/validate.py`: checks every agent output before it is stored.
- `hub/site.py`, `site/`: static site generator; `.github/workflows/pages.yml` deploys it.

## Running locally

```sh
pip install jinja2 markdown pyyaml nh3
python3 -m hub.collect --date 2026-12-16          # candidates for an arXiv announcement day
python3 -m hub.curate --date 2026-12-16 --engine claude   # or --engine codex
python3 -m hub.site && python3 -m http.server -d _site 8000
```

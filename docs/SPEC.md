# Enumerative Geometry & Moduli Digest: specification (draft v0.1, 2026-12-16)

## 1. Purpose

A public, fully AI-curated news site for research mathematicians in enumerative geometry and moduli spaces. It answers three questions in two minutes a day:

1. What appeared today that matters to me (arXiv, Hexagon, openai/math and similar repositories, community activity)?
2. How does it connect to what I know: which line of work (*story*), which method, parallel or competing results?
3. Who produced it as the source states it: human, AI-assisted or AI-generated, and is it conditional on a conjecture?

A weekly newsletter explains the week's main developments in depth. Persistent **story pages** accumulate into a map of the field: someone preparing a survey talk should be able to reconstruct several months of progress on, say, completeness of Pixton's relations in fifteen minutes.

## 2. Design principles

- **Attention budget.** Every visible element must earn its place. Per item: title, authors, identifier, a ≤ 30-word takeaway (result + method), small provenance pills. Everything else sits behind one `more` toggle. Disclaimers live on the About page, provenance evidence in tooltips. A dedicated de-clutter review pass checks every template and prompt change against this.
- **Group, don't cap.** No daily quota. Volume is absorbed by grouping items into stories and folding adjacent items into one collapsed line each.
- **Claims, not verdicts.** The agents never judge correctness. Summaries attribute ("the authors prove"), hypotheses are preserved exactly, and there is no hype vocabulary (enforced by the validator).
- **Evidence-only provenance.** Labels come only from explicit statements: Hexagon's `authorshipMode`/`humanUnderstanding`, openai/math, statements in comments, abstracts or acknowledgements. AI use is never inferred from writing style. No label means "undisclosed", not "human".
- **Links, not hosting.** The repository stores metadata and summaries only.

## 3. Sources

| Source | How | Notes |
|---|---|---|
| arXiv math.AG (all new + cross-lists) | `arxiv.org/catchup/<archive>/<date>` (allowed by robots.txt, crawl-delay 15 s) or RSS | ~30-60 per day |
| arXiv math.CO, SG, GT, AT, RT, NT, QA, DG, KT, math-ph, hep-th | same pages, keyword regex + watched authors prefilter | `config/scope.yaml` |
| Revised versions (v2+) | same pages | only watched authors; reported if the change is substantive |
| Hexagon | public JSON API `hexagonmath.org/api/v1/works` | all math.AG + keyword matches; provenance fields kept verbatim |
| openai/math | GitHub API: manuscript folders added since the last run | |
| mathcommunity/oai-math-revised | GitHub API: merged pull requests | |
| Agent web search | during curation, ~10-20 searches/day | for connections only, never as a primary source |
| Planned | personal pages (diffed), VibeMathed/whataifound/Palomar, Bluesky/Mathstodon accounts, MathOverflow tags | measured by unique yield before being added |
| Not planned | X (cost and terms; revisit if a cheap API exists), scraping paywalled journals | |

## 4. Schedule (Europe/Zurich, on ada)

- arXiv announces Sun-Thu at 20:00 US Eastern = 02:00 Zurich Mon-Fri (01:00 during the DST mismatch weeks). The catchup page for that date is complete from then on.
- **Daily**, Mon-Fri: a poller starts at 02:15 and checks every 15 min whether today's announcement is out. Then: collect (~3 min), curate (20-45 min), validate, build, commit, push. The issue is usually live by ~03:30-04:30: before the European morning, and in the evening for the Americas. Deadline 07:30: if arXiv has not announced (holiday, outage), publish a non-arXiv issue if there is core material, otherwise nothing. A stale feed is never turned into "no new papers today".
- Weekend items (Hexagon, GitHub) go into Monday's issue.
- **Weekly**, Saturday 07:00: newsletter for Mon-Fri (+ items collected through Friday night).
- Holidays: arXiv does not announce on 25 Dec and 1 Jan 2027 (both Fridays). The poller handles this without a calendar.

## 5. Pipeline

```
collectors (Python, no LLM)  ->  data/candidates/<date>.json
curating agent (sandboxed)   ->  .work/jobs/<run>/out/issue.json     (proposal only)
validator (Python)           ->  data/daily/<date>.json, data/stories.json
site builder (Jinja2)        ->  _site/ (GitHub Actions deploys to Pages on push)
```

- The **agent** runs in a fresh job directory containing copies of its inputs only. Claude: `claude -p --restricted` with Read/Glob/Grep/Write/WebSearch/WebFetch (no shell). Codex: `codex exec --sandbox workspace-write` with web search. It has no git credentials and cannot touch the repository. All fetched text is untrusted data.
- The **validator** copies titles, authors, URLs and dates from the candidates (the agent cannot alter them), drops unknown ids, checks every added URL resolves, checks that provenance evidence is a verbatim substring of the collected metadata (otherwise it is flagged), enforces word limits and the hype blacklist, and checks that every candidate was triaged. Warnings are stored with the issue (`meta.warnings`).
- Only the runner script commits and pushes, with a deploy key that the agent's process cannot read (separate Unix user on ada, or bubblewrap). A `flock` prevents overlapping runs. Runs are idempotent per date.
- **Alerts**: an external heartbeat (healthchecks.io-style) pinged after each successful daily run; e-mail on failure or on a weekday without arXiv items. A small "sources last checked" line in the footer.

## 6. Data

- `data/candidates/<date>.json`: everything collected (metadata only), for auditing and replay.
- `data/daily/<date>.json`: validated issue: `lede`, `groups[] {story, title, connection, items[]}`, `adjacent[]`, `revisions[]`, `triage[]`, `meta`.
- Item fields: `id`, `source`, `url`, `title`, `authors` (from collector); `takeaway`, `result`, `method`, `context`, `kind`, `authorship`, `evidence`, `human_understanding`, `conditional_on`, `source_basis`, `relations[] {type, target, note}`, `extra_links[]` (from agent, validated).
- `data/stories.json`: slug → title, summary, created, updated, items. Daily runs attach items and may open stories; the weekly run will also merge or rename them and maintain a "state of play" paragraph (planned).
- `data/weekly/<week>.json`: title, intro, sections (Markdown), plus a deterministic index of the week's items.
- `data/overrides.json` (planned): human-maintained corrections and community context from accepted issues, applied at build time. The bot never writes it.

## 7. Site

- **Today** (front page): date, a ≤ 45-word lede, groups by story, adjacent and revisions folded. A one-line banner advertises the latest weekly issue.
- **Weekly**: newsletter archive. **Stories**: index and one timeline page per story. **Archive**: all daily issues. **About**: scope, method, disclaimers, how to contribute.
- Atom feed (`feed.xml`). Planned: e-mail delivery of the weekly through a hosted double-opt-in service (e.g. Buttondown via its API), or GitHub release notifications; per-story feeds; client-side search (Pagefind).
- **Magic links**: each item has *Correct this* and *Add context*, which open GitHub issue forms pre-filled with the item id. The footer has *Suggest a paper* and *Feedback*. Accepted context becomes a visible community note through `overrides.json`.

## 8. Model choice

Backtest (Dec 3-16, 2026: 10 announcement days and one weekly issue) with identical inputs for Claude Opus 5.5 (`claude -p`) and GPT-6.3 Astra (`codex exec`). Compare:

- automatic: validator errors and warnings, triage coverage, run time, number of core items, agreement between the two models' core sets;
- by review agents and by us: recall of clearly in-scope papers (disagreements adjudicated), accuracy of hypotheses in a sample, quality of method lines and connections, story coherence, clutter.

Options afterwards: one model for everything, or the more schema-disciplined model for daily triage and the stronger reader for the weekly. Keep running both privately for a few weeks before deciding, since rare serious errors need a larger sample.

## 9. Operations on ada

- `cron`: `*/15 2-7 * * 1-5 run-daily` (exits at once when the issue for today exists or the announcement is not out yet), `0 7 * * 6 run-weekly`.
- Keys and tokens in an untracked `~/.config/eg-hub/secrets.env` (mode 600); the agents use subscription logins of the bot user.
- Logs and job directories kept 30 days under `.work/` (untracked).

## 10. Open decisions

See the list presented with the prototype.

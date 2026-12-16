# Enumerative Geometry & Moduli Digest: specification (draft v0.2, 2026-12-16)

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
| arXiv math.AG (all new + cross-lists) | `arxiv.org/catchup/<archive>/<date>` (robots.txt allows it, crawl-delay 15 s) | ~30-60 per day |
| arXiv math.CO, SG, GT, AT, RT, NT, QA, DG, KT, math-ph, hep-th | same pages, keyword regex + watched authors prefilter | `config/scope.yaml` |
| Revised versions (v2+) | same pages | only watched authors; reported if the change is substantive |
| Hexagon | public JSON API | all math.AG + keyword matches; provenance fields and withdrawals kept verbatim |
| Zenodo | public API, scope queries + keyword filter | many AI-assisted preprints appear only here |
| GitHub | repository search (new repos for scope terms), openai/math (CONTENTS.md diff), oai-math-revised (merged PRs) | |
| Discovery agent | free web search, ~15-25 searches/day, returns URLs only; each is verified and added as a candidate | also proposes new regular sources (`data/discovery/sources.jsonl`), reviewed during the run-in phase |
| Planned | personal pages (diffed), VibeMathed/whataifound/Palomar, Bluesky/Mathstodon accounts, MathOverflow tags | measured by unique yield first |
| Not planned | X (cost and terms), paywalled journals | |

Full texts of all candidates are fetched by code (`hub/fulltext.py`: arXiv HTML or PDF via export.arxiv.org at 1 request/3 s, Hexagon/Zenodo/openai/math PDFs, READMEs), converted in a sandbox and cached privately. The agents read these local files; this makes Hexagon PDFs readable for Claude (whose web fetch cannot parse PDFs) and keeps agent context and cost down.

## 4. Schedule (Europe/Zurich, on ada)

- arXiv announces Sun-Thu at 20:00 US Eastern = 02:00 Zurich Mon-Fri (01:00 during the DST mismatch weeks). The catchup page for that date is complete from then on.
- **Daily**, Mon-Fri: a poller starts at 02:15 and checks every 15 min whether today's announcement is out. Then: collect (~3 min), curate (20-45 min), validate, build, commit, push. The issue is usually live by ~03:30-04:30: before the European morning, and in the evening for the Americas. Deadline 07:30: if arXiv has not announced (holiday, outage), publish a non-arXiv issue if there is core material, otherwise nothing. A stale feed is never turned into "no new papers today".
- Weekend items (Hexagon, GitHub) go into Monday's issue.
- **Weekly**, Saturday 07:00: newsletter for Mon-Fri (+ items collected through Friday night).
- Run time per day: discovery ~5 min, full texts 3-10 min, curation ~5 min, fact-check ~5 min. API-billed cost estimate: about $6 per weekday, $32 per week (range $18-60).
- Holidays: arXiv does not announce on 25 Dec and 1 Jan 2027 (both Fridays). The poller handles this without a calendar.

## 5. Pipeline

```
collect (code)  ->  discover (agent, web)  ->  fetch full texts (code)  ->  curate (Claude Opus 5.5)
   ->  validate (code)  ->  fact-check (GPT-6.3 Astra, corrects fields, finds AI-use statements)
   ->  build + commit + push (code)  ->  GitHub Pages
weekly (Saturday): newsletter (Claude Opus 5.5) from the week's validated issues and full texts
```

- **Agents propose, code disposes.** Every agent writes one JSON file in its job directory. The validator copies titles, authors, URLs and dates from the collected metadata, drops unknown ids, enforces word and character limits and a hype blacklist, flags references to the digest's internals, and keeps provenance labels only with evidence: structured metadata (Hexagon, openai/math) or a verbatim quote found in the paper's full text.
- **Sandbox** (`ops/agent_sandbox.py`, design and threat model in `ops/SETUP-ada.md`, reviewed in three rounds by GPT-6.3 Astra, Gemini 4 Neon and a Claude penetration test):
  - network: own network namespace via pasta, with nftables blocking private, special and ETH destinations;
  - files: bubblewrap with a minimal `/etc`, a read-only job directory except `out/`, and a fresh home per run from a per-engine template;
  - process: no capabilities, no nested user namespaces, a seccomp filter, an allowlisted environment, cgroup limits;
  - credentials: only login-token refreshes flow back, read without following symlinks.

  The publisher reads agent output without following symlinks and with size caps, converts PDFs in a network-less sandbox, and fetches only HTTPS on port 443 with the address checked at connection time.
- Only the runner commits and pushes, with a deploy key for this repository; `hub.run` refuses to start agents unsandboxed. A lock prevents overlapping runs; an issue counts as done only once it is in `origin/main`.
- **Alerts**: healthchecks.io-style heartbeat after each run, `/fail` with the error otherwise; fact-check or discovery failures are reported but do not block the issue; a failed arXiv collection does.

## 6. Data

- `data/candidates/<date>.json`: everything collected (metadata only), for auditing and replay.
- `data/daily/<date>.json`: validated issue: `lede`, `groups[] {story, title, connection, items[]}`, `adjacent[]`, `revisions[]`, `triage[]`, `meta`.
- Item fields: `id`, `source`, `url`, `title`, `authors` (from collector); `takeaway`, `result`, `method`, `context`, `kind`, `authorship`, `evidence`, `human_understanding`, `conditional_on`, `source_basis`, `relations[] {type, target, note}`, `extra_links[]` (from agent, validated).
- `data/stories.json`: slug → title, summary, created (metadata only). Items are derived from the daily issues at build time, so reruns cannot corrupt story timelines. Merging stories and a "state of play" paragraph per story are planned.
- `data/weekly/<week>.json`: title, intro, sections (Markdown), plus a deterministic index of the week's items.
- `data/overrides.json`: human-maintained corrections, hidden items and community notes from accepted issues, applied at build time. The bot never writes it.

## 7. Site

- **Today** (front page): date, a ≤ 45-word lede, groups by story, adjacent and revisions folded. A one-line banner advertises the latest weekly issue.
- **Weekly**: newsletter archive. **Stories**: index and one timeline page per story. **Archive**: all daily issues. **About**: scope, method, disclaimers, how to contribute.
- Atom feed (`feed.xml`). Planned: e-mail delivery of the weekly through a hosted double-opt-in service (e.g. Buttondown via its API), or GitHub release notifications; per-story feeds; client-side search (Pagefind).
- **Magic links**: each item has *Correct this* and *Add context*, which open GitHub issue forms pre-filled with the item id. The footer has *Suggest a paper* and *Feedback*. Accepted context becomes a visible community note through `overrides.json`.

## 8. Model choice

Decided after a 10-day backtest (3-16 December 2026) with blind judging by Gemini 4 Neon: **Claude Opus 5.5 edits** (tighter selection, better grouping, method information, economy), **GPT-6.3 Astra fact-checks** every core item against the paper (slightly more accurate on details; in the backtest it corrected most items, mostly precision fixes such as "rational Chow ring", missing hypotheses, conditional corollaries). The weekly newsletter is written by Claude. Both engines stay supported (`--engine`), so the roles can be swapped or compared again.

## 9. Operations on ada

See `ops/SETUP-ada.md` (sandbox, bot logins, deploy key, cron) and `docs/OPERATIONS.md` (source access, monitoring, handling feedback).

## 10. Open decisions

See the list presented with the prototype.

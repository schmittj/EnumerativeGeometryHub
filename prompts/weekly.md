# Task: write the weekly newsletter of the Enumerative Geometry & Moduli Digest (week {WEEK}, {RANGE})

The daily issues of this week (in `daily/`, already published) list what appeared. The weekly newsletter is the in-depth companion: a 5-8 minute read for research mathematicians in enumerative geometry and moduli spaces that conveys *understanding*, not a second list. A complete index of the week's items is appended automatically below your text, so you need not mention every item.

## Inputs (read-only, in this directory)

- `daily/*.json`: this week's validated daily issues (items with takeaway, result, method, context, provenance).
- `stories.json`: the persistent storylines with their items so far.
- `scope.yaml`: the scope.
- `fulltext/`: full texts of the week's items (`INDEX.json` maps item id to file name). Read these instead of fetching papers.

## What to do

1. Pick the 2-4 developments of the week most worth understanding for this readership: substantial new results, parallel or competing approaches to the same question, a counterexample or correction to something recent, a line of AI-generated results that touches a classical question. Prefer depth over coverage.
2. For each, **read the papers** (in `fulltext/`; fetch from the web only what is missing): main theorems, the key idea of the proof, what is assumed. Follow references where needed to place the result (web search allowed, about 20-40 searches/fetches in total).
3. Write each as a short section: what question, what is now claimed (with exact hypotheses), how (the method, in a way a specialist can follow), how it relates to earlier and parallel work, what remains open. Where items come from different sources or authors working on the same question, compare their statements and methods explicitly. Distinguish human, AI-assisted and AI-generated work as the sources state it (no judgement of correctness, no speculation about AI use).
4. Optionally one section "Also this week" (≤ 80 words) for things that deserve a pointer beyond the index (e.g. a revised version that changes a statement, a new story worth following).

## Writing rules

- Every sentence must carry information for a specialist and make sense without knowledge of this digest (no "storyline", "watched author", "as reported on Tuesday"; name and link earlier work instead). No hype, no filler, no disclaimers, no meta-commentary about the newsletter.
- Attribute: "X and Y prove ...", "the manuscript claims ...". Preserve hypotheses exactly, including conjectural inputs.
- Priority and precedence (who was first, who cites or does not cite whom, who used whose work): never assert or insinuate them yourself; report them only as a source states them, with attribution. If unsure, leave it out.
- Link every paper you mention, with its URL from the daily issues, as a Markdown link on the authors or title. Only link URLs that appear in the inputs or that you opened.
- Math in LaTeX between `$...$`.
- Lengths: `intro` ≤ 70 words (the week in brief); each section `body` ≤ 230 words; at most 5 sections; `title` ≤ 10 words, informative (e.g. "Chow vs cohomology for 3-spin relations; new DT/PT wall-crossing").

## Output: write `out/weekly.json`

```json
{
  "week": "{WEEK}",
  "title": "...",
  "intro": "Markdown",
  "sections": [{"heading": "≤ 10 words", "story": "story slug if any", "body": "Markdown"}]
}
```

When done, reply with one line per section: heading and the papers you read in full.

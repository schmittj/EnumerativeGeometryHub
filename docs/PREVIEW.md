## How to read this preview

Each version is the site as it would have looked if the system had run every workday from 3 to 16 December 2026 (front page = 16 December). Click through the days with ← →, open **more** on an item, hover the small labels (AI, AI-assisted, conditional, abs), try **AI only**, and look at **Weekly** (week of 7–11 December) and **Stories**.

## What the comparison showed

- Blind judging by Gemini 4 Neon over 6 of the 10 days, in two rounds, preferred Claude's daily issues both times: tighter selection (69 core items in 10 days vs 109), better grouping, method information in almost every item, fewer words. Astra was slightly more accurate on details and broader in coverage; most of its extra items are fine as "also of interest".
- Both made errors a specialist would catch: Claude dropped hypotheses (e.g. a characteristic restriction) and once reported a withdrawn Hexagon item as live; Astra once reversed a priority story (who reused whose proof).
- Hence the recommended setup: Claude Opus 5.5 writes the issue, then GPT-6.3 Astra checks every summary against the paper and corrects it (about 5 minutes per day). Over the 10 days it corrected 61 of 69 items, mostly precision fixes ("Chow ring" → "rational Chow ring", "partition function" → "reduced partition function", reversed indices, a corollary that is conditional on $\mathrm{CH}^\bullet(\mathcal A_4)$ being tautological). It caught 2 of the 3 errors the judge had found on 10 December.
- A free-ranging discovery agent (tested once, on 16 December, looking back two weeks) found 8 in-scope items outside all feeds: e.g. a GitHub repository claiming the primary MNOP correspondence for all smooth projective threefolds, Zenodo-only preprints, a new Lean reformalization of OpenAI's Nagata proof. Zenodo and GitHub search are now also collected programmatically. These items are not in the backtest above.
- Weekly newsletter: the judge narrowly preferred Claude's (readability, comparisons of parallel work) over Astra's (more accurate and deeper, harder to read).

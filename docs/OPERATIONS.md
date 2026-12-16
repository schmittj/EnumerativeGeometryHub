# Operations (server "ada")

## Accounts and isolation

Two Unix accounts, so that text from papers and web pages (prompt injection) can never reach credentials:

- `eghub` (publisher): owns the git checkout and a deploy key or fine-grained token for this repository only (Contents: write; no Workflows, no other repositories). Runs cron, collectors, validator, site build, `git push`.
- `eghub-agent` (agent): owns only the agent CLIs' logins (Claude Code, Codex). No ssh keys, no git credentials, no sudo, cannot read `eghub`'s home. The publisher starts the agent as this user on a copy of the inputs, e.g.

```sh
sudo -u eghub-agent -- bwrap --ro-bind / / --tmpfs /tmp --bind "$JOB" "$JOB" --dev /dev --proc /proc \
     --unsetenv SSH_AUTH_SOCK --chdir "$JOB" claude -p --restricted --tools Read,Glob,Grep,Write,WebSearch,WebFetch ...
```

  (Grant `eghub` a sudoers rule for exactly this command.) The job directory is the only writable place; the output is read back by the publisher and validated before anything is stored.

Until this is set up, run the agent with `--restricted` and a tool allowlist (Claude) or `--sandbox workspace-write` (Codex), as `hub/curate.py` does, and do not keep other secrets in the same account.

## Install

```sh
git clone git@github.com:<owner>/EnumerativeGeometryHub.git ~/EnumerativeGeometryHub
cd ~/EnumerativeGeometryHub && python3 -m pip install --user jinja2 markdown pyyaml nh3
mkdir -p ~/.config/eg-hub && chmod 700 ~/.config/eg-hub
echo "HEALTHCHECK_URL=https://hc-ping.com/<uuid>" > ~/.config/eg-hub/secrets.env && chmod 600 ~/.config/eg-hub/secrets.env
python3 -m hub.run daily --dry-run      # writes to .work/dry, publishes nothing
```

## Cron (crontab of `eghub`)

```
CRON_TZ=Europe/Zurich
*/15 2-7 * * 1-5  cd ~/EnumerativeGeometryHub && python3 -m hub.run daily  >> .work/cron.log 2>&1
0 7 * * 6         cd ~/EnumerativeGeometryHub && python3 -m hub.run weekly >> .work/cron.log 2>&1
```

`hub.run daily` returns immediately if today's issue is already in `origin/main`, if arXiv has not announced yet (before 07:30), or if another run holds the lock. After 07:30 without an announcement it publishes a non-arXiv issue if there is anything in scope.

## Monitoring

- Heartbeat: a healthchecks.io check expecting a ping Mon-Fri by 08:00 Zurich; `hub.run` pings on success and `/fail` with the error on failure.
- The site shows the curating model and the date of the latest issue; a stale front page is visible to everyone.
- Weekly: look at `meta.warnings` of the week's issues (validator errors are prefixed `ERROR`) and at new GitHub issues.

## Handling feedback

- Corrections and context arrive as GitHub issues (labels `correction`, `context`, `suggestion`, `feedback`).
- Accepted corrections and community context go into `data/overrides.json`, which the site applies at build time and the bot never writes. Opt-out requests from authors are honoured the same way.

### overrides.json format

```json
{
  "arxiv:2612.12345": {
    "notes": [{"text": "Section 2 follows from [Faber 1999](https://arxiv.org/abs/alg-geom/9706006).", "by": "A. Reader", "link": "https://github.com/<owner>/EnumerativeGeometryHub/issues/12"}],
    "fields": {"takeaway": "corrected text"},
    "hide": false
  }
}
```

## Access to sources

- arXiv listings: `arxiv.org/catchup/...` (allowed by robots.txt, 15 s crawl delay; 3 requests per day).
- arXiv full texts: `export.arxiv.org/html|pdf/<id>`, arXiv's endpoint for programmatic access, at most one request every 3 seconds, one connection (`hub/fulltext.py`). About 50-150 papers per day, i.e. 3-10 minutes. Its robots.txt disallows crawlers; we are not crawling but fetching the day's listed papers once, as arXiv's API terms describe. If arXiv objects, switch to arxiv.org with the 15 s delay (slower) or fetch only core items after triage.
- Hexagon, Zenodo, GitHub, openai/math: public APIs and PDFs, a few parallel requests.
- Full texts are cached under `.cache/fulltext/` (untracked) and never published.

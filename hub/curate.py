"""Run the curating agent for one day, validate its output and store the issue.

    python3 -m hub.curate --date 2026-12-16 --engine claude            # production layout under data/
    python3 -m hub.curate --date 2026-12-16 --engine codex --tree data/backtest/codex

The agent runs in a fresh job directory under .work/ that contains copies of its inputs only;
it can write nothing but that directory (Claude: no shell tools; Codex: workspace-write sandbox),
has no git credentials, and its output is data that the validator checks before anything is stored.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import time
from pathlib import Path

from .common import ROOT, read_json, write_json
from .validate import validate

ENGINES = {
    "claude": ("claude-opus-5-5", "Claude Opus 5.5"),
    "codex": ("gpt-6.3-astra", "GPT-6.3 Astra"),
}
TIMEOUT = 75 * 60


def command(engine: str, job: Path) -> list[str]:
    model = ENGINES[engine][0]
    if engine == "claude":
        tools = "Read,Glob,Grep,Write,WebSearch,WebFetch"
        return ["claude", "-p", "--model", model, "--restricted", "--no-session-persistence",
                "--tools", tools, "--allowedTools", tools, "--permission-mode", "acceptEdits"]
    return ["codex", "exec", "--model", model, "-c", "model_reasoning_effort=high", "-c", 'web_search="live"',
            "--sandbox", "workspace-write", "-C", str(job), "--skip-git-repo-check", "-"]


def update_stories(stories: dict, issue: dict) -> None:
    for g in issue["groups"]:
        s = stories.setdefault(g["story"], {"title": g.get("new_story", {}).get("title", g["title"]),
                                            "summary": g.get("new_story", {}).get("summary", ""),
                                            "created": issue["date"], "items": []})
        s["updated"] = issue["date"]
        for it in g["items"]:
            if it["id"] not in {x["id"] for x in s["items"]}:
                s["items"].append({"date": issue["date"], "id": it["id"], "title": it["title"],
                                   "takeaway": it["takeaway"], "authorship": it["authorship"]})


def stories_for_agent(stories: dict, keep: int = 8) -> dict:
    return {k: {"title": v["title"], "summary": v["summary"], "updated": v.get("updated"),
                "recent_items": v["items"][-keep:]} for k, v in stories.items()}


def run(date: str, engine: str, tree: Path, check_urls: bool = True, from_job: Path | None = None) -> dict:
    cands = read_json(ROOT / "data" / "candidates" / f"{date}.json")
    if cands is None:
        raise SystemExit(f"no candidates for {date}; run hub.collect first")
    stories = read_json(tree / "stories.json", {})
    if from_job:
        return store(date, engine, tree, cands, stories, from_job, -1, 0, check_urls)
    job = ROOT / ".work" / "jobs" / f"{engine}-{date}-{time.strftime('%Y%m%d-%H%M%S')}"
    (job / "out").mkdir(parents=True)
    (job / "previous").mkdir()
    write_json(job / "candidates.json", cands)
    shutil.copy(ROOT / "config" / "scope.yaml", job / "scope.yaml")
    write_json(job / "stories.json", stories_for_agent(stories))
    prev = sorted(p for p in (tree / "daily").glob("*.json") if p.stem < date)[-3:]
    for p in prev:
        d = read_json(p)
        slim = {"date": d["date"], "lede": d["lede"],
                "items": [{"id": i["id"], "title": i["title"], "takeaway": i["takeaway"], "story": g["story"]}
                          for g in d["groups"] for i in g["items"]]}
        write_json(job / "previous" / p.name, slim)
    prompt = (ROOT / "prompts" / "daily.md").read_text().replace("{DATE}", date)
    (job / "PROMPT.md").write_text(prompt)
    log = job / "agent.log"
    t0 = time.time()
    env = dict(os.environ)
    with open(log, "w") as fh:
        try:
            code = subprocess.run(command(engine, job), input=prompt, text=True, cwd=job, stdout=fh,
                                  stderr=subprocess.STDOUT, timeout=TIMEOUT, env=env).returncode
        except subprocess.TimeoutExpired:
            code = -1
    return store(date, engine, tree, cands, stories, job, code, round(time.time() - t0), check_urls)


def store(date, engine, tree, cands, stories, job, code, secs, check_urls) -> dict:
    log = job / "agent.log"
    raw = read_json(job / "out" / "issue.json")
    if raw is None:
        raise SystemExit(f"{engine} {date}: no out/issue.json (exit {code}); log: {log}")
    issue, warnings = validate(raw, cands, stories, check_urls=check_urls)
    issue["meta"] = {"model": ENGINES[engine][1], "engine": engine, "seconds": secs, "exit": code,
                     "warnings": warnings, "candidates": len(cands["candidates"]),
                     "collector_errors": cands.get("errors", []), "job": str(job.relative_to(ROOT))}
    write_json(tree / "daily" / f"{date}.json", issue)
    update_stories(stories, issue)
    write_json(tree / "stories.json", stories)
    n = sum(len(g["items"]) for g in issue["groups"])
    print(f"{engine} {date}: {n} core items in {len(issue['groups'])} groups, {len(issue['adjacent'])} adjacent, "
          f"{len(warnings)} warnings, {secs}s")
    return issue


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", required=True, nargs="+")
    ap.add_argument("--engine", choices=list(ENGINES), default="claude")
    ap.add_argument("--tree", default="data", help="where daily/ and stories.json live")
    ap.add_argument("--no-url-check", action="store_true")
    ap.add_argument("--from-job", help="re-validate the output of an earlier job directory instead of running the agent")
    a = ap.parse_args()
    for d in a.date:
        try:
            run(d, a.engine, ROOT / a.tree, check_urls=not a.no_url_check,
                from_job=Path(a.from_job).resolve() if a.from_job else None)
        except SystemExit as e:
            print(e)


if __name__ == "__main__":
    main()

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
import sys
import time
from pathlib import Path

from .common import ROOT, load_stories, read_json, write_json, read_agent_json
from .fulltext import copy_into
from .validate import validate

ENGINES = {
    "claude": ("claude-opus-5-5", "Claude Opus 5.5"),
    "codex": ("gpt-6.3-astra", "GPT-6.3 Astra"),
}
TIMEOUT = 75 * 60
PROMPT = "daily.md"


def command(engine: str, job: Path) -> list[str]:
    """The agent command line. With EG_HUB_SANDBOX=1 (production on the server) it runs inside
    ops/agent_sandbox.py (pasta + bubblewrap: no access to the user's home, keys or the repository)."""
    model = ENGINES[engine][0]
    if engine == "claude":
        tools = "Read,Glob,Grep,Write,WebSearch,WebFetch"
        cmd = ["claude", "-p", "--model", model, "--restricted", "--no-session-persistence",
               "--tools", tools, "--allowedTools", tools, "--permission-mode", "acceptEdits"]
    else:
        sandboxed = os.environ.get("EG_HUB_SANDBOX") == "1"
        # inside ops/agent_sandbox.py Codex's own sandbox cannot work (no user namespaces); the outer
        # sandbox is the boundary there. Unsandboxed (local development) Codex keeps its own sandbox.
        cmd = ["codex", "exec", "--model", model, "-c", "model_reasoning_effort=high", "-c", 'web_search="live"',
               "-c", 'approval_policy="never"', "--sandbox", "danger-full-access" if sandboxed else "workspace-write",
               "-C", str(job), "--skip-git-repo-check", "-"]
    if os.environ.get("EG_HUB_SANDBOX") == "1":
        cmd = [sys.executable, str(ROOT / "ops" / "agent_sandbox.py"), str(job), "--"] + cmd
    return cmd


def run_agent(cmd: list[str], prompt: str, job: Path, log: Path, timeout: int = TIMEOUT) -> int:
    """Run an agent in its own process group; on timeout terminate the whole group (the sandbox
    launcher cleans up on SIGTERM), then kill it. Returns the exit code, -1 on timeout."""
    import signal
    with open(log, "w") as fh:
        p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=fh, stderr=subprocess.STDOUT, cwd=job, text=True,
                             start_new_session=True)
        try:
            p.communicate(prompt, timeout=timeout)
            return p.returncode
        except subprocess.TimeoutExpired:
            os.killpg(p.pid, signal.SIGTERM)
            try:
                p.wait(timeout=30)
            except subprocess.TimeoutExpired:
                os.killpg(p.pid, signal.SIGKILL)
                p.wait()
            return -1


def update_stories(stories_meta: dict, issue: dict) -> None:
    """Register new stories (metadata only; items are derived from the daily issues)."""
    for slug, m in issue.get("new_stories", {}).items():
        stories_meta.setdefault(slug, {"title": m["title"], "summary": m.get("summary", ""), "created": issue["date"]})


def stories_for_agent(tree: Path, before: str, keep: int = 8) -> dict:
    out = {}
    for k, v in load_stories(tree).items():
        its = [i for i in v["items"] if i["date"] < before]
        out[k] = {"title": v["title"], "summary": v["summary"], "updated": its[-1]["date"] if its else v["created"],
                  "recent_items": [{x: i[x] for x in ("date", "id", "title", "takeaway")} for i in its[-keep:]]}
    return out


def run(date: str, engine: str, tree: Path, check_urls: bool = True, from_job: Path | None = None) -> dict:
    cands = read_json(ROOT / "data" / "candidates" / f"{date}.json")
    if cands is None:
        raise SystemExit(f"no candidates for {date}; run hub.collect first")
    stories = load_stories(tree)
    if from_job:
        return store(date, engine, tree, cands, stories, from_job, 0, 0, check_urls, from_job=True)
    job = ROOT / ".work" / "jobs" / f"{engine}-{date}-{time.strftime('%Y%m%d-%H%M%S')}"
    (job / "out").mkdir(parents=True)
    (job / "previous").mkdir()
    copy_into(job, cands)
    write_json(job / "candidates.json", cands)
    shutil.copy(ROOT / "config" / "scope.yaml", job / "scope.yaml")
    write_json(job / "stories.json", stories_for_agent(tree, date))
    prev = sorted(p for p in (tree / "daily").glob("*.json") if p.stem < date)[-3:]
    for p in prev:
        d = read_json(p)
        slim = {"date": d["date"], "lede": d["lede"],
                "items": [{"id": i["id"], "title": i["title"], "takeaway": i["takeaway"], "story": i.get("story") or g.get("story")}
                          for g in d["groups"] for i in g["items"]]}
        write_json(job / "previous" / p.name, slim)
    prompt = (ROOT / "prompts" / PROMPT).read_text().replace("{DATE}", date)
    (job / "PROMPT.md").write_text(prompt)
    log = job / "agent.log"
    t0 = time.time()
    code = run_agent(command(engine, job), prompt, job, log)
    return store(date, engine, tree, cands, stories, job, code, round(time.time() - t0), check_urls)


def store(date, engine, tree, cands, stories, job, code, secs, check_urls, from_job: bool = False) -> dict:
    log = job / "agent.log"
    if code != 0 and not from_job:  # the agent did not exit cleanly (timeout = -1): store nothing
        raise SystemExit(f"{engine} {date}: agent exit code {code} (timeout = -1); not storing. Log: {log}")
    raw = read_agent_json(job / "out" / "issue.json")
    if raw is None:
        raise SystemExit(f"{engine} {date}: no out/issue.json (exit {code}); log: {log}")
    issue, warnings = validate(raw, cands, stories, check_urls=check_urls)
    issue["meta"] = {"model": ENGINES[engine][1], "engine": engine, "seconds": secs, "exit": code,
                     "warnings": warnings, "candidates": len(cands["candidates"]),
                     "collector_errors": cands.get("errors", []), "job": str(job.relative_to(ROOT))}
    write_json(tree / "daily" / f"{date}.json", issue)
    meta = {k: v for k, v in read_json(tree / "stories.json", {}).items()}
    meta = {k: {x: v.get(x) for x in ("title", "summary", "created")} for k, v in meta.items()}
    update_stories(meta, issue)
    write_json(tree / "stories.json", meta)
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
    ap.add_argument("--prompt", default="daily.md", help="prompt file in prompts/")
    ap.add_argument("--from-job", help="re-validate the output of an earlier job directory instead of running the agent")
    a = ap.parse_args()
    global PROMPT
    PROMPT = a.prompt
    for d in a.date:
        try:
            run(d, a.engine, ROOT / a.tree, check_urls=not a.no_url_check,
                from_job=Path(a.from_job).resolve() if a.from_job else None)
        except SystemExit as e:
            print(e)


if __name__ == "__main__":
    main()

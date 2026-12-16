"""Entry point for cron on the server: one call does whatever is due, idempotently.

    python3 -m hub.run daily  [--engine claude] [--dry-run]
    python3 -m hub.run weekly [--engine claude] [--dry-run]

Suggested crontab (Europe/Zurich):
    */15 2-7 * * 1-5  cd ~/EnumerativeGeometryHub && python3 -m hub.run daily  >> .work/cron.log 2>&1
    0 7 * * 6         cd ~/EnumerativeGeometryHub && python3 -m hub.run weekly >> .work/cron.log 2>&1

Secrets (optional) in ~/.config/eg-hub/secrets.env: HEALTHCHECK_URL (pinged on success, /fail on failure).
"""

from __future__ import annotations

import argparse
import datetime as dt
import fcntl
import json
import os
import re
import subprocess
import sys
import urllib.request
from pathlib import Path
from zoneinfo import ZoneInfo

from .common import ROOT

TZ = ZoneInfo("Europe/Zurich")
DEADLINE = dt.time(7, 30)  # after this, publish without arXiv (holiday / outage)
SECRETS = Path.home() / ".config" / "eg-hub" / "secrets.env"


def secrets() -> dict:
    out = {}
    if SECRETS.exists():
        for line in SECRETS.read_text().splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip()
    return out


def ping(ok: bool, msg: str = "") -> None:
    url = secrets().get("HEALTHCHECK_URL")
    if not url:
        return
    try:
        urllib.request.urlopen(urllib.request.Request(url + ("" if ok else "/fail"), data=msg[-9000:].encode()), timeout=20)
    except Exception:  # noqa: BLE001
        pass


def sh(*cmd: str) -> str:
    return subprocess.run(cmd, cwd=ROOT, check=True, text=True, capture_output=True).stdout


def arxiv_announced(today: dt.date) -> bool:
    """True once arxiv.org/list/math.AG/new shows today's date (updated at 20:00 US Eastern)."""
    req = urllib.request.Request("https://arxiv.org/list/math.AG/new", headers={"User-Agent": "EnumerativeGeometryHub/0.1"})
    page = urllib.request.urlopen(req, timeout=60).read().decode("utf-8", "replace")
    m = re.search(r"Showing new listings for \w+, (\d+ \w+ \d{4})", page)
    return bool(m) and dt.datetime.strptime(m.group(1), "%d %B %Y").date() == today


def published(path: str) -> bool:
    """An issue counts as done only once it is committed and pushed (in origin/main)."""
    r = subprocess.run(["git", "cat-file", "-e", f"origin/main:{path}"], cwd=ROOT, capture_output=True)
    return r.returncode == 0


def publish(files: list[str], message: str) -> None:
    """Build check, then commit exactly these files and push (retrying the push once after a rebase)."""
    subprocess.run([sys.executable, "-m", "hub.site", "--out", ".work/site-check"], cwd=ROOT, check=True)
    sh("git", "add", "--", *files)
    if subprocess.run(["git", "diff", "--cached", "--quiet"], cwd=ROOT).returncode != 0:
        sh("git", "commit", "-m", message, "--", *files)
    for attempt in range(2):
        try:
            sh("git", "push", "origin", "HEAD:main")
            return
        except subprocess.CalledProcessError:
            if attempt:
                raise
            sh("git", "pull", "--rebase", "origin", "main")


def daily(engine: str, dry: bool) -> None:
    now = dt.datetime.now(TZ)
    today = now.date()
    rel = f"data/daily/{today}.json"
    tree = ".work/dry" if dry else "data"
    if today.weekday() >= 5:
        return
    if not dry:
        sh("git", "fetch", "origin")
        if published(rel):
            return
        sh("git", "pull", "--rebase", "origin", "main")
    issue = ROOT / tree / "daily" / f"{today}.json"
    if not issue.exists():
        try:
            announced = arxiv_announced(today)
        except Exception as e:  # noqa: BLE001  (arXiv unreachable: retry until the deadline, then alert)
            if now.time() < DEADLINE:
                return
            raise RuntimeError(f"arXiv listing unreachable at deadline: {e!r}") from e
        if not announced and now.time() < DEADLINE:
            return  # not yet announced: next cron tick
        cand = ROOT / "data" / "candidates" / f"{today}.json"
        since = last_issue_date() or (today - dt.timedelta(days=1)).isoformat()
        args = [sys.executable, "-m", "hub.collect", "--date", today.isoformat(), "--since", since]
        if not announced:
            args.append("--no-arxiv")
        subprocess.run(args, cwd=ROOT, check=True)
        cands = json.loads(cand.read_text())
        hard = [e for e in cands["errors"] if e.startswith("arXiv:")]
        if hard:  # never turn a failed collection into a thin issue
            cand.unlink()
            raise RuntimeError(f"arXiv collection failed: {hard}")
        if os.environ.get("EG_HUB_DISCOVER", "1") == "1":  # free-ranging web discovery (run-in phase)
            r = subprocess.run([sys.executable, "-m", "hub.discover", "--date", today.isoformat(), "--engine", engine,
                                "--days", str(max(1, (today - dt.date.fromisoformat(since)).days + 1)),
                                "--tree", tree], cwd=ROOT)
            if r.returncode != 0:
                ping(False, f"discovery failed for {today}; continuing without it")
        subprocess.run([sys.executable, "-m", "hub.fulltext", "--date", today.isoformat()], cwd=ROOT, check=True)
        subprocess.run([sys.executable, "-m", "hub.curate", "--date", today.isoformat(), "--engine", engine,
                        "--tree", tree], cwd=ROOT, check=True)
        checker = os.environ.get("EG_HUB_CHECKER", "codex" if engine == "claude" else "claude")
        if checker != "none":  # independent fact-check by the other model family; failure is reported, not fatal
            r = subprocess.run([sys.executable, "-m", "hub.factcheck", "--date", today.isoformat(),
                                "--engine", checker, "--tree", tree], cwd=ROOT)
            if r.returncode != 0:
                ping(False, f"fact-check failed for {today}; publishing unchecked")
    if not issue.exists():
        raise RuntimeError("curation produced no issue")
    d = json.loads(issue.read_text())
    if not d["groups"] and d["meta"]["collector_errors"]:
        issue.unlink()
        print("no arXiv announcement and nothing in scope: no issue today")
        return
    if dry:
        print(f"dry run: issue in {issue}, not published")
        return
    publish([f"data/candidates/{today}.json", rel, "data/stories.json"],
            f"Daily issue {today} ({d['meta']['model']})")
    n = sum(len(g["items"]) for g in d["groups"])
    errs = [w for w in d["meta"]["warnings"] if w.startswith("ERROR")]
    ping(True, f"daily {today}: {n} items; collector errors {d['meta']['collector_errors']}; validator errors {errs}")


def weekly(engine: str, dry: bool) -> None:
    today = dt.datetime.now(TZ).date()
    y, w, _ = today.isocalendar()
    week = f"{y}-W{w:02d}"
    rel = f"data/weekly/{week}.json"
    if dry:
        print("weekly dry run: use python3 -m hub.weekly --tree .work/dry")
        return
    sh("git", "fetch", "origin")
    if published(rel):
        return
    sh("git", "pull", "--rebase", "origin", "main")
    if not (ROOT / rel).exists():
        subprocess.run([sys.executable, "-m", "hub.weekly", "--week", week, "--engine", engine], cwd=ROOT, check=True)
    publish([rel], f"Weekly newsletter {week}")
    ping(True, f"weekly {week}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("job", choices=["daily", "weekly"])
    ap.add_argument("--engine", default=os.environ.get("EG_HUB_ENGINE", "claude"))
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    if os.environ.get("EG_HUB_SANDBOX") != "1":
        raise SystemExit("refusing to run: agents must run sandboxed (set EG_HUB_SANDBOX=1, see ops/SETUP-ada.md)")
    os.environ.setdefault("EG_JOBS_ROOT", str(ROOT / ".work" / "jobs"))
    (ROOT / ".work").mkdir(exist_ok=True)
    with open(ROOT / ".work" / "run.lock", "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return  # a run is in progress
        try:
            (daily if a.job == "daily" else weekly)(a.engine, a.dry_run)
        except Exception as e:  # noqa: BLE001
            ping(False, f"{a.job} failed: {e!r}")
            raise


if __name__ == "__main__":
    main()

"""Write the weekly newsletter from the week's validated daily issues.

    python3 -m hub.weekly --week 2026-W50 --engine claude [--tree data/backtest/claude]
"""

from __future__ import annotations

import argparse
import datetime as dt
import re
import shutil
import subprocess
import time

from .common import ROOT, read_json, write_json, read_agent_json
from .curate import ENGINES, TIMEOUT, command
from .fulltext import copy_into
from .validate import HYPE, url_ok, words


def week_dates(week: str) -> list[str]:
    y, w = week.split("-W")
    monday = dt.date.fromisocalendar(int(y), int(w), 1)
    return [(monday + dt.timedelta(days=i)).isoformat() for i in range(7)]


def run(week: str, engine: str, tree, check_urls: bool = True) -> dict:
    dates = week_dates(week)
    dailies = [p for p in sorted((tree / "daily").glob("*.json")) if p.stem in dates]
    if not dailies:
        raise SystemExit(f"no daily issues in {week}")
    job = ROOT / ".work" / "jobs" / f"weekly-{engine}-{week}-{time.strftime('%Y%m%d-%H%M%S')}"
    (job / "out").mkdir(parents=True)
    (job / "daily").mkdir()
    for p in dailies:
        d = read_json(p)
        d.pop("triage", None)
        d.pop("meta", None)
        write_json(job / "daily" / p.name, d)
    shutil.copy(tree / "stories.json", job / "stories.json")
    ids = {it["id"] for p in dailies for g in read_json(p)["groups"] for it in g["items"]}
    sub = {"candidates": [c for d in dates if (ROOT / "data" / "candidates" / f"{d}.json").exists()
                          for c in read_json(ROOT / "data" / "candidates" / f"{d}.json")["candidates"] if c["id"] in ids]}
    copy_into(job, sub)
    write_json(job / "fulltext" / "INDEX.json", {c["id"]: c.get("fulltext", "") for c in sub["candidates"]})
    shutil.copy(ROOT / "config" / "scope.yaml", job / "scope.yaml")
    first, last = dt.date.fromisoformat(dailies[0].stem), dt.date.fromisoformat(dailies[-1].stem)
    rng = f"{first.day}–{last.day} {last.strftime('%B %Y')}" if first.month == last.month else \
        f"{first.day} {first.strftime('%b')} – {last.day} {last.strftime('%b %Y')}"
    prompt = (ROOT / "prompts" / "weekly.md").read_text().replace("{WEEK}", week).replace("{RANGE}", rng)
    t0 = time.time()
    with open(job / "agent.log", "w") as fh:
        try:
            code = subprocess.run(command(engine, job), input=prompt, text=True, cwd=job, stdout=fh,
                                  stderr=subprocess.STDOUT, timeout=TIMEOUT).returncode
        except subprocess.TimeoutExpired:
            code = -1
    raw = read_agent_json(job / "out" / "weekly.json")
    if raw is None or code != 0:
        raise SystemExit(f"weekly {engine} {week}: no valid output (exit {code}); see {job}/agent.log")
    warnings = []
    for f, lim in (("intro", 70), ("title", 10)):
        if words(raw.get(f, "")) > lim:
            warnings.append(f"{f}: {words(raw.get(f, ''))} words > {lim}")
    allowed = set()
    for p in dailies:
        d = read_json(p)
        for g in d["groups"]:
            for it in g["items"]:
                allowed.add(it["url"])
        for a in d.get("adjacent", []) + d.get("revisions", []):
            allowed.add(a["url"])
    raw["sections"] = [{"heading": str(x.get("heading", ""))[:150], "story": str(x.get("story", ""))[:80],
                        "body": str(x.get("body", ""))[:5000]} for x in (raw.get("sections") or [])[:6] if isinstance(x, dict)]
    raw["intro"], raw["title"] = str(raw.get("intro", ""))[:1500], str(raw.get("title", ""))[:150]
    for s in raw.get("sections", []):
        if words(s.get("body", "")) > 230:
            warnings.append(f"section '{s.get('heading')}': {words(s['body'])} words > 230")
        for m in HYPE.finditer(s.get("body", "")):
            warnings.append(f"section '{s.get('heading')}': hype word '{m.group(0)}'")
        for url in re.findall(r"\]\((https?://[^)\s]+)\)", s.get("body", "")):
            if url not in allowed and check_urls and not url_ok(url):
                warnings.append(f"ERROR broken link removed: {url}")
                s["body"] = s["body"].replace(f"]({url})", "]")
    # deterministic index of the week's items
    index = []
    for p in dailies:
        d = read_json(p)
        for g in d["groups"]:
            for it in g["items"]:
                index.append({k: it.get(k) for k in ("id", "url", "title", "authors", "authorship", "evidence",
                                                     "conditional_on", "kind", "human_understanding")}
                             | {"date": d["date"], "story": it.get("story") or g.get("story")})
    w = {"week": week, "range": rng, "published": dt.date.today().isoformat(), "title": raw.get("title", week),
         "intro": raw.get("intro", ""), "sections": raw.get("sections", []), "index": index,
         "meta": {"model": ENGINES[engine][1], "seconds": round(time.time() - t0), "exit": code,
                  "warnings": warnings, "job": str(job.relative_to(ROOT))}}
    write_json(tree / "weekly" / f"{week}.json", w)
    print(f"weekly {engine} {week}: {len(w['sections'])} sections, {len(warnings)} warnings, {w['meta']['seconds']}s")
    return w


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--week", required=True)
    ap.add_argument("--engine", choices=list(ENGINES), default="claude")
    ap.add_argument("--tree", default="data")
    a = ap.parse_args()
    run(a.week, a.engine, ROOT / a.tree)


if __name__ == "__main__":
    main()

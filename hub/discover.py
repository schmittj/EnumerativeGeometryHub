"""Free-ranging discovery pass: an agent searches the web for material the regular collectors miss.
Its findings are verified deterministically (the URL must resolve, must be new) and appended to the
day's candidates with source "Web discovery"; the curating agent then triages them like any other
candidate. Suggestions for new regular sources are appended to data/discovery/sources.jsonl for review.

    python3 -m hub.discover --date 2026-12-16 [--engine claude] [--days 3]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import time

from .common import ROOT, load_stories, normalize_ws, read_json, write_json, read_agent_json
from .curate import ENGINES, TIMEOUT, command
from .validate import url_ok


def known_urls(cands: dict) -> set[str]:
    urls = {c["url"] for c in cands["candidates"] + cands.get("replacements", [])}
    for p in sorted((ROOT / "data" / "daily").glob("*.json"))[-20:]:
        d = read_json(p)
        for g in d["groups"]:
            urls |= {i["url"] for i in g["items"]}
        urls |= {a["url"] for a in d.get("adjacent", [])}
    return urls


def run(date: str, engine: str, days: int, tree) -> None:
    path = ROOT / "data" / "candidates" / f"{date}.json"
    cands = read_json(path)
    job = ROOT / ".work" / "jobs" / f"discover-{engine}-{date}-{time.strftime('%Y%m%d-%H%M%S')}"
    (job / "out").mkdir(parents=True)
    known = known_urls(cands)
    (job / "known_urls.txt").write_text("\n".join(sorted(known)) + "\n")
    shutil.copy(ROOT / "config" / "scope.yaml", job / "scope.yaml")
    write_json(job / "stories.json", {k: {"title": v["title"], "summary": v["summary"]}
                                      for k, v in load_stories(tree).items()})
    prompt = (ROOT / "prompts" / "discover.md").read_text().replace("{DATE}", date).replace("{DAYS}", str(days))
    t0 = time.time()
    with open(job / "agent.log", "w") as fh:
        try:
            code = subprocess.run(command(engine, job), input=prompt, text=True, cwd=job, stdout=fh,
                                  stderr=subprocess.STDOUT, timeout=TIMEOUT).returncode
        except subprocess.TimeoutExpired:
            code = -1
    out = read_agent_json(job / "out" / "discoveries.json")
    if code != 0 or out is None:
        raise SystemExit(f"discover {engine} {date}: failed (exit {code}); see {job}/agent.log")
    added, rejected = [], []
    for it in [x for x in (out.get("items") or []) if isinstance(x, dict)][:15]:
        url = (it.get("url") or "").strip()
        if not url or url in known or not url_ok(url):
            rejected.append(url)
            continue
        added.append({
            "id": "web:" + hashlib.sha1(url.encode()).hexdigest()[:12], "source": "Web discovery", "url": url,
            "title": normalize_ws(it.get("title", ""))[:300] or url, "authors": [normalize_ws(a) for a in it.get("authors") or []][:10],
            "abstract": normalize_ws(it.get("summary", ""))[:800], "date": it.get("date") or date,
            "comments": f"Found by the discovery agent ({ENGINES[engine][1]}) via: {normalize_ws(it.get('found_via', ''))[:120]}. "
                        f"Kind: {it.get('kind', 'other')}. Summary written by the discovery agent, not by the authors.",
        })
        known.add(url)
    cands["candidates"] += added
    cands["counts"]["candidates"] = len(cands["candidates"])
    cands.setdefault("discovery", {})[engine] = {"added": len(added), "rejected": rejected,
                                                 "seconds": round(time.time() - t0), "job": str(job.relative_to(ROOT))}
    write_json(path, cands)
    log = ROOT / "data" / "discovery" / "sources.jsonl"
    log.parent.mkdir(parents=True, exist_ok=True)
    with open(log, "a") as fh:
        for s in (out.get("source_suggestions") or [])[:10]:
            if isinstance(s, dict):
                rec = {k: normalize_ws(str(s.get(k, "")))[:300] for k in ("source", "why", "how")}
                fh.write(json.dumps({"date": date, "engine": engine, **rec}, ensure_ascii=False) + "\n")
    print(f"discover {engine} {date}: {len(added)} added, {len(rejected)} rejected, "
          f"{len(out.get('source_suggestions', []))} source suggestions, {round(time.time() - t0)}s")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", required=True)
    ap.add_argument("--engine", choices=list(ENGINES), default="claude")
    ap.add_argument("--days", type=int, default=3)
    ap.add_argument("--tree", default="data")
    a = ap.parse_args()
    run(a.date, a.engine, a.days, ROOT / a.tree)


if __name__ == "__main__":
    main()

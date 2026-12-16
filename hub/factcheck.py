"""Second pass: an independent agent (by default the other model family) checks every core item of a
validated issue against the papers and fixes factual errors in place.

    python3 -m hub.factcheck --date 2026-12-10 --engine codex [--tree data/backtest/claude]
"""

from __future__ import annotations

import argparse
import subprocess
import time
from pathlib import Path

from .common import ROOT, normalize_ws, read_json, write_json, read_agent_json
from .curate import ENGINES, TIMEOUT, command, run_agent
from .fulltext import copy_into
from .validate import HYPE, LIMITS, provenance, words

FIELDS = ("takeaway", "result", "method", "context")


def apply(issue: dict, checks: dict, cands: dict | None = None) -> list[str]:
    """Apply fixes field by field (limits and hype filter enforced); return a log of changes."""
    by_id = {c.get("id"): c for c in checks.get("checks", [])}
    log = []
    for gf in checks.get("groups", []):
        i = gf.get("index")
        if isinstance(i, int) and 0 <= i < len(issue["groups"]):
            g = issue["groups"][i]
            for f in ("title", "connection"):
                if f in gf:
                    new = normalize_ws(str(gf[f] or ""))[: LIMITS[f] * 40]
                    if new and (words(new) > LIMITS[f] + 5 or HYPE.search(new)):
                        log.append(f"group {i}.{f}: fix rejected")
                        continue
                    log.append(f"group {i}.{f}: '{g.get(f, '')[:120]}' -> '{new[:120]}'")
                    if new:
                        g[f] = new
                    else:
                        g.pop(f, None)
    for g in issue["groups"]:
        for it in g["items"]:
            c = by_id.get(it["id"])
            if not c:
                it["fact_check"] = "missing"
                log.append(f"{it['id']}: not checked")
                continue
            st_ = c.get("status", "ok")
            it["fact_check"] = st_ if st_ in ("ok", "fixed", "could-not-check") else "unknown"
            if not isinstance(c.get("fixes"), dict):
                c["fixes"] = {}
            for f, new in (c.get("fixes") or {}).items():
                if f in FIELDS:
                    new = normalize_ws(str(new))[: LIMITS[f] * 40]
                    if not new or words(new) > LIMITS[f] + 5 or HYPE.search(new):
                        log.append(f"{it['id']}.{f}: fix rejected (empty, too long or hype)")
                        continue
                    log.append(f"{it['id']}.{f}: '{it.get(f, '')[:120]}' -> '{new[:120]}'")
                    it[f] = new
                elif f == "conditional_on" and isinstance(new, list):
                    new = [normalize_ws(str(x))[:300] for x in new[:6] if x]
                    log.append(f"{it['id']}.conditional_on: {it.get('conditional_on')} -> {new}")
                    it["conditional_on"] = new
                elif f == "kind" and new in ("theorem", "computation", "conjecture", "survey", "exposition",
                                             "formalization", "software"):
                    it["kind"] = new
            quote = normalize_ws(str(c.get("ai_statement") or ""))[:400]
            role = {"generated": "ai-generated", "assisted": "ai-assisted", "edited": "ai-edited"}.get(str(c.get("ai_role")))
            if quote and role and cands is not None and it.get("authorship") in ("undisclosed", "ai-edited"):
                cand = next((x for x in cands["candidates"] if x["id"] == it["id"]), None)
                if cand is not None:
                    a, ev, ok, _ = provenance({"authorship": role, "evidence": quote}, cand, True)
                    if ok and a != "undisclosed" and a != it.get("authorship"):
                        log.append(f"{it['id']}.authorship: {it.get('authorship')} -> {a} (quote verified)")
                        it["authorship"], it["evidence"] = a, ev
            for p in (c.get("problems") if isinstance(c.get("problems"), list) else [])[:10]:
                log.append(f"{it['id']}: problem: {normalize_ws(p)[:300]}")
    return log


def run(date: str, engine: str, tree: Path) -> None:
    path = tree / "daily" / f"{date}.json"
    issue = read_json(path)
    cands = read_json(ROOT / "data" / "candidates" / f"{date}.json")
    job = ROOT / ".work" / "jobs" / f"check-{engine}-{date}-{time.strftime('%Y%m%d-%H%M%S')}"
    (job / "out").mkdir(parents=True)
    slim = {"date": date, "groups": [{"index": gi, "title": g["title"], "connection": g.get("connection", ""), "items": [
        {k: it.get(k) for k in ("id", "title", "url", "takeaway", "result", "method", "context", "conditional_on", "kind")}
        for it in g["items"]]} for gi, g in enumerate(issue["groups"])]}
    write_json(job / "issue.json", slim)
    core = {i["id"] for g in slim["groups"] for i in g["items"]}
    sub = {"candidates": [c for c in cands["candidates"] if c["id"] in core]}
    copy_into(job, sub)
    write_json(job / "candidates.json", sub["candidates"])
    prompt = (ROOT / "prompts" / "factcheck.md").read_text().replace("{DATE}", date)
    t0 = time.time()
    code = run_agent(command(engine, job), prompt, job, job / "agent.log")
    checks = read_agent_json(job / "out" / "checks.json")
    if code != 0 or checks is None:
        raise SystemExit(f"factcheck {engine} {date}: failed (exit {code}); see {job}/agent.log")
    log = apply(issue, checks, cands)
    issue["meta"]["factcheck"] = {"model": ENGINES[engine][1], "seconds": round(time.time() - t0),
                                  "job": str(job.relative_to(ROOT)), "log": log}
    write_json(path, issue)
    fixed = sum(1 for c in checks.get("checks", []) if c.get("status") == "fixed")
    print(f"factcheck {engine} {date}: {len(checks.get('checks', []))} checked, {fixed} fixed, "
          f"{round(time.time() - t0)}s")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", required=True, nargs="+")
    ap.add_argument("--engine", choices=list(ENGINES), default="codex")
    ap.add_argument("--tree", default="data")
    a = ap.parse_args()
    for d in a.date:
        run(d, a.engine, ROOT / a.tree)


if __name__ == "__main__":
    main()

"""Compare backtest runs of two engines: per-day statistics and disagreements on core items.

    python3 tools/compare.py data/backtest/claude data/backtest/codex > compare.md
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load(tree: Path) -> dict:
    return {p.stem: json.loads(p.read_text()) for p in sorted((tree / "daily").glob("*.json"))}


def core(iss):
    return {i["id"]: i for g in iss["groups"] for i in g["items"]}


def main():
    a, b = Path(sys.argv[1]), Path(sys.argv[2])
    A, B = load(a), load(b)
    na, nb = a.name, b.name
    print(f"# Backtest comparison: {na} vs {nb}\n")
    print(f"| date | cand. | core {na} | core {nb} | both | groups {na}/{nb} | adj {na}/{nb} | AI-labelled {na}/{nb} | warnings {na}/{nb} | errors {na}/{nb} | min {na}/{nb} |")
    print("|---|---|---|---|---|---|---|---|---|---|---|")
    tot = dict(a=0, b=0, both=0)
    disagreements = []
    for d in sorted(set(A) | set(B)):
        x, y = A.get(d), B.get(d)
        if not x or not y:
            print(f"| {d} | missing {'A' if not x else 'B'} |")
            continue
        cx, cy = core(x), core(y)
        both = set(cx) & set(cy)
        tot["a"] += len(cx); tot["b"] += len(cy); tot["both"] += len(both)
        ai = lambda c: sum(1 for i in c.values() if i["authorship"] != "undisclosed")  # noqa: E731
        err = lambda i: sum(1 for w in i["meta"]["warnings"] if w.startswith("ERROR"))  # noqa: E731
        print(f"| {d} | {x['meta']['candidates']} | {len(cx)} | {len(cy)} | {len(both)} | {len(x['groups'])}/{len(y['groups'])} "
              f"| {len(x['adjacent'])}/{len(y['adjacent'])} | {ai(cx)}/{ai(cy)} | {len(x['meta']['warnings'])}/{len(y['meta']['warnings'])} "
              f"| {err(x)}/{err(y)} | {x['meta']['seconds'] // 60}/{y['meta']['seconds'] // 60} |")
        tx = {t["id"]: t for t in x.get("triage", [])}
        ty = {t["id"]: t for t in y.get("triage", [])}
        for cid in sorted(set(cx) ^ set(cy)):
            it = cx.get(cid) or cy.get(cid)
            other = ty.get(cid) if cid in cx else tx.get(cid)
            disagreements.append((d, cid, it["title"], na if cid in cx else nb,
                                  f"{other.get('tier')}: {other.get('why')}" if other else "not triaged"))
        for cid in sorted(both):
            if cx[cid]["authorship"] != cy[cid]["authorship"]:
                disagreements.append((d, cid, cx[cid]["title"], "authorship",
                                      f"{na}={cx[cid]['authorship']} {nb}={cy[cid]['authorship']}"))
    print(f"\nTotal core: {na} {tot['a']}, {nb} {tot['b']}, both {tot['both']}\n")
    print("## Disagreements\n")
    print("| date | id | title | core only in | other engine's triage |")
    print("|---|---|---|---|---|")
    for d, cid, title, who, why in disagreements:
        print(f"| {d} | {cid} | {title[:70]} | {who} | {why} |")
    print("\n## Validator warnings\n")
    for name, T in ((na, A), (nb, B)):
        for d, iss in T.items():
            for w in iss["meta"]["warnings"]:
                print(f"- {name} {d}: {w}")


if __name__ == "__main__":
    main()

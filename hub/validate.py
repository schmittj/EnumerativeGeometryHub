"""Deterministic checks on an agent-written issue. The agent proposes, this module disposes.

- every item id must be a collected candidate; metadata (title, authors, url, date, source) is
  copied from the candidate, never from the agent;
- word limits; banned hype words;
- provenance evidence must be a verbatim substring of the collected metadata (else flagged);
- every URL the agent adds must resolve (HTTP status < 400);
- every candidate must appear in the triage list.

Returns the cleaned issue plus a list of warnings (kept in the run log, used for model comparison).
"""

from __future__ import annotations

import json
import re
import urllib.request

from .common import normalize_ws

LIMITS = {"lede": 45, "takeaway": 30, "result": 80, "method": 60, "context": 60, "connection": 40,
          "title": 8, "line": 25, "note": 20}
HYPE = re.compile(r"(?i)\b(breakthrough|groundbreaking|remarkable|novel|landmark|first[- ]ever|revolutionar\w*|"
                  r"important|significant(ly)?|exciting|impressive|elegant)\b")
AUTHORSHIP = {"undisclosed", "ai-assisted", "ai-generated"}
KINDS = {"theorem", "computation", "conjecture", "survey", "exposition", "formalization", "software"}
RELATIONS = {"parallel", "extends", "answers", "uses", "revises", "overlaps", "counterexample"}
_url_cache: dict[str, bool] = {}
_text_cache: dict[str, str] = {}


def fulltext(c: dict) -> str:
    """Normalized text of the arXiv HTML version (for checking quotes from acknowledgements etc.)."""
    if c.get("source") != "arXiv":
        return ""
    url = f"https://arxiv.org/html/{c['arxiv_id']}"
    if url not in _text_cache:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "EnumerativeGeometryHub/0.1 (quote check)"})
            with urllib.request.urlopen(req, timeout=60) as r:
                raw = r.read().decode("utf-8", "replace")
            _text_cache[url] = _norm(re.sub(r"<[^>]+>", " ", raw))
        except Exception:  # noqa: BLE001
            _text_cache[url] = ""
    return _text_cache[url]


def words(s: str) -> int:
    return len(re.sub(r"\$[^$]*\$", "X", s or "").split())


def url_ok(url: str) -> bool:
    if url in _url_cache:
        return _url_cache[url]
    ok = False
    for method in ("HEAD", "GET"):
        try:
            req = urllib.request.Request(url, method=method, headers={"User-Agent": "Mozilla/5.0 (link check)"})
            with urllib.request.urlopen(req, timeout=20) as r:
                ok = r.status < 400
            break
        except Exception:  # noqa: BLE001
            continue
    _url_cache[url] = ok
    return ok


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


def validate(issue: dict, cands: dict, stories: dict, check_urls: bool = True) -> tuple[dict, list[str]]:
    by_id = {c["id"]: c for c in cands["candidates"] + cands.get("replacements", [])}
    w: list[str] = []

    def limit(field: str, text: str, where: str) -> str:
        text = normalize_ws(text)
        n = words(text)
        if n > LIMITS[field]:
            w.append(f"{where}.{field}: {n} words > {LIMITS[field]}")
        for m in HYPE.finditer(text):
            w.append(f"{where}.{field}: hype word '{m.group(0)}'")
        return text

    out = {"date": issue.get("date"), "lede": limit("lede", issue.get("lede", ""), "lede"), "groups": [],
           "adjacent": [], "revisions": []}
    used = set()
    for gi, g in enumerate(issue.get("groups", [])):
        slug = re.sub(r"[^a-z0-9-]+", "-", (g.get("story") or "misc").lower()).strip("-")
        ng = {"story": slug, "title": limit("title", g.get("title", ""), f"g{gi}"), "items": []}
        if g.get("connection"):
            ng["connection"] = limit("connection", g["connection"], f"g{gi}")
        if slug not in stories:
            ns = g.get("new_story") or {}
            if not ns.get("title"):
                w.append(f"g{gi}: new story '{slug}' without title")
            ng["new_story"] = {"title": normalize_ws(ns.get("title", g.get("title", slug))),
                               "summary": normalize_ws(ns.get("summary", ""))}
        for it in g.get("items", []):
            cid = it.get("id")
            if cid not in by_id:
                w.append(f"ERROR unknown id {cid!r} dropped")
                continue
            if cid in used:
                w.append(f"duplicate id {cid} dropped")
                continue
            used.add(cid)
            c = by_id[cid]
            ni = {k: c.get(k) for k in ("id", "source", "url", "title", "authors", "date", "categories",
                                          "comments", "journal_ref")}
            ni["takeaway"] = limit("takeaway", it.get("takeaway", ""), cid)
            for f in ("result", "method", "context"):
                if it.get(f):
                    ni[f] = limit(f, it[f], cid)
            kind = it.get("kind", "theorem")
            ni["kind"] = kind if kind in KINDS else "theorem"
            a = it.get("authorship", "undisclosed")
            if a not in AUTHORSHIP:
                w.append(f"{cid}: bad authorship {a!r}")
                a = "undisclosed"
            ni["authorship"] = a
            ev = normalize_ws(it.get("evidence", ""))
            if a != "undisclosed":
                hay = _norm(json.dumps(c, ensure_ascii=False))
                if c["source"].startswith("openai/math"):
                    ev = ev or "Published in the openai/math repository of AI-written manuscripts."
                    ni["evidence_checked"] = True
                elif ev and _norm(ev.split(":")[-1]) in hay:
                    ni["evidence_checked"] = True
                elif ev and check_urls and _norm(ev) in fulltext(c):
                    ni["evidence_checked"] = True
                else:
                    ni["evidence_checked"] = False
                    w.append(f"{cid}: authorship evidence not found in metadata: {ev[:80]!r}")
                ni["evidence"] = ev
            if it.get("human_understanding"):
                ni["human_understanding"] = normalize_ws(it["human_understanding"])
            if c.get("hexagon"):
                ni["hexagon"] = c["hexagon"]
            ni["conditional_on"] = [normalize_ws(x) for x in it.get("conditional_on") or [] if x]
            ni["source_basis"] = it.get("source_basis", "abstract")
            rels = []
            for r in it.get("relations") or []:
                t, tgt = r.get("type"), r.get("target", "")
                if t not in RELATIONS:
                    w.append(f"{cid}: bad relation type {t!r}")
                    continue
                if tgt.startswith("http"):
                    if check_urls and not url_ok(tgt):
                        w.append(f"ERROR {cid}: relation URL does not resolve, dropped: {tgt}")
                        continue
                elif tgt not in by_id and not any(tgt in [x["id"] for x in s.get("items", [])] for s in stories.values()):
                    if re.match(r"arxiv:\d{4}\.\d{4,5}$", tgt) and (not check_urls or url_ok("https://arxiv.org/abs/" + tgt[6:])):
                        pass
                    else:
                        w.append(f"ERROR {cid}: relation target unknown, dropped: {tgt}")
                        continue
                rels.append({"type": t, "target": tgt, "note": limit("note", r.get("note", ""), cid)})
            if rels:
                ni["relations"] = rels
            links = []
            for l in it.get("extra_links") or []:
                if check_urls and not url_ok(l.get("url", "")):
                    w.append(f"ERROR {cid}: link does not resolve, dropped: {l.get('url')}")
                    continue
                links.append({"label": normalize_ws(l.get("label", "link"))[:40], "url": l["url"]})
            if links:
                ni["extra_links"] = links
            ng["items"].append(ni)
        if ng["items"]:
            out["groups"].append(ng)
    for key in ("adjacent", "revisions"):
        for a in issue.get(key) or []:
            cid = a.get("id")
            if cid not in by_id or cid in used:
                w.append(f"{key}: unknown or duplicate id {cid!r} dropped")
                continue
            used.add(cid)
            c = by_id[cid]
            out[key].append({k: c.get(k) for k in ("id", "source", "url", "title", "authors")}
                            | {"line": limit("line", a.get("line", ""), cid)})
    triaged = {t.get("id") for t in issue.get("triage") or []}
    missing = [i for i in by_id if i not in triaged and i not in used]
    if missing:
        w.append(f"triage: {len(missing)} of {len(by_id)} candidates not triaged")
    out["triage"] = issue.get("triage") or []
    return out, w

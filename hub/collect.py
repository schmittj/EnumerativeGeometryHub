"""Deterministic collectors: fetch candidate items from arXiv, Hexagon and GitHub.

No language model is involved here. Every candidate gets a stable id ("arxiv:2612.23228",
"hexagon:2612.02705", "github:openai/math/<folder>") and only fields copied from the source.
The curating agent later decides relevance; the validator copies metadata back from these
records, so the agent can never alter a title, an author list or a URL.

    python3 -m hub.collect --date 2026-12-16            # one arXiv announcement day (catchup pages)
    python3 -m hub.collect --date 2026-12-16 --since 2026-12-15   # non-arXiv window
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
import html

from .common import ROOT, load_scope, normalize_ws, write_json

UA = "EnumerativeGeometryHub/0.1 (research news digest; https://github.com/schmittj/EnumerativeGeometryHub)"
CACHE = ROOT / ".cache"


def fetch(url: str, *, cache: bool = True, sleep: float = 0.0, timeout: int = 60, tries: int = 4,
          headers: dict | None = None) -> bytes:
    """GET with a file cache under .cache/ (keyed by URL) and polite retries."""
    path = CACHE / "http" / re.sub(r"[^A-Za-z0-9._-]+", "_", url)[:200]
    if cache and path.exists():
        return path.read_bytes()
    err = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, **(headers or {})})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                data = r.read()
            if cache:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
            if sleep:
                time.sleep(sleep)
            return data
        except Exception as e:  # noqa: BLE001
            err = e
            time.sleep(5 * (i + 1))
    raise RuntimeError(f"fetch failed: {url}: {err}")


# ---------------------------------------------------------------- arXiv

def _strip_tags(s: str) -> str:
    return normalize_ws(html.unescape(re.sub(r"<[^>]+>", " ", s)))


def arxiv_catchup(day: str, archive: str) -> list[dict]:
    """One announcement day of an archive (math, hep-th, math-ph) from arxiv.org/catchup (robots: allowed,
    crawl-delay 15 s). Sections: new, cross, replace."""
    page = fetch(f"https://arxiv.org/catchup/{archive}/{day}?abs=True", sleep=15).decode("utf-8", "replace")
    out = []
    parts = re.split(r"<h3>(New submissions|Cross submissions|Replacement submissions)[^<]*</h3>", page)
    kinds = {"New submissions": "new", "Cross submissions": "cross", "Replacement submissions": "replace"}
    for head, body in zip(parts[1::2], parts[2::2]):
        for dt_, dd in re.findall(r"<dt>(.*?)</dt>\s*<dd>(.*?)</dd>", body, re.S):
            m = re.search(r'id="(\d{4}\.\d{4,5})"', dt_)
            if not m:
                continue
            aid = m.group(1)
            get = lambda cls: (re.search(rf"<div class='{cls}[^']*'>(.*?)</div>", dd, re.S) or [None, ""])[1]  # noqa: E731
            title = re.sub(r"^\s*Title:\s*", "", _strip_tags(get("list-title")))
            authors = [_strip_tags(a) for a in re.findall(r"<a [^>]*>(.*?)</a>", get("list-authors"))]
            comments = re.sub(r"^\s*Comments:\s*", "", _strip_tags(get("list-comments")))
            jref = re.sub(r"^\s*Journal-ref:\s*", "", _strip_tags(get("list-journal-ref")))
            subjects = _strip_tags(get("list-subjects"))
            cats = re.findall(r"\(([a-z\-]+(?:\.[A-Z]{2})?)\)", subjects)
            ab = re.search(r"<p class='mathjax'>(.*?)</p>", dd, re.S)
            out.append({
                "id": f"arxiv:{aid}", "source": "arXiv", "arxiv_id": aid, "url": f"https://arxiv.org/abs/{aid}",
                "title": title, "authors": authors, "abstract": _strip_tags(ab.group(1)) if ab else "",
                "categories": cats, "comments": comments, "journal_ref": jref,
                "announce_type": kinds[head],
            })
    return out


def arxiv_rss(cats: list[str]) -> tuple[str | None, list[dict]]:
    """Today's announcement from rss.arxiv.org (new, cross, replace). Returns (announce date, items)."""
    url = "https://rss.arxiv.org/rss/" + "+".join(cats)
    root = ET.fromstring(fetch(url, cache=False))
    ns = {"arxiv": "http://arxiv.org/schemas/atom", "dc": "http://purl.org/dc/elements/1.1/"}
    pub = root.findtext("channel/pubDate")
    day = dt.datetime.strptime(pub[:16], "%a, %d %b %Y").date().isoformat() if pub else None
    items = []
    for it in root.iter("item"):
        desc = it.findtext("description") or ""
        m = re.match(r"arXiv:(\S+?)(v\d+)? Announce Type: (\S+)\s*Abstract:\s*(.*)", desc, re.S)
        if not m:
            continue
        aid, _, kind, abstract = m.groups()
        items.append({
            "id": f"arxiv:{aid}", "source": "arXiv", "arxiv_id": aid, "url": f"https://arxiv.org/abs/{aid}",
            "title": normalize_ws(it.findtext("title") or ""),
            "authors": [normalize_ws(a) for a in (it.findtext("dc:creator", namespaces=ns) or "").split(",") if a.strip()],
            "abstract": normalize_ws(abstract),
            "categories": [c.text for c in it.findall("category")],
            "announce_type": kind,
        })
    return day, items


def announce_type(r: dict, day: str) -> str:
    """new / cross / replace, as in the listing (RSS also has 'replace-cross', 'cross')."""
    return (r.get("announce_type") or "new").replace("-cross", "").replace("-new", "")


# ---------------------------------------------------------------- prefilter

def _fold(s: str) -> str:
    import unicodedata
    return "".join(ch for ch in unicodedata.normalize("NFKD", s) if not unicodedata.combining(ch)).lower().replace("ø", "o").replace("ł", "l")


def _author_match(name: str, watch: list[str]) -> bool:
    """Same surname (last word) and compatible first name: equal, or one is an initial of the other."""
    a = _fold(name).replace(".", " ").replace("-", " ").split()
    for w in watch:
        b = w.replace("-", " ").split()
        if len(a) < 2 or a[-1] != b[-1]:
            continue
        fa, fb = a[0], b[0]
        if fa == fb or (len(fa) == 1 and fb.startswith(fa)) or (len(fb) == 1 and fa.startswith(fb)):
            return True
    return False


def prefilter(items: list[dict], scope: dict) -> list[dict]:
    """Attach keyword hits and watched authors; keep items in 'full' categories or with a hit."""
    kws = [re.compile(k, re.I) for k in scope["keywords"]]
    watch = [_fold(w) for w in scope["watch_authors"]]
    full = set(scope["arxiv"]["full"])
    keep = []
    for r in items:
        text = f"{r['title']} {r.get('abstract', '')}"
        text = text + " " + re.sub(r"[$\\{}]", "", text).replace("--", "-")  # also a TeX-free variant
        r["keyword_hits"] = sorted({k.pattern for k in kws if k.search(text)})[:6]
        r["watched_authors"] = [a for a in r.get("authors", []) if _author_match(a, watch)]
        primary = r.get("categories", [""])[0] if r.get("categories") else ""
        if r["source"] != "arXiv" or primary in full or set(r.get("categories", [])) & full \
                or r["keyword_hits"] or r["watched_authors"]:
            keep.append(r)
    return keep


AI_RE = re.compile(r"(?i)\b(AI|LLM|language model|GPT|ChatGPT|Claude|Gemini|Astra|Codex|OpenAI|Anthropic|"
                   r"DeepMind|AlphaProof|Aristotle|machine.generated|autoformali[sz])\w*")


def ai_mentions(r: dict) -> list[str]:
    """Short snippets around explicit AI mentions in comments/abstract (evidence for provenance labels)."""
    out = []
    for field in ("comments", "abstract"):
        t = r.get(field) or ""
        for m in AI_RE.finditer(t):
            a, b = max(0, m.start() - 80), min(len(t), m.end() + 80)
            out.append(f"{field}: …{t[a:b]}…")
            if len(out) >= 3:
                return out
    return out


# ---------------------------------------------------------------- Hexagon

def hexagon(since: str, until: str, scope: dict) -> list[dict]:
    """Hexagon works published in [since, until) (ISO dates), newest first via the public API."""
    subjects = set(scope["hexagon"]["subjects"])
    kws = [re.compile(k, re.I) for k in scope["keywords"]]
    out, cursor, done = [], None, False
    for _ in range(60):
        url = "https://hexagonmath.org/api/v1/works?limit=100" + (f"&cursor={cursor}" if cursor else "")
        d = json.loads(fetch(url, cache=False))
        stop = False
        for w in d["works"]:
            pub = (w.get("publishedAt") or w.get("createdAt") or "")[:10]
            if pub < since:
                stop = True
                continue
            if pub >= until:
                continue
            text = f"{w.get('title', '')} {w.get('abstract', '')} {' '.join(w.get('tags') or [])}"
            subj = {w.get("subject")} | set(w.get("crossListSubjects") or [])
            if not (subj & subjects or any(k.search(text) for k in kws)):  # subjects = fully covered ones
                continue
            ident = w["identifier"]
            v = w.get("versionNumber", 1)
            out.append({
                "id": f"hexagon:{ident}", "source": "Hexagon",
                "url": f"https://hexagonmath.org/abs/{ident}v{v}",
                "pdf": (w.get("links") or {}).get("pdf") or f"https://hexagonmath.org/pdf/{ident}v{v}",
                "title": normalize_ws(w.get("title", "")),
                "authors": [a["name"] for a in w.get("authors", [])],
                "abstract": normalize_ws(w.get("abstract", "")),
                "categories": [w.get("subject")] + list(w.get("crossListSubjects") or []),
                "comments": normalize_ws(w.get("comments") or ""),
                "date": pub, "version": v,
                "hexagon": {k: w.get(k) for k in ("authorshipMode", "humanUnderstanding", "sponsorName",
                                                   "pageCount", "arxivId", "doi", "mscCodes", "tags", "status",
                                                   "withdrawnAt", "withdrawalNote", "formalizations", "provenance")}
                           | {"tools": [f"{t.get('provider')} {t.get('name')} {t.get('version') or ''}".strip()
                                        for t in w.get("tools") or []]},
            })
        if stop or not d["page"].get("has_more"):
            done = True
            break
        cursor = d["page"].get("next_cursor")
    if not done:
        raise RuntimeError(f"Hexagon paging truncated before reaching {since}")
    return out


# ---------------------------------------------------------------- GitHub

def _gh(path: str) -> object:
    return json.loads(fetch("https://api.github.com/" + path, cache=False))


def _contents_entries(sha: str) -> dict[str, dict]:
    """Parse openai/math CONTENTS.md at a commit: folder -> {title, abstract, family, family_text}."""
    text = fetch(f"https://raw.githubusercontent.com/openai/math/{sha}/CONTENTS.md").decode("utf-8", "replace")
    out, fam, fam_text = {}, "", ""
    cells = re.findall(r"<td>\s*(.*?)\s*</td>", text, re.S)
    i = 0
    while i < len(cells):
        cell = re.sub(r"^<a name=[^>]*></a>", "", cells[i].strip())
        m = re.match(r"\*\*(\d+)\. (.+?)\*\*\s*(.*)", cell, re.S)
        if m:
            fam, fam_text = f"{m.group(1)}. {m.group(2).rstrip('.')}", normalize_ws(m.group(3))
        else:
            m = re.match(r"(?:&emsp;)?\[(.+?)\]\(preprints/([^/]+)/([^)]*)\)\s*(.*)", cell, re.S)
            if m:
                out[m.group(2)] = {"title": normalize_ws(m.group(1)), "abstract": normalize_ws(m.group(4)),
                                   "file": m.group(3),
                                   "family": fam, "family_text": fam_text}
        i += 1
    return out


def github_openai_math(since: str, until: str) -> list[dict]:
    """Manuscripts added to openai/math in [since, until): diff of CONTENTS.md between the last commit
    before `since` and the last commit before `until`. Only metadata; relevance is decided later."""
    head = _gh(f"repos/openai/math/commits?until={until}T00:00:00Z&per_page=1")
    base = _gh(f"repos/openai/math/commits?until={since}T00:00:00Z&per_page=1")
    if not head or not base or head[0]["sha"] == base[0]["sha"]:
        return []
    date = head[0]["commit"]["committer"]["date"][:10]
    new, old = _contents_entries(head[0]["sha"]), _contents_entries(base[0]["sha"])
    out = []
    for folder, e in new.items():
        if folder in old:
            continue
        out.append({
            "id": f"github:openai/math/{folder}", "source": "openai/math (GitHub)",
            "url": f"https://github.com/openai/math/tree/main/preprints/{folder}",
            "pdf": f"https://raw.githubusercontent.com/openai/math/main/preprints/{folder}/{e['file']}" if e.get("file", "").endswith(".pdf") else "",
            "title": e["title"], "authors": ["OpenAI (internal model)"],
            "abstract": e["abstract"][:2000], "date": date,
            "comments": f"Result family {e['family']}: {e['family_text'][:600]}",
        })
    return out


def github_oai_revised(since: str, until: str) -> list[dict]:
    """Community activity on mathcommunity/oai-math-revised (merged PRs) in the window."""
    out = []
    prs = _gh("repos/mathcommunity/oai-math-revised/pulls?state=closed&sort=updated&direction=desc&per_page=50")
    for p in prs:
        m = (p.get("merged_at") or "")[:10]
        if not m or not (since <= m < until):
            continue
        out.append({
            "id": f"github:mathcommunity/oai-math-revised/pull/{p['number']}", "source": "oai-math-revised (GitHub)",
            "url": p["html_url"], "title": normalize_ws(p["title"]),
            "authors": [p["user"]["login"]], "abstract": normalize_ws(p.get("body") or "")[:1500], "date": m,
        })
    return out


# ---------------------------------------------------------------- Zenodo and GitHub search

def zenodo(since: str, until: str, scope: dict) -> list[dict]:
    """Zenodo records created in [since, until) matching the configured queries and a scope keyword."""
    kws = [re.compile(k, re.I) for k in scope["keywords"]]
    out, seen = [], set()
    for q in scope.get("zenodo", {}).get("queries", []):
        query = f"({q}) AND created:[{since} TO {until}]"
        url = "https://zenodo.org/api/records?" + urllib.parse.urlencode({"q": query, "sort": "mostrecent", "size": 25})
        d = json.loads(fetch(url, cache=False, sleep=1, headers={"Accept": "application/json"}))
        for h in d["hits"]["hits"]:
            m = h["metadata"]
            rid = str(h.get("conceptrecid") or h["id"])
            if rid in seen or (m.get("resource_type") or {}).get("type") not in ("publication", "software", "dataset", None):
                continue
            text = f"{m.get('title', '')} {re.sub(r'<[^>]+>', ' ', m.get('description') or '')}"
            if not any(k.search(text) for k in kws):
                continue
            seen.add(rid)
            pdfs = [f["links"]["self"] for f in h.get("files") or [] if str(f.get("key", "")).lower().endswith(".pdf")]
            out.append({"id": f"zenodo:{rid}", "source": "Zenodo", "url": f"https://zenodo.org/records/{h['id']}",
                        "pdf": pdfs[0] if pdfs else "",
                        "title": normalize_ws(m.get("title", "")), "authors": [c.get("name", "") for c in m.get("creators", [])][:12],
                        "abstract": normalize_ws(html.unescape(re.sub(r"<[^>]+>", " ", m.get("description") or "")))[:2500],
                        "date": (h.get("created") or "")[:10], "doi": h.get("doi"),
                        "comments": normalize_ws(f"Zenodo {(m.get('resource_type') or {}).get('title', '')}; "
                                                 f"{re.sub(r'<[^>]+>', ' ', m.get('notes') or '')}")[:600]})
    return out


def github_search(since: str, until: str, scope: dict) -> list[dict]:
    """New public GitHub repositories (created in the window) matching the configured search terms."""
    import os
    hdr = {"Accept": "application/vnd.github+json"}
    if os.environ.get("GITHUB_TOKEN"):
        hdr["Authorization"] = f"Bearer {os.environ['GITHUB_TOKEN']}"
    out, seen = [], set()
    for term in scope.get("github", {}).get("search", []):
        q = f"{term} created:{since}..{until}"
        url = "https://api.github.com/search/repositories?" + urllib.parse.urlencode({"q": q, "sort": "updated", "per_page": 30})
        d = json.loads(fetch(url, cache=False, sleep=7, headers=hdr))
        for r in d.get("items", []):
            if r["full_name"] in seen or r.get("fork"):
                continue
            seen.add(r["full_name"])
            out.append({"id": f"github:{r['full_name']}", "source": "GitHub", "url": r["html_url"],
                        "title": r["full_name"] + (f": {r['description']}" if r.get("description") else ""),
                        "authors": [r["owner"]["login"]], "abstract": normalize_ws(r.get("description") or "")[:1000],
                        "date": r["created_at"][:10],
                        "comments": f"Repository created {r['created_at'][:10]}, last push {r['pushed_at'][:10]}; topics: {', '.join(r.get('topics') or [])}"})
    return out


# ---------------------------------------------------------------- main

def collect(day: str, since: str | None, use_rss: bool, no_arxiv: bool = False) -> dict:
    scope = load_scope()
    cats = scope["arxiv"]["full"] + scope["arxiv"]["filtered"]
    errors, items = [], []
    try:
        if no_arxiv:
            raw = []
            errors.append("arXiv skipped: no announcement for this date (holiday or delay)")
        elif use_rss:
            rss_day, raw = arxiv_rss(cats)
            if rss_day != day:
                errors.append(f"arXiv RSS shows {rss_day}, not {day} (no announcement today?)")
                raw = []
        else:
            raw, seen = [], set()
            for archive in ("math", "math-ph", "hep-th"):
                for r in arxiv_catchup(day, archive):
                    if r["id"] not in seen:
                        seen.add(r["id"])
                        raw.append(r)
            raw = [r for r in raw if set(r["categories"]) & set(cats)]
        for r in raw:
            r["announce_type"] = announce_type(r, day)
            r["date"] = day
        items += [r for r in raw if r["announce_type"] in ("new", "cross")]
        repl = [r for r in raw if r["announce_type"] == "replace"]
    except Exception as e:  # noqa: BLE001
        errors.append(f"arXiv: {e}")
        repl = []
    since = since or (dt.date.fromisoformat(day) - dt.timedelta(days=1)).isoformat()
    for name, fn in (("Hexagon", lambda: hexagon(since, day, scope)),
                     ("openai/math", lambda: github_openai_math(since, day)),
                     ("oai-math-revised", lambda: github_oai_revised(since, day)),
                     ("Zenodo", lambda: zenodo(since, day, scope)),
                     ("GitHub search", lambda: github_search(since, day, scope))):
        try:
            items += fn()
        except Exception as e:  # noqa: BLE001
            errors.append(f"{name}: {e}")
    items = prefilter(items, scope)
    # replacements: only those by watched authors
    repl = [r for r in prefilter(repl, scope) if r["watched_authors"]]
    for r in items + repl:
        r["ai_mentions"] = ai_mentions(r)
    return {"date": day, "window": [since, day], "generated": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
            "counts": {"candidates": len(items), "replacements": len(repl)}, "errors": errors,
            "candidates": items, "replacements": repl}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", required=True, help="arXiv announcement date YYYY-MM-DD (Zurich morning)")
    ap.add_argument("--since", help="start of the non-arXiv window (default: previous day)")
    ap.add_argument("--rss", action="store_true", help="use today's RSS instead of the catchup pages")
    ap.add_argument("--no-arxiv", action="store_true", help="skip arXiv (no announcement today)")
    a = ap.parse_args()
    data = collect(a.date, a.since, a.rss, a.no_arxiv)
    path = ROOT / "data" / "candidates" / f"{a.date}.json"
    write_json(path, data)
    print(f"{path}: {data['counts']} errors={data['errors']}")


if __name__ == "__main__":
    main()

"""Deterministic collectors: fetch candidate items from arXiv, Hexagon and GitHub.

No language model is involved here. Every candidate gets a stable id ("arxiv:2612.23228",
"hexagon:2612.02705", "github:openai/math/<folder>") and only fields copied from the source.
The curating agent later decides relevance; the validator copies metadata back from these
records, so the agent can never alter a title, an author list or a URL.

    python3 -m hub.collect --date 2026-12-16            # one arXiv announcement day (RSS if today, else OAI-PMH)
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


def fetch(url: str, *, cache: bool = True, sleep: float = 0.0, timeout: int = 60, tries: int = 4) -> bytes:
    """GET with a file cache under .cache/ (keyed by URL) and polite retries."""
    path = CACHE / "http" / re.sub(r"[^A-Za-z0-9._-]+", "_", url)[:200]
    if cache and path.exists():
        return path.read_bytes()
    err = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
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

OAI = "{http://www.openarchives.org/OAI/2.0/}"
ARX = "{http://arxiv.org/OAI/arXiv/}"


def _arxiv_record(rec: ET.Element) -> dict | None:
    meta = rec.find(f"{OAI}metadata/{ARX}arXiv")
    if meta is None:
        return None
    g = lambda tag: normalize_ws(meta.findtext(f"{ARX}{tag}") or "")  # noqa: E731
    authors = []
    for a in meta.findall(f"{ARX}authors/{ARX}author"):
        fn, kn = a.findtext(f"{ARX}forenames") or "", a.findtext(f"{ARX}keyname") or ""
        authors.append(normalize_ws(f"{fn} {kn}"))
    aid = g("id")
    return {
        "id": f"arxiv:{aid}",
        "source": "arXiv",
        "arxiv_id": aid,
        "url": f"https://arxiv.org/abs/{aid}",
        "title": g("title"),
        "authors": authors,
        "abstract": g("abstract"),
        "categories": g("categories").split(),
        "comments": g("comments"),
        "journal_ref": g("journal-ref"),
        "doi": g("doi"),
        "created": g("created"),
        "updated": g("updated"),
        "datestamp": rec.findtext(f"{OAI}header/{OAI}datestamp"),
    }


def arxiv_oai(day: str, sets: list[str]) -> list[dict]:
    """Records whose OAI datestamp is `day` (roughly: announced or changed that day)."""
    out: dict[str, dict] = {}
    for s in sets:
        token = None
        while True:
            if token:
                url = "https://oaipmh.arxiv.org/oai?verb=ListRecords&resumptionToken=" + urllib.parse.quote(token)
            else:
                url = f"https://oaipmh.arxiv.org/oai?verb=ListRecords&metadataPrefix=arXiv&set={s}&from={day}&until={day}"
            root = ET.fromstring(fetch(url, sleep=3))
            for rec in root.iter(f"{OAI}record"):
                r = _arxiv_record(rec)
                if r:
                    out.setdefault(r["id"], r)
            tok = root.find(f".//{OAI}resumptionToken")
            token = tok.text if tok is not None and tok.text else None
            if not token:
                break
    return list(out.values())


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
    """new / cross / replace (from the listing; for OAI records estimated from dates)."""
    if r.get("announce_type"):
        return r["announce_type"].replace("-new", "")
    created = r.get("created") or day
    gap = (dt.date.fromisoformat(day) - dt.date.fromisoformat(created)).days
    return "new" if gap <= 5 and not r.get("updated") else "replace"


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
        r["keyword_hits"] = sorted({k.pattern for k in kws if k.search(text)})[:6]
        r["watched_authors"] = [a for a in r.get("authors", []) if _author_match(a, watch)]
        primary = r.get("categories", [""])[0] if r.get("categories") else ""
        if r["source"] != "arXiv" or primary in full or set(r.get("categories", [])) & full \
                or r["keyword_hits"] or r["watched_authors"]:
            keep.append(r)
    return keep


AI_RE = re.compile(r"(?i)\b(AI|LLM|language model|GPT|ChatGPT|Claude|Gemini|Astra|Codex|OpenAI|Anthropic|"
                   r"DeepMind|AlphaProof|Aristotle|machine.generated|generated by|autoformali[sz])\w*")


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
    out, cursor = [], None
    for _ in range(30):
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
                "title": normalize_ws(w.get("title", "")),
                "authors": [a["name"] for a in w.get("authors", [])],
                "abstract": normalize_ws(w.get("abstract", "")),
                "categories": [w.get("subject")] + list(w.get("crossListSubjects") or []),
                "comments": normalize_ws(w.get("comments") or ""),
                "date": pub, "version": v,
                "hexagon": {k: w.get(k) for k in ("authorshipMode", "humanUnderstanding", "sponsorName",
                                                   "pageCount", "arxivId", "doi", "mscCodes", "tags")}
                           | {"tools": [f"{t.get('provider')} {t.get('name')} {t.get('version') or ''}".strip()
                                        for t in w.get("tools") or []]},
            })
        if stop or not d["page"].get("has_more"):
            break
        cursor = d["page"].get("next_cursor")
    return out


# ---------------------------------------------------------------- GitHub

def _gh(path: str) -> object:
    return json.loads(fetch("https://api.github.com/" + path, cache=False))


def github_openai_math(since: str, until: str) -> list[dict]:
    """New manuscript folders added to openai/math in [since, until), with their CONTENTS.md entries.

    Only metadata is collected; relevance is decided later."""
    out = []
    commits = _gh(f"repos/openai/math/commits?since={since}T00:00:00Z&until={until}T00:00:00Z&per_page=50")
    seen = set()
    for c in commits:
        if len(c.get("parents", [])) > 1:
            continue  # merge commits
        detail = _gh(f"repos/openai/math/commits/{c['sha']}")
        for f in detail.get("files", []):
            m = re.match(r"preprints/([^/]+)/README\.md$", f["filename"])
            if not m or f["status"] != "added" or m.group(1) in seen:
                continue
            folder = m.group(1)
            seen.add(folder)
            try:
                readme = fetch(f"https://raw.githubusercontent.com/openai/math/{c['sha']}/{f['filename']}",
                               cache=True).decode("utf-8", "replace")
            except RuntimeError:
                readme = ""
            title = re.search(r"^#\s+(.+)$", readme, re.M)
            out.append({
                "id": f"github:openai/math/{folder}", "source": "openai/math (GitHub)",
                "url": f"https://github.com/openai/math/tree/main/preprints/{folder}",
                "title": normalize_ws(title.group(1)) if title else folder.replace("-", " "),
                "authors": ["OpenAI (unnamed internal model)"],
                "abstract": normalize_ws(re.sub(r"(?s)```.*?```", " ", readme))[:1500],
                "date": c["commit"]["committer"]["date"][:10],
                "comments": c["commit"]["message"].split("\n")[0],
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


# ---------------------------------------------------------------- main

def collect(day: str, since: str | None, use_rss: bool) -> dict:
    scope = load_scope()
    cats = scope["arxiv"]["full"] + scope["arxiv"]["filtered"]
    errors, items = [], []
    try:
        if use_rss:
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
                     ("oai-math-revised", lambda: github_oai_revised(since, day))):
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
    ap.add_argument("--rss", action="store_true", help="use today's RSS instead of OAI-PMH")
    a = ap.parse_args()
    data = collect(a.date, a.since, a.rss)
    path = ROOT / "data" / "candidates" / f"{a.date}.json"
    write_json(path, data)
    print(f"{path}: {data['counts']} errors={data['errors']}")


if __name__ == "__main__":
    main()

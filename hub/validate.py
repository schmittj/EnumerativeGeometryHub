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
import urllib.error
import urllib.request

from .common import normalize_ws

LIMITS = {"lede": 30, "takeaway": 28, "result": 80, "method": 60, "context": 55, "connection": 30,
          "title": 8, "line": 25, "note": 20}
INTERNAL = re.compile(r"(?i)\b(watched authors?|storylines?|story line|this story|continues the [\w\s-]{0,30}line\b|"
                      r"this line of work|candidate list|triage|previous issue|earlier issue|this digest|"
                      r"yesterday's (item|issue)|earlier in this (digest|issue))")
HYPE = re.compile(r"(?i)\b(breakthrough|groundbreaking|remarkable|novel|landmark|first[- ]ever|revolutionar\w*|"
                  r"important|significant(ly)?|exciting|impressive|elegant)\b")
AUTHORSHIP = {"undisclosed", "ai-edited", "ai-assisted", "ai-generated"}
GENERATED_RE = re.compile(r"(?i)\b(generated|written|produced|authored)\b.{0,40}?\b(by|with|using)\b.{0,30}?"
                          r"(AI|GPT|ChatGPT|Astra|Claude|Gemini|Codex|language model|LLM)")
# Hexagon's authorshipMode describes the origin of the text (see its OpenAPI schema).
HEXAGON_MODE = {"no-human-author-claimed": "ai-generated", "mixed": "ai-assisted"}
KINDS = {"theorem", "computation", "conjecture", "survey", "exposition", "formalization", "software"}
RELATIONS = {"parallel", "extends", "answers", "uses", "revises", "overlaps", "counterexample"}
_url_cache: dict[str, bool] = {}
_text_cache: dict[str, str] = {}


def fulltext(c: dict) -> str:
    """Normalized full text of a work for checking quotes (acknowledgements, AI-use statements).
    Uses the hardened shared fetcher of hub.fulltext (pinned public HTTPS, size caps, sandboxed
    pdftotext) and its cache; never fetches or converts anything itself."""
    key = c["id"]
    if key in _text_cache:
        return _text_cache[key]
    from .fulltext import CACHE, _one, safe
    cached = CACHE / (safe(key) + ".txt")
    if not cached.exists():
        try:
            CACHE.mkdir(parents=True, exist_ok=True)
            _one(c)
        except Exception:  # noqa: BLE001
            pass
    text = cached.read_text() if cached.exists() else ""
    _text_cache[key] = _norm(text)
    return _text_cache[key]


def words(s: str) -> int:
    return len(re.sub(r"\$[^$]*\$", "X", s or "").split())


BLOCKED_NETS = ["129.132.0.0/16", "82.130.64.0/18", "192.33.87.0/24", "192.33.88.0/21", "192.33.96.0/20",
                "195.176.96.0/19", "2001:67c:10ec::/48"]  # ETH


def _ip_allowed(ip) -> bool:
    import ipaddress
    if ip.version == 6 and (ip.ipv4_mapped or ip.sixtofour or ip.teredo):
        return False  # no tunnelled/mapped IPv4 tricks
    if not ip.is_global:
        return False
    return not any(ip in ipaddress.ip_network(n) for n in BLOCKED_NETS)


def _public_https(url: str) -> bool:
    """Cheap pre-check (the binding check happens at connection time in _PinnedHTTPSConnection)."""
    import urllib.parse
    u = urllib.parse.urlparse(url)
    return u.scheme == "https" and bool(u.hostname) and (u.port in (None, 443))


import http.client  # noqa: E402
import ssl  # noqa: E402


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    """Resolve once, check every address, connect to the checked address (no DNS rebinding),
    verify TLS for the original host name. Port 443 only."""

    def connect(self):
        import ipaddress
        import socket
        if self.port != 443:
            raise OSError(f"port {self.port} not allowed")
        infos = socket.getaddrinfo(self.host, 443, type=socket.SOCK_STREAM)
        addrs = [i[4][0] for i in infos]
        if not addrs or not all(_ip_allowed(ipaddress.ip_address(a)) for a in addrs):
            raise OSError(f"{self.host}: non-public address refused")
        err = None
        for a in addrs:
            try:
                sock = socket.create_connection((a, 443), self.timeout)
                self.sock = self._context.wrap_socket(sock, server_hostname=self.host)
                return
            except OSError as e:
                err = e
        raise err or OSError("connect failed")


class _PinnedHTTPSHandler(urllib.request.HTTPSHandler):
    def __init__(self):
        super().__init__(context=ssl.create_default_context())

    def https_open(self, req):
        return self.do_open(_PinnedHTTPSConnection, req, context=self._context)


class _SafeRedirect(urllib.request.BaseHandler):
    """Follow at most 5 redirects, only to HTTPS on port 443 (the address is checked again on
    connect); redirect bodies are never read."""

    def _redirect(self, req, fp, code, msg, headers):
        import urllib.parse
        loc = headers.get("location") or headers.get("uri")
        fp.close()
        if not loc:
            raise urllib.error.HTTPError(req.full_url, code, msg, headers, None)
        newurl = urllib.parse.urljoin(req.full_url, loc)
        hops = getattr(req, "_eg_hops", 0) + 1
        if hops > 5 or not _public_https(newurl):
            raise urllib.error.HTTPError(newurl, 403, "redirect refused", headers, None)
        new = urllib.request.Request(newurl, headers={k: v for k, v in req.header_items()
                                                       if k.lower() not in ("content-length", "content-type", "host")},
                                     method="HEAD" if req.get_method() == "HEAD" else "GET")
        new._eg_hops = hops
        return self.parent.open(new, timeout=req.timeout)

    http_error_301 = http_error_302 = http_error_303 = http_error_307 = http_error_308 = _redirect


def safe_opener():
    """An opener with HTTPS only: no http/file/ftp/data handlers, no proxies from the environment."""
    od = urllib.request.OpenerDirector()
    for h in (_PinnedHTTPSHandler(), _SafeRedirect(), urllib.request.HTTPErrorProcessor(),
              urllib.request.HTTPDefaultErrorHandler(), urllib.request.UnknownHandler()):
        od.add_handler(h)
    return od


def url_ok(url: str) -> bool:
    """HTTPS to a public host only (agent-chosen URLs are untrusted), status < 400."""
    if url in _url_cache:
        return _url_cache[url]
    ok = False
    if not _public_https(url):
        _url_cache[url] = False
        return False
    for method in ("HEAD", "GET"):
        try:
            req = urllib.request.Request(url, method=method, headers={"User-Agent": "Mozilla/5.0 (link check)"})
            with safe_opener().open(req, timeout=20) as r:
                ok = r.status < 400
            break
        except Exception:  # noqa: BLE001
            continue
    _url_cache[url] = ok
    return ok


def _slug(s) -> str:
    return re.sub(r"[^a-z0-9-]+", "-", str(s or "").lower()).strip("-")[:80]


def _norm(s: str) -> str:
    import unicodedata
    s = unicodedata.normalize("NFKC", s or "").replace("-\n", "")
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def provenance(it: dict, c: dict, check_urls: bool) -> tuple[str, str, bool, list[str]]:
    """Authorship label and its evidence. Structured sources decide deterministically; otherwise the
    agent's label survives only with a verbatim quote (>= 6 words) found in the metadata or the arXiv
    full text. An unsupported label is suppressed (-> 'undisclosed') and reported."""
    w = []
    if c["source"].startswith("openai/math"):
        return "ai-generated", "Manuscript in the openai/math repository (written by an OpenAI model).", True, w
    hx = c.get("hexagon") or {}
    mode = hx.get("authorshipMode")
    tools = ", ".join(t for t in (hx.get("tools") or []) if t)
    if mode in HEXAGON_MODE:
        ev = f"Hexagon: authorship mode “{mode}”" + (f"; tools: {tools}" if tools else "")
        return HEXAGON_MODE[mode], ev, True, w
    if c["source"] == "Hexagon" and tools and it.get("authorship") not in ("ai-assisted", "ai-generated"):
        return "ai-assisted", f"Hexagon: authorship mode “{mode}”; AI tools declared: {tools}", True, w
    a = it.get("authorship", "undisclosed")
    if a not in AUTHORSHIP:
        w.append(f"bad authorship {a!r}")
        a = "undisclosed"
    if a == "undisclosed":
        return a, "", True, w
    ev = normalize_ws(it.get("evidence", "")).strip("“”\"' ")
    q = _norm(ev)
    if len(q.split()) >= 6 and (q in _norm(json.dumps({k: c.get(k) for k in ("comments", "abstract", "title")},
                                                         ensure_ascii=False))
                                 or (check_urls and q in fulltext(c))):
        if a == "ai-generated" and not GENERATED_RE.search(ev):
            w.append("ai-generated without a quote saying the text was generated by AI: treated as ai-assisted")
            a = "ai-assisted"
        return a, ev, True, w
    w.append(f"ERROR authorship label suppressed, evidence not verified: {ev[:80]!r}")
    return "undisclosed", "", False, w


def validate(issue: dict, cands: dict, stories: dict, check_urls: bool = True) -> tuple[dict, list[str]]:
    by_id = {c["id"]: c for c in cands["candidates"] + cands.get("replacements", [])}
    w: list[str] = []

    def limit(field: str, text: str, where: str) -> str:
        text = normalize_ws(str(text or ""))[: LIMITS[field] * 40]          # hard character cap
        n = words(text)
        if n > LIMITS[field]:
            w.append(f"{where}.{field}: {n} words > {LIMITS[field]}")
        if n > LIMITS[field] * 1.5:                                          # hard word cap
            text = " ".join(text.split()[: int(LIMITS[field] * 1.5)]) + " …"
        for m in HYPE.finditer(text):
            w.append(f"{where}.{field}: hype word '{m.group(0)}'")
        for m in INTERNAL.finditer(text):
            w.append(f"{where}.{field}: internal reference '{m.group(0)}'")
        return text

    if issue.get("date") != cands["date"]:
        w.append(f"ERROR issue date {issue.get('date')!r} != {cands['date']!r}; corrected")
    out = {"date": cands["date"], "lede": limit("lede", issue.get("lede", ""), "lede"), "groups": [],
           "adjacent": [], "revisions": []}
    used = set()
    new_stories: dict[str, dict] = {}
    for gi, g in enumerate(issue.get("groups", [])):
        gslug = _slug(g.get("story"))  # v1 issues: one story per group
        ng = {"title": limit("title", g.get("title", ""), f"g{gi}"), "items": []}
        if gslug:
            ng["story"] = gslug
        if g.get("connection"):
            ng["connection"] = limit("connection", g["connection"], f"g{gi}")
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
            slug = _slug(it.get("story")) or gslug
            ns = it.get("new_story") or (g.get("new_story") if slug == gslug else None) or {}
            if slug and slug not in stories and slug not in new_stories:
                if not ns.get("title"):
                    w.append(f"{cid}: new story '{slug}' without title")
                if len(new_stories) < 20:
                    new_stories[slug] = {"title": normalize_ws(str(ns.get("title") or g.get("title") or slug))[:120],
                                         "summary": normalize_ws(str(ns.get("summary", "")))[:600]}
            ni = {k: c.get(k) for k in ("id", "source", "url", "title", "authors", "date", "categories",
                                          "comments", "journal_ref")}
            if slug:
                ni["story"] = slug
            ni["takeaway"] = limit("takeaway", it.get("takeaway", ""), cid)
            if not ni["takeaway"]:
                w.append(f"ERROR {cid}: empty takeaway, item dropped")
                used.discard(cid)
                continue
            for f in ("result", "method", "context"):
                if it.get(f):
                    ni[f] = limit(f, it[f], cid)
            kind = it.get("kind", "theorem")
            ni["kind"] = kind if kind in KINDS else "theorem"
            a, ev, checked, w_ = provenance(it, c, check_urls)
            w += [f"{cid}: {x}" for x in w_]
            ni["authorship"] = a
            if a != "undisclosed":
                ni["evidence"] = normalize_ws(ev)[:400]
            hx = c.get("hexagon") or {}
            if hx.get("status") == "withdrawn" or c.get("withdrawn"):
                ni["withdrawn"] = True
            if hx.get("humanUnderstanding"):
                ni["human_understanding"] = hx["humanUnderstanding"]
            ni["conditional_on"] = [normalize_ws(str(x))[:300] for x in (it.get("conditional_on") or [])[:6] if x]
            ni["source_basis"] = "fulltext" if it.get("source_basis") == "fulltext" else "abstract"
            rels = []
            for r in (it.get("relations") or [])[:5]:
                if not isinstance(r, dict):
                    continue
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
                rels.append({"type": t, "target": str(tgt)[:500], "note": limit("note", r.get("note", ""), cid)})
            if rels:
                ni["relations"] = rels
            links = []
            for l in (it.get("extra_links") or [])[:3]:
                if not isinstance(l, dict) or not str(l.get("url", "")).startswith("https://"):
                    continue
                if check_urls and not url_ok(l.get("url", "")):
                    w.append(f"ERROR {cid}: link does not resolve, dropped: {l.get('url')}")
                    continue
                links.append({"label": normalize_ws(str(l.get("label", "link")))[:40], "url": str(l["url"])[:500]})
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
            if (c.get("hexagon") or {}).get("status") == "withdrawn":
                a = dict(a, line="[withdrawn] " + a.get("line", ""))
            out[key].append({k: c.get(k) for k in ("id", "source", "url", "title", "authors")}
                            | {"line": limit("line", a.get("line", ""), cid)})
    triaged = {t.get("id") for t in issue.get("triage") or []}
    missing = [i for i in by_id if i not in triaged and i not in used]
    if missing:
        w.append(f"triage: {len(missing)} of {len(by_id)} candidates not triaged")
    out["triage"] = [{"id": str(t.get("id", ""))[:80], "tier": str(t.get("tier", ""))[:10],
                      "why": normalize_ws(str(t.get("why", "")))[:120]}
                     for t in (issue.get("triage") or [])[:1000] if isinstance(t, dict)]
    out["new_stories"] = new_stories
    return out, w

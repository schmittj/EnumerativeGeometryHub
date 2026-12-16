"""Render the static site from data/ (validated issues, stories, weekly newsletters).

    python3 -m hub.site                                   # data/ -> _site/
    python3 -m hub.site --tree data/backtest/claude --out _site/backtest/claude --variant "Claude Opus 5.5 backtest"
"""

from __future__ import annotations

import argparse
import datetime as dt
import html
import re
import shutil
import urllib.parse
from pathlib import Path

import jinja2
import markdown

from .common import ROOT, load_scope, load_stories, read_json

SITE = ROOT / "site"


def long_date(d: str) -> str:
    x = dt.date.fromisoformat(d)
    return f"{x.strftime('%A')} {x.day} {x.strftime('%B %Y')}"


def short_date(d: str) -> str:
    x = dt.date.fromisoformat(d)
    return f"{x.strftime('%a')} {x.day} {x.strftime('%b')}"


def inline(text) -> "markupsafe.Markup":
    """Escape text, then turn [label](https://...) into links and TeX-style -- into en dashes (outside math)."""
    import markupsafe
    t = str(markupsafe.escape(text or ""))
    t = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", r'<a href="\2">\1</a>', t)
    parts = re.split(r"(\$[^$]*\$)", t)
    t = "".join(p if p.startswith("$") else p.replace("---", "—").replace("--", "–") for p in parts)
    return markupsafe.Markup(t)


def md(text: str) -> str:
    """Markdown -> sanitized HTML. TeX segments are protected from Markdown (e.g. $A^*(X)$) and
    the result is cleaned with an allowlist (agent text is untrusted)."""
    import nh3
    keep: list[str] = []

    def stash(m):
        keep.append(m.group(0))
        return f"\x00{len(keep) - 1}\x00"
    t = re.sub(r"\$\$.+?\$\$|\$[^$\n]+?\$", stash, text or "", flags=re.S)
    h = markdown.markdown(t, extensions=["sane_lists"])
    h = re.sub(r"\x00(\d+)\x00", lambda m: html.escape(keep[int(m.group(1))], quote=False), h)
    return nh3.clean(h, tags={"p", "a", "em", "strong", "ul", "ol", "li", "code", "blockquote", "br", "h2", "h3", "h4"},
                     attributes={"a": {"href"}}, url_schemes={"https", "http"})


def issue_link(base: str, template: str, **fields) -> str:
    return base + "?" + urllib.parse.urlencode({"template": template, **fields})


def build(tree: Path, out: Path, variant: str | None = None, root_prefix: str = "") -> None:
    scope = load_scope()
    repo = scope["repo"]
    site = {"title": scope["title"], "short": scope.get("short", "Enumerative Geometry & Moduli"),
            "tagline": scope["tagline"], "issue_base": f"https://github.com/{repo}/issues/new",
            "stealth": scope.get("stealth", False)}
    env = jinja2.Environment(loader=jinja2.FileSystemLoader(SITE / "templates"), autoescape=True,
                             trim_blocks=True, lstrip_blocks=True)
    env.filters["inline"] = inline
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    shutil.copytree(SITE / "static", out / "static")

    stories = load_stories(tree)
    days = sorted((tree / "daily").glob("*.json"))
    issues = [read_json(p) for p in days]
    weeklies = sorted((read_json(p) for p in (tree / "weekly").glob("*.json")), key=lambda w: w["week"])
    latest_week = weeklies[-1] if weeklies else None
    known: dict[str, dict] = {}
    for iss in issues:
        for g in iss["groups"]:
            for it in g["items"]:
                known[it["id"]] = {"title": it["title"], "date": iss["date"], "url": it["url"]}

    def banner_html(depth: int) -> str:
        root = "../" * depth if depth else "./"
        parts = []
        if variant:
            parts.append(f'<div class="variant">{html.escape(variant)}</div>')
        if latest_week:
            parts.append(f'<a href="{root}weekly/{latest_week["week"]}/"><b>Weekly</b> · '
                         f'{html.escape(latest_week["title"])} →</a>')
        return jinja2.utils.markupsafe.Markup("".join(parts)) if parts else None

    overrides = read_json(ROOT / "data" / "overrides.json", {})

    def prep_issue(iss: dict) -> dict:
        iss = dict(iss)
        iss["date_long"] = long_date(iss["date"])
        for g in iss["groups"]:
            kept = []
            for it in g["items"]:
                o = overrides.get(it["id"], {})
                if o.get("hide"):
                    continue
                for k, v in (o.get("fields") or {}).items():
                    it[k] = v
                if o.get("notes"):
                    it["community_notes"] = o["notes"]
                kept.append(it)
            g["items"] = kept
        iss["groups"] = [g for g in iss["groups"] if g["items"]]
        for g in iss["groups"]:
            for it in g["items"]:
                for r in it.get("relations", []):
                    t = r["target"]
                    if t.startswith("http"):
                        r["href"], r["label"] = t, t.split("//", 1)[-1][:60]
                    elif t in known:
                        k = known[t]
                        r["href"] = f"{{root}}daily/{k['date']}/#{t.replace(':', '-').replace('/', '-')}"
                        r["label"] = k["title"]
                    elif t.startswith("arxiv:"):
                        r["href"], r["label"] = f"https://arxiv.org/abs/{t[6:]}", f"arXiv:{t[6:]}"
                    else:
                        r["href"], r["label"] = "#", t
                slug = it.get("story") or g.get("story")
                if slug in stories and len(stories[slug]["items"]) > 1:
                    it["story_title"] = stories[slug]["title"]
                    it["story_href"] = f"{{root}}stories/{slug}/"
                title = f"[correction] {it['title'][:80]}"
                it["correct_link"] = issue_link(site["issue_base"], "correction.yml", title=title,
                                                item=it["id"], issue=iss["date"])
                it["context_link"] = issue_link(site["issue_base"], "context.yml",
                                                title=f"[context] {it['title'][:80]}", item=it["id"])
        return iss

    footer = None
    for i, iss in enumerate(issues):
        p = prep_issue(iss)
        meta = iss.get("meta", {})
        footer = f"Curated automatically by {meta.get('model', 'an AI agent')}."
        ctx = dict(issue=p, nav="today", page_title=short_date(iss["date"]), description=iss["lede"],
                   prev_date=issues[i - 1]["date"] if i else None,
                   prev_short=short_date(issues[i - 1]["date"]) if i else None,
                   next_date=issues[i + 1]["date"] if i + 1 < len(issues) else None,
                   next_short=short_date(issues[i + 1]["date"]) if i + 1 < len(issues) else None,
                   footer_note=footer)
        for path, depth in ((f"daily/{iss['date']}/index.html", 2),) + ((("index.html", 0),) if i == len(issues) - 1 else ()):
            root = "../" * depth if depth else "./"
            html_ = env.get_template("daily.html").render(site=site, root=root, banner=banner_html(depth), **ctx)
            html_ = html_.replace("{root}", root)
            (out / path).parent.mkdir(parents=True, exist_ok=True)
            (out / path).write_text(html_)

    def page(path: str, template: str, depth: int, **ctx):
        root = "../" * depth if depth else "./"
        (out / path).parent.mkdir(parents=True, exist_ok=True)
        banner = banner_html(depth) if ctx.get("nav") != "weekly" else None
        (out / path).write_text(env.get_template(template).render(site=site, root=root, banner=banner,
                                                                  footer_note=footer, **ctx))

    page("archive/index.html", "archive.html", 1, nav="archive", page_title="Archive",
         days=[{"date": d["date"], "date_long": long_date(d["date"]), "lede": d["lede"],
                "n": sum(len(g["items"]) for g in d["groups"])} for d in reversed(issues)])
    sl = []
    for slug, s in stories.items():
        if not s["items"]:
            continue
        sl.append({"slug": slug, **s})
        page(f"stories/{slug}/index.html", "story.html", 2, nav="stories", page_title=s["title"], story=s)
    sl.sort(key=lambda s: (s.get("updated", ""), len(s["items"])), reverse=True)
    page("stories/index.html", "stories.html", 1, nav="stories", page_title="Stories", stories=sl)
    weeks = []
    for w in weeklies:
        w = dict(w)
        w["intro_html"] = jinja2.utils.markupsafe.Markup(md(w.get("intro", "")))
        for s in w.get("sections", []):
            s["body_html"] = jinja2.utils.markupsafe.Markup(md(s.get("body", "")))
        page(f"weekly/{w['week']}/index.html", "weekly.html", 2, nav="weekly", page_title=w["title"], w=w)
        weeks.append({"week": w["week"], "title": w["title"], "range": w.get("range", "")})
    page("weekly/index.html", "weekly_index.html", 1, nav="weekly", page_title="Weekly", weeks=list(reversed(weeks)))
    about = (ROOT / "content" / "about.md").read_text() if (ROOT / "content" / "about.md").exists() else "# About"
    page("about/index.html", "about.html", 1, nav="about", page_title="About",
         about_html=jinja2.utils.markupsafe.Markup(md(about)))
    write_feed(out, scope, issues, weeklies)
    (out / "robots.txt").write_text("User-agent: *\nDisallow: /\n" if site["stealth"] else "User-agent: *\nAllow: /\n")
    print(f"built {out}: {len(issues)} daily issues, {len(stories)} stories, {len(weeklies)} weekly")


def write_feed(out: Path, scope: dict, issues: list, weeklies: list) -> None:
    base = scope["site_url"]
    entries = []
    for iss in issues[-30:]:
        entries.append((iss["date"], f"{long_date(iss['date'])}", f"{base}daily/{iss['date']}/", iss["lede"]))
    for w in weeklies[-10:]:
        entries.append((w.get("published", w["week"]), f"Weekly: {w['title']}", f"{base}weekly/{w['week']}/", w.get("intro", "")[:400]))
    entries.sort(reverse=True)
    e = html.escape
    body = "".join(f"<entry><title>{e(t)}</title><link href=\"{e(u)}\"/><id>{e(u)}</id>"
                   f"<updated>{d[:10]}T06:00:00Z</updated><summary>{e(s)}</summary></entry>" for d, t, u, s in entries)
    upd = entries[0][0][:10] if entries else "2026-01-01"
    (out / "feed.xml").write_text(f'<?xml version="1.0" encoding="utf-8"?><feed xmlns="http://www.w3.org/2005/Atom">'
                                  f'<title>{e(scope["title"])}</title><link href="{e(base)}"/><id>{e(base)}</id>'
                                  f'<updated>{upd}T06:00:00Z</updated>{body}</feed>\n')


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tree", default="data")
    ap.add_argument("--out", default="_site")
    ap.add_argument("--variant")
    a = ap.parse_args()
    build(ROOT / a.tree, ROOT / a.out, a.variant)


if __name__ == "__main__":
    main()

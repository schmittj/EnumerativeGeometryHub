"""Shared helpers."""

from __future__ import annotations

import json
import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


def load_scope() -> dict:
    return yaml.safe_load((ROOT / "config" / "scope.yaml").read_text())


def normalize_ws(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip()


def read_json(path: Path, default=None):
    return json.loads(path.read_text()) if path.exists() else default


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n")


def story_items(tree: Path) -> dict[str, list[dict]]:
    """Items of each story, rebuilt from the validated daily issues (the single source of truth)."""
    out: dict[str, list[dict]] = {}
    for p in sorted((tree / "daily").glob("*.json")):
        d = read_json(p)
        for g in d["groups"]:
            for it in g["items"]:
                slug = it.get("story") or g.get("story")
                if not slug:
                    continue
                out.setdefault(slug, []).append(
                    {"date": d["date"], "id": it["id"], "title": it["title"], "url": it["url"],
                     "takeaway": it["takeaway"], "authorship": it["authorship"]})
    return out


def load_stories(tree: Path) -> dict[str, dict]:
    """Story metadata (stories.json) joined with items from the daily issues."""
    meta = read_json(tree / "stories.json", {})
    items = story_items(tree)
    out = {}
    for slug, m in meta.items():
        its = items.get(slug, [])
        out[slug] = {"title": m["title"], "summary": m.get("summary", ""), "created": m.get("created"),
                     "updated": its[-1]["date"] if its else m.get("created"), "items": its}
    return out

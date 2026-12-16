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
    s = re.sub("[\ud800-\udfff]", "", s or "")      # unpaired surrogates would break UTF-8 writes
    return re.sub(r"\s+", " ", s).strip()


def read_json(path: Path, default=None):
    return json.loads(path.read_text()) if path.exists() else default


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes((json.dumps(data, ensure_ascii=False, indent=1) + "\n").encode("utf-8", "replace"))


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


def read_agent_json(path: Path, max_bytes: int = 2_000_000):
    """Read a JSON file written by a sandboxed agent: no symlinks, regular file only, size-capped,
    never blocking (FIFOs). Returns None if absent or unsafe."""
    import os
    import stat
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size > max_bytes or st.st_nlink != 1:
            return None
        data = os.read(fd, max_bytes + 1)
        if len(data) > max_bytes:
            return None
        return json.loads(data.decode("utf-8"))
    except (ValueError, OSError):
        return None
    finally:
        os.close(fd)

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

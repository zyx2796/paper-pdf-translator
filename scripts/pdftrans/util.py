"""Thin helpers shared by the translation modules (re-used from the parser)."""
from __future__ import annotations

import json
import os

from pdflens.util import ensure_dir, now_iso, sha256_file, write_json, write_jsonl, write_text  # noqa: F401


def read_json(path: str, default=None):
    if not path or not os.path.exists(path):
        return default
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return default


def read_jsonl(path: str) -> list:
    rows = []
    if not os.path.exists(path):
        return rows
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows

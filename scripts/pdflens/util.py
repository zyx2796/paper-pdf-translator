"""Small dependency-free helpers shared by the pdflens pipeline.

Everything here is pure Python so the skill keeps working even when only the
PDF core library is installed.
"""
from __future__ import annotations

import hashlib
import os
import re
import unicodedata
from datetime import datetime, timezone

# Characters that PDF text extractors emit when the glyph has no usable
# ToUnicode mapping.  They are not real content and must never be silently
# dropped: they are counted and reported as "unreadable".
UNREADABLE = {"\ufffd", "\u0000"}

CONTROL = {chr(c) for c in range(0x20)} - {"\n", "\t"}

# Short left-hand fragments that are almost always compounds when they end a
# line with a hyphen; joining them without the hyphen destroys the term.
COMPOUND_PREFIXES = {
    "self", "non", "pre", "post", "multi", "cross", "semi", "half", "well",
    "pseudo", "quasi", "ultra", "micro", "macro", "task", "model", "data",
    "token", "word", "sentence", "state", "end", "long", "short", "fine",
    "few", "zero", "over", "under",
}


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def sha256_file(path: str, limit: int | None = None) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(1 << 20)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def r2(x: float) -> float:
    return round(float(x) + 0.0, 2)


def bbox_list(bbox) -> list:
    """Normalise a bbox to [x0, y0, x1, y1] with 2-decimal rounding."""
    x0, y0, x1, y1 = (float(v) for v in bbox)
    if x1 < x0:
        x0, x1 = x1, x0
    if y1 < y0:
        y0, y1 = y1, y0
    return [r2(x0), r2(y0), r2(x1), r2(y1)]


def bbox_union(a, b):
    if a is None:
        return bbox_list(b)
    if b is None:
        return bbox_list(a)
    return [r2(min(a[0], b[0])), r2(min(a[1], b[1])), r2(max(a[2], b[2])), r2(max(a[3], b[3]))]


def bbox_area(b) -> float:
    if not b:
        return 0.0
    return max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])


def bbox_intersect(a, b) -> float:
    if not a or not b:
        return 0.0
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    if w <= 0 or h <= 0:
        return 0.0
    return w * h


def iou(a, b) -> float:
    inter = bbox_intersect(a, b)
    if inter <= 0:
        return 0.0
    return inter / max(1e-6, bbox_area(a) + bbox_area(b) - inter)


def text_hygiene_flags(text: str) -> dict:
    """Count characters that signal a damaged text layer."""
    flags = {
        "replacement_char": 0,
        "control_char": 0,
        "private_use": 0,
        "cid_artefact": 0,
    }
    if not text:
        return flags
    flags["replacement_char"] = text.count("\ufffd")
    flags["control_char"] = sum(1 for ch in text if ch in CONTROL)
    flags["private_use"] = sum(1 for ch in text if 0xE000 <= ord(ch) <= 0xF8FF)
    # "(cid:123)" is how broken ToUnicode maps surface in some extractors
    flags["cid_artefact"] = len(re.findall(r"\(cid:\d+\)", text))
    return flags


def strip_soft_hyphen(s: str) -> str:
    return s.replace("\u00ad", "")


def is_cjk(ch: str) -> bool:
    o = ord(ch)
    return (
        0x4E00 <= o <= 0x9FFF
        or 0x3400 <= o <= 0x4DBF
        or 0x3000 <= o <= 0x303F
        or 0xFF00 <= o <= 0xFFEF
        or 0x3040 <= o <= 0x30FF
        or 0xAC00 <= o <= 0xD7AF
    )


def join_text(left: str, right: str, dehyphenate: bool = True) -> tuple[str, str]:
    """Join two text fragments that were split by a line break.

    Returns (text, note).  Note is a short human-readable marker recorded on the
    block so a reviewer knows the concatenation happened and why.
    """
    left = left.rstrip()
    if not left:
        return right, ""
    if not right:
        return left, ""
    tail = left[-1]
    head = right[0]
    if dehyphenate and tail in ("-", "\u2010", "\u00ad") and head.isalpha():
        # keep the hyphen when both halves are capitalised (compound words such
        # as "Self-\nAttention" read better with it, and dropping it would
        # corrupt a technical term); drop it for ordinary line breaking
        if left[-2:-1].isupper() and head.isupper():
            return left + right, "joined_hyphen_kept"
        left_word = re.split(r"[\s(\[]", left[:-1])[-1].lower()
        right_head = right.split()[0] if right.split() else ""
        # "English-" + "to-German" and "self-" + "attention": the hyphen belongs
        # to the compound, it is not a line-break artefact
        if len(right_head) > 1 and "-" in right_head[1:] and any(c.isupper() for c in right_head[1:]):
            return left + right, "joined_hyphen_kept"
        if len(left_word) <= 9 and left_word in COMPOUND_PREFIXES:
            return left + right, "joined_hyphen_kept"
        return strip_soft_hyphen(left[:-1]) + right, "joined_dehyphenated"
    if is_cjk(tail) or is_cjk(head):
        return left + right, "joined_cjk"
    return left + " " + right, "joined_space"


def collapse_ws(s: str) -> str:
    return re.sub(r"[ \t]+", " ", s).strip()


def norm_for_match(s: str) -> str:
    """Aggressive normalisation used only for comparison, never for output."""
    s = unicodedata.normalize("NFKC", s)
    s = re.sub(r"\s+", " ", s)
    return s.strip().lower()


def median(values, default=0.0):
    vals = sorted(v for v in values if v is not None)
    if not vals:
        return default
    n = len(vals)
    mid = n // 2
    if n % 2:
        return vals[mid]
    return (vals[mid - 1] + vals[mid]) / 2.0


def ensure_dir(path: str) -> str:
    os.makedirs(path, exist_ok=True)
    return path


def write_json(path: str, obj) -> None:
    import json

    ensure_dir(os.path.dirname(path) or ".")
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=1)
        fh.write("\n")


def write_jsonl(path: str, rows) -> None:
    import json

    ensure_dir(os.path.dirname(path) or ".")
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")


def write_text(path: str, text: str) -> None:
    ensure_dir(os.path.dirname(path) or ".")
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)

"""Glossary building: candidates from the source, translations from the seed list.

The glossary is the only mechanism that makes "术语稳" checkable: every entry is
a pair (en, zh) with a lock flag, and `verify.py` refuses a segment whose locked
term is rendered with a different Chinese string.  Entries keep the pages and the
count where the term occurs, so a reviewer can see where the lock is enforced.
"""
from __future__ import annotations

import csv
import os
import re

STOP_HEAD = {"the", "a", "an", "this", "these", "those", "our", "their", "its", "in",
             "on", "of", "for", "to", "with", "by", "from", "as", "and", "or", "but",
             "we", "it", "that", "which", "such", "these", "both", "each", "all"}
STOP_TAIL = {"of", "in", "on", "for", "to", "with", "by", "and", "or", "the", "a", "an",
             "that", "which", "is", "are", "was", "were", "be", "been", "being"}
STOP_ANY = {"is", "are", "was", "were", "be", "been", "has", "have", "had", "can", "may",
            "we", "our", "they", "their", "this", "these", "it", "its", "not", "also",
            "more", "most", "than", "then", "such", "show", "shows", "shown", "use",
            "used", "using", "based", "however", "therefore", "thus", "figure", "table",
            "section", "equation", "et", "al"}

ACRONYM_RE = re.compile(r"\b([A-Z][A-Z0-9]{1,5}s?)\b")
EXPANSION_RE = re.compile(r"\(([A-Za-z][A-Za-z\s\-]{3,60})\)\s*\(([A-Z][A-Z0-9]{1,5})\)")
REV_EXPANSION_RE = re.compile(r"\b([A-Z][A-Z0-9]{1,5})\s*\(([A-Za-z][A-Za-z\s\-]{3,60})\)")
PHRASE_RE = re.compile(r"\b[A-Za-z][A-Za-z\-]{2,}(?:\s+[A-Za-z][A-Za-z\-]{2,}){1,3}\b")
HYPHEN_RE = re.compile(r"\b([A-Za-z]{3,}-[A-Za-z]{3,})\b")


def load_seed(path: str | None) -> dict:
    """Read the bundled EN->ZH seed list (en, zh, field, note)."""
    seed = {}
    if not path or not os.path.exists(path):
        return seed
    with open(path, encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            en = (row.get("en") or "").strip()
            zh = (row.get("zh") or "").strip()
            if en and zh:
                seed[en.lower()] = {
                    "zh": zh,
                    "field": (row.get("field") or "").strip(),
                    "note": (row.get("note") or "").strip(),
                }
    return seed


def _accept_phrase(phrase: str) -> bool:
    toks = phrase.split()
    low = [t.lower() for t in toks]
    if low[0] in STOP_HEAD or low[-1] in STOP_TAIL:
        return False
    if any(t in STOP_ANY for t in low):
        return False
    if len(set(low)) != len(low):
        return False
    return True


def extract(segments: list, seed: dict, min_count: int = 3, limit: int = 150) -> list:
    """Collect acronyms and repeated technical phrases; attach seed translations."""
    pages_by_term = {}
    counts = {}
    source_of = {}
    expansions = {}

    for seg in segments:
        text = seg["src"]
        for m in ACRONYM_RE.finditer(text):
            acr = m.group(1).rstrip("s") if m.group(1).endswith("s") and m.group(1)[:-1].isupper() else m.group(1)
            if len(acr) < 2 or acr in {"I", "II", "III", "A", "B", "C", "D"}:
                continue
            counts[acr] = counts.get(acr, 0) + 1
            pages_by_term.setdefault(acr, set()).add(seg["page"])
            source_of.setdefault(acr, "acronym")
        for m in EXPANSION_RE.finditer(text):
            expansions[m.group(2)] = m.group(1).strip()
        for m in REV_EXPANSION_RE.finditer(text):
            expansions[m.group(1)] = m.group(2).strip()

        for m in PHRASE_RE.finditer(text):
            phrase = m.group(0)
            if not _accept_phrase(phrase):
                continue
            counts[phrase] = counts.get(phrase, 0) + 1
            pages_by_term.setdefault(phrase, set()).add(seg["page"])
            source_of.setdefault(phrase, "phrase")
        for m in HYPHEN_RE.finditer(text):
            term = m.group(1)
            if term.lower().split("-")[0] in STOP_ANY:
                continue
            counts[term] = counts.get(term, 0) + 1
            pages_by_term.setdefault(term, set()).add(seg["page"])
            source_of.setdefault(term, "compound")

    # drop fragments: "the-art" out of "state-of-the-art", "Multi-Head" out of
    # "Multi-Head Attention", and anything that starts or ends on a hyphen
    for term in list(counts):
        low = term.lower()
        if term.startswith("-") or term.endswith("-"):
            counts.pop(term, None)
            continue
        if low.split()[0] in STOP_HEAD or low.split()[-1] in STOP_TAIL:
            counts.pop(term, None)
            continue
        if any(low in key and low != key for key in seed):
            counts.pop(term, None)

    # drop phrases that are only a fragment of a longer frequent phrase
    frequent = {t for t, c in counts.items() if c >= min_count}
    for term in list(frequent):
        for other in frequent:
            if other != term and len(other) > len(term) and term.lower() in other.lower():
                frequent.discard(term)
                break

    rows = []
    for term in frequent:
        low = term.lower()
        hit = seed.get(low)
        rows.append({
            "en": term,
            "zh": hit["zh"] if hit else "",
            "locked": bool(hit),
            "count": counts[term],
            "pages": sorted(pages_by_term.get(term, [])),
            "source": "seed" if hit else source_of.get(term, "phrase"),
            "field": hit["field"] if hit else "",
            "expansion": expansions.get(term, ""),
            "note": hit["note"] if hit else "",
        })

    # acronyms first, then by count
    rows.sort(key=lambda r: (not r["locked"], -r["count"], r["en"]))
    rows = rows[:limit]

    # seed terms that never matched are still useful when they occur as substring
    joined = " ".join(s["src"] for s in segments).lower()
    for en, hit in seed.items():
        if any(r["en"].lower() == en for r in rows):
            continue
        # a curated seed term is authoritative even if it occurs once: locking it
        # costs nothing and stops the same word drifting between sections
        if en in joined and joined.count(en) >= 1:
            rows.append({"en": en, "zh": hit["zh"], "locked": True,
                         "count": joined.count(en), "pages": [], "source": "seed",
                         "field": hit["field"], "expansion": "", "note": hit["note"]})
    return rows


def apply_to_segments(segments: list, glossary: list) -> list:
    """Record, per segment, which locked terms occur and where."""
    active = [g for g in glossary if g.get("locked") and g.get("zh")]
    patterns = [(g, re.compile(r"(?<![A-Za-z])" + re.escape(g["en"]) + r"(?:s|es)?(?![A-Za-z])", re.I))
                for g in active]
    for seg in segments:
        hits = []
        for g, rx in patterns:
            if rx.search(seg["src"]):
                hits.append({"en": g["en"], "zh": g["zh"], "aliases": g.get("aliases") or []})
        seg["terms"] = hits
    return segments


def write(glossary: list, out_dir: str) -> dict:
    import json

    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, "glossary.json"), "w", encoding="utf-8") as fh:
        json.dump({"entries": glossary,
                   "note": "locked=true entries are enforced by verify.py; add zh and set locked to enforce more"},
                  fh, ensure_ascii=False, indent=1)
    with open(os.path.join(out_dir, "glossary.csv"), "w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["en", "zh", "locked", "count", "pages", "source", "field", "expansion"])
        for g in glossary:
            w.writerow([g["en"], g["zh"], int(g["locked"]), g["count"],
                        " ".join(str(p) for p in g["pages"]), g["source"], g["field"], g["expansion"]])
    return {"entries": len(glossary), "locked": sum(1 for g in glossary if g["locked"])}

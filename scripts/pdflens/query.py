"""Grounded lookup: text search and quote verification against parsed blocks.

Both commands answer the same question a reader asks — *where in the original
does this appear?* — and they answer it with a page number and a bbox rather
than with a paraphrase.
"""
from __future__ import annotations

import difflib
import json
import math
import os
import re
import unicodedata


def load_blocks(index_dir: str) -> list:
    path = os.path.join(index_dir, "blocks.jsonl")
    rows = []
    if not os.path.exists(path):
        return rows
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def _tokens(text: str) -> list:
    text = unicodedata.normalize("NFKC", text).lower()
    latin = re.findall(r"[a-z0-9][a-z0-9\-\.']*", text)
    cjk = re.findall(r"[\u4e00-\u9fff]", text)
    bigrams = ["".join(cjk[i:i + 2]) for i in range(max(0, len(cjk) - 1))]
    return latin + bigrams + cjk


def search(index_dir: str, query: str, top_k: int = 8, role: str | None = None) -> dict:
    blocks = load_blocks(index_dir)
    if not blocks:
        return {"status": "failed", "reason": "no blocks.jsonl in index dir", "matches": []}
    q_tokens = _tokens(query)
    if not q_tokens:
        return {"status": "failed", "reason": "empty query", "matches": []}

    docs = []
    df = {}
    for b in blocks:
        toks = _tokens(b.get("text", ""))
        docs.append((b, toks))
        for t in set(toks):
            df[t] = df.get(t, 0) + 1
    n = len(docs)
    avg = sum(len(t) for _, t in docs) / max(1, n)
    k1, bb = 1.4, 0.75
    scored = []
    for b, toks in docs:
        if role and b.get("role") != role:
            continue
        tf = {}
        for t in toks:
            tf[t] = tf.get(t, 0) + 1
        s = 0.0
        for t in q_tokens:
            if t not in tf:
                continue
            idf = math.log(1 + (n - df.get(t, 0) + 0.5) / (df.get(t, 0) + 0.5))
            denom = tf[t] + k1 * (1 - bb + bb * len(toks) / max(1.0, avg))
            s += idf * tf[t] * (k1 + 1) / denom
        phrase = query.strip().lower()
        if len(phrase) > 6 and phrase in b.get("text", "").lower():
            s *= 1.35
        if s > 0:
            scored.append((s, b))
    scored.sort(key=lambda x: (-x[0], x[1].get("page", 0), x[1].get("reading_order") or 0))
    matches = []
    for s, b in scored[:top_k]:
        matches.append({
            "block_id": b.get("block_id"),
            "page": b.get("page"),
            "bbox": b.get("bbox"),
            "role": b.get("role"),
            "score": round(s, 3),
            "snippet": _snippet(b.get("text", ""), query),
            "cite": f"[p{b.get('page')} bbox {b.get('bbox')}]",
        })
    return {"status": "ok" if matches else "no_match", "query": query,
            "n_blocks_searched": n, "matches": matches}


def _snippet(text: str, query: str, width: int = 240) -> str:
    low, q = text.lower(), query.strip().lower()
    i = low.find(q)
    if i < 0:
        # fall back to the first strong token
        for tok in sorted(_tokens(query), key=len, reverse=True)[:3]:
            i = low.find(tok)
            if i >= 0:
                break
    if i < 0:
        return text[:width]
    a = max(0, i - width // 3)
    b = min(len(text), i + len(q) + width // 2)
    return ("…" if a else "") + text[a:b].strip() + ("…" if b < len(text) else "")


def _flatten(text: str) -> str:
    t = unicodedata.normalize("NFKC", text)
    t = t.replace("\u00ad", "")
    t = re.sub(r"-\s*\n\s*", "", t)
    t = re.sub(r"\s+", " ", t)
    return t.strip().lower()


def verify(index_dir: str, quote: str, min_score: float = 0.80) -> dict:
    blocks = load_blocks(index_dir)
    if not blocks:
        return {"status": "failed", "reason": "no blocks.jsonl in index dir"}
    q = _flatten(quote)
    if len(q) < 6:
        return {"status": "failed", "reason": "quote too short to verify (<6 chars)"}

    best = None
    for b in blocks:
        hay = _flatten(b.get("text", ""))
        if not hay:
            continue
        idx = hay.find(q)
        if idx >= 0:
            return {
                "status": "verbatim",
                "found": True,
                "page": b.get("page"),
                "bbox": b.get("bbox"),
                "block_id": b.get("block_id"),
                "char_offset": idx,
                "quote_len": len(q),
                "cite": f"[p{b.get('page')} bbox {b.get('bbox')}]",
            }
        # fuzzy: best window of similar length
        ratio = 0.0
        window = hay[: max(len(q), 20)]
        if len(hay) > len(q):
            step = max(1, len(q) // 3)
            for start in range(0, len(hay) - len(q) + 1, step):
                cand = hay[start:start + len(q) + 8]
                r = difflib.SequenceMatcher(None, q, cand).ratio()
                if r > ratio:
                    ratio, window = r, cand
        else:
            ratio = difflib.SequenceMatcher(None, q, hay).ratio()
            window = hay
        if best is None or ratio > best[0]:
            best = (ratio, b, window)

    if best and best[0] >= min_score:
        ratio, b, window = best
        return {
            "status": "near_match",
            "found": True,
            "score": round(ratio, 3),
            "page": b.get("page"),
            "bbox": b.get("bbox"),
            "block_id": b.get("block_id"),
            "matched_text": window,
            "cite": f"[p{b.get('page')} bbox {b.get('bbox')}]",
            "warning": "not verbatim; the quote differs from the page text - do not present it as a citation",
        }
    return {
        "status": "not_found",
        "found": False,
        "best_score": round(best[0], 3) if best else 0.0,
        "best_page": best[1].get("page") if best else None,
        "best_text": best[2][:200] if best else None,
        "warning": "quote does not appear in the parsed text; it is either absent, on an unparsed page, "
                   "or in a region whose text could not be read",
    }

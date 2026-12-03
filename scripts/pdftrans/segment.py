"""Segmentation: turn a parsed PDF into translation units with stable ids.

A translation unit (TU) is what a translator can render in one go while staying
verifiable: one sentence group of one printed paragraph, carrying the page, the
block it came from, its section, and a globally unique id ``S001``..``Snnn``.

The ids are the contract with the rest of the pipeline (chunks, translations,
QA, bilingual output): 1:1, never renumbered, never merged after the fact.
"""
from __future__ import annotations

import os
import re

from .util import ensure_dir, write_json, write_jsonl

# roles that a translator should see; everything else is layout furniture
TRANSLATABLE = {"title", "heading", "body", "caption", "reference"}
OPTIONAL = {"footnote"}  # author-contribution notes etc.; opt in with --with-footnotes
SKIP = {"authors", "affiliation", "contact", "formula", "formula_part",
        "figure", "figure_label", "furniture", "table", "merged_into_title"}

ABBREV = ["et al.", "e.g.", "i.e.", "Fig.", "Figs.", "Eq.", "Eqs.", "Sec.", "Ref.",
          "Refs.", "vs.", "cf.", "approx.", "no.", "No.", "Dr.", "Prof.", "al.",
          "resp.", "Tab.", "Ph.D.", "St.", "Mr.", "Ms.", "Inc.", "Ltd.", "vol.", "pp."]


def _protect_abbrev(text: str) -> tuple:
    table = {}
    for i, ab in enumerate(ABBREV):
        token = f"\u0001{i}\u0001"
        if ab in text:
            text = text.replace(ab, token)
            table[token] = ab
    return text, table


def _restore_abbrev(text: str, table: dict) -> str:
    for token, ab in table.items():
        text = text.replace(token, ab)
    return text


def split_sentences(text: str, max_chars: int = 420, min_chars: int = 80) -> list:
    """Split a paragraph at sentence boundaries without breaking abbreviations."""
    text = " ".join(text.split())
    if not text:
        return []
    if sum(1 for c in text if 0x4E00 <= ord(c) <= 0x9FFF) > len(text) * 0.3:
        raw = re.split(r"(?<=[。！？；])", text)
    else:
        guarded, table = _protect_abbrev(text)
        raw = re.split(r"(?<=[.!?])[\"'”’)]?\s+(?=[A-Z0-9(\[\u201c])", guarded)
        raw = [_restore_abbrev(p, table) for p in raw]

    pieces, buf = [], ""
    for part in raw:
        part = part.strip()
        if not part:
            continue
        if not buf:
            buf = part
        elif len(buf) + len(part) + 1 <= min_chars:
            buf = f"{buf} {part}"
        elif len(part) > max_chars:
            pieces.append(buf)
            buf = part
        else:
            pieces.append(buf)
            buf = part
        # hard cap for a single over-long sentence
        while len(buf) > max_chars:
            cut = buf.rfind(" ", 0, max_chars)
            cut = cut if cut > max_chars * 0.5 else max_chars
            pieces.append(buf[:cut].strip())
            buf = buf[cut:].strip()
    if buf:
        pieces.append(buf)
    return [p for p in pieces if p.strip()]


def _merge_continuations(blocks: list) -> list:
    """Re-join a sentence the layout broke into two blocks.

    A body block that ends without terminal punctuation, followed on the same
    page and in the same section by a block starting lowercase, is one sentence
    split by a column or a footnote rule.  Translating such halves separately is
    the classic source of unreadable output, so they are merged before any
    segment id is assigned.
    """
    out = []
    for b in blocks:
        prev = out[-1] if out else None
        ends_open = bool(prev) and (prev.get("text") or "").rstrip()[-1:] not in ".!?:;)]。？！"
        starts_low = bool((b.get("text") or "")[:1].islower())
        if (prev and prev.get("role") == "body" and b.get("role") == "body"
                and b["page"] == prev["page"]
                and (prev.get("section") == b.get("section"))
                and ends_open and starts_low):
            prev["text"] = (prev["text"].rstrip() + " " + b["text"].lstrip()).strip()
            prev["bbox"] = [min(prev["bbox"][0], b["bbox"][0]), min(prev["bbox"][1], b["bbox"][1]),
                            max(prev["bbox"][2], b["bbox"][2]), max(prev["bbox"][3], b["bbox"][3])]
            prev["notes"] = list(prev.get("notes") or []) + ["merged_continuation"]
            continue
        out.append(dict(b))
    return out


def section_titles(model: dict) -> dict:
    out = {}
    for s in model.get("sections") or []:
        out[s["id"]] = " ".join(x for x in [(s.get("number") or ""), s.get("title") or ""] if x).strip()
    return out


def build(model: dict, opts: dict | None = None) -> dict:
    opts = opts or {}
    max_chars = int(opts.get("max_chars") or 420)
    skip_refs = bool(opts.get("skip_refs"))
    only_roles = set(opts.get("roles") or TRANSLATABLE)
    if opts.get("with_footnotes"):
        only_roles |= OPTIONAL
    pages_filter = set(opts.get("pages") or [])
    section_filter = [x.strip().lower() for x in (opts.get("sections") or []) if x.strip()]
    titles = section_titles(model)

    # anything printed above the title on page 1 is a banner (arXiv licence note,
    # journal header), not part of the paper being translated
    title_top = None
    for b in model["blocks"]:
        if b.get("role") == "title" and b["page"] == 1:
            title_top = b["bbox"][1]
            break

    segs = []
    counters = {}
    for b in _merge_continuations(sorted(model["blocks"], key=lambda x: (x["page"], x.get("order") or 0))):
        if title_top is not None and b["page"] == 1 and b["bbox"][3] <= title_top + 1.0:
            continue
        role = b.get("role")
        if role in SKIP or role not in only_roles:
            continue
        if role == "title" and section_filter:
            pass  # the paper title always belongs to a section slice
        if skip_refs and role == "reference":
            continue
        if pages_filter and b["page"] not in pages_filter:
            continue
        if section_filter and role != "title":
            title = (titles.get(b.get("section") or "") or "").lower()
            if not any(name in title for name in section_filter):
                continue
        text = (b.get("text") or "").strip()
        if not text:
            continue
        parts = split_sentences(text, max_chars=max_chars)
        if not parts:
            continue
        for i, piece in enumerate(parts):
            counters[b["page"]] = counters.get(b["page"], 0) + 1
            seg_id = f"S{len(segs) + 1:03d}"
            segs.append({
                "seg_id": seg_id,
                "page": b["page"],
                "bbox": b["bbox"],
                "block_id": b["id"],
                "role": role,
                "section": b.get("section"),
                "section_title": titles.get(b.get("section") or "", ""),
                "part": i + 1,
                "parts": len(parts),
                "src": piece,
                "src_chars": len(piece),
                "src_words": len(piece.split()),
                "continues": bool(b.get("continues_from")) and i == 0,
                "continues_from": b.get("continues_from") if i == 0 else None,
                "notes": list(b.get("notes") or []),
            })

    # link a paragraph that runs over a page break to its predecessor
    by_block = {s["block_id"]: s["seg_id"] for s in segs}
    for s in segs:
        if s.get("continues") and s.get("continues_from") in by_block:
            s["prev_seg"] = by_block[s["continues_from"]]

    chunks = chunkify(segs, max_chars=int(opts.get("chunk_chars") or 4000))
    stats = {
        "segments": len(segs),
        "pages": len({s["page"] for s in segs}),
        "chars": sum(s["src_chars"] for s in segs),
        "roles": _count(segs, "role"),
        "sections": len({s["section"] for s in segs if s.get("section")}),
        "chunks": len(chunks),
        "continued_segments": sum(1 for s in segs if s.get("prev_seg")),
    }
    return {"segments": segs, "chunks": chunks, "stats": stats,
            "source": {"file": os.path.basename(model["pdf_path"]), "sha256": model["sha256"],
                       "pages": model["n_pages"]}}


def _count(rows: list, key: str) -> dict:
    out = {}
    for r in rows:
        out[r.get(key)] = out.get(r.get(key), 0) + 1
    return out


def chunkify(segs: list, max_chars: int = 4000, context_segs: int = 2) -> list:
    """Group segments into translation batches, each with the previous context."""
    chunks, cur, size = [], [], 0
    for s in segs:
        if cur and size + s["src_chars"] > max_chars:
            chunks.append(cur)
            cur, size = [], 0
        cur.append(s["seg_id"])
        size += s["src_chars"]
    if cur:
        chunks.append(cur)

    by_id = {s["seg_id"]: s for s in segs}
    out = []
    for i, ids in enumerate(chunks, 1):
        first = ids[0]
        idx = next(k for k, s in enumerate(segs) if s["seg_id"] == first)
        ctx = segs[max(0, idx - context_segs):idx]
        out.append({
            "chunk_id": f"C{i:02d}",
            "seg_ids": ids,
            "chars": sum(by_id[x]["src_chars"] for x in ids),
            "prev_context": [{"seg_id": s["seg_id"], "src": s["src"]} for s in ctx],
            "sections": sorted({by_id[x].get("section_title") or "" for x in ids if by_id[x].get("section_title")}),
        })
    return out


def write_ingest(bundle: dict, out_dir: str) -> dict:
    ensure_dir(out_dir)
    ensure_dir(os.path.join(out_dir, "chunks"))
    write_jsonl(os.path.join(out_dir, "segments.jsonl"), bundle["segments"])
    write_json(os.path.join(out_dir, "segments.json"), bundle)
    for ch in bundle["chunks"]:
        payload = {"chunk_id": ch["chunk_id"], "prev_context": ch["prev_context"],
                   "segments": [s for s in bundle["segments"] if s["seg_id"] in set(ch["seg_ids"])]}
        write_json(os.path.join(out_dir, "chunks", f"{ch['chunk_id']}.json"), payload)
    return {"dir": out_dir, "segments": len(bundle["segments"]), "chunks": len(bundle["chunks"])}

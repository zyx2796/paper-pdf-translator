"""Document structure: title block, headings, sections, captions, references.

Structure is recovered from three independent signals and combined, so a single
bad signal cannot silently flatten the hierarchy:

1. font geometry (size relative to the measured body size, weight)
2. numbering patterns ("3.2", "III.", "A.1")
3. the PDF's own outline/TOC when the producer embedded one
"""
from __future__ import annotations

import re

from .util import median

CAPTION_RE = re.compile(
    r"^(fig(?:ure)?\.?|table|algorithm|listing|scheme|chart|exhibit|supplementary\s+fig(?:ure)?\.?)"
    r"\s*([0-9]{1,3}|[IVXLC]{1,5}|[A-Z])(?:\s*[\.:|\u2013\u2014-])?\s*(\S.*)?$",
    re.I,
)
NUM_HEAD_RE = re.compile(r"^(\d{1,2}(?:\.\d{1,2}){0,4})\.?\s+(\S.*)$")
ROMAN_HEAD_RE = re.compile(r"^([IVXLC]{1,6})\.\s+(\S.*)$")
APPENDIX_RE = re.compile(r"^([A-Z](?:\.\d{1,2}){0,3})\.?\s+(\S.*)$")
EQ_NUM_RE = re.compile(r"^\(\s*(\d{1,3}[a-z]?|[A-Z]\d{1,2})\s*\)$")
REF_INDEX_RE = re.compile(r"^\[?(\d{1,3})\]?[\.\)]?\s+")
YEAR_RE = re.compile(r"\((?:19|20)\d{2}[a-z]?\)|(?:19|20)\d{2}\.")

KNOWN_SECTION_WORDS = {
    "abstract": "abstract",
    "introduction": "introduction",
    "related work": "related_work",
    "background": "background",
    "method": "method",
    "methods": "method",
    "methodology": "method",
    "approach": "method",
    "experiments": "experiments",
    "experimental setup": "experiments",
    "results": "results",
    "discussion": "discussion",
    "conclusion": "conclusion",
    "conclusions": "conclusion",
    "references": "references",
    "bibliography": "references",
    "appendix": "appendix",
    "acknowledgments": "acknowledgments",
    "acknowledgements": "acknowledgments",
    "supplementary material": "appendix",
}


FRONT_ROLES = ("title", "authors", "affiliation", "contact")
PURE_NUMBER_RE = re.compile(r"^(\d{1,2}(?:\.\d{1,2}){0,3}|[A-Z](?:\.\d{1,2}){0,3})$")
INSTITUTION_RE = re.compile(
    r"\b(Universit(?:y|ät|y)|Institute|Institut|Department|Dept\.?|Laborator(?:y|ies)|Lab\b|"
    r"College|School of|Faculty|Academy|Research|Inc\.?|Ltd|Corporation|Google|Microsoft|Meta|"
    r"DeepMind|OpenAI|IBM|Nvidia|Amazon|Apple|Baidu|Alibaba|Tencent|Huawei|ByteDance|Samsung)\b")


def sort_key(block: dict) -> tuple:
    return (block.get("page") or 0, block.get("order") or 0)


def dedupe(items: list) -> list:
    """Order-preserving dedupe that also drops a string contained in another."""
    out = []
    for it in items:
        it = (it or "").strip()
        if not it:
            continue
        if any(it == o for o in out):
            continue
        if any(it in o and len(o) > len(it) for o in out):
            continue
        out = [o for o in out if not (o in it and len(it) > len(o))]
        out.append(it)
    return out


def split_names(text: str) -> list:
    """Split a printed author line into individual names.

    Markers (*, †, ‡, superscript digits) are the most reliable separator; a
    comma is the fallback.  Returning an empty list means "one name only".
    """
    cleaned = re.sub(r"\s{2,}", " ", text).strip()
    parts = re.split(r"[∗†‡§¶\*✉]|\s\d(?:,\d)*\s|(?<=\w)\d(?=\s+[A-Z])", cleaned)
    names = [re.sub(r"\s+", " ", p).strip(" ,;") for p in parts]
    names = [n for n in names if 2 <= len(n.split()) <= 6 and sum(c.isalpha() for c in n) >= 4]
    if len(names) >= 2:
        return names
    if "," in cleaned:
        chunks = [c.strip(" ,;") for c in cleaned.split(",")]
        chunks = [c for c in chunks if 2 <= len(c.split()) <= 6 and sum(ch.isalpha() for ch in c) >= 4]
        if len(chunks) >= 2:
            return chunks
    return []


def front_matter(blocks: list, body_size: float) -> dict:
    """Title / author / affiliation block of page 1, merged and role-tagged.

    Without this pass the large-font author lines look exactly like headings,
    which is the most common way a parsed paper ends up with a title split into
    four sibling chapters.
    """
    p1 = sorted([b for b in blocks if b["page"] == 1 and b.get("role") in (None, "body")],
                key=lambda b: b.get("order") or 0)
    if not p1:
        return {"title": None, "removed": []}
    abs_idx = next((i for i, b in enumerate(p1) if re.match(r"^abstract\b", b["text"].strip(), re.I)), None)
    front = p1[:abs_idx] if abs_idx is not None else p1[:8]
    if not front:
        return {"title": None, "removed": []}

    max_size = max(b["size"] for b in front)
    head_candidates = [b for b in front if b["size"] >= max_size - 0.6]
    head_candidates.sort(key=lambda b: b.get("order") or 0)
    first = head_candidates[0]
    run = [first]
    for nxt in head_candidates[1:]:
        prev = run[-1]
        if (nxt.get("order") or 0) == (prev.get("order") or 0) + 1 and nxt["bbox"][1] - prev["bbox"][3] < max_size * 1.6:
            run.append(nxt)
        else:
            break

    title_parts = []
    for b in run:
        title_parts.append(b["text"].strip())
    title = " ".join(title_parts)
    title = re.sub(r"\s+", " ", title).strip()
    removed = []
    for b in run[1:]:
        removed.append(b["id"])
        b["role"] = "merged_into_title"
    first["text"] = title
    first["role"] = "title"
    first["notes"].append("title_assembled_from_%d_blocks" % len(run))
    if len(run) > 1:
        first["bbox"] = [min(b["bbox"][0] for b in run), min(b["bbox"][1] for b in run),
                         max(b["bbox"][2] for b in run), max(b["bbox"][3] for b in run)]

    authors, affils, emails = [], [], []
    after = [b for b in front if sort_key(b) > sort_key(first) and b["id"] not in removed]
    for b in after:
        t = b["text"].strip()
        if not t:
            continue
        if "@" in t:
            b["role"] = "contact"
            emails.extend(re.findall(r"[\w\.\-+]+@[\w\.\-]+", t))
            t = re.sub(r"\S*@\S*", " ", t).strip()
            if len(t) < 4:
                continue
        if INSTITUTION_RE.search(t):
            b["role"] = "affiliation"
            affils.append(re.sub(r"\s{2,}", " ", t))
        elif len(t) < 220:
            b["role"] = "authors"
            names = split_names(t)
            if names:
                authors.extend(names)
            else:
                authors.append(t)
        else:
            b["role"] = "body"
    return {"title": title, "authors": dedupe(authors), "affiliations": dedupe(affils),
            "emails": dedupe(emails), "removed": removed, "title_block": first["id"]}


def merge_orphan_numbers(blocks: list) -> list:
    """Join a section number that the PDF kept on its own line ("3" / "Model")."""
    ordered = sorted(blocks, key=sort_key)
    consumed = set()
    out = []
    for i, b in enumerate(ordered):
        if b["id"] in consumed:
            continue
        t = b["text"].strip()
        if PURE_NUMBER_RE.match(t) and i + 1 < len(ordered):
            nxt = ordered[i + 1]
            if (nxt["page"] == b["page"] and (nxt.get("order") or 0) == (b.get("order") or 0) + 1
                    and nxt.get("role") not in ("table", "figure", "caption", "furniture")
                    and len(nxt["text"]) <= 140
                    and re.match(r"^[A-Z\u4e00-\u9fff]", nxt["text"])):
                gap = nxt["bbox"][1] - b["bbox"][3]
                if -3.0 <= gap <= max(3.2 * max(b["size"], 6.0), 42.0):
                    b["text"] = f"{t} {nxt['text']}"
                    b["bbox"] = [min(b["bbox"][0], nxt["bbox"][0]), min(b["bbox"][1], nxt["bbox"][1]),
                                 max(b["bbox"][2], nxt["bbox"][2]), max(b["bbox"][3], nxt["bbox"][3])]
                    b["size"] = max(b["size"], nxt["size"])
                    b["bold"] = b["bold"] or nxt["bold"]
                    b["n_lines"] = (b.get("n_lines") or 1) + (nxt.get("n_lines") or 1)
                    b["lines"] = (b.get("lines") or []) + (nxt.get("lines") or [])
                    b["notes"].append("merged_orphan_section_number")
                    consumed.add(nxt["id"])
        out.append(b)
    return out


def body_font_profile(all_lines: list) -> dict:
    """Body size and font = the style holding the most non-space characters."""
    size_hist, font_hist = {}, {}
    for ln in all_lines:
        n = len(ln["text"].strip())
        if n == 0:
            continue
        key = round(ln["size"] * 2) / 2
        size_hist[key] = size_hist.get(key, 0) + n
        font_hist[ln["font"]] = font_hist.get(ln["font"], 0) + n
    body_size = max(size_hist.items(), key=lambda kv: kv[1])[0] if size_hist else 10.0
    body_font = max(font_hist.items(), key=lambda kv: kv[1])[0] if font_hist else ""
    return {"body_size": float(body_size), "body_font": body_font,
            "size_histogram": {str(k): v for k, v in sorted(size_hist.items())}}


def strip_numbering(text: str) -> tuple:
    m = NUM_HEAD_RE.match(text)
    if m:
        return m.group(1), m.group(2).strip()
    m = ROMAN_HEAD_RE.match(text)
    if m:
        return m.group(1) + ".", m.group(2).strip()
    return None, text.strip()


def heading_level(block: dict, body_size: float, number: str | None) -> int:
    if number:
        return 1 + number.rstrip(".").count(".")
    size = block["size"]
    if size >= body_size * 1.45:
        return 1
    if size >= body_size * 1.2:
        return 1
    if size >= body_size * 1.08:
        return 2
    return 3


def detect_headings(blocks: list, body_size: float, toc: list) -> list:
    """Tag blocks that look like headings and attach number/level/normalised name."""
    heads = []
    skip = {"caption", "footnote", "reference", "table", "figure", "formula", "furniture",
            "merged_into_title", "figure_label"} | set(FRONT_ROLES)
    for b in blocks:
        if b.get("role") in skip:
            continue
        text = b["text"].strip()
        if not text or len(text) > 180:
            continue
        letters = sum(1 for c in text if c.isalpha())
        if letters < max(2, int(len(text.replace(" ", "")) * 0.45)):
            continue
        first = text.split("\n")[0].strip()
        number, bare = strip_numbering(first)
        low = bare.lower().strip(" .:：")
        known = KNOWN_SECTION_WORDS.get(low)
        big = b["size"] >= body_size * 1.08
        bold_short = bool(b.get("bold")) and len(text) <= 90 and text[-1:] not in ".,;"
        allcaps = text.upper() == text and len(text) <= 80 and any(c.isalpha() for c in text)
        numbered = number is not None and len(bare) <= 90 and not bare.endswith(".")
        ends_clean = text[-1:] not in ".,;:"

        is_head = False
        if known and len(text) <= 60:
            is_head = True
        elif numbered and (big or bold_short or allcaps):
            is_head = True
        elif big and len(text) <= 120 and ends_clean and b.get("n_lines", 1) <= 3:
            is_head = True
        elif allcaps and bold_short and b.get("n_lines", 1) == 1:
            is_head = True
        if not is_head:
            continue

        level = heading_level(b, body_size, number)
        if known:
            level = 1 if known in ("abstract", "references", "appendix", "acknowledgments") else min(level, 3)
        heads.append({
            "block": b["id"],
            "page": b["page"],
            "order": b.get("order"),
            "sort_key": list(sort_key(b)),
            "bbox": b["bbox"],
            "number": number,
            "title": bare,
            "level": int(level),
            "canonical": known,
            "size": b["size"],
        })

    # align with the embedded outline when one exists: trust it for level only
    if toc:
        for h in heads:
            for entry in toc:
                a = entry["title"].strip().lower()
                b_ = h["title"].strip().lower()
                if a and b_ and (a.startswith(b_[:20]) or b_.startswith(a[:20])):
                    h["level"] = max(1, entry["level"])
                    h["toc_confirmed"] = True
                    break
    return heads


def apply_roles(blocks: list, heads: list, body_size: float, page_h: float) -> None:
    by_id = {b["id"]: b for b in blocks}
    for h in heads:
        b = by_id.get(h["block"])
        if b:
            b["role"] = "heading"
            b["level"] = h["level"]
            b["number"] = h["number"]
    for b in blocks:
        if b.get("role"):
            continue
        text = b["text"].strip()
        cm = CAPTION_RE.match(text) if len(text) <= 400 else None
        if cm:
            kind = "figure" if cm.group(1).lower().startswith(("fig", "scheme", "chart", "exhibit", "supp")) else (
                "table" if cm.group(1).lower().startswith("table") else "algorithm")
            b["role"] = "caption"
            b["caption_of"] = kind
            b["label"] = f"{kind.capitalize()} {cm.group(2)}"
            b["label_number"] = cm.group(2)
            continue
        if b["size"] < body_size * 0.92 and b["bbox"][1] > page_h * 0.55 and \
                re.match(r"^[\*\u2020\u2021\u00a7\d]", text):
            b["role"] = "footnote"
            continue
        if EQ_NUM_RE.match(text) and len(text) <= 12:
            b["role"] = "formula_number"
            continue
        if b["size"] < body_size * 0.95 and len(text) < 200 and re.match(r"^\S+@\S+", text):
            b["role"] = "contact"
            continue
        if "role" not in b:
            b["role"] = "body"


def build_sections(blocks: list, heads: list) -> list:
    """Linear section list with a parent pointer and a content range."""
    heads_sorted = sorted(heads, key=lambda h: tuple(h.get("sort_key") or (h["page"], h.get("order") or 0)))
    sections = []
    for h in heads_sorted:
        sections.append({
            "id": f"sec-{len(sections) + 1}",
            "level": h["level"],
            "number": h["number"],
            "title": h["title"],
            "canonical": h.get("canonical"),
            "page": h["page"],
            "bbox": h["bbox"],
            "start_order": h.get("order"),
            "start_sk": list(tuple(h.get("sort_key") or (h["page"], h.get("order") or 0))),
            "parent": None,
            "blocks": [],
        })
    stack = []
    for sec in sections:
        while stack and stack[-1]["level"] >= sec["level"]:
            stack.pop()
        if stack:
            sec["parent"] = stack[-1]["id"]
        stack.append(sec)

    cur = None
    idx = 0
    by_order = sorted(blocks, key=sort_key)
    for b in by_order:
        bsk = list(sort_key(b))
        while idx < len(sections) and sections[idx]["start_sk"] <= bsk:
            cur = sections[idx]
            idx += 1
        if cur is not None and b.get("role") != "heading":
            cur["blocks"].append(b["id"])
            b["section"] = cur["id"]
        elif b.get("role") == "heading":
            b["section"] = cur["id"] if cur else None
    for sec in sections:
        sec["n_blocks"] = len(sec["blocks"])
    return sections


def detect_metadata(blocks: list, body_size: float, front: dict | None = None) -> dict:
    """Best-effort title / author / affiliation block from page 1."""
    p1 = [b for b in blocks if b["page"] == 1]
    meta = {"title": None, "authors": [], "affiliations": [], "emails": [],
            "abstract": None, "keywords": [], "evidence": []}
    if not p1:
        return meta
    title_block = None
    if front and front.get("title"):
        meta["title"] = front["title"]
        meta["authors"] = front.get("authors", [])
        meta["affiliations"] = front.get("affiliations", [])
        meta["emails"] = front.get("emails", [])
        title_block = next((b for b in blocks if b["id"] == front.get("title_block")), None)
        if title_block:
            meta["evidence"].append({"field": "title", "page": 1, "bbox": title_block["bbox"],
                                     "block": title_block["id"]})
    # title: the largest short block in the top third, before any heading numbering
    cands = [b for b in p1 if b["bbox"][1] < 400 and len(b["text"]) <= 300 and b["role"] != "caption"]
    if cands:
        top = max(cands, key=lambda b: (b["size"], -b["bbox"][1]))
        if top["size"] >= body_size * 1.15:
            meta["title"] = top["text"].strip()
            meta["evidence"].append({"field": "title", "page": 1, "bbox": top["bbox"], "block": top["id"]})
            after = [b for b in p1 if b["bbox"][1] > top["bbox"][3] and b["bbox"][1] < top["bbox"][3] + 160]
            for b in after:
                t = b["text"].strip()
                if "@" in t:
                    meta["emails"].extend(re.findall(r"[\w\.\-+]+@[\w\.\-]+", t))
                if re.search(r"\b(University|Institute|Department|Lab|Google|Microsoft|College|School|Inc\.|Research)\b", t, re.I):
                    meta["affiliations"].append(t)
                elif "," in t and len(t) < 200 and not meta["affiliations"]:
                    meta["authors"].append(t)
    abs_head = next((b for b in p1 if b["text"].strip().lower().startswith("abstract") and b["role"] in ("heading", "body")), None)
    if abs_head:
        pool = [b for b in p1 if b["role"] == "body" and b["bbox"][1] > abs_head["bbox"][1]]
        if pool:
            nxt = min(pool, key=lambda b: b["bbox"][1])
            if len(nxt["text"]) > 150:
                meta["abstract"] = {"text": nxt["text"].strip(), "page": 1, "bbox": nxt["bbox"], "block": nxt["id"]}
                meta["evidence"].append({"field": "abstract", "page": 1, "bbox": nxt["bbox"], "block": nxt["id"]})
    kw = next((b for b in p1 if re.match(r"^(keywords?|index terms)\b", b["text"].strip(), re.I)), None)
    if kw:
        meta["keywords"] = [k.strip(" .;") for k in re.split(r"[,;]", kw["text"].split(":", 1)[-1]) if k.strip()]
    return meta


REF_START_RE = re.compile(r"^\s*(?:\[(\d{1,3})\]|(\d{1,3})[\.\)])\s+\S")


def parse_references(blocks: list, sections: list) -> list:
    """Structured reference list with two splitting strategies.

    Numbered bibliographies ("[12] ...") are split at the numbering.  Author-year
    bibliographies carry no marker at all, so entries are split at paragraph
    gaps: the block builder already breaks there, which means one block is one
    entry.  Every entry keeps its own page and bbox either way.
    """
    ref_sec = next((s for s in sections if s.get("canonical") == "references"), None)
    if not ref_sec:
        return []
    pool = [b for b in sorted(blocks, key=sort_key)
            if b.get("section") == ref_sec["id"]
            and b.get("role") not in ("heading", "caption", "furniture", "table", "figure")]
    if not pool:
        return []

    numbered = any(REF_START_RE.match((ln.get("text") or "").strip())
                   for b in pool for ln in (b.get("lines") or []))
    refs = []
    cur = {"texts": [], "bbox": None, "page": None, "lines": 0, "block": None}

    def flush():
        if not cur["texts"]:
            return
        raw = re.sub(r"\s+", " ", " ".join(cur["texts"])).strip()
        if len(raw) < 8:
            cur.update({"texts": [], "bbox": None, "page": None, "lines": 0, "block": None})
            return
        m = re.match(r"^\[?(\d{1,3})\]?[\.\)]?\s+", raw)
        year = YEAR_RE.search(raw)
        refs.append({
            "index": m.group(1) if m else str(len(refs) + 1),
            "raw": raw,
            "year": year.group(0).strip("().") if year else None,
            "page": cur["page"],
            "bbox": cur["bbox"],
            "n_lines": cur["lines"],
            "block": cur["block"],
        })
        cur.update({"texts": [], "bbox": None, "page": None, "lines": 0, "block": None})

    from .util import join_text

    for b in pool:
        b["role"] = "reference"
        lines = b.get("lines") or []
        if not numbered or not lines:
            flush()
            cur["texts"] = [b["text"]]
            cur["bbox"] = b["bbox"]
            cur["page"] = b["page"]
            cur["lines"] = b.get("n_lines") or 1
            cur["block"] = b["id"]
            flush()
            continue
        for ln in lines:
            t = (ln.get("text") or "").strip()
            if not t:
                continue
            if REF_START_RE.match(t):
                flush()
                cur.update({"texts": [t], "bbox": list(ln["bbox"]), "page": b["page"],
                            "lines": 1, "block": b["id"]})
                continue
            if not cur["texts"]:
                cur.update({"texts": [t], "bbox": list(ln["bbox"]), "page": b["page"],
                            "lines": 1, "block": b["id"]})
            else:
                joined, _note = join_text(cur["texts"][-1], t)
                cur["texts"][-1] = joined
                cur["bbox"] = [min(cur["bbox"][0], ln["bbox"][0]), min(cur["bbox"][1], ln["bbox"][1]),
                               max(cur["bbox"][2], ln["bbox"][2]), max(cur["bbox"][3], ln["bbox"][3])]
                cur["lines"] += 1
    flush()
    for i, r in enumerate(refs, 1):
        if not r.get("index"):
            r["index"] = str(i)
    return refs


def merge_split_headings(blocks: list, body_size: float) -> list:
    """Re-join a big title that the PDF broke over several lines.

    "Appendix for "BERT: Pre-training of" / "Deep Bidirectional ..." / "Language
    Understanding"" is one heading printed on three lines; without this pass it
    becomes three sibling chapters.  The merge only runs while the fragment ends
    on a word that cannot end a heading and the next block keeps the same size.
    """
    OPEN_ENDINGS = ("of", "for", "and", "the", "in", "on", "to", "with", "a", "an",
                    "by", "from", "as", "\u201c", '"', ",", "&")
    ordered = sorted(blocks, key=sort_key)
    consumed = set()
    out = []
    i = 0
    while i < len(ordered):
        b = ordered[i]
        i += 1
        if b["id"] in consumed:
            continue
        text = b["text"].strip()
        if b["size"] >= body_size * 1.15 and len(text) <= 160:
            while i < len(ordered):
                nxt = ordered[i]
                words = text.split()
                last_word = words[-1].strip("\u201c\u201d\"'") if words else ""
                nxt_text = nxt["text"].strip()
                same_size = abs(nxt["size"] - b["size"]) <= 0.8
                close = -3.0 <= nxt["bbox"][1] - b["bbox"][3] <= max(2.0 * b["size"], 30.0)
                if (same_size and close and len(nxt_text) <= 160
                        and last_word.lower().rstrip(",;:") in OPEN_ENDINGS
                        and nxt.get("role") not in ("table", "figure", "caption")):
                    b["text"] = f"{text} {nxt_text}"
                    b["bbox"] = [min(b["bbox"][0], nxt["bbox"][0]), min(b["bbox"][1], nxt["bbox"][1]),
                                 max(b["bbox"][2], nxt["bbox"][2]), max(b["bbox"][3], nxt["bbox"][3])]
                    b["n_lines"] = (b.get("n_lines") or 1) + (nxt.get("n_lines") or 1)
                    b["lines"] = (b.get("lines") or []) + (nxt.get("lines") or [])
                    b["notes"].append("merged_split_heading")
                    consumed.add(nxt["id"])
                    text = b["text"].strip()
                    i += 1
                else:
                    break
        out.append(b)
    return out


def absorb_figure_labels(blocks: list, page_sizes: dict) -> list:
    """Take axis/panel labels out of the prose flow.

    A diagram drawn as vectors leaves its labels in the text layer: "x", "weight
    layer", "F(x) relu x".  Read as body text they corrupt the paragraph order,
    so a run of short label-like blocks sitting immediately above a figure caption
    is re-tagged ``figure_label``.  The blocks stay in ``blocks.jsonl`` with their
    bbox; only the reading view skips them.
    """
    caps = [b for b in blocks if b.get("role") == "caption" and b.get("caption_of") == "figure"]
    absorbed = []
    for cap in caps:
        w = page_sizes.get(cap["page"], [612.0, 792.0])[0]
        above = [b for b in blocks
                 if b["page"] == cap["page"] and b.get("role") == "body"
                 and cap["bbox"][1] - 320 < b["bbox"][1] < cap["bbox"][1] - 1]
        above.sort(key=lambda b: b["bbox"][1])
        run = []
        for b in reversed(above):
            t = b["text"].strip()
            if len(t) <= 40 and len(t.split()) <= 6 and not t.endswith((".", "。")):
                run.append(b)
            else:
                break
        if len(run) < 3:
            continue
        xs = [b["bbox"][0] for b in run] + [b["bbox"][2] for b in run]
        if (max(xs) - min(xs)) < w * 0.12:
            continue
        for b in run:
            b["role"] = "figure_label"
            b["notes"].append("label_near_figure_caption")
            absorbed.append(b["id"])
    return absorbed


def link_captions(blocks: list, heads: list) -> list:
    """Attach each caption to the nearest figure/table region on the same page."""
    links = []
    for cap in [b for b in blocks if b["role"] == "caption"]:
        pool = [b for b in blocks if b.get("role") == cap.get("caption_of") and b["page"] == cap["page"]]
        if not pool:
            continue
        target = min(pool, key=lambda b: abs(b["bbox"][1] - cap["bbox"][1]))
        dist = min(abs(target["bbox"][1] - cap["bbox"][3]), abs(cap["bbox"][1] - target["bbox"][3]))
        cap["target"] = target["id"]
        target.setdefault("captions", []).append(cap["id"])
        links.append({"caption": cap["id"], "target": target["id"], "page": cap["page"],
                      "distance_pt": round(dist, 1), "label": cap.get("label")})
    return links

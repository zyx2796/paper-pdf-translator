"""Page-level text extraction with per-line and per-span provenance.

The only hard dependency of the skill lives in this module (PyMuPDF).  Every
later stage works on the plain dictionaries produced here, so a missing table
finder or OCR engine degrades one capability instead of the whole pipeline.
"""
from __future__ import annotations

import re

from .util import bbox_list, bbox_union, median, text_hygiene_flags

try:  # PyMuPDF >= 1.18 exposes both spellings
    import pymupdf as fitz  # type: ignore
except Exception:  # pragma: no cover
    try:
        import fitz  # type: ignore
    except Exception:  # pragma: no cover
        fitz = None


PAGE_NUMBER_RE = re.compile(r"^[\s\-–—\.]*(\d{1,4}|[ivxlcdmIVXLCDM]{1,7})[\s\-–—\.]*$")


class PdfOpenError(RuntimeError):
    pass


def have_core() -> bool:
    return fitz is not None


def open_doc(path: str):
    if fitz is None:
        raise PdfOpenError(
            "PyMuPDF is not importable. Install with: pip install pymupdf "
            "(the skill only needs this single wheel)."
        )
    try:
        doc = fitz.open(path)
    except Exception as exc:  # pragma: no cover - depends on the input file
        raise PdfOpenError(f"cannot open PDF: {exc}") from exc

    notes = []
    if doc.needs_pass:
        # many publisher PDFs are "encrypted" with an empty owner password
        if doc.authenticate(""):
            notes.append("encrypted_empty_user_password_ok")
        else:
            raise PdfOpenError("password protected PDF and no password supplied")
    if getattr(doc, "is_repaired", False):
        notes.append("pdf_repaired_by_parser")
    return doc, notes


def _span_record(span: dict, baseline: float) -> dict:
    size = float(span.get("size", 0.0) or 0.0)
    origin = span.get("origin") or (0.0, 0.0)
    flags = int(span.get("flags", 0) or 0)
    return {
        "text": span.get("text", ""),
        "bbox": bbox_list(span["bbox"]),
        "size": round(size, 2),
        "font": span.get("font", ""),
        "flags": flags,
        "italic": bool(flags & 2),
        "bold": bool(flags & 16),
        "mono": bool(flags & 8),
        "sup": bool(flags & 1),
        "origin_y": round(float(origin[1]), 2),
        "dy": round(float(origin[1]) - baseline, 2),
        "color": span.get("color", 0),
    }


def bold_ratio(recs: list) -> float:
    """Share of characters drawn with a bold font on this line."""
    total = sum(len(r["text"]) for r in recs)
    if not total:
        return 0.0
    bold = sum(len(r["text"]) for r in recs if r["bold"])
    return bold / total


def page_lines(page, pno: int) -> tuple[list, list, list]:
    """Return (lines, image_blocks, drawing_clusters) for one page.

    Lines carry span-level detail: font, size, weight, origin and the vertical
    offset from the line baseline, which is what superscript/subscript recovery
    is built on.
    """
    raw = page.get_text("dict", sort=False)
    lines, images = [], []
    for block in raw.get("blocks", []):
        if block.get("type") == 1:
            images.append({"bbox": bbox_list(block["bbox"]), "width": block.get("width"),
                           "height": block.get("height"), "page": pno})
            continue
        for line in block.get("lines", []):
            spans = line.get("spans", [])
            d = line.get("dir", (1, 0))
            if abs(float(d[0])) > 0.9:
                # producers sometimes emit the spans of one visual line out of
                # x order; sorting them back is what keeps "from" before
                # "Transformers." instead of after it
                xs = [s["bbox"][0] for s in spans]
                if xs != sorted(xs):
                    spans = sorted(spans, key=lambda s: (s["bbox"][0], s["bbox"][1]))
            text = "".join(s.get("text", "") for s in spans)
            if not text.strip():
                continue
            # dominant baseline = the origin shared by most characters
            origins = []
            for s in spans:
                oy = (s.get("origin") or (0, 0))[1]
                origins.extend([oy] * max(1, len(s.get("text", "").strip())))
            baseline = median(origins, float(spans[0]["bbox"][3]))
            recs = [_span_record(s, baseline) for s in spans]
            size = median([r["size"] for r in recs if r["text"].strip()], 10.0)
            bbox = bbox_list(line["bbox"])
            lines.append({
                "page": pno,
                "text": text,
                "bbox": bbox,
                "size": round(size, 2),
                "font": max(recs, key=lambda r: len(r["text"]))["font"] if recs else "",
                "bold": bold_ratio(recs) > 0.6,
                "bold_ratio": round(bold_ratio(recs), 2),
                "italic": any(r["italic"] for r in recs if r["text"].strip()),
                "mono": all(r["mono"] for r in recs if r["text"].strip()) if recs else False,
                "flags": recs[0]["flags"] if recs else 0,
                "dir": [round(float(v), 3) for v in d],
                "rotated": abs(float(d[0])) < 0.9,
                "spans": recs,
                "block_no": block.get("number", -1),
            })

    drawings = []
    try:
        for dr in page.get_drawings():
            drawings.append({"bbox": bbox_list(dr["rect"]), "page": pno})
    except Exception:
        pass
    return lines, images, drawings


def page_words(page, pno: int) -> list:
    """Word boxes, used only for table cell assembly (never for the prose flow)."""
    out = []
    try:
        for w in page.get_text("words"):
            x0, y0, x1, y1, text = w[0], w[1], w[2], w[3], w[4]
            if not text.strip():
                continue
            out.append({"text": text, "bbox": bbox_list([x0, y0, x1, y1]), "page": pno})
    except Exception:
        return []
    return out


def page_text_stats(lines: list) -> dict:
    text = "\n".join(l["text"] for l in lines)
    printable = [ch for ch in text if not ch.isspace()]
    flags = text_hygiene_flags(text)
    bad = flags["replacement_char"] + flags["private_use"] + flags["cid_artefact"]
    return {
        "chars": len(printable),
        "lines": len(lines),
        "unreadable_chars": bad,
        "unreadable_ratio": round(bad / len(printable), 4) if printable else 0.0,
        "hygiene": flags,
    }


def triage_pages(doc, max_pages: int | None = None) -> list:
    """Classify each page before any heavy work: digital / scanned / empty."""
    out = []
    n = doc.page_count if max_pages is None else min(doc.page_count, max_pages)
    for pno in range(n):
        page = doc[pno]
        lines, images, _ = page_lines(page, pno + 1)
        stats = page_text_stats(lines)
        page_area = abs(page.rect.width * page.rect.height) or 1.0
        image_area = sum(
            max(0.0, (b["bbox"][2] - b["bbox"][0]) * (b["bbox"][3] - b["bbox"][1])) for b in images
        )
        if stats["chars"] >= 60:
            kind = "digital"
        elif stats["chars"] > 0 and stats["chars"] < 60 and image_area / page_area > 0.5:
            kind = "scanned_partial"
        elif image_area / page_area > 0.4:
            kind = "scanned"
        elif stats["chars"] == 0:
            kind = "empty_or_image"
        else:
            kind = "sparse"
        out.append({"page": pno + 1, "kind": kind, "stats": stats,
                    "image_coverage": round(image_area / page_area, 3),
                    "images": len(images)})
    return out


def _furniture_key(text: str) -> str:
    key = re.sub(r"\d+", "#", text.strip().lower())
    key = re.sub(r"\s+", " ", key)
    return key[:120]


def detect_furniture(pages_lines: dict, page_heights: dict) -> dict:
    """Find repeated running headers/footers and bare page numbers.

    Returns {page: [ {bbox, text, reason} ]}.  Nothing is deleted from the raw
    extraction; these lines are simply re-tagged as ``furniture`` so the body
    stays clean while the removal stays auditable.
    """
    total = len(pages_lines)
    top_counts, bot_counts = {}, {}
    for pno, lines in pages_lines.items():
        h = page_heights.get(pno, 792.0)
        for ln in lines:
            b = ln["bbox"]
            if b[3] <= h * 0.10:
                top_counts[_furniture_key(ln["text"])] = top_counts.get(_furniture_key(ln["text"]), 0) + 1
            elif b[1] >= h * 0.90:
                bot_counts[_furniture_key(ln["text"])] = bot_counts.get(_furniture_key(ln["text"]), 0) + 1

    need = max(2, int(round(total * 0.3)))
    repeated_top = {k for k, v in top_counts.items() if v >= need and _furniture_key(k)}
    repeated_bot = {k for k, v in bot_counts.items() if v >= need and _furniture_key(k)}

    out = {pno: [] for pno in pages_lines}
    for pno, lines in pages_lines.items():
        h = page_heights.get(pno, 792.0)
        for ln in lines:
            b = ln["bbox"]
            key = _furniture_key(ln["text"])
            in_top = b[3] <= h * 0.095
            in_bot = b[1] >= h * 0.905
            reason = None
            if in_top and key in repeated_top:
                reason = "running_header_repeated"
            elif in_bot and key in repeated_bot:
                reason = "running_footer_repeated"
            elif (in_top or in_bot) and PAGE_NUMBER_RE.match(ln["text"]):
                reason = "page_number"
            if reason:
                out[pno].append({"bbox": b, "text": ln["text"], "reason": reason})
    return out


BULLET_RE = re.compile(r"^\s*(?:[•●○◦▪▫‣∙·\-\u2013\u2014\*]|\(?\d{1,2}[\.\)]|[a-z][\.\)])\s+\S")
NUMBERED_HEAD_RE = re.compile(r"^(\d{1,2}(?:\.\d{1,2}){0,4})\.?\s*$")
HEAD_WORD_RE = re.compile(
    r"^(abstract|introduction|related work|background|method(?:s|ology)?|approach|"
    r"experiments?|results?|discussion|conclusions?|references|bibliography|"
    r"appendix|acknowledg(?:e)?ments?|supplementary)\b",
    re.I,
)


def build_blocks(lines: list, cols: list, pno: int, body_size: float, exclude: list) -> list:
    """Group lines into paragraph-like blocks, column aware.

    Two lines are joined into one block only when they sit in the same column,
    follow each other closely, and no geometry change (size, indent, bullet)
    suggests a paragraph boundary.  Lines inside table/figure regions are
    dropped here and re-attached as dedicated blocks later.
    """
    def in_excluded(bbox):
        for ex in exclude:
            if (min(bbox[2], ex[2]) - max(bbox[0], ex[0]) > 1.0
                    and min(bbox[3], ex[3]) - max(bbox[1], ex[1]) > 1.0):
                return True
        return False

    usable = [l for l in lines if not l["rotated"] and not in_excluded(l["bbox"])]
    for ln in usable:
        ln["col"] = column_of(ln["bbox"], cols)

    # right text edge per column: a "full" line reaches it, which is what makes
    # an indented first line and a paragraph-final sentence detectable at all
    col_right = {}
    for c in cols:
        xs = sorted(l["bbox"][2] for l in usable if l["col"] == c["index"])
        col_right[c["index"]] = xs[int(len(xs) * 0.95)] if xs else c["x1"]

    # within a column, order by quantised baseline then x: fragments of one
    # visual line share a baseline bucket even when their y differs by <1pt
    usable.sort(key=lambda l: (l["col"], round(l["bbox"][1] / 2.0), l["bbox"][0], l["bbox"][1]))
    blocks = []
    cur = None
    for ln in usable:
        size = ln["size"]
        head_like = size >= body_size * 1.06 or (ln["bold"] and size >= body_size * 0.98)
        if cur is None:
            cur = new_block(ln, pno)
            blocks.append(cur)
            continue
        prev = cur
        gap = ln["bbox"][1] - prev["bbox"][3]
        lh = max(1.0, median([p["bbox"][3] - p["bbox"][1] for p in prev["lines"]]))
        same_style = abs(size - prev["size"]) <= max(0.6, body_size * 0.06)
        x0s = [p["bbox"][0] for p in prev["lines"]]
        base_x = median(x0s, prev["lines"][0]["bbox"][0])
        indent = ln["bbox"][0] - base_x
        right_edge = col_right.get(prev["col"], prev["bbox"][2])
        prev_full = prev["lines"][-1]["bbox"][2] >= right_edge - max(2.5 * size, 7.0)
        prev_ends = prev["lines"][-1]["text"].rstrip()[-1:] or ""

        split = False
        same_baseline = abs(ln["bbox"][1] - prev["lines"][0]["bbox"][1]) < max(1.5, size * 0.35)
        if ln["col"] != prev["col"]:
            split = True
        elif same_baseline and not BULLET_RE.match(ln["text"]):
            # "1" + "Introduction", "Figure" + "3:" - one visual line split in two
            split = False
        elif gap > lh * 0.95:
            split = True
        elif not same_style:
            split = True
        elif prev.get("head") or head_like:
            split = True
        elif BULLET_RE.match(ln["text"]) and not BULLET_RE.match(prev["text"]):
            split = True
        elif indent > max(0.75 * size, 3.0) and prev_full:
            split = True
        elif prev_ends in ".!?:" and prev_full and re.match(r"^[A-Z\u4e00-\u9fff]", ln["text"]):
            split = True
        elif ln["bbox"][1] < prev["lines"][-1]["bbox"][3] - lh * 0.6:
            split = True

        if split:
            cur = new_block(ln, pno)
            blocks.append(cur)
        else:
            add_line(cur, ln)
    for b in blocks:
        finalize_block(b, body_size)
    blocks = [b for b in blocks if b["text"].strip()]
    return blocks


def new_block(ln: dict, pno: int) -> dict:
    return {
        "page": pno,
        "col": ln.get("col", 0),
        "bbox": list(ln["bbox"]),
        "lines": [ln],
        "size": ln["size"],
        "font": ln["font"],
        "bold": ln["bold"],
        "italic": ln["italic"],
        "mono": ln["mono"],
        "x_start": ln["bbox"][0],
        "text": "",
        "notes": [],
        "head": False,
    }


def add_line(block: dict, ln: dict) -> None:
    block["lines"].append(ln)
    block["bbox"] = bbox_union(block["bbox"], ln["bbox"])
    block["bold"] = block["bold"] and ln["bold"]
    block["italic"] = block["italic"] or ln["italic"]


def finalize_block(block: dict, body_size: float) -> None:
    """Fold the line list into paragraph text, tracking every join decision."""
    from .util import join_text

    parts = []
    for i, ln in enumerate(block["lines"]):
        if i == 0:
            parts.append(ln["text"].strip())
            continue
        text, note = join_text(parts[-1], ln["text"].strip())
        parts[-1] = text
        if note:
            block["notes"].append(note)
    text = " ".join(p for p in parts if p).strip()
    text = re.sub(r"[ \t]{2,}", " ", text)
    block["text"] = text
    block["n_lines"] = len(block["lines"])
    block["x_start"] = block["lines"][0]["bbox"][0]
    block["size"] = round(median([l["size"] for l in block["lines"]], body_size), 2)
    block["head"] = (
        len(block["lines"]) <= 3
        and block["size"] >= body_size * 1.06
        and len(text) <= 140
    )
    block["bbox"] = bbox_list(block["bbox"])


def column_of(bbox, cols: list) -> int:
    """Assign a bbox to the column that holds most of its text width."""
    if not cols:
        return 0
    best, best_cov = 0, -1.0
    for c in cols:
        cov = min(bbox[2], c["x1"]) - max(bbox[0], c["x0"])
        if cov > best_cov:
            best, best_cov = c["index"], cov
    if best_cov <= 0:
        # falls entirely between columns: nearest by centre distance
        cx = (bbox[0] + bbox[2]) / 2.0
        best = min(cols, key=lambda c: abs(cx - (c["x0"] + c["x1"]) / 2.0))["index"]
    return best

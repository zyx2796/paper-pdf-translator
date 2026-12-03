"""Column / gutter detection and reading-order reconstruction.

The order is XY-cut flavoured but column-first: a page is split into vertical
columns at detected gutters, full-width elements (titles, wide tables, figures)
cut the page into horizontal bands, and within a band columns are read
left-to-right, top-to-bottom.  That is the rule that keeps two-column papers
from being read across the gutter line by line.
"""
from __future__ import annotations

from .util import median


def body_region(lines: list, page_h: float) -> tuple:
    """Vertical extent that actually holds body text (furniture already gone)."""
    if not lines:
        return 0.0, page_h
    tops = sorted(l["bbox"][1] for l in lines)
    bots = sorted(l["bbox"][3] for l in lines)
    top = tops[max(0, int(len(tops) * 0.02))]
    bot = bots[min(len(bots) - 1, int(len(bots) * 0.98))]
    return float(top), float(bot)


def detect_columns(lines: list, page_w: float, page_h: float) -> tuple:
    """Return (columns, gutters, diagnostics)."""
    diag = {"method": "x-occupancy", "gutter_candidates": [], "rejected": []}
    if not lines:
        return [{"index": 0, "x0": 0.0, "x1": page_w, "width": page_w}], [], diag

    top, bot = body_region(lines, page_h)
    step = 2.0
    bins = int(page_w / step) + 2
    occ = [0] * bins
    row_cov = []          # covered bins per sampled row, for gutter continuity
    rows = 0
    y = top
    while y <= bot:
        rows += 1
        cov = set()
        for ln in lines:
            b = ln["bbox"]
            if b[1] <= y <= b[3]:
                i0 = max(0, int(b[0] / step))
                i1 = min(bins - 1, int(b[2] / step))
                for i in range(i0, i1 + 1):
                    occ[i] += 1
                    cov.add(i)
        row_cov.append(cov)
        y += 6.0
    rows = max(rows, 1)
    ratio = [c / rows for c in occ]

    def longest_clear_run(i: int, j: int) -> int:
        """Longest run of consecutive rows where the strip [i, j) is untouched."""
        best = cur = 0
        for cov in row_cov:
            if cov.isdisjoint(range(i, j)):
                cur += 1
                best = max(best, cur)
            else:
                cur = 0
        return best

    lo = int(page_w * 0.13 / step)
    hi = int(page_w * 0.87 / step)
    gutters = []
    # a real gutter is crossed only by a title, a wide float or a running banner,
    # so allow up to 12% of sampled rows to cover it
    empty_threshold = 0.12
    min_continuity = 0.5 * rows
    i = lo
    while i < hi:
        if ratio[i] < empty_threshold:
            j = i
            while j < hi and ratio[j] < empty_threshold:
                j += 1
            width = (j - i) * step
            run = longest_clear_run(i, j)
            diag["gutter_candidates"].append({"x": round(i * step, 1), "width": round(width, 2),
                                              "coverage": round(max(ratio[i:j] or [0]), 3),
                                              "clear_run_rows": run})
            # a strip that is only empty inside a table is not a column gutter:
            # the gap has to hold for most of the page height, continuously
            if width >= max(5.0, page_w * 0.012) and run >= min_continuity:
                gutters.append({"x0": i * step, "x1": j * step, "width": round(width, 2),
                                "clear_run": run})
            i = j
        else:
            i += 1

    def column_stats(x0, x1):
        """Characters and long lines that sit fully inside a column slice.

        A paper column carries sentences.  A strip that only holds short labels
        ("3x3, 64", "x3") is a figure's legend, not a column, and must not split
        the page.
        """
        chars = 0
        long_lines = 0
        for ln in lines:
            b = ln["bbox"]
            if b[0] >= x0 - 1 and b[2] <= x1 + 1:
                t = ln["text"].strip()
                chars += len(t)
                if len(t) > 30:
                    long_lines += 1
        return chars, long_lines

    # build columns, dropping boundaries that create a near-empty column
    bounds = [0.0] + [(g["x0"] + g["x1"]) / 2.0 for g in gutters] + [page_w]
    cols = []
    total_chars = max(1, sum(len(l["text"].strip()) for l in lines))
    for k in range(len(bounds) - 1):
        x0, x1 = bounds[k], bounds[k + 1]
        chars, long_lines = column_stats(x0, x1)
        share = chars / total_chars
        if len(bounds) > 2 and (share < 0.06 or long_lines == 0):
            diag["rejected"].append({"x0": round(x0, 1), "x1": round(x1, 1),
                                     "char_share": round(share, 3), "long_lines": long_lines})
            continue
        cols.append({"x0": round(x0, 1), "x1": round(x1, 1),
                     "width": round(x1 - x0, 1), "char_share": round(share, 3)})

    if len(cols) > 1 and diag["rejected"]:
        # a rejected slice has to be folded back into its neighbour
        cols = _rebuild_without_rejected(cols, diag["rejected"], page_w)

    for idx, c in enumerate(cols):
        c["index"] = idx
    diag["n_columns"] = len(cols)
    # text margins, useful for indent heuristics downstream
    diag["left_margin"] = round(min(l["bbox"][0] for l in lines), 1)
    diag["right_edge"] = round(max(l["bbox"][2] for l in lines), 1)
    return cols, gutters, diag


def _rebuild_without_rejected(cols: list, rejected: list, page_w: float) -> list:
    """Merge column slices that were split out of the same text block."""
    merged = [dict(c) for c in cols]
    for rej in rejected:
        best, best_ov = None, -1
        for c in merged:
            ov = min(c["x1"], rej["x1"]) - max(c["x0"], rej["x0"])
            if ov > best_ov:
                best, best_ov = c, ov
        if best is not None:
            best["x0"] = min(best["x0"], rej["x0"])
            best["x1"] = max(best["x1"], rej["x1"])
            best["width"] = round(best["x1"] - best["x0"], 1)
    merged.sort(key=lambda c: c["x0"])
    return merged


def is_spanning(bbox, gutters: list, col_width: float) -> bool:
    """True when a block reaches across a gutter (title, wide table, figure)."""
    if not gutters:
        return False
    width = bbox[2] - bbox[0]
    if width < col_width * 1.25:
        return False
    for g in gutters:
        if bbox[0] < g["x0"] - 1.5 and bbox[2] > g["x1"] + 1.5:
            return True
    return False


def build_bands(blocks: list, gutters: list, col_width: float, page_h: float) -> list:
    """Split the page into horizontal bands at every full-width element.

    Returns bands as list of dicts: {index, y0, y1, spanning_block_ids}.
    """
    span = [b for b in blocks if is_spanning(b["bbox"], gutters, col_width)]
    span.sort(key=lambda b: (b["bbox"][1], b["bbox"][0]))
    bands = []
    y = 0.0
    for sb in span:
        y0, y1 = sb["bbox"][1], sb["bbox"][3]
        if y1 <= y:
            # nested/overlapping spanning element: keep it in the current band
            if bands:
                bands[-1]["spanning_block_ids"].append(sb["id"])
            continue
        if y0 > y + 2.0:
            bands.append({"y0": round(y, 1), "y1": round(y0, 1), "spanning_block_ids": []})
        bands.append({"y0": round(y0, 1), "y1": round(y1, 1), "spanning_block_ids": [sb["id"]]})
        y = y1
    if y < page_h - 1.0:
        bands.append({"y0": round(y, 1), "y1": round(page_h, 1), "spanning_block_ids": []})
    if not bands:
        bands = [{"y0": 0.0, "y1": round(page_h, 1), "spanning_block_ids": []}]
    for i, b in enumerate(bands):
        b["index"] = i
    return bands


def assign_and_order(blocks: list, bands: list) -> list:
    """Give every block a (band, column, y) sort key and a global reading index."""
    by_id = {b["id"]: b for b in blocks}
    placed = set()
    for band in bands:
        for bid in band["spanning_block_ids"]:
            b = by_id.get(bid)
            if not b:
                continue
            b["band"] = band["index"]
            b["order_key"] = (band["index"], -1, b["bbox"][1], b["bbox"][0])
            b["spanning"] = True
            placed.add(bid)
    for b in blocks:
        if b["id"] in placed:
            continue
        cy = (b["bbox"][1] + b["bbox"][3]) / 2.0
        band_idx, matched = None, None
        for band in bands:
            if band["y0"] - 1.0 <= cy <= band["y1"] + 1.0:
                band_idx, matched = band["index"], band
                break
        if matched is None:
            band_idx = min(bands, key=lambda x: abs(cy - (x["y0"] + x["y1"]) / 2.0))["index"]
        b["band"] = band_idx
        b["order_key"] = (band_idx, b.get("col", 0), b["bbox"][1], b["bbox"][0])
        b.setdefault("spanning", False)
    ordered = sorted(blocks, key=lambda b: b["order_key"])
    for i, b in enumerate(ordered):
        b["order"] = i
    return ordered


def flow_top(lines: list, cols: list, step: float = 6.0) -> float:
    """y where the page's column flow really begins.

    Above it sits front matter (title, author row, banner) that is laid out
    across the full width even on a two-column page; treating those lines as
    column content is what makes an author list read out of order.
    """
    if len(cols) < 2 or not lines:
        return 0.0
    from .extract import column_of

    rows = {}
    for ln in lines:
        c = column_of(ln["bbox"], cols)
        for yy in range(int(ln["bbox"][1] // step), int(ln["bbox"][3] // step) + 1):
            rows.setdefault(yy, set()).add(c)
    run = 0
    for yy in sorted(rows):
        if len(rows[yy]) >= 2:
            run += 1
        else:
            run = 0
        if run >= 8:
            return max(0.0, (yy - 7) * step)
    return 0.0

def order_warnings(ordered: list, cols: list, gutters: list) -> list:
    """Cheap structural checks on the produced order (used by the QA stage)."""
    warns = []
    prev = None
    for b in ordered:
        if prev is not None:
            if (prev["band"] == b["band"] and not b["spanning"] and not prev["spanning"]
                    and b["col"] < prev["col"] and b["bbox"][1] < prev["bbox"][3] - 4):
                warns.append({
                    "type": "order_column_backjump",
                    "page": b["page"],
                    "detail": f"block {b['id']} reads back into column {b['col']} after column {prev['col']}",
                })
        prev = b
    for b in ordered:
        if b["spanning"] or len(cols) < 2:
            continue
        if b.get("col", 0) < 0 or b.get("front_matter"):
            continue
        for g in gutters:
            if b["bbox"][0] < g["x0"] - 1.0 and b["bbox"][2] > g["x1"] + 1.0:
                warns.append({
                    "type": "block_crosses_gutter",
                    "page": b["page"],
                    "block": b["id"],
                    "detail": "text block overlaps a column gutter without being tagged full-width",
                })
    return warns

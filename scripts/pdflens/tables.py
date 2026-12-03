"""Table detection, grid reconstruction and merge-aware export.

Primary path uses the PDF core library's table finder; a ruling-line fallback
covers builds where that API is unavailable.  Either way a table is emitted as
(row, col) grid + HTML with rowspan/colspan + Markdown, and every cell keeps its
page and bbox so a reviewer can point at the original rectangle.
"""
from __future__ import annotations

import html
import re

from .util import bbox_list, median


def _clean_cell(v) -> str:
    if v is None:
        return ""
    s = str(v)
    s = s.replace("\r", " ")
    s = re.sub(r"[ \t]+", " ", s)
    return s.strip()


def _grid_to_md(grid: list, header_rows: int = 1) -> str:
    if not grid:
        return ""
    ncols = max(len(r) for r in grid)
    rows = [[(c or "").replace("|", "\\|").replace("\n", " ") for c in r] + [""] * (ncols - len(r)) for r in grid]
    out = ["| " + " | ".join(rows[0]) + " |", "|" + "|".join([" --- "] * ncols) + "|"]
    for r in rows[1:]:
        out.append("| " + " | ".join(r) + " |")
    return "\n".join(out)


def _grid_to_html(grid: list, spans: dict, header_rows: int = 1) -> str:
    """spans: {(r,c): [rowspan, colspan]} for anchor cells only."""
    if not grid:
        return ""
    nrows, ncols = len(grid), max(len(r) for r in grid)
    covered = set()
    parts = ["<table>"]
    for r in range(nrows):
        if r < header_rows:
            parts.append("<thead>")
        elif r == header_rows:
            parts.append("<tbody>")
        parts.append("<tr>")
        for c in range(ncols):
            if (r, c) in covered:
                continue
            rs, cs = spans.get((r, c), [1, 1])
            val = grid[r][c] if c < len(grid[r]) else ""
            cell = f'<td rowspan="{rs}" colspan="{cs}">{html.escape(val)}</td>' if (rs > 1 or cs > 1) \
                else f"<td>{html.escape(val)}</td>"
            if r < header_rows:
                cell = cell.replace("<td", "<th").replace("</td>", "</th>")
            parts.append(cell)
            for dr in range(rs):
                for dc in range(cs):
                    if dr or dc:
                        covered.add((r + dr, c + dc))
        parts.append("</tr>")
        if r == header_rows - 1:
            parts.append("</thead>")
    if header_rows == 0:
        parts.append("<tbody>")
    parts.append("</tbody></table>")
    return "".join(parts)


def _merge_spans(cells: list, nrows: int, ncols: int) -> tuple:
    """Derive rowspan/colspan from repeated cell rectangles."""
    if not cells:
        return {}, {}
    keymap = {}
    for idx, rect in enumerate(cells):
        if rect is None:
            continue
        r, c = divmod(idx, ncols)
        key = tuple(round(float(v), 1) for v in rect)
        keymap.setdefault(key, []).append((r, c))
    spans, owner = {}, {}
    for key, group in keymap.items():
        if len(group) == 1:
            r, c = group[0]
            spans[(r, c)] = [1, 1]
            owner[(r, c)] = (r, c)
            continue
        rows = sorted({g[0] for g in group})
        cols = sorted({g[1] for g in group})
        r0, c0 = rows[0], cols[0]
        rs, cs = len(rows), len(cols)
        if rs * cs != len(group):  # not a clean rectangle - treat as separate cells
            for g in group:
                spans[g] = [1, 1]
                owner[g] = g
            continue
        spans[(r0, c0)] = [rs, cs]
        for g in group:
            owner[g] = (r0, c0)
    return spans, owner


def _tables_via_finder(page, pno: int) -> list:
    """Try the ruling-line strategy first, then the whitespace strategy.

    Booktabs-style tables (top/mid/bottom rule only) have no internal grid, so
    the default line-based finder misses them entirely; the text strategy
    recovers their rows from the whitespace structure instead.
    """
    out = []
    for strategy in ("lines", "text"):
        try:
            finder = page.find_tables(strategy=strategy)
        except TypeError:
            try:
                finder = page.find_tables()
            except Exception:
                return out
        except Exception:
            continue
        tables_here = getattr(finder, "tables", []) or []
        if not tables_here:
            continue
        for t in tables_here:
            rec = _table_record(t, pno, strategy)
            if rec:
                out.append(rec)
        if out:
            break
    return out


def _table_record(t, pno: int, strategy: str):
    try:
        data = t.extract()
    except Exception:
        return None
    if not data:
        return None
    grid = [[_clean_cell(c) for c in row] for row in data]
    ncols = max(len(r) for r in grid)
    for r in grid:
        r.extend([""] * (ncols - len(r)))
    try:
        nrows = int(t.row_count)
    except Exception:
        nrows = len(grid)
    cells = list(getattr(t, "cells", []) or [])
    spans, owner = _merge_spans(cells, nrows, ncols) if cells else ({}, {})
    header_rows = 1
    try:
        hdr = getattr(t, "header", None)
        if hdr is not None and getattr(hdr, "external", False) is False:
            header_rows = len(getattr(hdr, "names", []) or []) or 1
            header_rows = max(0, min(header_rows, len(grid)))
    except Exception:
        pass
    cell_boxes = []
    for idx, rect in enumerate(cells):
        if rect is None:
            continue
        r, c = divmod(idx, ncols)
        if owner.get((r, c)) != (r, c):
            continue
        cell_boxes.append({"row": r, "col": c,
                           "bbox": bbox_list(rect),
                           "rowspan": spans[(r, c)][0], "colspan": spans[(r, c)][1],
                           "text": grid[r][c] if r < len(grid) and c < len(grid[r]) else ""})
    row_boxes = []
    try:
        row_boxes = [bbox_list(r.bbox) for r in getattr(t, "rows", [])]
    except Exception:
        row_boxes = []
    return {
        "page": pno,
        "bbox": bbox_list(t.bbox),
        "row_bboxes": row_boxes,
        "n_rows": len(grid),
        "n_cols": ncols,
        "header_rows": header_rows,
        "grid": grid,
        "spans": {f"{k[0]},{k[1]}": v for k, v in spans.items() if v != [1, 1]},
        "cells": cell_boxes,
        "markdown": _grid_to_md(grid, header_rows),
        "html": _grid_to_html(grid, spans, header_rows),
        "method": f"find_tables:{strategy}",
    }


def _scan_columns(cells: list, x0: float, x1: float, min_gap: float = 5.0) -> list:
    """Column separators = vertical strips that no cell covers."""
    if not cells:
        return [(x0, x1)]
    step = 1.0
    n = int((x1 - x0) / step) + 2
    cover = [0] * n
    for b in cells:
        i0 = max(0, int((b[0] - x0) / step))
        i1 = min(n - 1, int((b[2] - x0) / step))
        for i in range(i0, i1 + 1):
            cover[i] += 1
    runs, i = [], 0
    while i < n:
        if cover[i] == 0:
            j = i
            while j < n and cover[j] == 0:
                j += 1
            if (j - i) * step >= min_gap:
                runs.append((x0 + i * step, x0 + j * step))
            i = j
        else:
            i += 1
    bounds = [x0]
    for a, b in runs:
        bounds.append((a + b) / 2.0)
    bounds.append(x1)
    return [(bounds[k], bounds[k + 1]) for k in range(len(bounds) - 1)
            if bounds[k + 1] - bounds[k] > 1.0]


def tables_via_hrules(page, pno: int, lines: list, words: list | None = None) -> list:
    """Booktabs tables: horizontal rules only, columns from whitespace.

    Scientific tables very often carry three rules and nothing else, so neither
    a line-grid finder nor a whitespace finder alone reconstructs them.  The
    rules give the row extent, the whitespace between them gives the columns,
    and each visual text row inside the band becomes one grid row.
    """
    hs, vs = _ruling_lines(page)
    if len(hs) < 2:
        return []
    rules = sorted({(y, x0, x1) for y, x0, x1 in hs if (x1 - x0) >= 90})
    if not rules:
        return []
    groups, cur = [], [rules[0]]
    for r in rules[1:]:
        if r[0] - cur[-1][0] <= 210 and min(r[2], cur[-1][2]) - max(r[1], cur[-1][1]) > 0.6 * (r[2] - r[1]):
            cur.append(r)
        else:
            groups.append(cur)
            cur = [r]
    groups.append(cur)

    out = []
    for grp in groups:
        if len(grp) < 2:
            continue
        y0, y1 = grp[0][0], grp[-1][0]
        if y1 - y0 < 12:
            continue
        x0 = min(g[1] for g in grp)
        x1 = max(g[2] for g in grp)
        pool = words if words else lines
        inside = [l for l in pool
                  if y0 + 1.0 < (l["bbox"][1] + l["bbox"][3]) / 2 < y1 - 0.5
                  and l["bbox"][0] >= x0 - 6 and l["bbox"][2] <= x1 + 6]
        if len(inside) < 3:
            continue
        hgt = sorted((l["bbox"][3] - l["bbox"][1]) for l in inside)
        min_gap = max(4.0, hgt[len(hgt) // 2] * 0.55) if words else 5.0
        cols = _scan_columns([l["bbox"] for l in inside], x0, x1, min_gap)
        if len(cols) < 2:
            continue
        # rows: consecutive baselines
        inside.sort(key=lambda l: ((l["bbox"][1] + l["bbox"][3]) / 2, l["bbox"][0]))
        rows, cur_row = [], [inside[0]]
        for l in inside[1:]:
            if (l["bbox"][1] + l["bbox"][3]) / 2 - (cur_row[-1]["bbox"][1] + cur_row[-1]["bbox"][3]) / 2 > 4.0:
                rows.append(cur_row)
                cur_row = [l]
            else:
                cur_row.append(l)
        rows.append(cur_row)
        grid = []
        for row in rows:
            cells = [""] * len(cols)
            for l in row:
                cx = (l["bbox"][0] + l["bbox"][2]) / 2.0
                idx = next((k for k, (a, b) in enumerate(cols) if a <= cx <= b), len(cols) - 1)
                cells[idx] = (cells[idx] + " " + l["text"].strip()).strip()
            grid.append(cells)
        if len(grid) < 2:
            continue
        out.append({
            "page": pno,
            "bbox": bbox_list([x0, y0, x1, y1]),
            "row_bboxes": [],
            "n_rows": len(grid),
            "n_cols": len(cols),
            "header_rows": 1,
            "grid": grid,
            "spans": {},
            "cells": [],
            "markdown": _grid_to_md(grid, 1),
            "html": _grid_to_html(grid, {}, 1),
            "method": "h_rules_whitespace",
            "quality": "row boundaries from rules, columns from whitespace; merged cells not recovered",
        })
    return out


def _ruling_lines(page) -> tuple:
    hs, vs = [], []
    try:
        drawings = page.get_drawings()
    except Exception:
        return hs, vs
    for d in drawings:
        r = d["rect"]
        w, h = r.width, r.height
        if h <= 1.6 and w >= 12:
            hs.append((round(r.y0, 1), round(r.x0, 1), round(r.x1, 1)))
        elif w <= 1.6 and h >= 6:
            vs.append((round(r.x0, 1), round(r.y0, 1), round(r.y1, 1)))
    return hs, vs


def _tables_via_rules(page, pno: int, lines: list) -> list:
    """Fallback: reconstruct a grid from ruling lines and clip text into cells."""
    hs, vs = _ruling_lines(page)
    if len(hs) < 2 or len(vs) < 2:
        return []
    hs = sorted(set(hs))
    vs = sorted(set(v[0] for v in vs))
    # group long horizontal rules into table bands
    rows_y = sorted({y for y, _, _ in hs})
    bands, cur = [], [rows_y[0]]
    for y in rows_y[1:]:
        if y - cur[-1] <= 3.0:
            cur.append(y)
        else:
            bands.append(cur)
            cur = [y]
    bands.append(cur)
    out = []
    for band in bands:
        if len(band) < 3:
            continue
        y0, y1 = band[0], band[-1]
        inside = [l for l in lines if l["bbox"][1] >= y0 - 2 and l["bbox"][3] <= y1 + 2]
        if len(inside) < 2:
            continue
        xs = [x for x in vs if any(l["bbox"][0] - 4 <= x <= l["bbox"][2] + 4 for l in inside)]
        xs = sorted(set([min(l["bbox"][0] for l in inside)] + xs + [max(l["bbox"][2] for l in inside)]))
        if len(xs) < 2:
            continue
        grid = []
        for ry in range(len(band) - 1):
            row = []
            for cx in range(len(xs) - 1):
                cell_txt = [l["text"].strip() for l in inside
                            if band[ry] - 1 <= (l["bbox"][1] + l["bbox"][3]) / 2 <= band[ry + 1] + 1
                            and xs[cx] - 2 <= (l["bbox"][0] + l["bbox"][2]) / 2 <= xs[cx + 1] + 2]
                row.append(" ".join(cell_txt))
            if any(row):
                grid.append(row)
        if len(grid) < 2:
            continue
        ncols = len(grid[0])
        out.append({
            "page": pno,
            "bbox": bbox_list([min(xs), y0, max(xs), y1]),
            "n_rows": len(grid), "n_cols": ncols, "header_rows": 1,
            "grid": grid, "spans": {}, "cells": [],
            "markdown": _grid_to_md(grid, 1),
            "html": _grid_to_html(grid, {}, 1),
            "method": "ruling_lines",
            "quality": "cells are clipped from ruled rectangles; merged cells are not recovered",
        })
    return out


def trim_prose_rows(t: dict) -> dict:
    """Drop full-width prose rows that the whitespace strategy glued to a table.

    The text strategy tends to return the whole text column as a 1-cell-wide
    grid, with the real table buried inside.  Rows that carry a single long
    sentence are prose, not data; removing them recovers the table and the row
    bboxes stay available as evidence.
    """
    grid = t.get("grid") or []
    if len(grid) < 4:
        return t
    keep, dropped_idx = [], []
    for i, row in enumerate(grid):
        non_empty = [c for c in row if c.strip()]
        if len(non_empty) <= 1 and sum(len(c) for c in non_empty) > 45:
            dropped_idx.append(i)
        else:
            keep.append(row)
    if not dropped_idx or len(keep) < 3:
        return t
    t["grid"] = keep
    t["n_rows"] = len(keep)
    t["markdown"] = _grid_to_md(keep, t.get("header_rows", 1))
    t["html"] = _grid_to_html(keep, {}, t.get("header_rows", 1))
    rb = t.get("row_bboxes") or []
    kept_boxes = [rb[i] for i in range(len(rb)) if i not in set(dropped_idx)]
    if kept_boxes:
        t["bbox"] = [min(b[0] for b in kept_boxes), min(b[1] for b in kept_boxes),
                     max(b[2] for b in kept_boxes), max(b[3] for b in kept_boxes)]
    t.setdefault("notes", []).append(f"trimmed_prose_rows:{len(dropped_idx)}")
    t["text_chars"] = sum(len(c) for r in keep for c in r)
    return t


def plausible_table(t: dict, figure_boxes: list | None = None,
                    page_w: float = 612.0, page_h: float = 792.0) -> tuple:
    """Reject grids that are really figures, formulas or scattered label text.

    Vector-heavy figures (diagrams, masks, token strips) are the main source of
    false positives: the line finder sees their borders as a grid.  Two guards
    are applied - geometric overlap with a figure region, and cell statistics.
    """
    if t["n_rows"] < 2 or t["n_cols"] < 2:
        return False, "too_small"
    # a grid that covers most of the page is the page, not a table: the
    # whitespace strategy happily returns one for any dense text block
    b = t["bbox"]
    area_ratio = ((b[2] - b[0]) * (b[3] - b[1])) / max(1.0, page_w * page_h)
    if area_ratio > 0.5:
        return False, f"covers_page({area_ratio:.2f})"
    if "text" in t.get("method", ""):
        if t["n_rows"] > 24:
            return False, f"text_strategy_row_explosion({t['n_rows']})"
        if t["n_rows"] < 3:
            return False, "text_strategy_too_few_rows"
    cells = [c for row in t["grid"] for c in row]
    non_empty = [c for c in cells if c.strip()]
    if len(non_empty) < 4:
        return False, "too_few_filled_cells"
    fill = len(non_empty) / max(1, len(cells))
    if fill < 0.3:
        return False, f"sparse_grid({fill:.2f})"
    # every other row empty = paragraph text chopped into columns, not a table
    empty_rows = sum(1 for row in t["grid"] if not any((c or "").strip() for c in row))
    if t["n_rows"] and empty_rows / t["n_rows"] > 0.34:
        return False, f"empty_rows({empty_rows}/{t['n_rows']})"
    lens = sorted(len(c) for c in non_empty)
    med = lens[len(lens) // 2]
    if med <= 2 and len(non_empty) > 8:
        return False, f"fragmented_cells(median_len={med})"
    # a grid whose cells are sentences is a text column, not a table
    if med > 45:
        return False, f"prose_cells(median_len={med})"
    if sum(1 for c in non_empty if len(c) == 1) / len(non_empty) > 0.55:
        return False, "single_character_cells"
    total = sum(len(c) for c in non_empty)
    if total < 20:
        return False, "too_little_text"
    if figure_boxes:
        area = max(1.0, (t["bbox"][2] - t["bbox"][0]) * (t["bbox"][3] - t["bbox"][1]))
        for fb in figure_boxes:
            w = min(t["bbox"][2], fb[2]) - max(t["bbox"][0], fb[0])
            h = min(t["bbox"][3], fb[3]) - max(t["bbox"][1], fb[1])
            if w > 0 and h > 0 and (w * h) / area > 0.35:
                return False, "overlaps_figure_region"
    return True, "ok"


def detect_page_tables(page, pno: int, lines: list) -> list:
    tables = _tables_via_finder(page, pno)
    if not tables:
        tables = _tables_via_rules(page, pno, lines)
    for t in tables:
        t["id"] = f"tbl-{pno}-{len(tables)}-{abs(hash(t['bbox'][0])) % 9999}"
        t["text_chars"] = sum(len(c) for r in t["grid"] for c in r)
        # duplicated cells from merges inflate the loop count; recompute cleanly
        t["text_chars"] = sum(len(c) for r in t["grid"] for c in r)
        empty = sum(1 for r in t["grid"] for c in r if not c)
        t["empty_cell_ratio"] = round(empty / max(1, sum(len(r) for r in t["grid"])), 3)
    return tables


def merge_cross_page(tables: list) -> list:
    """Stitch a table that continues on the next page into one record."""
    links = []
    by_page = {}
    for t in tables:
        by_page.setdefault(t["page"], []).append(t)
    for pno in sorted(by_page):
        nxt = by_page.get(pno + 1)
        if not nxt:
            continue
        last = by_page[pno][-1]
        first = min(nxt, key=lambda t: t["bbox"][1])
        if last.get("merged_into"):
            continue
        if last["n_cols"] != first["n_cols"]:
            continue
        # continuation signature: previous table sits low, next one sits high
        if last["bbox"][3] < 600 or first["bbox"][1] > 220:
            continue
        last["grid"].extend(first["grid"])
        last["n_rows"] = len(last["grid"])
        last["markdown"] = _grid_to_md(last["grid"], last.get("header_rows", 1))
        last["html"] = _grid_to_html(last["grid"], {}, last.get("header_rows", 1))
        last["continued_on_pages"] = [pno + 1]
        first["merged_into"] = last["id"]
        links.append({"merged": last["id"], "absorbed": first["id"], "pages": [pno, pno + 1]})
    return [t for t in tables if not t.get("merged_into")]


def tables_quality(tables: list) -> dict:
    if not tables:
        return {"n_tables": 0, "n_cells": 0, "n_merged": 0}
    n_cells = sum(len(t["cells"]) or (t["n_rows"] * t["n_cols"]) for t in tables)
    return {
        "n_tables": len(tables),
        "n_cells": n_cells,
        "n_merged": sum(len(t.get("spans", {})) for t in tables),
        "methods": sorted({t["method"] for t in tables}),
        "mean_fill_ratio": round(1 - median([t["empty_cell_ratio"] for t in tables], 0), 3),
    }

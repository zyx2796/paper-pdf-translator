"""Orchestration: PDF in, provenance-carrying document model out."""
from __future__ import annotations

import os
import re
import time

from . import extract, figures, formulas, layout, ocr, structure, tables
from .util import (bbox_area, bbox_intersect, bbox_union, ensure_dir, median,
                   now_iso, sha256_file)


def _dedupe_lines(lines: list, page_h: float) -> list:
    """Drop exact duplicate lines emitted twice by damaged content streams."""
    seen = set()
    out = []
    for ln in lines:
        key = (ln["text"].strip(), tuple(round(v, 1) for v in ln["bbox"]))
        if key in seen:
            continue
        seen.add(key)
        out.append(ln)
    return out


def parse_page(doc, pno: int, body_size: float, furniture: list) -> dict:
    page = doc[pno - 1]
    pw, ph = float(page.rect.width), float(page.rect.height)
    lines, images, drawings = extract.page_lines(page, pno)
    lines = _dedupe_lines(lines, ph)

    furn_boxes = [f["bbox"] for f in furniture]
    body_lines, furn_lines = [], []
    for ln in lines:
        if any(bbox_intersect(ln["bbox"], fb) > 0.5 * max(1.0, bbox_area(ln["bbox"])) for fb in furn_boxes):
            furn_lines.append(ln)
        else:
            body_lines.append(ln)

    stats = extract.page_text_stats(body_lines)
    # figures first: a vector-heavy diagram also looks like a grid to the table
    # finder, so the figure regions must exist before tables are validated
    page_figs = figures.detect_figures(page, pno, images, drawings, pw, ph, body_lines)
    fig_boxes = [f["bbox"] for f in page_figs]

    words = extract.page_words(page, pno)
    raw_tables = tables.detect_page_tables(page, pno, body_lines)
    # booktabs tables (rules but no grid) are invisible to the line finder and
    # turn into prose for the whitespace finder; rebuild them from the rules
    if not raw_tables:
        raw_tables = tables.tables_via_hrules(page, pno, body_lines, words)
    elif not any(tables.plausible_table(t, fig_boxes, pw, ph)[0] for t in raw_tables):
        raw_tables = tables.tables_via_hrules(page, pno, body_lines, words) or raw_tables
    page_tables, rejected = [], []
    for t in raw_tables:
        ok, why = tables.plausible_table(t, fig_boxes, pw, ph)
        if not ok and why.startswith(("covers_page", "text_strategy_row")):
            # the whitespace strategy returned a whole text column: strip the
            # prose rows and re-test, otherwise a booktabs table inside the
            # column is lost together with the column
            t = tables.trim_prose_rows(t)
            ok, why2 = tables.plausible_table(t, fig_boxes, pw, ph)
            why = why2 if ok else f"{why};after_trim:{why2}"
        if ok:
            page_tables.append(t)
        else:
            rejected.append({"page": pno, "bbox": t["bbox"], "reason": why,
                             "grid": [t["n_rows"], t["n_cols"]], "method": t["method"]})
    for i, t in enumerate(page_tables):
        t.setdefault("id", f"tbl-{pno}-{i + 1}")
        t.setdefault("text_chars", sum(len(c) for r in t["grid"] for c in r))
        cells = [c for r in t["grid"] for c in r]
        t.setdefault("empty_cell_ratio",
                     round(sum(1 for c in cells if not c) / max(1, len(cells)), 3))
    tbl_boxes = [t["bbox"] for t in page_tables]

    exclude = tbl_boxes + fig_boxes
    chars_in_figures = sum(len(l["text"]) for l in body_lines
                           if any(fb[0] - 1 <= l["bbox"][0] and l["bbox"][2] <= fb[2] + 1 and
                                  fb[1] - 1 <= l["bbox"][1] and l["bbox"][3] <= fb[3] + 1
                                  for fb in fig_boxes))
    cols, gutters, col_diag = layout.detect_columns(body_lines, pw, ph)
    blocks = extract.build_blocks(body_lines, cols, pno, body_size, exclude)

    for i, b in enumerate(blocks):
        b["id"] = f"p{pno}-b{i + 1:02d}"
        b["confidence"] = 1.0 if stats["unreadable_ratio"] < 0.005 else 0.7

    # on a page that is mostly one big figure, big text is an axis label or a
    # panel title, not a chapter heading
    fig_area = sum(max(0.0, (f["bbox"][2] - f["bbox"][0]) * (f["bbox"][3] - f["bbox"][1]))
                   for f in page_figs) / max(1.0, pw * ph)
    if fig_area > 0.35:
        for b in blocks:
            if b["size"] >= body_size * 1.08 and len(b["text"]) <= 120:
                b["role"] = "figure_label"
                b["notes"].append(f"figure_label_on_figure_page({fig_area:.2f})")

    # front matter above the column flow is full width even on a 2-column page
    ftop = layout.flow_top(body_lines, cols)
    for b in blocks:
        if ftop and b["bbox"][3] <= ftop + 2.0:
            b["col"] = -1
            b["front_matter"] = True

    # structural elements behave like blocks so ordering/captions work uniformly
    for t in page_tables:
        blocks.append({
            "id": f"p{pno}-{t['id']}", "page": pno, "bbox": t["bbox"],
            "text": t["markdown"], "lines": [], "size": 0.0, "n_lines": 0,
            "role": "table", "col": 0, "band": 0, "spanning": True,
            "notes": [f"table_{t['method']}"], "confidence": 1.0, "table_id": t["id"],
            "grid": t["grid"], "n_rows": t["n_rows"], "n_cols": t["n_cols"],
        })
    for f in page_figs:
        blocks.append({
            "id": f"p{pno}-{f['id']}", "page": pno, "bbox": f["bbox"],
            "text": "", "lines": [], "size": 0.0, "n_lines": 0,
            "role": "figure", "col": 0, "band": 0, "spanning": True,
            "notes": [f"figure_{f['source']}"], "confidence": 1.0, "figure_id": f["id"],
            "png": f.get("png"),
        })
    for ln in furn_lines:
        blocks.append({
            "id": f"p{pno}-f{len([b for b in blocks if b.get('role') == 'furniture']) + 1}",
            "page": pno, "bbox": ln["bbox"], "text": ln["text"], "lines": [ln],
            "size": ln["size"], "n_lines": 1, "role": "furniture", "col": 0,
            "band": 0, "spanning": False, "notes": ["excluded_from_body"],
            "confidence": 1.0,
        })

    col_width = max((c["width"] for c in cols), default=pw)
    bands = layout.build_bands(blocks, gutters, col_width, ph)
    ordered = layout.assign_and_order(blocks, bands)

    return {
        "page": pno,
        "size": [round(pw, 1), round(ph, 1)],
        "rotation": page.rotation,
        "columns": cols,
        "gutters": gutters,
        "column_diagnostics": col_diag,
        "bands": [{"index": b["index"], "y0": b["y0"], "y1": b["y1"]} for b in bands],
        "stats": stats,
        "blocks": ordered,
        "tables": page_tables,
        "figures": page_figs,
        "rejected_tables": rejected,
        "n_furniture": len(furn_lines),
        "chars_in_figure_regions": chars_in_figures,
        "excluded_regions": exclude,
    }


def link_cross_page(blocks: list) -> int:
    """Mark paragraphs that visibly continue onto the next page."""
    n = 0
    ordered = sorted(blocks, key=lambda b: (b["page"], b.get("order") or 0))
    for i in range(len(ordered) - 1):
        a, b = ordered[i], ordered[i + 1]
        if b["page"] != a["page"] + 1 or a["role"] != "body" or b["role"] != "body":
            continue
        if a["text"].rstrip()[-1:] in ".!?;:" or not a["text"].strip():
            continue
        if re.match(r"^[a-z\u4e00-\u9fff]", b["text"].lstrip()):
            b["continues_from"] = a["id"]
            b["notes"].append("continued_from_previous_page")
            n += 1
    return n


def run(pdf_path: str, out_dir: str, opts: dict | None = None) -> dict:
    opts = opts or {}
    log = []
    t0 = time.time()
    started_at = now_iso()

    def say(msg):
        log.append(f"[{time.strftime('%H:%M:%S')}] {msg}")

    ensure_dir(out_dir)
    doc, open_notes = extract.open_doc(pdf_path)
    say(f"opened {os.path.basename(pdf_path)}: {doc.page_count} pages, notes={open_notes}")

    page_cap = int(opts.get("max_pages") or 0)
    n_pages = doc.page_count if not page_cap else min(doc.page_count, page_cap)
    if page_cap and n_pages < doc.page_count:
        say(f"page cap applied: {n_pages}/{doc.page_count}")

    triage = extract.triage_pages(doc, n_pages)
    say("triage: " + ", ".join(f"p{t['page']}={t['kind']}" for t in triage))

    # one extraction pass, reused by furniture detection and the main loop
    raw_lines, page_h = {}, {}
    for pno in range(1, n_pages + 1):
        page = doc[pno - 1]
        lines, _imgs, _dr = extract.page_lines(page, pno)
        raw_lines[pno] = _dedupe_lines(lines, float(page.rect.height))
        page_h[pno] = float(page.rect.height)

    furniture = extract.detect_furniture(raw_lines, page_h)
    n_furn = sum(len(v) for v in furniture.values())
    say(f"furniture candidates: {n_furn} lines across {n_pages} pages")

    all_lines = [l for pno in raw_lines for l in raw_lines[pno]]
    profile = structure.body_font_profile(all_lines)
    body_size = profile["body_size"]
    say(f"body style: size={body_size} font={profile['body_font']}")

    pages = []
    scanned_pages = []
    for pno in range(1, n_pages + 1):
        kind = next(t["kind"] for t in triage if t["page"] == pno)
        if kind in ("scanned", "scanned_partial", "empty_or_image"):
            res = ocr.ocr_page(doc[pno - 1], pno, os.path.join(out_dir, "ocr"), opts.get("ocr_lang", "eng"))
            scanned_pages.append({"page": pno, "kind": kind, "ocr": {k: v for k, v in res.items() if k != "word_boxes"}})
            if res.get("status") == "ok":
                blocks = ocr.ocr_lines_to_blocks(res["text"], pno, doc[pno - 1].rect.width,
                                                 doc[pno - 1].rect.height, res.get("confidence"))
                for b in blocks:
                    b["order"] = len(blocks)
                pages.append({
                    "page": pno, "size": [round(doc[pno - 1].rect.width, 1), round(doc[pno - 1].rect.height, 1)],
                    "rotation": doc[pno - 1].rotation, "columns": [{"index": 0, "x0": 0, "x1": doc[pno - 1].rect.width,
                                                                   "width": doc[pno - 1].rect.width, "char_share": 1.0}],
                    "gutters": [], "column_diagnostics": {"method": "ocr-no-geometry"}, "bands": [],
                    "stats": extract.page_text_stats([]), "blocks": blocks, "tables": [], "figures": [],
                    "n_furniture": 0, "excluded_regions": [], "source": "ocr",
                })
                say(f"page {pno}: OCR via {res['method']} ({len(blocks)} pseudo-blocks)")
            else:
                say(f"page {pno}: {kind}, OCR unavailable ({res.get('reason')})")
            continue
        pm = parse_page(doc, pno, body_size, furniture[pno])
        pages.append(pm)
        say(f"page {pno}: cols={len(pm['columns'])} blocks={len([b for b in pm['blocks'] if b.get('role') != 'furniture'])} tables={len(pm['tables'])} figures={len(pm['figures'])}")

    blocks = [b for pm in pages for b in pm["blocks"]]
    tables_all = [t for pm in pages for t in pm["tables"]]
    figures_all = [f for pm in pages for f in pm["figures"]]
    tables_all = tables.merge_cross_page(tables_all)

    blocks.sort(key=lambda b: (b["page"], b.get("order") or 0))
    for i, b in enumerate(blocks):
        b["global_order"] = i

    # ---- structure passes -------------------------------------------------
    structure.apply_roles(blocks, [], body_size, page_h.get(1, 792.0))
    front = structure.front_matter(blocks, body_size)
    if front.get("removed"):
        blocks = [b for b in blocks if b.get("role") != "merged_into_title"]
        say(f"title assembled from {len(front['removed']) + 1} lines")
    blocks = structure.merge_orphan_numbers(blocks)
    blocks = structure.merge_split_headings(blocks, body_size)
    blocks.sort(key=structure.sort_key)
    for i, b in enumerate(blocks):
        b["global_order"] = i

    toc = doc.get_toc(simple=True) if hasattr(doc, "get_toc") else []
    toc = [{"level": int(l), "title": t, "page": p} for l, t, p in toc if t]
    heads = structure.detect_headings(blocks, body_size, toc)
    by_id = {b["id"]: b for b in blocks}
    for h in heads:
        b = by_id.get(h["block"])
        if b:
            b["role"] = "heading"
            b["level"] = h["level"]
            b["number"] = h["number"]
    sections = structure.build_sections(blocks, heads)
    say(f"sections: {len(sections)} (toc entries: {len(toc)})")

    page_sizes = {p["page"]: p["size"] for p in pages}
    label_ids = structure.absorb_figure_labels(blocks, page_sizes)
    if label_ids:
        say(f"figure labels moved out of the prose flow: {len(label_ids)}")
    refs = structure.parse_references(blocks, sections)
    meta = structure.detect_metadata(blocks, body_size, front=front)
    if front.get("title"):
        meta["title"] = front["title"]
    eqs = formulas.detect_formulas(blocks, body_size, page_h.get(1, 612.0))
    inline = formulas.inline_math_spans(blocks, body_size)
    cap_links = structure.link_captions(blocks, heads)
    n_cont = link_cross_page(blocks)
    say(f"refs={len(refs)} formulas={len(eqs)} captions_linked={len(cap_links)} continued={n_cont}")

    figures.render_figures(doc, figures_all, os.path.join(out_dir, "figures"), dpi=int(opts.get("figure_dpi", 170)))
    formulas.render_formula_crops(doc, eqs, os.path.join(out_dir, "formulas"))

    elapsed = round(time.time() - t0, 2)
    say(f"done in {elapsed}s")
    total_pages = doc.page_count
    doc.close()

    return {
        "pdf_path": pdf_path,
        "sha256": sha256_file(pdf_path),
        "pages": pages,
        "blocks": blocks,
        "tables": tables_all,
        "figures": figures_all,
        "formulas": eqs,
        "inline_math": inline,
        "sections": sections,
        "headings": heads,
        "references": refs,
        "metadata": meta,
        "toc": toc,
        "triage": triage,
        "scanned_pages": scanned_pages,
        "caption_links": cap_links,
        "profile": profile,
        "furniture": {p: v for p, v in furniture.items() if v},
        "open_notes": open_notes,
        "log": log,
        "elapsed_s": elapsed,
        "n_pages": n_pages,
        "total_pages": total_pages,
        "page_cap_applied": n_pages < total_pages,
        "started_at": started_at,
        "_page_lines": raw_lines,
        "_out_dir": out_dir,
    }

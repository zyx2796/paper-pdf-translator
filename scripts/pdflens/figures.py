"""Figure region recovery: raster images plus vector-drawing clusters.

A "figure" here is a rectangular region that holds no running text: either an
embedded image, or a dense cluster of vector paths (plots drawn by the PDF
producer).  Each region is cropped to PNG so a reviewer can compare it against
the page without opening the PDF.
"""
from __future__ import annotations

import os

from .util import bbox_area, bbox_intersect, bbox_list, bbox_union, ensure_dir, iou


def _cluster_rects(rects: list, gap: float = 9.0) -> list:
    """Single-linkage clustering of rectangles that sit close together."""
    clusters = []
    for r in rects:
        placed = False
        for cl in clusters:
            b = cl["bbox"]
            if (min(b[2], r[2]) - max(b[0], r[0]) > -gap) and (min(b[3], r[3]) - max(b[1], r[1]) > -gap):
                cl["rects"].append(r)
                cl["bbox"] = bbox_union(cl["bbox"], r)
                placed = True
                break
        if not placed:
            clusters.append({"bbox": list(r), "rects": [r]})
    # second pass: merge clusters that now touch
    changed = True
    while changed:
        changed = False
        for i in range(len(clusters)):
            for j in range(i + 1, len(clusters)):
                a, b = clusters[i]["bbox"], clusters[j]["bbox"]
                if (min(a[2], b[2]) - max(a[0], b[0]) > -gap) and (min(a[3], b[3]) - max(a[1], b[1]) > -gap):
                    clusters[i]["rects"].extend(clusters[j]["rects"])
                    clusters[i]["bbox"] = bbox_union(a, b)
                    clusters.pop(j)
                    changed = True
                    break
            if changed:
                break
    return clusters


def detect_figures(page, pno: int, images: list, drawings: list, page_w: float, page_h: float,
                   text_lines: list) -> list:
    fig_rects = [im["bbox"] for im in images if bbox_area(im["bbox"]) > 0.004 * page_w * page_h]
    draw_rects = []
    for d in drawings:
        b = d["bbox"]
        w, h = b[2] - b[0], b[3] - b[1]
        if h <= 1.8 or w <= 1.8:          # rules / underlines
            continue
        if bbox_area(b) < 200:
            continue
        draw_rects.append(b)

    regions = []
    for c in _cluster_rects(fig_rects, gap=6.0):
        regions.append({"bbox": c["bbox"], "source": "image", "n_parts": len(c["rects"])})
    for c in _cluster_rects(draw_rects, gap=7.0):
        if len(c["rects"]) < 3 and bbox_area(c["bbox"]) < 0.02 * page_w * page_h:
            continue
        regions.append({"bbox": c["bbox"], "source": "vector", "n_parts": len(c["rects"])})

    # merge image and vector regions that overlap substantially (axes + paths)
    merged = []
    for r in regions:
        hit = None
        for m in merged:
            if iou(r["bbox"], m["bbox"]) > 0.25 or bbox_intersect(r["bbox"], m["bbox"]) > 0.6 * bbox_area(r["bbox"]):
                hit = m
                break
        if hit:
            hit["bbox"] = bbox_union(hit["bbox"], r["bbox"])
            hit["n_parts"] += r["n_parts"]
            hit["source"] = hit["source"] + "+" + r["source"] if r["source"] not in hit["source"] else hit["source"]
        else:
            merged.append(dict(r))

    # a panel that sits inside a larger region is part of that figure
    keep = []
    for r in merged:
        inside_other = any(o is not r and bbox_intersect(r["bbox"], o["bbox"]) > 0.85 * bbox_area(r["bbox"])
                           for o in merged)
        if not inside_other:
            keep.append(r)
    merged = keep

    out = []
    for r in merged:
        b = r["bbox"]
        if bbox_area(b) < 0.015 * page_w * page_h:
            continue
        # a region that is mostly text is not a figure
        covered = 0.0
        for ln in text_lines:
            covered += bbox_intersect(ln["bbox"], b)
        if covered > 0.55 * bbox_area(b):
            continue
        out.append({
            "id": f"fig-{pno}-{len(out) + 1}",
            "page": pno,
            "bbox": bbox_list(b),
            "source": r["source"],
            "n_parts": r["n_parts"],
            "area_ratio": round(bbox_area(b) / (page_w * page_h), 4),
            "captions": [],
        })
    return out


def render_figures(doc, figures: list, out_dir: str, dpi: int = 170) -> None:
    ensure_dir(out_dir)
    for f in figures:
        page = doc[f["page"] - 1]
        b = f["bbox"]
        clip = None
        try:
            import pymupdf as fitz
        except Exception:
            try:
                import fitz  # type: ignore
            except Exception:
                fitz = None
        if fitz is None:
            f["png"] = None
            f["render_error"] = "no renderer"
            continue
        clip = fitz.Rect(max(0, b[0] - 2), max(0, b[1] - 2), min(page.rect.width, b[2] + 2), min(page.rect.height, b[3] + 2))
        path = os.path.join(out_dir, f"{f['id']}.png")
        try:
            pix = page.get_pixmap(clip=clip, dpi=dpi, alpha=False)
            pix.save(path)
            f["png"] = path
            f["png_size"] = [pix.width, pix.height]
        except Exception as exc:  # pragma: no cover
            f["png"] = None
            f["render_error"] = str(exc)

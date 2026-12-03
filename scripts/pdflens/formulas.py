"""Display-equation detection and superscript/subscript recovery.

Fidelity rule for this module: the raw characters are never rewritten.  A
formula keeps ``raw`` exactly as extracted plus the printed line breaks, and
gains a second ``linear`` field where vertical offsets are encoded as
``^{...}`` / ``_{...}``.  A fraction or a radical cannot be flattened into one
line without losing structure, so the region is also cropped to PNG: the honest
artifact is "here is the region, here is the text, here is what it looks like".
"""
from __future__ import annotations

import os
import re

from .util import bbox_list, ensure_dir

MATH_FONT_HINTS = ("cmmi", "cmsy", "cmex", "cmr", "msam", "msbm", "stix", "math",
                   "symbol", "mtmi", "mtsyn", "euclid", "latinmodern-math", "cambria math")
MATH_CHARS = set("=+−-×·÷±∓≈≠≤≥<>≪≫∼∝∞∂∇∫∮∑∏√∈∉⊂⊃⊆⊇∪∩∀∃→←↔⇒⇔∧∨¬⊕⊗⊙∥⊥")
GREEK = set("αβγδεζηθικλμνξοπρστυφχψωΓΔΘΛΞΠΣΦΨΩϵϑϕϖ")
EQ_NUM_TAIL = re.compile(r"\((\d{1,3}[a-z]?|[A-Z]\d{1,2})\)\s*$")
PROSE_WORDS = {"the", "of", "and", "is", "are", "was", "were", "we", "that", "this",
               "with", "for", "in", "on", "by", "an", "as", "to", "when", "which",
               "it", "its", "be", "from", "not", "has", "have", "at", "or", "if"}
SKIP_ROLES = ("caption", "heading", "table", "reference", "footnote",
              "figure", "furniture", "figure_label")


def _span_math_score(spans: list) -> float:
    text = "".join(s["text"] for s in spans)
    if not text:
        return 0.0
    letters = [c for c in text if not c.isspace()]
    if not letters:
        return 0.0
    math_font = sum(len(s["text"]) for s in spans if any(h in s["font"].lower() for h in MATH_FONT_HINTS))
    math_char = sum(1 for c in letters if c in MATH_CHARS or c in GREEK)
    italic = sum(len(s["text"]) for s in spans if s["italic"])
    n = len(letters)
    return (math_font / n) * 1.4 + (math_char / n) * 2.0 + (italic / n) * 0.4


def _linear(spans: list, base_size: float) -> tuple:
    """Encode vertical offsets of spans as sub/superscript notation."""
    out = []
    cur_level = 0
    buf = []
    for s in spans:
        t = s["text"]
        if not t.strip():
            if out and not out[-1].endswith(" "):
                out.append(" ")
            continue
        rel = s.get("dy", 0.0)
        size = s["size"] or base_size
        level = 0
        if rel <= -max(0.18 * size, 1.0) or s.get("sup"):
            level = 1
        elif rel >= max(0.10 * size, 0.8) and size < base_size * 0.95:
            level = -1
        if level != cur_level:
            if buf:
                out.append(_wrap("".join(buf), cur_level))
                buf = []
            cur_level = level
        buf.append(t)
    if buf:
        out.append(_wrap("".join(buf), cur_level))
    return "".join(out), cur_level


def _wrap(text: str, level: int) -> str:
    text = text.replace("{", "\\{").replace("}", "\\}")
    if level == 1:
        return "^{" + text + "}"
    if level == -1:
        return "_{" + text + "}"
    return text


def _block_lines(block: dict) -> list:
    return [ln for ln in (block.get("lines") or []) if (ln.get("text") or "").strip()]


def _score_block(block: dict) -> float:
    spans = [s for ln in _block_lines(block) for s in ln.get("spans", []) if s["text"].strip()]
    return _span_math_score(spans) if spans else 0.0


def _region_groups(blocks: list) -> list:
    """Cluster the blocks that plausibly belong to one display equation.

    Seeds are mathematical blocks or blocks carrying an "(N)" tag; seeds grow by
    proximity so numerator, denominator, radical and equation number land in one
    region instead of four.
    """
    seeds = []
    for b in blocks:
        if b.get("role") in SKIP_ROLES or not _block_lines(b):
            continue
        sc = _score_block(b)
        if sc >= 0.55 or (EQ_NUM_TAIL.search((b.get("text") or "").strip()) and sc >= 0.2):
            seeds.append((b, sc))
    used, groups = set(), []
    for b, sc in seeds:
        if b["id"] in used:
            continue
        grp = [(b, sc)]
        used.add(b["id"])
        changed = True
        while changed:
            changed = False
            y0 = min(g[0]["bbox"][1] for g in grp)
            y1 = max(g[0]["bbox"][3] for g in grp)
            x0 = min(g[0]["bbox"][0] for g in grp)
            x1 = max(g[0]["bbox"][2] for g in grp)
            for other, osc in seeds:
                if other["id"] in used or other["page"] != b["page"]:
                    continue
                ob = other["bbox"]
                vgap = max(ob[1] - y1, y0 - ob[3], 0.0)
                hnear = min(ob[2], x1) - max(ob[0], x0) > -30
                if vgap <= 18.0 and hnear:
                    grp.append((other, osc))
                    used.add(other["id"])
                    changed = True
        groups.append(grp)
    return groups


def detect_formulas(blocks: list, body_size: float, page_w: float) -> list:
    """Display equations as regions: printed lines, best-effort linear form, crop."""
    formulas = []
    by_page = {}
    for b in blocks:
        by_page.setdefault(b["page"], []).append(b)
    for grp in _region_groups(blocks):
        page = grp[0][0]["page"]
        y0 = min(g[0]["bbox"][1] for g in grp) - 1.5
        y1 = max(g[0]["bbox"][3] for g in grp) + 1.5
        x0 = min(g[0]["bbox"][0] for g in grp) - 2
        x1 = max(g[0]["bbox"][2] for g in grp) + 2
        lines = []
        for b in by_page[page]:
            bb = b["bbox"]
            if bb[1] >= y0 - 6 and bb[3] <= y1 + 6 and bb[2] >= x0 - 6 and bb[0] <= x1 + 6:
                lines.extend(_block_lines(b))
        if not lines:
            continue
        lines.sort(key=lambda l: (round(l["bbox"][1] / 2.0), l["bbox"][0]))
        raw_lines = [l["text"].strip() for l in lines]
        joined = " ".join(raw_lines)
        if not joined.strip() or len(joined) > 600 or len(raw_lines) > 12:
            continue
        score = _span_math_score([s for l in lines for s in l.get("spans", []) if s["text"].strip()])
        number = None
        for t in raw_lines:
            m = EQ_NUM_TAIL.search(t)
            if m:
                number = m.group(1)
        has_ops = any(c in joined for c in MATH_CHARS)
        if not has_ops and not number:
            continue
        # a real display equation either carries a tag, is set in a math font, or
        # is a centred operator-dense line; italic prose must not qualify
        span_text = [s for l in lines for s in l.get("spans", []) if s["text"].strip()]
        total_chars = sum(len(s["text"]) for s in span_text) or 1
        math_font_ratio = sum(len(s["text"]) for s in span_text
                              if any(h in s["font"].lower() for h in MATH_FONT_HINTS)) / total_chars
        centred = abs(((min(l["bbox"][0] for l in lines) + max(l["bbox"][2] for l in lines)) / 2)
                      - page_w / 2) < page_w * 0.14
        prose_words = [w for w in re.findall(r"[A-Za-z]{2,}", joined.lower()) if w in PROSE_WORDS]
        if number:
            if score < 0.4:
                continue
        elif not (score >= 0.7 and (math_font_ratio > 0.25 or centred)):
            continue
        # a sentence that happens to contain symbols is not an equation: real
        # display math has almost no function words in it
        if not number and len(prose_words) >= 3:
            continue
        bbox = [round(min(l["bbox"][0] for l in lines), 2), round(y0, 2),
                round(max(l["bbox"][2] for l in lines), 2), round(y1, 2)]
        linear_lines = []
        for l in lines:
            lin, _lvl = _linear([s for s in l.get("spans", []) if s["text"].strip()], body_size)
            linear_lines.append(lin)
        fid = f"eq-{page}-{len(formulas) + 1}"
        for k, (b, _sc) in enumerate(grp):
            b["role"] = "formula" if k == 0 else "formula_part"
            b["formula_id"] = fid
        grp[0][0]["formula_number"] = number
        formulas.append({
            "id": fid,
            "page": page,
            "bbox": bbox,
            "blocks": [b["id"] for b, _ in grp],
            "number": number,
            "raw": " \u23ce ".join(raw_lines),
            "raw_lines": raw_lines,
            "linear": " \u23ce ".join(linear_lines),
            "math_score": round(score, 2),
            "n_lines": len(raw_lines),
            "multiline": len(raw_lines) > 1,
            "greek_chars": sorted({c for c in joined if c in GREEK}),
            "confidence": "high" if (number and len(raw_lines) == 1) else (
                "medium" if score >= 0.8 and len(raw_lines) <= 3 else "low"),
            "note": "a fraction or radical cannot be linearised without losing structure: printed line "
                    "breaks are kept (\u23ce), the linear form is best effort, and a crop is rendered",
            "evidence": {"page": page, "bbox": bbox, "method": "math-region + span-origin-offset"},
        })
    return formulas


def render_formula_crops(doc, formulas: list, out_dir: str, dpi: int = 200) -> None:
    try:
        import pymupdf as fitz
    except Exception:
        try:
            import fitz  # type: ignore
        except Exception:
            for f in formulas:
                f["png"] = None
            return
    ensure_dir(out_dir)
    for f in formulas:
        page = doc[f["page"] - 1]
        b = f["bbox"]
        clip = fitz.Rect(max(0, b[0] - 3), max(0, b[1] - 3),
                         min(page.rect.width, b[2] + 3), min(page.rect.height, b[3] + 3))
        path = os.path.join(out_dir, f"{f['id']}.png")
        try:
            page.get_pixmap(clip=clip, dpi=dpi, alpha=False).save(path)
            f["png"] = path
        except Exception as exc:  # pragma: no cover
            f["png"] = None
            f["render_error"] = str(exc)


def inline_math_spans(blocks: list, body_size: float) -> list:
    """Superscript/subscript runs inside body text (kept, not rewritten in place)."""
    out = []
    for b in blocks:
        if b.get("role") != "body":
            continue
        for ln in b.get("lines") or []:
            run, run_txt = [], []
            for s in ln.get("spans", []):
                rel = s.get("dy", 0.0)
                size = s["size"] or body_size
                small = size < body_size * 0.92
                if small and (rel <= -1.0 or rel >= 0.8) and s["text"].strip():
                    run.append(s)
                    run_txt.append(s["text"])
                elif run:
                    out.append(_mk_inline(b, run, run_txt))
                    run, run_txt = [], []
            if run:
                out.append(_mk_inline(b, run, run_txt))
    return out


def _mk_inline(block: dict, run: list, run_txt: list) -> dict:
    rel = run[0].get("dy", 0.0)
    level = 1 if rel <= -1.0 else -1
    return {
        "page": block["page"],
        "block": block["id"],
        "raw": "".join(run_txt),
        "linear": _wrap("".join(run_txt), level),
        "bbox": bbox_list([min(s["bbox"][0] for s in run), min(s["bbox"][1] for s in run),
                           max(s["bbox"][2] for s in run), max(s["bbox"][3] for s in run)]),
    }

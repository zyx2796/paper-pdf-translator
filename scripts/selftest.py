#!/usr/bin/env python3
"""Self-test: build a small PDF, translate it, then break the translation on purpose.

The point is not "does the pipeline run" but "does every guardrail actually fire".
Each case is a mutation a real translation tends to contain: a dropped number, a
flipped negation, a drifted term, a vanished citation, a swallowed placeholder.
A guardrail that never fails is decoration.

    python scripts/selftest.py            # prints one table, exits 0 if all match
"""
from __future__ import annotations

import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from pdftrans import protect, segment, terms, verify  # noqa: E402

try:
    import pymupdf as fitz
except Exception:  # pragma: no cover
    fitz = None

TITLE = "A Synthetic Paper for Guardrail Testing"
HEADING = "Abstract"
BODY = [
    ("encoder maps", "The encoder maps the input sequence to a hidden representation with 6 layers [12].",
     "编码器将输入序列映射为 6 层 [12] 的隐藏表示。"),
    ("apply dropout", "We do not apply dropout to the positional encoding, as shown in Fig. 2.",
     "如图 2 所示，我们没有对位置编码使用丢弃法。"),
    ("Each layer", "Each layer contains 512 units and uses 8 attention heads.",
     "每层包含 512 个单元，并使用 8 个注意力头。"),
    ("decoder is not", "The decoder is not trained on the target sequence during inference.",
     "推理时，解码器不在目标序列上训练。"),
]


def make_pdf(path: str) -> bool:
    if fitz is None:
        return False
    doc = fitz.open()
    page = doc.new_page(width=595, height=842)
    page.insert_text((60, 70), TITLE, fontsize=16)
    page.insert_text((60, 102), HEADING, fontsize=11)
    y = 126
    for _key, src, _zh in BODY:
        page.insert_text((60, y), src, fontsize=10)
        y += 18
    doc.save(path)
    doc.close()
    return True


def good_for(src: str) -> str:
    if src.startswith(TITLE[:20]):
        return "一篇用于护栏测试的合成论文"
    if src.strip() == HEADING:
        return "摘要"
    for key, _line, zh in BODY:
        if key in src:
            return zh
    return ""


def build(pdf: str, workdir: str) -> tuple:
    from pdflens import layout, pipeline, quality

    model = pipeline.run(pdf, os.path.join(workdir, "parse"), {})
    page_lines = {p: list(v) for p, v in model["_page_lines"].items()}
    warnings = []
    for pm in model["pages"]:
        warnings.extend(layout.order_warnings(pm["blocks"], pm["columns"], pm["gutters"]))
    quality.build_report(model, page_lines, warnings)
    bundle = segment.build(model, {"max_chars": 400})
    seed = terms.load_seed(os.path.join(os.path.dirname(HERE), "resources", "glossary_seed.csv"))
    glossary = terms.extract(bundle["segments"], seed, min_count=1)
    terms.apply_to_segments(bundle["segments"], glossary)
    protect.protect_segments(bundle["segments"])
    return bundle["segments"], glossary, model


def build_trs(segs: list, mutator=None) -> list:
    out = []
    for s in segs:
        tr = {"seg_id": s["seg_id"], "target_text": good_for(s["src"])}
        if mutator:
            mutator(s, tr)
        out.append(tr)
    return out


def find(segs: list, key: str) -> dict:
    return next(s for s in segs if key in s["src"])


def cases(segs: list) -> list:
    def drop_number(s, t):
        if "Each layer" in s["src"]:
            t["target_text"] = t["target_text"].replace("512", "")

    def flip_negation(s, t):
        if "decoder is not" in s["src"]:
            t["target_text"] = "推理时，解码器在目标序列上训练。"

    def drift_term(s, t):
        # locked term encoder -> 编码器; render it as 编码程序 instead
        if "encoder maps" in s["src"]:
            t["target_text"] = t["target_text"].replace("编码器", "编码程序")

    def lose_citation(s, t):
        if "encoder maps" in s["src"]:
            t["target_text"] = t["target_text"].replace(" [12]", "")

    def lose_float_ref(s, t):
        if "apply dropout" in s["src"]:
            t["target_text"] = t["target_text"].replace("图 2", "下图")

    def leave_english(s, t):
        if "Each layer" in s["src"]:
            t["target_text"] = "Each layer contains 512 units and uses 8 attention heads."

    out = [
        ("baseline: correct translation", build_trs(segs), None, "pass"),
        ("drop a number (512)", build_trs(segs, drop_number), "number", "fail"),
        ("flip negation (not -> omitted)", build_trs(segs, flip_negation), "negation", "fail"),
        ("term drift (编码器 -> 编码程序)", build_trs(segs, drift_term), "glossary", "fail"),
        ("lose citation [12]", build_trs(segs, lose_citation), "citation", "fail"),
        ("lose figure reference", build_trs(segs, lose_float_ref), "float_ref", "fail"),
        ("leave English untranslated", build_trs(segs, leave_english), "untranslated", "fail"),
    ]
    truncated = [t for t in build_trs(segs) if t["seg_id"] != find(segs, "decoder is not")["seg_id"]]
    out.append(("omit a segment", truncated, "coverage", "fail"))
    return out


def main() -> int:
    if fitz is None:
        print("pymupdf is required: pip install pymupdf")
        return 2
    workdir = tempfile.mkdtemp(prefix="pdftrans-selftest-")
    pdf = os.path.join(workdir, "synthetic.pdf")
    if not make_pdf(pdf):
        return 2
    segs, glossary, _model = build(pdf, workdir)

    print(f"synthetic document: {len(segs)} segments, {len(glossary)} glossary entries "
          f"({sum(1 for g in glossary if g['locked'])} locked)")
    rows, ok = [], True
    for name, trs, check, want in cases(segs):
        trs = [dict(t) for t in trs]
        protect.restore_translations(trs, segs, strict=False)
        rep = verify.run(segs, trs, glossary)
        hit = check is None or any(
            i["check"] == check for r in rep["per_segment"] for i in r["issues"])
        got = rep["status"] if check is None else ("fail" if hit else "pass")
        good = (got == want)
        ok = ok and good
        rows.append({"case": name, "expected": want, "actual": got,
                     "check_fired": check or "-", "ok": good})

    w = max(len(r["case"]) for r in rows)
    print()
    print(f"{'case'.ljust(w)} | expected | actual | fired     | ok")
    print("-" * (w + 34))
    for r in rows:
        print(f"{r['case'].ljust(w)} | {r['expected'].ljust(8)} | {r['actual'].ljust(6)} | "
              f"{r['check_fired'].ljust(9)} | {'yes' if r['ok'] else 'NO'}")
    print()
    print(json.dumps({"passed": ok, "cases": rows}, ensure_ascii=False, indent=1))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())

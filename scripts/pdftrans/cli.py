#!/usr/bin/env python3
"""Command line entry point for the translation skill.

    python scripts/pdftrans.py probe
    python scripts/pdftrans.py ingest paper.pdf -o out --skip-refs --max-chars 420
    python scripts/pdftrans.py apply  -o out --translations work/translations.json
    python scripts/pdftrans.py verify -o out --translations work/translations.json
    python scripts/pdftrans.py validate -o out --case /input/case.json
"""
from __future__ import annotations

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from pdflens import extract, pipeline, quality, layout  # noqa: E402
from pdftrans import protect, render, result, segment, terms, verify  # noqa: E402
from pdftrans.util import ensure_dir, now_iso, read_json, read_jsonl, write_json  # noqa: E402

SKILL_ROOT = os.path.dirname(os.path.dirname(HERE))
SEED = os.path.join(SKILL_ROOT, "resources", "glossary_seed.csv")


def _pages(text: str | None) -> list:
    out = []
    if not text:
        return out
    for part in str(text).split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            out.extend(range(int(a), int(b) + 1))
        else:
            out.append(int(part))
    return out


def cmd_probe(args) -> int:
    caps = {
        "python": sys.version.split()[0],
        "pymupdf": getattr(getattr(extract, "fitz", None), "__version__", None),
        "pymupdf_ok": extract.have_core(),
        "ocr_backend": bool(os.environ.get("PDFLENS_OCR_CMD")) or bool(
            __import__("shutil").which("tesseract")),
        "seed_glossary": os.path.exists(SEED),
        "cwd": os.getcwd(),
        "skill_root": SKILL_ROOT,
    }
    print(json.dumps(caps, ensure_ascii=False, indent=1))
    return 0 if caps["pymupdf_ok"] else 2


def cmd_ingest(args) -> int:
    out_dir = ensure_dir(os.path.abspath(args.out))
    case = result.load_case(args.case)
    pdf = args.pdf or (case.get("material") or {}).get("pdf")
    if not pdf or not os.path.exists(pdf):
        print(json.dumps({"status": "failed", "reason": "no PDF given and case.json has none"}))
        return 2

    parse_dir = ensure_dir(os.path.join(out_dir, "parse"))
    model = pipeline.run(pdf, parse_dir, {"max_pages": args.max_pages})
    page_lines = {p: list(v) for p, v in model["_page_lines"].items()}
    warnings = []
    for pm in model["pages"]:
        warnings.extend(layout.order_warnings(pm["blocks"], pm["columns"], pm["gutters"]))
    model["generated_at"] = now_iso()
    qa = quality.build_report(model, page_lines, warnings)
    write_json(os.path.join(parse_dir, "qa_report.json"), qa)

    base = {"max_chars": args.max_chars, "skip_refs": args.skip_refs,
            "pages": _pages(args.pages) or None,
            "sections": [x for x in (args.sections or "").split(",") if x.strip()],
            "with_footnotes": args.with_footnotes}
    bundle = segment.build(model, base)
    if not bundle["segments"]:
        print(json.dumps({"status": "failed", "reason": "no translatable text found"}))
        return 2

    # the glossary is built on the whole document even when only one section is
    # translated, otherwise a slice loses the terms the rest of the paper fixes
    scope = dict(base, sections=[], pages=[], skip_refs=False, with_footnotes=True)
    full = segment.build(model, scope) if (base["sections"] or base["pages"]) else bundle
    seed = terms.load_seed(SEED)
    glossary = terms.extract(full["segments"], seed, min_count=args.min_term_count)
    terms.apply_to_segments(bundle["segments"], glossary)
    protect.protect_segments(bundle["segments"])

    ingest_dir = ensure_dir(os.path.join(out_dir, "work"))
    got = segment.write_ingest(bundle, ingest_dir)
    gstats = terms.write(glossary, ingest_dir)

    meta = {
        "file": os.path.basename(pdf), "sha256": model["sha256"], "pages": model["n_pages"],
        "title": model["metadata"].get("title"), "title_zh": None,
        "layout": {"multi_column_pages": qa["order"]["pages_with_multiple_columns"],
                   "order_warnings": qa["order"]["warning_count"]},
        "parse_quality": qa["status"],
    }
    write_json(os.path.join(ingest_dir, "meta.json"), meta)
    result.init(case, os.path.join(out_dir, "result.json"), bundle["source"])

    summary = {
        "status": "ok",
        "out": out_dir,
        "segments": got["segments"],
        "chunks": got["chunks"],
        "glossary_scope": "whole document" if full is not bundle else "translated set",
        "glossary_entries": gstats["entries"],
        "glossary_locked": gstats["locked"],
        "chars": bundle["stats"]["chars"],
        "roles": bundle["stats"]["roles"],
        "continued_segments": bundle["stats"]["continued_segments"],
        "parse_qa": qa["status"],
        "next": "translate work/chunks/C01.json.. , write translations.json, then run `apply`",
    }
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    return 0


def _load_translations(path: str) -> list:
    if not path or not os.path.exists(path):
        return []
    if path.endswith(".jsonl"):
        return read_jsonl(path)
    data = read_json(path, {})
    if isinstance(data, list):
        return data
    return data.get("translations") or []


def _bundle(out_dir: str) -> tuple:
    work = os.path.join(out_dir, "work")
    seg = read_json(os.path.join(work, "segments.json"), {}) or {}
    gl = (read_json(os.path.join(work, "glossary.json"), {}) or {}).get("entries") or []
    meta = read_json(os.path.join(work, "meta.json"), {}) or {}
    return seg.get("segments") or [], gl, meta


def cmd_apply(args) -> int:
    out_dir = os.path.abspath(args.out)
    case = result.load_case(args.case)
    segments, glossary, meta = _bundle(out_dir)
    if not segments:
        print(json.dumps({"status": "failed", "reason": "run ingest first (no segments.json)"}))
        return 2
    trans = _load_translations(args.translations)
    if not trans:
        print(json.dumps({"status": "failed", "reason": "no translations loaded"}))
        return 2

    restore_info = protect.restore_translations(trans, segments)
    tr_map = {t["seg_id"]: t for t in trans}
    for seg in segments:
        tr = tr_map.get(seg["seg_id"])
        seg["target_text"] = (tr or {}).get("target_text") or ""

    # the translated title is derivable: take it from the title segment
    title_zh = next((seg["target_text"] for seg in segments
                     if seg.get("role") == "title" and seg.get("target_text")), None)
    if title_zh:
        meta["title_zh"] = title_zh

    report = verify.run(segments, trans, glossary)
    paths = render.write_all(out_dir, meta, segments, trans, report, glossary)
    paths["segments"] = os.path.join(out_dir, "work", "segments.json")
    paths["glossary"] = os.path.join(out_dir, "work", "glossary.csv")
    paths["translations"] = os.path.abspath(args.translations) if args.translations else None

    answers = read_json(args.answers, {}) if args.answers else {}
    doc = result.finalize(out_dir, case, {**meta, "source": (read_json(
        os.path.join(out_dir, "work", "segments.json"), {}) or {}).get("source", {})},
        segments, glossary, report, paths, answers)

    print(json.dumps({
        "status": doc["status"],
        "status_reason": doc["status_reason"],
        "coverage": doc["coverage"]["rate"],
        "segments": len(segments),
        "translated": doc["translation"]["translated"],
        "qa": report["status"],
        "fails": report["fails"],
        "warns": report["warns"],
        "restore_problems": len(restore_info["problems"]),
        "result": os.path.join(out_dir, "result.json"),
    }, ensure_ascii=False, indent=1))
    return 0 if report["status"] in ("pass", "warn") else 1


def cmd_verify(args) -> int:
    out_dir = os.path.abspath(args.out)
    segments, glossary, _meta = _bundle(out_dir)
    trans = _load_translations(args.translations)
    if not segments or not trans:
        print(json.dumps({"status": "failed", "reason": "need segments and translations"}))
        return 2
    if args.restore:
        protect.restore_translations(trans, segments)
    report = verify.run(segments, trans, glossary)
    write_json(os.path.join(out_dir, "qa_report.json"), report)
    print(json.dumps({k: report[k] for k in ("status", "segments", "translated", "fails", "warns")}
                     | {"checks": [{c["id"]: c["metric"]} for c in report["checks"]]},
                     ensure_ascii=False, indent=1))
    return 0 if report["status"] == "pass" else 1


def cmd_validate(args) -> int:
    case = result.load_case(args.case)
    out = result.validate(case, os.path.join(os.path.abspath(args.out), "result.json"))
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0 if out["valid"] else 1


def cmd_status(args) -> int:
    out_dir = os.path.abspath(args.out)
    doc = read_json(os.path.join(out_dir, "result.json"), {}) or {}
    rep = read_json(os.path.join(out_dir, "qa_report.json"), {}) or {}
    print(json.dumps({
        "status": doc.get("status"), "reason": doc.get("status_reason"),
        "coverage": (doc.get("coverage") or {}).get("rate"),
        "segments": (doc.get("translation") or {}).get("segments"),
        "translated": (doc.get("translation") or {}).get("translated"),
        "qa": rep.get("status"), "fails": rep.get("fails"), "warns": rep.get("warns"),
        "artifacts": sorted((doc.get("artifacts") or {})),
    }, ensure_ascii=False, indent=1))
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="pdftrans", description="术语锁定、段级对齐的科研文献翻译")
    sub = p.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("probe", help="report runtime capabilities")
    sp.set_defaults(func=cmd_probe)

    si = sub.add_parser("ingest", help="parse the PDF and build segments, glossary, chunks")
    si.add_argument("pdf", nargs="?", default=None)
    si.add_argument("-o", "--out", default="out")
    si.add_argument("--case", default=None)
    si.add_argument("--skip-refs", action="store_true")
    si.add_argument("--pages", default=None, help="e.g. 1-5,8")
    si.add_argument("--sections", default=None, help="comma separated section title fragments, e.g. \"Abstract,Introduction\"")
    si.add_argument("--max-pages", type=int, default=0)
    si.add_argument("--max-chars", type=int, default=420, help="max characters per segment")
    si.add_argument("--min-term-count", type=int, default=3)
    si.add_argument("--with-footnotes", action="store_true", help="also translate footnotes")
    si.set_defaults(func=cmd_ingest)

    sa = sub.add_parser("apply", help="restore placeholders, verify, render, finalize result.json")
    sa.add_argument("-o", "--out", default="out")
    sa.add_argument("--translations", required=True)
    sa.add_argument("--case", default=None)
    sa.add_argument("--answers", default=None)
    sa.set_defaults(func=cmd_apply)

    sv = sub.add_parser("verify", help="run the checks only")
    sv.add_argument("-o", "--out", default="out")
    sv.add_argument("--translations", required=True)
    sv.add_argument("--restore", action="store_true")
    sv.set_defaults(func=cmd_verify)

    sd = sub.add_parser("validate", help="validate result.json against the case contract")
    sd.add_argument("-o", "--out", default="out")
    sd.add_argument("--case", default=None)
    sd.set_defaults(func=cmd_validate)

    ss = sub.add_parser("status", help="one-screen summary of a finished run")
    ss.add_argument("-o", "--out", default="out")
    ss.set_defaults(func=cmd_status)
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except extract.PdfOpenError as exc:
        print(json.dumps({"status": "failed", "reason": str(exc)}, ensure_ascii=False))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

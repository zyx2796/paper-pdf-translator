"""Command line entry point.

    python scripts/pdflens.py parse  paper.pdf -o out/
    python scripts/pdflens.py find   out/ --query "learning rate warmup"
    python scripts/pdflens.py verify out/ --quote "we trained on 8 P100 GPUs"
    python scripts/pdflens.py info   paper.pdf
    python scripts/pdflens.py selfcheck out/
"""
from __future__ import annotations

import argparse
import json
import os
import sys

if __package__ in (None, ""):
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from pdflens import contract, extract, pipeline, quality, query, render  # type: ignore
    from pdflens.util import ensure_dir, now_iso, write_json  # type: ignore
else:  # pragma: no cover
    from . import contract, extract, pipeline, quality, query, render
    from .util import ensure_dir, now_iso, write_json


def cmd_info(args) -> int:
    if not extract.have_core():
        print(json.dumps({"status": "failed", "reason": "pymupdf missing"}))
        return 2
    doc, notes = extract.open_doc(args.pdf)
    triage = extract.triage_pages(doc, args.max_pages or None)
    out = {
        "status": "ok",
        "file": os.path.basename(args.pdf),
        "pages": doc.page_count,
        "encrypted": bool(doc.needs_pass),
        "notes": notes,
        "triage": triage,
        "totals": {
            "digital": sum(1 for t in triage if t["kind"] == "digital"),
            "scanned_like": sum(1 for t in triage if t["kind"] in ("scanned", "scanned_partial", "empty_or_image")),
        },
    }
    print(json.dumps(out, ensure_ascii=False, indent=1))
    doc.close()
    return 0


def cmd_parse(args) -> int:
    if not extract.have_core():
        print(json.dumps({"status": "failed", "reason": "pymupdf missing: pip install pymupdf"}))
        return 2
    out_dir = ensure_dir(os.path.abspath(args.out))
    opts = {
        "max_pages": args.max_pages,
        "ocr_lang": args.ocr_lang,
        "figure_dpi": args.figure_dpi,
    }
    model = pipeline.run(args.pdf, out_dir, opts)

    page_lines = {p: [l for l in lines] for p, lines in model["_page_lines"].items()}
    # lines marked as furniture are excluded from the completeness budget
    for pno, fur in model["furniture"].items():
        for f in fur:
            for l in page_lines.get(pno, []):
                if l["bbox"] == f["bbox"] and l["text"].strip() == f["text"].strip():
                    page_lines[pno].remove(l)
                    break

    warnings = []
    for pm in model["pages"]:
        warnings.extend(_warnings_for_page(pm))

    model["generated_at"] = now_iso()
    report = quality.build_report(model, page_lines, warnings)
    paths = render.write_all(model, report, out_dir, title=args.title)
    render.render_pages_txt(model, model["_page_lines"], out_dir)

    case = contract.load_case(args.case)
    case_id = args.case_id or (case.get("case_id") or case.get("id") or
                               os.path.splitext(os.path.basename(args.pdf))[0])
    result = contract.build_result(model, report, paths, case, case_id,
                                   args={k: v for k, v in vars(args).items()
                                         if isinstance(v, (str, int, float, bool, type(None)))})
    result_path = os.path.join(out_dir, "result.json")
    write_json(result_path, result)

    summary = {
        "status": report["status"],
        "output_dir": out_dir,
        "result": result_path,
        "pages": model["n_pages"],
        "blocks": report["traceability"]["blocks"],
        "sections": len(model["sections"]),
        "tables": len(model["tables"]),
        "figures": len(model["figures"]),
        "formulas": len(model["formulas"]),
        "references": len(model["references"]),
        "order_warnings": report["order"]["warning_count"],
        "chars_ratio": report["accounting"]["ratio"],
        "uncertain_items": len(result["uncertainty"]),
        "elapsed_s": model["elapsed_s"],
        "files": sorted(os.listdir(out_dir)),
    }
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    return 0 if report["status"] in ("success", "partial") else 1


def _warnings_for_page(pm: dict) -> list:
    """Re-run the order checks per page (kept out of the pipeline for clarity)."""
    from . import layout

    blocks = pm["blocks"]
    return layout.order_warnings(blocks, pm["columns"], pm["gutters"])


def cmd_find(args) -> int:
    out = query.search(args.index, args.query, args.top_k, args.role)
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0 if out["status"] == "ok" else 1


def cmd_verify(args) -> int:
    out = query.verify(args.index, args.quote, args.min_score)
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0 if out.get("found") else 1


def cmd_selfcheck(args) -> int:
    path = os.path.join(args.index, "qa", "qa_report.json")
    if not os.path.exists(path):
        print(json.dumps({"status": "failed", "reason": f"no qa report at {path}"}))
        return 2
    with open(path, encoding="utf-8") as fh:
        report = json.load(fh)
    fails = [c for c in report["checks"] if c["status"] != "pass"]
    print(json.dumps({
        "status": report["status"],
        "checks_total": len(report["checks"]),
        "not_passing": fails,
        "accounting": report["accounting"],
        "traceability": report["traceability"],
    }, ensure_ascii=False, indent=1))
    return 0 if report["status"] == "success" else 1


def cmd_finalize(args) -> int:
    """Close a parse run: merge agent answers, re-check QA, rewrite result.json.

    A contract field that nobody answered stays visible as requires_reading and
    drags the overall status down; the run cannot pass itself off as complete.
    """
    d = os.path.abspath(args.dir)
    rp = os.path.join(d, "result.json")
    if not os.path.exists(rp):
        print(json.dumps({"status": "failed", "reason": f"no result.json in {d}"}))
        return 2
    with open(rp, encoding="utf-8") as fh:
        result = json.load(fh)

    answers = {}
    for item in args.answer or []:
        if "=" not in item:
            print(json.dumps({"status": "failed", "reason": f"--answer needs field=value, got {item!r}"}))
            return 2
        k, v = item.split("=", 1)
        answers.setdefault(k.strip(), {})["value"] = v
    for item in args.evidence or []:
        if "=" not in item:
            continue
        k, v = item.split("=", 1)
        answers.setdefault(k.strip(), {})["evidence"] = v

    contract = result.get("contract") or {}
    for k, patch in answers.items():
        entry = contract.get(k)
        if not isinstance(entry, dict):
            entry = {"source": "agent_reading"}
        entry["status"] = "answered"
        entry["value"] = patch.get("value", entry.get("value"))
        if "evidence" in patch:
            entry["evidence"] = patch["evidence"]
        contract[k] = entry
    result["contract"] = contract

    missing = [k for k, v in contract.items()
               if isinstance(v, dict) and v.get("status") not in ("provided", "answered")]
    required_files = ["document.md", "blocks.jsonl", "evidence.jsonl", "qa/qa_report.json"]
    absent = [f for f in required_files if not os.path.exists(os.path.join(d, f))]

    qa_status = "unknown"
    qp = os.path.join(d, "qa", "qa_report.json")
    if os.path.exists(qp):
        with open(qp, encoding="utf-8") as fh:
            qa_status = json.load(fh).get("status", "unknown")

    if absent:
        status = "failed"
    elif missing or qa_status == "partial":
        status = "partial"
    elif qa_status == "success":
        status = "success"
    else:
        status = "partial"

    result["status"] = status
    result["finalize"] = {
        "qa_status": qa_status,
        "contract_fields_missing": missing,
        "required_artifacts_absent": absent,
        "answered_fields": sorted(answers),
        "checked_at": now_iso(),
    }
    write_json(rp, result)
    print(json.dumps({
        "status": status,
        "result": rp,
        "contract_fields_missing": missing,
        "qa_status": qa_status,
        "answered": sorted(answers),
    }, ensure_ascii=False, indent=1))
    return 0 if status == "success" else 1


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="pdflens", description="科研 PDF 精读与取证解析 / grounded PDF reading")
    sub = p.add_subparsers(dest="cmd", required=True)

    pi = sub.add_parser("info", help="triage a PDF: pages, text layer, scanned pages")
    pi.add_argument("pdf")
    pi.add_argument("--max-pages", type=int, default=0)
    pi.set_defaults(func=cmd_info)

    pp = sub.add_parser("parse", help="parse a PDF into structured, page-cited artifacts")
    pp.add_argument("pdf")
    pp.add_argument("-o", "--out", default="out")
    pp.add_argument("--case", default=None, help="path to case.json (uses its case_id and output_contract)")
    pp.add_argument("--case-id", default=None)
    pp.add_argument("--title", default=None)
    pp.add_argument("--max-pages", type=int, default=0, help="0 = all pages")
    pp.add_argument("--ocr-lang", default="eng")
    pp.add_argument("--figure-dpi", type=int, default=170)
    pp.set_defaults(func=cmd_parse)

    pf = sub.add_parser("find", help="search parsed blocks, returns page + bbox")
    pf.add_argument("index", help="output dir of a previous parse")
    pf.add_argument("--query", required=True)
    pf.add_argument("--top-k", type=int, default=8)
    pf.add_argument("--role", default=None)
    pf.set_defaults(func=cmd_find)

    pv = sub.add_parser("verify", help="check a quote against the page text")
    pv.add_argument("index")
    pv.add_argument("--quote", required=True)
    pv.add_argument("--min-score", type=float, default=0.80)
    pv.set_defaults(func=cmd_verify)

    pfz = sub.add_parser("finalize", help="merge answers into result.json and re-check status")
    pfz.add_argument("dir")
    pfz.add_argument("--answer", action="append", metavar="FIELD=VALUE")
    pfz.add_argument("--evidence", action="append", metavar="FIELD=CITE")
    pfz.set_defaults(func=cmd_finalize)

    ps = sub.add_parser("selfcheck", help="summarise the self-check report")
    ps.add_argument("index")
    ps.set_defaults(func=cmd_selfcheck)
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except extract.PdfOpenError as exc:
        reason = str(exc)
        # a failed run still owes the caller a result.json: a missing file is a
        # different signal from "we could not open it, and here is why"
        out_dir = getattr(args, "out", None)
        if out_dir:
            try:
                ensure_dir(out_dir)
                case = contract.load_case(getattr(args, "case", None))
                write_json(os.path.join(out_dir, "result.json"), {
                    "case_id": getattr(args, "case_id", None) or case.get("case_id") or case.get("id")
                    or os.path.splitext(os.path.basename(getattr(args, "pdf", "") or ""))[0],
                    "status": "failed",
                    "input": {"file": os.path.basename(getattr(args, "pdf", "") or ""),
                              "sha256": None, "pages_in_file": 0},
                    "error": {"stage": "open", "reason": reason,
                              "action": "supply an unlocked copy, or the password, and re-run"},
                    "evidence": {}, "uncertainty": [{"issue": reason, "resolved": False}],
                    "run": {"engine": "pdflens 1.0", "finished": now_iso(), "elapsed_s": 0},
                })
            except Exception:
                pass
        print(json.dumps({"status": "failed", "reason": reason}, ensure_ascii=False))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

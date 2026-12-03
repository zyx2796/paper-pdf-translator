"""result.json assembly, driven by whatever output contract the case declares.

Cases on the platform ship a ``case.json`` that may declare an
``output_contract``.  This module never invents content for a contract field it
cannot compute from the PDF: such a field is emitted with ``status:
"requires_reading"`` plus a pointer to the exact artifact the agent should read,
so an unanswered question can never look like an answered one.
"""
from __future__ import annotations

import json
import os
import time

from .util import now_iso

CONTRACT_KEYS = ("output_contract", "outputContract", "outputs", "required_fields",
                 "answer_schema", "expected_outputs")

# fields the parser can answer directly, with the artifact that proves it
DERIVABLE = {
    "title": ("metadata.title", "metadata.json"),
    "authors": ("metadata.authors", "metadata.json"),
    "affiliations": ("metadata.affiliations", "metadata.json"),
    "abstract": ("metadata.abstract", "metadata.json"),
    "keywords": ("metadata.keywords", "metadata.json"),
    "page_count": ("page_count", "metadata.json"),
    "pages": ("page_count", "metadata.json"),
    "sections": ("sections", "sections.json"),
    "section_titles": ("section_titles", "sections.json"),
    "toc": ("toc", "metadata.json"),
    "tables": ("tables", "tables.json"),
    "figures": ("figures", "figures.json"),
    "formulas": ("formulas", "formulas.json"),
    "equations": ("formulas", "formulas.json"),
    "references": ("references", "sections.json"),
    "full_text": ("full_text", "document.md"),
    "text": ("full_text", "document.md"),
    "markdown": ("full_text", "document.md"),
    "structure": ("structure", "sections.json"),
    "reading_order": ("reading_order", "blocks.jsonl"),
    "evidence": ("evidence", "evidence.jsonl"),
    "qa": ("qa", "qa/qa_report.json"),
    "quality": ("qa", "qa/qa_report.json"),
}


def load_case(path: str | None) -> dict:
    if not path or not os.path.exists(path):
        return {}
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return {}


def _contract_spec(case: dict) -> object:
    for k in CONTRACT_KEYS:
        if k in case:
            return case[k]
    return None


def _field_names(spec) -> list:
    if spec is None:
        return []
    if isinstance(spec, dict):
        for k in ("fields", "required", "properties", "keys"):
            if k in spec and isinstance(spec[k], (list, dict)):
                return list(spec[k].keys()) if isinstance(spec[k], dict) else list(spec[k])
        return list(spec.keys())
    if isinstance(spec, list):
        out = []
        for item in spec:
            if isinstance(item, str):
                out.append(item)
            elif isinstance(item, dict):
                out.append(item.get("name") or item.get("field") or item.get("id") or "unnamed")
        return out
    return []


def _caption_text(model: dict, table: dict) -> str | None:
    """Caption linked to a table block, if the two were matched on the page."""
    for b in model["blocks"]:
        if b.get("role") == "table" and b.get("table_id") == table["id"]:
            caps = b.get("captions") or []
            by_id = {x["id"]: x for x in model["blocks"]}
            if caps and caps[0] in by_id:
                return by_id[caps[0]]["text"]
    return None


def _value_for(name: str, model: dict, report: dict) -> tuple:
    key = name.lower().strip().replace(" ", "_")
    if key not in DERIVABLE:
        return None, None
    target, artifact = DERIVABLE[key]
    meta = model["metadata"]
    struct = report["structure"]
    if target == "page_count":
        return model["n_pages"], artifact
    if target == "metadata.title":
        return meta.get("title"), artifact
    if target == "metadata.authors":
        return meta.get("authors"), artifact
    if target == "metadata.affiliations":
        return meta.get("affiliations"), artifact
    if target == "metadata.abstract":
        return (meta.get("abstract") or {}).get("text"), artifact
    if target == "metadata.keywords":
        return meta.get("keywords"), artifact
    if target == "toc":
        return model["toc"], artifact
    if target == "sections":
        return [{"id": s["id"], "level": s["level"], "number": s["number"],
                 "title": s["title"], "page": s["page"]} for s in model["sections"]], artifact
    if target == "section_titles":
        return [s["title"] for s in model["sections"]], artifact
    if target == "tables":
        return [{"id": t["id"], "page": t["page"], "rows": t["n_rows"], "cols": t["n_cols"],
                 "caption": _caption_text(model, t),
                 "markdown": t["markdown"]} for t in model["tables"]], artifact
    if target == "figures":
        return [{"id": f["id"], "page": f["page"], "bbox": f["bbox"], "png": f.get("png")}
                for f in model["figures"]], artifact
    if target == "formulas":
        return [{"id": e["id"], "number": e["number"], "raw": e["raw"], "linear": e["linear"],
                 "page": e["page"]} for e in model["formulas"]], artifact
    if target == "references":
        return model["references"], artifact
    if target == "full_text":
        return "document.md", artifact
    if target == "structure":
        return {"headings": struct["headings"], "sections": struct["sections"],
                "levels": struct["levels"]}, artifact
    if target == "reading_order":
        return [{"block_id": b["id"], "page": b["page"], "order": b.get("order"),
                 "column": b.get("col")} for b in model["blocks"] if b.get("role") != "furniture"], artifact
    if target == "evidence":
        return {"file": artifact, "row_per_block": True}, artifact
    if target == "qa":
        return {"status": report["status"], "checks": report["checks"]}, artifact
    return None, None


def build_result(model: dict, report: dict, paths: dict, case: dict, case_id: str,
                 args: dict | None = None) -> dict:
    spec = _contract_spec(case)
    names = _field_names(spec)

    contract = {}
    for name in names:
        val, artifact = _value_for(name, model, report)
        if artifact is None:
            contract[name] = {
                "status": "requires_reading",
                "value": None,
                "why": "not a field this parser derives mechanically; answer it from document.md "
                       "and cite the page marker / block anchor",
                "cite_with": ["document.md page markers", "blocks.jsonl", "evidence.jsonl"],
            }
        else:
            contract[name] = {"status": "provided", "source": artifact, "value": val}

    uncertainty = []
    for c in report["checks"]:
        if c["status"] in ("warn", "fail"):
            uncertainty.append({"check": c["id"], "status": c["status"], "detail": c["detail"]})
    for sp in model["scanned_pages"]:
        uncertainty.append({
            "page": sp["page"],
            "issue": f"page has no usable text layer ({sp['kind']})",
            "ocr": sp["ocr"].get("status"),
            "action": sp["ocr"].get("reason") or sp["ocr"].get("method"),
        })
    if report["unicode"]["unreadable_total"]:
        uncertainty.append({
            "issue": "glyphs without Unicode mapping",
            "count": report["unicode"]["unreadable_total"],
            "samples": report["unicode"]["samples"][:5],
        })
    if model.get("page_cap_applied"):
        uncertainty.append({"issue": "page cap applied", "pages_parsed": model["n_pages"],
                            "pages_in_file": model.get("total_pages")})

    result = {
        "case_id": case_id,
        "status": report["status"],
        "input": {
            "file": os.path.basename(model["pdf_path"]),
            "sha256": model["sha256"],
            "pages_in_file": model["n_pages"],
            "modality": "digital_text" if not model["scanned_pages"] else "mixed_or_scanned",
            "triage": model["triage"],
        },
        "document": {
            "title": model["metadata"].get("title"),
            "authors": model["metadata"].get("authors"),
            "abstract_chars": len((model["metadata"].get("abstract") or {}).get("text") or ""),
            "sections": len(model["sections"]),
            "tables": len(model["tables"]),
            "figures": len(model["figures"]),
            "formulas": len(model["formulas"]),
            "references": len(model["references"]),
        },
        "contract": contract if contract else {"note": "case.json declared no output_contract; see document/qa"},
        "evidence": {
            "policy": "every block carries page (1-based) + bbox in PDF points + reading order",
            "files": {
                "blocks": "blocks.jsonl",
                "evidence": "evidence.jsonl",
                "raw_pages": "raw/pages.jsonl",
                "metadata": "metadata.json",
                "sections": "sections.json",
                "tables": "tables.json",
                "figures": "figures.json",
                "formulas": "formulas.json",
                "qa": "qa/qa_report.json",
                "reading_view": "document.md",
            },
            "lookup": "python scripts/pdflens.py find <index> --query \"...\"  |  verify --quote \"...\"",
        },
        "uncertainty": uncertainty,
        "run": {
            "engine": "pdflens 1.0",
            "started": model.get("started_at"),
            "finished": now_iso(),
            "elapsed_s": model["elapsed_s"],
            "args": args or {},
            "notes": model["open_notes"],
            "budget_note": "falls back honestly when a capability (OCR, table finder) is missing",
        },
        "artifacts": {k: os.path.relpath(v, model.get("_out_dir", ".")) if v else None
                      for k, v in paths.items()},
    }
    return result

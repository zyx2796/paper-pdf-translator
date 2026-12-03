"""result.json: initialise an honest skeleton, then finalise it.

The skeleton exists so a long run that dies halfway still leaves a valid file with
`status: "partial"`.  Finalising only upgrades the status when the checks say so —
a translation with failed checks never reports `success`.
"""
from __future__ import annotations

import json
import os

from .util import now_iso, read_json, write_json

CONTRACT_KEYS = ("output_contract", "outputContract", "outputs", "required_fields", "answer_schema")

DERIVABLE = {
    "title": "document.title",
    "translated_title": "document.title_zh",
    "segments": "translation.segments",
    "segment_count": "translation.segments",
    "bilingual": "artifacts.bilingual_md",
    "translation": "artifacts.translated_md",
    "glossary": "glossary.entries",
    "terms": "glossary.entries",
    "qa": "verification.status",
    "quality": "verification.status",
    "coverage": "coverage.rate",
    "uncertainty": "uncertainty",
    "page_count": "source.pages",
}


def load_case(path: str | None) -> dict:
    return read_json(path, {}) if path else {}


def contract_fields(case: dict) -> list:
    spec = None
    for k in CONTRACT_KEYS:
        if k in case:
            spec = case[k]
            break
    if spec is None:
        return []
    if isinstance(spec, dict):
        for k in ("fields", "required", "properties", "keys"):
            if k in spec and isinstance(spec[k], (list, dict)):
                return list(spec[k].keys()) if isinstance(spec[k], dict) else list(spec[k])
        return list(spec.keys())
    if isinstance(spec, list):
        return [s if isinstance(s, str) else (s.get("name") or s.get("field") or "unnamed") for s in spec]
    return []


def init(case: dict, out_path: str, source: dict | None = None) -> dict:
    case_id = (case.get("case_id") or case.get("id")
               or os.path.splitext(os.path.basename((source or {}).get("file", "unknown")))[0])
    fields = contract_fields(case)
    doc = {
        "case_id": case_id,
        "status": "partial",
        "status_reason": "skeleton written before translation; no segment has been translated yet",
        "source": source or {},
        "document": {"title": None, "title_zh": None},
        "translation": {"segments": 0, "translated": 0, "language_pair": "en->zh"},
        "coverage": {"rate": 0.0},
        "glossary": {"entries": 0, "locked": 0},
        "verification": {"status": "not_run", "checks": []},
        "contract": {f: {"status": "requires_translation", "value": None,
                         "why": "filled when the translation is assembled"} for f in fields},
        "evidence": {"policy": "every segment carries page (1-based) + bbox + block id; "
                               "see segments.jsonl and bilingual.md"},
        "uncertainty": [],
        "artifacts": {},
        "run": {"started": now_iso(), "tool": "pdftrans 1.0"},
    }
    write_json(out_path, doc)
    return doc


def finalize(out_dir: str, case: dict, bundle: dict, segments: list, glossary: list,
             report: dict, paths: dict, answers: dict | None = None) -> dict:
    result_path = os.path.join(out_dir, "result.json")
    doc = read_json(result_path) or {}
    if not doc:
        doc = init(case, result_path, bundle.get("source"))

    translated = sum(1 for s in segments if (s.get("target_text") or "").strip())
    qa_status = report.get("status", "not_run")
    uncertain = []
    for r in report.get("per_segment", []):
        if r["status"] in ("fail", "warn"):
            for i in r["issues"]:
                uncertain.append({"seg_id": r["seg_id"], "page": r.get("page"),
                                  "check": i["check"], "level": i["level"],
                                  "detail": i.get("detail", "")})
    for sid in report.get("missing") or []:
        uncertain.append({"seg_id": sid, "check": "coverage", "level": "fail",
                          "detail": "segment not translated"})

    if report.get("missing") or qa_status == "fail":
        status = "partial"
        reason = (f"{len(report.get('missing') or [])} segment(s) untranslated, "
                  f"{report.get('fails', 0)} segment(s) failed verification")
    elif qa_status == "warn":
        status = "success"
        reason = f"all segments translated and verified; {report.get('warns', 0)} segment(s) flagged for review"
    else:
        status = "success"
        reason = "all segments translated; all checks pass"

    doc.update({
        "status": status,
        "status_reason": reason,
        "source": bundle.get("source", doc.get("source")),
        "document": {"title": bundle.get("title"), "title_zh": bundle.get("title_zh")},
        "translation": {"segments": len(segments), "translated": translated,
                        "language_pair": "en->zh",
                        "chars_source": sum(s["src_chars"] for s in segments),
                        "chars_target": sum(len(s.get("target_text") or "") for s in segments)},
        "coverage": {"rate": round(translated / max(1, len(segments)), 4),
                     "missing": report.get("missing") or []},
        "glossary": {"entries": len(glossary),
                     "locked": sum(1 for g in glossary if g.get("locked")),
                     "coverage": report.get("glossary_coverage", {})},
        "verification": {"status": qa_status, "fails": report.get("fails"),
                         "warns": report.get("warns"), "checks": report.get("checks", []),
                         "review_queue": report.get("review_queue", [])},
        "uncertainty": uncertain[:400],
        "artifacts": {k: os.path.relpath(v, out_dir) if v else None for k, v in paths.items()},
        "run": {**doc.get("run", {}), "finished": now_iso()},
    })

    contract = doc.get("contract") or {}
    for name in contract_fields(case):
        entry = contract.get(name) or {"why": "not derived automatically"}
        value = _derive(name, doc)
        if value is not None:
            entry = {"status": "provided", "value": value}
        elif (answers or {}).get(name) is not None:
            entry = {"status": "answered", "value": answers[name]}
        else:
            entry = {"status": "requires_reading", "value": None,
                     "why": "fill from bilingual.md and cite the segment id"}
        contract[name] = entry
    if contract_fields(case):
        contract.pop("note", None)
    else:
        contract = {"note": "case.json declared no output_contract; the translation itself is the answer"}
    doc["contract"] = contract

    # an unanswered contract field makes the deliverable incomplete, so the status
    # has to agree with `validate`: a green status next to a red validation is the
    # kind of contradiction a reviewer will (rightly) stop trusting
    unanswered = [k for k, v in contract.items()
                  if isinstance(v, dict) and v.get("status") == "requires_reading"]
    if unanswered:
        note = f"{len(unanswered)} contract field(s) still need reading: {', '.join(unanswered[:4])}"
        if doc["status"] == "success":
            doc["status"] = "partial"
            doc["status_reason"] = f"translation verified, but {note}"
        else:
            doc["status_reason"] = f"{doc['status_reason']}; {note}"

    write_json(result_path, doc)
    return doc


def _derive(name: str, doc: dict):
    key = name.lower().strip().replace(" ", "_")
    target = DERIVABLE.get(key)
    if not target:
        return None
    cur = doc
    for part in target.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur


def validate(case: dict, result_path: str) -> dict:
    problems = []
    doc = read_json(result_path)
    if not doc:
        return {"valid": False, "problems": ["result.json missing or not valid JSON"]}
    for field in ("case_id", "status"):
        if not doc.get(field):
            problems.append(f"missing {field}")
    if doc.get("status") not in ("success", "partial", "failed"):
        problems.append(f"status '{doc.get('status')}' is not success/partial/failed")
    for name in contract_fields(case):
        entry = (doc.get("contract") or {}).get(name)
        if entry is None:
            problems.append(f"contract field '{name}' absent")
        elif isinstance(entry, dict) and entry.get("status") == "requires_reading":
            problems.append(f"contract field '{name}' still unanswered")
    for key, rel in (doc.get("artifacts") or {}).items():
        if rel and not os.path.exists(os.path.join(os.path.dirname(result_path), rel)):
            problems.append(f"artifact '{key}' points at a missing file: {rel}")
    return {"valid": not problems, "problems": problems,
            "status": doc.get("status"), "fields": len(contract_fields(case))}

"""Deterministic verification of a translation.

No model is involved here on purpose: every rule below is decidable from the two
texts, so the same input always yields the same verdict and a reviewer can re-run
it.  A failing check names the segment, the source fragment and what was found.
"""
from __future__ import annotations

import re

NEG_EN = re.compile(r"\b(not|no|never|none|neither|nor|without|cannot|can't|fail(?:s|ed)?\s+to|"
                    r"unable|absent|lack(?:s|ing)?|exclud(?:e|es|ed|ing)|rather than|instead of|"
                    r"hardly|rarely|few|little)\b", re.I)
NEG_ZH = re.compile(r"(不|未|无|没有|并非|非[^常]|不能|无法|缺乏|缺失|排除|而不|绝不|从未|少有|罕见|零)")
QUAL_EN = re.compile(r"\b(only|solely|alone|unless|at least|at most|except|must|exactly|"
                     r"respectively|both|neither|either|approximately|about|up to)\b", re.I)
QUAL_ZH = re.compile(r"(仅|只|唯一|单独|除非|至少|至多|不超过|除|必须|恰好|分别|两者|均|大约|约|至|以下|以上)")
NUM = re.compile(r"\d+(?:[.,]\d+)*")
CITE = re.compile(r"\[\s*\d{1,3}(?:\s*[,;\u2013-]\s*\d{1,3})*\s*\]")
FLOAT = re.compile(r"(?:图|表|式|附录|算法)\s*[A-Z]?\.?\d{1,3}[a-z]?", re.I)
ASCII_RUN = re.compile(r"[A-Za-z][A-Za-z'\-]+(?:\s+[A-Za-z][A-Za-z'\-]+){5,}")
PLACEHOLDER = re.compile(r"\u27e6P(\d{3})\u27e7")


def _zh_ratio(text: str) -> float:
    letters = [c for c in text if not c.isspace()]
    if not letters:
        return 0.0
    return sum(1 for c in letters if 0x4E00 <= ord(c) <= 0x9FFF) / len(letters)


def _nums(text: str) -> list:
    return [n.replace(",", "") for n in NUM.findall(text)]


def check_segment(seg: dict, tr: dict) -> dict:
    src = seg["src"]
    tgt = (tr.get("target_text") or "").strip()
    issues = []
    if not tgt:
        return {"seg_id": seg["seg_id"], "status": "fail", "issues": [
            {"check": "coverage", "level": "fail", "detail": "no translation"}]}

    # 1. terminology (locked entries must appear verbatim)
    for term in seg.get("terms") or []:
        zh = term["zh"]
        ok = zh in tgt or any(a and a in tgt for a in (term.get("aliases") or []))
        if not ok:
            issues.append({"check": "glossary", "level": "fail", "term": term["en"],
                           "expected": zh, "detail": f"locked term '{term['en']}' -> '{zh}' missing"})

    # 2. numbers: every source number must survive, extras are only a warning
    src_nums, tgt_nums = _nums(src), _nums(tgt)
    missing = [n for n in src_nums if n not in tgt_nums]
    extra = [n for n in tgt_nums if n not in src_nums]
    if missing:
        issues.append({"check": "number", "level": "fail", "missing": missing,
                       "detail": f"{len(missing)} source number(s) not found in the translation"})
    if extra:
        issues.append({"check": "number_extra", "level": "warn", "extra": extra,
                       "detail": "numbers in the translation that are not in the source (ordinals are fine)"})

    # 3. citations
    for c in CITE.findall(src):
        digits = re.findall(r"\d+", c)
        if not all(d in tgt for d in digits):
            issues.append({"check": "citation", "level": "fail", "citation": c,
                           "detail": "citation marker lost or altered"})

    # 4. figure / table / equation references keep their number and a Chinese cue
    for m in re.finditer(r"(Fig(?:ure)?s?\.?|Tables?|Tab\.|Eqs?\.?|Equations?|Algorithms?|Appendix)"
                         r"\s*([A-Z]?\.?\d{1,3}[a-z]?)", src, re.I):
        num = m.group(2).lstrip(".")
        if num not in tgt:
            issues.append({"check": "float_ref", "level": "fail", "ref": m.group(0),
                           "detail": f"reference number {num} missing"})
        elif not FLOAT.search(tgt):
            issues.append({"check": "float_ref", "level": "warn", "ref": m.group(0),
                           "detail": "number present but no 图/表/式 cue next to it"})

    # 5. negation polarity
    if NEG_EN.search(src) and not NEG_ZH.search(tgt):
        issues.append({"check": "negation", "level": "fail",
                       "cue": NEG_EN.search(src).group(0),
                       "detail": "source is negated, translation has no negation cue"})

    # 6. strong qualifiers (warning only: Chinese can express them lexically)
    for m in QUAL_EN.finditer(src):
        if not QUAL_ZH.search(tgt):
            issues.append({"check": "qualifier", "level": "warn", "cue": m.group(0),
                           "detail": "strong qualifier may have been dropped"})
            break

    # 7. untranslated residue
    run = ASCII_RUN.search(tgt)
    if run:
        issues.append({"check": "untranslated", "level": "warn", "fragment": run.group(0)[:80],
                       "detail": "long English run left in the translation"})
    if _zh_ratio(tgt) < 0.2:
        issues.append({"check": "untranslated", "level": "fail", "ratio": round(_zh_ratio(tgt), 2),
                       "detail": "translation is mostly Latin script"})

    # 8. placeholder leakage
    if PLACEHOLDER.search(tgt):
        issues.append({"check": "placeholder", "level": "fail",
                       "detail": "unrestored ⟦Pxxx⟧ placeholder left in the text"})

    # 9. length sanity (catches a truncated or invented translation)
    words = max(1, seg["src_words"])
    ratio = len(tgt) / words
    if ratio < 0.35 or ratio > 4.0:
        issues.append({"check": "length", "level": "warn", "ratio": round(ratio, 2),
                       "detail": "translation length is far from the source (truncated or expanded)"})

    status = "fail" if any(i["level"] == "fail" for i in issues) else (
        "warn" if issues else "pass")
    return {"seg_id": seg["seg_id"], "page": seg["page"], "status": status, "issues": issues}


def run(segments: list, translations: list, glossary: list | None = None) -> dict:
    by_id = {t["seg_id"]: t for t in translations}
    rows, missing = [], []
    for seg in segments:
        tr = by_id.get(seg["seg_id"])
        if tr is None:
            missing.append(seg["seg_id"])
            rows.append({"seg_id": seg["seg_id"], "page": seg["page"], "status": "missing",
                         "issues": [{"check": "coverage", "level": "fail",
                                     "detail": "segment has no translation"}]})
            continue
        rows.append(check_segment(seg, tr))

    fails = [r for r in rows if r["status"] == "fail"]
    warns = [r for r in rows if r["status"] == "warn"]
    checks = _aggregate(rows, segments, len(segments))
    review = []
    for r in rows:
        for i in r["issues"]:
            review.append({"seg_id": r["seg_id"], "page": r["page"], "level": i["level"],
                           "check": i["check"], "detail": i.get("detail", "")})
    report = {
        "status": "fail" if fails else ("warn" if warns else "pass"),
        "segments": len(segments),
        "translated": len(segments) - len(missing),
        "missing": missing,
        "fails": len(fails),
        "warns": len(warns),
        "checks": checks,
        "per_segment": rows,
        "review_queue": review,
        "glossary_coverage": _glossary_coverage(segments, by_id, glossary or []),
    }
    _duplicates(rows, by_id, segments, report)
    return report


def _aggregate(rows: list, segments: list, total: int) -> list:
    def rate(check: str, level: str = "fail") -> float:
        hit = sum(1 for r in rows for i in r["issues"] if i["check"] == check and i["level"] == level)
        return round(1 - hit / max(1, total), 4)

    out = [
        {"id": "coverage", "status": "pass" if not [r for r in rows if r["status"] == "missing"] else "fail",
         "metric": round(sum(1 for r in rows if r["status"] != "missing") / max(1, total), 4),
         "detail": "segments that carry a translation"},
        {"id": "glossary", "status": "pass" if rate("glossary") >= 0.98 else "fail",
         "metric": rate("glossary"), "detail": "locked terms rendered with the locked Chinese form"},
        {"id": "numbers", "status": "pass" if rate("number") >= 0.99 else "fail",
         "metric": rate("number"), "detail": "source numbers present in the translation"},
        {"id": "citations", "status": "pass" if rate("citation") >= 0.99 else "fail",
         "metric": rate("citation"), "detail": "citation markers preserved"},
        {"id": "float_refs", "status": "pass" if rate("float_ref") >= 0.97 else "warn",
         "metric": rate("float_ref"), "detail": "figure/table/equation numbers preserved"},
        {"id": "negation", "status": "pass" if rate("negation") >= 0.98 else "fail",
         "metric": rate("negation"), "detail": "negation polarity preserved"},
        {"id": "qualifiers", "status": "pass" if rate("qualifier") >= 0.9 else "warn",
         "metric": rate("qualifier"), "detail": "strong qualifiers kept (warning level)"},
        {"id": "untranslated", "status": "pass" if rate("untranslated") >= 0.97 else "warn",
         "metric": rate("untranslated"), "detail": "no long English residue"},
        {"id": "placeholders", "status": "pass" if rate("placeholder") >= 0.999 else "fail",
         "metric": rate("placeholder"), "detail": "no unrestored placeholder"},
    ]
    fails = [c for c in out if c["status"] == "fail"]
    if fails:
        out.append({"id": "failing_checks", "status": "fail", "metric": len(fails),
                    "detail": ", ".join(c["id"] for c in fails)})
    return out


def _glossary_coverage(segments: list, by_id: dict, glossary: list) -> dict:
    per_term = {}
    for seg in segments:
        for t in seg.get("terms") or []:
            key = t["en"]
            rec = per_term.setdefault(key, {"expected": t["zh"], "segments": 0, "ok": 0})
            rec["segments"] += 1
            tr = by_id.get(seg["seg_id"])
            if tr and (t["zh"] in (tr.get("target_text") or "")):
                rec["ok"] += 1
    enforced = sum(1 for g in glossary if g.get("locked"))
    bad = {k: v for k, v in per_term.items() if v["ok"] < v["segments"]}
    return {"locked_terms": enforced,
            "terms_observed": len(per_term),
            "terms_fully_consistent": len(per_term) - len(bad),
            "inconsistent": bad}


def _duplicates(rows: list, by_id: dict, segments: list, report: dict) -> None:
    seen, dups = {}, []
    for seg in segments:
        tr = (by_id.get(seg["seg_id"]) or {}).get("target_text") or ""
        key = re.sub(r"\s+", "", tr)
        if len(key) < 40:
            continue
        if key in seen:
            dups.append({"first": seen[key], "second": seg["seg_id"]})
        seen[key] = seg["seg_id"]
    report["duplicates"] = dups

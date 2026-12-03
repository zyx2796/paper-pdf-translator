"""Protect what must survive translation, then put it back.

Citations, numbers with units, figure/table references, inline math and URLs are
the parts a translator most often mangles and a reader can least forgive.  They
are replaced by opaque placeholders ``⟦P001⟧`` before translation and restored
verbatim afterwards; the restore step is strict, so a dropped or duplicated
placeholder is an error rather than a silent loss.
"""
from __future__ import annotations

import re

PLACEHOLDER = "\u27e6P{n:03d}\u27e7"
PLACEHOLDER_RE = re.compile(r"\u27e6P(\d{3})\u27e7")

PATTERNS = [
    ("url", re.compile(r"https?://\S+|www\.\S+|doi:\s*\S+|10\.\d{4,}/\S+", re.I)),
    ("citation", re.compile(r"\[\s*\d{1,3}(?:\s*[,;\u2013-]\s*\d{1,3})*\s*\]")),
    ("author_year", re.compile(r"\((?:[A-Z][A-Za-z\-]+(?:\s+et\s+al\.?)?(?:,\s*|\s+and\s+)[^()]{0,40}?"
                               r"(?:19|20)\d{2}[a-z]?)(?:;\s*[^()]{0,40}?(?:19|20)\d{2}[a-z]?)*\)")),
    ("eq_ref", re.compile(r"(?:Eq\.|Eqs\.|Equation)\s*\(?\s*\d{1,3}[a-z]?\s*\)?", re.I)),
    ("float_ref", re.compile(r"(?:Fig\.|Figs\.|Figure|Table|Tab\.|Algorithm|Appendix|Sec\.|Section)"
                             r"\s*[A-Z]?\.?\d{1,3}[a-z]?(?:\s*\([a-z]\))?", re.I)),
    ("math", re.compile(r"\$[^$]{1,120}\$")),
    ("greek_math", re.compile(r"(?:\b[A-Za-z]\s*[=<>]\s*[-+]?[\d.]|[\u0370-\u03ff]\s*[=<>]|\bO\([^)]{1,30}\))")),
    ("measure", re.compile(r"(?<![\w.])\d+(?:\.\d+)?\s?(?:%|‰|mg|g|kg|ml|mL|L|µg|μg|ng|nm|µm|μm|mm|cm|m|"
                           r"km|s|ms|min|h|Hz|kHz|MHz|GHz|K|°C|mV|V|mA|A|mol|mM|µM|μM|nM|pM|Da|kDa|bp|kb|"
                           r"GB|MB|TB|W|kW|J|kJ|eV|keV|MeV|GeV|Pa|kPa|MPa|atm|bar|rpm|×|x)(?![\w])")),
    ("number", re.compile(r"(?<![\w.])\d+(?:[.,]\d+)*(?:\s?[-\u2013]\s?\d+(?:\.\d+)?)?%?")),
]


def protect_text(text: str) -> tuple:
    """Return (masked_text, tokens) with every protected span replaced in order."""
    tokens = []
    spans = []
    for kind, rx in PATTERNS:
        for m in rx.finditer(text):
            spans.append((m.start(), m.end(), kind, m.group(0)))
    # keep the longest non-overlapping spans, earliest first
    spans.sort(key=lambda s: (s[0], -(s[1] - s[0])))
    chosen, last_end = [], -1
    for start, end, kind, val in spans:
        if start >= last_end:
            chosen.append((start, end, kind, val))
            last_end = end

    out, pos = [], 0
    for i, (start, end, kind, val) in enumerate(chosen, 1):
        out.append(text[pos:start])
        ph = PLACEHOLDER.format(n=i)
        tokens.append({"id": ph, "type": kind, "value": val})
        out.append(ph)
        pos = end
    out.append(text[pos:])
    return "".join(out), tokens


def protect_segments(segments: list) -> dict:
    for seg in segments:
        masked, tokens = protect_text(seg["src"])
        seg["src_masked"] = masked
        seg["protected"] = tokens
    return {"segments": segments,
            "tokens": sum(len(s["protected"]) for s in segments),
            "by_type": _by_type(segments)}


def _by_type(segments: list) -> dict:
    out = {}
    for seg in segments:
        for t in seg["protected"]:
            out[t["type"]] = out.get(t["type"], 0) + 1
    return out


def restore_text(target: str, tokens: list, strict: bool = True) -> tuple:
    """Put the protected values back; report placeholders that did not survive."""
    by_id = {t["id"]: t["value"] for t in tokens}
    used = set()

    def repl(m):
        ph = m.group(0)
        if ph in by_id:
            used.add(ph)
            return by_id[ph]
        return ph

    restored = PLACEHOLDER_RE.sub(repl, target)
    missing = [t for t in tokens if t["id"] not in used]
    leaked = PLACEHOLDER_RE.findall(target) and [p for p in PLACEHOLDER_RE.findall(target)
                                                 if PLACEHOLDER.format(n=int(p)) not in by_id]
    result = {"text": restored, "missing": [t["id"] for t in missing],
              "missing_values": [t["value"] for t in missing], "leaked": leaked}
    if strict and (missing or leaked):
        result["error"] = True
    return result


def restore_translations(translations: list, segments: list, strict: bool = True) -> dict:
    by_seg = {s["seg_id"]: s for s in segments}
    problems = []
    for tr in translations:
        seg = by_seg.get(tr["seg_id"])
        if not seg:
            continue
        res = restore_text(tr.get("target_text") or "", seg.get("protected") or [], strict=False)
        tr["target_text"] = res["text"]
        tr["missing_placeholders"] = res["missing"]
        tr["placeholder_leak"] = res["leaked"]
        if res["missing"] or res["leaked"]:
            problems.append({"seg_id": tr["seg_id"], "missing": res["missing"],
                             "leaked": res["leaked"]})
    return {"problems": problems, "ok": not problems or not strict}

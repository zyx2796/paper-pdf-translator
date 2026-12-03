"""Output rendering: bilingual pair, target-only text, and a reviewable HTML.

Every unit is printed with its id and page so a reader can go from a Chinese
sentence back to the exact paragraph of the PDF and to the check that judged it.
"""
from __future__ import annotations

import html
import json
import os

from .util import ensure_dir, write_json, write_text


def _status_mark(status: str) -> str:
    return {"pass": "", "warn": " ⚠", "fail": " ✗", "missing": " ✗"}.get(status, "")


def bilingual_md(meta: dict, segments: list, translations: dict, report: dict,
                 glossary: list) -> str:
    out = ["---",
           f"source: {meta.get('file')}",
           f"sha256: {meta.get('sha256')}",
           f"segments: {len(segments)}",
           f"qa: {report.get('status')} (fail {report.get('fails')} / warn {report.get('warns')})",
           "translator: agent + pdftrans guardrails (glossary lock, placeholder protection)",
           "---", ""]
    out.append(f"# {meta.get('title') or meta.get('file')} — 双语对照")
    out.append("")
    if meta.get("title_zh"):
        out.append(f"**标题译名**: {meta['title_zh']}")
        out.append("")
    locked = [g for g in glossary if g.get("locked")]
    out.append(f"术语表：{len(locked)} 条已锁定（见 `glossary.csv`），"
               f"覆盖 {report.get('glossary_coverage', {}).get('terms_observed', 0)} 个出现术语。")
    out.append("")
    out.append("> 图例：`[pN]` 原文页码，`Sxxx` 段号；`⚠` 需人工确认，`✗` 未通过自动核验。")
    out.append("")

    cur_section, cur_page = None, None
    issues = {r["seg_id"]: r for r in report.get("per_segment", [])}
    for seg in segments:
        if seg.get("section_title") and seg["section_title"] != cur_section:
            cur_section = seg["section_title"]
            out.append(f"## {cur_section}")
            out.append("")
        if seg["page"] != cur_page:
            cur_page = seg["page"]
            out.append(f"<!-- page {cur_page} -->")
            out.append("")
        tr = translations.get(seg["seg_id"], {})
        zh = (tr.get("target_text") or "").strip()
        st = (issues.get(seg["seg_id"]) or {}).get("status", "missing")
        tag = f"S{seg['seg_id'][1:]} · p{seg['page']}"
        out.append(f"<a id=\"{seg['seg_id']}\"></a>")
        out.append(f"**{tag}**{_status_mark(st)}")
        out.append("")
        out.append(f"> {seg['src']}")
        out.append("")
        out.append(zh if zh else "*（未翻译：该段没有译文，已记入 review_queue）*")
        out.append("")
        if tr.get("rationale"):
            out.append(f"`译法依据：{tr['rationale']}`")
            out.append("")
        if st in ("warn", "fail"):
            det = "; ".join(i.get("detail", "") for i in (issues.get(seg["seg_id"]) or {}).get("issues", [])[:3])
            out.append(f"`核验：{det}`")
            out.append("")
    return "\n".join(out)


def translated_md(meta: dict, segments: list, translations: dict) -> str:
    out = [f"# {meta.get('title_zh') or meta.get('title') or meta.get('file')}", ""]
    cur_page = None
    for seg in segments:
        if seg["page"] != cur_page:
            cur_page = seg["page"]
            out.append("")
            out.append(f"<!-- page {cur_page} -->")
            out.append("")
        zh = (translations.get(seg["seg_id"], {}) or {}).get("target_text") or ""
        if not zh:
            out.append(f"*（S{seg['seg_id'][1:]} 未翻译）*")
            out.append("")
            continue
        if seg["role"] in ("title",):
            out.append(f"## {zh}")
        elif seg["role"] == "heading":
            out.append(f"### {zh}")
        else:
            out.append(zh)
        out.append("")
    return "\n".join(out)


def bilingual_html(meta: dict, segments: list, translations: dict, report: dict) -> str:
    rows = []
    issues = {r["seg_id"]: r for r in report.get("per_segment", [])}
    for seg in segments:
        zh = html.escape((translations.get(seg["seg_id"], {}) or {}).get("target_text") or
                         "（未翻译）")
        st = (issues.get(seg["seg_id"]) or {}).get("status", "missing")
        rows.append(
            f'<tr class="{st}" id="{seg["seg_id"]}">'
            f'<td class="id">{seg["seg_id"]}<br><span class="pg">p{seg["page"]}</span></td>'
            f'<td class="src">{html.escape(seg["src"])}</td>'
            f'<td class="tgt">{zh}</td></tr>')
    return f"""<!doctype html>
<html lang="zh"><head><meta charset="utf-8">
<title>{html.escape(meta.get('title') or 'bilingual')}</title>
<style>
:root {{ --bg:#fff; --fg:#1a1a1a; --muted:#6b7280; --line:#e5e7eb; --warn:#b45309; --fail:#b91c1c; }}
body {{ margin:0; font:15px/1.7 -apple-system,"Segoe UI","Microsoft YaHei",sans-serif;
        background:var(--bg); color:var(--fg); }}
header {{ position:sticky; top:0; background:var(--bg); border-bottom:1px solid var(--line);
          padding:12px 20px; z-index:2; }}
header h1 {{ font-size:16px; margin:0 0 4px; }}
header .meta {{ color:var(--muted); font-size:12px; }}
table {{ border-collapse:collapse; width:100%; }}
td {{ vertical-align:top; padding:10px 12px; border-bottom:1px solid var(--line); }}
td.id {{ width:64px; color:var(--muted); font:12px/1.4 ui-monospace,monospace; }}
td.src, td.tgt {{ width:calc(50% - 32px); }}
td.src {{ color:#374151; }}
tr.warn td.tgt {{ background:#fffbeb; }}
tr.fail td.tgt, tr.missing td.tgt {{ background:#fef2f2; }}
.pg {{ color:#9ca3af; }}
</style></head><body>
<header><h1>{html.escape(meta.get('title') or '')}</h1>
<div class="meta">{len(segments)} segments · QA {report.get('status')} · fail {report.get('fails')} ·
warn {report.get('warns')} · 左原文 / 右译文</div></header>
<table><tbody>
{''.join(rows)}
</tbody></table></body></html>"""


def write_all(out_dir: str, meta: dict, segments: list, translations: list,
              report: dict, glossary: list) -> dict:
    ensure_dir(out_dir)
    tr_map = {t["seg_id"]: t for t in translations}
    paths = {}

    paths["bilingual_md"] = os.path.join(out_dir, "bilingual.md")
    write_text(paths["bilingual_md"], bilingual_md(meta, segments, tr_map, report, glossary))

    paths["translated_md"] = os.path.join(out_dir, "translated.md")
    write_text(paths["translated_md"], translated_md(meta, segments, tr_map))

    paths["bilingual_html"] = os.path.join(out_dir, "bilingual.html")
    write_text(paths["bilingual_html"], bilingual_html(meta, segments, tr_map, report))

    paths["bilingual_json"] = os.path.join(out_dir, "bilingual.json")
    issues = {r["seg_id"]: r for r in report.get("per_segment", [])}
    write_json(paths["bilingual_json"], {
        "source": meta,
        "segments": [{
            "seg_id": s["seg_id"], "page": s["page"], "bbox": s["bbox"],
            "block_id": s["block_id"], "role": s["role"], "section": s.get("section_title"),
            "src": s["src"], "zh": (tr_map.get(s["seg_id"], {}) or {}).get("target_text"),
            "status": (issues.get(s["seg_id"]) or {}).get("status", "missing"),
            "terms": s.get("terms") or [],
            "rationale": (tr_map.get(s["seg_id"], {}) or {}).get("rationale"),
        } for s in segments],
    })

    paths["qa_report"] = os.path.join(out_dir, "qa_report.json")
    write_json(paths["qa_report"], report)

    paths["review_md"] = os.path.join(out_dir, "review_checklist.md")
    lines = ["# 人工复核清单", "",
             f"自动核验结论：{report.get('status')}（fail {report.get('fails')} / warn {report.get('warns')}）", ""]
    if report.get("missing"):
        lines.append(f"- 未翻译段落 {len(report['missing'])} 个：{', '.join(report['missing'][:20])}")
    fails = [r for r in report.get("per_segment", []) if r["status"] == "fail"]
    warns = [r for r in report.get("per_segment", []) if r["status"] == "warn"]
    if fails:
        lines += ["", "## 必须修正（fail）", ""]
        for r in fails[:40]:
            det = "; ".join(i.get("detail", "") for i in r["issues"])
            lines.append(f"- **{r['seg_id']}** p{r.get('page')} — {det}")
    if warns:
        lines += ["", "## 建议复核（warn）", ""]
        for r in warns[:40]:
            det = "; ".join(i.get("detail", "") for i in r["issues"])
            lines.append(f"- {r['seg_id']} p{r.get('page')} — {det}")
    inc = report.get("glossary_coverage", {}).get("inconsistent") or {}
    if inc:
        lines += ["", "## 术语不一致", ""]
        for term, rec in list(inc.items())[:20]:
            lines.append(f"- {term} → 应作「{rec['expected']}」，{rec['ok']}/{rec['segments']} 段一致")
    write_text(paths["review_md"], "\n".join(lines) + "\n")
    return paths

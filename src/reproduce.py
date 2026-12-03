#!/usr/bin/env python3
"""Container adapter: turn /input into /app/output for the translation skill.

The skill has two phases and only one of them is mechanical:

  1. ``ingest``  — parse the PDF into numbered segments, build the glossary,
                   mask numbers/citations/formulas.  Deterministic, no model.
  2. translate   — the agent rewrites each segment (this is the actual work).
  3. ``apply``   — restore the masks, run the nine checks, render the outputs.
                   Deterministic, no model.

This adapter runs phases 1 and 3 and refuses to invent phase 2: if no
translations file is available it stops after ingest and says so, leaving
``work/segments.jsonl`` + ``work/translation_prompt.md`` for the agent.  A
placeholder translation would make the bundle look complete while being empty,
which is worse than an explicit stop.

Usage:  python src/reproduce.py [--input /input] [--output /app/output]
                               [--translations path/to/translations.json]
                               [--case path/to/case.json] [--answers path.json]
"""

import argparse
import glob
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL = os.path.dirname(HERE) if os.path.basename(HERE) == "src" else HERE
CLI = os.path.join(SKILL, "scripts", "pdftrans.py")


def find_pdf(input_dir):
    """The material is either named in case.json or is the only PDF in /input."""
    case = os.path.join(input_dir, "case.json")
    if os.path.exists(case):
        try:
            with open(case, encoding="utf-8") as fh:
                data = json.load(fh)
            material = data.get("material") or {}
            name = material.get("pdf") or material.get("file") or data.get("pdf")
            if name:
                for cand in (name, os.path.join(input_dir, os.path.basename(name))):
                    if os.path.exists(cand):
                        return cand
        except Exception:
            pass
    pdfs = sorted(glob.glob(os.path.join(input_dir, "*.pdf")))
    return pdfs[0] if pdfs else None


def find_translations(input_dir, explicit):
    if explicit and os.path.exists(explicit):
        return explicit
    for name in ("translations.json", "translations.example.json"):
        cand = os.path.join(input_dir, name)
        if os.path.exists(cand):
            return cand
    return None


def run(args):
    cmd = [sys.executable, CLI] + args
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        sys.stderr.write(proc.stdout[-2000:] + proc.stderr[-2000:])
    return proc.returncode, proc.stdout


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--input", default=os.environ.get("INPUT_DIR", "/input"))
    ap.add_argument("--output", default=os.environ.get("OUTPUT_DIR", "/app/output"))
    ap.add_argument("--translations", default=None)
    ap.add_argument("--case", default=None)
    ap.add_argument("--answers", default=None)
    ap.add_argument("--sections", default="", help="translate only these sections")
    a = ap.parse_args(argv)

    pdf = find_pdf(a.input)
    if not pdf:
        print(json.dumps({"status": "failed", "reason": f"no PDF found in {a.input}"}))
        return 2

    case = a.case or os.path.join(a.input, "case.json")
    case = case if os.path.exists(case) else None
    out = a.output
    os.makedirs(out, exist_ok=True)

    ingest = [pdf, "-o", out]
    if a.sections:
        ingest += ["--sections", a.sections]
    code, stdout = run(["ingest"] + ingest)
    if code != 0:
        print(json.dumps({"status": "failed", "stage": "ingest",
                          "reason": "ingest returned non-zero", "detail": stdout[-400:]}))
        return code

    translations = find_translations(a.input, a.translations)
    if not translations:
        print(json.dumps({
            "status": "partial",
            "stage": "awaiting_translation",
            "reason": "ingest finished; no translations file was supplied, so the "
                      "deterministic half of the pipeline ran and the model half did not",
            "next": {
                "read": os.path.join(out, "work", "translation_prompt.md"),
                "write": "translations.json  ({\"translations\": [{\"seg_id\", \"target_text\"}]})",
                "resume": "python src/reproduce.py --translations translations.json",
            },
        }, ensure_ascii=False, indent=1))
        return 0

    apply_cmd = ["apply", "-o", out, "--translations", translations]
    if case:
        apply_cmd += ["--case", case]
    if a.answers and os.path.exists(a.answers):
        apply_cmd += ["--answers", a.answers]
    code, stdout = run(apply_cmd)
    if code != 0:
        print(json.dumps({"status": "failed", "stage": "apply",
                          "reason": "apply returned non-zero", "detail": stdout[-400:]}))
        return code

    result_path = os.path.join(out, "result.json")
    status = None
    if os.path.exists(result_path):
        with open(result_path, encoding="utf-8") as fh:
            status = json.load(fh).get("status")
    print(json.dumps({"status": status or "unknown", "output": out,
                      "result": result_path if os.path.exists(result_path) else None,
                      "artifacts": sorted(os.listdir(out))}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

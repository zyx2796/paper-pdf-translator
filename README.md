# paper-translator — 术语锁定、段级对齐的科研文献翻译

An Agent Skill for translating scientific PDFs into Chinese without losing the
things that make a translation checkable: the terms, the numbers, the citations,
and the link back to the printed page.

The skill does not translate by itself. It does the reading, bookkeeping,
protection and verification, and hands the agent batches that are small enough to
translate well and structured enough to check afterwards.

## Why this is harder than "translate the text"

| Failure | What it looks like | What this skill does |
|---|---|---|
| term drift | `encoder` → 编码器 in the abstract, 编码机 in §3, 编码单元 in a caption | glossary is built **before** translation, locked, and enforced per segment |
| lost paragraphs | a 40-page paper yields 12 pages of fluent text | ids `S001…` assigned once; `coverage` names every missing one |
| mangled numbers | `5 mg` becomes `15 mg`; `p < 0.05` becomes `p > 0.05` | numbers/units protected behind placeholders, restored verbatim, checked both ways |
| lost relations | "not", "only", "unless", "both" quietly disappear | negation and qualifier checks on every segment |
| no provenance | a Chinese sentence nobody can find in the PDF | every segment carries page + bbox + block id; bilingual output is anchored |
| fake completeness | "translated" with 30% left in English | untranslated-residue check + honest `partial` status |

## Install

```bash
python3 -m pip install -r requirements.txt        # pymupdf (PyMuPDF) — the only hard dependency
python3 scripts/pdftrans.py probe                 # prints what works in this environment
```

Optional: `PDFLENS_OCR_CMD` (see the parser's docs) for pages with no text layer.

## Use

```bash
# 1. parse + segment + glossary + chunks
python3 scripts/pdftrans.py ingest paper.pdf -o out --skip-refs

# 2. translate out/work/chunks/C01.json … into out/work/translations.json
#    (1:1 by seg_id; placeholders ⟦P001⟧ must be carried over)

# 3. restore + verify + render + result.json
python3 scripts/pdftrans.py apply -o out --translations out/work/translations.json

# 4. contract check (when the case declares output_contract)
python3 scripts/pdftrans.py validate -o out --case /input/case.json
```

In a container (material in `/input`, output in `/app/output`) the same flow is one
call — `src/reproduce.py` runs `ingest`, and `apply` as soon as a translations file
is present. Without one it stops after `ingest` and prints what to translate rather
than emitting a plausible-looking empty translation:

```bash
python3 src/reproduce.py --input /input --output /app/output
python3 src/reproduce.py --input /input --output /app/output --translations /input/translations.json
```

## Output

```
out/
  result.json              status, coverage, glossary, verification, contract fields
  bilingual.md             source paragraph + 译文, per segment, with [pN] and S-id
  bilingual.html           side-by-side view, flagged rows highlighted
  translated.md            Chinese only, page markers kept
  bilingual.json           machine-readable pairs (page, bbox, role, terms, rationale)
  qa_report.json           nine checks, per-segment issues, review queue
  review_checklist.md      what a human should look at, grouped by severity
  work/
    segments.jsonl         the contract: id, page, bbox, role, src, masked src, terms
    glossary.csv|json      the locked terminology
    chunks/C01.json …      translation batches with prev_context
    meta.json              source fingerprint + parse quality
  parse/                   the layout-aware parse: blocks, tables, figures, its own QA
```

## Measured behaviour

Reproducible with the three public papers below (`docs/VALIDATION.md` has the exact
commands). "segments" = translation units; "locked" = glossary entries enforced.

| paper | pages | segments | chunks | glossary (locked) | tables | figures | refs | continued | parse |
|---|---|---|---|---|---|---|---|---|---|
| attention.pdf (single column) | 15 | 225 | 7 | 72 (57) | 4 | 6 | 40 | 0 | success |
| bert.pdf (two columns, booktabs) | 16 | 421 | 13 | 98 (71) | 5 | 5 | 77 | 1 | success |
| resnet.pdf (two columns, 13 tables) | 12 | 481 | 12 | 93 (59) | 12 | 7 | 50 | 1 | partial¹ |

¹ ResNet's Type1 fonts leave 48 characters without a Unicode mapping (0.1%); the
parser reports them instead of guessing. Nothing else in that run is degraded.

**Translation demo** (abstract of attention.pdf, 16 segments, translated end to
end): coverage 1.0, glossary 1.0, numbers 1.0, citations 1.0, float refs 1.0,
negation 1.0, placeholders 1.0 — one warning (`both … and` rendered lexically),
status `success`, 1 item in the review queue. The output is in `examples/`.

**Guardrail test** (`python3 scripts/selftest.py`): a synthetic paper is translated
correctly, then broken eight ways — dropped number, dropped negation, drifted term,
lost citation, lost figure reference, English left in, omitted segment. All eight
mutations are caught by the check that is supposed to catch them.

## Design notes

* **Ids are the contract.** `S001…` are assigned once, at ingest, from reading
  order. Merging, splitting or renumbering later would break every downstream
  cross-reference, so fragments are joined *before* numbering.
* **The glossary is data, not a prompt.** It is a CSV/JSON the verifier reads. A
  term that is not in the file is not enforced; a term that is, is enforced
  everywhere, including captions and the title.
* **Protection beats instruction.** "Please keep the numbers unchanged" is a wish;
  a placeholder plus a strict restore is a guarantee.
* **The verification is boring on purpose.** Nine rules, no model, same input →
  same verdict, so a reviewer can re-run it and get the same answer.

## Limits

See [`docs/LIMITS.md`](docs/LIMITS.md). Short version: no OCR backend means scanned
pages stay images; tables are translated by caption only; a locked term can force
an awkward word (fix the glossary, not the sentence); poetry, legal text and
non-English sources are out of scope.

## Reuse

* `from pdftrans import segment, terms, protect, verify` — each stage is usable on
  its own (e.g. run `verify` against a translation produced by another tool).
* `resources/glossary_seed.csv` is a starting list, not a straitjacket: delete
  entries your field does not use, add your own, keep the `locked` column honest.
* `scripts/selftest.py` is the shape of a regression test for this kind of skill:
  mutate a good output and assert the guardrails fire.

## Repository

Public repository: **<https://github.com/zyx2796/paper-pdf-translator>**
`GITHUB_URL.txt` at the submission root carries the same link.

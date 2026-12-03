---
name: paper-translator
description: >
  Terminology-locked, segment-aligned translation of scientific PDFs: parse the
  paper into numbered segments with page/bbox provenance, extract and freeze a
  glossary, protect numbers/units/citations/formulas/figure references behind
  placeholders, then verify the finished translation with deterministic checks and
  emit a bilingual pair plus a review queue. Use for 文献翻译/论文翻译/摘要翻译/
  双语对照/术语统一/术语表/长文分段翻译/译文核验/引用与数字保真, whenever a task
  needs a faithful Chinese rendering of an English paper that stays citable.
---

# paper-translator

Translating a paper is not a text-in-text-out problem. Four things fail, in this
order, and each one is handled here by a rule rather than a hope:

1. **术语漂** — the same term gets three translations across title, abstract,
   body and captions. → a locked glossary that the verifier enforces per segment.
2. **段落丢** — a 40-page paper arrives as 12 pages of fluent text. → segment ids
   (`S001`…) assigned once, never renumbered, every one tracked to done/missing.
3. **关系错** — a "not", an "only", a 5 that becomes 15, a `[12]` that disappears.
   → placeholders around numbers/citations/formulas plus checks on the result.
4. **核不回** — nobody can tell which printed paragraph a Chinese sentence came
   from. → every segment carries page, bbox and block id, and the bilingual output
   is anchored per segment.

The skill never translates by itself. It does the reading, the bookkeeping, the
protection and the checking; the agent does the translating, in batches, with the
glossary and the previous context in front of it.

## When to use

* the input is a PDF (or a section of one) that must be rendered in Chinese;
* the output has to be checkable: terms consistent, numbers/citations intact,
  each paragraph traceable to a page;
* you need a bilingual pair for review rather than a monolingual rewrite;
* you must say honestly which paragraphs you could not translate or are unsure of.

Not for: DOCX/HTML sources, literary translation, or "just summarise the paper".

## Quick start

```bash
python3 -m pip install -r requirements.txt      # pymupdf only
python3 scripts/pdftrans.py probe                                  # what works here
python3 scripts/pdftrans.py ingest paper.pdf -o out --skip-refs    # segments + glossary + chunks
#   translate out/work/chunks/C01.json … and write work/translations.json
python3 scripts/pdftrans.py apply -o out --translations work/translations.json
python3 scripts/pdftrans.py validate -o out --case /input/case.json
```

`apply` prints the verdict (status, coverage, fails, warns). Read
`out/qa_report.json` before you claim anything.

## Inside an execution container

`/input/case.json` and `/input/task.md` define the job; material sits next to them;
results belong in `/app/output`.

```bash
SKILL_DIR=${SKILL_DIR:-/skills/weekly-skill}
python3 "$SKILL_DIR/scripts/pdftrans.py" ingest /input/<paper>.pdf -o /app/output --skip-refs
# translate each chunk (≤ 4500 chars, prev_context included) -> /app/work/translations.json
python3 "$SKILL_DIR/scripts/pdftrans.py" apply -o /app/output \
        --translations /app/work/translations.json --case /input/case.json
python3 "$SKILL_DIR/scripts/pdftrans.py" validate -o /app/output --case /input/case.json
```

Write a valid `result.json` early: `ingest` already puts a `status: "partial"`
skeleton there, so a run that dies halfway still leaves something honest.

## The five steps that matter

### 1. Segment (not "chunk the text")

`ingest` parses the PDF with a layout-aware parser: two columns, full-width floats,
running heads, booktabs tables, formula regions and scanned pages all keep their
order. Then it cuts the text at sentence boundaries into units of ≤ 420 chars and
gives each an id, a page, a bbox, its section and its role
(`title|heading|body|caption|reference`). A sentence that the layout split over a
column break is re-joined **before** ids are assigned, so ids never change later.

Options that matter: `--skip-refs` (references are rarely worth the budget),
`--sections "Abstract,Introduction"` (translate a slice), `--pages 1-6`,
`--max-chars 420`, `--with-footnotes`.

### 2. Freeze the glossary

`ingest` writes `work/glossary.csv|json`: acronyms and repeated technical phrases
from the document, merged with a curated seed list (`resources/glossary_seed.csv`,
155 entries, ML/NLP/CV/bio/chem). Entries found in the seed are `locked` with a
Chinese form.

**Your job:** read the CSV, fill `zh` for the terms that matter and set
`locked=true`. Everything locked is then enforced: a segment whose source contains
a locked term must contain its Chinese form, or the check fails with the term and
the segment id. A glossary built over the whole document stays in force even when
you translate only one section — that is how the abstract and the conclusion end up
using the same 编码器.

### 3. Protect what must not move

Before you see a segment, numbers, units, citations (`[12]`), author-year
references, figure/table/equation references, URLs and inline math are replaced by
`⟦P001⟧`. Translate the placeholder where it belongs in the sentence; `apply`
restores the original value verbatim. A placeholder that is dropped becomes a hard
error instead of a silently wrong number.

### 4. Translate, in batches, with context

Each `work/chunks/Cxx.json` holds the segments of one batch plus `prev_context`
(the two segments before it). Translate 1:1 by `seg_id` — never merge, never split,
never skip. Write:

```json
{"translations": [
  {"seg_id": "S003", "target_text": "……", "rationale": "为什么这样译（可选）"},
  {"seg_id": "S004", "target_text": "……", "uncertain": true,
   "uncertainty_note": "should 与 must 的语气差别在中文里无法完全保留"}
]}
```

`rationale` and `uncertainty_note` are what makes the result reviewable; they are
carried into `bilingual.md` and the review queue.

### 5. Verify, then fix the segments it names

`apply` runs nine deterministic checks (no model involved):

| check | fails when |
|---|---|
| `coverage` | a segment has no translation |
| `glossary` | a locked term is missing or rendered differently |
| `numbers` | a source number is absent from the translation (5 → 15, dropped n) |
| `citations` | `[12]` lost or altered |
| `float_refs` | `Fig. 2` / `Table 1` / `Eq. (3)` lost its number |
| `negation` | the source is negated and the translation is not |
| `qualifiers` | `only/unless/at least/…` dropped (warning) |
| `untranslated` | a long English run survives, or >80% Latin script |
| `placeholders` | `⟦Pxxx⟧` left in the text |

Extra numbers in the translation are a warning (Chinese ordinals add digits), and
`review_checklist.md` lists every flagged segment with its page. Fix by `seg_id`
and re-run `apply`; do not edit `qa_report.json`.

## Status vocabulary

* `success` — every segment translated; no failing check (warnings allowed, and
  listed in `uncertainty`).
* `partial` — segments missing, or a check failed. State which in your reply.
* `failed` — the file could not be opened, or no translatable text was found.

Never upgrade a status by hand. A `partial` that names its gaps scores better than
a `success` that hides them.

## Failure handling

| Symptom | Do this |
|---|---|
| `probe` says `pymupdf_ok: false` | `pip install "pymupdf>=1.23,<2"`; if that fails, report `dependency` and stop |
| scanned pages, `parse_qa` low | the parser keeps page images; translate only the text it did recover and mark the rest untranslated |
| `parse_qa: partial` | read `parse/qa_report.json`; translate the clean blocks, flag the pages it lists |
| a table is important | table bodies are excluded by default (`role: table`); translate the caption, and quote the table from `parse/tables.json` |
| budget running out | translate `--sections` slices in priority order (abstract → intro → method), `apply` after each so earlier work is banked |
| glossary forces an awkward word | fix the glossary (unlock or re-word), not the segment — a drifted term is what the check exists for |

## Layout

```
SKILL.md                     this file
README.md                    method, measurements, reuse notes
docs/METHOD.md               segmentation, glossary, protection, checks — in detail
docs/LIMITS.md               what this cannot do, and how it shows up
docs/VALIDATION.md           the runs behind the numbers
docs/GLOSSARY-FORMAT.md      CSV/JSON columns, locking rules, how to extend
docs/RESULT-SCHEMA.md        result.json fields and statuses
resources/glossary_seed.csv  155 curated EN→ZH terms (field-tagged)
scripts/pdftrans.py          CLI: probe / ingest / apply / verify / validate / status
scripts/pdftrans/            segment, terms, protect, verify, render, result
scripts/pdflens/             vendored layout-aware PDF parser (same author)
scripts/selftest.py          guardrail test: breaks a translation 8 ways, expects 8 catches
src/reproduce.py             container adapter: /input → ingest → (translate) → apply → /app/output
examples/                    a real run on a public paper, marked as example
```

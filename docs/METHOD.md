# Method

Every rule below exists because of a concrete failure seen on a real paper. The
pipeline is `read → segment → glossary → protect → (translate) → restore → verify →
render → result`.

## 1. Read

`scripts/pdflens` is a layout-aware parser (same author, extracted from
`paper-pdf-reader`). It gives blocks with page, bbox, reading order, role:

* **columns** — x-occupancy finds gutters (a ≥5 pt strip with <12% coverage and a
  clear run over ≥50% of the body height); full-width elements cut the page into
  bands; order is `(band, column, baseline, x)`;
* **paragraphs** — split on column change, baseline jump, style change, bullet,
  first-line indent against the block's own left edge, or a sentence end on a full
  line; hyphen joins keep the hyphen for compounds (`self-`, `English-to-German`);
* **structure** — headings by size/weight/numbering cross-checked with the PDF
  outline; captions matched to their float; references split entry by entry;
* **tables** — line grid → whitespace → horizontal-rule rebuild (booktabs); cells
  keep their bbox; a table covering the page or made of prose sentences is rejected;
* **scanned pages** — triaged, rendered, and OCR'd only if a backend exists.

Why this matters for translation: a two-column paper read line-by-line produces
sentences stitched from two different paragraphs, and no amount of good Chinese
fixes a wrong source sentence.

## 2. Segment

A translation unit is one sentence group of one printed paragraph. Rules:

1. **Banner exclusion** — anything above the title on page 1 (arXiv licence note,
   journal header) is not part of the paper.
2. **Continuation merge** — a body block ending without terminal punctuation,
   followed on the same page and section by a block starting lowercase, is one
   sentence the layout split. It is merged **before** numbering so ids never move.
3. **Split** — at `. ! ? ;` followed by a capital/digit/bracket, with abbreviations
   (`et al.`, `e.g.`, `Fig.`, `Eq.`, `vs.`, `approx.` …) protected; CJK sources split
   at `。！？；`.
4. **Size** — sentences are packed to ≥80 chars and cut at ≤420 chars (hard cut at
   a space if a single sentence is longer).
5. **Identity** — `S001…Snnn` in reading order, plus `page`, `bbox`, `block_id`,
   `role`, `section`, `part/parts` for a split paragraph.

Roles translated: `title`, `heading`, `body`, `caption`, `reference`.
Skipped: `authors`, `affiliation`, `contact`, `figure`, `figure_label`,
`formula`, `table` (its caption is translated; the grid is exported separately),
`furniture`. Footnotes are opt-in (`--with-footnotes`).

Chunks (`work/chunks/C01.json`) pack segments to ≤4000 chars and carry
`prev_context` — the two preceding segments — so a pronoun at the start of a batch
still has its antecedent.

## 3. Glossary

Candidates, in three passes:

* **acronyms** — `[A-Z]{2,6}` with ≥1 occurrence, plus `(full name)` / `ACR (full)`
  expansions;
* **phrases** — 2–4 word sequences over lowercase/hyphenated tokens, ≥`--min-term-count`
  occurrences, filtered by a stop-word head/tail list, de-duplicated against longer
  phrases;
* **compounds** — `word-word` forms with a non-stop first token.

Hygiene (learned the hard way): fragments are dropped — anything starting or ending
with `-`, starting with a stop word (`the-art` out of `state-of-the-art`), or a
substring of a curated seed term (`Multi-Head` out of `multi-head attention`).

Then the **seed** (`resources/glossary_seed.csv`) is merged: a term that exists in
the seed is `locked` with its Chinese form, even if it occurs once. A term only in
the document stays `locked: false` until a human (or the agent) fills `zh` and
locks it.

**Enforcement model.** Each segment records which locked terms occur in it
(word-boundary match, plural-tolerant). The check requires the locked Chinese form
(or a declared alias) to appear in the translation of that segment. That is the
whole mechanism — no prompt, no "please be consistent".

**Scope.** The glossary is extracted from the whole document even when only one
section is translated, so the abstract and the conclusion cannot diverge.

## 4. Protection

Before translation, these spans become `⟦P001⟧`, `⟦P002⟧`…:

| type | example |
|---|---|
| url | `https://…`, `doi:10.1000/xyz` |
| citation | `[12]`, `[3, 5–7]` |
| author_year | `(Vaswani et al., 2017)` |
| eq_ref | `Eq. (3)`, `Equation 12` |
| float_ref | `Fig. 2`, `Table 1a`, `Appendix B` |
| math | `$x^2$`, `O(n log n)` |
| measure | `28.4`, `5 mg`, `0.9%`, `3.5 days` |
| number | any remaining numeric token |

Overlapping matches are resolved longest-first, left-to-right. `apply` restores the
original strings and reports, per segment, which placeholders were dropped
(`missing`) or invented (`leaked`). A dropped placeholder is a hard failure, because
the number it carried is now missing from the Chinese.

## 5. Verification

Nine checks, all decidable, no model:

| check | rule | level |
|---|---|---|
| coverage | every segment has non-empty `target_text` | fail |
| glossary | every locked term in the source appears (or an alias) | fail |
| numbers | multiset of source numbers ⊆ target numbers | fail |
| numbers (extra) | target numbers not in the source | warn |
| citations | every `[n]` keeps its digits | fail |
| float_refs | `Fig. 2` → number present and a 图/表/式 cue near it | fail / warn |
| negation | source has a negation cue ⇒ target has one | fail |
| qualifiers | `only/unless/at least/both/…` ⇒ Chinese cue | warn |
| untranslated | no 6+ word Latin run; Chinese ≥20% of letters | warn / fail |
| placeholders | no `⟦Pxxx⟧` left | fail |
| length | `len(zh)/words(en) ∈ [0.35, 4.0]` | warn |
| duplicates | two segments with identical Chinese (≥40 chars) | reported |

Negation cues: `not, no, never, none, neither, nor, without, cannot, fail to,
unable, absent, lack, exclude, rather than, instead of, hardly, rarely, few, little`
↔ `不, 未, 无, 没有, 并非, 非, 不能, 无法, 缺乏, 缺失, 排除, 而不, 绝不, 从未, 少有, 罕见`.

The rules are deliberately asymmetric where the languages are: extra digits are
only a warning (Chinese ordinals add them), and qualifiers are a warning because
Chinese can carry "only" in word order rather than a word.

## 6. Rendering

* `bilingual.md` — per segment: id + page + status mark, the English paragraph as a
  block quote, then the Chinese; `译法依据` when the translator supplied a rationale;
  `核验：…` for flagged segments.
* `bilingual.html` — two columns, flagged rows tinted, one anchor per segment id.
* `translated.md` — Chinese only, page markers kept, headings mapped to `##/###`.
* `bilingual.json` — the machine-readable pair (page, bbox, role, section, terms,
  rationale, status).
* `review_checklist.md` — fails first, then warns, then glossary inconsistencies.

## 7. result.json

`ingest` writes a `partial` skeleton (so a killed run still leaves a valid file);
`apply` finalises it: counts, coverage, glossary coverage, verification summary,
uncertainty list, artifact paths, and one entry per declared `output_contract`
field. A field the tool can derive (`translated_title`, `segments`, `glossary`,
`qa`, `coverage`, `page_count`) is filled; a free-text field stays
`requires_reading` until it is answered with `--answers`.

Status: `success` only when nothing is missing and no check fails. One warning is
allowed and listed; a failing check makes the whole run `partial`.

## Tuning for a new corpus

* long sentences in German/Russian sources → raise `--max-chars` to 600;
* dense two-column layouts with a 10 pt gutter → `layout.detect_columns`
  `empty_threshold` 0.12 → 0.18;
* a field with strong conventions (chemistry, clinical) → replace
  `resources/glossary_seed.csv` and raise `--min-term-count` to 2;
* translation budget tight → `--sections "Abstract,Introduction,Conclusion"` first,
  `apply`, then continue; each `apply` banks its output.

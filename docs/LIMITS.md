# Limits

Observed behaviour, not disclaimers: each entry says what the output looks like
when the limit is hit, so a reviewer can tell a limit from a bug.

## Source and parsing

* **A scan without OCR has no text to translate.** Those pages are triaged,
  rendered to `ocr/page-NNN.png`, listed in `parse/qa_report.json`, and stay
  untranslated (`coverage` < 1). With `PDFLENS_OCR_CMD` set they go through OCR and
  are tagged `source: ocr`.
* **Glyphs without a Unicode mapping** (older Type1 fonts) come out as `U+FFFD`.
  They are counted and located; a paragraph containing them may translate oddly,
  and `parse_qa` says `partial` rather than pretending.
* **Tables are not translated cell by cell.** The caption is translated; the grid
  is exported to `parse/tables.json` (plus Markdown and HTML) for reference. A task
  that demands the table body be translated has to work from that grid.
* **Figures** are cropped, not read. Text printed inside a figure is labelled
  `figure_label` and excluded; translating axis labels is out of scope and guessing
  them from an image is worse than skipping them.
* **Formulas** are protected as opaque spans (`⟦Pxxx⟧`) so they survive; they are
  not converted to LaTeX and not explained.

## Segmentation

* A sentence is cut at 420 characters when it is genuinely longer (legal prose,
  long enumerations). The halves keep `part/parts` and stay adjacent, but a
  translation of a half can read incomplete.
* When a layout has a narrow sidebar holding under 6% of the characters it folds
  into the main column; a sidebar with real content should be captured with
  `--pages` or translated separately.
* Author contribution notes, licence banners and footnotes are excluded by default.
  `--with-footnotes` brings footnotes back; nothing else needs them.

## Glossary

* **A lock is binding.** If `novel` is locked to 新颖, a sentence where 新的 reads
  better will still fail until the glossary changes. That is the design: fix the
  glossary, not the sentence. (`novel` was removed from the seed for this reason.)
* Terms match on word boundaries with plural tolerance. A term inside a hyphenated
  compound (`self-attention` vs `attention`) matches both, so one sentence can
  require two strings; usually harmless, occasionally redundant.
* Automatic extraction is a candidate list, not a terminology standard. Domain
  words that occur once and are not in the seed stay `locked: false` and are not
  enforced.

## Verification

* The checks are **syntactic**. They cannot tell whether a Chinese sentence means
  the same thing; they can only tell whether the mechanically checkable parts
  survived. A fluent, wrong translation of a sentence with no numbers, no negation
  and no locked terms passes; that is why `bilingual.md` exists.
* Negation detection is cue-based. A Chinese construction outside the cue list is a
  false positive.
* `qualifier` is a warning by design: Chinese often carries "only"/"both" in word
  order rather than in a word.
* The length ratio flags truncation and padding, not quality.

## Language pair

* `en → zh` is the implemented direction (glossary, negation cues, residue checks).
  `zh → en` needs the cue lists swapped; there is no model here to retrain, only
  `verify.NEG_EN/NEG_ZH` and `QUAL_EN/QUAL_ZH`.
* Mixed-language papers work but produce odd glossary candidates.

## Budget

* The platform budget is 64 model requests / 900 s. `ingest` is local and cheap;
  the budget goes to translation. A 480-segment paper at 4000 characters per batch
  needs about 12 batches, which fits. A 200-page book does not: use `--sections`
  and bank each slice with `apply`.

## Not attempted

* Literary or legal quality judgements.
* Merging terminology across several papers.
* Re-typesetting the translation into the original layout; `bilingual.html` is a
  reading aid, not a facsimile.

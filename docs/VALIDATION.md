# Validation record

Everything below is reproducible with the commands shown. The numbers come from
runs of this repository on public arXiv papers — not from the platform, and not
from any official case.

## 1. Guardrails fire (the important one)

```bash
python3 scripts/selftest.py
```

It builds a small synthetic paper, translates it correctly, then breaks the
translation eight ways and asserts that the intended check catches each break.

```
synthetic document: 6 segments, 12 glossary entries (8 locked)

case                           | expected | actual | fired     | ok
----------------------------------------------------------------
baseline: correct translation  | pass     | pass   | -         | yes
drop a number (512)            | fail     | fail   | number    | yes
flip negation (not -> omitted) | fail     | fail   | negation  | yes
term drift (编码器 -> 编码程序)       | fail     | fail   | glossary  | yes
lose citation [12]             | fail     | fail   | citation  | yes
lose figure reference          | fail     | fail   | float_ref | yes
leave English untranslated     | fail     | fail   | untranslated | yes
omit a segment                 | fail     | fail   | coverage  | yes
```

A guardrail that never fails is decoration; this is the test that says these are
not decoration.

## 2. Segmentation on real papers

```bash
for f in attention bert resnet; do
  python3 scripts/pdftrans.py ingest $f.pdf -o out_$f --skip-refs
done
```

| paper | pages | segments | chunks | glossary (locked) | tables | figures | refs | continued | parse QA |
|---|---|---|---|---|---|---|---|---|---|
| attention.pdf (single column) | 15 | 225 | 7 | 72 (57) | 4 | 6 | 40 | 0 | success |
| bert.pdf (two columns, booktabs) | 16 | 421 | 13 | 98 (71) | 5 | 5 | 77 | 1 | success |
| resnet.pdf (two columns, 13 tables) | 12 | 481 | 12 | 93 (59) | 12 | 7 | 50 | 1 | partial¹ |

¹ 48 characters (0.1%) have no Unicode mapping in ResNet's Type1 fonts; the parser
locates them instead of guessing. Segmentation is unaffected.

"continued" counts a sentence that ran over a page break and was re-joined before
numbering — the failure mode that otherwise produces two half sentences.

## 3. A real translation, end to end

```bash
python3 scripts/pdftrans.py ingest attention.pdf -o out --sections "Abstract"
# translate work/chunks/C01.json (16 segments) -> translations.json
python3 scripts/pdftrans.py apply -o out --translations translations.json \
        --case examples/case.example.json --answers examples/answers.example.json
python3 scripts/pdftrans.py validate -o out --case examples/case.example.json
```

| metric | value |
|---|---|
| segments / translated | 16 / 16 |
| coverage | 1.0 |
| glossary | 1.0 (22 observed locked terms, all consistent) |
| numbers · citations · float refs · negation · placeholders | 1.0 each |
| qualifiers | 1 warning (`both … and` rendered as 无论…还是…) |
| status | `success`, 1 item in the review queue |
| validate | `valid: true`, 6 contract fields |

The output is committed under `examples/example-output/` (bilingual pair, QA
report, result.json) and marked as an example, not an official case result.

## 4. Things checked by hand

| what | how | outcome |
|---|---|---|
| column order | read `bilingual.md` of bert.pdf against the PDF | no interleaving; right column continues the sentence from the left |
| term enforcement | rename 编码器 → 编码程序 in one segment | segment fails with `term 'encoder' -> '编码器' missing`, run drops to `partial` |
| number protection | delete `512` from a translated segment | `number` check fails; the placeholder kept 28.4/41.8 intact elsewhere |
| citation | drop `[12]` | `citation` check fails |
| figure reference | `Fig. 2` → 下图 | `float_ref` fails (number 2 missing) |
| untranslated residue | paste the English sentence into the target | `untranslated` fails at 100% Latin script |
| glossary scope | translate only the Abstract | glossary still built from the whole paper (89 entries), so 编码器 matches §3 |
| contract | leave `uncertainty` unanswered | `validate` returns `valid: false` naming the field |

## 5. Cost

* `ingest` is local and model-free: 2–7 s per paper on this machine (figure crops
  dominate).
* Translation is the only model cost. At ≤4000 characters per batch, a 225-segment
  paper is 7 batches, a 481-segment paper 12 — inside a 64-request budget with room
  for the QA loop.
* Output size: 1–3 MB per paper, mostly `parse/figures/*.png`.

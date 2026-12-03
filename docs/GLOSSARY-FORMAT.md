# Glossary format

Two files, same content: `work/glossary.csv` (for humans) and `work/glossary.json`
(for the verifier). The verifier only reads the JSON; the CSV is the editing surface.

## CSV columns

| column | meaning | editable |
|---|---|---|
| `en` | the English term as it appears (case-insensitive, word-boundary, plural-tolerant) | yes |
| `zh` | the locked Chinese form; empty means "not locked" | **yes** |
| `locked` | `1` = enforced in every segment containing the term | **yes** |
| `count` | occurrences found in the document | no |
| `pages` | pages where it occurs | no |
| `source` | `seed` / `acronym` / `phrase` / `compound` — where the candidate came from | no |
| `field` | discipline tag from the seed (`ml`, `nlp`, `cv`, `bio`, `chem`, `general`) | yes |
| `expansion` | full form of an acronym, when the paper spells it out | no |

## JSON

```json
{"entries": [
  {"en": "encoder", "zh": "编码器", "locked": true, "count": 41,
   "pages": [3, 4, 5], "source": "seed", "field": "ml", "expansion": "",
   "note": "", "aliases": ["编码机"]}
]}
```

`aliases` is optional: extra Chinese strings that also count as correct for the
term. A segment passes when either `zh` or one of the aliases appears.

## Rules that make it work

1. **Lock what is stable.** Nouns of the field: `encoder`, `attention`,
   `self-attention`, `dropout`, `ablation study`. Do not lock adjectives whose
   Chinese depends on the noun (`novel`, `robust`, `significant`); a lock there
   forces awkward sentences and the check then punishes good translation.
2. **One term, one form.** If both `self-attention` and `attention` are locked,
   `自注意力` contains `注意力`, so a sentence satisfies both. That is intended.
3. **Nesting is fine when it is consistent.** `multi-head attention` → `多头注意力`
   and `attention` → `注意力` coexist. `attention` → `关注度` in one section and
   `注意力` in another is exactly the drift the check exists to catch.
4. **Use aliases instead of unlocking.** If a caption legitimately uses another
   form, add it to `aliases`; enforcement stays on.
5. **The seed is a starting point.** `resources/glossary_seed.csv` carries 155
   entries across ML/NLP/CV/bio/chem. Delete what your field does not use. A locked
   term that never occurs costs nothing; a locked term used in another sense costs a
   lot.

## Extending the seed

```bash
printf 'graph neural network,图神经网络,ml,\n' >> resources/glossary_seed.csv
```

Re-run `ingest`; the row is picked up when the term occurs in the paper.

## Locking during a run

```bash
python3 scripts/pdftrans.py ingest paper.pdf -o out
# edit out/work/glossary.csv: fill zh, set locked=1
python3 scripts/pdftrans.py apply -o out --translations work/translations.json
```

`ingest` rewrites the CSV, so edit **after** ingest and before `apply`. `apply` never
rewrites the glossary.

# Example

Everything here is an **example**. The output files were produced by running this
skill on a public arXiv paper (*Attention Is All You Need*, abstract section) so a
reviewer can see the shapes without running anything. They are **not** official
case results and **not** pre-made answers: the skill translates whatever PDF it is
given at execution time.

| file | what it is |
|---|---|
| `case.example.json` | a case file with an `output_contract`, showing how task questions map onto `result.json → contract` |
| `answers.example.json` | the free-text contract field (`translated_abstract`) answered by the agent |
| `translations.example.json` | the 16 translated segments in the input format (`seg_id` + `target_text` + `rationale`) |
| `example-output/bilingual.example.md` | the bilingual pair, first 70 lines |
| `example-output/qa_report.example.json` | the nine checks with per-segment issues (trimmed to 6 segments) |
| `example-output/result.example.json` | `result.json` from that run |

## Run it yourself

```bash
pip install -r ../requirements.txt
curl -L https://arxiv.org/pdf/1706.03762v7 -o attention.pdf

python3 ../scripts/pdftrans.py ingest attention.pdf -o out --sections "Abstract"
python3 ../scripts/pdftrans.py apply -o out \
    --translations translations.example.json \
    --case case.example.json --answers answers.example.json
python3 ../scripts/pdftrans.py validate -o out --case case.example.json
python3 ../scripts/pdftrans.py status -o out
```

Expected: `status: success`, `qa: warn` (one qualifier), `valid: true` with six
contract fields. The translations in `translations.example.json` are the ones that
produced `example-output/`, so the numbers line up.

## What the example demonstrates

1. **One command in, structured output out.** `ingest` needs a PDF path; `apply`
   needs the translations; nothing else is hand-assembled.
2. **The contract is answered where it can be.** `translated_title` is derived from
   the translated title segment; `translated_abstract` is answered from
   `bilingual.md`; an unanswered field would keep `validate` red.
3. **Every segment is traceable.** `bilingual.md` shows `S003 · p1` above each pair,
   and `bilingual.json` carries the bbox for the same id.
4. **Failures are specific.** The one warning says which segment, which check, and
   why (`both … and` expressed by 无论…还是…, which the cue list does not know).

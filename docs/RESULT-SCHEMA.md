# result.json

```json
{
  "case_id": "example-translate-001",
  "status": "success",
  "status_reason": "all segments translated and verified; 1 segment(s) flagged for review",
  "source": {"file": "attention.pdf", "sha256": "bdfaa68d…", "pages": 15},
  "document": {"title": "Attention Is All You Need", "title_zh": "注意力即你所需"},
  "translation": {"segments": 16, "translated": 16, "language_pair": "en->zh",
                  "chars_source": 2065, "chars_target": 1180},
  "coverage": {"rate": 1.0, "missing": []},
  "glossary": {"entries": 89, "locked": 65,
               "coverage": {"locked_terms": 65, "terms_observed": 22,
                            "terms_fully_consistent": 22, "inconsistent": {}}},
  "verification": {"status": "warn", "fails": 0, "warns": 1,
                   "checks": [{"id": "glossary", "status": "pass", "metric": 1.0,
                               "detail": "locked terms rendered with the locked Chinese form"}],
                   "review_queue": [{"seg_id": "S009", "check": "qualifier", "level": "warn"}]},
  "contract": {"translated_title": {"status": "provided", "value": "注意力即你所需"},
               "translated_abstract": {"status": "answered", "value": "…"}},
  "evidence": {"policy": "every segment carries page (1-based) + bbox + block id; see segments.jsonl"},
  "uncertainty": [{"seg_id": "S009", "page": 1, "check": "qualifier", "level": "warn",
                   "detail": "strong qualifier may have been dropped"}],
  "artifacts": {"bilingual_md": "bilingual.md", "qa_report": "qa_report.json"},
  "run": {"started": "…", "finished": "…", "tool": "pdftrans 1.0"}
}
```

## Status

| value | meaning | who sets it |
|---|---|---|
| `success` | every segment translated, no failing check, no contract field left `requires_reading` | `apply` |
| `partial` | segments missing, a check failed, or a contract field is still `requires_reading` | `apply` |
| `failed` | file unreadable, or no translatable text | `ingest` / `apply` |

`success` may still carry warnings. They are enumerated in `uncertainty` and in
`review_checklist.md`; a warning never hides behind a green status. An unanswered
contract field downgrades the run on purpose: `status` and `validate` must never
disagree, otherwise the reviewer has to guess which one to believe.

## contract

One entry per field of `/input/case.json → output_contract` (also accepted:
`outputContract`, `outputs`, `required_fields`, `answer_schema`):

* `{"status": "provided", "value": …}` — derived by the tool: `translated_title`,
  `segments`, `glossary`, `qa`, `coverage`, `page_count`, `uncertainty`.
* `{"status": "answered", "value": …}` — supplied by the agent through
  `apply --answers answers.json`, written from `bilingual.md`.
* `{"status": "requires_reading", "value": null, "why": …}` — nobody answered it;
  `validate` fails while any remain.

## validate

```bash
python3 scripts/pdftrans.py validate -o out --case /input/case.json
```

It checks: the file is JSON; `case_id` and a legal `status` exist; every contract
field is provided or answered; every artifact path resolves. Exit code 1 with the
problem list, which is exactly what a submission wrapper should surface.

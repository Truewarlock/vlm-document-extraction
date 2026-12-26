# Evaluation

The test set lives in `data/testset/`, which git ignores. Each file has a label with the same name:

```text
data/testset/
├── lidl-01.jpg
├── lidl-01.json         # finished label: used
├── enel-01.png
└── enel-01.draft.json   # unchecked draft: ignored
```

## Labelling

1. Copy JPG, PNG or PDF files into `data/testset/`. Copy them, because files in the inbox are moved.
2. Run `uv run python eval/run_eval.py --draft`. It never overwrites a label or a draft.
3. Correct **every field** of each draft against the document, not only the ones that look wrong. The draft comes from the model being measured, so a missed error counts as a correct answer.
4. Rename `name.draft.json` to `name.json`.

## Label format

The same fields as the model's output, see `src/document_extractor/schema.py`:

```json
{
  "document_type": "receipt",
  "vendor": "MAGAZIN EXEMPLU SRL",
  "vendor_tax_id": "RO00000000",
  "document_date": "2026-04-03",
  "due_date": null,
  "currency": "RON",
  "items": [
    {"description": "Paine alba", "quantity": 2, "unit_price": 4.5, "line_total": 9.0},
    {"description": "Discount", "quantity": null, "unit_price": null, "line_total": -1.0}
  ],
  "total": 8.0,
  "warranty_months": null
}
```

- Use `null` for anything not printed or not readable by you. This is how invented values are found.
- `document_type` is `receipt`, `bill` or `other`.
- `total` is the total of this document. On a bill with an older balance, leave that balance out.
- Delete the whole `items` entry to skip scoring items. An empty list means "no items printed".

Include difficult documents: faded, torn, cropped, long, discounted, and bills with an older balance.

## Measuring

```powershell
uv run python eval/run_eval.py                                # print only
uv run python eval/run_eval.py --save                         # also add to results.md
uv run python eval/run_eval.py --model qwen3-vl:8b-instruct   # compare another model
```

- **Correct:** the field matches the label. A failed extraction counts as wrong for every field.
- **Invented:** the model gave a value where the label says `null`.
- `vendor` ignores case and punctuation, `vendor_tax_id` ignores an `RO` prefix, and `items` compares only the line totals.

`results.md` holds counts only. Raw model output goes to `data/eval/`, which git ignores.

**Auto-accepted** documents are those that pass every rule in `src/document_extractor/validate.py`. The plan's target is that at least 95% of them have a correct total, date and currency.

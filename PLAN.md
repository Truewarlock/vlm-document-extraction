# document-extractor: project plan

Drop a receipt, bill, screenshot or PDF into a folder. A local vision-language model extracts the data, code validates it, and the result lands in a searchable database. Nothing leaves the PC.

## 1. Scope

**Version 1 includes**
- Receipts and bills, in Romanian and English
- JPG, PNG and PDF files
- Extraction, validation, storage, search and a manual review page

**Version 1 leaves out**
- Agents, vector search, fine-tuning, Docker, user accounts, cloud APIs

**Version 1 is successful when**, on a test set of at least 30 real documents:
- Total, date and currency are each correct on at least 90% of documents
- At least 95% of auto-accepted documents have a correct total, date and currency
- A typical one-page document takes under 30 seconds

These are starting targets. Adjust them after the first measurement in Milestone 1.

## 2. Hardware and stack

Target machine: Windows, Intel i9, RTX 2070 SUPER (8 GB VRAM).

| Part | Choice |
|---|---|
| Model runner | Ollama |
| Vision model | `qwen3-vl:4b-instruct` (compare with `qwen3-vl:8b-instruct`) |
| Language | Python 3.12, managed with uv |
| PDF handling | pypdfium2 |
| Image preparation | Pillow |
| Validation | Pydantic |
| Database | SQLite with FTS5 |
| Folder watching | watchdog |
| Interface | Streamlit |
| Tests | pytest |

### Install location: drive D only

**Rule:** everything added for this project goes in one new folder, `D:\document-extractor\`, except the models, which go in the existing Ollama model folder `D:\LLM\models\` shared with other projects. Do not install tools, models, caches or data on drive C.

```text
D:\document-extractor\
├── repo\        # the git repository, including .venv, inbox and data
├── ollama\      # the Ollama program
└── uv\          # uv, Python versions and the package cache
```

Run this in PowerShell **before installing anything**:

```powershell
$root = "D:\document-extractor"
New-Item -ItemType Directory -Force "$root\repo","$root\ollama","$root\uv"

[Environment]::SetEnvironmentVariable("OLLAMA_MODELS", "D:\LLM\models", "User")
[Environment]::SetEnvironmentVariable("UV_CACHE_DIR", "$root\uv\cache", "User")
[Environment]::SetEnvironmentVariable("UV_PYTHON_INSTALL_DIR", "$root\uv\python", "User")
[Environment]::SetEnvironmentVariable("UV_INSTALL_DIR", "$root\uv\bin", "User")
```

Close PowerShell and open a new window so the settings apply. Then:

```powershell
# Ollama: run from the folder where OllamaSetup.exe was downloaded
.\OllamaSetup.exe /DIR="D:\document-extractor\ollama"

# uv
irm https://astral.sh/uv/install.ps1 | iex
```

If Ollama was already running, quit it from the system tray and start it again before pulling a model.

**Exceptions:** Windows still keeps a few small files on C, such as Ollama logs and settings, temporary files and the NVIDIA driver. Leave these where they are.

## 3. How it works

```text
inbox/ -> hash check -> prepare -> extract -> validate -> accepted
                                                      \-> needs review
```

1. **Ingest:** wait until the file has finished copying, hash it, and skip it if it is already known.
2. **Prepare:** use the text directly if a PDF has it. Otherwise render the pages to images. Rotate photos using their EXIF data and limit the image size.
3. **Extract:** send the text or images to the model with a JSON schema and temperature 0.
4. **Validate:** parse with Pydantic, then run the rules in section 5.
5. **Store:** save the data, raw model output, model name and prompt version.
6. **Review:** show doubtful documents next to their extracted fields for correction.

## 4. Data

### Extracted fields

| Field | Type | Notes |
|---|---|---|
| `document_type` | enum | `receipt`, `bill`, `other` |
| `vendor` | text or null | |
| `vendor_tax_id` | text or null | CUI/CIF on Romanian documents |
| `document_date` | date or null | Stored as `YYYY-MM-DD` |
| `due_date` | date or null | Bills only |
| `currency` | text or null | ISO code, such as `RON` or `EUR` |
| `total` | decimal or null | Never use float for money |
| `items` | list | Description, quantity, unit price, line total |
| `warranty_months` | integer or null | Only if printed on the document |

The model must return `null` for anything it cannot read. It must not guess.

### Tables

- **documents:** id, file hash, file path, status, extracted fields, created and updated times
- **items:** id, document id, description, quantity, unit price, line total
- **extractions:** id, document id, model, prompt version, raw output, duration, errors
- **corrections:** id, document id, field, old value, new value, time
- **documents_fts:** full-text index over vendor, item descriptions and document text

Document status: `pending`, `accepted`, `needs_review`, `reviewed`, `failed`.

Store money as whole minor units (45.90 RON becomes `4590`).

## 5. Validation rules

A document goes to **needs review** if any of these is true:

- Total, date or currency is missing
- The date is in the future or more than 10 years old
- The total is zero or negative
- The line items do not add up to the total, within 0.05
- Quantity x unit price does not match a line total, within 0.05
- The document type is `other`

If the output is not valid JSON, retry once, then mark the document as `failed`.

Cases to handle:
- Romanian number format: `1.234,56` means 1234.56
- Date format: `03.04.2026` is 3 April, not 4 March
- Discounts, SGR deposits and rounding, which can make the item sum differ from the total
- Bills with an older balance, where the amount due differs from the invoice total

Do not use the model's own confidence score to accept a document.

## 6. Repo structure

The repo lives in `D:\document-extractor\repo\`.

```text
repo/
├── README.md
├── PLAN.md
├── pyproject.toml
├── .gitignore
├── src/document_extractor/
│   ├── config.py        # paths, model name, limits
│   ├── ingest.py        # folder watching, hashing
│   ├── prepare.py       # PDF text, rendering, image cleanup
│   ├── extract.py       # Ollama call and prompt
│   ├── schema.py        # Pydantic models
│   ├── validate.py      # rules from section 5
│   ├── storage.py       # SQLite and search
│   ├── pipeline.py      # connects the steps
│   └── app.py           # Streamlit interface
├── eval/
│   ├── run_eval.py
│   └── results.md
├── tests/
├── inbox/               # ignored by git
└── data/                # ignored by git: database, files, test set
```

**Privacy:** add `inbox/`, `data/` and `*.db` to `.gitignore` before the first commit. Only commit made-up sample documents.

## 7. Milestones

### Milestone 0: check the model
- [ ] Create `D:\document-extractor\` and set the environment variables from section 2
- [ ] Install Ollama and uv on drive D
- [ ] Pull `qwen3-vl:4b-instruct` and check that `D:\LLM\models\` grows by a few GB
- [ ] Try 5-10 real documents from the command line
- [ ] Confirm with `ollama ps` that the model runs on the GPU

**Done when:** most totals and dates are read correctly by eye.

### Milestone 1: extract and measure
- [ ] Create the repo and `.gitignore`
- [ ] Write the Pydantic schema and the prompt
- [ ] Extract one image to valid JSON from a script
- [ ] Label at least 30 documents by hand
- [ ] Write `run_eval.py` to report accuracy per field and time per document
- [ ] Compare the 4B and 8B models and pick one

**Done when:** `eval/results.md` holds the first measured results.

### Milestone 2: full pipeline
- [ ] Add PDF support, both text and scanned
- [ ] Add the validation rules, with unit tests
- [ ] Add SQLite storage and duplicate detection
- [ ] Watch the inbox folder and process one file at a time

**Done when:** a dropped file appears in the database without any manual step.

### Milestone 3: interface
- [ ] Document list with filters and search
- [ ] Review page with the image beside editable fields
- [ ] Save every correction
- [ ] Totals by month and vendor, separately for each currency

**Done when:** a wrong document can be found and fixed without touching code.

### Milestone 4: finish version 1
- [ ] Tune the prompt using the most common errors
- [ ] Run the evaluation on documents not used for tuning
- [ ] Write the README: setup, screenshots, measured accuracy, known limits

**Done when:** the targets in section 1 are met, or the README explains the gap.

## 8. Risks

| Risk | Response |
|---|---|
| Misread digits | Sum checks, then OCR as a second opinion |
| Not enough VRAM | Smaller images, shorter context, stay on the 4B model |
| Long receipts lose detail | Split into overlapping sections and merge the items |
| Faded or blurry photos | Send to review and suggest a new photo |
| Prompt changes break other cases | Rerun the evaluation after every change |
| Project grows too large | Nothing from section 9 before version 1 is done |

## 9. After version 1

1. Reminders for bills and warranties
2. OCR cross-check for totals
3. CSV export
4. Semantic search with a small embedding model
5. Questions in plain language, such as "how much did I spend on groceries in March?"
6. Fine-tuning a small model on the saved corrections

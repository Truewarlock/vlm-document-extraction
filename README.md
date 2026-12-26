# document-extractor

Turn receipts and bills into searchable data, on your own PC. Drop in a photo, screenshot or PDF. A local vision-language model reads it, code checks the result, and anything doubtful is sent to you for review.

**Nothing leaves the PC:** no cloud API, no account and no usage statistics.

> **Status:** version 1 works from upload to review. Accuracy on real documents has not been measured yet, so check important values yourself.

![The Documents page, with a drop area, search, filters and a table of documents](docs/documents.png)

*All documents in these screenshots are made up.*

## What it does

- **Reads** receipts and bills in Romanian and English, from JPG, PNG and PDF files
- **Extracts** the vendor, tax ID, dates, currency, total, line items and warranty period
- **Checks** the result with fixed rules, and never relies on the model's own confidence
- **Finds** documents by vendor, item or text, with or without diacritics
- **Adds up** spending by month and vendor, separately for each currency
- **Spots duplicates**, both identical files and two photos of the same receipt
- **Keeps a history** of every model run and every correction

## How it works

```mermaid
flowchart TD
    A["Drop a file on the page<br>or into inbox/"] --> B{Seen before?}
    B -->|yes| C["Move to data/duplicates/"]
    B -->|no| D["Prepare<br>PDF text or page images"]
    D --> E["Extract<br>local model through Ollama"]
    E --> F{Valid answer?}
    F -->|no, after one retry| G[Failed]
    F -->|yes| H{Passes every check?}
    H -->|yes| I[Accepted]
    H -->|no| J[Needs review]
    G --> K[You correct it]
    J --> K
    K --> L[Reviewed]
```

Two programs share one database. The interface can be closed while the pipeline keeps working.

```mermaid
flowchart LR
    UI["Interface<br>Streamlit"] -->|new files| IN["inbox/"]
    IN --> P[Pipeline]
    P <-->|images or text,<br>JSON back| M["Ollama<br>qwen3-vl 4B"]
    P -->|results| DB[(SQLite)]
    DB <-->|search, review| UI
```

### What gets sent to review

A document needs review if any of these is true:

- The total, date or currency is missing
- The date is in the future or more than 10 years ago
- The total is zero or negative, or cannot be checked against the items
- The items do not add up to the total
- Quantity x unit price does not match an item's amount
- It is neither a receipt nor a bill

The review page shows the document next to its data. In this staged example, the total was read as 146.50 instead of 140.50, and the sum check caught it:

![The review page, with a receipt beside an editable form and a warning that the items do not add up](docs/review.png)

## Setup

You need:

- Windows. Other systems are untested, and `start.bat` only runs on Windows.
- A graphics card. It was built on an RTX 2070 SUPER with 8 GB of memory.
- [Ollama](https://ollama.com/download) and [uv](https://docs.astral.sh/uv/getting-started/installation/)
- About 3.5 GB of disk space for the model, plus the Python packages

```powershell
git clone https://github.com/Truewarlock/vlm-document-extraction.git
cd vlm-document-extraction
ollama pull qwen3-vl:4b-instruct
uv sync
uv run pytest
```

## Use

**Double-click `start.bat`.** It starts whatever is not running yet and opens http://localhost:8501. To stop, close the two minimized windows, "Document pipeline" and "Document interface".

Then drop files on the Documents page, or copy them into `inbox/`. The page updates by itself, and every page shows a warning while the pipeline is off.

Files leave `inbox/`: new ones move to `data/files/`, and copies of known ones to `data/duplicates/`.

<details>
<summary>Start the parts by hand</summary>

```powershell
uv run python -m document_extractor.pipeline                  # watch the inbox folder
uv run python -m document_extractor.pipeline --once           # process what is there, then stop
uv run python -m document_extractor.pipeline --retry-failed   # also try failed documents again
uv run python -m document_extractor.extract path/to/file.pdf  # show one result, store nothing
```

Open the interface from the repository folder, so that its settings apply (they limit it to this PC):

```powershell
uv run streamlit run src/document_extractor/app.py
```

To try another model, set `DOCUMENT_EXTRACTOR_MODEL` first, for example to `qwen3-vl:8b-instruct`.

</details>

## Known limits

- Accuracy is unmeasured. [eval/](eval/README.md) explains how to measure it on your own documents.
- Scanned PDFs can have at most 4 pages.
- Documents are processed one at a time. The first two real ones took about 5 seconds each on the graphics card above.
- There are no user accounts. The interface only accepts connections from the same PC.

## Project layout

| Path | Contents |
|---|---|
| `src/document_extractor/ingest.py` | Watches the inbox and identifies files |
| `src/document_extractor/prepare.py` | Turns files into text or images for the model |
| `src/document_extractor/extract.py` | Prompt and model call |
| `src/document_extractor/schema.py` | The fields to extract |
| `src/document_extractor/validate.py` | The checks |
| `src/document_extractor/storage.py` | Database and search |
| `src/document_extractor/pipeline.py` | Connects the steps |
| `src/document_extractor/presence.py` | Tells the interface whether the pipeline is running |
| `src/document_extractor/app.py` | Interface |
| `eval/` | Accuracy measurement |
| `tests/` | Automated tests |

More detail: [PLAN.md](PLAN.md) covers the design and milestones, and [SCALING.md](SCALING.md) how it could grow beyond one PC.

## Privacy

Your documents and the database stay in `inbox/` and `data/`, which git ignores along with `*.db`. If you contribute, only commit made-up sample documents.

# document-extractor

Drop a receipt, bill, screenshot or PDF into a folder. A local vision-language model extracts the data, code validates it, and the result lands in a searchable database. Nothing leaves the PC.

Status: working, but accuracy on real documents has not been measured yet. See [PLAN.md](PLAN.md).

## Setup

Install Ollama and uv as described in section 2 of the plan, then:

```powershell
ollama pull qwen3-vl:4b-instruct
uv sync
uv run pytest
```

## Use

Double-click `start.bat` to start everything and open the interface. To stop, close the two minimized windows, "Document pipeline" and "Document interface".

Or start the parts by hand:

```powershell
uv run python -m document_extractor.pipeline                  # watch the inbox folder
uv run python -m document_extractor.pipeline --once           # process what is there, then stop
uv run python -m document_extractor.pipeline --retry-failed   # also try failed documents again
uv run python -m document_extractor.extract path/to/file.pdf  # show one result, store nothing
```

Open the interface from this folder, so that its settings apply (they limit it to this PC):

```powershell
uv run streamlit run src/document_extractor/app.py
```

Drop files on the Documents page, or copy them into `inbox/`. Either way the pipeline must be running to process them. The page updates by itself, and every page shows a warning while the pipeline is off.

Files leave `inbox/`: new ones move to `data/files/`, and copies of known ones to `data/duplicates/`.

## Privacy

`inbox/`, `data/` and `*.db` are ignored by git. Only commit made-up sample documents.

# document-extractor

Drop a receipt, bill, screenshot or PDF into a folder. A local vision-language model extracts the data, code validates it, and the result lands in a searchable database. Nothing leaves the PC.

Status: dropped files are extracted, checked and stored; the interface is not implemented yet. See [PLAN.md](PLAN.md).

## Setup

Install Ollama and uv as described in section 2 of the plan, then:

```powershell
ollama pull qwen3-vl:4b-instruct
uv sync
uv run pytest
```

## Use

```powershell
uv run python -m document_extractor.pipeline                  # watch the inbox folder
uv run python -m document_extractor.pipeline --once           # process what is there, then stop
uv run python -m document_extractor.pipeline --retry-failed   # also try failed documents again
uv run python -m document_extractor.extract path/to/file.pdf  # show one result, store nothing
```

Files leave `inbox/`: new ones move to `data/files/`, and copies of known ones to `data/duplicates/`.

## Privacy

`inbox/`, `data/` and `*.db` are ignored by git. Only commit made-up sample documents.

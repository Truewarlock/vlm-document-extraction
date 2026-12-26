# document-extractor

Drop a receipt, bill, screenshot or PDF into a folder. A local vision-language model extracts the data, code validates it, and the result lands in a searchable database. Nothing leaves the PC.

Status: project scaffold only; the pipeline is not implemented yet. See [PLAN.md](PLAN.md).

## Setup

Install Ollama and uv as described in section 2 of the plan, then:

```powershell
ollama pull qwen3-vl:4b
uv sync
uv run pytest
```

## Privacy

`inbox/`, `data/` and `*.db` are ignored by git. Only commit made-up sample documents.

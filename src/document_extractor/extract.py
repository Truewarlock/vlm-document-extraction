"""Ollama call and prompt.

Try one file: uv run python -m document_extractor.extract path/to/receipt.jpg
"""

import sys
import time
from dataclasses import dataclass
from pathlib import Path

import httpx
import ollama
from pydantic import ValidationError

from document_extractor import config
from document_extractor.prepare import Prepared, prepare
from document_extractor.schema import Document

# Change this whenever PROMPT or the schema changes, so results stay comparable.
PROMPT_VERSION = "1"

PROMPT = """\
Extract the data from this document as JSON. It is in Romanian or English.

Copy only what is printed. Do not calculate or check any amount. Use null for anything \
missing or unreadable. Never guess.

Formats
- Numbers: write a plain decimal with a point and no thousands separator. Romanian \
documents print 1.234,56 for 1234.56 and 1.500,00 for 1500.00.
- Dates: write YYYY-MM-DD. Dates are printed day first: 03.04.2026 is 2026-04-03.
- currency: the ISO code of the printed currency. Lei is RON. Use null if no currency is \
printed.

Fields
- document_type: "receipt" for proof of a payment in a shop (bon fiscal), "bill" for an \
invoice or utility bill (factura), "other" for anything else.
- vendor: the business that issued the document, not the customer.
- vendor_tax_id: the vendor's CUI, CIF or VAT number, not the customer's.
- document_date: the date of issue.
- due_date: the payment deadline (scadenta), on bills only.
- items: one entry per printed product or service line, in order. Include deposits \
(garantie SGR) and discounts, with a negative line_total for a discount. If a line prints \
only one amount, it is the line_total, and quantity and unit_price are null. Leave out \
subtotals, VAT (TVA) summaries, payments, change and older balances.
- total: the amount printed next to TOTAL. VAT is already included in it. On a bill with an older balance \
(sold anterior), use the total of this invoice, without the older balance.
- warranty_months: the warranty period in months, only if printed.
"""


class ModelUnavailable(RuntimeError):
    """Ollama is not running or the model is not installed. The document is not at fault."""


@dataclass(frozen=True)
class Extraction:
    """One model run. `document` is None when `error` is set."""

    document: Document | None
    raw_output: str
    model: str
    prompt_version: str
    duration_seconds: float
    error: str | None = None


def extract(
    prepared: Prepared,
    *,
    model: str = config.MODEL,
    temperature: float = config.TEMPERATURE,
    client: ollama.Client | None = None,
) -> Extraction:
    client = client or ollama.Client(timeout=config.REQUEST_TIMEOUT_SECONDS)
    try:
        can_think = "thinking" in (client.show(model).capabilities or [])
    except ConnectionError as exc:
        raise ModelUnavailable("Ollama is not running") from exc
    except ollama.ResponseError as exc:
        raise ModelUnavailable(f"Cannot use {model}: {exc.error}") from exc

    started = time.perf_counter()
    try:
        response = _chat(client, prepared, model, temperature, can_think)
    except ConnectionError as exc:
        raise ModelUnavailable("Ollama is not running") from exc
    except (ollama.ResponseError, httpx.HTTPError) as exc:
        duration = time.perf_counter() - started
        error = f"The request failed: {exc or type(exc).__name__}"
        return Extraction(None, "", model, PROMPT_VERSION, duration, error)
    duration = time.perf_counter() - started
    raw = response.message.content or ""

    document, error = None, None
    if response.done_reason == "length":
        error = "The model reached the token limit before finishing"
    else:
        try:
            document = Document.model_validate_json(raw)
        except ValidationError as exc:
            error = str(exc)
    return Extraction(document, raw, model, PROMPT_VERSION, duration, error)


def _chat(
    client: ollama.Client, prepared: Prepared, model: str, temperature: float, can_think: bool
) -> ollama.ChatResponse:
    content = PROMPT
    if prepared.text:
        content += f"\nDocument text:\n{prepared.text}"
    return client.chat(
        model=model,
        messages=[{"role": "user", "content": content, "images": list(prepared.images)}],
        format=Document.model_json_schema(),
        # The thinking builds of qwen3-vl think even with think=False, and then return
        # no answer. The instruct builds reject think=True.
        think=True if can_think else None,
        options={
            "temperature": temperature,
            "num_ctx": config.CONTEXT_TOKENS,
            "num_predict": config.MAX_OUTPUT_TOKENS,
        },
    )


def main() -> int:
    if len(sys.argv) != 2:
        print("Usage: python -m document_extractor.extract FILE", file=sys.stderr)
        return 2
    result = extract(prepare(Path(sys.argv[1])))
    print(f"{result.model}, {result.duration_seconds:.1f} s", file=sys.stderr)
    if result.document is None:
        print(f"{result.error}\nRaw output: {result.raw_output}", file=sys.stderr)
        return 1
    sys.stdout.reconfigure(encoding="utf-8")
    print(result.document.model_dump_json(indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

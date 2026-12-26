"""Paths, model name and limits."""

import os
from decimal import Decimal
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
INBOX_DIR = PROJECT_ROOT / "inbox"
DATA_DIR = PROJECT_ROOT / "data"
DB_PATH = DATA_DIR / "documents.db"

# Override to compare models, e.g. DOCUMENT_EXTRACTOR_MODEL=qwen3-vl:8b-instruct
# The instruct build does not think: the default build is slower and can run out of tokens.
MODEL = os.environ.get("DOCUMENT_EXTRACTOR_MODEL", "qwen3-vl:4b-instruct")
TEMPERATURE = 0
RETRY_TEMPERATURE = 0.3
CONTEXT_TOKENS = 16384
MAX_OUTPUT_TOKENS = 4096  # includes the model's thinking
REQUEST_TIMEOUT_SECONDS = 180

MAX_IMAGE_SIDE = 1600  # pixels

# Ollama silently cuts input that exceeds the context, so refuse longer documents.
MAX_IMAGE_PAGES = 4
MAX_TEXT_CHARS = 20_000
MIN_PAGE_TEXT_CHARS = 50  # a PDF page with less text than this counts as a scan

MAX_PREVIEW_PAGES = 10

FILE_SETTLE_SECONDS = 2  # a file is complete when it has not changed for this long
LOCKED_FILE_SECONDS = 30  # how long --once waits for unfinished files
SCAN_SECONDS = 60  # safety net in case a folder event is missed
MODEL_RETRY_SECONDS = 30

AMOUNT_TOLERANCE = Decimal("0.05")
MAX_DOCUMENT_AGE_YEARS = 10

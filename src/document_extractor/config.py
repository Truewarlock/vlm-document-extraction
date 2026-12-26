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
CONTEXT_TOKENS = 8192
MAX_OUTPUT_TOKENS = 4096  # includes the model's thinking
REQUEST_TIMEOUT_SECONDS = 180

MAX_IMAGE_SIDE = 1600  # pixels

AMOUNT_TOLERANCE = Decimal("0.05")
MAX_DOCUMENT_AGE_YEARS = 10

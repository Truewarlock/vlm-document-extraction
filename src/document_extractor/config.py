"""Paths, model name and limits."""

import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
INBOX_DIR = PROJECT_ROOT / "inbox"
DATA_DIR = PROJECT_ROOT / "data"
DB_PATH = DATA_DIR / "documents.db"

# Override to compare models, e.g. DOCUMENT_EXTRACTOR_MODEL=qwen3-vl:8b
MODEL = os.environ.get("DOCUMENT_EXTRACTOR_MODEL", "qwen3-vl:4b")
TEMPERATURE = 0

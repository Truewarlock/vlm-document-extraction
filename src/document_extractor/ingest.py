"""File hashing. Folder watching follows with the pipeline (Milestone 2)."""

import hashlib
from pathlib import Path


def hash_file(path: Path) -> str:
    """Identify a file by its content, whatever its name."""
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()

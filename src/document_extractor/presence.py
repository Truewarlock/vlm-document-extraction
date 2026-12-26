"""Lets the interface see whether a pipeline is running.

A running pipeline holds a shared lock on a small SQLite file. The operating system releases
it when the program ends, also after a crash, so the answer is never out of date.
"""

import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path

from document_extractor import config


def _lock_path() -> Path:
    return config.DB_PATH.with_name("pipeline.lock")


@contextmanager
def pipeline_running() -> Iterator[None]:
    """Hold the lock. Several pipelines can hold it at once, for example one with --once."""
    path = _lock_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    # Waits if the interface is checking at this moment.
    with closing(sqlite3.connect(path, timeout=10, isolation_level=None)) as db:
        db.execute("BEGIN")
        db.execute("SELECT count(*) FROM sqlite_master").fetchone()  # takes the shared lock
        yield


def is_pipeline_running() -> bool:
    path = _lock_path()
    if not path.exists():
        return False
    with closing(sqlite3.connect(path, timeout=0, isolation_level=None)) as db:
        try:
            db.execute("BEGIN EXCLUSIVE")
        except sqlite3.OperationalError as exc:
            if exc.sqlite_errorcode == sqlite3.SQLITE_BUSY:
                return True
            raise
        return False

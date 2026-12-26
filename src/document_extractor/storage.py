"""SQLite storage and full-text search.

Money is stored as whole minor units (45.90 becomes 4590). Quantities and unit prices are
stored as decimal text, because energy prices have more than two decimals.

A connection belongs to one thread: the folder watcher and the interface each open their own.
"""

import json
import sqlite3
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum
from pathlib import Path

from document_extractor import config
from document_extractor.extract import Extraction
from document_extractor.schema import Document, Item
from document_extractor.validate import Issue

SCHEMA_VERSION = 1

SCHEMA = f"""
BEGIN IMMEDIATE;
CREATE TABLE IF NOT EXISTS documents (
    id INTEGER PRIMARY KEY,
    file_hash TEXT NOT NULL UNIQUE,
    file_path TEXT NOT NULL,
    status TEXT NOT NULL
        CHECK (status IN ('pending', 'accepted', 'needs_review', 'reviewed', 'failed')),
    issues TEXT NOT NULL DEFAULT '[]',
    document_type TEXT,
    vendor TEXT,
    vendor_tax_id TEXT,
    document_date TEXT,
    due_date TEXT,
    currency TEXT,
    total_minor INTEGER,
    warranty_months INTEGER,
    document_text TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS documents_status ON documents (status);
CREATE TABLE IF NOT EXISTS items (
    id INTEGER PRIMARY KEY,
    document_id INTEGER NOT NULL REFERENCES documents (id) ON DELETE CASCADE,
    description TEXT NOT NULL,
    quantity TEXT,
    unit_price TEXT,
    line_total_minor INTEGER
);
CREATE INDEX IF NOT EXISTS items_document ON items (document_id);
CREATE TABLE IF NOT EXISTS extractions (
    id INTEGER PRIMARY KEY,
    document_id INTEGER NOT NULL REFERENCES documents (id) ON DELETE CASCADE,
    model TEXT NOT NULL,
    prompt_version TEXT NOT NULL,
    raw_output TEXT NOT NULL,
    duration_seconds REAL NOT NULL,
    error TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS extractions_document ON extractions (document_id);
CREATE TABLE IF NOT EXISTS corrections (
    id INTEGER PRIMARY KEY,
    document_id INTEGER NOT NULL REFERENCES documents (id) ON DELETE CASCADE,
    field TEXT NOT NULL,
    old_value TEXT,
    new_value TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS corrections_document ON corrections (document_id);
-- The rowid is the document id. Diacritics are ignored: "paine" finds "pâine".
CREATE VIRTUAL TABLE IF NOT EXISTS documents_fts USING fts5 (
    vendor, items, document_text, tokenize = 'unicode61 remove_diacritics 2'
);
PRAGMA user_version = {SCHEMA_VERSION};
COMMIT;
"""


class Status(StrEnum):
    PENDING = "pending"
    ACCEPTED = "accepted"
    NEEDS_REVIEW = "needs_review"
    REVIEWED = "reviewed"
    FAILED = "failed"


@dataclass(frozen=True)
class StoredDocument:
    id: int
    file_hash: str
    file_path: Path
    status: Status
    issues: list[Issue]
    document: Document | None  # None until an extraction succeeds
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class Spending:
    month: str | None  # YYYY-MM
    vendor: str | None
    currency: str
    total: Decimal
    documents: int


class AlreadyReviewed(ValueError):
    """A person has checked this document, so a model run must not replace it."""


@dataclass(frozen=True)
class Correction:
    field: str
    old_value: str | None
    new_value: str | None
    created_at: str


class Storage:
    def __init__(self, path: Path = config.DB_PATH) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        # Transactions are explicit, see _transaction.
        self._db = sqlite3.connect(path, timeout=10, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        try:
            version = self._db.execute("PRAGMA user_version").fetchone()[0]
            if version not in (0, SCHEMA_VERSION):
                raise RuntimeError(f"{path} has unknown schema version {version}")
            self._db.execute("PRAGMA foreign_keys = ON")
            # Lets the interface read while the folder watcher writes.
            self._db.execute("PRAGMA journal_mode = WAL")
            if version == 0:
                self._db.executescript(SCHEMA)
        except BaseException:
            self._db.close()
            raise

    def __enter__(self) -> "Storage":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        self._db.close()

    def version(self) -> tuple[object, ...]:
        """A cheap value that changes when a document is added, extracted or reviewed."""
        return tuple(
            self._db.execute(
                """SELECT count(*), max(updated_at), (SELECT max(id) FROM extractions)
                FROM documents"""
            ).fetchone()
        )

    def add_file(self, file_hash: str, file_path: Path) -> int | None:
        """Register a new file as pending. Return None if its content is already known."""
        now = _now()
        with self._transaction():
            row = self._db.execute(
                """INSERT INTO documents (file_hash, file_path, status, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?) ON CONFLICT (file_hash) DO NOTHING RETURNING id""",
                (file_hash, str(file_path), Status.PENDING, now, now),
            ).fetchone()
        return row["id"] if row else None

    def find_by_hash(self, file_hash: str) -> StoredDocument | None:
        row = self._db.execute(
            "SELECT * FROM documents WHERE file_hash = ?", (file_hash,)
        ).fetchone()
        return self._load(row) if row else None

    def get(self, document_id: int) -> StoredDocument:
        return self._load(self._row(document_id))

    def save_extraction(
        self,
        document_id: int,
        extraction: Extraction,
        issues: Sequence[Issue] = (),
        document_text: str = "",
    ) -> Status:
        """Log a model run and store its result. Refuses to replace reviewed data."""
        if extraction.document is None:
            status = Status.FAILED
        else:
            status = Status.NEEDS_REVIEW if issues else Status.ACCEPTED
        with self._transaction():
            if self._row(document_id)["status"] == Status.REVIEWED:
                raise AlreadyReviewed(f"Document {document_id} was reviewed by hand")
            self._db.execute(
                """INSERT INTO extractions (document_id, model, prompt_version, raw_output,
                duration_seconds, error, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (
                    document_id,
                    extraction.model,
                    extraction.prompt_version,
                    extraction.raw_output,
                    extraction.duration_seconds,
                    extraction.error,
                    _now(),
                ),
            )
            self._db.execute(
                "UPDATE documents SET document_text = ? WHERE id = ?",
                (document_text, document_id),
            )
            self._write(document_id, extraction.document, status, issues)
        return status

    def save_review(self, document_id: int, corrected: Document) -> list[str]:
        """Store the checked values, log each change and return the changed fields."""
        with self._transaction():
            old = _field_values(self._load(self._row(document_id)).document)
            new = _field_values(corrected)
            changed = [field for field in new if new[field] != old[field]]
            now = _now()
            self._db.executemany(
                """INSERT INTO corrections (document_id, field, old_value, new_value, created_at)
                VALUES (?, ?, ?, ?, ?)""",
                [(document_id, field, old[field], new[field], now) for field in changed],
            )
            self._write(document_id, corrected, Status.REVIEWED, [])
        return changed

    def corrections(self, document_id: int) -> list[Correction]:
        rows = self._db.execute(
            """SELECT field, old_value, new_value, created_at FROM corrections
            WHERE document_id = ? ORDER BY id""",
            (document_id,),
        )
        return [Correction(**row) for row in rows]

    def search(self, text: str = "", status: Status | None = None) -> list[StoredDocument]:
        """Newest first. Every word must match the start of a word in the document."""
        conditions, values = [], []
        if text.strip():
            # Quoted, so that characters such as - and * are not read as FTS5 syntax.
            words = ['"' + word.replace('"', '""') + '"*' for word in text.split()]
            conditions.append(
                "id IN (SELECT rowid FROM documents_fts WHERE documents_fts MATCH ?)"
            )
            values.append(" ".join(words))
        if status:
            conditions.append("status = ?")
            values.append(status)
        where = f"WHERE {' AND '.join(conditions)}" if conditions else ""
        rows = self._db.execute(
            f"SELECT * FROM documents {where} ORDER BY id DESC", values
        ).fetchall()
        return [self._load(row) for row in rows]

    def spending(self) -> list[Spending]:
        """Totals of checked receipts and bills. Currencies are never added together."""
        rows = self._db.execute(
            """SELECT substr(document_date, 1, 7) AS month, vendor, currency,
                sum(total_minor) AS total_minor, count(*) AS documents
            FROM documents
            WHERE status IN ('accepted', 'reviewed') AND document_type IN ('receipt', 'bill')
                AND total_minor IS NOT NULL AND currency IS NOT NULL
            GROUP BY month, vendor, currency ORDER BY month DESC, vendor"""
        )
        return [
            Spending(
                row["month"],
                row["vendor"],
                row["currency"],
                _from_minor(row["total_minor"]),
                row["documents"],
            )
            for row in rows
        ]

    def possible_duplicates(self) -> dict[int, list[int]]:
        """Documents with the same date, total and currency, such as two photos of a receipt."""
        rows = self._db.execute(
            """SELECT a.id, b.id AS other FROM documents a JOIN documents b
            ON a.id != b.id AND a.document_date = b.document_date
                AND a.total_minor = b.total_minor AND a.currency = b.currency
            WHERE a.document_type != 'other' AND b.document_type != 'other'
            ORDER BY a.id, b.id"""
        )
        found: dict[int, list[int]] = {}
        for row in rows:
            found.setdefault(row["id"], []).append(row["other"])
        return found

    @contextmanager
    def _transaction(self) -> Iterator[None]:
        self._db.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self._db.execute("ROLLBACK")
            raise
        self._db.execute("COMMIT")

    def _row(self, document_id: int) -> sqlite3.Row:
        row = self._db.execute(
            "SELECT * FROM documents WHERE id = ?", (document_id,)
        ).fetchone()
        if row is None:
            raise KeyError(f"No document with id {document_id}")
        return row

    def _load(self, row: sqlite3.Row) -> StoredDocument:
        document = None
        if row["document_type"] is not None:
            items = self._db.execute(
                "SELECT * FROM items WHERE document_id = ? ORDER BY id", (row["id"],)
            )
            document = Document(
                document_type=row["document_type"],
                vendor=row["vendor"],
                vendor_tax_id=row["vendor_tax_id"],
                document_date=row["document_date"],
                due_date=row["due_date"],
                currency=row["currency"],
                total=_from_minor(row["total_minor"]),
                warranty_months=row["warranty_months"],
                items=[
                    Item(
                        description=item["description"],
                        quantity=item["quantity"],
                        unit_price=item["unit_price"],
                        line_total=_from_minor(item["line_total_minor"]),
                    )
                    for item in items
                ],
            )
        return StoredDocument(
            id=row["id"],
            file_hash=row["file_hash"],
            file_path=Path(row["file_path"]),
            status=Status(row["status"]),
            issues=[Issue(issue) for issue in json.loads(row["issues"])],
            document=document,
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def _write(
        self,
        document_id: int,
        document: Document | None,
        status: Status,
        issues: Sequence[Issue],
    ) -> None:
        """Replace the fields, items and search entry. Call inside a transaction."""
        fields = document.model_dump(mode="json") if document else {}
        items = document.items if document else []
        self._db.execute(
            """UPDATE documents SET status = ?, issues = ?, document_type = ?, vendor = ?,
            vendor_tax_id = ?, document_date = ?, due_date = ?, currency = ?, total_minor = ?,
            warranty_months = ?, updated_at = ? WHERE id = ?""",
            (
                status,
                json.dumps(list(issues)),
                fields.get("document_type"),
                fields.get("vendor"),
                fields.get("vendor_tax_id"),
                fields.get("document_date"),
                fields.get("due_date"),
                fields.get("currency"),
                _to_minor(document.total) if document else None,
                fields.get("warranty_months"),
                _now(),
                document_id,
            ),
        )
        self._db.execute("DELETE FROM items WHERE document_id = ?", (document_id,))
        self._db.executemany(
            """INSERT INTO items (document_id, description, quantity, unit_price,
            line_total_minor) VALUES (?, ?, ?, ?, ?)""",
            [
                (
                    document_id,
                    item.description,
                    _to_text(item.quantity),
                    _to_text(item.unit_price),
                    _to_minor(item.line_total),
                )
                for item in items
            ],
        )
        self._db.execute("DELETE FROM documents_fts WHERE rowid = ?", (document_id,))
        self._db.execute(
            """INSERT INTO documents_fts (rowid, vendor, items, document_text)
            SELECT id, vendor, ?, document_text FROM documents WHERE id = ?""",
            ("\n".join(item.description for item in items), document_id),
        )


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _to_minor(amount: Decimal | None) -> int | None:
    return None if amount is None else int(amount.scaleb(2))


def _from_minor(amount: int | None) -> Decimal | None:
    return None if amount is None else Decimal(amount).scaleb(-2)


def _to_text(value: Decimal | None) -> str | None:
    return None if value is None else format(value.normalize(), "f")


def _field_values(document: Document | None) -> dict[str, str | None]:
    """Every field as text, written the same way for equal values: 45.9 equals 45.90."""
    if document is None:
        return dict.fromkeys(Document.model_fields)
    values = {}
    for field in Document.model_fields:
        value = getattr(document, field)
        if field == "items":
            value = json.dumps(
                [
                    {
                        "description": item.description,
                        "quantity": _to_text(item.quantity),
                        "unit_price": _to_text(item.unit_price),
                        "line_total": _to_text(item.line_total),
                    }
                    for item in value
                ],
                ensure_ascii=False,
            )
        elif isinstance(value, Decimal):
            value = _to_text(value)
        elif value is not None:
            value = str(value)
        values[field] = value
    return values

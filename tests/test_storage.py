import json
import sqlite3
from decimal import Decimal
from pathlib import Path

import pytest

from document_extractor.extract import Extraction
from document_extractor.ingest import hash_file
from document_extractor.schema import Document
from document_extractor.storage import Status, Storage
from document_extractor.validate import Issue
from test_schema import VALID


@pytest.fixture
def storage(tmp_path):
    with Storage(tmp_path / "new folder" / "test.db") as storage:
        yield storage


def document(**changes):
    return Document.model_validate_json(json.dumps(VALID | changes))


def extraction(doc, error=None):
    return Extraction(doc, "raw", "model", "1", 1.5, error)


def add(storage, file_hash="hash", **changes):
    document_id = storage.add_file(file_hash, Path("inbox/a.jpg"))
    storage.save_extraction(document_id, extraction(document(**changes)))
    return document_id


def test_same_content_is_a_duplicate_under_any_name(storage, tmp_path):
    for name, content in (("a.jpg", b"one"), ("copy of a.jpg", b"one"), ("b.jpg", b"two")):
        (tmp_path / name).write_bytes(content)
    a, copy, b = (tmp_path / name for name in ("a.jpg", "copy of a.jpg", "b.jpg"))
    first = storage.add_file(hash_file(a), a)
    assert storage.add_file(hash_file(copy), copy) is None
    assert storage.add_file(hash_file(b), b) not in (None, first)
    assert storage.find_by_hash(hash_file(copy)).file_path == a
    assert storage.get(first).status is Status.PENDING


def test_duplicate_is_detected_across_connections(tmp_path):
    path = tmp_path / "test.db"
    with Storage(path) as one, Storage(path) as two:
        assert one.add_file("hash", Path("a")) is not None
        assert two.add_file("hash", Path("a")) is None


def test_document_survives_a_round_trip(tmp_path):
    items = [
        {"description": "Energie", "quantity": 120.5, "unit_price": 0.81234, "line_total": 97.89},
        {"description": "Reducere", "quantity": None, "unit_price": None, "line_total": -10},
    ]
    original = document(items=items, total=87.89, due_date="2026-05-01", warranty_months=24)
    path = tmp_path / "test.db"
    with Storage(path) as storage:
        document_id = storage.add_file("hash", Path("a"))
        assert storage.save_extraction(document_id, extraction(original)) is Status.ACCEPTED
    with Storage(path) as storage:
        assert storage.get(document_id).document == original


@pytest.mark.parametrize("amount", ["0.29", "45.90", "1.15", "-10.00", "999999999.99"])
def test_money_is_stored_as_exact_minor_units(storage, amount):
    document_id = add(storage, total=float(amount))
    row = storage._db.execute("SELECT total_minor FROM documents").fetchone()
    assert row[0] == int(amount.replace(".", ""))
    assert storage.get(document_id).document.total == Decimal(amount)


def test_issues_send_a_document_to_review(storage):
    document_id = storage.add_file("hash", Path("a"))
    issues = [Issue.DATE_MISSING, Issue.TOTAL_UNVERIFIED]
    status = storage.save_extraction(document_id, extraction(document()), issues)
    assert status is Status.NEEDS_REVIEW
    assert storage.get(document_id).issues == issues


def test_failed_extraction_keeps_the_raw_output(storage):
    document_id = storage.add_file("hash", Path("a"))
    assert storage.save_extraction(document_id, extraction(None, "bad")) is Status.FAILED
    assert storage.get(document_id).document is None
    row = storage._db.execute("SELECT raw_output, error FROM extractions").fetchone()
    assert tuple(row) == ("raw", "bad")


def test_new_extraction_replaces_values_but_keeps_the_log(storage):
    document_id = add(storage, vendor="Old")
    storage.save_extraction(document_id, extraction(document(vendor="New", items=[])))
    stored = storage.get(document_id).document
    assert (stored.vendor, stored.items) == ("New", [])
    assert storage.search("old") == []
    assert storage._db.execute("SELECT count(*) FROM extractions").fetchone()[0] == 2


def test_review_logs_only_real_changes(storage):
    document_id = add(storage, total=45.9)
    item = VALID["items"][0] | {"description": "Pere"}
    changed = storage.save_review(document_id, document(total=45.90, vendor="Nou", items=[item]))
    assert sorted(changed) == ["items", "vendor"]
    log = {c.field: c for c in storage.corrections(document_id)}
    assert (log["vendor"].old_value, log["vendor"].new_value) == ("MAGAZIN EXEMPLU SRL", "Nou")
    assert storage.get(document_id).status is Status.REVIEWED
    assert [d.id for d in storage.search("pere")] == [document_id]


def test_failed_document_can_be_filled_in_by_hand(storage):
    document_id = storage.add_file("hash", Path("a"))
    storage.save_extraction(document_id, extraction(None, "bad"))
    assert "total" in storage.save_review(document_id, document())
    assert storage.get(document_id).document == document()


def test_reviewed_data_is_not_overwritten(storage):
    document_id = add(storage)
    storage.save_review(document_id, document(vendor="Checked"))
    with pytest.raises(ValueError, match="reviewed"):
        storage.save_extraction(document_id, extraction(document(vendor="Model")))
    assert storage.get(document_id).document.vendor == "Checked"


def test_failed_write_changes_nothing(storage):
    document_id = add(storage)
    storage._db.execute(
        """CREATE TRIGGER broken BEFORE INSERT ON items
        BEGIN SELECT RAISE(ABORT, 'broken'); END"""
    )
    with pytest.raises(sqlite3.IntegrityError):
        storage.save_review(document_id, document(vendor="Half"))
    assert storage.get(document_id).document == document()
    assert storage.corrections(document_id) == []


def test_search(storage):
    bread = add(storage, "1", vendor="Brutăria Țăranului", items=[
        {"description": "Pâine și covrigi", "quantity": 1, "unit_price": 5, "line_total": 5}
    ])
    other = add(storage, "2", vendor="Coca-Cola", items=[])
    text = storage.add_file("3", Path("c.pdf"))
    storage.save_extraction(text, extraction(document(items=[])), document_text="contract 778")

    def ids(*args, **kwargs):
        return [d.id for d in storage.search(*args, **kwargs)]

    assert ids() == [text, other, bread]
    assert ids("paine") == ids("PÂINE") == ids("taran") == ids("si covr") == [bread]
    assert ids("coca-cola") == [other]
    assert ids("778") == [text]
    assert ids("paine cola") == []
    assert ids(status=Status.PENDING) == []
    for odd in ('"', "*", "a AND", "vendor:", "(", "-"):
        ids(odd)


def test_unknown_document_and_newer_database_are_rejected(storage, tmp_path):
    with pytest.raises(KeyError):
        storage.get(99)
    path = tmp_path / "newer.db"
    db = sqlite3.connect(path)
    db.execute("PRAGMA user_version = 99")
    db.close()
    with pytest.raises(RuntimeError, match="99"):
        Storage(path)


def test_spending_counts_only_checked_receipts_and_bills(storage):
    add(storage, "1", vendor="A", total=0.10)
    add(storage, "2", vendor="A", total=0.20)
    add(storage, "3", vendor="A", total=5, currency="EUR")
    add(storage, "4", vendor="A", total=7, document_type="other")
    unchecked = storage.add_file("5", Path("e"))
    storage.save_extraction(unchecked, extraction(document()), [Issue.TOTAL_UNVERIFIED])
    found = {(s.month, s.vendor, s.currency): (s.total, s.documents) for s in storage.spending()}
    assert found == {
        ("2026-04", "A", "RON"): (Decimal("0.30"), 2),
        ("2026-04", "A", "EUR"): (Decimal("5.00"), 1),
    }


def test_possible_duplicates(storage):
    one, two = add(storage, "1"), add(storage, "2", vendor="Misread name")
    add(storage, "3", total=9)
    add(storage, "4", currency="EUR")
    add(storage, "5", total=None)
    add(storage, "6", total=None)
    assert storage.possible_duplicates() == {one: [two], two: [one]}
    storage.save_review(two, document(document_type="other"))
    assert storage.possible_duplicates() == {}

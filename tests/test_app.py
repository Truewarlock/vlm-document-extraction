import json
from datetime import date
from decimal import Decimal
from pathlib import Path

import pandas as pd
import pytest
from PIL import Image
from pydantic import ValidationError
from streamlit.testing.v1 import AppTest

from document_extractor import app, config
from document_extractor.extract import Extraction
from document_extractor.presence import pipeline_running
from document_extractor.schema import Document
from document_extractor.storage import Status, Storage
from document_extractor.validate import Issue, find_issues
from test_schema import VALID


@pytest.fixture
def storage(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "test.db")
    with pipeline_running(), Storage(config.DB_PATH) as storage:
        yield storage


def add(storage, name, **changes):
    path = config.DB_PATH.parent / f"{name}.png"
    Image.new("RGB", (50, 50), "white").save(path)
    document_id = storage.add_file(name, path)
    document = Document.model_validate_json(json.dumps(VALID | changes))
    result = Extraction(document, "{}", "m", "1", 1.0)
    storage.save_extraction(document_id, result, find_issues(document))
    return document_id


def open_app(page="Documents", document_id=None):
    at = AppTest.from_file(app.__file__, default_timeout=30)
    at.session_state["page"] = page
    if document_id:
        at.session_state["document_id"] = document_id
    at.run()
    assert not at.exception
    return at


def widget(widgets, label):
    return next(w for w in widgets if w.label == label)


def save(at):
    widget(at.button, "Save as reviewed").click().run()
    assert not at.exception
    return at


def test_empty_database_opens(storage):
    for page in app.PAGES:
        open_app(page)


def test_every_page_warns_when_the_pipeline_is_off(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "test.db")
    for page in app.PAGES:
        assert "pipeline is off" in open_app(page).warning[0].value
    with pipeline_running():
        for page in app.PAGES:
            assert not open_app(page).warning


def test_documents_can_be_searched_and_filtered(storage):
    add(storage, "a", vendor="Brutăria")
    add(storage, "b", vendor="Energie", total=None, document_type="bill")
    at = open_app()
    assert list(at.dataframe[0].value["Vendor"]) == ["Energie", "Brutăria"]
    at.text_input(key="search").input("brutaria").run()
    assert list(at.dataframe[0].value["Vendor"]) == ["Brutăria"]
    at.text_input(key="search").input("").run()
    at.multiselect(key="status").select(Status.NEEDS_REVIEW).run()
    assert list(at.dataframe[0].value["Vendor"]) == ["Energie"]
    assert not at.exception


def test_version_changes_when_a_document_is_added_extracted_or_reviewed(storage, tmp_path):
    versions = [storage.version()]
    document_id = storage.add_file("a", tmp_path / "a.png")
    versions.append(storage.version())
    document = Document.model_validate_json(json.dumps(VALID))
    for _ in range(2):
        storage.save_extraction(document_id, Extraction(document, "{}", "m", "1", 1.0), [])
        versions.append(storage.version())
    assert storage.version() == versions[-1]
    assert len(set(versions)) == 4


def test_dropped_files_are_saved_to_the_inbox_once(storage, tmp_path, monkeypatch):
    inbox = tmp_path / "inbox"
    monkeypatch.setattr(config, "INBOX_DIR", inbox)
    at = open_app()
    at.file_uploader[0].set_value(
        [
            ("receipt.jpg", b"one", "image/jpeg"),
            ("receipt.jpg", b"two", "image/jpeg"),
            ("empty.pdf", b"", "application/pdf"),
        ]
    ).run()
    assert not at.exception
    assert at.toast[0].value == "Files added to the inbox: 2"
    assert at.file_uploader[0].value == []
    at.run()
    saved = {path.name: path.read_bytes() for path in inbox.iterdir()}
    assert saved == {"receipt.jpg": b"one", "receipt (2).jpg": b"two"}


def test_wrong_document_is_corrected_and_the_next_one_opens(storage):
    first = add(storage, "a", total=45.5)
    second = add(storage, "b", document_date=None)
    at = open_app("Review")
    assert at.title[0].value == f"Document {first}"
    assert "do not add up" in at.warning[0].value
    widget(at.number_input, "Total").set_value(4.55)
    widget(at.text_input, "Currency").input("lei")
    save(at)
    assert at.title[0].value == f"Document {second}"
    stored = storage.get(first)
    assert stored.status is Status.REVIEWED
    assert (stored.document.total, stored.document.currency) == (Decimal("4.55"), "RON")
    assert [(c.field, c.old_value, c.new_value) for c in storage.corrections(first)] == [
        ("total", "45.5", "4.55")
    ]


def test_saving_without_changes_keeps_every_value(storage):
    items = [
        {"description": "Energie", "quantity": 120.5, "unit_price": 0.81234, "line_total": 97.89},
        {"description": "Reducere", "quantity": None, "unit_price": None, "line_total": -10},
    ]
    document_id = add(storage, "a", items=items, total=87.89, due_date="2026-05-01")
    before = storage.get(document_id).document
    save(open_app("Review", document_id))
    assert storage.get(document_id).document == before
    assert storage.corrections(document_id) == []


def test_saved_document_with_a_typing_mistake_stays_open(storage):
    first = add(storage, "a", total=None)
    add(storage, "b", total=None)
    at = open_app("Review", first)
    widget(at.number_input, "Total").set_value(455.0)
    save(at)
    assert at.title[0].value == f"Document {first}"
    assert "do not add up" in at.warning[0].value


def test_invalid_value_is_not_saved(storage):
    document_id = add(storage, "a", total=None)
    at = open_app("Review", document_id)
    widget(at.text_input, "Currency").input("euros")
    save(at)
    assert "currency" in at.error[0].value
    assert storage.get(document_id).status is Status.NEEDS_REVIEW


def test_failed_document_with_a_damaged_file_can_be_filled_in(storage, tmp_path):
    path = tmp_path / "bad.pdf"
    path.write_bytes(b"broken")
    document_id = storage.add_file("bad", path)
    storage.save_extraction(document_id, Extraction(None, "", "m", "1", 0.0, "broken"))
    at = open_app("Review")
    assert len(at.error) == 2  # the preview and the extraction
    widget(at.text_input, "Vendor").input("Hand")
    widget(at.date_input, "Date").set_value(date(2026, 1, 2))
    save(at)
    assert storage.get(document_id).document.vendor == "Hand"


@pytest.mark.parametrize("day", ["0001-01-01", "2062-04-03", "9999-12-31"])
def test_misread_dates_do_not_break_the_form(storage, day):
    open_app("Review", add(storage, "a", document_date=day))


def test_duplicate_warning_opens_the_other_document(storage):
    first, second = add(storage, "a"), add(storage, "b")
    assert list(open_app().dataframe[0].value["Note"]) == ["Possible duplicate"] * 2
    at = open_app("Review", first)
    widget(at.button, f"Open document {second}").click().run()
    assert at.title[0].value == f"Document {second}"


def test_totals_keep_currencies_apart_and_merge_vendor_spelling(storage):
    items = [VALID["items"][0] | {"quantity": None, "line_total": 10}]
    add(storage, "a", vendor="LIDL", total=10, items=items)
    add(storage, "b", vendor="Lidl", total=10, items=items, document_date="2026-05-01")
    add(storage, "c", vendor="Lidl", total=10, items=items, currency="EUR")
    at = open_app("Totals")
    assert [m.value for m in at.metric] == ["10.00", "10.00", "20.00", "20.00"]
    by_month, by_vendor = at.dataframe[2].value, at.dataframe[3].value
    assert list(by_month["Month"]) == ["2026-05", "2026-04"]
    assert list(by_vendor["Documents"]) == [2]
    at.selectbox(key="month-RON").select("2026-05").run()
    assert list(at.dataframe[3].value["Total"]) == [10.0]


def test_edited_items_become_exact_and_empty_rows_disappear():
    values = {name: None for name in Document.model_fields if name != "items"}
    values |= {"document_type": "receipt", "vendor": "  ", "total": 0.1 + 0.2}
    table = pd.DataFrame(
        [
            {"description": " Mere ", "quantity": 0.455, "unit_price": 1e-06, "line_total": 1.15},
            {"description": None, "quantity": None, "unit_price": None, "line_total": None},
            {"description": None, "quantity": None, "unit_price": None, "line_total": 2.0},
        ]
    )
    document = app.build_document(values, table)
    assert (document.total, document.vendor) == (Decimal("0.3"), None)
    assert [i.description for i in document.items] == ["Mere", ""]
    assert document.items[0].unit_price == Decimal("0.000001")
    with pytest.raises(ValidationError):
        app.build_document(values | {"total": 1e12}, table)


def test_every_issue_and_status_has_a_label():
    assert set(app.ISSUE_LABELS) == set(Issue)
    assert set(app.STATUS_LABELS) == set(Status)


def test_interface_is_limited_to_this_pc():
    settings = (Path(config.PROJECT_ROOT) / ".streamlit" / "config.toml").read_text()
    assert 'address = "localhost"' in settings

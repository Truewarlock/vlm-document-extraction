import json
from datetime import datetime
from pathlib import Path

import pytest

import run_eval
from document_extractor.extract import Extraction
from document_extractor.schema import Document
from test_schema import VALID


def label(**changes):
    return run_eval.Label.model_validate_json(json.dumps(VALID | changes))


def document(**changes):
    return Document.model_validate_json(json.dumps(VALID | changes))


def wrong(outcomes):
    return {o.field for o in outcomes if not o.correct}


def test_identical_document_is_fully_correct():
    outcomes = run_eval.score(label(), document())
    assert len(outcomes) == len(run_eval.FIELDS)
    assert wrong(outcomes) == set()


def test_formatting_differences_are_ignored():
    expected = label(vendor="Exemplu S.R.L.", vendor_tax_id="RO 123")
    actual = document(vendor="EXEMPLU SRL", vendor_tax_id="123")
    assert wrong(run_eval.score(expected, actual)) == set()


def test_wrong_and_invented_values():
    outcomes = run_eval.score(label(total=None, currency="EUR"), document())
    assert wrong(outcomes) == {"total", "currency"}
    assert {o.field for o in outcomes if o.invented} == {"total"}


def test_items_compare_line_totals():
    item = VALID["items"][0]
    renamed = document(items=[item | {"description": "Other"}])
    assert wrong(run_eval.score(label(), renamed)) == set()
    assert wrong(run_eval.score(label(), document(items=[item, item]))) == {"items"}


def test_unlabelled_items_are_not_scored():
    data = {k: v for k, v in VALID.items() if k != "items"}
    outcomes = run_eval.score(run_eval.Label.model_validate(data), document())
    assert "items" not in {o.field for o in outcomes}


def test_failed_extraction_is_wrong_even_where_null_was_expected():
    assert wrong(run_eval.score(label(), None)) == set(run_eval.FIELDS)


def test_drafts_are_skipped_and_bad_labels_reported(tmp_path):
    for name in ("a.jpg", "b.png"):
        (tmp_path / name).touch()
    (tmp_path / "a.draft.json").write_text("{}")
    images = run_eval.find_images(tmp_path)
    assert run_eval.load_labels(images) == {}
    (tmp_path / "b.json").write_text(json.dumps(VALID | {"totl": 1}))
    with pytest.raises(SystemExit, match="b.json: totl"):
        run_eval.load_labels(images)


def test_summary_counts_without_document_data():
    good = Extraction(document(), "", "m", "1", 2.0)
    bad = Extraction(None, "", "m", "1", 4.0, "failed")
    runs = [
        (Path("private-name.jpg"), good, run_eval.score(label(), good.document)),
        (Path("private-name-2.jpg"), bad, run_eval.score(label(), None)),
    ]
    summary = run_eval.summarize(runs, "m", datetime(2026, 1, 1))
    assert "| `total` | 1/2 (50%) | - |" in summary
    # VALID has consistent amounts, so the good one is accepted; the failed one is not.
    assert "- Auto-accepted: 1/2 (50%)" in summary
    assert "currency all correct: 1/1 (100%)" in summary
    assert "median 3.0 s, slowest 4.0 s" in summary
    assert "private-name" not in summary and "EXEMPLU" not in summary

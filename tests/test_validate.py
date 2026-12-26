import json
from datetime import date

import pytest

from document_extractor.schema import Document
from document_extractor.validate import Issue, find_issues
from test_schema import VALID

TODAY = date(2026, 12, 26)


def item(line_total, quantity=None, unit_price=None):
    return {
        "description": "x",
        "quantity": quantity,
        "unit_price": unit_price,
        "line_total": line_total,
    }


def issues(today=TODAY, **changes):
    document = Document.model_validate_json(json.dumps(VALID | changes))
    return find_issues(document, today=today)


def test_consistent_document_is_accepted():
    assert issues() == []


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({"total": None}, [Issue.TOTAL_MISSING]),
        ({"document_date": None}, [Issue.DATE_MISSING]),
        ({"currency": None}, [Issue.CURRENCY_MISSING]),
        ({"document_type": "other"}, [Issue.TYPE_OTHER]),
        ({"total": 0, "items": [item(0)]}, [Issue.TOTAL_NOT_POSITIVE]),
        ({"total": -5, "items": [item(-5)]}, [Issue.TOTAL_NOT_POSITIVE]),
        ({"items": []}, [Issue.TOTAL_UNVERIFIED]),
        ({"items": [item(4.55), item(None)]}, [Issue.TOTAL_UNVERIFIED]),
    ],
)
def test_single_problem(changes, expected):
    assert issues(**changes) == expected


@pytest.mark.parametrize(
    ("day", "expected"),
    [
        ("2026-12-26", []),
        ("2026-12-27", [Issue.DATE_IN_FUTURE]),
        ("2016-12-26", []),
        ("2016-12-25", [Issue.DATE_TOO_OLD]),
    ],
)
def test_date_limits(day, expected):
    assert issues(document_date=day) == expected


def test_date_limit_on_leap_day():
    assert issues(today=date(2028, 2, 29), document_date="2018-02-28") == [Issue.DATE_TOO_OLD]
    assert issues(today=date(2028, 2, 29), document_date="2018-03-01") == []


@pytest.mark.parametrize(
    ("total", "accepted"), [(10.05, True), (9.95, True), (10.06, False), (9.94, False)]
)
def test_item_sum_tolerance_is_exact(total, accepted):
    expected = [] if accepted else [Issue.ITEMS_DO_NOT_ADD_UP]
    assert issues(total=total, items=[item(4), item(6)]) == expected


def test_line_total_tolerance_is_exact():
    assert issues(total=10.05, items=[item(10.05, 2, 5)]) == []
    assert issues(total=10.06, items=[item(10.06, 2, 5)]) == [Issue.LINE_TOTAL_MISMATCH]


def test_discounts_and_deposits_count_towards_the_total():
    items = [item(9, 2, 4.5), item(1, 2, 0.5), item(-3)]
    assert issues(total=7, items=items) == []


def test_energy_price_with_many_decimals():
    assert issues(total=97.89, items=[item(97.89, 120.5, 0.81234)]) == []


def test_bill_with_older_balance_goes_to_review():
    found = issues(document_type="bill", total=157.89, items=[item(97.89), item(10)])
    assert found == [Issue.ITEMS_DO_NOT_ADD_UP]


def test_all_problems_are_reported():
    found = issues(document_type="other", total=None, document_date=None, currency=None)
    assert set(found) == {
        Issue.TYPE_OTHER,
        Issue.TOTAL_MISSING,
        Issue.DATE_MISSING,
        Issue.CURRENCY_MISSING,
    }

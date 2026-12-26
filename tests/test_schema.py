import json
from datetime import date
from decimal import Decimal

import pytest
from pydantic import ValidationError

from document_extractor.schema import Document

VALID = {
    "document_type": "receipt",
    "vendor": "MAGAZIN EXEMPLU SRL",
    "vendor_tax_id": None,
    "document_date": "2026-04-03",
    "due_date": None,
    "currency": "RON",
    "items": [
        {"description": "Mere", "quantity": 0.455, "unit_price": 9.99, "line_total": 4.55}
    ],
    "total": 4.55,
    "warranty_months": None,
}


def parse(**changes):
    return Document.model_validate_json(json.dumps(VALID | changes))


def test_values_are_exact():
    document = parse()
    assert document.total == Decimal("4.55")
    assert document.items[0].quantity == Decimal("0.455")
    assert document.document_date == date(2026, 4, 3)


@pytest.mark.parametrize("printed", ["LEI", "lei", "Leu", "RON"])
def test_lei_becomes_ron(printed):
    assert parse(currency=printed).currency == "RON"


@pytest.mark.parametrize(
    "changes",
    [
        {"total": "} 1235.90"},
        {"total": "1.234,56"},
        {"total": 1.2259},  # 1.225,90 misread
        {"document_date": "2026-02-30"},
        {"currency": "$"},
        {"document_type": "invoice"},
        {"confidence": 0.9},
    ],
)
def test_bad_values_are_rejected(changes):
    with pytest.raises(ValidationError):
        parse(**changes)


@pytest.mark.parametrize("amount", ["0.1", "1235.90", "-10.00", "9999999.99"])
def test_json_numbers_become_exact_decimals(amount):
    raw = json.dumps(VALID | {"total": "X"}).replace('"X"', amount)
    assert Document.model_validate_json(raw).total == Decimal(amount)


def test_every_field_is_required_but_can_be_null():
    schema = Document.model_json_schema()
    assert set(schema["required"]) == set(schema["properties"])
    assert parse(total=None, document_date=None, currency=None).total is None

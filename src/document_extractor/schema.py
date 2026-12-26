"""Pydantic models for the extracted fields.

The JSON schema generated from `Document` also constrains the model's output, so the
types and patterns below decide what the model is able to write.
"""

from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Annotated

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, WithJsonSchema


def _decimal(max_decimals: int):
    """An exact decimal that the model writes as a JSON number.

    Do not ask for a string here: qwen3-vl plans a number, and when the schema forbids
    one it writes null instead, even for amounts it has read correctly.
    """
    return Annotated[
        Decimal,
        Field(max_digits=9 + max_decimals, decimal_places=max_decimals),
        WithJsonSchema({"type": "number"}),
    ]


Money = _decimal(2)
Precise = _decimal(6)  # quantities (kg, kWh) and energy unit prices

IsoDate = Annotated[
    date,
    WithJsonSchema({"type": "string", "pattern": "^[0-9]{4}-[0-9]{2}-[0-9]{2}$"}),
]


def _normalize_currency(value: object) -> object:
    if isinstance(value, str):
        value = value.strip().upper()
        return "RON" if value in {"LEI", "LEU"} else value
    return value


Currency = Annotated[
    str,
    BeforeValidator(_normalize_currency),
    Field(pattern="^[A-Z]{3}$"),
]


class DocumentType(StrEnum):
    RECEIPT = "receipt"
    BILL = "bill"
    OTHER = "other"


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Item(_Model):
    description: str
    quantity: Precise | None
    unit_price: Precise | None
    line_total: Money | None


class Document(_Model):
    # No defaults: the model must write every field, using null for unreadable ones.
    document_type: DocumentType
    vendor: str | None
    vendor_tax_id: str | None
    document_date: IsoDate | None
    due_date: IsoDate | None
    currency: Currency | None
    items: list[Item]
    total: Money | None
    warranty_months: Annotated[int, Field(ge=0)] | None

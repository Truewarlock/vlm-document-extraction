"""Validation rules from section 5 of PLAN.md.

The rules only see the extracted values. They cannot notice a wrong value that is
consistent with the rest, such as a missing total filled in from the only item.
"""

from datetime import date
from decimal import Decimal
from enum import StrEnum

from document_extractor import config
from document_extractor.schema import Document, DocumentType


class Issue(StrEnum):
    """A reason to send a document to review. The values are stored, so keep them stable."""

    TYPE_OTHER = "type_other"
    TOTAL_MISSING = "total_missing"
    DATE_MISSING = "date_missing"
    CURRENCY_MISSING = "currency_missing"
    DATE_IN_FUTURE = "date_in_future"
    DATE_TOO_OLD = "date_too_old"
    TOTAL_NOT_POSITIVE = "total_not_positive"
    TOTAL_UNVERIFIED = "total_unverified"  # no items, or an item without an amount
    ITEMS_DO_NOT_ADD_UP = "items_do_not_add_up"
    LINE_TOTAL_MISMATCH = "line_total_mismatch"


def find_issues(document: Document, *, today: date | None = None) -> list[Issue]:
    """Return every reason for a review. An empty list means the document is accepted."""
    issues = []
    if document.document_type is DocumentType.OTHER:
        issues.append(Issue.TYPE_OTHER)
    if document.currency is None:
        issues.append(Issue.CURRENCY_MISSING)
    issues += _date_issues(document.document_date, today or date.today())
    issues += _amount_issues(document)
    return issues


def _date_issues(value: date | None, today: date) -> list[Issue]:
    if value is None:
        return [Issue.DATE_MISSING]
    if value > today:
        return [Issue.DATE_IN_FUTURE]
    # Tuples, because 29 February does not exist ten years later.
    limit = (today.year - config.MAX_DOCUMENT_AGE_YEARS, today.month, today.day)
    if (value.year, value.month, value.day) < limit:
        return [Issue.DATE_TOO_OLD]
    return []


def _amount_issues(document: Document) -> list[Issue]:
    issues = []
    total = document.total
    line_totals = [item.line_total for item in document.items]

    if total is None:
        issues.append(Issue.TOTAL_MISSING)
    else:
        if total <= 0:
            issues.append(Issue.TOTAL_NOT_POSITIVE)
        if not line_totals or None in line_totals:
            issues.append(Issue.TOTAL_UNVERIFIED)
        elif not _close(sum(line_totals), total):
            issues.append(Issue.ITEMS_DO_NOT_ADD_UP)

    if any(
        None not in (item.quantity, item.unit_price, item.line_total)
        and not _close(item.quantity * item.unit_price, item.line_total)
        for item in document.items
    ):
        issues.append(Issue.LINE_TOTAL_MISMATCH)
    return issues


def _close(a: Decimal, b: Decimal) -> bool:
    return abs(a - b) <= config.AMOUNT_TOLERANCE

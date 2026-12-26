"""Streamlit interface.

Run from the repository folder: uv run streamlit run src/document_extractor/app.py
"""

from collections import defaultdict
from datetime import date
from decimal import Decimal
from pathlib import Path

import pandas as pd
import streamlit as st
from pydantic import ValidationError

from document_extractor import config
from document_extractor.ingest import save_to_folder
from document_extractor.prepare import SUPPORTED_SUFFIXES, render_pages
from document_extractor.presence import is_pipeline_running
from document_extractor.schema import Document, DocumentType
from document_extractor.storage import Status, Storage, StoredDocument
from document_extractor.validate import Issue, find_issues

PAGES = ["Documents", "Review", "Totals"]

STATUS_LABELS = {
    Status.PENDING: "Waiting",
    Status.ACCEPTED: "Accepted",
    Status.NEEDS_REVIEW: "Needs review",
    Status.REVIEWED: "Reviewed",
    Status.FAILED: "Failed",
}

ISSUE_LABELS = {
    Issue.TYPE_OTHER: "It is neither a receipt nor a bill",
    Issue.TOTAL_MISSING: "The total is missing",
    Issue.DATE_MISSING: "The date is missing",
    Issue.CURRENCY_MISSING: "The currency is missing",
    Issue.DATE_IN_FUTURE: "The date is in the future",
    Issue.DATE_TOO_OLD: f"The date is more than {config.MAX_DOCUMENT_AGE_YEARS} years ago",
    Issue.TOTAL_NOT_POSITIVE: "The total is zero or negative",
    Issue.TOTAL_UNVERIFIED: "The total cannot be checked, because item amounts are missing",
    Issue.ITEMS_DO_NOT_ADD_UP: "The items do not add up to the total",
    Issue.LINE_TOTAL_MISMATCH: "Quantity x unit price does not match an item's amount",
}

REFRESH_SECONDS = 2

ITEM_COLUMNS = {"quantity": 6, "unit_price": 6, "line_total": 2}  # decimals


def main() -> None:
    st.set_page_config(page_title="Documents", page_icon=":material/receipt_long:", layout="wide")
    # Opened on every run, because Streamlit changes threads and a connection may not.
    with Storage(config.DB_PATH) as storage:
        waiting = len(_review_queue(storage))
        page = st.sidebar.radio("Page", PAGES, key="page", label_visibility="collapsed")
        st.sidebar.caption(f"{waiting} to review" if waiting else "Nothing to review")
        if message := st.session_state.pop("message", None):
            st.toast(message, icon=":material/check:")
        _warn_when_pipeline_is_off()
        {"Documents": documents_page, "Review": review_page, "Totals": totals_page}[page](storage)


@st.fragment(run_every=REFRESH_SECONDS)
def _warn_when_pipeline_is_off() -> None:
    if not is_pipeline_running():
        st.warning(
            "The pipeline is off, so new files wait in the inbox. Double-click start.bat to start it.",
            icon=":material/warning:",
        )


def _open(document_id: int) -> None:
    """Callback: show a document on the review page."""
    st.session_state.document_id = document_id
    st.session_state.page = "Review"


def _review_queue(storage: Storage) -> list[int]:
    found = storage.search(status=Status.NEEDS_REVIEW) + storage.search(status=Status.FAILED)
    return sorted(stored.id for stored in found)


# Documents


def documents_page(storage: Storage) -> None:
    # The version is read before the documents, so that no change in between is missed.
    _refresh_on_change(storage.version())
    st.title("Documents")
    _show_upload()
    search, statuses, types = st.columns([2, 2, 1])
    text = search.text_input("Search", placeholder="Vendor, item or text", key="search")
    status = statuses.multiselect(
        "Status", list(Status), format_func=STATUS_LABELS.get, key="status", placeholder="Any"
    )
    document_type = types.selectbox(
        "Type", list(DocumentType), index=None, format_func=_type_label, key="type", placeholder="Any"
    )

    found = [
        stored
        for stored in storage.search(text)
        if (not status or stored.status in status)
        and (
            document_type is None
            or (stored.document and stored.document.document_type == document_type)
        )
    ]
    if not found:
        st.info("No documents match." if text or status or document_type else
                "No documents yet. Start the pipeline and add a file above.")
        return

    duplicates = storage.possible_duplicates()
    ids = [stored.id for stored in found]

    def open_selected() -> None:
        if rows := st.session_state.table.selection.rows:
            _open(ids[rows[0]])

    st.caption(f"{len(found)} documents. Select a row to open it.")
    st.dataframe(
        pd.DataFrame([_table_row(stored, stored.id in duplicates) for stored in found]),
        hide_index=True,
        key="table",
        placeholder="",
        on_select=open_selected,
        selection_mode="single-row",
        column_config={
            "Date": st.column_config.DateColumn(format="DD.MM.YYYY"),
            "Total": st.column_config.NumberColumn(format="%.2f"),
            "No.": st.column_config.NumberColumn(width=50),
            "Note": st.column_config.TextColumn(width=140),
        },
    )


@st.fragment(run_every=REFRESH_SECONDS)
def _refresh_on_change(shown: tuple[object, ...]) -> None:
    """Redraw the page when the pipeline has stored something, and leave it alone otherwise."""
    with Storage(config.DB_PATH) as storage:  # a timed run has no open connection
        changed = storage.version() != shown
    if changed:
        st.rerun()


def _show_upload() -> None:
    """Put dropped files in the inbox, where the pipeline finds them."""
    # A new key empties the widget, so that the next run does not save the files again.
    number = st.session_state.setdefault("upload_number", 0)
    key = f"upload_{number}"

    def save() -> None:
        files = [file for file in st.session_state[key] if file.size]  # the inbox skips empty ones
        for file in files:
            save_to_folder(config.INBOX_DIR, file.name, file.getvalue())
        st.session_state.upload_number = number + 1
        st.session_state.message = f"Files added to the inbox: {len(files)}"

    st.file_uploader(
        "Add receipts or bills",
        type=sorted(suffix.removeprefix(".") for suffix in SUPPORTED_SUFFIXES),
        accept_multiple_files=True,
        key=key,
        on_change=save,
        help="They are processed while the pipeline is running. The result appears by itself.",
    )


def _table_row(stored: StoredDocument, duplicate: bool) -> dict[str, object]:
    document = stored.document
    return {
        "No.": stored.id,
        "Date": document.document_date if document else None,
        "Vendor": document.vendor if document else None,
        "Type": _type_label(document.document_type) if document else None,
        "Total": _number(document.total) if document else None,
        "Currency": document.currency if document else None,
        "Status": STATUS_LABELS[stored.status],
        "Note": "Possible duplicate" if duplicate else None,
    }


# Review


def review_page(storage: Storage) -> None:
    queue = _review_queue(storage)
    document_id = st.session_state.get("document_id")
    if document_id is None:
        if not queue:
            st.title("Review")
            st.success("Nothing to review.")
            return
        document_id = st.session_state.document_id = queue[0]
    stored = storage.get(document_id)

    title, skip = st.columns([5, 1], vertical_alignment="bottom")
    title.title(f"Document {stored.id}")
    title.caption(STATUS_LABELS[stored.status])
    following = _next_in_queue(queue, stored.id)
    if following is not None:
        skip.button("Next to review", on_click=_open, args=(following,), width="stretch")

    preview, form = st.columns([4, 5], gap="medium")
    with preview:
        _show_preview(stored.file_path)
    with form:
        if stored.status is Status.PENDING:
            st.info("This document has not been processed yet.")
            return
        _show_notes(storage, stored)
        _show_form(storage, stored, following)
        _show_corrections(storage, stored.id)


def _next_in_queue(queue: list[int], current: int) -> int | None:
    others = [document_id for document_id in queue if document_id != current]
    return next((i for i in others if i > current), others[0] if others else None)


@st.cache_data(max_entries=20, show_spinner="Loading the document")
def _pages(path: Path) -> list[bytes]:
    return render_pages(path, config.MAX_PREVIEW_PAGES)


def _show_preview(path: Path) -> None:
    try:
        pages = _pages(path)
    except Exception as exc:  # a damaged file can raise anything
        st.error(f"The file cannot be shown: {exc}")
    else:
        for number, page in enumerate(pages, start=1):
            st.image(page, width="stretch", alt=f"Page {number} of the document")
    st.caption(f"File: `{path}`")


def _show_notes(storage: Storage, stored: StoredDocument) -> None:
    if stored.status is Status.FAILED:
        st.error("The model could not read this document. Fill in the fields by hand.")
    # A review clears the stored issues, so check again to catch typing mistakes.
    issues = find_issues(stored.document) if stored.status is Status.REVIEWED else stored.issues
    if issues:
        st.warning("Check these:\n" + "\n".join(f"- {ISSUE_LABELS[issue]}" for issue in issues))
    for other in storage.possible_duplicates().get(stored.id, []):
        st.warning(
            f"Document {other} has the same date and total. If both show the same purchase, set "
            "the type of one to Other, so that it is not counted twice."
        )
        st.button(f"Open document {other}", on_click=_open, args=(other,))


def _show_form(storage: Storage, stored: StoredDocument, following: int | None) -> None:
    document = stored.document
    # New keys after a save, so that the widgets show the stored values again.
    key = f"{stored.id}-{stored.updated_at}"

    def value(field: str) -> object:
        return getattr(document, field) if document else None

    any_date = {"min_value": date.min, "max_value": date.max, "format": "DD.MM.YYYY"}
    with st.form(f"form-{key}"):
        left, right = st.columns(2)
        types = list(DocumentType)
        values = {
            "document_type": left.selectbox(
                "Type",
                types,
                index=types.index(value("document_type") or DocumentType.RECEIPT),
                format_func=_type_label,
                key=f"document_type-{key}",
            ),
            "vendor": right.text_input("Vendor", value("vendor") or "", key=f"vendor-{key}"),
            "document_date": left.date_input(
                "Date", value("document_date"), key=f"document_date-{key}", **any_date
            ),
            "due_date": right.date_input(
                "Due date", value("due_date"), key=f"due_date-{key}", **any_date
            ),
            "total": left.number_input(
                "Total", value=_number(value("total")), step=0.01, format="%.2f", key=f"total-{key}"
            ),
            "currency": right.text_input(
                "Currency", value("currency") or "", placeholder="RON", key=f"currency-{key}"
            ),
            "vendor_tax_id": left.text_input(
                "Vendor tax ID (CUI/CIF)", value("vendor_tax_id") or "", key=f"tax_id-{key}"
            ),
            "warranty_months": right.number_input(
                "Warranty (months)",
                value=value("warranty_months"),
                min_value=0,
                step=1,
                key=f"warranty_months-{key}",
            ),
        }
        st.markdown("Items")
        items = st.data_editor(
            items_to_table(document),
            num_rows="dynamic",
            hide_index=True,
            key=f"items-{key}",
            placeholder="",
            column_config={
                "description": st.column_config.TextColumn("Description", width=170),
                "quantity": st.column_config.NumberColumn("Quantity", format="%.6g", width=85),
                "unit_price": st.column_config.NumberColumn("Unit price", format="%.6g", width=95),
                "line_total": st.column_config.NumberColumn("Amount", format="%.2f", width=85),
            },
        )
        submitted = st.form_submit_button("Save as reviewed", type="primary")

    if not submitted:
        return
    try:
        corrected = build_document(values, items)
    except ValidationError as exc:
        fields = {".".join(map(str, error["loc"])) for error in exc.errors()}
        st.error(f"Not saved. Check these values: {', '.join(sorted(fields))}")
        return
    changed = storage.save_review(stored.id, corrected)
    st.session_state.message = f"Document {stored.id} saved, {len(changed)} fields changed"
    # Stay on a document that still looks wrong, so that a typing mistake is noticed.
    if following is not None and not find_issues(corrected):
        st.session_state.document_id = following
    st.rerun()


def _show_corrections(storage: Storage, document_id: int) -> None:
    if corrections := storage.corrections(document_id):
        with st.expander(f"Earlier corrections ({len(corrections)})"):
            st.dataframe(
                [
                    {"Time (UTC)": c.created_at, "Field": c.field, "Old": c.old_value, "New": c.new_value}
                    for c in corrections
                ],
                hide_index=True,
                placeholder="",
            )


def items_to_table(document: Document | None) -> pd.DataFrame:
    items = document.items if document else []
    table = pd.DataFrame({"description": pd.Series([i.description for i in items], dtype=object)})
    for column in ITEM_COLUMNS:
        table[column] = pd.Series([_number(getattr(i, column)) for i in items], dtype=float)
    return table


def build_document(values: dict[str, object], items: pd.DataFrame) -> Document:
    """Turn the form back into exact values. Raises ValidationError."""
    cleaned = {
        name: (value.strip() or None) if isinstance(value, str) else value
        for name, value in values.items()
    }
    cleaned["document_type"] = values["document_type"]
    cleaned["total"] = _decimal(values["total"], 2)
    rows = []
    for row in items.to_dict("records"):
        description = "" if pd.isna(row["description"]) else str(row["description"]).strip()
        amounts = {name: _decimal(row[name], places) for name, places in ITEM_COLUMNS.items()}
        if description or any(amount is not None for amount in amounts.values()):
            rows.append({"description": description, **amounts})
    return Document.model_validate({**cleaned, "items": rows})


# Totals


def totals_page(storage: Storage) -> None:
    st.title("Totals")
    waiting = len(_review_queue(storage))
    st.caption(
        "Accepted and reviewed receipts and bills."
        + (f" {waiting} documents that need review are not included." if waiting else "")
    )
    spending = storage.spending()
    if not spending:
        st.info("No totals yet.")
        return
    currencies = sorted({row.currency for row in spending})
    for currency, tab in zip(currencies, st.tabs(currencies)):
        with tab:
            rows = [row for row in spending if row.currency == currency]
            months, vendors = st.columns(2, gap="large")
            with months:
                st.subheader("By month")
                _totals_table("Month", currency, [(r.month or "No date", r) for r in rows])
            with vendors:
                st.subheader("By vendor")
                choices = sorted({r.month for r in rows if r.month}, reverse=True)
                month = st.selectbox(
                    "Month", choices, index=None, placeholder="All months", key=f"month-{currency}"
                )
                _totals_table(
                    "Vendor",
                    currency,
                    [(r.vendor or "Unknown", r) for r in rows if month in (None, r.month)],
                    largest_first=True,
                )


def _totals_table(label: str, currency: str, rows, largest_first: bool = False) -> None:
    groups = defaultdict(lambda: [Decimal(0), 0, ""])
    for name, row in rows:
        group = groups[name.casefold()]  # "LIDL" and "Lidl" are one vendor
        group[0] += row.total
        group[1] += row.documents
        group[2] = group[2] or name
    found = list(groups.values())
    if largest_first:
        found.sort(key=lambda group: group[0], reverse=True)
    st.metric(f"Total ({currency})", f"{sum(group[0] for group in found):,.2f}")
    st.dataframe(
        [{label: name, "Total": float(total), "Documents": count} for total, count, name in found],
        hide_index=True,
        column_config={"Total": st.column_config.NumberColumn(format="%.2f")},
    )


# Values


def _type_label(document_type: DocumentType) -> str:
    return document_type.value.capitalize()


def _number(value: Decimal | None) -> float | None:
    return None if value is None else float(value)


def _decimal(value: float | None, places: int) -> Decimal | None:
    """Back to the exact decimal that was typed. Floats this small keep every digit."""
    return None if value is None or pd.isna(value) else Decimal(str(round(float(value), places)))


if __name__ == "__main__":
    main()

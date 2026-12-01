"""One worksheet of the rows the page is already showing."""

from __future__ import annotations

from io import BytesIO
from typing import Any

from openpyxl import Workbook


def table_xlsx(records: list[dict[str, Any]], *, title: str) -> bytes:
    book = Workbook()
    sheet = book.active
    sheet.title = "Care gaps"
    headers = ["name", "id", "state", "rate_percent", "gap_pp", "numerator", "denominator"]
    sheet.append(headers)
    for record in records:
        sheet.append([record.get(name) for name in headers])
    bio = BytesIO()
    book.save(bio)
    del title
    return bio.getvalue()

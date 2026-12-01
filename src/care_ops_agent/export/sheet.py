"""One worksheet of the rows the page is already showing."""

from __future__ import annotations

from io import BytesIO
from typing import Any

from openpyxl import Workbook

from care_ops_agent.ui.plain import column_titles


def table_xlsx(records: list[dict[str, Any]], *, title: str, source_id: str = "hrsa_uds",
               measure_id: str = "diabetes_poor_control") -> bytes:
    book = Workbook()
    sheet = book.active
    sheet.title = "Care gaps"
    book.properties.title = title or "Care gaps"
    titles = column_titles(source_id, measure_id)
    keys = list(titles)
    sheet.append([titles[key] for key in keys])
    for record in records:
        sheet.append([record.get(key) for key in keys])
    bio = BytesIO()
    book.save(bio)
    return bio.getvalue()

from __future__ import annotations

import sys
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.statement_discovery import (
    detect_page_unit_scale,
    map_relative_fiscal_slots,
    match_canonical_row,
    parse_column_period,
    parse_indian_number,
)


def test_amount_in_lakhs_nbsp_and_ordinal_range_headers():
    """Handles SME RHP headers with NBSPs, (Amount in Lakhs), fiscal ranges, and ordinal dates."""
    unit, mult = detect_page_unit_scale("ANNEXURE\xa0‐\xa0II\nRestated Statement of Profit and Loss\n(Amount\xa0in\xa0Lakhs)")
    assert unit == "INR_LAKH" and mult == Decimal("0.01")

    assert parse_column_period("For the year ended\xa031st March 2025") == "FY25"
    assert parse_column_period("For the year ended 31st March 2024") == "FY24"
    assert parse_column_period("2024\xa0-\xa025") == "FY25"
    assert parse_column_period("2023-24") == "FY24"
    assert parse_column_period("For the period ended 31st December 2025") == "STUB_2025"


def test_roman_prefix_row_matching_and_slots():
    """Strips Roman/item prefixes and maps arbitrary FY23-FY25 + stub slots cleanly."""
    assert match_canonical_row("I.\xa0Revenue From Operations") == "REVENUE_FROM_OPS"
    assert match_canonical_row("II. Total Income") == "TOTAL_INCOME"
    assert match_canonical_row("(a) Cost of Materials Consumed") == "COST_OF_MATERIALS"
    assert match_canonical_row("Profit/(Loss) for the period") == "RESTATED_PAT"

    slots = map_relative_fiscal_slots(["STUB_2025", "FY25", "FY24", "FY23"])
    assert slots == {
        "FY_LATEST": "FY25",
        "FY_PREV_1": "FY24",
        "FY_PREV_2": "FY23",
        "STUB_LATEST": "STUB_2025",
    }


def test_indian_number_edge_cases():
    assert parse_indian_number("(2,946.37)") == Decimal("-2946.37")
    assert parse_indian_number("30,872.01") == Decimal("30872.01")
    assert parse_indian_number("—") == Decimal("0")
    assert parse_indian_number("N/A") is None

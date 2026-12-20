from __future__ import annotations

from typing import Any, Dict

import openpyxl
from openpyxl.styles import Alignment, Font, PatternFill

HEADER_FILL = PatternFill("solid", fgColor="42265E")   # AU Royal Purple
ACCENT_FILL = PatternFill("solid", fgColor="EC691F")   # AU Rising-Sun Orange
SUB_FILL = PatternFill("solid", fgColor="F3EEF9")
WHITE_BOLD = Font(bold=True, color="FFFFFF", size=10)
DARK_BOLD = Font(bold=True, color="1F1630", size=10)
MONO = Font(name="Consolas", size=10)


def append_au_treasury_working_tab(
    wb: openpyxl.Workbook,
    issuer_name: str,
    symbol: str,
    treasury: Dict[str, Any],
    policy_suite: Dict[str, Any],
    net_offer: Dict[str, str],
) -> None:
    """
    Appends '09_AU_Treasury_Working' to the IPO Working workbook using live Excel formulas
    (zero #REF! errors) matching AU Bank Treasury Front Office's TREPS/FD funding spread,
    25x-200x Pro-Rata Annualized Return Matrix, and Dual-Track Limit Headroom table.
    """
    tab_name = "09_AU_Treasury_Working"
    if tab_name in wb.sheetnames:
        del wb[tab_name]
    ws = wb.create_sheet(title=tab_name)

    ws["A1"] = f"AU BANK TREASURY FRONT OFFICE — IPO WORKING & PRO-RATA MATRIX ({issuer_name} | {symbol})"
    ws["A1"].font = WHITE_BOLD
    ws["A1"].fill = HEADER_FILL
    ws.merge_cells("A1:H1")

    # Block 1: Application, Lot Alignment & Net Issue Reconciliation
    ws["A3"] = "1. BID APPLICATION & FUNDING SPREAD (FORMULA-VERIFIED ENGINE)"
    ws["A3"].font = WHITE_BOLD
    ws["A3"].fill = ACCENT_FILL
    ws.merge_cells("A3:D3")

    rows_b1 = [
        ("Bid Shares (Multiple of Lot Size)", int(treasury["snapped_shares"]), "Lot Size", int(treasury["lot_size"])),
        ("Issue / Bid Price (INR)", float(treasury["application_bid_exact_cr"]) * 1e7 / max(1, int(treasury["snapped_shares"])), "Lots Applied", "=IF(D4=0,0,B4/D4)"),
        ("Application Bid Amount (INR Cr)", "=B4*B5/10000000", "Net Issue Size @ Cap (Cr)", float(net_offer["net_cap_cr"]) if net_offer["net_cap_cr"] != "MISSING_INPUT" else "MISSING_INPUT"),
        ("Cost of Borrowing (TREPS %)", float(treasury["treps_rate_pct"]) / 100.0, "Employee Discount Adj (Cr)", float(net_offer["employee_discount_cr"]) if net_offer["employee_discount_cr"] != "MISSING_INPUT" else "MISSING_INPUT"),
        ("7-Day Bank FD Rate (%)", float(treasury["fd_7d_rate_pct"]) / 100.0, "Time to Listing (Days)", int(treasury["money_blocked_days"])),
        ("Net Funding Spread (%)", "=B7-B8", "Current Account Days", 2),
        ("FD Placement (90% of Bid, Cr)", "=B6*0.90", "FD Funding Cost (Cr)", "=B10*B9*D8/365"),
        ("Current Account (10% of Bid, Cr)", "=B6*0.10", "CA Funding Cost (Cr)", "=B11*B7*D9/365"),
        ("Total Bid Margin (Cr)", "=B10+B11", "Total Cost of Funds (Cr)", "=D10+D11"),
        ("Total Outlay (Bid + CoF, Cr)", "=B6+D12", "Indicative GMP (INR)*", float(treasury["gmp_inr"] or 0)),
    ]
    for idx, (l1, v1, l2, v2) in enumerate(rows_b1, start=4):
        ws.cell(idx, 1, l1).font = DARK_BOLD if idx in (6, 12, 13) else Font(size=10)
        c1 = ws.cell(idx, 2, v1)
        c1.font = MONO
        ws.cell(idx, 3, l2).font = DARK_BOLD if idx in (12, 13) else Font(size=10)
        c2 = ws.cell(idx, 4, v2)
        c2.font = MONO

    ws["B7"].number_format = "0.00%"
    ws["B8"].number_format = "0.00%"
    ws["B9"].number_format = "0.00%"
    for r in (6, 10, 11, 12, 13):
        ws.cell(r, 2).number_format = "#,##0.00"
    for r in (10, 11, 12):
        ws.cell(r, 4).number_format = "#,##0.0000"

    # Block 2: Pro-Rata Allotment & Annualized Return Matrix (25x to 200x)
    ws["A15"] = "2. PRO-RATA ALLOTMENT & ANNUALIZED RETURN MATRIX (*GMP IS UNREGULATED — NON-RELIANCE CAVEAT)"
    ws["A15"].font = WHITE_BOLD
    ws["A15"].fill = HEADER_FILL
    ws.merge_cells("A15:G15")

    ws.cell(16, 1, "QIB Oversubscription (x)").font = DARK_BOLD
    mults = [25, 50, 75, 100, 150, 200]
    for ci, m in enumerate(mults, start=2):
        cell = ws.cell(16, ci, m)
        cell.font = WHITE_BOLD
        cell.fill = ACCENT_FILL
        cell.alignment = Alignment(horizontal="right")

    metric_rows = [
        ("Pro-Rata Allotment (Shares)", lambda col: f"=$B$4/{col}16", "#,##0"),
        ("Pro-Rata Allotment (INR Cr)", lambda col: f"={col}17*$B$5/10000000", "#,##0.00"),
        ("Gross Listing Gain @ GMP (Cr)*", lambda col: f"={col}17*$D$13/10000000", "#,##0.00"),
        ("Less: Cost of Funds (Cr)", lambda _col: "=$D$12", "#,##0.0000"),
        ("Net Expected Return (Cr)*", lambda col: f"={col}19-{col}20", "#,##0.00"),
        ("Annualized Return on Outlay (%)*", lambda col: f"=IF($B$13>0,{col}21/($B$13*($D$8/365)),0)", "0.0%"),
    ]
    for r_off, (label, fn, fmt) in enumerate(metric_rows, start=17):
        ws.cell(r_off, 1, label).font = DARK_BOLD if r_off in (18, 21, 22) else Font(size=10)
        for ci in range(2, 8):
            col_let = openpyxl.utils.get_column_letter(ci)
            c = ws.cell(r_off, ci, fn(col_let))
            c.font = MONO
            c.number_format = fmt

    # Block 3: Complete AU Policy & Exposure Compliance Register
    ws["A24"] = f"3. AU BANK POLICY & DUAL-TRACK EXPOSURE MATRIX ({policy_suite['profile']} | {policy_suite['bank_mode']})"
    ws["A24"].font = WHITE_BOLD
    ws["A24"].fill = HEADER_FILL
    ws.merge_cells("A24:G24")

    headers = ["Rule ID", "Category", "Rule Name", "Policy Clause", "Threshold", "Actual", "Headroom / Status"]
    for ci, h in enumerate(headers, start=1):
        cell = ws.cell(25, ci, h)
        cell.font = DARK_BOLD
        cell.fill = SUB_FILL

    for idx, rule in enumerate(policy_suite["rules"], start=26):
        ws.cell(idx, 1, rule["rule_id"]).font = MONO
        ws.cell(idx, 2, rule["group"]).font = MONO
        ws.cell(idx, 3, rule["rule_name"])
        ws.cell(idx, 4, rule["policy_clause"]).font = MONO
        ws.cell(idx, 5, rule["threshold_expr"])
        ws.cell(idx, 6, rule["actual_value"]).font = MONO
        ws.cell(idx, 7, f"{rule['headroom_value']} [{rule['status']}]").font = MONO

    widths = {1: 34, 2: 18, 3: 32, 4: 24, 5: 28, 6: 26, 7: 28, 8: 16}
    for ci, w in widths.items():
        ws.column_dimensions[openpyxl.utils.get_column_letter(ci)].width = w


def polish_workbook_layout(wb: openpyxl.Workbook) -> None:
    """Applies institutional print setup, frozen header panes, and auto-fitted widths across all tabs."""
    for ws in wb.worksheets:
        ws.views.sheetView[0].showGridLines = True
        if ws.max_row >= 4:
            ws.freeze_panes = "A4"
        ws.page_setup.orientation = ws.ORIENTATION_LANDSCAPE
        ws.page_setup.paperSize = ws.PAPERSIZE_A4
        ws.sheet_properties.pageSetUpPr.fitToPage = True
        ws.page_setup.fitToWidth = 1
        ws.page_setup.fitToHeight = 0

        for col in ws.columns:
            col_idx = col[0].column
            col_letter = openpyxl.utils.get_column_letter(col_idx)
            max_len = 10
            for cell in col:
                if cell.value is None:
                    continue
                s = str(cell.value)
                if s.startswith("="):
                    continue
                max_len = max(max_len, min(len(s), 44))
            existing_w = ws.column_dimensions[col_letter].width or 0
            ws.column_dimensions[col_letter].width = max(existing_w, max_len + 4)

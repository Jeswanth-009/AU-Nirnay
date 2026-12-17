from __future__ import annotations

import shutil
import subprocess
import tempfile
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, List

import openpyxl

EXCEL_ERROR_TOKENS = ("#REF!", "#NAME?", "#VALUE!", "#DIV/0!", "#N/A", "#NUM!", "Err:")


def _find_soffice() -> str:
    for cand in (
        shutil.which("soffice"),
        shutil.which("libreoffice"),
        r"C:\Program Files\LibreOffice\program\soffice.exe",
        r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
    ):
        if cand and Path(cand).exists():
            return str(cand)
    raise RuntimeError("LibreOffice (soffice) not found on PATH.")


def verify_all_tabs_with_libreoffice(
    xlsx_path: Path,
    expected_treasury: Dict[str, Any] | None = None,
) -> Dict[str, Any]:
    """
    Recalculates the entire 9-tab workbook in Headless LibreOffice Calc and verifies:
      1. Zero Excel error tokens (#REF!, #NAME?, #VALUE!, #DIV/0!, #N/A, Err:) in any tab.
      2. Exact formula parity on 09_AU_Treasury_Working (Bid Cr, Spread, CoF, Outlay, 25x-200x Matrix).
    """
    soffice = _find_soffice()
    with tempfile.TemporaryDirectory() as td:
        tmp_dir = Path(td)
        cmd = [
            soffice,
            "--headless",
            "--convert-to",
            "xlsx",
            "--outdir",
            str(tmp_dir),
            str(xlsx_path),
        ]
        subprocess.run(cmd, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
        recalc_path = tmp_dir / xlsx_path.name
        wb = openpyxl.load_workbook(recalc_path, data_only=True)

        errors: List[str] = []
        sheet_counts: Dict[str, int] = {}
        for name in wb.sheetnames:
            ws = wb[name]
            sheet_counts[name] = ws.max_row
            for row in ws.iter_rows():
                for cell in row:
                    val = cell.value
                    if isinstance(val, str) and any(tok in val for tok in EXCEL_ERROR_TOKENS):
                        errors.append(f"{name}!{cell.coordinate}={val}")

        tab09_checks: List[Dict[str, Any]] = []
        if "09_AU_Treasury_Working" in wb.sheetnames and expected_treasury:
            ws9 = wb["09_AU_Treasury_Working"]

            def _check(cell_ref: str, label: str, expected_val: float, tol: float = 0.02) -> None:
                raw = ws9[cell_ref].value
                actual = float(raw) if raw is not None else float("nan")
                delta = abs(actual - expected_val)
                tab09_checks.append({
                    "cell": f"09_AU_Treasury_Working!{cell_ref}",
                    "label": label,
                    "expected": round(expected_val, 4),
                    "libreoffice": round(actual, 4),
                    "delta": round(delta, 6),
                    "passed": delta <= tol,
                })

            _check("B6", "Application Bid (Cr)", float(expected_treasury["application_bid_exact_cr"]), tol=0.01)
            _check("B9", "Funding Spread (dec)", float(expected_treasury["funding_spread_pct"]) / 100.0, tol=1e-4)
            _check("D12", "Total Cost of Funds (Cr)", float(expected_treasury["cost_of_funds_cr"]), tol=0.002)
            _check("B13", "Total Outlay (Cr)", float(expected_treasury["total_outlay_cr"]), tol=0.01)

            for ci, row_exp in enumerate(expected_treasury.get("pro_rata_matrix", [])[:6], start=2):
                col = openpyxl.utils.get_column_letter(ci)
                _check(f"{col}18", f"{row_exp['oversub_x']}x Allot (Cr)", float(row_exp["allot_cr"]), tol=0.02)
                if row_exp.get("net_gain_cr") is not None:
                    _check(f"{col}21", f"{row_exp['oversub_x']}x Net Gain (Cr)", float(row_exp["net_gain_cr"]), tol=0.02)

        wb.close()
        tab09_passed = sum(1 for c in tab09_checks if c["passed"])
        return {
            "sheets_verified": list(sheet_counts.keys()),
            "formula_errors": errors,
            "zero_errors": len(errors) == 0,
            "tab09_passed": tab09_passed,
            "tab09_total": len(tab09_checks),
            "tab09_details": tab09_checks,
        }

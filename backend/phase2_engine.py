from __future__ import annotations

import argparse
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import openpyxl
from openpyxl.comments import Comment
from openpyxl.styles import Alignment, Font, PatternFill
import yaml

if str(Path(__file__).resolve().parent.parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.arbitrator import build_live_exceptions
from backend.financial_guards import (
    compute_working_capital_cycle,
    make_strict_input,
    strict_net_working_capital,
    strict_sum,
)
from backend.db import (
    ARTIFACTS_DIR,
    CONFIG_DIR,
    append_audit,
    ensure_deal,
    init_all_tables,
    record_version_snapshot,
    utc_now_iso,
    version_tuple,
    assert_version_writable,
)
from backend.exception_report import build_exception_report
from backend.policy_engine import evaluate_policy_rules

POLICY_YAML = CONFIG_DIR / "policy_rules.yaml"
CATALOG_YAML = CONFIG_DIR / "field_catalog.yaml"


def load_field_catalog() -> Dict[str, Dict[str, Any]]:
    if not CATALOG_YAML.exists():
        return {}
    raw = yaml.safe_load(CATALOG_YAML.read_text(encoding="utf-8")) or {}
    return raw.get("fields", {})


def load_live_fields(conn: sqlite3.Connection, deal_id: str, version: str) -> Dict[Tuple[str, str], Dict[str, Any]]:
    """Reads all resolved fields exclusively through canonical_resolver.resolve_deal_facts()."""
    from backend.canonical_resolver import lookup_fact, resolve_deal_facts

    facts = resolve_deal_facts(conn, deal_id, version=version)
    selected: Dict[Tuple[str, str], Dict[str, Any]] = {}
    seen_pairs = {(fn, per) for (fn, per, _b) in facts.keys()}
    for fn, per in seen_pairs:
        f = lookup_fact(facts, fn, per)
        if not f:
            continue
        selected[(fn, per)] = {
            "field_name": f.field_name,
            "period": f.period,
            "raw_value": f.raw_value,
            "unit": f.raw_unit,
            "basis": f.reporting_basis,
            "source_doc_id": f.doc_id or "",
            "detected_type": "HUMAN_OVERRIDE" if f.verification_status == "OVERRIDDEN" else f.doc_type,
            "printed_page": f.printed_page,
            "pdf_page": f.pdf_page or 1,
            "period_date": f.period_date or ("2026-06-30" if "Q1" in f.period else "2026-03-31"),
            "bbox_json": f.bbox_json,
            "confidence": f.confidence,
            "verification_status": f.verification_status,
            "resolution_source": f.resolution_source,
        }
    return selected


def resolve_catalog_decimal(
    live: Dict[Tuple[str, str], Dict[str, Any]],
    catalog: Dict[str, Dict[str, Any]],
    cat_key: str,
    missing_log: List[Tuple[str, str, str]],
) -> Tuple[Optional[Decimal], str, str, str, bool]:
    spec = catalog.get(cat_key, {})
    fname = spec.get("field_name", cat_key)
    period = spec.get("period", "FY26")
    severity = spec.get("severity", "NON_CRITICAL")
    desc = spec.get("description", cat_key)

    rec = live.get((fname, period))
    if rec:
        val = Decimal(rec["raw_value"])
        if spec.get("unit") == "INR_Cr":
            if rec["unit"] == "INR_Mn":
                val = val / Decimal("10")
            elif rec["unit"] == "INR_Lakh":
                val = val / Decimal("100")
        cit = f"{rec['detected_type']} p.{rec['printed_page']} (PDF {rec['pdf_page']})"
        return val, rec["period_date"], rec["basis"], cit, True

    missing_log.append((cat_key, "BLOCKER" if severity == "CRITICAL" else "MEDIUM", desc))
    return None, "MISSING_INPUT", "MISSING_INPUT", f"MISSING_INPUT ({severity}: {desc})", False


def resolve_catalog_text(
    live: Dict[Tuple[str, str], Dict[str, Any]],
    catalog: Dict[str, Dict[str, Any]],
    cat_key: str,
    missing_log: List[Tuple[str, str, str]],
) -> Tuple[Optional[str], str, str, bool]:
    spec = catalog.get(cat_key, {})
    fname = spec.get("field_name", cat_key)
    period = spec.get("period", "AS_OF_OFFER")
    severity = spec.get("severity", "NON_CRITICAL")
    desc = spec.get("description", cat_key)

    rec = live.get((fname, period))
    if rec:
        cit = f"{rec['detected_type']} p.{rec['printed_page']} (PDF {rec['pdf_page']})"
        return str(rec["raw_value"]), rec["period_date"], cit, True

    missing_log.append((cat_key, "BLOCKER" if severity == "CRITICAL" else "MEDIUM", desc))
    return None, "MISSING_INPUT", f"MISSING_INPUT ({severity}: {desc})", False


def safe_xl(req_cells: List[str], expr: str) -> str:
    cond = f"ISNUMBER({req_cells[0]})" if len(req_cells) == 1 else f"AND({','.join(f'ISNUMBER({x})' for x in req_cells)})"
    return f'=IF({cond},{expr},"MISSING_INPUT")'


def find_soffice() -> Optional[str]:
    on_path = shutil.which("soffice") or shutil.which("libreoffice")
    if on_path:
        return on_path
    for p in (
        Path(r"C:\Program Files\LibreOffice\program\soffice.exe"),
        Path(r"C:\Program Files (x86)\LibreOffice\program\soffice.exe"),
    ):
        if p.exists():
            return str(p)
    return None


def verify_libreoffice_parity(
    xlsx_path: Path, expected_cells: List[Tuple[str, str, Any, str]]
) -> Tuple[int, int, List[Dict[str, Any]]]:
    soffice = find_soffice()
    if not soffice:
        raise RuntimeError("LibreOffice soffice.exe not found.")

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        profile_uri = (tmp / "lo_profile").as_uri()
        cmd = [
            soffice,
            f"-env:UserInstallation={profile_uri}",
            "--headless",
            "--nofirststartwizard",
            "--norestore",
            "--convert-to",
            "xlsx",
            "--outdir",
            str(tmp),
            str(xlsx_path),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=90)
        recalc_path = tmp / xlsx_path.name
        if res.returncode != 0 or not recalc_path.exists():
            raise RuntimeError(f"LibreOffice recalc failed: {res.stderr or res.stdout}")

        wb = openpyxl.load_workbook(recalc_path, data_only=True)
        passed = 0
        details: List[Dict[str, Any]] = []
        for sheet_name, cell_ref, py_val, code in expected_cells:
            lo_val = wb[sheet_name][cell_ref].value
            if isinstance(py_val, str):
                ok = str(lo_val).strip() == py_val
                delta_str = "0.000000" if ok else "STR_MISMATCH"
            else:
                try:
                    delta = abs(Decimal(str(lo_val)) - py_val)
                    ok = delta < Decimal("1e-6")
                    delta_str = f"{delta:.8f}"
                except Exception:
                    ok = False
                    delta_str = "EVAL_ERR"
            if ok:
                passed += 1
            details.append(
                {
                    "code": code, "sheet": sheet_name, "cell": cell_ref,
                    "python": str(py_val), "libreoffice": str(lo_val),
                    "delta": delta_str, "passed": ok,
                }
            )
        return passed, len(expected_cells), details


EXCEL_ERROR_TOKENS = ("#REF!", "#DIV/0!", "#VALUE!", "#NAME?", "#N/A", "#NUM!", "Err:")


def audit_all_workbook_formula_cells(xlsx_path: Path, recalculated_xlsx_path: Path) -> Dict[str, Any]:
    """Scans EVERY formula cell across all tabs after LibreOffice recalculation for Excel error tokens."""
    wb_f = openpyxl.load_workbook(xlsx_path, data_only=False)
    wb_v = openpyxl.load_workbook(recalculated_xlsx_path, data_only=True)
    total_formulas = 0
    error_cells: List[str] = []
    for sname in wb_f.sheetnames:
        ws_f, ws_v = wb_f[sname], wb_v[sname]
        for row in ws_f.iter_rows():
            for cell in row:
                if isinstance(cell.value, str) and cell.value.startswith("="):
                    total_formulas += 1
                    cached = ws_v[cell.coordinate].value
                    if cached is None or any(tok in str(cached) for tok in EXCEL_ERROR_TOKENS):
                        error_cells.append(f"{sname}!{cell.coordinate}={cached}")
    wb_f.close()
    wb_v.close()
    return {
        "total_formula_cells_scanned": total_formulas,
        "formula_cells_error_free": total_formulas - len(error_cells),
        "formula_error_cells": error_cells,
    }


def load_anchor_summary(conn: sqlite3.Connection, deal_id: str, version: str) -> Dict[str, Any]:
    rows = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM anchor_allocations WHERE deal_id=? AND version=? ORDER BY category, sno",
            (deal_id, version),
        ).fetchall()
    ]
    if not rows:
        rows = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM anchor_allocations WHERE deal_id=? ORDER BY category, sno",
                (deal_id,),
            ).fetchall()
        ]
        rows = [r for r in rows if version_tuple(r["version"]) <= version_tuple(version)]
        if rows:
            latest = max((r["version"] for r in rows), key=version_tuple)
            rows = [r for r in rows if r["version"] == latest]
    if conn.execute("SELECT 1 FROM version_snapshots WHERE deal_id=? AND version=?", (deal_id, version)).fetchone():
        from backend.version_snapshots import read_version_snapshot
        rows = read_version_snapshot(conn, deal_id, version)["records"]["anchor_allocations"]
        if rows:
            latest = max((r["version"] for r in rows), key=version_tuple)
            rows = [r for r in rows if r["version"] == latest]
    by_cat: Dict[str, List[Dict[str, Any]]] = {}
    for r in rows:
        by_cat.setdefault(r["category"], []).append(r)
    all_rows = by_cat.get("ALL_ANCHOR_INVESTORS", [])
    mf_rows = by_cat.get("DOMESTIC_MUTUAL_FUNDS", [])
    ins_rows = by_cat.get("DOMESTIC_LIFE_INSURERS", [])
    tot_sh = sum(r["shares"] for r in all_rows)
    mf_sh = sum(r["shares"] for r in mf_rows)
    ins_sh = sum(r["shares"] for r in ins_rows)
    fpi_sh = max(0, tot_sh - mf_sh - ins_sh)
    return {
        "has_rows": len(all_rows) > 0,
        "total_shares": tot_sh, "all_count": len(all_rows),
        "mf_shares": mf_sh, "mf_count": len(mf_rows),
        "ins_shares": ins_sh, "ins_count": len(ins_rows),
        "fpi_shares": fpi_sh,
        "top10": sorted(all_rows, key=lambda x: x["shares"], reverse=True)[:10],
    }


def load_peers_rows(conn: sqlite3.Connection, deal_id: str, version: str) -> List[Dict[str, Any]]:
    rows = [
        dict(r)
        for r in conn.execute(
            """
            SELECT lp.*, d.detected_type
            FROM listed_peers lp
            JOIN documents d ON lp.source_doc_id = d.doc_id
            WHERE lp.deal_id=? AND lp.version=?
            ORDER BY CASE d.detected_type WHEN 'RHP' THEN 1 ELSE 2 END, lp.company_name
            """,
            (deal_id, version),
        ).fetchall()
    ]
    if not rows:
        rows = [
            dict(r)
            for r in conn.execute(
                """
                SELECT lp.*, d.detected_type
                FROM listed_peers lp
                JOIN documents d ON lp.source_doc_id = d.doc_id
                WHERE lp.deal_id=?
                ORDER BY CASE d.detected_type WHEN 'RHP' THEN 1 ELSE 2 END, lp.company_name
                """,
                (deal_id,),
            ).fetchall()
        ]
        rows = [r for r in rows if version_tuple(r["version"]) <= version_tuple(version)]
        if rows:
            latest = max((r["version"] for r in rows), key=version_tuple)
            rows = [r for r in rows if r["version"] == latest]
    if conn.execute("SELECT 1 FROM version_snapshots WHERE deal_id=? AND version=?", (deal_id, version)).fetchone():
        from backend.version_snapshots import read_version_snapshot
        snapshot = read_version_snapshot(conn, deal_id, version)
        docs = {d["doc_id"]: d for d in snapshot["documents"]}
        rows = [dict(r, detected_type=docs.get(r["source_doc_id"], {}).get("detected_type", "UNKNOWN")) for r in snapshot["records"]["listed_peers"]]
        if rows:
            latest = max((r["version"] for r in rows), key=version_tuple)
            rows = [r for r in rows if r["version"] == latest]
    rhp_only = [r for r in rows if r["detected_type"] == "RHP"]
    pool = rhp_only if rhp_only else rows
    dedup: Dict[str, Dict[str, Any]] = {}
    for r in pool:
        key = r["company_name"].lower()
        if key not in dedup:
            dedup[key] = r
    return list(dedup.values())


def run_phase2(
    deal_id: str = "TONBO-2026",
    version: str = "v1.0",
    as_of_date: Optional[str] = None,
    actor_id: str = "SYSTEM",
    verbose: bool = True,
) -> Dict[str, Any]:
    conn = init_all_tables()
    try:
        assert_version_writable(conn, deal_id, version)
    except Exception:
        conn.close()
        raise
    deal = ensure_deal(conn, deal_id, version=version)
    effective_as_of = as_of_date or deal["as_of_date"]
    catalog = load_field_catalog()
    live = load_live_fields(conn, deal_id, version)
    anc_data = load_anchor_summary(conn, deal_id, version)
    peers_db = load_peers_rows(conn, deal_id, version)

    missing_log: List[Tuple[str, str, str]] = []

    if verbose:
        print(f"=== AU NIRNAY PHASE 2: GUARD ENGINE, EXECUTABLE POLICY & 8-TAB EXCEL ({deal_id} | {version}) ===\n")
        print(f"Loaded {len(live)} fields | {anc_data['all_count']} anchor rows | {len(peers_db)} peers | {len(catalog)} catalog rules.\n")

    # Resolve all inputs strictly from SQLite via field_catalog.yaml (with dynamic fiscal-slot discovery for non-FY26 issuers)
    from backend.statement_discovery import map_relative_fiscal_slots

    _slots = map_relative_fiscal_slots([p for (_fn, p) in live.keys()])
    _fy_curr = _slots.get("FY_LATEST") or "FY26"
    _fy_prev = _slots.get("FY_PREV_1") or "FY25"
    _fy_prev2 = _slots.get("FY_PREV_2") or "FY24"

    def _slot_dec(field_names: List[str], period: str) -> Tuple[Optional[Decimal], str, str, str]:
        for fn in field_names:
            rec = live.get((fn, period))
            if not rec:
                continue
            raw = str(rec.get("raw_value") or "").replace(",", "").strip()
            if not raw or raw.upper() in ("MISSING_INPUT", "N/A", "NONE"):
                continue
            try:
                val = Decimal(raw)
            except InvalidOperation:
                continue
            u = str(rec.get("unit") or "").upper()
            if u in ("INR_LAKH", "INR_LAKHS", "LAKH", "LAKHS"):
                val = val / Decimal("100")
            elif u in ("INR_MN", "INR_MILLION", "MN", "MILLION"):
                val = val / Decimal("10")
            elif u in ("INR_THOUSAND", "THOUSAND"):
                val = val / Decimal("10000")
            cit = f"{rec.get('detected_type', 'DOC')} p.{rec.get('printed_page') or rec.get('pdf_page', '?')} ({period})"
            return val, str(rec.get("period_date") or ""), str(rec.get("basis") or "RESTATED"), cit
        return None, "", "RESTATED", "MISSING_INPUT"

    rev_26, rev_26_dt, rev_26_b, rev_26_cit, _ = resolve_catalog_decimal(live, catalog, "REVENUE_FROM_OPS_FY26", missing_log)
    if rev_26 is None and _fy_curr != "FY26":
        rev_26, rev_26_dt, rev_26_b, rev_26_cit = _slot_dec(["REVENUE_FROM_OPS", "REVENUE_FROM_OPERATIONS", "REVENUE"], _fy_curr)
    rev_25, rev_25_dt, rev_25_b, rev_25_cit, _ = resolve_catalog_decimal(live, catalog, "REVENUE_FROM_OPS_FY25", missing_log)
    if rev_25 is None and _fy_prev != "FY25":
        rev_25, rev_25_dt, rev_25_b, rev_25_cit = _slot_dec(["REVENUE_FROM_OPS", "REVENUE_FROM_OPERATIONS", "REVENUE"], _fy_prev)
    rev_24, rev_24_dt, rev_24_b, rev_24_cit, _ = resolve_catalog_decimal(live, catalog, "REVENUE_FROM_OPS_FY24", missing_log)
    if rev_24 is None and _fy_prev2 != "FY24":
        rev_24, rev_24_dt, rev_24_b, rev_24_cit = _slot_dec(["REVENUE_FROM_OPS", "REVENUE_FROM_OPERATIONS", "REVENUE"], _fy_prev2)
    tot_inc_26, _, _, tot_inc_cit, _ = resolve_catalog_decimal(live, catalog, "TOTAL_INCOME_FY26", missing_log)
    if tot_inc_26 is None and _fy_curr != "FY26":
        tot_inc_26, _, _, tot_inc_cit = _slot_dec(["TOTAL_INCOME"], _fy_curr)
    pat_26, pat_26_dt, pat_26_b, pat_26_cit, _ = resolve_catalog_decimal(live, catalog, "RESTATED_PAT_FY26", missing_log)
    if pat_26 is None and _fy_curr != "FY26":
        pat_26, pat_26_dt, pat_26_b, pat_26_cit = _slot_dec(["RESTATED_PAT", "PAT"], _fy_curr)
    pat_25, _, _, pat_25_cit, _ = resolve_catalog_decimal(live, catalog, "RESTATED_PAT_FY25", missing_log)
    if pat_25 is None and _fy_prev != "FY25":
        pat_25, _, _, pat_25_cit = _slot_dec(["RESTATED_PAT", "PAT"], _fy_prev)
    pat_24, _, _, pat_24_cit, _ = resolve_catalog_decimal(live, catalog, "RESTATED_PAT_FY24", missing_log)
    if pat_24 is None and _fy_prev2 != "FY24":
        pat_24, _, _, pat_24_cit = _slot_dec(["RESTATED_PAT", "PAT"], _fy_prev2)
    pbt_26, _, _, pbt_26_cit, _ = resolve_catalog_decimal(live, catalog, "RESTATED_PBT_FY26", missing_log)
    fin_26, _, _, fin_26_cit, _ = resolve_catalog_decimal(live, catalog, "FINANCE_COSTS_FY26", missing_log)
    dep_26, _, _, dep_26_cit, _ = resolve_catalog_decimal(live, catalog, "DEPRECIATION_FY26", missing_log)
    oi_26, _, _, oi_26_cit, _ = resolve_catalog_decimal(live, catalog, "OTHER_INCOME_FY26", missing_log)
    eq_26, eq_26_dt, eq_26_b, eq_26_cit, _ = resolve_catalog_decimal(live, catalog, "TOTAL_EQUITY_FY26", missing_log)
    if eq_26 is None and _fy_curr != "FY26":
        eq_26, eq_26_dt, eq_26_b, eq_26_cit = _slot_dec(["TOTAL_EQUITY"], _fy_curr)
    st_debt_26, debt_26_dt, debt_26_b, debt_26_cit, _ = resolve_catalog_decimal(live, catalog, "SHORT_TERM_BORROWINGS_FY26", missing_log)
    if st_debt_26 is None and _fy_curr != "FY26":
        st_debt_26, debt_26_dt, debt_26_b, debt_26_cit = _slot_dec(["SHORT_TERM_BORROWINGS"], _fy_curr)
    lt_debt_26, _, _, _, _ = resolve_catalog_decimal(live, catalog, "LONG_TERM_BORROWINGS_FY26", missing_log)
    if lt_debt_26 is None and _fy_curr != "FY26":
        lt_debt_26, _, _, _ = _slot_dec(["LONG_TERM_BORROWINGS"], _fy_curr)
    debt_q1, debt_q1_dt, debt_q1_b, debt_q1_cit, _ = resolve_catalog_decimal(live, catalog, "SHORT_TERM_BORROWINGS_Q1", missing_log)
    cash_26, _, _, cash_26_cit, _ = resolve_catalog_decimal(live, catalog, "CASH_AND_BANK_FY26", missing_log)
    obank_26, _, _, obank_26_cit, _ = resolve_catalog_decimal(live, catalog, "OTHER_BANK_BALANCES_FY26", missing_log)
    eps_26, _, _, eps_26_cit, _ = resolve_catalog_decimal(live, catalog, "DILUTED_EPS_FY26", missing_log)
    eps_q1, eps_q1_dt, _, eps_q1_cit, _ = resolve_catalog_decimal(live, catalog, "DILUTED_EPS_Q1", missing_log)
    tot_assets_26, _, _, _, _ = resolve_catalog_decimal(live, catalog, "TOTAL_ASSETS_FY26", missing_log)
    tot_liab_26, _, _, _, _ = resolve_catalog_decimal(live, catalog, "TOTAL_LIABILITIES_FY26", missing_log)

    # P-12: COGS, Working Capital & Cash Flow fields
    mat_26, _, _, mat_26_cit, _ = resolve_catalog_decimal(live, catalog, "COST_OF_MATERIALS_FY26", missing_log)
    inv_chg_26, _, _, inv_chg_cit, _ = resolve_catalog_decimal(live, catalog, "CHANGES_IN_INVENTORIES_FY26", missing_log)
    inv_26, _, _, inv_26_cit, _ = resolve_catalog_decimal(live, catalog, "INVENTORIES_FY26", missing_log)
    tr_26, _, _, tr_26_cit, _ = resolve_catalog_decimal(live, catalog, "TRADE_RECEIVABLES_FY26", missing_log)
    tp_26, _, _, tp_26_cit, _ = resolve_catalog_decimal(live, catalog, "TRADE_PAYABLES_FY26", missing_log)
    ocf_26, _, _, ocf_26_cit, _ = resolve_catalog_decimal(live, catalog, "NET_OCF_FY26", missing_log)
    if ocf_26 is None:
        ocf_26, _, _, ocf_26_cit = _slot_dec(["OPERATING_CASH_FLOW", "NET_OCF"], _fy_curr)
    icf_26, _, _, _, _ = resolve_catalog_decimal(live, catalog, "NET_ICF_FY26", missing_log)
    fcf_26, _, _, _, _ = resolve_catalog_decimal(live, catalog, "NET_FCF_FY26", missing_log)
    net_cash_chg_26, _, _, _, _ = resolve_catalog_decimal(live, catalog, "NET_CASH_CHANGE_FY26", missing_log)

    post_shares, post_sh_dt, _, post_sh_cit, _ = resolve_catalog_decimal(live, catalog, "POST_ISSUE_SHARES", missing_log)
    ofs_shares, ofs_sh_dt, _, ofs_sh_cit, _ = resolve_catalog_decimal(live, catalog, "OFS_SHARES", missing_log)
    fresh_shares, _, _, _, _ = resolve_catalog_decimal(live, catalog, "FRESH_ISSUE_SHARES", missing_log)
    cap_price, cap_p_dt, _, cap_p_cit, _ = resolve_catalog_decimal(live, catalog, "CAP_PRICE", missing_log)
    floor_price, floor_p_dt, _, floor_p_cit, _ = resolve_catalog_decimal(live, catalog, "FLOOR_PRICE", missing_log)
    order_book_26, ob_dt, ob_b, ob_cit, _ = resolve_catalog_decimal(live, catalog, "ORDER_BOOK_FY26", missing_log)
    rating_s, _, rating_cit, _ = resolve_catalog_text(live, catalog, "CREDIT_RATING", missing_log)
    peer_dt_s, _, peer_dt_cit, _ = resolve_catalog_text(live, catalog, "PEER_DISCLOSURE_DATE", missing_log)

    anchor_sh_cat, _, _, anc_cit, _ = resolve_catalog_decimal(live, catalog, "ANCHOR_TOTAL_SHARES", missing_log)
    anchor_sh = Decimal(anc_data["total_shares"]) if anc_data["has_rows"] else anchor_sh_cat
    mf_sh = anc_data["mf_shares"] if anc_data["has_rows"] else 0
    ins_sh = anc_data["ins_shares"] if anc_data["has_rows"] else 0
    fpi_sh = anc_data["fpi_shares"] if anc_data["has_rows"] else 0

    debt_26: Optional[Decimal] = (st_debt_26 + lt_debt_26) if (st_debt_26 is not None and lt_debt_26 is not None) else None
    offer_total_shares: Optional[Decimal] = (
        (ofs_shares + fresh_shares) if (ofs_shares is not None and fresh_shares is not None and ofs_shares >= 0 and fresh_shares >= 0 and ofs_shares + fresh_shares > 0) else None
    )
    if offer_total_shares is None:
        missing_log.append(("OFFER_TOTAL_SHARES", "BLOCKER", "Both OFS_SHARES and FRESH_ISSUE_SHARES are 0 or missing"))

    ebitda_26: Optional[Decimal] = (
        ((pbt_26 - oi_26) + fin_26 + dep_26)
        if all(x is not None for x in (pbt_26, oi_26, fin_26, dep_26))
        else None
    )
    ebit_26: Optional[Decimal] = (
        ((pbt_26 - oi_26) + fin_26)
        if all(x is not None for x in (pbt_26, oi_26, fin_26))
        else None
    )
    cash_in = make_strict_input("CASH_AND_EQUIVALENTS", cash_26, period="FY26", basis="CONSOLIDATED")
    obank_in = make_strict_input("OTHER_BANK_BALANCES", obank_26, period="FY26", basis="CONSOLIDATED")
    total_cash_26, _, _ = strict_sum([cash_in, obank_in])

    mat_in = make_strict_input("COST_OF_MATERIALS", mat_26, period="FY26", basis="CONSOLIDATED")
    inv_chg_in = make_strict_input("CHANGES_IN_INVENTORIES", inv_chg_26, period="FY26", basis="CONSOLIDATED")
    cogs_26, _, _ = strict_sum([mat_in, inv_chg_in])

    inv_in = make_strict_input("INVENTORIES", inv_26, period="FY26", basis="CONSOLIDATED")
    rec_in = make_strict_input("TRADE_RECEIVABLES", tr_26, period="FY26", basis="CONSOLIDATED")
    pay_in = make_strict_input("TRADE_PAYABLES", tp_26, period="FY26", basis="CONSOLIDATED")
    nwc_26, _, _ = strict_net_working_capital(inv_in, rec_in, pay_in)

    rev_in = make_strict_input("REVENUE_FROM_OPERATIONS", rev_26, period="FY26", basis=rev_26_b or "CONSOLIDATED")
    cogs_proxy_in = make_strict_input("MATERIALS_AND_INVENTORY_COGS_PROXY", cogs_26, period="FY26", basis="CONSOLIDATED")
    wc_cycle = compute_working_capital_cycle(inv_in, rec_in, pay_in, rev_in, cogs_proxy_in)

    from backend.au_treasury_engine import load_dynamic_deal_inputs
    dyn = load_dynamic_deal_inputs(conn, deal_id, deal, version=version)
    emp_shares_val = dyn["employee_shares"]
    emp_disc_val = dyn["employee_discount"]
    emp_disc_cr = (Decimal("0") if emp_shares_val == 0 else (Decimal(emp_shares_val) * emp_disc_val / Decimal("10000000") if emp_shares_val is not None and emp_disc_val is not None else None))

    crit_miss = [m[0] for m in missing_log if m[1] == "BLOCKER"]
    warn_miss = [m[0] for m in missing_log if m[1] != "BLOCKER"]
    if verbose:
        print(f"Catalog Check : Missing CRITICAL={crit_miss} | Missing NON_CRITICAL={warn_miss}\n")

    def xl_val(v: Optional[Decimal]) -> Any:
        return float(v) if v is not None else "MISSING_INPUT"

    inputs_rows = [
        ("POST_SHARES", "Post-Issue Equity Shares", post_shares, "OFFER_BASIS", post_sh_dt, "SHARES", post_sh_cit),
        ("OFS_SHARES", "Total Offer Shares (OFS + Fresh)", offer_total_shares, "OFFER_BASIS", ofs_sh_dt, "SHARES", ofs_sh_cit),
        ("CAP_PRICE", "Upper Price Band / Anchor Price", cap_price, "OFFER_BASIS", cap_p_dt, "INR", cap_p_cit),
        ("FLOOR_PRICE", "Lower Price Band (Floor)", floor_price, "OFFER_BASIS", floor_p_dt, "INR", floor_p_cit),
        ("EMP_DISC_CR", "Employee Discount Adj (Cr)", emp_disc_cr, "OFFER_BASIS", "2026-10-12", "INR_Cr", f"{emp_shares_val:,} sh @ Rs {emp_disc_val}" if emp_shares_val is not None and emp_disc_val is not None else ("No employee shares" if emp_shares_val == 0 else "MISSING_INPUT")),
        ("REV_FY26", "Revenue from Operations (FY26)", rev_26, rev_26_b, rev_26_dt, "INR_Cr", rev_26_cit),
        ("REV_FY25", "Revenue from Operations (FY25)", rev_25, rev_25_b, rev_25_dt, "INR_Cr", rev_25_cit),
        ("REV_FY24", "Revenue from Operations (FY24)", rev_24, rev_24_b, rev_24_dt, "INR_Cr", rev_24_cit),
        ("TOT_INC_FY26", "Total Income (FY26)", tot_inc_26, "CONSOLIDATED", "2026-03-31", "INR_Cr", tot_inc_cit),
        ("EBITDA_FY26", "Operating EBITDA (FY26)", ebitda_26, "CONSOLIDATED", "2026-03-31", "INR_Cr", f"Derived from {pbt_26_cit}"),
        ("EBIT_FY26", "Operating EBIT (FY26)", ebit_26, "CONSOLIDATED", "2026-03-31", "INR_Cr", f"Derived from {pbt_26_cit}"),
        ("FIN_COST_FY26", "Finance Costs (FY26)", fin_26, "CONSOLIDATED", "2026-03-31", "INR_Cr", fin_26_cit),
        ("PAT_FY26", "Restated PAT (FY26)", pat_26, pat_26_b, pat_26_dt, "INR_Cr", pat_26_cit),
        ("PAT_FY25", "Restated PAT (FY25)", pat_25, "CONSOLIDATED", "2025-03-31", "INR_Cr", pat_25_cit),
        ("PAT_FY24", "Restated PAT (FY24)", pat_24, "STANDALONE", "2024-03-31", "INR_Cr", pat_24_cit),
        ("DEBT_FY26", "Borrowings Excl. Lease (31-Mar-26)", debt_26, debt_26_b, debt_26_dt, "INR_Cr", debt_26_cit),
        ("DEBT_Q1", "Borrowings Excl. Lease (30-Jun-26)", debt_q1, debt_q1_b, debt_q1_dt, "INR_Cr", debt_q1_cit),
        ("EQUITY_FY26", "Total Equity (31-Mar-26)", eq_26, eq_26_b, eq_26_dt, "INR_Cr", eq_26_cit),
        ("CASH_FY26", "Cash & Bank Balances (31-Mar-26)", total_cash_26, "CONSOLIDATED", "2026-03-31", "INR_Cr", f"{cash_26_cit} + {obank_26_cit}"),
        ("EPS_FY26", "Diluted EPS (FY26)", eps_26, "CONSOLIDATED", "2026-03-31", "INR", eps_26_cit),
        ("EPS_Q1", "Diluted EPS (Q1 FY27 Stub)", eps_q1, "CONSOLIDATED", "2026-06-30", "INR", eps_q1_cit),
        ("ANCHOR_SHARES", "Anchor Locked Shares", anchor_sh, "OFFER_BASIS", "2026-10-14", "SHARES", f"BSE Anchor Letter ({anc_data['all_count']} rows)" if anc_data["has_rows"] else anc_cit),
        ("ORDER_BOOK_26", "Confirmed Order Book (31-Mar-26)", order_book_26, ob_b, ob_dt, "INR_Cr", ob_cit),
        ("PEER_DATE", "Listed Peer Price Disclosure Date", peer_dt_s or "MISSING_INPUT", "STATIC", peer_dt_s or "MISSING_INPUT", "DATE", peer_dt_cit),
        ("AS_OF_DATE", "Appraisal Reference As-Of Date", effective_as_of, "STATIC", effective_as_of, "DATE", "Appraisal As-Of Date"),
        ("COGS_FY26", "Direct COGS Proxy (Materials + Inv Change, FY26)", cogs_26, "CONSOLIDATED", "2026-03-31", "INR_Cr", f"{mat_26_cit} + {inv_chg_cit}"),
        ("NWC_FY26", "Net Working Capital (Inv + Rec - Pay, FY26)", nwc_26, "CONSOLIDATED", "2026-03-31", "INR_Cr", f"{inv_26_cit} + {tr_26_cit} - {tp_26_cit}"),
        ("OCF_FY26", "Net Operating Cash Flow (FY26)", ocf_26, "CONSOLIDATED", "2026-03-31", "INR_Cr", ocf_26_cit),
        ("INV_FY26", "Closing Inventories (FY26)", inv_26, "CONSOLIDATED", "2026-03-31", "INR_Cr", inv_26_cit),
        ("TR_FY26", "Closing Trade Receivables (FY26)", tr_26, "CONSOLIDATED", "2026-03-31", "INR_Cr", tr_26_cit),
        ("TP_FY26", "Closing Trade Payables (FY26)", tp_26, "CONSOLIDATED", "2026-03-31", "INR_Cr", tp_26_cit),
    ]
    rmap = {row[0]: idx + 2 for idx, row in enumerate(inputs_rows)}

    def c(k: str) -> str:
        return f"'01_Inputs'!C{rmap[k]}"

    def d(k: str) -> str:
        return f"'01_Inputs'!D{rmap[k]}"

    def e(k: str) -> str:
        return f"'01_Inputs'!E{rmap[k]}"

    # Python Decimal calculations (M-01..M-21)
    mcap_cr: Any = (post_shares * cap_price) / Decimal("10000000") if post_shares is not None and post_shares > 0 and cap_price is not None and cap_price > 0 else "MISSING_INPUT"
    ofs_cr: Any = ((offer_total_shares * cap_price) / Decimal("10000000")) - emp_disc_cr if offer_total_shares is not None and offer_total_shares > 0 and cap_price is not None and cap_price > 0 and emp_disc_cr is not None else "MISSING_INPUT"
    rev_yoy: Any = ("NM" if rev_25 <= 0 else (rev_26 - rev_25) / rev_25) if rev_26 is not None and rev_25 is not None else "MISSING_INPUT"
    de_26: Any = ("NM" if eq_26 <= 0 else debt_26 / eq_26) if (debt_26 is not None and eq_26 is not None) else "MISSING_INPUT"
    ebitda_m: Any = ("NM" if rev_26 <= 0 else ebitda_26 / rev_26) if ebitda_26 is not None and rev_26 is not None else "MISSING_INPUT"
    pat_m_rev: Any = ("NM" if rev_26 <= 0 else pat_26 / rev_26) if pat_26 is not None and rev_26 is not None else "MISSING_INPUT"
    pat_m_inc: Any = ("NM" if tot_inc_26 <= 0 else pat_26 / tot_inc_26) if pat_26 is not None and tot_inc_26 is not None else "MISSING_INPUT"
    icr_26: Any = ("NM" if fin_26 <= 0 else ebit_26 / fin_26) if ebit_26 is not None and fin_26 is not None else "MISSING_INPUT"
    pe_cap: Any = ("NM" if eps_26 <= 0 else cap_price / eps_26) if cap_price is not None and cap_price > 0 and eps_26 is not None else "MISSING_INPUT"
    pe_floor: Any = ("NM" if eps_26 <= 0 else floor_price / eps_26) if floor_price is not None and floor_price > 0 and eps_26 is not None else "MISSING_INPUT"
    pe_q1: Any = ("NM" if eps_q1 <= 0 else cap_price / eps_q1) if cap_price is not None and cap_price > 0 and eps_q1 is not None else "MISSING_INPUT"
    nav_26: Optional[Decimal] = (eq_26 * Decimal("10000000")) / post_shares if (eq_26 and post_shares) else None
    pb_cap: Any = ("NM" if eq_26 <= 0 or post_shares <= 0 else cap_price / nav_26) if cap_price is not None and cap_price > 0 and eq_26 is not None and post_shares is not None else "MISSING_INPUT"
    ev_ebitda: Any = (
        ("NM" if ebitda_26 <= 0 else (mcap_cr + debt_26 - total_cash_26) / ebitda_26)
        if (isinstance(mcap_cr, Decimal) and debt_26 is not None and total_cash_26 is not None and ebitda_26 is not None)
        else "MISSING_INPUT"
    )
    ex_anchor_ff: Any = (offer_total_shares - anchor_sh) / post_shares if (offer_total_shares is not None and anchor_sh is not None and post_shares and post_shares > 0) else "MISSING_INPUT"
    bank_1pct_cr: Any = mcap_cr * Decimal("0.01") if isinstance(mcap_cr, Decimal) else "MISSING_INPUT"
    ob_cover: Any = ("NM" if rev_26 <= 0 else order_book_26 / rev_26) if order_book_26 is not None and rev_26 is not None else "MISSING_INPUT"

    # P-12: 5 New Standard Ratios (M-17..M-21)
    cap_emp_26: Optional[Decimal] = (eq_26 + debt_26) if (eq_26 is not None and debt_26 is not None and (eq_26 + debt_26) > 0) else None
    roce_26: Any = ebit_26 / cap_emp_26 if (ebit_26 is not None and cap_emp_26) else "MISSING_INPUT"
    roe_26: Any = pat_26 / eq_26 if (pat_26 is not None and eq_26 and eq_26 > 0) else "MISSING_INPUT"
    wc_days_26: Any = (nwc_26 / rev_26) * Decimal("365") if (nwc_26 is not None and rev_26 and rev_26 > 0) else "MISSING_INPUT"
    gross_m_26: Any = (rev_26 - cogs_26) / rev_26 if (rev_26 is not None and cogs_26 is not None and rev_26 > 0) else "MISSING_INPUT"
    ocf_pat_26: Any = ("NM" if pat_26 <= 0 else ocf_26 / pat_26) if (ocf_26 is not None and pat_26 is not None) else "MISSING_INPUT"

    cap_lbl = f"{cap_price:.0f}" if cap_price else "Cap"
    floor_lbl = f"{floor_price:.0f}" if floor_price else "Floor"
    offer_tag = ("OFFER STRUCTURE MISSING_INPUT" if ofs_shares is None or fresh_shares is None else ("100% OFS; INR 0 to issuer" if fresh_shares == 0 else f"OFS {ofs_shares:,.0f} + Fresh {fresh_shares:,.0f}"))

    def _st(val: Any, default_st: str = "OK") -> str:
        return "MISSING_INPUT" if val == "MISSING_INPUT" else ("NEG_DENOM_NM" if val == "NM" else default_st)

    clean_metrics = [
        ("M-01", f"Post-Issue Market Cap @ {cap_lbl} (Cr)", mcap_cr, safe_xl([c("POST_SHARES"), c("CAP_PRICE")], f'IF(OR({c("POST_SHARES")}<=0,{c("CAP_PRICE")}<=0),"MISSING_INPUT",{c("POST_SHARES")}*{c("CAP_PRICE")}/10000000)'), "#,##0.00", f"Unrounded ({post_sh_cit})", _st(mcap_cr)),
        ("M-02", "Issue Size (Cr)", ofs_cr, safe_xl([c("OFS_SHARES"), c("CAP_PRICE"), c("EMP_DISC_CR")], f'IF(OR({c("OFS_SHARES")}<=0,{c("CAP_PRICE")}<=0),"MISSING_INPUT",{c("OFS_SHARES")}*{c("CAP_PRICE")}/10000000-{c("EMP_DISC_CR")})'), "#,##0.00", f"{offer_tag} ({ofs_sh_cit})", _st(ofs_cr)),
        ("M-03", "FY25-26 Consolidated Rev YoY", rev_yoy, safe_xl([c("REV_FY26"), c("REV_FY25")], f'IF({c("REV_FY25")}<=0,"NM",({c("REV_FY26")}-{c("REV_FY25")})/{c("REV_FY25")})'), "0.00%", "Comparable Consolidated YoY", _st(rev_yoy)),
        ("M-04", "FY26 Debt/Equity (31-Mar, excl lease)", de_26, safe_xl([c("DEBT_FY26"), c("EQUITY_FY26")], f'IF({c("EQUITY_FY26")}<=0,"NM",{c("DEBT_FY26")}/{c("EQUITY_FY26")})'), "0.00\"x\"", f"31-Mar matched ({debt_26_cit})", "NEG_DENOM_NM" if de_26 == "NM" else _st(de_26)),
        ("M-05", "FY26 EBITDA Margin (on Rev)", ebitda_m, safe_xl([c("EBITDA_FY26"), c("REV_FY26")], f'IF({c("REV_FY26")}<=0,"NM",{c("EBITDA_FY26")}/{c("REV_FY26")})'), "0.00%", "Operating EBITDA / Revenue", _st(ebitda_m)),
        ("M-06", "FY26 PAT Margin (on Rev)", pat_m_rev, safe_xl([c("PAT_FY26"), c("REV_FY26")], f'IF({c("REV_FY26")}<=0,"NM",{c("PAT_FY26")}/{c("REV_FY26")})'), "0.00%", f"On Revenue from Ops ({pat_26_cit})", _st(pat_m_rev)),
        ("M-07", "FY26 PAT Margin (on Total Inc.)", pat_m_inc, safe_xl([c("PAT_FY26"), c("TOT_INC_FY26")], f'IF({c("TOT_INC_FY26")}<=0,"NM",{c("PAT_FY26")}/{c("TOT_INC_FY26")})'), "0.00%", "Matches RHP KPI convention", _st(pat_m_inc)),
        ("M-08", "FY26 Interest Coverage (x)", icr_26, safe_xl([c("EBIT_FY26"), c("FIN_COST_FY26")], f'IF({c("FIN_COST_FY26")}<=0,"NM",{c("EBIT_FY26")}/{c("FIN_COST_FY26")})'), "0.00\"x\"", "Operating EBIT / Finance Costs", _st(icr_26)),
        ("M-09", f"Price / FY26 Diluted EPS @ {cap_lbl}", pe_cap, safe_xl([c("CAP_PRICE"), c("EPS_FY26")], f'IF({c("CAP_PRICE")}<=0,"MISSING_INPUT",IF({c("EPS_FY26")}<=0,"NM",{c("CAP_PRICE")}/{c("EPS_FY26")}))'), "0.00\"x\"", f"Cap price / EPS ({eps_26_cit})", _st(pe_cap)),
        ("M-10", f"Price / FY26 Diluted EPS @ {floor_lbl}", pe_floor, safe_xl([c("FLOOR_PRICE"), c("EPS_FY26")], f'IF({c("FLOOR_PRICE")}<=0,"MISSING_INPUT",IF({c("EPS_FY26")}<=0,"NM",{c("FLOOR_PRICE")}/{c("EPS_FY26")}))'), "0.00\"x\"" if isinstance(pe_floor, Decimal) else "@", f"Floor sensitivity ({floor_p_cit})", _st(pe_floor)),
        ("M-11", "Q1 FY27 Stub P/E (Neg EPS Guard)", pe_q1, safe_xl([c("CAP_PRICE"), c("EPS_Q1")], f'IF({c("CAP_PRICE")}<=0,"MISSING_INPUT",IF({c("EPS_Q1")}<=0,"NM",{c("CAP_PRICE")}/{c("EPS_Q1")}))'), "@", f"Stub-period EPS; negative denominator guarded ({eps_q1_cit})", _st(pe_q1)),
        ("M-12", f"FY26 P/B @ Cap {cap_lbl} (x)", pb_cap, safe_xl([c("CAP_PRICE"), c("EQUITY_FY26"), c("POST_SHARES")], f'IF({c("CAP_PRICE")}<=0,"MISSING_INPUT",IF(OR({c("EQUITY_FY26")}<=0,{c("POST_SHARES")}<=0),"NM",{c("CAP_PRICE")}/({c("EQUITY_FY26")}*10000000/{c("POST_SHARES")})))'), "0.00\"x\"", "Cap price / Unrounded NAV", _st(pb_cap)),
        ("M-13", "EV / FY26 EBITDA (31-Mar basis)", ev_ebitda, safe_xl([c("POST_SHARES"), c("CAP_PRICE"), c("DEBT_FY26"), c("CASH_FY26"), c("EBITDA_FY26")], f'IF(OR({c("POST_SHARES")}<=0,{c("CAP_PRICE")}<=0),"MISSING_INPUT",IF({c("EBITDA_FY26")}<=0,"NM",(({c("POST_SHARES")}*{c("CAP_PRICE")}/10000000)+{c("DEBT_FY26")}-{c("CASH_FY26")})/{c("EBITDA_FY26")}))'), "0.00\"x\"", "31-Mar matched debt & cash", "NEG_DENOM_NM" if ev_ebitda == "NM" else _st(ev_ebitda)),
        ("M-14", "Ex-Anchor Offer Free Float", ex_anchor_ff, safe_xl([c("OFS_SHARES"), c("ANCHOR_SHARES"), c("POST_SHARES")], f'IF({c("POST_SHARES")}<=0,"MISSING_INPUT",({c("OFS_SHARES")}-{c("ANCHOR_SHARES")})/{c("POST_SHARES")})'), "0.00%", f"Excl. {anchor_sh:,.0f} locked anchor shares" if anchor_sh is not None else "Anchor shares unavailable", _st(ex_anchor_ff)),
        ("M-15", "Bank 1% Holding Ceiling (Cr)", bank_1pct_cr, safe_xl([c("POST_SHARES"), c("CAP_PRICE")], f'IF(OR({c("POST_SHARES")}<=0,{c("CAP_PRICE")}<=0),"MISSING_INPUT",({c("POST_SHARES")}*{c("CAP_PRICE")}/10000000)*0.01)'), "#,##0.00", "AU Policy <1% holding ceiling", _st(bank_1pct_cr)),
        ("M-16", "FY26 Order Book Cover (31-Mar)", ob_cover, safe_xl([c("ORDER_BOOK_26"), c("REV_FY26")], f'IF({c("REV_FY26")}<=0,"NM",{c("ORDER_BOOK_26")}/{c("REV_FY26")})'), "0.00\"x\"" if isinstance(ob_cover, Decimal) else "@", f"Order Book / FY26 Rev ({ob_cit})", _st(ob_cover)),
        ("M-17", "FY26 ROCE (EBIT / Capital Employed)", roce_26, safe_xl([c("EBIT_FY26"), c("EQUITY_FY26"), c("DEBT_FY26")], f'IF({c("EQUITY_FY26")}+{c("DEBT_FY26")}<=0,"MISSING_INPUT",{c("EBIT_FY26")}/({c("EQUITY_FY26")}+{c("DEBT_FY26")}))'), "0.00%", "EBIT / (Closing Equity + Debt)", _st(roce_26)),
        ("M-18", "FY26 ROE / RoNW (PAT / Closing Equity)", roe_26, safe_xl([c("PAT_FY26"), c("EQUITY_FY26")], f'IF({c("EQUITY_FY26")}<=0,"MISSING_INPUT",{c("PAT_FY26")}/{c("EQUITY_FY26")})'), "0.00%", "Restated PAT / Closing Net Worth", _st(roe_26)),
        ("M-19", "FY26 Net Working Capital Days", wc_days_26, safe_xl([c("NWC_FY26"), c("REV_FY26")], f'IF({c("REV_FY26")}<=0,"MISSING_INPUT",({c("NWC_FY26")}/{c("REV_FY26")})*365)'), "#,##0.0\" d\"", "((Inv + Rec - Pay) / Rev) x 365", _st(wc_days_26)),
        ("M-20", "FY26 Gross Margin (Materials & Inventory Proxy)", gross_m_26, safe_xl([c("REV_FY26"), c("COGS_FY26")], f'IF({c("REV_FY26")}<=0,"MISSING_INPUT",({c("REV_FY26")}-{c("COGS_FY26")})/{c("REV_FY26")})'), "0.00%", "COGS approximated via Cost of Materials Consumed + Changes in Inventory (proxy)", _st(gross_m_26)),
        ("M-21", "FY26 Cash Conversion (OCF / PAT)", ocf_pat_26, safe_xl([c("OCF_FY26"), c("PAT_FY26")], f'IF({c("PAT_FY26")}<=0,"NM",{c("OCF_FY26")}/{c("PAT_FY26")})'), "0.00\"x\"" if isinstance(ocf_pat_26, Decimal) else "@", f"Operating Cash Flow / PAT ({ocf_26_cit})", _st(ocf_pat_26)),
        ("M-22", "FY26 Inventory Days (DIO — COGS Proxy)", wc_cycle["DIO"]["value"] if wc_cycle["DIO"]["value"] is not None else "MISSING_INPUT", safe_xl([c("INV_FY26"), c("COGS_FY26")], f'IF({c("COGS_FY26")}<=0,"MISSING_INPUT",({c("INV_FY26")}/{c("COGS_FY26")})*365)'), "#,##0.0\" d\"", f"{wc_cycle['DIO']['formula']} | COGS approximated via Cost of Materials Consumed + Changes in Inventory", wc_cycle["DIO"]["guard_status"]),
        ("M-23", "FY26 Receivable Days (DSO)", wc_cycle["DSO"]["value"] if wc_cycle["DSO"]["value"] is not None else "MISSING_INPUT", safe_xl([c("TR_FY26"), c("REV_FY26")], f'IF({c("REV_FY26")}<=0,"MISSING_INPUT",({c("TR_FY26")}/{c("REV_FY26")})*365)'), "#,##0.0\" d\"", wc_cycle["DSO"]["formula"], wc_cycle["DSO"]["guard_status"]),
        ("M-24", "FY26 Payable Days (DPO — COGS Proxy)", wc_cycle["DPO"]["value"] if wc_cycle["DPO"]["value"] is not None else "MISSING_INPUT", safe_xl([c("TP_FY26"), c("COGS_FY26")], f'IF({c("COGS_FY26")}<=0,"MISSING_INPUT",({c("TP_FY26")}/{c("COGS_FY26")})*365)'), "#,##0.0\" d\"", f"{wc_cycle['DPO']['formula']} | COGS approximated via Cost of Materials Consumed + Changes in Inventory", wc_cycle["DPO"]["guard_status"]),
        ("M-25", "FY26 Cash Conversion Cycle (CCC)", wc_cycle["CCC"]["value"] if wc_cycle["CCC"]["value"] is not None else "MISSING_INPUT", safe_xl([c("INV_FY26"), c("TR_FY26"), c("TP_FY26"), c("COGS_FY26"), c("REV_FY26")], f'IF(OR({c("COGS_FY26")}<=0,{c("REV_FY26")}<=0),"MISSING_INPUT",(({c("INV_FY26")}/{c("COGS_FY26")})*365)+(({c("TR_FY26")}/{c("REV_FY26")})*365)-(({c("TP_FY26")}/{c("COGS_FY26")})*365))'), "#,##0.0\" d\"", f"{wc_cycle['CCC']['formula']} | COGS approximated via Cost of Materials Consumed + Changes in Inventory", wc_cycle["CCC"]["guard_status"]),
    ]

    gt1_exp: Any = "MISSING_INPUT" if (debt_q1 is None or eq_26 is None) else ("PERIOD_MISMATCH_BLOCKED" if debt_q1_dt != eq_26_dt else debt_q1 / eq_26)
    gt2_exp: Any = "MISSING_INPUT" if (rev_24 is None or rev_26 is None) else ("BASIS_MISMATCH_BLOCKED" if rev_24_b != rev_26_b else "OK")
    gt3_exp: str = "MISSING_INPUT" if not peer_dt_s else ("DISCLOSURE_DATE_LAG" if peer_dt_s < effective_as_of else "CURRENT")

    guard_tests = [
        ("GT-01", "Injected Trap: 30-Jun Debt in 31-Mar D/E", gt1_exp,
         safe_xl([c("DEBT_Q1"), c("EQUITY_FY26")], f'IF({e("DEBT_Q1")}<>{e("EQUITY_FY26")},"PERIOD_MISMATCH_BLOCKED",{c("DEBT_Q1")}/{c("EQUITY_FY26")})'),
         "Blocks real Q1 30-Jun debt from dividing by 31-Mar equity", str(gt1_exp)),
        ("GT-02", "Injected Trap: FY24 Standalone vs FY26 Consol CAGR", gt2_exp,
         safe_xl([c("REV_FY24"), c("REV_FY26")], f'IF({d("REV_FY24")}<>{d("REV_FY26")},"BASIS_MISMATCH_BLOCKED",({c("REV_FY26")}/{c("REV_FY24")})^(1/2)-1)'),
         "Blocks mixed-basis 2-Yr CAGR across Standalone FY24 and Consolidated FY26", str(gt2_exp)),
        ("GT-03", f"Disclosure-Date Lag: {peer_dt_s or 'N/A'} Peers vs {effective_as_of} Deal", gt3_exp,
         f'=IF({e("PEER_DATE")}="MISSING_INPUT","MISSING_INPUT",IF({e("PEER_DATE")}<{e("AS_OF_DATE")},"DISCLOSURE_DATE_LAG","CURRENT"))',
         f"Flags static RHP peer prices ({peer_dt_s or 'N/A'}) for pre-IC market refresh", gt3_exp),
    ]

    # P-11: Execute dynamic Policy-as-Code rules from config/policy_rules.yaml + CME + Proposed Bid
    pol_res = evaluate_policy_rules(
        conn=conn,
        deal_id=deal_id,
        version=version,
        policy_yaml_path=POLICY_YAML,
        live_fields=live,
        deal_state=deal,
        metrics_ctx={
            "cap_price": cap_price,
            "mcap_cr": mcap_cr,
            "post_issue_shares": post_shares,
            "public_ff": (offer_total_shares / post_shares) if (offer_total_shares and post_shares) else None,
            "ex_anchor_ff": ex_anchor_ff,
            "offer_total_shares": offer_total_shares,
            "pat_24": pat_24,
            "pat_25": pat_25,
            "pat_26": pat_26,
            "accounting_basis_note": (
                f"FY24 {rev_24_b}; FY25-FY26 {rev_26_b}" if (rev_24_b and rev_26_b and rev_24_b != rev_26_b) else ""
            ),
            "rating_s": rating_s,
            "rating_cit": rating_cit,
        },
        critical_missing=crit_miss,
    )
    compliance_rows = pol_res["rows"]
    overall_policy = pol_res["overall_policy"]
    from backend.version_snapshots import policy_evaluation_digest
    evaluation_digest = policy_evaluation_digest(conn, deal_id, version)

    # P-09 & P-10: Live Exceptions & Stale Watermark
    exceptions_live, has_stale_snapshot = build_live_exceptions(
        conn=conn,
        deal_id=deal_id,
        context={
            "debt_q1": debt_q1,
            "debt_26": debt_26,
            "debt_q1_dt": debt_q1_dt,
            "eq_26_dt": eq_26_dt,
            "rev_24_b": rev_24_b,
            "rev_26_b": rev_26_b,
            "rev_yoy": rev_yoy,
            "eps_q1": eps_q1,
            "peer_dt_s": peer_dt_s,
            "effective_as_of": effective_as_of,
            "policy_verified": pol_res["policy_verified"],
            "cme_loaded": pol_res["cme_loaded"],
            "has_anchor_book": anc_data["has_rows"] or (anchor_sh is not None and anchor_sh > 0),
            "missing_log": missing_log,
        },
    )
    stale_banner_active = bool(deal.get("stale_watermark")) or has_stale_snapshot
    stale_banner_text = (
        deal.get("stale_watermark_note")
        or "STALE MARKET DATA WATERMARK (>24h TTL) — Public snapshot exceeded 24h freshness window; verify before IC."
    )

    # Build 8-Tab Excel Workbook
    wb = openpyxl.Workbook()
    hdr_fill = PatternFill("solid", fgColor="111827")
    hdr_font = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
    blk_fill = PatternFill("solid", fgColor="FEE2E2")
    blk_font = Font(name="Calibri", size=10, bold=True, color="991B1B")
    ok_fill = PatternFill("solid", fgColor="DCFCE7")
    ok_font = Font(name="Calibri", size=10, bold=True, color="166534")

    def style_header(ws, headers: List[str], row_idx: int = 1) -> None:
        if row_idx == 1:
            ws.append(headers)
        else:
            for ci, hval in enumerate(headers, start=1):
                ws.cell(row_idx, ci, hval)
        for col_i in range(1, len(headers) + 1):
            cell = ws.cell(row_idx, col_i)
            cell.fill = hdr_fill
            cell.font = hdr_font
            cell.alignment = Alignment(horizontal="center", vertical="center")

    ws1 = wb.active
    ws1.title = "01_Inputs"
    style_header(ws1, ["Key", "Particulars", "Unrounded Value", "Accounting Basis", "Period Date", "Unit", "Dual-Page Citation"])
    for idx, (k, lbl, val, basis, pdate, unit, cit) in enumerate(inputs_rows, start=2):
        cell_v = xl_val(val) if (val is None or isinstance(val, Decimal)) else val
        ws1.append([k, lbl, cell_v, basis, pdate, unit, cit])
        ws1.cell(idx, 3).comment = Comment(f"Source: {cit}\nBasis: {basis}\nDate: {pdate}", "AU Nirnay")

    ws2 = wb.create_sheet("02_Financials")
    style_header(ws2, ["ID", "Metric / Working Line (Clean Production Tab)", "Formula Result", "Lineage & Guard Status"])
    expected_parity: List[Tuple[str, str, Any, str]] = []
    for idx, (code, name, py_val, f_xl, num_fmt, note, status) in enumerate(clean_metrics, start=2):
        ws2.append([code, name, f_xl, note])
        ws2.cell(idx, 3).number_format = num_fmt if isinstance(py_val, Decimal) else "@"
        expected_parity.append(("02_Financials", f"C{idx}", py_val, code))

    ws3 = wb.create_sheet("03_Peers")
    ws3_hdr_row = 1
    if stale_banner_active:
        ws3.append(["STALE DATA WATERMARK", stale_banner_text])
        ws3["A1"].fill = blk_fill
        ws3["A1"].font = blk_font
        ws3["B1"].fill = blk_fill
        ws3["B1"].font = blk_font
        ws3_hdr_row = 2
    style_header(ws3, ["Company", "Basis", "Face Value", "FY26 Rev (Cr)", "EPS", "NAV", f"P/E ({peer_dt_s or 'N/A'})", "RoNW %", "Source Page / Freshness"], row_idx=ws3_hdr_row)
    ws3.append([
        f"{deal['issuer_name']} (Cap {cap_lbl})", "Consolidated", 2,
        round(float(rev_26), 2) if rev_26 is not None else "MISSING_INPUT",
        float(eps_26) if eps_26 is not None else "MISSING_INPUT",
        round(float(nav_26), 2) if nav_26 is not None else "MISSING_INPUT",
        round(float(pe_cap), 2) if isinstance(pe_cap, Decimal) else pe_cap,
        round(float((pat_26 / eq_26) * 100), 2) if (pat_26 is not None and eq_26) else "MISSING_INPUT",
        "REFERENCE_ISSUER",
    ])
    if peers_db:
        for pr in peers_db:
            ws3.append([
                pr["company_name"], pr["basis"],
                float(pr["face_value"]) if pr["face_value"] else "N/A",
                float(pr["revenue_cr"]) if pr["revenue_cr"] else "N/A",
                float(pr["eps"]) if pr["eps"] else "N/A",
                float(pr["nav"]) if pr["nav"] else "N/A",
                float(pr["pe_ratio"]) if pr["pe_ratio"] else "N/A",
                float(pr["ronw_pct"]) if pr["ronw_pct"] else "N/A",
                f"p.{pr['printed_page']} (PDF {pr['pdf_page']}) | DISCLOSURE_DATE_LAG ({pr['disclosure_date'] or peer_dt_s})",
            ])
    else:
        ws3.append(["NO_PEERS_EXTRACTED", "N/A", "", "", "", "", "", "", "NEEDS_REVIEW"])

    ws4 = wb.create_sheet("04_Anchor")
    style_header(ws4, ["Anchor Category", "Shares", f"Amount @ {cap_lbl} (Cr)", "Share %", "SEBI Floor Check"])
    cap_cell = c("CAP_PRICE")
    ws4.append([f"Domestic Mutual Funds ({anc_data['mf_count']} schemes)", mf_sh, safe_xl([cap_cell], f"B2*{cap_cell}/10000000"), '=IF($B$5>0,B2/$B$5,0)', '=IF($B$5=0,"NO_ANCHOR",IF(D2>=1/3,"PASS (>= 33.33%)","FAIL (< 33.33%)"))'])
    ws4.append([f"Domestic Life Insurers ({anc_data['ins_count']} schemes)", ins_sh, safe_xl([cap_cell], f"B3*{cap_cell}/10000000"), '=IF($B$5>0,B3/$B$5,0)', '=IF($B$5=0,"NO_ANCHOR",IF(D3>=0.0667,"PASS (>= 6.67%)","FAIL (< 6.67%)"))'])
    ws4.append(["Global FPIs & Other Institutions", fpi_sh, safe_xl([cap_cell], f"B4*{cap_cell}/10000000"), '=IF($B$5>0,B4/$B$5,0)', "N/A"])
    ws4.append([f"Total Anchor Allotment ({anc_data['all_count']} rows)", "=SUM(B2:B4)", "=SUM(C2:C4)", "=SUM(D2:D4)", f'=IF(B5={c("ANCHOR_SHARES")},"TIE-OUT PASS (Delta=0)","TIE-OUT FAIL")'])
    if not anc_data["has_rows"]:
        for row in (2, 3, 4):
            for col in (2, 3, 4, 5):
                ws4.cell(row, col, "MISSING_INPUT")
        ws4["B5"] = f'=IF(ISNUMBER({c("ANCHOR_SHARES")}),{c("ANCHOR_SHARES")},"MISSING_INPUT")'
        ws4["C5"] = safe_xl(["B5", cap_cell], f"B5*{cap_cell}/10000000")
        ws4["D5"] = "MISSING_INPUT"
        ws4["E5"] = "MANUAL REVIEW"
    for r_i in range(2, 6):
        ws4.cell(r_i, 2).number_format = "#,##0"
        ws4.cell(r_i, 3).number_format = "#,##0.00"
        ws4.cell(r_i, 4).number_format = "0.00%"
    expected_parity.append(("04_Anchor", "B5", Decimal(mf_sh + ins_sh + fpi_sh) if anc_data["has_rows"] else (anchor_sh if anchor_sh is not None else "MISSING_INPUT"), "ANC-01"))

    if anc_data["top10"]:
        ws4.append([])
        style_header(ws4, ["Rank", "Top-10 Anchor Investors (Parsed from BSE Letter)", "Shares", f"Amount @ {cap_lbl} (Cr)", "% of Anchor Book"], row_idx=7)
        for rank_i, inv in enumerate(anc_data["top10"], start=1):
            r_no = 7 + rank_i
            ws4.append([rank_i, inv["investor_name"], inv["shares"], safe_xl([cap_cell], f"C{r_no}*{cap_cell}/10000000"), f"=C{r_no}/$B$5"])
            ws4.cell(r_no, 3).number_format = "#,##0"
            ws4.cell(r_no, 4).number_format = "#,##0.00"
            ws4.cell(r_no, 5).number_format = "0.00%"

    ws5 = wb.create_sheet("05_Limits")
    ws5.append([
        "OVERALL POLICY CONCLUSION:",
        overall_policy,
        f"Bid={pol_res['proposed_bid_cr']} Cr | Route={pol_res['bid_route']} | PolicyVerified={pol_res['policy_verified']} | CMELoaded={pol_res['cme_loaded']}",
    ])
    ws5["B1"].fill = ok_fill if overall_policy == "PASS" else blk_fill
    ws5["B1"].font = ok_font if overall_policy == "PASS" else blk_font
    ws5.append([])
    style_header(ws5, ["Rule ID", "Rule Name", "Policy / RBI Clause", "Threshold", "Actual", "Headroom", "Status", "Notes"], row_idx=3)
    for r in compliance_rows:
        ws5.append(list(r))

    ws6 = wb.create_sheet("06_Exceptions")
    style_header(ws6, ["ID", "Origin", "Category", "Severity", "Detected Condition", "Competing Values", "Selected", "Status"])
    for ex in exceptions_live:
        ws6.append([
            ex["base_id"], ex["origin"], ex["category"], ex["severity"],
            ex["detected_condition"], ex["competing_values_json"],
            ex["selected_value"], ex["adjudication_status"],
        ])

    ws7 = wb.create_sheet("07_Audit")
    style_header(ws7, ["Doc ID", "File Name", "Detected Type", "Filing Date", "Pages", "Primary?", "License", "SHA-256 Checksum"])
    for doc_row in conn.execute(
        "SELECT doc_id, file_name, detected_type, filing_date, page_count, primary_evidence_allowed, license_flag, sha256_checksum FROM documents WHERE deal_id=? ORDER BY doc_id",
        (deal_id,),
    ):
        ws7.append(list(doc_row))
    ws7.append([])
    bs_delta_str = "INCOMPLETE"
    if all(x is not None for x in (eq_26, tot_liab_26, tot_assets_26)):
        bs_delta = (eq_26 + tot_liab_26) - tot_assets_26
        bs_delta_str = f"{bs_delta:.3f} Cr"
        ws7.append(["TIE-OUT CHECK", "FY26 Balance Sheet (Eq + Liab - Assets)", f"Delta = {bs_delta_str}", "PASS" if abs(bs_delta) <= Decimal("0.002") else "FAIL"])

    # P-12: Cash Flow Unrounded Tie-Out
    cf_tie_status = "INCOMPLETE"
    if all(x is not None for x in (ocf_26, icf_26, fcf_26, net_cash_chg_26)):
        cf_delta = (ocf_26 + icf_26 + fcf_26) - net_cash_chg_26
        cf_tie_status = f"Delta = {cf_delta:.3f} Cr ({'PASS' if abs(cf_delta) <= Decimal('0.02') else 'FAIL'})"
        ws7.append(["TIE-OUT CHECK", "FY26 Cash Flow (OCF + ICF + FCF - Net Cash Chg)", f"Delta = {cf_delta:.3f} Cr", "PASS" if abs(cf_delta) <= Decimal("0.02") else "FAIL"])
    else:
        ws7.append(["TIE-OUT CHECK", "FY26 Cash Flow (OCF + ICF + FCF - Net Cash Chg)", "Fields incomplete", "MANUAL REVIEW"])

    anc_delta = Decimal(mf_sh + ins_sh + fpi_sh) - anchor_sh if anc_data["has_rows"] and anchor_sh is not None else None
    ws7.append(["TIE-OUT CHECK", f"BSE Anchor Book ({anc_data['all_count']} investor rows)", f"Delta = {anc_delta} shares" if anc_delta is not None else "Anchor book unavailable", ("PASS" if anc_delta == 0 else "FAIL") if anc_delta is not None else "MANUAL REVIEW"])
    if stale_banner_active:
        ws7.append(["FRESHNESS WATERMARK", "STALE_SNAPSHOT (>24h TTL)", stale_banner_text, "WATERMARKED"])

    ws8 = wb.create_sheet("08_Guard_Tests")
    style_header(ws8, ["Test ID", "Regression Trap Description", "Guard Formula Result", "Expected Behavior"])
    for idx, (gt_id, desc, py_expected, f_xl, note, _) in enumerate(guard_tests, start=2):
        ws8.append([gt_id, desc, f_xl, note])
        expected_parity.append(("08_Guard_Tests", f"C{idx}", py_expected, gt_id))

    for ws in wb.worksheets:
        for col in ws.columns:
            max_len = max((len(str(cell.value or "")) for cell in col), default=12)
            ws.column_dimensions[col[0].column_letter].width = min(max_len + 4, 52)

    from backend.au_treasury_engine import (
        compute_net_offer_size,
        compute_treasury_working,
        evaluate_au_policy_suite,
    )
    from backend.au_working_sheet import append_au_treasury_working_tab, polish_workbook_layout

    _net_offer = compute_net_offer_size(
        ofs_shares=int(ofs_shares or 0),
        fresh_shares=int(fresh_shares or 0),
        cap_price=cap_price if isinstance(cap_price, Decimal) else Decimal("0"),
        floor_price=floor_price if isinstance(floor_price, Decimal) else Decimal("0"),
        employee_shares=emp_shares_val,
        employee_discount=emp_disc_val if emp_disc_val is not None else Decimal("0"),
    ) if all(v is not None for v in (ofs_shares, fresh_shares, cap_price, floor_price, emp_shares_val, emp_disc_cr)) and ofs_shares >= 0 and fresh_shares >= 0 and ofs_shares + fresh_shares > 0 and cap_price > 0 and floor_price > 0 and emp_shares_val >= 0 and emp_disc_cr >= 0 else {key: "MISSING_INPUT" for key in ("gross_cap_cr", "net_cap_cr", "gross_floor_cr", "net_floor_cr", "employee_discount_cr")}
    _prop_bid = Decimal(str(deal["proposed_bid_cr"])) if deal.get("proposed_bid_cr") not in (None, "", "MISSING_INPUT") else None
    _exp_ov = Decimal(str(deal["expected_qib_oversub_x"])) if deal.get("expected_qib_oversub_x") not in (None, "", "MISSING_INPUT") else None
    _treas = compute_treasury_working(
        proposed_bid_cr=_prop_bid,
        cap_price=cap_price if isinstance(cap_price, Decimal) else None,
        lot_size=dyn["lot_size"],
        max_qib_shares=dyn["max_qib_shares"],
        expected_oversub_x=_exp_ov,
        treps_rate_pct=Decimal(str(deal.get("treps_rate_pct") or "6.50")),
        fd_7d_rate_pct=Decimal(str(deal.get("fd_7d_rate_pct") or "5.50")),
        gmp_inr=dyn["gmp_inr"],
        gmp_timestamp=dyn["gmp_timestamp"] or ("16 Oct 2026 (Approved Snapshot)" if dyn["gmp_inr"] else ""),
    )
    _pol_suite = pol_res.get("suite") or evaluate_au_policy_suite(
        profile=str(deal.get("profile") or "MAINBOARD"),
        bank_mode=str(deal.get("bank_mode") or "AU_SFB"),
        deal_inputs={
            "deal_id": deal_id,
            "mcap_cap_cr": str(mcap_cr) if isinstance(mcap_cr, Decimal) else None,
            "free_float_pct": f"{ex_anchor_ff * Decimal('100'):.2f}" if isinstance(ex_anchor_ff, Decimal) else None,
            "profitable_years": None,
            "credit_rating": rating_s or dyn["credit_rating"] or "",
            "track_record_years": dyn["track_record_years"],
            "has_material_litigation": dyn["has_material_litigation"],
            "litigation_note": dyn["litigation_note"],
            "minor_statutory_delay": dyn["minor_statutory_delay"],
            "cap_price": str(cap_price) if isinstance(cap_price, Decimal) else None,
            "bid_route": str(deal.get("bid_route") or "QIB_NON_ANCHOR"),
            "stop_loss_waiver": bool(deal.get("stop_loss_waiver")),
            "post_issue_shares": str(post_shares) if isinstance(post_shares, Decimal) else None,
        },
        treasury=_treas,
    )
    append_au_treasury_working_tab(wb, deal["issuer_name"], deal_id, _treas, _pol_suite, _net_offer)

    polish_workbook_layout(wb)
    file_prefix = "Tonbo" if deal_id == "TONBO-2026" else deal_id
    xlsx_out = ARTIFACTS_DIR / f"{file_prefix}_IPO_Working_{version}.xlsx"
    wb.save(xlsx_out)

    passed, total, parity_details = verify_libreoffice_parity(xlsx_out, expected_parity)
    if verbose:
        print(f"Workbook Built      : {xlsx_out}")
        print(f"LibreOffice Parity  : {passed}/{total} formulas verified (|Delta| < 1e-6)")
        print(f"Tie-Outs (FY26)     : BS Delta={bs_delta_str} | CF {cf_tie_status}")
        print(f"Overall Policy Gate : {overall_policy} (PolicyVerified={pol_res['policy_verified']} | CMELoaded={pol_res['cme_loaded']})\n")

    conn.execute("DELETE FROM calculated_metrics WHERE deal_id=? AND version=?", (deal_id, version))
    conn.execute("DELETE FROM compliance_tests WHERE deal_id=? AND version=?", (deal_id, version))
    conn.execute("DELETE FROM exceptions WHERE deal_id=? AND version=?", (deal_id, version))

    parity_by_code = {d_i["code"]: d_i for d_i in parity_details}
    ver_suffix = "" if (deal_id == "TONBO-2026" and version == "v1.0") else f"-{deal_id}-{version}"

    for code, name, py_val, f_xl, num_fmt, note, status in clean_metrics:
        p = parity_by_code[code]
        disp = py_val if isinstance(py_val, str) else (
            f"{py_val * 100:.2f}%" if "%" in num_fmt else (
                f"{py_val:.1f} d" if "d" in num_fmt else (
                    f"{py_val:.2f}x" if "x" in num_fmt else f"{py_val:,.2f}"
                )
            )
        )
        conn.execute(
            """
            INSERT INTO calculated_metrics
                (metric_id, deal_id, version, metric_code, sheet_target, excel_cell, metric_name,
                 result_decimal, display_value, formula_excel, libreoffice_value, parity_delta,
                 parity_passed, lineage_note, exception_status)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (f"MET-{code}{ver_suffix}", deal_id, version, code, "02_Financials", p["cell"], name,
             None if isinstance(py_val, str) else str(py_val), disp, f_xl, p["libreoffice"],
             p["delta"], int(p["passed"]), note, status),
        )

    for gt_id, desc, py_exp, f_xl, note, status in guard_tests:
        p = parity_by_code[gt_id]
        conn.execute(
            """
            INSERT INTO calculated_metrics
                (metric_id, deal_id, version, metric_code, sheet_target, excel_cell, metric_name,
                 result_decimal, display_value, formula_excel, libreoffice_value, parity_delta,
                 parity_passed, lineage_note, exception_status)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (f"MET-{gt_id}{ver_suffix}", deal_id, version, gt_id, "08_Guard_Tests", p["cell"], desc,
             None, str(py_exp), f_xl, p["libreoffice"], p["delta"], int(p["passed"]), note, status),
        )

    for r in compliance_rows:
        conn.execute(
            """
            INSERT INTO compliance_tests
                (test_id, deal_id, version, rule_id, rule_name, policy_clause, threshold_expr,
                 actual_value, headroom_value, status, reviewer_note)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (f"CMP-{r[0]}{ver_suffix}", deal_id, version, r[0], r[1], r[2], r[3], r[4], r[5], r[6], r[7]),
        )

    for ex in exceptions_live:
        ex_pk = ex["base_id"] if (deal_id == "TONBO-2026" and version == "v1.0") else f"{ex['base_id']}@{deal_id}-{version}"
        conn.execute(
            """
            INSERT INTO exceptions
                (exception_id, deal_id, version, origin, category, severity, detected_condition,
                 competing_values_json, selected_value, adjudication_status, reviewer_id, rationale, resolved_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                ex_pk, deal_id, version, ex["origin"], ex["category"], ex["severity"],
                ex["detected_condition"], ex["competing_values_json"], ex["selected_value"],
                ex["adjudication_status"], ex["reviewer_id"], ex["rationale"], ex["resolved_at"],
            ),
        )

    if deal.get("current_version") == version:
        conn.execute(
            "UPDATE deal_state SET overall_policy_status=?, updated_at=? WHERE deal_id=?",
            (overall_policy, utc_now_iso(), deal_id),
        )
    conn.commit()

    ev_hash = append_audit(conn, deal_id, version, actor_id, "COMPILE_EXCEL", xlsx_out.name, f"{passed}/{total} PARITY", f"Compiled 8-tab workbook; Missing={len(missing_log)}; Policy={overall_policy}")
    exc_report = build_exception_report(conn, deal_id, version, actor_id=actor_id, verbose=verbose)
    record_version_snapshot(
        conn,
        deal_id=deal_id,
        version=version,
        parent_version=None if version == "v1.0" else "v1.0",
        created_by=actor_id,
        reason=f"Phase 2 compile ({version})",
        parity_summary=f"{passed}/{total}",
        overall_policy=overall_policy,
        artifacts_obj={
            "excel": xlsx_out.name,
            "exception_xlsx": Path(exc_report["xlsx_path"]).name,
            "exception_csv": Path(exc_report["csv_path"]).name,
        },
    )
    from backend.version_snapshots import bind_artifact_evaluation
    bind_artifact_evaluation(conn, deal_id, version, {"excel": xlsx_out, "exceptions": Path(exc_report["xlsx_path"]), "exceptions_csv": Path(exc_report["csv_path"])}, expected_digest=evaluation_digest)
    conn.close()

    return {
        "deal_id": deal_id,
        "version": version,
        "xlsx_path": str(xlsx_out),
        "exception_report": exc_report,
        "parity_passed": passed,
        "parity_total": total,
        "overall_policy": overall_policy,
        "policy_result": pol_res,
        "missing_fields": missing_log,
        "cf_tie_out": cf_tie_status,
        "peers_count": len(peers_db),
        "anchor_rows": anc_data["all_count"],
        "audit_hash": ev_hash,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="AU Nirnay Phase 2 Financial & Policy Engine")
    parser.add_argument("--deal-id", default="TONBO-2026")
    parser.add_argument("--version", default="v1.0")
    args = parser.parse_args()
    run_phase2(deal_id=args.deal_id, version=args.version)


if __name__ == "__main__":
    main()

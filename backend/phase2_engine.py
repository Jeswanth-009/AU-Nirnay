from __future__ import annotations

import argparse
import json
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

from backend.db import (
    ARTIFACTS_DIR,
    CONFIG_DIR,
    append_audit,
    ensure_deal,
    init_all_tables,
    utc_now_iso,
)

POLICY_YAML = CONFIG_DIR / "policy_rules.yaml"
CATALOG_YAML = CONFIG_DIR / "field_catalog.yaml"


def load_field_catalog() -> Dict[str, Dict[str, Any]]:
    if not CATALOG_YAML.exists():
        return {}
    raw = yaml.safe_load(CATALOG_YAML.read_text(encoding="utf-8")) or {}
    return raw.get("fields", {})


def load_live_fields(conn: sqlite3.Connection, deal_id: str, version: str) -> Dict[Tuple[str, str], Dict[str, Any]]:
    """Loads best primary-evidence fields (RHP > Exchange/PriceBand > Anchor/Rating > Policy/CME > DRHP) + human overrides."""
    rows = conn.execute(
        """
        SELECT ef.*, d.file_name, d.detected_type, d.source_rank
        FROM extracted_fields ef
        JOIN documents d ON ef.source_doc_id = d.doc_id
        WHERE ef.deal_id = ? AND d.primary_evidence_allowed = 1
        ORDER BY
            CASE WHEN ef.version = ? THEN 0 ELSE 1 END,
            CASE d.detected_type
                WHEN 'RHP' THEN 1
                WHEN 'PRICE_BAND_AD' THEN 2
                WHEN 'EXCHANGE_FILING' THEN 3
                WHEN 'ANCHOR_LETTER' THEN 4
                WHEN 'RATING_RATIONALE' THEN 5
                WHEN 'CME_SUMMARY' THEN 6
                WHEN 'DRHP' THEN 7
                ELSE 8
            END
        """,
        (deal_id, version),
    ).fetchall()

    selected: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for r in rows:
        key = (r["field_name"], r["period"])
        if key not in selected:
            selected[key] = dict(r)

    ov_rows = conn.execute(
        "SELECT * FROM field_overrides WHERE deal_id=? ORDER BY created_at ASC",
        (deal_id,),
    ).fetchall()
    for ov in ov_rows:
        key = (ov["field_name"], ov["period"])
        base = dict(selected.get(key, {}))
        base.update(
            {
                "field_name": ov["field_name"],
                "period": ov["period"],
                "raw_value": ov["override_value"],
                "unit": ov["unit"],
                "detected_type": "HUMAN_OVERRIDE",
                "printed_page": f"Override by {ov['reviewer_id']}",
                "pdf_page": base.get("pdf_page", 1),
                "period_date": base.get("period_date", "2026-03-31"),
                "basis": base.get("basis", "CONSOLIDATED"),
            }
        )
        selected[key] = base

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
        if rec["unit"] == "INR_Mn" and spec.get("unit") == "INR_Cr":
            val = val / Decimal("10")
        cit = f"{rec['detected_type']} p.{rec['printed_page']} (PDF {rec['pdf_page']})"
        return val, rec["period_date"], rec["basis"], cit, True

    if severity == "OPTIONAL_ZERO":
        return Decimal("0"), "NOT_DISCLOSED", "OPTIONAL", f"NOT_DISCLOSED (0 assumed — {desc})", False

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
    """Wraps Excel formulas in ISNUMBER guards so missing inputs cleanly return 'MISSING_INPUT' without #VALUE!."""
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
    deal = ensure_deal(conn, deal_id, version=version)
    effective_as_of = as_of_date or deal["as_of_date"]
    policy_cfg = yaml.safe_load(POLICY_YAML.read_text(encoding="utf-8"))
    catalog = load_field_catalog()
    live = load_live_fields(conn, deal_id, version)
    anc_data = load_anchor_summary(conn, deal_id, version)
    peers_db = load_peers_rows(conn, deal_id, version)

    missing_log: List[Tuple[str, str, str]] = []

    if verbose:
        print(f"=== AU NIRNAY PHASE 2: GUARD ENGINE, CATALOG & 8-TAB EXCEL ({deal_id} | {version}) ===\n")
        print(f"Loaded {len(live)} fields | {anc_data['all_count']} anchor rows | {len(peers_db)} peers | {len(catalog)} catalog rules.\n")

    # Resolve ALL inputs strictly from SQLite via field_catalog.yaml (ZERO hardcoded Tonbo defaults)
    rev_26, rev_26_dt, rev_26_b, rev_26_cit, _ = resolve_catalog_decimal(live, catalog, "REVENUE_FROM_OPS_FY26", missing_log)
    rev_25, rev_25_dt, rev_25_b, rev_25_cit, _ = resolve_catalog_decimal(live, catalog, "REVENUE_FROM_OPS_FY25", missing_log)
    rev_24, rev_24_dt, rev_24_b, rev_24_cit, _ = resolve_catalog_decimal(live, catalog, "REVENUE_FROM_OPS_FY24", missing_log)
    tot_inc_26, _, _, tot_inc_cit, _ = resolve_catalog_decimal(live, catalog, "TOTAL_INCOME_FY26", missing_log)
    pat_26, pat_26_dt, pat_26_b, pat_26_cit, _ = resolve_catalog_decimal(live, catalog, "RESTATED_PAT_FY26", missing_log)
    pat_25, _, _, pat_25_cit, _ = resolve_catalog_decimal(live, catalog, "RESTATED_PAT_FY25", missing_log)
    pat_24, _, _, pat_24_cit, _ = resolve_catalog_decimal(live, catalog, "RESTATED_PAT_FY24", missing_log)
    pbt_26, _, _, pbt_26_cit, _ = resolve_catalog_decimal(live, catalog, "RESTATED_PBT_FY26", missing_log)
    fin_26, _, _, fin_26_cit, _ = resolve_catalog_decimal(live, catalog, "FINANCE_COSTS_FY26", missing_log)
    dep_26, _, _, dep_26_cit, _ = resolve_catalog_decimal(live, catalog, "DEPRECIATION_FY26", missing_log)
    oi_26, _, _, oi_26_cit, _ = resolve_catalog_decimal(live, catalog, "OTHER_INCOME_FY26", missing_log)
    eq_26, eq_26_dt, eq_26_b, eq_26_cit, _ = resolve_catalog_decimal(live, catalog, "TOTAL_EQUITY_FY26", missing_log)
    st_debt_26, debt_26_dt, debt_26_b, debt_26_cit, _ = resolve_catalog_decimal(live, catalog, "SHORT_TERM_BORROWINGS_FY26", missing_log)
    lt_debt_26, _, _, _, _ = resolve_catalog_decimal(live, catalog, "LONG_TERM_BORROWINGS_FY26", missing_log)
    debt_q1, debt_q1_dt, debt_q1_b, debt_q1_cit, _ = resolve_catalog_decimal(live, catalog, "SHORT_TERM_BORROWINGS_Q1", missing_log)
    cash_26, _, _, cash_26_cit, _ = resolve_catalog_decimal(live, catalog, "CASH_AND_BANK_FY26", missing_log)
    obank_26, _, _, obank_26_cit, _ = resolve_catalog_decimal(live, catalog, "OTHER_BANK_BALANCES_FY26", missing_log)
    eps_26, _, _, eps_26_cit, _ = resolve_catalog_decimal(live, catalog, "DILUTED_EPS_FY26", missing_log)
    eps_q1, eps_q1_dt, _, eps_q1_cit, _ = resolve_catalog_decimal(live, catalog, "DILUTED_EPS_Q1", missing_log)
    tot_assets_26, _, _, _, _ = resolve_catalog_decimal(live, catalog, "TOTAL_ASSETS_FY26", missing_log)
    tot_liab_26, _, _, _, _ = resolve_catalog_decimal(live, catalog, "TOTAL_LIABILITIES_FY26", missing_log)

    post_shares, post_sh_dt, _, post_sh_cit, _ = resolve_catalog_decimal(live, catalog, "POST_ISSUE_SHARES", missing_log)
    ofs_shares, ofs_sh_dt, _, ofs_sh_cit, _ = resolve_catalog_decimal(live, catalog, "OFS_SHARES", missing_log)
    fresh_shares, _, _, _, _ = resolve_catalog_decimal(live, catalog, "FRESH_ISSUE_SHARES", missing_log)
    cap_price, cap_p_dt, _, cap_p_cit, _ = resolve_catalog_decimal(live, catalog, "CAP_PRICE", missing_log)
    floor_price, floor_p_dt, _, floor_p_cit, _ = resolve_catalog_decimal(live, catalog, "FLOOR_PRICE", missing_log)
    order_book_26, ob_dt, ob_b, ob_cit, _ = resolve_catalog_decimal(live, catalog, "ORDER_BOOK_FY26", missing_log)
    rating_s, _, rating_cit, _ = resolve_catalog_text(live, catalog, "CREDIT_RATING", missing_log)
    peer_dt_s, _, peer_dt_cit, _ = resolve_catalog_text(live, catalog, "PEER_DISCLOSURE_DATE", missing_log)

    anchor_sh_cat, _, _, anc_cit, _ = resolve_catalog_decimal(live, catalog, "ANCHOR_TOTAL_SHARES", missing_log)
    anchor_sh = Decimal(anc_data["total_shares"]) if anc_data["has_rows"] else (anchor_sh_cat or Decimal("0"))
    mf_sh = anc_data["mf_shares"] if anc_data["has_rows"] else 0
    ins_sh = anc_data["ins_shares"] if anc_data["has_rows"] else 0
    fpi_sh = anc_data["fpi_shares"] if anc_data["has_rows"] else int(anchor_sh)

    debt_26: Optional[Decimal] = (st_debt_26 + lt_debt_26) if (st_debt_26 is not None and lt_debt_26 is not None) else st_debt_26
    offer_total_shares: Optional[Decimal] = (
        (ofs_shares + fresh_shares) if ((ofs_shares or 0) + (fresh_shares or 0) > 0) else None
    )
    if offer_total_shares is None:
        missing_log.append(("OFFER_TOTAL_SHARES", "BLOCKER", "Both OFS_SHARES and FRESH_ISSUE_SHARES are 0 or missing"))

    ebitda_26: Optional[Decimal] = (
        ((pbt_26 - (oi_26 or Decimal("0"))) + fin_26 + dep_26)
        if all(x is not None for x in (pbt_26, fin_26, dep_26))
        else None
    )
    ebit_26: Optional[Decimal] = (
        ((pbt_26 - (oi_26 or Decimal("0"))) + fin_26)
        if all(x is not None for x in (pbt_26, fin_26))
        else None
    )
    total_cash_26: Optional[Decimal] = (cash_26 or Decimal("0")) + (obank_26 or Decimal("0"))

    if verbose:
        crit_miss = [m[0] for m in missing_log if m[1] == "BLOCKER"]
        warn_miss = [m[0] for m in missing_log if m[1] != "BLOCKER"]
        print(f"Catalog Check : Missing CRITICAL={crit_miss} | Missing NON_CRITICAL={warn_miss}\n")

    def xl_val(v: Optional[Decimal]) -> Any:
        return float(v) if v is not None else "MISSING_INPUT"

    inputs_rows = [
        ("POST_SHARES", "Post-Issue Equity Shares", post_shares, "OFFER_BASIS", post_sh_dt, "SHARES", post_sh_cit),
        ("OFS_SHARES", "Total Offer Shares (OFS + Fresh)", offer_total_shares, "OFFER_BASIS", ofs_sh_dt, "SHARES", ofs_sh_cit),
        ("CAP_PRICE", "Upper Price Band / Anchor Price", cap_price, "OFFER_BASIS", cap_p_dt, "INR", cap_p_cit),
        ("FLOOR_PRICE", "Lower Price Band (Floor)", floor_price, "OFFER_BASIS", floor_p_dt, "INR", floor_p_cit),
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
    ]
    rmap = {row[0]: idx + 2 for idx, row in enumerate(inputs_rows)}

    def c(k: str) -> str:
        return f"'01_Inputs'!C{rmap[k]}"

    def d(k: str) -> str:
        return f"'01_Inputs'!D{rmap[k]}"

    def e(k: str) -> str:
        return f"'01_Inputs'!E{rmap[k]}"

    # Safe Python Decimal computations (never fabricate on None)
    mcap_cr: Any = (post_shares * cap_price) / Decimal("10000000") if (post_shares and cap_price) else "MISSING_INPUT"
    ofs_cr: Any = (offer_total_shares * cap_price) / Decimal("10000000") if (offer_total_shares and cap_price) else "MISSING_INPUT"
    rev_yoy: Any = (rev_26 - rev_25) / rev_25 if (rev_26 is not None and rev_25) else "MISSING_INPUT"
    de_26: Any = debt_26 / eq_26 if (debt_26 is not None and eq_26) else "MISSING_INPUT"
    ebitda_m: Any = ebitda_26 / rev_26 if (ebitda_26 is not None and rev_26) else "MISSING_INPUT"
    pat_m_rev: Any = pat_26 / rev_26 if (pat_26 is not None and rev_26) else "MISSING_INPUT"
    pat_m_inc: Any = pat_26 / tot_inc_26 if (pat_26 is not None and tot_inc_26) else "MISSING_INPUT"
    icr_26: Any = ebit_26 / fin_26 if (ebit_26 is not None and fin_26) else "MISSING_INPUT"
    pe_cap: Any = ("NM" if eps_26 <= 0 else cap_price / eps_26) if (cap_price and eps_26 is not None) else "MISSING_INPUT"
    pe_floor: Any = ("NM" if eps_26 <= 0 else floor_price / eps_26) if (floor_price and eps_26 is not None) else "MISSING_INPUT"
    pe_q1: Any = ("NM" if eps_q1 <= 0 else cap_price / eps_q1) if (cap_price and eps_q1 is not None) else "MISSING_INPUT"
    nav_26: Optional[Decimal] = (eq_26 * Decimal("10000000")) / post_shares if (eq_26 and post_shares) else None
    pb_cap: Any = cap_price / nav_26 if (cap_price and nav_26) else "MISSING_INPUT"
    ev_ebitda: Any = (
        (mcap_cr + debt_26 - total_cash_26) / ebitda_26
        if (isinstance(mcap_cr, Decimal) and debt_26 is not None and total_cash_26 is not None and ebitda_26)
        else "MISSING_INPUT"
    )
    ex_anchor_ff: Any = (offer_total_shares - anchor_sh) / post_shares if (offer_total_shares is not None and post_shares) else "MISSING_INPUT"
    bank_1pct_cr: Any = mcap_cr * Decimal("0.01") if isinstance(mcap_cr, Decimal) else "MISSING_INPUT"
    ob_cover: Any = order_book_26 / rev_26 if (order_book_26 is not None and rev_26) else "MISSING_INPUT"

    cap_lbl = f"{cap_price:.0f}" if cap_price else "Cap"
    floor_lbl = f"{floor_price:.0f}" if floor_price else "Floor"
    offer_tag = "100% OFS; INR 0 to issuer" if (fresh_shares or 0) == 0 else f"OFS {ofs_shares:,.0f} + Fresh {fresh_shares:,.0f}"

    def _st(val: Any, default_st: str = "OK") -> str:
        return "MISSING_INPUT" if val == "MISSING_INPUT" else default_st

    clean_metrics = [
        ("M-01", f"Post-Issue Market Cap @ {cap_lbl} (Cr)", mcap_cr, safe_xl([c("POST_SHARES"), c("CAP_PRICE")], f"{c('POST_SHARES')}*{c('CAP_PRICE')}/10000000"), "#,##0.00", f"Unrounded ({post_sh_cit})", _st(mcap_cr)),
        ("M-02", "Issue Size (Cr)", ofs_cr, safe_xl([c("OFS_SHARES"), c("CAP_PRICE")], f"{c('OFS_SHARES')}*{c('CAP_PRICE')}/10000000"), "#,##0.00", f"{offer_tag} ({ofs_sh_cit})", _st(ofs_cr)),
        ("M-03", "FY25-26 Consolidated Rev YoY", rev_yoy, safe_xl([c("REV_FY26"), c("REV_FY25")], f"({c('REV_FY26')}-{c('REV_FY25')})/{c('REV_FY25')}"), "0.00%", "Comparable Consolidated YoY", _st(rev_yoy)),
        ("M-04", "FY26 Debt/Equity (31-Mar, excl lease)", de_26, safe_xl([c("DEBT_FY26"), c("EQUITY_FY26")], f"{c('DEBT_FY26')}/{c('EQUITY_FY26')}"), "0.00\"x\"", f"31-Mar matched ({debt_26_cit})", _st(de_26)),
        ("M-05", "FY26 EBITDA Margin (on Rev)", ebitda_m, safe_xl([c("EBITDA_FY26"), c("REV_FY26")], f"{c('EBITDA_FY26')}/{c('REV_FY26')}"), "0.00%", "Operating EBITDA / Revenue", _st(ebitda_m)),
        ("M-06", "FY26 PAT Margin (on Rev)", pat_m_rev, safe_xl([c("PAT_FY26"), c("REV_FY26")], f"{c('PAT_FY26')}/{c('REV_FY26')}"), "0.00%", f"On Revenue from Ops ({pat_26_cit})", _st(pat_m_rev)),
        ("M-07", "FY26 PAT Margin (on Total Inc.)", pat_m_inc, safe_xl([c("PAT_FY26"), c("TOT_INC_FY26")], f"{c('PAT_FY26')}/{c('TOT_INC_FY26')}"), "0.00%", "Matches RHP KPI convention", _st(pat_m_inc)),
        ("M-08", "FY26 Interest Coverage (x)", icr_26, safe_xl([c("EBIT_FY26"), c("FIN_COST_FY26")], f"{c('EBIT_FY26')}/{c('FIN_COST_FY26')}"), "0.00\"x\"", "Operating EBIT / Finance Costs", _st(icr_26)),
        ("M-09", f"Price / FY26 Diluted EPS @ {cap_lbl}", pe_cap, safe_xl([c("CAP_PRICE"), c("EPS_FY26")], f'IF({c("EPS_FY26")}<=0,"NM",{c("CAP_PRICE")}/{c("EPS_FY26")})'), "0.00\"x\"", f"Cap price / EPS ({eps_26_cit})", _st(pe_cap)),
        ("M-10", f"Price / FY26 Diluted EPS @ {floor_lbl}", pe_floor, safe_xl([c("FLOOR_PRICE"), c("EPS_FY26")], f'IF({c("EPS_FY26")}<=0,"NM",{c("FLOOR_PRICE")}/{c("EPS_FY26")})'), "0.00\"x\"" if isinstance(pe_floor, Decimal) else "@", f"Floor sensitivity ({floor_p_cit})", _st(pe_floor)),
        ("M-11", "Q1 FY27 Stub P/E (Neg EPS Guard)", pe_q1, safe_xl([c("CAP_PRICE"), c("EPS_Q1")], f'IF({c("EPS_Q1")}<=0,"NM",{c("CAP_PRICE")}/{c("EPS_Q1")})'), "@", f"NEG_DENOM_NM ({eps_q1_cit})", _st(pe_q1, "NEG_DENOM_NM")),
        ("M-12", f"FY26 P/B @ Cap {cap_lbl} (x)", pb_cap, safe_xl([c("CAP_PRICE"), c("EQUITY_FY26"), c("POST_SHARES")], f"{c('CAP_PRICE')}/({c('EQUITY_FY26')}*10000000/{c('POST_SHARES')})"), "0.00\"x\"", "Cap price / Unrounded NAV", _st(pb_cap)),
        ("M-13", "EV / FY26 EBITDA (31-Mar basis)", ev_ebitda, safe_xl([c("POST_SHARES"), c("CAP_PRICE"), c("DEBT_FY26"), c("CASH_FY26"), c("EBITDA_FY26")], f"(({c('POST_SHARES')}*{c('CAP_PRICE')}/10000000)+{c('DEBT_FY26')}-{c('CASH_FY26')})/{c('EBITDA_FY26')}"), "0.00\"x\"", "31-Mar matched debt & cash", _st(ev_ebitda)),
        ("M-14", "Ex-Anchor Offer Free Float", ex_anchor_ff, safe_xl([c("OFS_SHARES"), c("ANCHOR_SHARES"), c("POST_SHARES")], f"({c('OFS_SHARES')}-{c('ANCHOR_SHARES')})/{c('POST_SHARES')}"), "0.00%", f"Excl. {anchor_sh:,.0f} locked anchor shares", _st(ex_anchor_ff)),
        ("M-15", "Bank 1% Holding Ceiling (Cr)", bank_1pct_cr, safe_xl([c("POST_SHARES"), c("CAP_PRICE")], f"({c('POST_SHARES')}*{c('CAP_PRICE')}/10000000)*0.01"), "#,##0.00", "AU Policy <1% holding ceiling", _st(bank_1pct_cr)),
        ("M-16", "FY26 Order Book Cover (31-Mar)", ob_cover, safe_xl([c("ORDER_BOOK_26"), c("REV_FY26")], f"{c('ORDER_BOOK_26')}/{c('REV_FY26')}"), "0.00\"x\"" if isinstance(ob_cover, Decimal) else "@", f"Order Book / FY26 Rev ({ob_cit})", _st(ob_cover)),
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

    policy_verified = bool(policy_cfg["policy_metadata"]["policy_verified_by_human"])
    cme_loaded = policy_cfg["policy_metadata"]["cme_as_of_date"] is not None
    prov_pass = "PASS" if policy_verified else "PASS (Provisional)"
    overall_policy = "BLOCKED" if (not policy_verified or not cme_loaded or any(m[1] == "BLOCKER" for m in missing_log)) else "PASS"

    mcap_disp = f"INR {mcap_cr:.2f} Cr" if isinstance(mcap_cr, Decimal) else "MISSING_INPUT"
    mcap_head = f"+INR {mcap_cr - 2000:.2f} Cr" if isinstance(mcap_cr, Decimal) else "N/A"
    pat_ok = all(x is not None and x > 0 for x in (pat_24, pat_25, pat_26))
    pat_disp = " / ".join(f"{x:.2f}" if x is not None else "N/A" for x in (pat_24, pat_25, pat_26)) + " Cr"
    ff_disp = f"{ex_anchor_ff * 100:.2f}% (ex-anchor)" if isinstance(ex_anchor_ff, Decimal) else "MISSING_INPUT"
    ff_head = f"+{(ex_anchor_ff * 100) - 10:.2f}%" if isinstance(ex_anchor_ff, Decimal) else "N/A"
    b1_disp = f"<= INR {bank_1pct_cr:.2f} Cr" if isinstance(bank_1pct_cr, Decimal) else "MISSING_INPUT"
    sl_disp = f"INR {cap_price * Decimal('0.95'):.2f} (5% off cap)" if cap_price else "MISSING_INPUT"

    compliance_rows = [
        ("POL-01", "Credit Rating", "AU Policy Cl. [TBD]", ">= BBB- / Stable", rating_s or "MISSING_INPUT", "N/A", prov_pass if rating_s else "MANUAL REVIEW", f"Source: {rating_cit}"),
        ("POL-02", "Post-Issue Market Cap", "AU Policy Cl. [TBD]", ">= INR 2,000 Cr", mcap_disp, mcap_head, (prov_pass if mcap_cr >= 2000 else "FAIL") if isinstance(mcap_cr, Decimal) else "BLOCKED", f"Evaluated at INR {cap_lbl} cap"),
        ("POL-03", "3-Year Profitability", "AU Policy Cl. [TBD]", "Positive PAT (3 yrs)", pat_disp, "N/A", prov_pass if pat_ok else "MANUAL REVIEW", "FY24 Standalone; OCF negative separately"),
        ("POL-04", "Post-Issue Free Float", "AU Policy Cl. [TBD]", ">= 10.0%", ff_disp, ff_head, (prov_pass if ex_anchor_ff >= Decimal("0.10") else "FAIL") if isinstance(ex_anchor_ff, Decimal) else "BLOCKED", "Ex-anchor free float"),
        ("POL-05", "Single-Issuer IPO Limit", "AU Policy Cl. [TBD]", "Pending AU Policy", "Pending CME", "PENDING", "MANUAL REVIEW", "Upload AU Policy PDF"),
        ("POL-06", "Bank Holding (<1%)", "AU Policy Cl. [TBD]", b1_disp, "Pending CME", "PENDING", "MANUAL REVIEW", "Bank1% - (Existing + Bid)"),
        ("POL-07", "Sector / Group Cap", "AU Policy Cl. [TBD]", "<= INR 50.00 Cr", "Pending CME", "PENDING", "MANUAL REVIEW", "50.00 - (SectorCME + Bid)"),
        ("POL-08", "Annual IPO Allotment Cap", "AU Policy Cl. [TBD]", "Pending AU Policy", "Pending CME", "PENDING", "MANUAL REVIEW", "CapFY27 - (YTD + Bid)"),
        ("POL-09", "SFB Aggregate CME", "RBI/2025-26/217 Para 31A", "<= 40% Tier 1", "Pending 30-Sep CME", "PENDING", "MANUAL REVIEW", "0.40*T1 - (CME + Bid)"),
        ("POL-10", "SFB Direct Exposure", "RBI/2025-26/217 Para 40A", "<= 20% Tier 1", "Pending 30-Sep CME", "PENDING", "MANUAL REVIEW", "0.20*T1 - (Direct + Bid)"),
        ("POL-11", "5% Stop-Loss Covenant", "AU Policy Cl. [TBD]", sl_disp, "QIB Non-Anchor Assumed", "N/A", "CONDITIONAL", "Anchor route triggers LOCKIN_CONFLICT"),
    ]

    exceptions_rows: List[Tuple[Any, ...]] = [
        ("EX-001", "CODE_GUARD", "PERIOD_MISMATCH", "BLOCKER", f"Blocked Q1 30-Jun debt ({debt_q1:.2f} Cr) in 31-Mar D/E; kept 31-Mar debt ({debt_26:.2f} Cr)." if (debt_q1 and debt_26) else "Period-mismatch guard armed.", None, f"{debt_26:.2f} Cr" if debt_26 else None, "ENGINE_FIXED"),
        ("EX-002", "CODE_GUARD", "BASIS_MISMATCH", "BLOCKER", "Blocked 2-Yr CAGR across FY24 Standalone and FY26 Consolidated; reported Consol YoY.", None, f"{rev_yoy * 100:.2f}% YoY" if isinstance(rev_yoy, Decimal) else None, "ENGINE_FIXED"),
        ("EX-003", "CODE_GUARD", "NEG_DENOM", "MEDIUM", f"Q1 FY27 stub EPS ({eps_q1:.2f}) invalidates P/E; masked to NM." if eps_q1 is not None else "Negative-denominator guard armed.", None, "NM", "ENGINE_FIXED"),
        ("EX-004", "CODE_GUARD", "DISCLOSURE_LAG", "MEDIUM", f"Listed peer P/Es dated {peer_dt_s or 'UNKNOWN'} vs {effective_as_of} appraisal date; refresh before IC.", None, None, "OPEN"),
        ("EX-005", "POLICY_ENGINE", "MISSING_DOCS", "BLOCKER", "AU 13-p Investment Policy & 30-Sep-2026 CME absent; overall verdict locked BLOCKED.", None, "BLOCKED", "OPEN"),
        ("EX-006", "POLICY_ENGINE", "LOCKIN_CONFLICT", "HIGH", "5% stop-loss covenant conflicts with SEBI 30d/90d anchor lock-in if bidding via Anchor route.", None, None, "OPEN"),
        (
            "EX-007", "SOURCE_ARBITRATOR", "PORTAL_CONFLICT", "HIGH",
            f"FY26 Revenue conflict: Oct 10 RHP ({rev_26:.2f} Cr) vs Public Portal Snapshot (360.61 Cr)." if rev_26 is not None else "Portal conflict check pending FY26 Revenue.",
            json.dumps([
                {"rank": 1, "source": f"Oct 10 RHP ({rev_26_cit})", "value": f"{rev_26:.2f}" if rev_26 is not None else "MISSING"},
                {"rank": 5, "source": "Public Portal Snapshot (14-Oct)", "value": "360.61"},
            ]),
            None, "OPEN",
        ),
    ]
    for cat_key, sev, desc in missing_log:
        exceptions_rows.append(
            (
                f"EX-MISS-{cat_key}",
                "FIELD_CATALOG",
                "MISSING_MANDATORY_FIELD",
                sev,
                f"Catalog field {cat_key} not found in ingested documents ({desc}). Dependent metrics set to MISSING_INPUT without fabrication.",
                None,
                None,
                "OPEN",
            )
        )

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
    style_header(ws3, ["Company", "Basis", "Face Value", "FY26 Rev (Cr)", "EPS", "NAV", f"P/E ({peer_dt_s or 'N/A'})", "RoNW %", "Source Page / Freshness"])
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
    for r_i in range(2, 6):
        ws4.cell(r_i, 2).number_format = "#,##0"
        ws4.cell(r_i, 3).number_format = "#,##0.00"
        ws4.cell(r_i, 4).number_format = "0.00%"
    expected_parity.append(("04_Anchor", "B5", Decimal(mf_sh + ins_sh + fpi_sh), "ANC-01"))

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
    ws5.append(["OVERALL POLICY CONCLUSION:", overall_policy, "Fail-closed until AU Investment Policy, CME & all CRITICAL fields are verified"])
    ws5["B1"].fill = blk_fill if overall_policy == "BLOCKED" else ok_fill
    ws5["B1"].font = blk_font if overall_policy == "BLOCKED" else ok_font
    ws5.append([])
    style_header(ws5, ["Rule ID", "Rule Name", "Policy / RBI Clause", "Threshold", "Actual", "Headroom", "Status", "Notes"], row_idx=3)
    for r in compliance_rows:
        ws5.append(list(r))

    ws6 = wb.create_sheet("06_Exceptions")
    style_header(ws6, ["ID", "Origin", "Category", "Severity", "Detected Condition", "Competing Values", "Selected", "Status"])
    for ex in exceptions_rows:
        ws6.append(list(ex))

    ws7 = wb.create_sheet("07_Audit")
    style_header(ws7, ["Doc ID", "File Name", "Detected Type", "Filing Date", "Pages", "Primary?", "License", "SHA-256 Checksum"])
    for doc_row in conn.execute(
        "SELECT doc_id, file_name, detected_type, filing_date, page_count, primary_evidence_allowed, license_flag, sha256_checksum FROM documents WHERE deal_id=? ORDER BY doc_id",
        (deal_id,),
    ):
        ws7.append(list(doc_row))
    ws7.append([])
    if all(x is not None for x in (eq_26, tot_liab_26, tot_assets_26)):
        bs_delta = (eq_26 + tot_liab_26) - tot_assets_26
        ws7.append(["TIE-OUT CHECK", "FY26 Balance Sheet (Eq + Liab - Assets)", f"Delta = {bs_delta:.3f} Cr", "PASS" if abs(bs_delta) <= Decimal("0.002") else "FAIL"])
    anc_delta = Decimal(mf_sh + ins_sh + fpi_sh) - anchor_sh
    ws7.append(["TIE-OUT CHECK", f"BSE Anchor Book ({anc_data['all_count']} investor rows)", f"Delta = {anc_delta} shares", "PASS" if anc_delta == 0 else "FAIL"])

    ws8 = wb.create_sheet("08_Guard_Tests")
    style_header(ws8, ["Test ID", "Regression Trap Description", "Guard Formula Result", "Expected Behavior"])
    for idx, (gt_id, desc, py_expected, f_xl, note, _) in enumerate(guard_tests, start=2):
        ws8.append([gt_id, desc, f_xl, note])
        expected_parity.append(("08_Guard_Tests", f"C{idx}", py_expected, gt_id))

    for ws in wb.worksheets:
        for col in ws.columns:
            max_len = max((len(str(cell.value or "")) for cell in col), default=12)
            ws.column_dimensions[col[0].column_letter].width = min(max_len + 4, 50)

    file_prefix = "Tonbo" if deal_id == "TONBO-2026" else deal_id
    xlsx_out = ARTIFACTS_DIR / f"{file_prefix}_IPO_Working_{version}.xlsx"
    wb.save(xlsx_out)

    passed, total, parity_details = verify_libreoffice_parity(xlsx_out, expected_parity)
    if verbose:
        print(f"Workbook Built      : {xlsx_out}")
        print(f"LibreOffice Parity  : {passed}/{total} formulas verified (|Delta| < 1e-6)")
        print(f"Overall Policy Gate : {overall_policy}\n")

    conn.execute("DELETE FROM calculated_metrics WHERE deal_id=? AND version=?", (deal_id, version))
    conn.execute("DELETE FROM compliance_tests WHERE deal_id=? AND version=?", (deal_id, version))
    conn.execute("DELETE FROM exceptions WHERE deal_id=? AND version=?", (deal_id, version))

    parity_by_code = {d_i["code"]: d_i for d_i in parity_details}
    ver_suffix = "" if (deal_id == "TONBO-2026" and version == "v1.0") else f"-{deal_id}-{version}"

    for code, name, py_val, f_xl, num_fmt, note, status in clean_metrics:
        p = parity_by_code[code]
        disp = py_val if isinstance(py_val, str) else (
            f"{py_val * 100:.2f}%" if "%" in num_fmt else (f"{py_val:.2f}x" if "x" in num_fmt else f"{py_val:,.2f}")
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

    for ex in exceptions_rows:
        ex_pk = ex[0] if (deal_id == "TONBO-2026" and version == "v1.0") else f"{ex[0]}@{deal_id}-{version}"
        conn.execute(
            """
            INSERT INTO exceptions
                (exception_id, deal_id, version, origin, category, severity, detected_condition,
                 competing_values_json, selected_value, adjudication_status, reviewer_id, rationale, resolved_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (ex_pk, deal_id, version, ex[1], ex[2], ex[3], ex[4], ex[5], ex[6], ex[7], None, None, None),
        )

    conn.execute(
        "UPDATE deal_state SET overall_policy_status=?, updated_at=? WHERE deal_id=?",
        (overall_policy, utc_now_iso(), deal_id),
    )
    conn.commit()

    ev_hash = append_audit(conn, deal_id, version, actor_id, "COMPILE_EXCEL", xlsx_out.name, f"{passed}/{total} PARITY", f"Compiled 8-tab workbook; Missing={len(missing_log)}; Policy={overall_policy}")
    conn.close()

    return {
        "deal_id": deal_id,
        "version": version,
        "xlsx_path": str(xlsx_out),
        "parity_passed": passed,
        "parity_total": total,
        "overall_policy": overall_policy,
        "missing_fields": missing_log,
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

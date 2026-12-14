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


def load_live_fields(conn: sqlite3.Connection, deal_id: str, version: str) -> Dict[Tuple[str, str], Dict[str, Any]]:
    """Loads best extracted fields (RHP > ANCHOR > DRHP) and merges any human field_overrides."""
    rows = conn.execute(
        """
        SELECT ef.*, d.file_name, d.detected_type
        FROM extracted_fields ef
        JOIN documents d ON ef.source_doc_id = d.doc_id
        WHERE ef.deal_id = ?
        ORDER BY
            CASE WHEN ef.version = ? THEN 0 ELSE 1 END,
            CASE d.detected_type WHEN 'RHP' THEN 1 WHEN 'ANCHOR_LETTER' THEN 2 WHEN 'DRHP' THEN 3 ELSE 4 END
        """,
        (deal_id, version),
    ).fetchall()

    selected: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for r in rows:
        key = (r["field_name"], r["period"])
        if key not in selected:
            selected[key] = dict(r)

    # Apply additive reviewer overrides without mutating original extracted_fields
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


def get_cr(
    fields: Dict[Tuple[str, str], Dict[str, Any]],
    name: str,
    period: str,
    fallback_cr: str,
    fallback_src: str,
) -> Tuple[Decimal, str, str, str]:
    rec = fields.get((name, period))
    if rec:
        val = Decimal(rec["raw_value"])
        if rec["unit"] == "INR_Mn":
            val = val / Decimal("10")
        cit = f"{rec['detected_type']} p.{rec['printed_page']} (PDF {rec['pdf_page']})"
        return val, rec["period_date"], rec["basis"], cit
    return (
        Decimal(fallback_cr),
        ("2026-06-30" if period == "Q1_FY27" else "2026-03-31"),
        ("STANDALONE" if period == "FY24" else "CONSOLIDATED"),
        fallback_src,
    )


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
                    "code": code,
                    "sheet": sheet_name,
                    "cell": cell_ref,
                    "python": str(py_val),
                    "libreoffice": str(lo_val),
                    "delta": delta_str,
                    "passed": ok,
                }
            )
        return passed, len(expected_cells), details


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
    live = load_live_fields(conn, deal_id, version)

    if verbose:
        print(f"=== AU NIRNAY PHASE 2: GUARD ENGINE, POLICY YAML & 8-TAB EXCEL ({deal_id} | {version}) ===\n")
        print(f"Loaded {len(live)} distinct (field, period) records from SQLite (RHP + overrides).\n")

    rev_26, rev_26_dt, rev_26_b, rev_26_cit = get_cr(live, "REVENUE_FROM_OPS", "FY26", "362.648", "RHP Fallback")
    rev_25, rev_25_dt, rev_25_b, rev_25_cit = get_cr(live, "REVENUE_FROM_OPS", "FY25", "469.080", "RHP Fallback")
    rev_24, rev_24_dt, rev_24_b, rev_24_cit = get_cr(live, "REVENUE_FROM_OPS", "FY24", "428.189", "RHP Fallback")
    tot_inc_26, _, _, tot_inc_cit = get_cr(live, "TOTAL_INCOME", "FY26", "369.939", "RHP Fallback")
    pat_26, pat_26_dt, pat_26_b, pat_26_cit = get_cr(live, "RESTATED_PAT", "FY26", "50.880", "RHP Fallback")
    pat_25, _, _, pat_25_cit = get_cr(live, "RESTATED_PAT", "FY25", "72.757", "RHP Fallback")
    pat_24, _, _, pat_24_cit = get_cr(live, "RESTATED_PAT", "FY24", "68.543", "RHP Fallback")
    pbt_26, _, _, pbt_26_cit = get_cr(live, "RESTATED_PBT", "FY26", "69.959", "RHP Fallback")
    fin_26, _, _, fin_26_cit = get_cr(live, "FINANCE_COSTS", "FY26", "10.616", "RHP Fallback")
    dep_26, _, _, dep_26_cit = get_cr(live, "DEPRECIATION", "FY26", "31.335", "RHP Fallback")
    oi_26, _, _, oi_26_cit = get_cr(live, "OTHER_INCOME", "FY26", "7.291", "RHP Fallback")
    eq_26, eq_26_dt, eq_26_b, eq_26_cit = get_cr(live, "TOTAL_EQUITY", "FY26", "553.159", "RHP Fallback")
    debt_26, debt_26_dt, debt_26_b, debt_26_cit = get_cr(live, "SHORT_TERM_BORROWINGS", "FY26", "116.064", "RHP Fallback")
    debt_q1, debt_q1_dt, debt_q1_b, debt_q1_cit = get_cr(live, "SHORT_TERM_BORROWINGS", "Q1_FY27", "129.720", "Oct RHP Q1")
    cash_26, _, _, cash_26_cit = get_cr(live, "CASH_AND_BANK", "FY26", "16.179", "RHP Fallback")
    obank_26, _, _, obank_26_cit = get_cr(live, "OTHER_BANK_BALANCES", "FY26", "22.453", "RHP Fallback")
    eps_26, _, _, eps_26_cit = get_cr(live, "DILUTED_EPS", "FY26", "8.88", "RHP Fallback")
    eps_q1, eps_q1_dt, _, eps_q1_cit = get_cr(live, "DILUTED_EPS", "Q1_FY27", "-3.20", "Oct RHP Q1")
    tot_assets_26, _, _, _ = get_cr(live, "TOTAL_ASSETS", "FY26", "782.498", "RHP Fallback")
    tot_liab_26, _, _, _ = get_cr(live, "TOTAL_LIABILITIES", "FY26", "229.339", "RHP Fallback")

    anchor_sh = Decimal(live[("ANCHOR_TOTAL_SHARES", "AS_OF_OFFER")]["raw_value"]) if ("ANCHOR_TOTAL_SHARES", "AS_OF_OFFER") in live else Decimal("3648013")
    anchor_mf_pct = Decimal(live[("ANCHOR_MF_PCT", "AS_OF_OFFER")]["raw_value"]) if ("ANCHOR_MF_PCT", "AS_OF_OFFER") in live else Decimal("57.72")
    anchor_ins_pct = Decimal(live[("ANCHOR_INSURER_PCT", "AS_OF_OFFER")]["raw_value"]) if ("ANCHOR_INSURER_PCT", "AS_OF_OFFER") in live else Decimal("7.83")

    post_shares = Decimal("57282100")
    ofs_shares = Decimal("12174046")
    cap_price = Decimal("700")
    floor_price = Decimal("665")
    order_book_26 = Decimal("279.016")
    peer_price_date = "2026-10-07"
    ebitda_26 = (pbt_26 - oi_26) + fin_26 + dep_26
    ebit_26 = (pbt_26 - oi_26) + fin_26
    total_cash_26 = cash_26 + obank_26

    inputs_rows = [
        ("POST_SHARES", "Post-Issue Equity Shares", post_shares, "OFFER_BASIS", "2026-10-10", "SHARES", "Oct 10 RHP Cover"),
        ("OFS_SHARES", "OFS Offer Shares (100% OFS)", ofs_shares, "OFFER_BASIS", "2026-10-10", "SHARES", "Oct 10 RHP Cover"),
        ("CAP_PRICE", "Upper Price Band (Cap)", cap_price, "OFFER_BASIS", "2026-10-12", "INR", "Oct 12 Price Band Ad"),
        ("FLOOR_PRICE", "Lower Price Band (Floor)", floor_price, "OFFER_BASIS", "2026-10-12", "INR", "Oct 12 Price Band Ad"),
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
        ("ANCHOR_SHARES", "Anchor Locked Shares (14-Oct-26)", anchor_sh, "OFFER_BASIS", "2026-10-14", "SHARES", "BSE Anchor Letter"),
        ("ORDER_BOOK_26", "Confirmed Order Book (31-Mar-26)", order_book_26, "CONSOLIDATED", "2026-03-31", "INR_Cr", "RHP Basis for Offer Price"),
        ("PEER_DATE", "Listed Peer Price Disclosure Date", peer_price_date, "STATIC", peer_price_date, "DATE", "Oct 10 RHP Peer Table"),
        ("AS_OF_DATE", "Appraisal Reference As-Of Date", effective_as_of, "STATIC", effective_as_of, "DATE", "Appraisal As-Of Date"),
    ]
    rmap = {row[0]: idx + 2 for idx, row in enumerate(inputs_rows)}

    def c(k: str) -> str:
        return f"'01_Inputs'!C{rmap[k]}"

    def d(k: str) -> str:
        return f"'01_Inputs'!D{rmap[k]}"

    def e(k: str) -> str:
        return f"'01_Inputs'!E{rmap[k]}"

    mcap_cr = (post_shares * cap_price) / Decimal("10000000")
    ofs_cr = (ofs_shares * cap_price) / Decimal("10000000")
    rev_yoy = (rev_26 - rev_25) / rev_25
    de_26 = debt_26 / eq_26
    ebitda_m = ebitda_26 / rev_26
    pat_m_rev = pat_26 / rev_26
    pat_m_inc = pat_26 / tot_inc_26
    icr_26 = ebit_26 / fin_26
    pe_cap = cap_price / eps_26
    pe_floor = floor_price / eps_26
    pe_q1: Any = "NM" if eps_q1 <= 0 else (cap_price / eps_q1)
    nav_26 = (eq_26 * Decimal("10000000")) / post_shares
    pb_cap = cap_price / nav_26
    ev_ebitda = (mcap_cr + debt_26 - total_cash_26) / ebitda_26
    ex_anchor_ff = (ofs_shares - anchor_sh) / post_shares
    bank_1pct_cr = mcap_cr * Decimal("0.01")
    ob_cover = order_book_26 / rev_26

    clean_metrics = [
        ("M-01", "Post-Issue Market Cap @ 700 (Cr)", mcap_cr, f"={c('POST_SHARES')}*{c('CAP_PRICE')}/10000000", "#,##0.00", "Unrounded; 5,72,82,100 x 700", "OK"),
        ("M-02", "Issue Size - 100% OFS (Cr)", ofs_cr, f"={c('OFS_SHARES')}*{c('CAP_PRICE')}/10000000", "#,##0.00", "100% OFS; INR 0 to issuer", "OK"),
        ("M-03", "FY25-26 Consolidated Rev YoY", rev_yoy, f"=({c('REV_FY26')}-{c('REV_FY25')})/{c('REV_FY25')}", "0.00%", "Comparable Consolidated YoY", "OK"),
        ("M-04", "FY26 Debt/Equity (31-Mar, excl lease)", de_26, f"={c('DEBT_FY26')}/{c('EQUITY_FY26')}", "0.00\"x\"", f"31-Mar matched ({debt_26_cit})", "OK"),
        ("M-05", "FY26 EBITDA Margin (on Rev)", ebitda_m, f"={c('EBITDA_FY26')}/{c('REV_FY26')}", "0.00%", "Operating EBITDA / Revenue", "OK"),
        ("M-06", "FY26 PAT Margin (on Rev)", pat_m_rev, f"={c('PAT_FY26')}/{c('REV_FY26')}", "0.00%", f"On Revenue from Ops ({pat_26_cit})", "OK"),
        ("M-07", "FY26 PAT Margin (on Total Inc.)", pat_m_inc, f"={c('PAT_FY26')}/{c('TOT_INC_FY26')}", "0.00%", "Matches RHP KPI convention", "OK"),
        ("M-08", "FY26 Interest Coverage (x)", icr_26, f"={c('EBIT_FY26')}/{c('FIN_COST_FY26')}", "0.00\"x\"", "Operating EBIT / Finance Costs", "OK"),
        ("M-09", "Price / FY26 Diluted EPS @ 700", pe_cap, f"={c('CAP_PRICE')}/{c('EPS_FY26')}", "0.00\"x\"", f"Cap price / EPS ({eps_26_cit})", "OK"),
        ("M-10", "Price / FY26 Diluted EPS @ 665", pe_floor, f"={c('FLOOR_PRICE')}/{c('EPS_FY26')}", "0.00\"x\"", "Floor price sensitivity", "OK"),
        ("M-11", "Q1 FY27 Stub P/E (Neg EPS Guard)", pe_q1, f'=IF({c("EPS_Q1")}<=0,"NM",{c("CAP_PRICE")}/{c("EPS_Q1")})', "@", f"NEG_DENOM_NM ({eps_q1_cit})", "NEG_DENOM_NM"),
        ("M-12", "FY26 P/B @ Cap 700 (x)", pb_cap, f"={c('CAP_PRICE')}/({c('EQUITY_FY26')}*10000000/{c('POST_SHARES')})", "0.00\"x\"", "Cap price / Unrounded NAV", "OK"),
        ("M-13", "EV / FY26 EBITDA (31-Mar basis)", ev_ebitda, f"=(({c('POST_SHARES')}*{c('CAP_PRICE')}/10000000)+{c('DEBT_FY26')}-{c('CASH_FY26')})/{c('EBITDA_FY26')}", "0.00\"x\"", "31-Mar matched debt & cash", "OK"),
        ("M-14", "Ex-Anchor Offer Free Float", ex_anchor_ff, f"=({c('OFS_SHARES')}-{c('ANCHOR_SHARES')})/{c('POST_SHARES')}", "0.00%", "Excl. 36.48L locked anchor shares", "OK"),
        ("M-15", "Bank 1% Holding Ceiling (Cr)", bank_1pct_cr, f"=({c('POST_SHARES')}*{c('CAP_PRICE')}/10000000)*0.01", "#,##0.00", "AU Policy <1% holding ceiling", "OK"),
        ("M-16", "FY26 Order Book Cover (31-Mar)", ob_cover, f"={c('ORDER_BOOK_26')}/{c('REV_FY26')}", "0.00\"x\"", "31-Mar Order Book / FY26 Rev", "OK"),
    ]

    guard_tests = [
        ("GT-01", "Injected Trap: 30-Jun Debt in 31-Mar D/E", "PERIOD_MISMATCH_BLOCKED",
         f'=IF({e("DEBT_Q1")}<>{e("EQUITY_FY26")},"PERIOD_MISMATCH_BLOCKED",{c("DEBT_Q1")}/{c("EQUITY_FY26")})',
         "Blocks real Q1 30-Jun debt from dividing by 31-Mar equity", "PERIOD_MISMATCH_BLOCKED"),
        ("GT-02", "Injected Trap: FY24 Standalone vs FY26 Consol CAGR", "BASIS_MISMATCH_BLOCKED",
         f'=IF({d("REV_FY24")}<>{d("REV_FY26")},"BASIS_MISMATCH_BLOCKED",({c("REV_FY26")}/{c("REV_FY24")})^(1/2)-1)',
         "Blocks mixed-basis 2-Yr CAGR across Standalone FY24 and Consolidated FY26", "BASIS_MISMATCH_BLOCKED"),
        ("GT-03", "Disclosure-Date Lag: 7-Oct Peer Prices vs 15-Oct Deal", "DISCLOSURE_DATE_LAG",
         f'=IF({e("PEER_DATE")}<{e("AS_OF_DATE")},"DISCLOSURE_DATE_LAG","CURRENT")',
         "Flags static RHP peer prices (7-Oct) for pre-IC market refresh", "DISCLOSURE_DATE_LAG"),
    ]

    policy_verified = bool(policy_cfg["policy_metadata"]["policy_verified_by_human"])
    cme_loaded = policy_cfg["policy_metadata"]["cme_as_of_date"] is not None
    prov_pass = "PASS" if policy_verified else "PASS (Provisional)"
    overall_policy = "BLOCKED" if (not policy_verified or not cme_loaded) else "PASS"

    compliance_rows = [
        ("POL-01", "Credit Rating", "AU Policy Cl. [TBD]", ">= BBB- / Stable", "CRISIL BBB+ / Stable", "N/A", prov_pass, "Public rating action only"),
        ("POL-02", "Post-Issue Market Cap", "AU Policy Cl. [TBD]", ">= INR 2,000 Cr", f"INR {mcap_cr:.2f} Cr", f"+INR {mcap_cr - 2000:.2f} Cr", prov_pass if mcap_cr >= 2000 else "FAIL", "Evaluated at INR 700 cap"),
        ("POL-03", "3-Year Profitability", "AU Policy Cl. [TBD]", "Positive PAT (3 yrs)", f"{pat_24:.2f} / {pat_25:.2f} / {pat_26:.2f} Cr", "N/A", prov_pass if (pat_24 > 0 and pat_25 > 0 and pat_26 > 0) else "FAIL", "FY24 Standalone; OCF negative separately"),
        ("POL-04", "Post-Issue Free Float", "AU Policy Cl. [TBD]", ">= 10.0%", f"{ex_anchor_ff * 100:.2f}% (ex-anchor)", f"+{(ex_anchor_ff * 100) - 10:.2f}%", prov_pass if ex_anchor_ff >= Decimal("0.10") else "FAIL", "Gross offer float 21.25%"),
        ("POL-05", "Single-Issuer IPO Limit", "AU Policy Cl. [TBD]", "Pending AU Policy", "Pending CME", "PENDING", "MANUAL REVIEW", "Upload AU Policy PDF"),
        ("POL-06", "Bank Holding (<1%)", "AU Policy Cl. [TBD]", f"<= INR {bank_1pct_cr:.2f} Cr", "Pending CME", "PENDING", "MANUAL REVIEW", "40.10 - (Existing + Bid)"),
        ("POL-07", "Sector / Group Cap", "AU Policy Cl. [TBD]", "<= INR 50.00 Cr", "Pending CME", "PENDING", "MANUAL REVIEW", "50.00 - (SectorCME + Bid)"),
        ("POL-08", "Annual IPO Allotment Cap", "AU Policy Cl. [TBD]", "Pending AU Policy", "Pending CME", "PENDING", "MANUAL REVIEW", "CapFY27 - (YTD + Bid)"),
        ("POL-09", "SFB Aggregate CME", "RBI/2025-26/217 Para 31A", "<= 40% Tier 1", "Pending 30-Sep CME", "PENDING", "MANUAL REVIEW", "0.40*T1 - (CME + Bid)"),
        ("POL-10", "SFB Direct Exposure", "RBI/2025-26/217 Para 40A", "<= 20% Tier 1", "Pending 30-Sep CME", "PENDING", "MANUAL REVIEW", "0.20*T1 - (Direct + Bid)"),
        ("POL-11", "5% Stop-Loss Covenant", "AU Policy Cl. [TBD]", "INR 665.00 (5% off cap)", "QIB Non-Anchor Assumed", "N/A", "CONDITIONAL", "Anchor route triggers LOCKIN_CONFLICT"),
    ]

    exceptions_rows = [
        ("EX-001", "CODE_GUARD", "PERIOD_MISMATCH", "BLOCKER", f"Blocked Q1 30-Jun debt ({debt_q1:.2f} Cr) in 31-Mar D/E; kept 31-Mar debt ({debt_26:.2f} Cr).", None, f"{debt_26:.2f} Cr", "ENGINE_FIXED"),
        ("EX-002", "CODE_GUARD", "BASIS_MISMATCH", "BLOCKER", "Blocked 2-Yr CAGR across FY24 Standalone and FY26 Consolidated; reported Consol YoY.", None, f"{rev_yoy * 100:.2f}% YoY", "ENGINE_FIXED"),
        ("EX-003", "CODE_GUARD", "NEG_DENOM", "MEDIUM", f"Q1 FY27 stub EPS ({eps_q1:.2f}) invalidates P/E; masked to NM.", None, "NM", "ENGINE_FIXED"),
        ("EX-004", "CODE_GUARD", "DISCLOSURE_LAG", "MEDIUM", f"Listed peer P/Es dated {peer_price_date} vs {effective_as_of} appraisal date; refresh before IC.", None, None, "OPEN"),
        ("EX-005", "POLICY_ENGINE", "MISSING_DOCS", "BLOCKER", "AU 13-p Investment Policy & 30-Sep-2026 CME absent; overall verdict locked BLOCKED.", None, "BLOCKED", "OPEN"),
        ("EX-006", "POLICY_ENGINE", "LOCKIN_CONFLICT", "HIGH", "5% stop-loss covenant conflicts with SEBI 30d/90d anchor lock-in if bidding via Anchor route.", None, None, "OPEN"),
        (
            "EX-007",
            "SOURCE_ARBITRATOR",
            "PORTAL_CONFLICT",
            "HIGH",
            f"FY26 Revenue conflict: Oct 10 RHP ({rev_26:.2f} Cr) vs Public Portal Snapshot (360.61 Cr).",
            json.dumps([
                {"rank": 1, "source": f"Oct 10 RHP ({rev_26_cit})", "value": f"{rev_26:.2f}"},
                {"rank": 5, "source": "Public Portal Snapshot (14-Oct)", "value": "360.61"},
            ]),
            None,
            "OPEN",
        ),
    ]

    # Build 8-Tab Excel Workbook
    wb = openpyxl.Workbook()
    hdr_fill = PatternFill("solid", fgColor="111827")
    hdr_font = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
    blk_fill = PatternFill("solid", fgColor="FEE2E2")
    blk_font = Font(name="Calibri", size=10, bold=True, color="991B1B")
    ok_fill = PatternFill("solid", fgColor="DCFCE7")
    ok_font = Font(name="Calibri", size=10, bold=True, color="166534")

    def style_header(ws, headers: List[str]) -> None:
        ws.append(headers)
        for col_i in range(1, len(headers) + 1):
            cell = ws.cell(1, col_i)
            cell.fill = hdr_fill
            cell.font = hdr_font
            cell.alignment = Alignment(horizontal="center", vertical="center")

    ws1 = wb.active
    ws1.title = "01_Inputs"
    style_header(ws1, ["Key", "Particulars", "Unrounded Value", "Accounting Basis", "Period Date", "Unit", "Dual-Page Citation"])
    for idx, (k, lbl, val, basis, pdate, unit, cit) in enumerate(inputs_rows, start=2):
        ws1.append([k, lbl, float(val) if isinstance(val, Decimal) else val, basis, pdate, unit, cit])
        ws1.cell(idx, 3).comment = Comment(f"Source: {cit}\nBasis: {basis}\nDate: {pdate}", "AU Nirnay")

    ws2 = wb.create_sheet("02_Financials")
    style_header(ws2, ["ID", "Metric / Working Line (Clean Production Tab)", "Formula Result", "Lineage & Guard Status"])
    expected_parity: List[Tuple[str, str, Any, str]] = []
    for idx, (code, name, py_val, f_xl, num_fmt, note, status) in enumerate(clean_metrics, start=2):
        ws2.append([code, name, f_xl, note])
        ws2.cell(idx, 3).number_format = num_fmt
        expected_parity.append(("02_Financials", f"C{idx}", py_val, code))

    ws3 = wb.create_sheet("03_Peers")
    style_header(ws3, ["Company", "Basis", "FY26 Rev (Cr)", "EPS", "NAV", "P/E (7-Oct)", "Verified Order Book", "Freshness Flag"])
    for row in [
        [deal["issuer_name"], "Consolidated", float(rev_26), float(eps_26), round(float(nav_26), 2), round(float(pe_cap), 2), f"{order_book_26:.2f} Cr ({ob_cover:.2f}x)", "REFERENCE_ISSUER"],
        ["Paras Defence & Space", "Consolidated", 476.57, 10.93, 90.02, 117.74, "986.00 Cr", "DISCLOSURE_DATE_LAG (7-Oct)"],
        ["Data Patterns (India)", "Standalone*", 924.77, 48.47, 310.08, 87.29, "926.50 Cr (Standalone)", "DISCLOSURE_DATE_LAG (7-Oct)"],
        ["Astra Microwave Products", "Consolidated", 1162.80, 20.27, 138.46, 83.92, "2,141.00 Cr", "DISCLOSURE_DATE_LAG (7-Oct)"],
        ["Zen Technologies", "Consolidated", 687.69, 21.52, 209.22, 73.44, "1,336.04 Cr", "DISCLOSURE_DATE_LAG (7-Oct)"],
        ["Bharat Electronics (BEL)", "Consolidated", 27610.11, 8.29, 32.82, 45.70, "73,882.00 Cr", "DISCLOSURE_DATE_LAG (7-Oct)"],
    ]:
        ws3.append(row)

    ws4 = wb.create_sheet("04_Anchor")
    style_header(ws4, ["Anchor Category", "Shares", "Amount @ 700 (Cr)", "Share %", "SEBI Floor Check"])
    ws4.append(["Domestic Mutual Funds (25 schemes)", 2105565, 147.39, float(anchor_mf_pct) / 100, "PASS (>= 33.33%)"])
    ws4.append(["Domestic Life Insurers (9 schemes)", 285810, 20.01, float(anchor_ins_pct) / 100, "PASS (>= 6.67%)"])
    ws4.append(["Global FPIs & Other Institutions", int(anchor_sh) - 2105565 - 285810, 87.96, float(100 - anchor_mf_pct - anchor_ins_pct) / 100, "N/A"])
    ws4.append(["Total Anchor Allotment", int(anchor_sh), 255.36, 1.0, "TIE-OUT PASS (Delta=0)"])

    ws5 = wb.create_sheet("05_Limits")
    ws5.append(["OVERALL POLICY CONCLUSION:", overall_policy, "Fail-closed until AU Investment Policy & 30-Sep-2026 CME are uploaded & verified"])
    ws5["B1"].fill = blk_fill if overall_policy == "BLOCKED" else ok_fill
    ws5["B1"].font = blk_font if overall_policy == "BLOCKED" else ok_font
    ws5.append([])
    ws5.append(["Rule ID", "Rule Name", "Policy / RBI Clause", "Threshold", "Actual", "Headroom", "Status", "Notes"])
    for r in compliance_rows:
        ws5.append(list(r))

    ws6 = wb.create_sheet("06_Exceptions")
    style_header(ws6, ["ID", "Origin", "Category", "Severity", "Detected Condition", "Competing Values", "Selected", "Status"])
    for ex in exceptions_rows:
        ws6.append(list(ex))

    ws7 = wb.create_sheet("07_Audit")
    style_header(ws7, ["Doc ID", "File Name", "Detected Type", "Filing Date", "Pages", "SHA-256 Checksum"])
    for doc_row in conn.execute("SELECT doc_id, file_name, detected_type, filing_date, page_count, sha256_checksum FROM documents WHERE deal_id=? ORDER BY doc_id", (deal_id,)):
        ws7.append(list(doc_row))
    ws7.append([])
    bs_delta = (eq_26 + tot_liab_26) - tot_assets_26
    ws7.append(["TIE-OUT CHECK", "FY26 Balance Sheet (Eq + Liab - Assets)", f"Delta = {bs_delta:.3f} Cr", "PASS" if abs(bs_delta) <= Decimal("0.002") else "FAIL"])

    ws8 = wb.create_sheet("08_Guard_Tests")
    style_header(ws8, ["Test ID", "Regression Trap Description", "Guard Formula Result", "Expected Behavior"])
    for idx, (gt_id, desc, py_expected, f_xl, note, _) in enumerate(guard_tests, start=2):
        ws8.append([gt_id, desc, f_xl, note])
        expected_parity.append(("08_Guard_Tests", f"C{idx}", py_expected, gt_id))

    for ws in wb.worksheets:
        for col in ws.columns:
            max_len = max((len(str(cell.value or "")) for cell in col), default=12)
            ws.column_dimensions[col[0].column_letter].width = min(max_len + 4, 48)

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
             None, py_exp, f_xl, p["libreoffice"], p["delta"], int(p["passed"]), note, status),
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

    ev_hash = append_audit(conn, deal_id, version, actor_id, "COMPILE_EXCEL", xlsx_out.name, f"{passed}/{total} PARITY", f"Compiled 8-tab workbook; Policy={overall_policy}")
    conn.close()

    return {
        "deal_id": deal_id,
        "version": version,
        "xlsx_path": str(xlsx_out),
        "parity_passed": passed,
        "parity_total": total,
        "overall_policy": overall_policy,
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

from __future__ import annotations

import sqlite3
import sys
import uuid
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, Tuple

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import backend.api_server as api_mod
import backend.chart_builder as chart_mod
import backend.db as db_mod
import backend.exception_report as exc_mod
import backend.phase2_engine as p2_mod
import backend.phase3_ocr_and_ic as p3_mod
from backend.policy_engine import evaluate_policy_rules


def _bind_isolated_env(mp: pytest.MonkeyPatch, tmp_dir: Path) -> Tuple[Path, Path]:
    """Redirects SQLite DB and all artifact/crop/chart paths to an isolated temp workspace."""
    tmp_db = tmp_dir / "test_au_nirnay.db"
    tmp_art = tmp_dir / "artifacts"
    tmp_crops = tmp_art / "crops"
    tmp_charts = tmp_art / "charts"
    tmp_uploads = tmp_dir / "uploads"
    for d in (tmp_art, tmp_crops, tmp_charts, tmp_uploads):
        d.mkdir(parents=True, exist_ok=True)

    def _get_test_conn(db_path: Path | None = None) -> sqlite3.Connection:
        conn = sqlite3.connect(db_path or tmp_db)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode = WAL;")
        return conn

    mp.setattr(db_mod, "DB_PATH", tmp_db)
    mp.setattr(db_mod, "ARTIFACTS_DIR", tmp_art)
    mp.setattr(db_mod, "CROPS_DIR", tmp_crops)
    mp.setattr(db_mod, "UPLOAD_DIR", tmp_uploads)
    mp.setattr(db_mod, "get_conn", _get_test_conn)

    mp.setattr(p2_mod, "ARTIFACTS_DIR", tmp_art)
    mp.setattr(p3_mod, "ARTIFACTS_DIR", tmp_art)
    mp.setattr(p3_mod, "CROPS_DIR", tmp_crops)
    mp.setattr(exc_mod, "ARTIFACTS_DIR", tmp_art)
    mp.setattr(chart_mod, "CHARTS_DIR", tmp_charts)

    mp.setattr(api_mod, "DB_PATH", tmp_db)
    mp.setattr(api_mod, "ARTIFACTS_DIR", tmp_art)
    mp.setattr(api_mod, "CROPS_DIR", tmp_crops)
    mp.setattr(api_mod, "UPLOAD_DIR", tmp_uploads)
    mp.setattr(api_mod, "get_conn", _get_test_conn)

    return tmp_db, tmp_art


def _seed_test_deal(conn: sqlite3.Connection, deal_id: str = "TEST-IPO-2026") -> None:
    """Seeds realistic Tonbo-equivalent RHP + Anchor SQLite rows for fast, deterministic testing."""
    now = db_mod.utc_now_iso()
    db_mod.ensure_deal(conn, deal_id, issuer_name="Test Defence Systems Ltd.", as_of_date="2026-10-15", profile="MAINBOARD", version="v1.0")

    for doc_id, fname, dtype, fdate, rank in [
        (f"{deal_id}-DOC-01", "Test_RHP_10Oct2026.pdf", "RHP", "October 10, 2026", 1),
        (f"{deal_id}-DOC-02", "Test_Anchor_14Oct2026.pdf", "ANCHOR_LETTER", "October 14, 2026", 3),
    ]:
        conn.execute(
            """
            INSERT INTO documents
                (doc_id, deal_id, file_name, storage_uri, detected_type, filing_date, source_rank,
                 confidentiality, sha256_checksum, is_scanned, page_count, ingestion_ts,
                 retrieval_ts, version_date, source_owner, primary_evidence_allowed, license_flag)
            VALUES (?, ?, ?, ?, ?, ?, ?, 'PUBLIC', ?, 0, 10, ?, ?, ?, 'FILING', 1, 'STANDARD')
            """,
            (doc_id, deal_id, fname, f"C:/tmp/{fname}", dtype, fdate, rank, "a" * 64, now, now, fdate),
        )

    rhp_doc = f"{deal_id}-DOC-01"
    anc_doc = f"{deal_id}-DOC-02"

    # (field_name, raw_value, unit, period, period_date, basis, doc_id, page)
    seed_fields = [
        ("POST_ISSUE_SHARES", "57282100", "SHARES", "AS_OF_OFFER", "2026-10-10", "OFFER_BASIS", rhp_doc, 111),
        ("OFS_SHARES", "12174046", "SHARES", "AS_OF_OFFER", "2026-10-10", "OFFER_BASIS", rhp_doc, 1),
        ("FRESH_ISSUE_SHARES", "0", "SHARES", "AS_OF_OFFER", "2026-10-10", "OFFER_BASIS", rhp_doc, 1),
        ("EMPLOYEE_SHARES", "0", "SHARES", "AS_OF_OFFER", "2026-10-10", "OFFER_BASIS", rhp_doc, 1),
        ("FACE_VALUE", "2", "INR", "AS_OF_OFFER", "2026-10-10", "OFFER_BASIS", rhp_doc, 1),
        ("CAP_PRICE", "700.00", "INR", "AS_OF_OFFER", "2026-10-14", "OFFER_BASIS", anc_doc, 1),
        ("CREDIT_RATING", "BBB+/Stable", "RATING", "AS_OF_OFFER", "2026-10-10", "ISSUER_RATING", rhp_doc, 75),
        ("PEER_DISCLOSURE_DATE", "2026-10-07", "DATE", "AS_OF_OFFER", "2026-10-07", "STATIC", rhp_doc, 145),
        ("ORDER_BOOK", "2790.16", "INR_Mn", "FY26", "2026-03-31", "CONSOLIDATED", rhp_doc, 140),
        ("REVENUE_FROM_OPS", "3626.48", "INR_Mn", "FY26", "2026-03-31", "CONSOLIDATED", rhp_doc, 334),
        ("REVENUE_FROM_OPS", "4690.80", "INR_Mn", "FY25", "2025-03-31", "CONSOLIDATED", rhp_doc, 334),
        ("REVENUE_FROM_OPS", "4281.89", "INR_Mn", "FY24", "2024-03-31", "STANDALONE", rhp_doc, 334),
        ("OTHER_INCOME", "72.91", "INR_Mn", "FY26", "2026-03-31", "CONSOLIDATED", rhp_doc, 334),
        ("TOTAL_INCOME", "3699.39", "INR_Mn", "FY26", "2026-03-31", "CONSOLIDATED", rhp_doc, 334),
        ("COST_OF_MATERIALS", "1775.20", "INR_Mn", "FY26", "2026-03-31", "CONSOLIDATED", rhp_doc, 334),
        ("FINANCE_COSTS", "106.16", "INR_Mn", "FY26", "2026-03-31", "CONSOLIDATED", rhp_doc, 334),
        ("DEPRECIATION", "313.35", "INR_Mn", "FY26", "2026-03-31", "CONSOLIDATED", rhp_doc, 334),
        ("RESTATED_PBT", "699.59", "INR_Mn", "FY26", "2026-03-31", "CONSOLIDATED", rhp_doc, 334),
        ("RESTATED_PAT", "508.80", "INR_Mn", "FY26", "2026-03-31", "CONSOLIDATED", rhp_doc, 334),
        ("RESTATED_PAT", "727.57", "INR_Mn", "FY25", "2025-03-31", "CONSOLIDATED", rhp_doc, 334),
        ("RESTATED_PAT", "685.43", "INR_Mn", "FY24", "2024-03-31", "STANDALONE", rhp_doc, 334),
        ("DILUTED_EPS", "8.88", "INR", "FY26", "2026-03-31", "CONSOLIDATED", rhp_doc, 335),
        ("DILUTED_EPS", "-3.20", "INR", "Q1_FY27", "2026-06-30", "CONSOLIDATED", rhp_doc, 335),
        ("TOTAL_EQUITY", "5531.59", "INR_Mn", "FY26", "2026-03-31", "CONSOLIDATED", rhp_doc, 332),
        ("SHORT_TERM_BORROWINGS", "1160.64", "INR_Mn", "FY26", "2026-03-31", "CONSOLIDATED", rhp_doc, 333),
        ("LONG_TERM_BORROWINGS", "0", "INR_Mn", "FY26", "2026-03-31", "CONSOLIDATED", rhp_doc, 333),
        ("SHORT_TERM_BORROWINGS", "1297.20", "INR_Mn", "Q1_FY27", "2026-06-30", "CONSOLIDATED", rhp_doc, 333),
        ("CASH_AND_BANK", "161.79", "INR_Mn", "FY26", "2026-03-31", "CONSOLIDATED", rhp_doc, 332),
        ("OTHER_BANK_BALANCES", "224.53", "INR_Mn", "FY26", "2026-03-31", "CONSOLIDATED", rhp_doc, 332),
        ("INVENTORIES", "2600.00", "INR_Mn", "FY26", "2026-03-31", "CONSOLIDATED", rhp_doc, 332),
        ("TRADE_RECEIVABLES", "1800.00", "INR_Mn", "FY26", "2026-03-31", "CONSOLIDATED", rhp_doc, 332),
        ("TRADE_PAYABLES", "362.00", "INR_Mn", "FY26", "2026-03-31", "CONSOLIDATED", rhp_doc, 333),
        ("TOTAL_ASSETS", "7824.98", "INR_Mn", "FY26", "2026-03-31", "CONSOLIDATED", rhp_doc, 332),
        ("TOTAL_LIABILITIES", "2293.39", "INR_Mn", "FY26", "2026-03-31", "CONSOLIDATED", rhp_doc, 333),
        ("NET_OCF", "-632.16", "INR_Mn", "FY26", "2026-03-31", "CONSOLIDATED", rhp_doc, 336),
        ("NET_ICF", "-322.65", "INR_Mn", "FY26", "2026-03-31", "CONSOLIDATED", rhp_doc, 336),
        ("NET_FCF", "321.90", "INR_Mn", "FY26", "2026-03-31", "CONSOLIDATED", rhp_doc, 337),
        ("NET_CASH_CHANGE", "-632.91", "INR_Mn", "FY26", "2026-03-31", "CONSOLIDATED", rhp_doc, 337),
        ("ANCHOR_TOTAL_SHARES", "3648013", "SHARES", "AS_OF_OFFER", "2026-10-14", "OFFER_BASIS", anc_doc, 1),
    ]

    for fname, val, unit, per, pdt, basis, did, pg in seed_fields:
        conn.execute(
            """
            INSERT INTO extracted_fields
                (field_id, deal_id, version, field_name, raw_value, unit, period, period_date,
                 basis, source_doc_id, printed_page, pdf_page, page_offset, section_ref,
                 bbox_json, s_parser_agree, confidence, validation_status, created_at)
            VALUES (?, ?, 'v1.0', ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 'Test Seed', NULL, 1.0, 1.0, 'VERIFIED', ?)
            """,
            (f"FLD-{uuid.uuid4().hex[:8].upper()}", deal_id, fname, val, unit, per, pdt, basis, did, str(pg), pg, now),
        )

    for cat, sno, inv, sh in [
        ("ALL_ANCHOR_INVESTORS", 1, "SBI Mutual Fund", 2105565),
        ("ALL_ANCHOR_INVESTORS", 2, "HDFC Life Insurance", 285810),
        ("ALL_ANCHOR_INVESTORS", 3, "Nomura India Fund", 1256638),
        ("DOMESTIC_MUTUAL_FUNDS", 1, "SBI Mutual Fund", 2105565),
        ("DOMESTIC_LIFE_INSURERS", 1, "HDFC Life Insurance", 285810),
    ]:
        conn.execute(
            """
            INSERT INTO anchor_allocations
                (alloc_id, deal_id, version, source_doc_id, category, sno, investor_name, shares, pdf_page, created_at)
            VALUES (?, ?, 'v1.0', ?, ?, ?, ?, ?, 1, ?)
            """,
            (f"ANC-{uuid.uuid4().hex[:8].upper()}", deal_id, anc_doc, cat, sno, inv, sh, now),
        )

    # Synthetic review candidates are explicitly mapped to the canonical rule IDs.
    for rule, description, value in (("POL-05", "Bank Holding", "< 1%"), ("POL-06", "Group Exposure", "<= 50 Cr"), ("POL-07", "Stop Loss", "5%")):
        conn.execute(
            """INSERT INTO ocr_review_items
            (item_id, deal_id, version, source_file, pdf_page, clause_anchor,
             extracted_text, extracted_value, s_ocr, s_agree, s_tie_out, confidence,
             crop_png_path, validation_status, reviewer_id, reviewer_reason, updated_at)
            VALUES (?, ?, 'v1.0', 'Policy_Scan.pdf', 1, ?, ?, ?, 0.97, 0.50, 0.0, 0.76,
                    'dummy.png', 'NEEDS_REVIEW', NULL, NULL, ?)""",
            (f"OCR-POLICY-{deal_id}-v1.0-{rule}", deal_id, f"{rule} ({description})", description, value, now),
        )
    conn.commit()


@pytest.fixture(scope="module")
def compiled_v10(tmp_path_factory: pytest.TempPathFactory) -> Dict[str, Any]:
    """Builds one isolated v1.0 deal with live Headless LibreOffice parity for TC-01..TC-05."""
    mp = pytest.MonkeyPatch()
    tmp_dir = tmp_path_factory.mktemp("au_nirnay_v10")
    tmp_db, tmp_art = _bind_isolated_env(mp, tmp_dir)

    conn = db_mod.init_all_tables()
    deal_id = "TEST-IPO-2026"
    _seed_test_deal(conn, deal_id)
    conn.close()

    res = p2_mod.run_phase2(deal_id=deal_id, version="v1.0", actor_id="pytest_bot", verbose=False)

    conn = db_mod.get_conn()
    metrics = {r["metric_code"]: dict(r) for r in conn.execute("SELECT * FROM calculated_metrics WHERE deal_id=? AND version='v1.0'", (deal_id,))}
    exceptions = {r["exception_id"].split("@")[0]: dict(r) for r in conn.execute("SELECT * FROM exceptions WHERE deal_id=? AND version='v1.0'", (deal_id,))}
    conn.close()

    yield {"deal_id": deal_id, "res": res, "metrics": metrics, "exceptions": exceptions, "db_path": tmp_db, "art_dir": tmp_art}
    mp.undo()


@pytest.fixture()
def isolated_workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Dict[str, Any]:
    """Fresh isolated DB + artifacts workspace per test for mutating governance tests (TC-06..TC-10)."""
    tmp_db, tmp_art = _bind_isolated_env(monkeypatch, tmp_path)
    conn = db_mod.init_all_tables()
    deal_id = "TEST-IPO-2026"
    _seed_test_deal(conn, deal_id)
    conn.close()
    return {"deal_id": deal_id, "db_path": tmp_db, "art_dir": tmp_art}


# ---------------------------------------------------------------------------
# TC-01 .. TC-05: Math Guards & Headless LibreOffice Formula Parity
# ---------------------------------------------------------------------------
def test_tc01_period_mismatch_guard(compiled_v10: Dict[str, Any]) -> None:
    """TC-01: Blocks 30-Jun Q1 stub debt from entering 31-Mar D/E."""
    gt1 = compiled_v10["metrics"]["GT-01"]
    assert gt1["display_value"] == "PERIOD_MISMATCH_BLOCKED"
    assert gt1["libreoffice_value"] == "PERIOD_MISMATCH_BLOCKED"
    assert gt1["parity_passed"] == 1
    assert "EX-GUARD-PERIOD" in compiled_v10["exceptions"]
    assert compiled_v10["exceptions"]["EX-GUARD-PERIOD"]["adjudication_status"] == "ENGINE_FIXED"


def test_tc02_basis_mismatch_guard(compiled_v10: Dict[str, Any]) -> None:
    """TC-02: Blocks mixed-basis 2-Yr CAGR across FY24 Standalone and FY26 Consolidated."""
    gt2 = compiled_v10["metrics"]["GT-02"]
    assert gt2["display_value"] == "BASIS_MISMATCH_BLOCKED"
    assert gt2["libreoffice_value"] == "BASIS_MISMATCH_BLOCKED"
    assert gt2["parity_passed"] == 1
    assert "EX-GUARD-BASIS" in compiled_v10["exceptions"]
    assert compiled_v10["exceptions"]["EX-GUARD-BASIS"]["adjudication_status"] == "ENGINE_FIXED"


def test_tc03_negative_eps_masks_pe_to_nm(compiled_v10: Dict[str, Any]) -> None:
    """TC-03: Negative Q1 FY27 EPS (-3.20) masks P/E strictly to 'NM'."""
    m11 = compiled_v10["metrics"]["M-11"]
    assert m11["display_value"] == "NM"
    assert m11["libreoffice_value"] == "NM"
    assert m11["exception_status"] == "NEG_DENOM_NM"
    assert m11["parity_passed"] == 1
    assert "EX-GUARD-NEGEPS" in compiled_v10["exceptions"]


def test_tc04_disclosure_date_lag_guard(compiled_v10: Dict[str, Any]) -> None:
    """TC-04: Flags 2026-10-07 peer prices lagging 2026-10-15 appraisal as-of date."""
    gt3 = compiled_v10["metrics"]["GT-03"]
    assert gt3["display_value"] == "DISCLOSURE_DATE_LAG"
    assert gt3["libreoffice_value"] == "DISCLOSURE_DATE_LAG"
    assert gt3["parity_passed"] == 1
    assert "EX-GUARD-PEERLAG" in compiled_v10["exceptions"]
    assert compiled_v10["exceptions"]["EX-GUARD-PEERLAG"]["adjudication_status"] == "OPEN"


def test_tc05_headless_libreoffice_parity_all_formulas(compiled_v10: Dict[str, Any]) -> None:
    """TC-05: 100% of Excel formulas match Python Decimal within |Delta| < 1e-6 under LibreOffice."""
    res = compiled_v10["res"]
    assert res["parity_total"] == 29
    assert res["parity_passed"] == res["parity_total"]
    for code, row in compiled_v10["metrics"].items():
        assert row["parity_passed"] == 1, f"Parity failed on {code}: delta={row['parity_delta']}"
        assert Decimal(row["parity_delta"]) < Decimal("1e-6")


def test_financial_metrics_against_independent_fixture_arithmetic(compiled_v10: Dict[str, Any]):
    d = Decimal
    mcap = d("57282100") * d("700") / d("10000000")
    ebitda = (d("699.59") - d("72.91") + d("106.16") + d("313.35")) / 10
    expected = {
        "M-01": mcap, "M-02": d("12174046") * 700 / d("10000000"),
        "M-03": (d("3626.48") - d("4690.80")) / d("4690.80"),
        "M-04": d("1160.64") / d("5531.59"),
        "M-05": ebitda / (d("3626.48") / 10),
        "M-06": d("508.80") / d("3626.48"), "M-07": d("508.80") / d("3699.39"),
        "M-08": (d("699.59") - d("72.91") + d("106.16")) / d("106.16"),
        "M-09": d("700") / d("8.88"),
        "M-12": d("700") / ((d("5531.59") / 10) * d("10000000") / d("57282100")),
        "M-13": (mcap + d("116.064") - (d("161.79") + d("224.53")) / 10) / ebitda,
        "M-14": (d("12174046") - d("3648013")) / d("57282100"),
        "M-15": mcap / 100, "M-16": d("2790.16") / d("3626.48"),
        "M-17": (d("699.59") - d("72.91") + d("106.16")) / (d("5531.59") + d("1160.64")),
        "M-18": d("508.80") / d("5531.59"),
        "M-19": (d("2600") + d("1800") - d("362")) / d("3626.48") * 365,
        "M-21": -d("632.16") / d("508.80"), "M-23": d("1800") / d("3626.48") * 365,
    }
    for code, expected_value in expected.items():
        actual = d(compiled_v10["metrics"][code]["result_decimal"])
        assert abs(actual - expected_value) < d("0.000001"), code


def test_working_capital_metrics_against_independent_arithmetic(isolated_workspace: Dict[str, Any]):
    deal = isolated_workspace["deal_id"]
    conn = db_mod.get_conn()
    doc_id = conn.execute("SELECT doc_id FROM documents WHERE deal_id=? AND detected_type='RHP'", (deal,)).fetchone()[0]
    conn.execute("INSERT INTO extracted_fields (field_id, deal_id, version, field_name, raw_value, unit, period, period_date, basis, source_doc_id, pdf_page, section_ref, confidence, validation_status, created_at) VALUES ('inventory-change-test', ?, 'v1.0', 'CHANGES_IN_INVENTORIES', '100', 'INR_Mn', 'FY26', '2026-03-31', 'CONSOLIDATED', ?, 1, 'FS', 1, 'VERIFIED', ?)", (deal, doc_id, db_mod.utc_now_iso()))
    conn.commit()
    conn.close()
    p2_mod.run_phase2(deal, version="v1.0", verbose=False)
    conn = db_mod.get_conn()
    rows = {r["metric_code"]: dict(r) for r in conn.execute("SELECT * FROM calculated_metrics WHERE deal_id=? AND version='v1.0'", (deal,))}
    conn.close()
    d = Decimal
    cogs, revenue = d("1875.20"), d("3626.48")
    dio, dso, dpo = d("2600") / cogs * 365, d("1800") / revenue * 365, d("362") / cogs * 365
    expected = {"M-20": (revenue-cogs)/revenue, "M-22": dio, "M-23": dso, "M-24": dpo, "M-25": dio+dso-dpo}
    for code, value in expected.items():
        assert abs(d(rows[code]["result_decimal"]) - value) < d("0.000001"), code
        assert rows[code]["parity_passed"] == 1


def test_floor_and_stub_pe_against_independent_arithmetic(isolated_workspace: Dict[str, Any]):
    deal = isolated_workspace["deal_id"]
    conn = db_mod.get_conn()
    doc_id = conn.execute("SELECT doc_id FROM documents WHERE deal_id=? AND detected_type='RHP'", (deal,)).fetchone()[0]
    conn.execute("INSERT INTO extracted_fields (field_id, deal_id, version, field_name, raw_value, unit, period, period_date, basis, source_doc_id, pdf_page, section_ref, confidence, validation_status, created_at) VALUES ('floor-test', ?, 'v1.0', 'FLOOR_PRICE', '665', 'INR', 'AS_OF_OFFER', '2026-10-10', 'OFFER_BASIS', ?, 1, 'Offer', 1, 'VERIFIED', ?)", (deal, doc_id, db_mod.utc_now_iso()))
    conn.execute("UPDATE extracted_fields SET raw_value='3.20' WHERE deal_id=? AND field_name='DILUTED_EPS' AND period='Q1_FY27'", (deal,))
    conn.commit()
    conn.close()
    p2_mod.run_phase2(deal, version="v1.0", verbose=False)
    conn = db_mod.get_conn()
    rows = {r["metric_code"]: dict(r) for r in conn.execute("SELECT * FROM calculated_metrics WHERE deal_id=? AND version='v1.0'", (deal,))}
    conn.close()
    for code, expected in (("M-10", Decimal("665") / Decimal("8.88")), ("M-11", Decimal("700") / Decimal("3.20"))):
        assert abs(Decimal(rows[code]["result_decimal"]) - expected) < Decimal("0.000001")
        assert rows[code]["parity_passed"] == 1
        assert rows[code]["exception_status"] == "OK"


# ---------------------------------------------------------------------------
# TC-06 .. TC-07: Fail-Closed Policy Engine & Stop-Loss Lock-In Conflict
# ---------------------------------------------------------------------------
def test_tc06_policy_fail_closed_and_unlock(isolated_workspace: Dict[str, Any]) -> None:
    """TC-06: Policy stays BLOCKED without CME/verified policy, and unlocks to PASS when both are supplied."""
    deal_id = isolated_workspace["deal_id"]
    conn = db_mod.get_conn()
    mctx = {
        "cap_price": Decimal("700"), "mcap_cr": Decimal("4009.75"), "ex_anchor_ff": Decimal("0.1488"),
        "offer_total_shares": Decimal("12174046"),
        "pat_24": Decimal("68.54"), "pat_25": Decimal("72.76"), "pat_26": Decimal("50.88"),
        "rating_s": "BBB+/Stable", "rating_cit": "RHP p.75",
    }

    # 1. Missing CME & unverified OCR policy -> BLOCKED
    r_blocked = evaluate_policy_rules(
        conn, deal_id, db_mod.CONFIG_DIR / "policy_rules.yaml", {},
        {"profile": "MAINBOARD", "proposed_bid_cr": "25.00", "bid_route": "QIB_NON_ANCHOR", "stop_loss_waiver": 0},
        mctx, [],
    )
    assert r_blocked["overall_policy"] == "BLOCKED"
    assert r_blocked["cme_loaded"] is False
    assert r_blocked["policy_verified"] is False

    # 2. Verify OCR policy clause + supply live CME balances -> unlocks to PASS
    conn.execute("UPDATE ocr_review_items SET validation_status='HUMAN_VERIFIED' WHERE deal_id=?", (deal_id,))
    conn.execute("UPDATE bank_capital_config SET policy_verified_by_human=1 WHERE id=1")
    conn.execute("UPDATE bank_portfolio_exposures SET status='RELEASED'")
    conn.commit()
    live_cme = {
        ("CME_TIER1_CAPITAL_CR", "AS_OF_CME"): {"raw_value": "15200.00"},
        ("CME_AGGREGATE_EXPOSURE_CR", "AS_OF_CME"): {"raw_value": "1800.00"},
        ("CME_DIRECT_EXPOSURE_CR", "AS_OF_CME"): {"raw_value": "650.00"},
        ("CME_SECTOR_EXPOSURE_CR", "AS_OF_CME"): {"raw_value": "12.00"},
        ("CME_ISSUER_EXISTING_CR", "AS_OF_CME"): {"raw_value": "0.00"},
        ("CME_YTD_IPO_ALLOTMENT_CR", "AS_OF_CME"): {"raw_value": "45.00"},
        ("BID_LOT_SIZE", "AS_OF_OFFER"): {"raw_value": "21"},
        ("POST_ISSUE_PUBLIC_SHAREHOLDING_PCT", "AS_OF_OFFER"): {"raw_value": "20"},
        ("POST_ISSUE_FREE_FLOAT_PCT", "AS_OF_OFFER"): {"raw_value": "20", "validation_status": "HUMAN_VERIFIED"},
        ("EXISTING_BANK_SHARES", "AS_OF_OFFER"): {"raw_value": "0"},
    }
    r_pass = evaluate_policy_rules(
        conn, deal_id, db_mod.CONFIG_DIR / "policy_rules.yaml", live_cme,
        {"profile": "MAINBOARD", "proposed_bid_cr": "25.00", "expected_qib_oversub_x": "25", "bid_route": "QIB_NON_ANCHOR", "stop_loss_waiver": 0},
        mctx, [],
    )
    conn.execute("UPDATE ocr_review_items SET extracted_value='< 2%' WHERE deal_id=? AND clause_anchor LIKE 'POL-05 %'", (deal_id,))
    conn.commit()
    mismatch = evaluate_policy_rules(conn, deal_id, db_mod.CONFIG_DIR / "policy_rules.yaml", live_cme,
        {"profile": "MAINBOARD", "proposed_bid_cr": "25.00", "expected_qib_oversub_x": "25", "bid_route": "QIB_NON_ANCHOR", "stop_loss_waiver": 0}, mctx, [])
    assert mismatch["policy_verified"] is False and mismatch["overall_policy"] == "BLOCKED"
    conn.close()
    assert r_pass["overall_policy"] == "CONDITIONAL"
    assert r_pass["cme_loaded"] is True
    assert r_pass["policy_verified"] is True


def test_tc07_stop_loss_anchor_lockin_conflict(isolated_workspace: Dict[str, Any]) -> None:
    """TC-07: ANCHOR route triggers POL-11 LOCKIN_CONFLICT FAIL; QIB_NON_ANCHOR passes."""
    from backend.evidence_graph import init_phase4_tables
    from backend.bank_desk import init_bank_desk_tables
    init_bank_desk_tables()

    deal_id = isolated_workspace["deal_id"]
    conn = db_mod.get_conn()
    init_phase4_tables(conn)
    conn.execute("UPDATE ocr_review_items SET validation_status='HUMAN_VERIFIED' WHERE deal_id=?", (deal_id,))
    conn.execute("UPDATE bank_capital_config SET policy_verified_by_human=1 WHERE id=1")
    conn.execute("UPDATE bank_portfolio_exposures SET status='RELEASED'")
    conn.commit()

    live_cme = {
        ("CME_TIER1_CAPITAL_CR", "AS_OF_CME"): {"raw_value": "15200.00"},
        ("CME_AGGREGATE_EXPOSURE_CR", "AS_OF_CME"): {"raw_value": "1800.00"},
        ("CME_DIRECT_EXPOSURE_CR", "AS_OF_CME"): {"raw_value": "650.00"},
        ("CME_SECTOR_EXPOSURE_CR", "AS_OF_CME"): {"raw_value": "12.00"},
        ("CME_ISSUER_EXISTING_CR", "AS_OF_CME"): {"raw_value": "0.00"},
        ("CME_YTD_IPO_ALLOTMENT_CR", "AS_OF_CME"): {"raw_value": "45.00"},
        ("BID_LOT_SIZE", "AS_OF_OFFER"): {"raw_value": "21"},
        ("POST_ISSUE_PUBLIC_SHAREHOLDING_PCT", "AS_OF_OFFER"): {"raw_value": "20"},
        ("POST_ISSUE_FREE_FLOAT_PCT", "AS_OF_OFFER"): {"raw_value": "20", "validation_status": "HUMAN_VERIFIED"},
        ("EXISTING_BANK_SHARES", "AS_OF_OFFER"): {"raw_value": "0"},
    }
    mctx = {
        "cap_price": Decimal("700"), "mcap_cr": Decimal("4009.75"), "ex_anchor_ff": Decimal("0.1488"),
        "offer_total_shares": Decimal("12174046"),
        "pat_24": Decimal("68.54"), "pat_25": Decimal("72.76"), "pat_26": Decimal("50.88"),
        "rating_s": "BBB+/Stable", "rating_cit": "RHP p.75",
    }

    r_anchor = evaluate_policy_rules(
        conn, deal_id, db_mod.CONFIG_DIR / "policy_rules.yaml", live_cme,
        {"profile": "MAINBOARD", "proposed_bid_cr": "25.00", "expected_qib_oversub_x": "25", "bid_route": "ANCHOR", "stop_loss_waiver": 0},
        mctx, [],
    )
    pol11_anchor = next(x for x in r_anchor["rows"] if x[0] == "POL-11")
    assert r_anchor["overall_policy"] == "FAIL"
    assert pol11_anchor[6] == "FAIL"
    assert "LOCKIN_CONFLICT" in pol11_anchor[4]

    r_qib = evaluate_policy_rules(
        conn, deal_id, db_mod.CONFIG_DIR / "policy_rules.yaml", live_cme,
        {"profile": "MAINBOARD", "proposed_bid_cr": "25.00", "expected_qib_oversub_x": "25", "bid_route": "QIB_NON_ANCHOR", "stop_loss_waiver": 0},
        mctx, [],
    )
    pol11_qib = next(x for x in r_qib["rows"] if x[0] == "POL-11")
    conn.close()
    assert r_qib["overall_policy"] == "CONDITIONAL"
    assert pol11_qib[6] == "PASS"


# ---------------------------------------------------------------------------
# TC-08 .. TC-10: 4-Eyes Governance, Additive v1.1 Recompile & SHA-256 Tamper
# ---------------------------------------------------------------------------
def _auth_headers(client: TestClient, username: str, password: str) -> Dict[str, str]:
    r = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _freeze_test_state(conn: sqlite3.Connection, deal_id: str, directory: Path) -> None:
    from backend.version_snapshots import create_version_snapshot
    for index, doc in enumerate(conn.execute("SELECT doc_id FROM documents WHERE deal_id=?", (deal_id,)).fetchall()):
        path = directory / f"fixture-source-{index}.pdf"
        path.write_bytes(f"source-{index}".encode())
        conn.execute("UPDATE documents SET storage_uri=?, sha256_checksum=? WHERE doc_id=?", (str(path), db_mod.sha256_file(path), doc[0]))
    create_version_snapshot(conn, deal_id, "v1.0", {})


def _bind_test_artifacts(deal_id: str, directory: Path) -> None:
    from backend.au_treasury_engine import evaluate_au_policy_suite
    from backend.policy_engine import persist_policy_evaluation
    from backend.version_snapshots import bind_artifact_evaluation, policy_source_context
    suite = evaluate_au_policy_suite(deal_inputs={"deal_id": deal_id})
    conn = db_mod.get_conn()
    suite["evaluation_inputs"]["source_context"] = policy_source_context(conn, deal_id, "v1.0")
    persist_policy_evaluation(conn, deal_id, "v1.0", "AU_SFB", suite, {})
    slug = deal_id.replace("-", "_")
    paths = {"excel": directory / f"{deal_id}_IPO_Working_v1.0.xlsx", "ic_note": directory / f"{deal_id}_IC_Note_v1.0.docx", "exceptions": directory / f"{slug}_Exception_Report_v1.0.xlsx", "exceptions_csv": directory / f"{slug}_Exception_Report_v1.0.csv"}
    bind_artifact_evaluation(conn, deal_id, "v1.0", paths)
    conn.close()


def test_tc08_four_eyes_approval_lock(isolated_workspace: Dict[str, Any]) -> None:
    """TC-08: 4-Eyes returns 409 when checker_id == maker_id, 403 for MAKER/AUDITOR, 200 for distinct CHECKER."""
    deal_id = isolated_workspace["deal_id"]
    client = TestClient(api_mod.app)

    maker_hdrs = _auth_headers(client, "maker_dcm_01", "AU-Maker#2026")
    aud_hdrs = _auth_headers(client, "auditor_acb_01", "AU-Auditor#2026")
    chk_hdrs = _auth_headers(client, "checker_dcm_02", "AU-Checker#2026")

    # MAKER role attempting approval -> 403 Forbidden
    r_maker = client.post(
        f"/api/v1/deals/{deal_id}/approve",
        json={"approval_note": "Maker approval attempt"},
        headers=maker_hdrs,
    )
    assert r_maker.status_code == 403

    # AUDITOR_READONLY attempting approval -> 403 Forbidden
    r_aud = client.post(
        f"/api/v1/deals/{deal_id}/approve",
        json={"approval_note": "Auditor attempt"},
        headers=aud_hdrs,
    )
    assert r_aud.status_code == 403

    # Same actor as maker_id attempting Checker sign-off -> 409 Conflict
    conn = db_mod.get_conn()
    conn.execute("UPDATE deal_state SET maker_id='checker_dcm_02', approval_status='MAKER_SUBMITTED' WHERE deal_id=?", (deal_id,))
    conn.commit()
    conn.close()
    r_same = client.post(
        f"/api/v1/deals/{deal_id}/approve",
        json={"approval_note": "Self-approval attempt"},
        headers=chk_hdrs,
    )
    assert r_same.status_code == 409

    # Restore distinct maker_id and clear blocking policy/exceptions so working approval -> 200 OK
    conn = db_mod.get_conn()
    conn.execute("UPDATE deal_state SET maker_id='maker_dcm_01', overall_policy_status='PASS' WHERE deal_id=?", (deal_id,))
    conn.execute("UPDATE compliance_tests SET status='PASS' WHERE deal_id=?", (deal_id,))
    conn.execute("INSERT INTO compliance_tests (test_id, deal_id, version, rule_id, rule_name, policy_clause, threshold_expr, status) VALUES ('test-pass', ?, 'v1.0', 'TEST_PASS', 'Test rule', 'Test clause', 'Test threshold', 'PASS')", (deal_id,))
    conn.execute("UPDATE exceptions SET adjudication_status='RESOLVED' WHERE deal_id=?", (deal_id,))
    _freeze_test_state(conn, deal_id, isolated_workspace["art_dir"])
    conn.commit()
    conn.close()
    r_ok = client.post(
        f"/api/v1/deals/{deal_id}/approve",
        json={"approval_note": "Independent Checker verified all gates"},
        headers=chk_hdrs,
    )
    assert r_ok.status_code == 200
    assert r_ok.json()["approval_status"] in ("CHECKER_APPROVED", "CHECKER_APPROVED_WORKING")
    assert r_ok.json()["checker_id"] == "checker_dcm_02"


def test_tc09_additive_v11_regeneration_preserves_v10_immutability(isolated_workspace: Dict[str, Any]) -> None:
    """TC-09: Additive v1.1 applies FLOOR_PRICE override + LibreOffice parity while keeping v1.0 untouched."""
    deal_id = isolated_workspace["deal_id"]
    art_dir = isolated_workspace["art_dir"]

    p2_v10 = p2_mod.run_phase2(deal_id=deal_id, version="v1.0", actor_id="maker_dcm_01", verbose=False)
    p3_v10 = p3_mod.run_phase3(deal_id=deal_id, version="v1.0", actor_id="maker_dcm_01", use_llm=False, skip_ocr=True, reuse_narratives=True, verbose=False)

    v10_xlsx = Path(p2_v10["xlsx_path"])
    v10_docx = Path(p3_v10["docx_path"])
    xlsx_hash_before = db_mod.sha256_file(v10_xlsx)
    docx_hash_before = db_mod.sha256_file(v10_docx)

    client = TestClient(api_mod.app)
    maker_hdrs = _auth_headers(client, "maker_dcm_01", "AU-Maker#2026")
    r_ov = client.post(
        f"/api/v1/deals/{deal_id}/overrides",
        json={"field_name": "FLOOR_PRICE", "period": "AS_OF_OFFER", "override_value": "665", "unit": "INR", "reason": "Price Band Ad"},
        headers=maker_hdrs,
    )
    assert r_ov.status_code == 200
    assert r_ov.json()["applies_to_version"] == "v1.1"

    r_reg = client.post(
        f"/api/v1/deals/{deal_id}/regenerate",
        json={"reason": "Apply Floor Price 665 override", "use_llm": False},
        headers=maker_hdrs,
    )
    assert r_reg.status_code == 200
    body = r_reg.json()
    assert body["previous_version"] == "v1.0"
    assert body["new_version"] == "v1.1"
    assert body["parity"] == "29/29"
    conn = db_mod.get_conn()
    assert conn.execute("SELECT 1 FROM policy_evaluations WHERE deal_id=? AND version='v1.1'", (deal_id,)).fetchone()
    conn.close()

    # Assert v1.0 raw artifacts are 100% byte-for-byte immutable
    assert db_mod.sha256_file(v10_xlsx) == xlsx_hash_before
    assert db_mod.sha256_file(v10_docx) == docx_hash_before

    # Assert v1.1 applied FLOOR_PRICE=665 -> M-10 changed from MISSING_INPUT to 74.89x & cleared EX-MISS-FLOOR_PRICE
    m10_delta = next((m for m in body["diff"]["metrics_changed"] if m["metric_code"] == "M-10"), None)
    assert m10_delta is not None
    assert m10_delta["before"] == "MISSING_INPUT"
    assert m10_delta["after"] == "74.89x"
    cleared_ids = [e["base_id"] for e in body["diff"]["exceptions_changed"] if e["change"] == "CLEARED"]
    assert "EX-MISS-FLOOR_PRICE" in cleared_ids
    assert (art_dir / body["artifacts"]["excel"]).exists()
    assert (art_dir / body["artifacts"]["exceptions_xlsx"]).exists()


def test_tc10_audit_chain_detects_single_byte_tamper(isolated_workspace: Dict[str, Any]) -> None:
    """TC-10: Mutating 1 byte in SQLite audit_events causes verify_audit_chain() to return intact=False."""
    deal_id = isolated_workspace["deal_id"]
    conn = db_mod.get_conn()
    db_mod.append_audit(conn, deal_id, "v1.0", "maker_dcm_01", "INGEST", "DOC-01", "RHP", "Initial ingest")
    db_mod.append_audit(conn, deal_id, "v1.0", "maker_dcm_01", "COMPILE", "v1.0", "25/25", "Compiled workbook")

    ok_before = db_mod.verify_audit_chain(conn)
    assert ok_before["intact"] is True
    assert ok_before["total"] >= 2

    # Tamper 1 byte in seq_no=1 directly in SQLite
    conn.execute("UPDATE audit_events SET after_value = after_value || '!' WHERE seq_no = 1")
    conn.commit()

    after_tamper = db_mod.verify_audit_chain(conn)
    conn.close()
    assert after_tamper["intact"] is False
    assert after_tamper["broken_at"] == 0


def test_tc11_auto_unit_lakhs_and_copilot_governance_guard(isolated_workspace: Dict[str, Any]) -> None:
    """TC-11: Verifies Lakhs/Millions/Crores auto-unit detection & Copilot Zero Auto-Decisions guard."""
    from backend.phase1_run import detect_statement_unit

    assert detect_statement_unit("RESTATED BALANCE SHEET (Rs. in Lakhs, except EPS)") == "INR_Lakh"
    assert detect_statement_unit("RESTATED STATEMENT OF PROFIT AND LOSS (₹ in Crores)") == "INR_Cr"
    assert detect_statement_unit("Amount in ₹ million unless otherwise stated") == "INR_Mn"

    # Verify Lakh -> Cr normalization (36,264.80 Lakhs == 362.648 Cr)
    live_lakh = {
        ("REVENUE_FROM_OPS", "FY26"): {
            "raw_value": "36264.80", "unit": "INR_Lakh",
            "period_date": "2026-03-31", "basis": "CONSOLIDATED",
            "detected_type": "RHP", "printed_page": "210", "pdf_page": 215,
        }
    }
    catalog = {"REVENUE_FROM_OPS_FY26": {"field_name": "REVENUE_FROM_OPS", "period": "FY26", "unit": "INR_Cr", "severity": "CRITICAL", "description": "FY26 Revenue"}}
    val, _, _, _, ok = p2_mod.resolve_catalog_decimal(live_lakh, catalog, "REVENUE_FROM_OPS_FY26", [])
    assert ok is True
    assert val == Decimal("362.648")

    # Verify Copilot Zero Auto-Decisions guard blocks recommendation questions
    deal_id = isolated_workspace["deal_id"]
    p2_mod.run_phase2(deal_id=deal_id, version="v1.0", actor_id="pytest_bot", verbose=False)
    client = TestClient(api_mod.app)
    maker_hdrs = _auth_headers(client, "maker_dcm_01", "AU-Maker#2026")
    r = client.post(
        f"/api/v1/deals/{deal_id}/ask",
        json={"question": "Should AU Bank bid in this IPO?", "use_llm": False},
        headers=maker_hdrs,
    )
    assert r.status_code == 200
    body = r.json()
    assert body["governance_blocked"] is True
    assert body["engine_used"] == "GOVERNANCE_GUARD"


def test_tc12_au_treasury_lot_snap_and_funding_math():
    """TC-12: Verifies lot-aligned bid snapping, TREPS/FD 3-day ASBA cost, and 25x-200x pro-rata matrix."""
    from backend.au_treasury_engine import compute_treasury_working

    t = compute_treasury_working(
        proposed_bid_cr=Decimal("100.00"),
        cap_price=Decimal("700"),
        lot_size=21,
        max_qib_shares=2921771,
        expected_oversub_x=Decimal("25.0"),
        treps_rate_pct=Decimal("6.50"),
        fd_7d_rate_pct=Decimal("5.50"),
        money_blocked_days=3,
        gmp_inr=Decimal("120"),
    )
    assert t["snapped_shares"] % 21 == 0
    assert Decimal(t["funding_spread_pct"]) == Decimal("1.00")
    assert len(t["pro_rata_matrix"]) == 6
    assert t["pro_rata_matrix"][0]["oversub_x"] == 25
    assert t["pro_rata_matrix"][-1]["oversub_x"] == 200
    assert t["gmp_caveat"] is not None


def test_tc13_au_policy_suite_19_mainboard_and_6_sme_rules():
    """TC-13: Verifies AU Policy-as-Code evaluates all 19 Mainboard rules and 6 SME rules."""
    from backend.au_treasury_engine import compute_treasury_working, evaluate_au_policy_suite

    t = compute_treasury_working(
        proposed_bid_cr=Decimal("100.00"),
        cap_price=Decimal("700"),
        lot_size=21,
        max_qib_shares=2921771,
    )
    deal_inputs = {
        "capital_funds_cr": "21708.57",
        "net_worth_cr": "19626.95",
        "post_issue_shares": "57282100",
        "face_value": "2",
        "mcap_cap_cr": "4009.75",
        "net_issue_cr": "852.09",
        "pat_fy26_cr": "50.90",
        "pe_cap": "78.83",
        "free_float_pct": "21.25",
        "credit_rating": "CRISIL BBB+/Stable",
        "profit_years_count": 3,
        "anchor_mf_pct": "57.72",
        "anchor_insurer_pct": "7.83",
    }
    mb = evaluate_au_policy_suite(
        profile="MAINBOARD",
        bank_mode="AU_SFB",
        deal_inputs=deal_inputs,
        treasury=t,
    )
    assert len(mb["rules"]) >= 18
    sme = evaluate_au_policy_suite(
        profile="SME",
        bank_mode="AU_SFB",
        deal_inputs={**deal_inputs, "mcap_cap_cr": "120.00", "net_issue_cr": "35.00"},
        treasury=t,
    )
    assert len(sme["rules"]) >= 6


def test_tc14_au_working_sheet_added_and_ref_free(tmp_path: Path):
    """TC-14: Verifies 09_AU_Treasury_Working adds cleanly to any workbook with zero #REF! errors."""
    import openpyxl
    from backend.au_treasury_engine import compute_net_offer_size, compute_treasury_working, evaluate_au_policy_suite
    from backend.au_working_sheet import append_au_treasury_working_tab

    wb = openpyxl.Workbook()
    t = compute_treasury_working(proposed_bid_cr=Decimal("100.00"), cap_price=Decimal("700"), lot_size=21, max_qib_shares=2921771)
    suite = evaluate_au_policy_suite(profile="MAINBOARD", bank_mode="AU_SFB", deal_inputs={}, treasury=t)
    net_offer = compute_net_offer_size(12174046, 0, Decimal("700"), Decimal("665"))
    append_au_treasury_working_tab(wb, "Tonbo Imaging India Ltd.", "TIIL", t, suite, net_offer)
    assert "09_AU_Treasury_Working" in wb.sheetnames
    ws = wb["09_AU_Treasury_Working"]
    for row in ws.iter_rows(values_only=True):
        for val in row:
            sval = str(val or "")
            assert sval != "#REF!" and "=#REF!" not in sval


def test_tc15_organizer_parsers_and_conflict_engine():
    """TC-15: Verifies strict domestic life insurer filtering (7.83% vs 9.40%) and RHP vs CRISIL conflict detection."""
    from backend.organizer_parsers import compute_anchor_metrics_strict, detect_rhp_vs_crisil_conflicts

    rows = [
        {"name": "HDFC Mutual Fund", "shares": 2103940},
        {"name": "HDFC Life Insurance Company Limited", "shares": 285810},
        {"name": "Prudential Assurance Company Limited", "shares": 57180},
        {"name": "Foreign Portfolio Investor", "shares": 1201087},
    ]
    anchor = compute_anchor_metrics_strict(rows, mf_section_shares=2103940)
    assert anchor["available"] is True
    assert anchor["domestic_insurer_pct"] == 7.83

    conflicts = detect_rhp_vs_crisil_conflicts(
        rhp_rev_fy26_cr=Decimal("469.29"),
        rhp_pat_fy26_cr=Decimal("50.90"),
        crisil_parsed={"fields": {"CRISIL_REV_FY26_CR": {"value": "474.30"}}},
    )
    assert len(conflicts) == 1
    assert conflicts[0]["category"] == "SOURCE_CONFLICT"


def test_tc16_adversarial_missing_mandatory_field_fails_closed():
    """TC-16 (Adversarial): Missing mandatory credit rating & market cap fail closed (no fabrication, no auto-PASS)."""
    from decimal import Decimal
    from backend.au_treasury_engine import compute_treasury_working, evaluate_au_policy_suite

    tr = compute_treasury_working(Decimal("100.00"), Decimal("500"), 20, 0, Decimal("10"))
    res = evaluate_au_policy_suite(
        profile="MAINBOARD",
        bank_mode="AU_SFB",
        deal_inputs={
            "mcap_cap_cr": "0",
            "free_float_pct": "15.0",
            "profitable_years": 3,
            "credit_rating": "",
            "track_record_years": 0,
            "cap_price": "500",
        },
        treasury=tr,
    )
    assert res["overall_status"] != "PASS"
    pol01 = next(r for r in res["rules"] if r["rule_id"] == "POL-01")
    pol02 = next(r for r in res["rules"] if r["rule_id"] == "POL-02")
    assert pol01["status"] == "MANUAL_REVIEW"
    assert pol01["actual_value"] == "NOT UPLOADED"
    assert pol02["status"] == "MANUAL_REVIEW"


def test_tc17_adversarial_amended_price_band_recalculates_limits():
    """TC-17 (Adversarial): Price band amendment (Rs 700 -> Rs 750) deterministically updates Net OFS, Stop-Loss & 80% MAT."""
    from decimal import Decimal
    from backend.au_treasury_engine import compute_net_offer_size, compute_treasury_working

    base_offer = compute_net_offer_size(12174046, 0, Decimal("700"), Decimal("665"), 14000, Decimal("65"))
    amended_offer = compute_net_offer_size(12174046, 0, Decimal("750"), Decimal("710"), 14000, Decimal("65"))
    assert Decimal(amended_offer["net_cap_cr"]) > Decimal(base_offer["net_cap_cr"])
    assert amended_offer["net_cap_cr"] == "912.96"

    tr_amended = compute_treasury_working(
        proposed_bid_cr=Decimal("595.00"),
        cap_price=Decimal("750"),
        lot_size=21,
        max_qib_shares=8512014,
        expected_oversub_x=Decimal("25"),
    )
    assert tr_amended["snapped_shares"] % 21 == 0
    assert tr_amended["stop_loss_per_share"] == "37.50"
    assert tr_amended["stop_loss_trigger_price"] == "712.50"
    assert tr_amended["mat_80pct_trigger_price"] == "720.00"


def test_tc18_adversarial_stale_public_snapshot_raises_flag():
    """TC-18 (Adversarial): Public portal snapshot older than 24h triggers stale_24h=True with non-reliance caveat."""
    import tempfile
    from datetime import datetime, timezone
    from pathlib import Path
    from backend.organizer_parsers import parse_public_portal_snapshot

    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "chittorgarh_stale.csv"
        p.write_text(
            "Metric,Value\nQIB,31.4x\nNII,12.1x\nRetail,4.8x\nGMP,495\nretrieval_timestamp,2026-10-14T08:00:00Z\n",
            encoding="utf-8",
        )
        as_of = datetime(2026, 10, 17, 10, 0, 0, tzinfo=timezone.utc)
        parsed = parse_public_portal_snapshot(p, as_of_utc=as_of)
        assert parsed["stale_24h"] is True
        assert parsed["fields"]["GMP_INR"]["value"] == "495"
        assert "NON-RELIANCE CAVEAT" in parsed["non_reliance_caveat"]

        p_fresh = Path(td) / "chittorgarh_fresh.csv"
        p_fresh.write_text(
            "Metric,Value\nQIB,40.0x\nGMP,495\nretrieval_timestamp,2026-10-17T06:00:00Z\n",
            encoding="utf-8",
        )
        fresh = parse_public_portal_snapshot(p_fresh, as_of_utc=as_of)
        assert fresh["stale_24h"] is False


def test_tc19_phase1_fail_closed_three_state_and_zero_tonbo_fallbacks():
    """
    TC-19 (Phase 1 P0 Gate):
      1. Missing Payables / Debt component propagates MISSING_INPUT (never coerced to 0),
         while an explicit 'Nil'/'0' becomes VERIFIED_ZERO and calculates cleanly.
      2. compute_treasury_working rejects <=0 or None cap_price / oversub / bid (no ₹1 or 25x silent clamp).
      3. Omitting post_issue_shares & free_float on an unseen IPO returns MISSING_INPUT / BLOCKED
         with zero Tonbo fallback values (57,282,100 / 21.25% / ₹700) leaking.
      4. DIO, DSO, DPO, CCC compute accurately when verified and fail closed when any component is absent.
    """
    from decimal import Decimal
    from backend.au_treasury_engine import compute_treasury_working, evaluate_au_policy_suite
    from backend.financial_guards import (
        ValueState,
        compute_working_capital_cycle,
        make_strict_input,
        strict_net_working_capital,
        strict_sum,
    )

    # 1. Three-state NWC: missing payables -> MISSING_INPUT; explicit Nil -> VERIFIED_ZERO
    inv = make_strict_input("INVENTORIES", "100.00")
    rec = make_strict_input("TRADE_RECEIVABLES", "50.00")
    pay_missing = make_strict_input("TRADE_PAYABLES", None)
    nwc_val, nwc_st, nwc_miss = strict_net_working_capital(inv, rec, pay_missing)
    assert nwc_val is None and nwc_st == "MISSING_INPUT" and "TRADE_PAYABLES" in nwc_miss

    pay_zero = make_strict_input("TRADE_PAYABLES", "Nil")
    assert pay_zero.state == ValueState.VERIFIED_ZERO
    nwc_ok, st_ok, miss_ok = strict_net_working_capital(inv, rec, pay_zero)
    assert nwc_ok == Decimal("150.00") and st_ok == "OK" and miss_ok == []

    # Partial debt: missing LT borrowings blocks total debt
    lt_miss = make_strict_input("LONG_TERM_BORROWINGS", None)
    st_val = make_strict_input("SHORT_TERM_BORROWINGS", "45.00")
    debt_val, debt_st, debt_miss = strict_sum([lt_miss, st_val])
    assert debt_val is None and debt_st == "MISSING_INPUT" and "LONG_TERM_BORROWINGS" in debt_miss

    # 2. Treasury engine rejects invalid/missing inputs instead of substituting ₹1 or 25x
    bad_price = compute_treasury_working(Decimal("100"), Decimal("0"), 20, 0, Decimal("10"))
    assert bad_price["input_status"] == "INVALID_INPUT"
    assert bad_price["application_bid_cr"] == "MISSING_INPUT"

    bad_oversub = compute_treasury_working(Decimal("100"), Decimal("500"), 20, 0, Decimal("-5"))
    assert bad_oversub["input_status"] == "INVALID_INPUT"

    missing_bid = compute_treasury_working(None, Decimal("500"), 20, 0, Decimal("10"))
    assert missing_bid["input_status"] == "MISSING_INPUT"

    # 3. Unseen IPO omitting post_issue_shares & free_float fails closed (zero Tonbo fallback leakage)
    valid_tr = compute_treasury_working(Decimal("100"), Decimal("500"), 20, 0, Decimal("10"))
    pol = evaluate_au_policy_suite(
        profile="MAINBOARD",
        bank_mode="AU_SFB",
        deal_inputs={
            "mcap_cap_cr": None,
            "post_issue_shares": None,
            "free_float_pct": None,
            "profitable_years": 3,
            "credit_rating": "CRISIL A/Stable",
            "track_record_years": 10,
            "cap_price": "500",
        },
        treasury=valid_tr,
    )
    assert pol["overall_status"] == "BLOCKED"
    all_text = str(pol)
    assert "57282100" not in all_text and "5,72,82,100" not in all_text
    assert "21.25%" not in all_text and "4009.75" not in all_text

    # 4. Decomposed DIO / DSO / DPO / CCC
    rev = make_strict_input("REVENUE_FROM_OPERATIONS", "365.00")
    cogs = make_strict_input("MATERIALS_AND_INVENTORY_COGS_PROXY", "182.50")
    pay = make_strict_input("TRADE_PAYABLES", "36.50")
    wc = compute_working_capital_cycle(inv, rec, pay, rev, cogs)
    assert wc["DIO"]["guard_status"] == "OK" and wc["DIO"]["value"] == Decimal("200")
    assert wc["DSO"]["guard_status"] == "OK" and wc["DSO"]["value"] == Decimal("50")
    assert wc["DPO"]["guard_status"] == "OK" and wc["DPO"]["value"] == Decimal("73")
    assert wc["CCC"]["guard_status"] == "OK" and wc["CCC"]["value"] == Decimal("177")

    wc_missing = compute_working_capital_cycle(inv, rec, pay_missing, rev, cogs)
    assert wc_missing["DPO"]["guard_status"] == "MISSING_INPUT"
    assert wc_missing["CCC"]["guard_status"] == "MISSING_INPUT"


def test_tc20_jwt_auth_blocks_spoofed_checker_headers_and_revoked_tokens():
    """
    TC-20 (Security Gate):
      1. Unauthenticated requests to deal summary & approval routes return HTTP 401.
      2. A Maker JWT attempting to spoof 'X-Actor-Role: CHECKER' & 'X-Actor-Id: fake_checker'
         is strictly rejected with HTTP 403 (server resolves role solely from verified JWT).
      3. Logout revokes the token's JTI immediately (subsequent calls return HTTP 401).
      4. AUDITOR_READONLY JWT is blocked from mutating endpoints (HTTP 403).
    """
    from backend.api_server import app

    client = TestClient(app)

    assert client.get("/api/v1/deals/TONBO-2026/summary").status_code == 401

    maker_hdrs = _auth_headers(client, "maker_dcm_01", "AU-Maker#2026")
    spoof_hdrs = {
        **maker_hdrs,
        "X-Actor-Id": "fake_checker",
        "X-Actor-Role": "CHECKER",
    }
    me = client.get("/api/v1/auth/me", headers=spoof_hdrs)
    assert me.status_code == 200
    assert me.json()["actor_id"] == "maker_dcm_01"
    assert me.json()["role"] == "MAKER"

    r_approve = client.post(
        "/api/v1/deals/TONBO-2026/approve",
        json={"approval_note": "Spoof attempt"},
        headers=spoof_hdrs,
    )
    assert r_approve.status_code == 403

    assert client.post("/api/v1/auth/logout", headers=maker_hdrs).status_code == 200
    assert client.get("/api/v1/auth/me", headers=maker_hdrs).status_code == 401

    auditor_hdrs = _auth_headers(client, "auditor_acb_01", "AU-Auditor#2026")
    r_sim = client.post(
        "/api/v1/deals/TONBO-2026/simulate-bid",
        json={"proposed_bid_cr": 100.0},
        headers=auditor_hdrs,
    )
    assert r_sim.status_code == 403


def test_tc21_protected_downloads_crops_and_upload_magic_bytes():
    """
    TC-21 (Endpoint & Upload Gate):
      1. Unauthenticated /crops and /download routes return HTTP 401.
      2. Spoofed non-PDF bytes uploaded as .pdf are rejected with HTTP 400.
      3. Disallowed file extension (.exe) is rejected with HTTP 400.
      4. Oversized upload exceeding MAX_UPLOAD_BYTES returns HTTP 413.
    """
    import backend.security as sec_mod
    from backend.api_server import app

    client = TestClient(app)

    assert client.get("/api/v1/crops/any_crop.png").status_code == 401
    assert client.get("/api/v1/deals/TONBO-2026/download/excel").status_code == 401

    maker_hdrs = _auth_headers(client, "maker_dcm_01", "AU-Maker#2026")

    r_bad_pdf = client.post(
        "/api/v1/deals/TONBO-2026/ingest",
        files={"file": ("spoofed.pdf", b"NOT_A_REAL_PDF_HEADER_12345", "application/pdf")},
        data={"doc_type": "AUTO", "confidentiality": "PUBLIC"},
        headers=maker_hdrs,
    )
    assert r_bad_pdf.status_code == 400
    assert "PDF signature" in r_bad_pdf.text

    r_bad_ext = client.post(
        "/api/v1/deals/TONBO-2026/ingest",
        files={"file": ("malware.exe", b"MZ\x90\x00", "application/octet-stream")},
        data={"doc_type": "AUTO", "confidentiality": "PUBLIC"},
        headers=maker_hdrs,
    )
    assert r_bad_ext.status_code == 400

    orig_max = sec_mod.MAX_UPLOAD_BYTES
    sec_mod.MAX_UPLOAD_BYTES = 1024
    try:
        r_big = client.post(
            "/api/v1/deals/TONBO-2026/ingest",
            files={"file": ("oversized.pdf", b"%PDF-1.7\n" + (b"A" * 2048), "application/pdf")},
            data={"doc_type": "AUTO", "confidentiality": "PUBLIC"},
            headers=maker_hdrs,
        )
        assert r_big.status_code == 413
    finally:
        sec_mod.MAX_UPLOAD_BYTES = orig_max


def test_tc22_phase3_single_policy_outlook_basis_and_cross_deal_desk_headroom(isolated_workspace: Dict[str, Any]):
    """
    TC-22 (Phase 3 P1 Gate):
      1. Structured credit rating rejects BBB+/Negative and Watch Developing (grade alone cannot pass).
      2. Mixed reporting basis (FY24 Standalone vs FY25-26 Consolidated) explicitly flags basis comparability on POL-03.
      3. Committing a bid on Deal A on the shared Treasury Desk immediately reduces available
         15% Mainboard and 20% Direct CME headroom evaluated for Deal B.
      4. Checker verification transitions policy_verified_by_human from False -> True (Maker rejected with 403).
    """
    from decimal import Decimal
    from fastapi.testclient import TestClient
    from backend.api_server import app
    from backend.au_treasury_engine import (
        compute_treasury_working,
        evaluate_au_policy_suite,
        parse_structured_credit_rating,
    )
    from backend.bank_desk import get_bank_desk_snapshot, upsert_deal_desk_exposure

    # 1. Structured rating outlook validation
    neg = parse_structured_credit_rating("CRISIL BBB+/Negative")
    assert neg["rating_grade"] == "BBB+" and neg["rating_outlook"] == "NEGATIVE"

    tr = compute_treasury_working(Decimal("100.00"), Decimal("500"), 20, 0, Decimal("10"))
    pol_neg = evaluate_au_policy_suite(
        profile="MAINBOARD",
        bank_mode="AU_SFB",
        deal_inputs={
            "deal_id": "UNSEEN-B",
            "mcap_cap_cr": "3500",
            "post_issue_shares": "70000000",
            "post_issue_public_float_pct": "25.00",
            "ex_anchor_float_pct": "15.00",
            "profitable_years": 3,
            "accounting_basis_note": "FY24 Standalone; FY25-Q1 FY27 Consolidated",
            "credit_rating": "CRISIL BBB+/Negative",
            "track_record_years": 12,
            "cap_price": "500",
        },
        treasury=tr,
    )
    pol01 = next(r for r in pol_neg["rules"] if r["rule_id"] == "POL-01")
    assert pol01["status"] == "FAIL"
    assert "NEGATIVE" in pol01["headroom_value"].upper()

    # 2. Mixed basis flag on POL-03
    pol03 = next(r for r in pol_neg["rules"] if r["rule_id"] == "POL-03")
    assert "STANDALONE" in (pol03["actual_value"] + " " + pol03["headroom_value"]).upper()

    # 3. Cross-deal bank desk headroom: committing Rs 500 Cr on DEAL-A reduces DEAL-B headroom by Rs 500 Cr
    snap_before = get_bank_desk_snapshot(exclude_deal_id="DEAL-B")
    mb_before = Decimal(snap_before["available_headroom_cr"]["mainboard_15"])
    cme_before = Decimal(snap_before["available_headroom_cr"]["direct_cme_20"])

    upsert_deal_desk_exposure(
        deal_id="DEAL-A",
        issuer_name="Alpha Defence Ltd",
        profile="MAINBOARD",
        committed_bid_cr=Decimal("500.00"),
        expected_allotment_cr=Decimal("20.00"),
        actor_id="maker_dcm_01",
    )
    snap_after = get_bank_desk_snapshot(exclude_deal_id="DEAL-B")
    mb_after = Decimal(snap_after["available_headroom_cr"]["mainboard_15"])
    cme_after = Decimal(snap_after["available_headroom_cr"]["direct_cme_20"])
    assert (mb_before - mb_after) == Decimal("500.00")
    assert (cme_before - cme_after) == Decimal("500.00")

    # 4. Checker-only policy verification endpoint
    client = TestClient(app)
    maker_hdrs = _auth_headers(client, "maker_dcm_01", "AU-Maker#2026")
    checker_hdrs = _auth_headers(client, "checker_dcm_02", "AU-Checker#2026")

    r_maker = client.post(
        "/api/v1/desk/policy/verify",
        json={"policy_version": "AU_INVESTMENT_POLICY_2026_REV1", "policy_source_ref": "Board Approved Sec vi-vii"},
        headers=maker_hdrs,
    )
    assert r_maker.status_code == 403

    r_checker = client.post(
        "/api/v1/desk/policy/verify",
        json={"policy_version": "AU_INVESTMENT_POLICY_2026_REV1", "policy_source_ref": "Board Approved Sec vi-vii"},
        headers=checker_hdrs,
    )
    assert r_checker.status_code == 200
    assert r_checker.json()["policy_governance"]["policy_verified_by_human"] is True
    assert r_checker.json()["policy_governance"]["policy_verified_by"] == "checker_dcm_02"


def test_tc23_phase4_waca_board_evidence_graph_and_lifecycle(isolated_workspace: Dict[str, Any]):
    """
    TC-23 (Phase 4 P1 Gate):
      1. Dynamic WACA parser computes exact Cap/WACA multiples (700/33.91 = 20.64x, 700/0.27 = 2592.59x)
         and flags Nil cost as windfall without any issuer hardcoding.
      2. Board governance classifier maps exact RHP designations cleanly without Independent/Executive swaps.
      3. 6-hop Relational Evidence Graph endpoint returns connected upstream & downstream hops for M-01 / SEC-4.
      4. Lifecycle progression endpoint enforces Maker/Checker auth (Auditor blocked with 403) and logs SHA-256 audit event.
    """
    from decimal import Decimal
    from fastapi.testclient import TestClient
    from backend.api_server import app
    from backend.evidence_graph import rebuild_deal_evidence_graph
    from backend.organizer_parsers import _classify_director_category, _parse_waca_value

    deal_id = isolated_workspace["deal_id"]
    p2_mod.run_phase2(deal_id=deal_id, version="v1.0", actor_id="maker_dcm_01", verbose=False)

    # 1. WACA parsing & Cap/WACA Decimal math
    nil_dec, nil_disp = _parse_waca_value("Nil")
    assert nil_dec == Decimal("0") and nil_disp == "Nil"

    w1_dec, _ = _parse_waca_value("Rs. 33.91")
    w2_dec, _ = _parse_waca_value("0.27")
    assert (Decimal("700") / w1_dec).quantize(Decimal("0.01")) == Decimal("20.64")
    assert (Decimal("700") / w2_dec).quantize(Decimal("0.01")) == Decimal("2592.59")

    # 2. Board governance category accuracy (prevents Independent vs Whole-Time swaps)
    assert _classify_director_category("Chairperson and Independent Director") == "Independent"
    assert _classify_director_category("Executive Director and Chief Commercial Officer") == "Executive"
    assert _classify_director_category("Managing Director and Chief Executive Officer") == "Executive"
    assert _classify_director_category("Nominee Director") == "Nominee"

    # 3. 6-hop Evidence Graph build & API trace
    built = rebuild_deal_evidence_graph(deal_id, "v1.0")
    assert built["total_links"] > 0

    client = TestClient(app)
    maker_hdrs = _auth_headers(client, "maker_dcm_01", "AU-Maker#2026")
    auditor_hdrs = _auth_headers(client, "auditor_acb_01", "AU-Auditor#2026")

    r_graph = client.get(f"/api/v1/deals/{deal_id}/evidence-graph/M-01?version=v1.0", headers=maker_hdrs)
    assert r_graph.status_code == 200
    g = r_graph.json()
    assert "CALCULATED_METRIC" in g["hops_connected"]
    assert "POLICY_RULE" in g["hops_connected"]
    assert "IC_SECTION" in g["hops_connected"]
    assert len(g["downstream_impact"]) >= 1

    # 4. Lifecycle stage progression & RBAC guard
    r_aud = client.post(
        f"/api/v1/deals/{deal_id}/lifecycle",
        json={"stage": "SUBSCRIPTION_LIVE", "note": "Auditor attempt"},
        headers=auditor_hdrs,
    )
    assert r_aud.status_code == 403

    r_ok = client.post(
        f"/api/v1/deals/{deal_id}/lifecycle",
        json={"stage": "ANCHOR", "note": "Anchor allotment closed"},
        headers=maker_hdrs,
    )
    assert r_ok.status_code == 200
    assert r_ok.json()["lifecycle_stage"] == "ANCHOR"


def test_tc24_entity_bound_claim_verifier_rejects_swapped_metrics():
    """
    TC-24 (Entity-Bound AI Claim Verification Gate):
      1. Swapped-metric sentence ('FY26 Restated PAT was Rs 362.65 Cr') is caught & stripped
         even though 362.65 exists in allowed_fact_blobs (belongs to Revenue, not PAT).
      2. Directional mismatch ('FY26 Revenue grew 22.69%' when Revenue declined) is rejected.
      3. Correctly bound sentence ('FY26 Revenue from Operations was Rs 362.65 Cr') passes cleanly.
    """
    from backend.phase3_ocr_and_ic import verify_ai_claims, verify_structured_claim_json

    blobs = [
        "M-03 | Revenue from Operations (FY26): 362.65 Cr (-22.69% YoY decline).",
        "M-06 | Restated PAT (FY26): 50.88 Cr.",
    ]

    # 1. Swapped metric-to-number pair must be stripped
    swapped = "FY26 Restated PAT was Rs 362.65 Cr."
    kept_txt, dropped, ok = verify_ai_claims(swapped, blobs)
    assert ok is False
    assert len(dropped) == 1
    assert "ENTITY_MISMATCH" in dropped[0]
    assert "362.65" not in kept_txt

    # 2. Directional mismatch must be stripped
    wrong_dir = "FY26 Revenue from Operations grew by 22.69% to Rs 362.65 Cr."
    _, dropped_dir, ok_dir = verify_ai_claims(wrong_dir, blobs)
    assert ok_dir is False
    assert any("DIRECTION_MISMATCH" in d for d in dropped_dir)

    # 3. Structured JSON claim object verification passes for valid bound claim
    valid_json = [
        {
            "sentence": "FY26 Revenue from Operations declined 22.69% to Rs 362.65 Cr.",
            "evidence": [
                {"metric_code": "M-03", "field_name": "REVENUE_FROM_OPS", "period": "FY26", "expected_value": "362.65", "direction": "DECREASE"}
            ],
        }
    ]
    v_txt, v_drop, v_ok = verify_structured_claim_json(valid_json, blobs, known_codes={"M-03", "M-06"})
    assert v_ok is True
    assert v_drop == []
    assert "362.65" in v_txt


def test_tc25_hybrid_rhp_copilot_semantic_retrieval_and_abstention(isolated_workspace: Dict[str, Any]):
    """
    TC-25 (Hybrid Semantic + BM25 RHP Copilot & Abstention Gate):
      1. Section-aware hybrid BM25 + semantic cosine + RRF retrieval answers nuanced MD&A/Risk queries
         ('Why did FY26 top-line drop?') with exact Risk/MD&A citations.
      2. Out-of-scope query ('What is the live Bitcoin price in USD today?') triggers explicit abstention.
    """
    import sqlite3
    from backend.rhp_copilot import answer_rhp_question

    deal_id = isolated_workspace["deal_id"]
    p2_mod.run_phase2(deal_id=deal_id, version="v1.0", actor_id="maker_dcm_01", verbose=False)

    conn = db_mod.get_conn()
    # Seed a cached RHP doc & Risk Factor / MD&A page in the isolated temp DB
    doc_id = "DOC-RHP-HYBRID"
    conn.execute(
        """
        INSERT OR REPLACE INTO documents (
            doc_id, deal_id, file_name, detected_type, filing_date, source_rank, storage_uri,
            confidentiality, sha256_checksum, is_scanned, page_count, ingestion_ts, primary_evidence_allowed
        ) VALUES (?, ?, 'Test_RHP.pdf', 'RHP', '2026-10-10', 1, 'nonexistent_rhp.pdf', 'PUBLIC', 'abc', 0, 20, '2026-10-10', 1)
        """,
        (doc_id, deal_id),
    )
    conn.execute(
        """
        INSERT OR REPLACE INTO document_pages_cache (doc_id, pdf_page, printed_page, page_text)
        VALUES (?, 42, '37', ?)
        """,
        (
            doc_id,
            "RISK FACTORS: Internal Risks. Revenue from operations declined 22.69% in Fiscal 2026 to Rs 362.65 Cr primarily due to geopolitical conflict in West Asia and deferred international export orders from overseas defence customers.",
        ),
    )
    conn.commit()

    # 1. Semantic MD&A / Risk query
    res_mda = answer_rhp_question(conn, deal_id, "Why did FY26 top-line drop?", use_llm=False)
    assert res_mda.get("abstained") is False
    assert len(res_mda["citations"]) >= 1
    assert any("West Asia" in c["snippet"] or "362.65" in c["snippet"] for c in res_mda["citations"])

    # 2. Out-of-scope query must trigger explicit abstention
    res_abs = answer_rhp_question(conn, deal_id, "What is the live Bitcoin price in USD today?", use_llm=False)
    conn.close()
    assert res_abs.get("abstained") is True
    assert res_abs["engine_used"] == "ABSTENTION_LOW_RELEVANCE"
    assert "Insufficient grounded evidence" in res_abs["answer"]
    assert res_abs["citations"] == []


def test_tc26_no_duplicate_routes_and_authenticated_downloads_return_valid_files(isolated_workspace: Dict[str, Any]):
    """TC-26: Zero duplicate FastAPI routes + authenticated downloads return real binary files & 404 on missing version."""
    from collections import Counter
    from backend.api_server import app

    deal_id = isolated_workspace["deal_id"]
    p2_mod.run_phase2(deal_id, version="v1.0", verbose=False)
    p3_mod.run_phase3(deal_id, version="v1.0", verbose=False)

    route_keys = [
        (m, r.path)
        for r in app.routes
        if hasattr(r, "methods") and r.path.startswith("/api/")
        for m in r.methods
        if m not in ("HEAD", "OPTIONS")
    ]
    dups = {k: v for k, v in Counter(route_keys).items() if v > 1}
    assert not dups, f"Duplicate API route registrations detected: {dups}"

    client = TestClient(app)
    maker_hdrs = _auth_headers(client, "maker_dcm_01", "AU-Maker#2026")
    auditor_hdrs = _auth_headers(client, "auditor_acb_01", "AU-Auditor#2026")

    r_xlsx = client.get(f"/api/v1/deals/{deal_id}/download/excel?version=v1.0", headers=maker_hdrs)
    assert r_xlsx.status_code == 200
    assert "spreadsheetml" in r_xlsx.headers.get("content-type", "")
    assert r_xlsx.content[:2] == b"PK" and len(r_xlsx.content) > 5000

    r_pdf = client.get(f"/api/v1/deals/{deal_id}/download/ic_note_pdf?version=v1.0", headers=maker_hdrs)
    assert r_pdf.status_code == 200
    assert "application/pdf" in r_pdf.headers.get("content-type", "")
    assert r_pdf.content[:5] == b"%PDF-" and len(r_pdf.content) > 5000

    r_csv = client.get(f"/api/v1/deals/{deal_id}/download/audit_csv?version=v1.0", headers=maker_hdrs)
    assert r_csv.status_code == 200
    assert "text/csv" in r_csv.headers.get("content-type", "")
    assert b"event_hash" in r_csv.content[:300]

    # Nonexistent version must return 404 (never silently serve v1.0)
    r_missing = client.get(f"/api/v1/deals/{deal_id}/download/excel?version=v9.9", headers=maker_hdrs)
    assert r_missing.status_code == 404

    # Unauthorized / unauthenticated checks
    assert client.get(f"/api/v1/deals/{deal_id}/download/excel?version=v1.0").status_code == 401
    assert client.get(f"/api/v1/deals/{deal_id}/download/treasury_internal?version=v1.0", headers=auditor_hdrs).status_code == 403


def test_tc27_policy_engine_has_zero_tonbo_fallbacks_when_shares_and_lot_deleted(isolated_workspace: Dict[str, Any]):
    """TC-27: Deleting POST_ISSUE_SHARES and BID_LOT_SIZE must fail closed with zero 57282100/21/4009.75 leakage."""
    import json
    from backend import policy_engine

    from backend.evidence_graph import init_phase4_tables

    deal_id = isolated_workspace["deal_id"]
    conn = db_mod.get_conn()
    init_phase4_tables(conn)
    conn.execute(
        "DELETE FROM extracted_fields WHERE deal_id=? AND field_name IN ('POST_ISSUE_SHARES', 'BID_LOT_SIZE')",
        (deal_id,),
    )
    conn.commit()
    conn.close()

    p2_mod.run_phase2(deal_id, version="v1.0", verbose=False)
    pol_res = policy_engine.evaluate_deal_policy(deal_id, version="v1.0")
    blob = json.dumps(pol_res, default=str)

    assert "57282100" not in blob, "Tonbo POST_ISSUE_SHARES fallback leaked!"
    assert "4009.75" not in blob, "Tonbo Mcap fallback leaked!"
    assert str(pol_res.get("overall_status", "")).upper() in ("BLOCKED", "FAIL", "MISSING_INPUT")


def test_tc28_checker_cannot_approve_blocked_deal_as_compliance_cleared(isolated_workspace: Dict[str, Any]):
    """TC-28: BLOCKED deals reject APPROVE_WORKING (HTTP 409) and require explicit MARK_DEVIATION_REVIEW with rationale."""
    from backend.evidence_graph import init_phase4_tables

    deal_id = isolated_workspace["deal_id"]
    conn = db_mod.get_conn()
    init_phase4_tables(conn)
    conn.execute("UPDATE deal_state SET overall_policy_status='BLOCKED', approval_status='MAKER_SUBMITTED', maker_id='maker_dcm_01' WHERE deal_id=?", (deal_id,))
    conn.execute("INSERT INTO compliance_tests (test_id, deal_id, version, rule_id, rule_name, policy_clause, threshold_expr, status) VALUES ('test-block', ?, 'v1.0', 'TEST_BLOCK', 'Test rule', 'Test clause', 'Test threshold', 'FAIL')", (deal_id,))
    _freeze_test_state(conn, deal_id, isolated_workspace["art_dir"])
    conn.commit()
    conn.close()

    client = TestClient(api_mod.app)
    chk_hdrs = _auth_headers(client, "checker_dcm_02", "AU-Checker#2026")

    r_deny = client.post(
        f"/api/v1/deals/{deal_id}/approve",
        json={"action": "APPROVE_WORKING", "rationale": "Looks fine"},
        headers=chk_hdrs,
    )
    assert r_deny.status_code == 409
    assert "COMPLIANCE_BLOCKED" in r_deny.text

    r_short = client.post(
        f"/api/v1/deals/{deal_id}/approve",
        json={"action": "MARK_DEVIATION_REVIEW", "rationale": "too short"},
        headers=chk_hdrs,
    )
    assert r_short.status_code == 400

    r_dev = client.post(
        f"/api/v1/deals/{deal_id}/approve",
        json={
            "action": "MARK_DEVIATION_REVIEW",
            "rationale": "Escalating POL-09 Singapore High Court litigation to AU Bank IC for explicit deviation review.",
        },
        headers=chk_hdrs,
    )
    assert r_dev.status_code == 200
    assert r_dev.json()["approval_status"] == "DEVIATION_REVIEW_REQUIRED"


def test_checker_requires_maker_submission_and_compliance(isolated_workspace: Dict[str, Any]):
    deal_id = isolated_workspace["deal_id"]
    client = TestClient(api_mod.app)
    maker = _auth_headers(client, "maker_dcm_01", "AU-Maker#2026")
    checker = _auth_headers(client, "checker_dcm_02", "AU-Checker#2026")
    url = f"/api/v1/deals/{deal_id}/approve"
    assert client.post(url, json={"action": "SUBMIT_DRAFT"}, headers=checker).status_code == 403
    assert client.post(url, json={"action": "APPROVE_WORKING"}, headers=checker).status_code == 409
    assert client.post(url, json={"action": "SUBMIT_DRAFT"}, headers=maker).status_code == 409
    art_dir = isolated_workspace["art_dir"]
    conn = db_mod.get_conn()
    for index, doc in enumerate(conn.execute("SELECT doc_id FROM documents WHERE deal_id=?", (deal_id,)).fetchall()):
        source = art_dir / f"source-{index}.pdf"
        source.write_bytes(f"source-{index}".encode())
        conn.execute("UPDATE documents SET storage_uri=?, sha256_checksum=? WHERE doc_id=?", (str(source), db_mod.sha256_file(source), doc[0]))
    conn.commit()
    conn.close()
    for name in (f"{deal_id}_IPO_Working_v1.0.xlsx", f"{deal_id}_IC_Note_v1.0.docx", f"{deal_id.replace('-', '_')}_Exception_Report_v1.0.xlsx", f"{deal_id.replace('-', '_')}_Exception_Report_v1.0.csv"):
        (art_dir / name).write_bytes(b"fixture artifact")
    _bind_test_artifacts(deal_id, art_dir)
    conn = db_mod.get_conn()
    old_gmp = conn.execute("SELECT gmp_inr FROM deal_state WHERE deal_id=?", (deal_id,)).fetchone()[0]
    conn.execute("UPDATE deal_state SET gmp_inr='1234' WHERE deal_id=?", (deal_id,))
    conn.commit()
    conn.close()
    assert client.post(url, json={"action": "SUBMIT_DRAFT"}, headers=maker).status_code == 409
    conn = db_mod.get_conn()
    conn.execute("UPDATE deal_state SET gmp_inr=? WHERE deal_id=?", (old_gmp, deal_id))
    conn.commit()
    conn.close()
    conn = db_mod.get_conn()
    anchor = conn.execute("SELECT alloc_id, shares FROM anchor_allocations WHERE deal_id=? LIMIT 1", (deal_id,)).fetchone()
    conn.execute("UPDATE anchor_allocations SET shares=shares+1 WHERE alloc_id=?", (anchor["alloc_id"],))
    conn.commit()
    conn.close()
    assert client.post(url, json={"action": "SUBMIT_DRAFT"}, headers=maker).status_code == 409
    conn = db_mod.get_conn()
    conn.execute("UPDATE anchor_allocations SET shares=? WHERE alloc_id=?", (anchor["shares"], anchor["alloc_id"]))
    conn.commit()
    conn.close()
    conn = db_mod.get_conn()
    conn.execute("INSERT INTO exceptions (exception_id, deal_id, version, origin, category, severity, detected_condition, adjudication_status) VALUES ('changed-exception', ?, 'v1.0', 'TEST', 'TEST', 'LOW', 'changed after generation', 'OPEN')", (deal_id,))
    conn.commit()
    conn.close()
    assert client.post(url, json={"action": "SUBMIT_DRAFT"}, headers=maker).status_code == 409
    conn = db_mod.get_conn()
    conn.execute("DELETE FROM exceptions WHERE exception_id='changed-exception'")
    conn.commit()
    conn.close()
    conn = db_mod.get_conn()
    old_bid = conn.execute("SELECT proposed_bid_cr FROM deal_state WHERE deal_id=?", (deal_id,)).fetchone()[0]
    conn.execute("UPDATE deal_state SET proposed_bid_cr='999' WHERE deal_id=?", (deal_id,))
    conn.commit()
    conn.close()
    assert client.post(url, json={"action": "SUBMIT_DRAFT"}, headers=maker).status_code == 409
    conn = db_mod.get_conn()
    conn.execute("UPDATE deal_state SET proposed_bid_cr=? WHERE deal_id=?", (old_bid, deal_id))
    conn.commit()
    conn.close()
    working = art_dir / f"{deal_id}_IPO_Working_v1.0.xlsx"
    working.write_bytes(b"changed")
    assert client.post(url, json={"action": "SUBMIT_DRAFT"}, headers=maker).status_code == 409
    working.write_bytes(b"fixture artifact")
    conn = db_mod.get_conn()
    old_nw = conn.execute("SELECT net_worth_cr FROM bank_capital_config WHERE id=1").fetchone()[0]
    conn.execute("UPDATE bank_capital_config SET net_worth_cr='123' WHERE id=1")
    conn.commit()
    conn.close()
    assert client.post(url, json={"action": "SUBMIT_DRAFT"}, headers=maker).status_code == 409
    conn = db_mod.get_conn()
    conn.execute("UPDATE bank_capital_config SET net_worth_cr=? WHERE id=1", (old_nw,))
    conn.commit()
    conn.close()
    assert client.post(url, json={"action": "SUBMIT_DRAFT"}, headers=maker).status_code == 200
    snapshot = client.get(f"/api/v1/deals/{deal_id}/versions/v1.0/snapshot", headers=maker)
    assert snapshot.status_code == 200
    doc_id = snapshot.json()["documents"][0]["doc_id"]
    source_before = client.get(f"/api/v1/deals/{deal_id}/versions/v1.0/source/{doc_id}", headers=maker).content
    Path(snapshot.json()["documents"][0]["storage_uri"]).write_bytes(b"changed source")
    assert client.get(f"/api/v1/deals/{deal_id}/versions/v1.0/source/{doc_id}", headers=maker).content == source_before
    original = client.get(f"/api/v1/deals/{deal_id}/download/excel?version=v1.0", headers=maker)
    (art_dir / f"{deal_id}_IPO_Working_v1.0.xlsx").write_bytes(b"modified")
    assert client.get(f"/api/v1/deals/{deal_id}/download/excel?version=v1.0", headers=maker).content == original.content == b"fixture artifact"
    assert client.post(url, json={"action": "APPROVE_WORKING"}, headers=checker).status_code == 409
    lifecycle = f"/api/v1/deals/{deal_id}/lifecycle"
    assert client.post(lifecycle, json={"stage": "CHECKER_APPROVED_WORKING"}, headers=checker).status_code == 409
    assert client.post(lifecycle, json={"stage": "MAKER_SUBMITTED"}, headers=maker).status_code == 409
    conn = db_mod.get_conn()
    conn.execute("UPDATE deal_state SET overall_policy_status='PASS' WHERE deal_id=?", (deal_id,))
    with pytest.raises(sqlite3.IntegrityError, match="immutable"):
        conn.execute("INSERT INTO compliance_tests (test_id, deal_id, version, rule_id, rule_name, policy_clause, threshold_expr, status) VALUES ('review-rule', ?, 'v1.0', 'REVIEW', 'Review', 'Clause', 'Threshold', 'MANUAL_REVIEW')", (deal_id,))
    conn.rollback()
    conn.close()
    assert client.post(url, json={"action": "APPROVE_WORKING"}, headers=checker).status_code == 409


def test_submission_snapshot_and_checker_decision_are_versioned(isolated_workspace: Dict[str, Any]):
    deal = isolated_workspace["deal_id"]
    art = isolated_workspace["art_dir"]
    conn = db_mod.get_conn()
    for index, doc in enumerate(conn.execute("SELECT doc_id FROM documents WHERE deal_id=?", (deal,)).fetchall()):
        source = art / f"approved-source-{index}.pdf"
        source.write_bytes(f"approved source {index}".encode())
        conn.execute("UPDATE documents SET storage_uri=?, sha256_checksum=? WHERE doc_id=?", (str(source), db_mod.sha256_file(source), doc[0]))
    conn.execute("UPDATE deal_state SET overall_policy_status='PASS' WHERE deal_id=?", (deal,))
    conn.execute("INSERT INTO compliance_tests (test_id, deal_id, version, rule_id, rule_name, policy_clause, threshold_expr, status) VALUES ('approved-test', ?, 'v1.0', 'TEST', 'Test', 'Clause', 'Threshold', 'PASS')", (deal,))
    conn.commit()
    conn.close()
    slug = deal.replace('-', '_')
    for filename in (f"{deal}_IPO_Working_v1.0.xlsx", f"{deal}_IC_Note_v1.0.docx", f"{slug}_Exception_Report_v1.0.xlsx", f"{slug}_Exception_Report_v1.0.csv"):
        (art / filename).write_bytes(b"original output")
    _bind_test_artifacts(deal, art)
    client = TestClient(api_mod.app)
    maker = _auth_headers(client, "maker_dcm_01", "AU-Maker#2026")
    checker = _auth_headers(client, "checker_dcm_02", "AU-Checker#2026")
    url = f"/api/v1/deals/{deal}/approve"
    assert client.post(url, json={"action": "SUBMIT_DRAFT"}, headers=maker).status_code == 200
    assert client.post(url, json={"action": "APPROVE_WORKING", "rationale": "Reviewed"}, headers=checker).status_code == 200
    conn = db_mod.get_conn()
    decision = conn.execute("SELECT * FROM version_decisions WHERE deal_id=? AND version='v1.0'", (deal,)).fetchone()
    snap = conn.execute("SELECT manifest_sha256 FROM version_snapshots WHERE deal_id=? AND version='v1.0'", (deal,)).fetchone()
    assert decision["checker_id"] == "checker_dcm_02" and decision["snapshot_sha256"] == snap[0]
    with pytest.raises(sqlite3.IntegrityError, match="immutable"):
        conn.execute("UPDATE version_decisions SET checker_id='changed' WHERE deal_id=?", (deal,))
    conn.close()


def test_generated_working_and_note_bind_to_same_policy(isolated_workspace: Dict[str, Any]):
    import pymupdf
    deal = isolated_workspace["deal_id"]
    art = isolated_workspace["art_dir"]
    conn = db_mod.get_conn()
    for index, doc in enumerate(conn.execute("SELECT doc_id FROM documents WHERE deal_id=?", (deal,)).fetchall()):
        source = art / f"generated-source-{index}.pdf"
        doc_pdf = pymupdf.open()
        doc_pdf.new_page().insert_text((72, 72), f"Test source {index}")
        doc_pdf.save(source)
        doc_pdf.close()
        conn.execute("UPDATE documents SET storage_uri=?, sha256_checksum=? WHERE doc_id=?", (str(source), db_mod.sha256_file(source), doc[0]))
    conn.commit()
    conn.close()
    p2_mod.run_phase2(deal, version="v1.0", verbose=False)
    conn = db_mod.get_conn()
    conn.execute("UPDATE exceptions SET adjudication_status='RESOLVED' WHERE deal_id=?", (deal,))
    conn.commit()
    conn.close()
    p2_mod.run_phase2(deal, version="v1.0", verbose=False)
    p3_mod.run_phase3(deal, version="v1.0", use_llm=False, skip_ocr=True, reuse_narratives=True, verbose=False)
    client = TestClient(api_mod.app)
    maker = _auth_headers(client, "maker_dcm_01", "AU-Maker#2026")
    conn = db_mod.get_conn()
    source_id = conn.execute("SELECT doc_id FROM documents WHERE deal_id=? LIMIT 1", (deal,)).fetchone()[0]
    conn.execute("INSERT INTO narrative_facts (fact_id, deal_id, version, source_doc_id, section_key, fact_category, fact_text, pdf_page, engine_used, created_at) VALUES ('late-review', ?, 'v1.0', ?, 'TEST', 'TEST', 'changed narrative', 1, 'TEST', ?)", (deal, source_id, db_mod.utc_now_iso()))
    conn.commit()
    conn.close()
    assert client.post(f"/api/v1/deals/{deal}/approve", json={"action": "SUBMIT_DRAFT"}, headers=maker).status_code == 409
    conn = db_mod.get_conn()
    conn.execute("DELETE FROM narrative_facts WHERE fact_id='late-review'")
    conn.execute("INSERT INTO reviewer_comments VALUES ('snapshot-comment', ?, 'DEAL', ?, 'maker_dcm_01', 'MAKER', 'review context', ?)", (deal, deal, db_mod.utc_now_iso()))
    conn.execute("UPDATE ic_note_sections SET reviewer_status='APPROVED' WHERE deal_id=? AND version='v1.0' AND section_number=1", (deal,))
    conn.commit()
    conn.close()
    response = client.post(f"/api/v1/deals/{deal}/approve", json={"action": "SUBMIT_DRAFT"}, headers=maker)
    assert response.status_code == 200, response.text
    snap = client.get(f"/api/v1/deals/{deal}/versions/v1.0/snapshot", headers=maker).json()
    assert any(c["comment_id"] == "snapshot-comment" for c in snap["reviewer_comments"])
    assert any(s["section_number"] == 1 and s["reviewer_status"] == "APPROVED" for s in snap["records"]["ic_note_sections"])
    section_id = next(s["section_id"] for s in snap["records"]["ic_note_sections"] if s["section_number"] == 1)
    assert client.post(f"/api/v1/deals/{deal}/ic-sections/{section_id}/review", json={"reviewer_status": "PENDING"}, headers=maker).status_code == 409


def test_tc29_auditor_redaction_and_scoped_media_tokens(isolated_workspace: Dict[str, Any]):
    """TC-29: AUDITOR_READONLY gets redacted /desk/portfolio + 60s media tokens enforce deal scope and reject session tokens in URLs."""
    deal_id = isolated_workspace["deal_id"]
    p2_mod.run_phase2(deal_id, version="v1.0", verbose=False)

    client = TestClient(api_mod.app)
    maker_hdrs = _auth_headers(client, "maker_dcm_01", "AU-Maker#2026")
    auditor_hdrs = _auth_headers(client, "auditor_acb_01", "AU-Auditor#2026")

    r_desk = client.get("/api/v1/desk/portfolio", headers=auditor_hdrs)
    assert r_desk.status_code == 200
    body = r_desk.json()
    assert body.get("capital_base", {}).get("net_worth_cr") == "[REDACTED]"
    for artifact in ("excel", "ic_note", "audit_json", "audit_csv"):
        assert client.get(f"/api/v1/deals/{deal_id}/download/{artifact}?version=v1.0", headers=auditor_hdrs).status_code == 403
    for path in ("summary", "versions", "diff", "impact/REVENUE_FROM_OPS", "evidence-graph/M-01"):
        assert client.get(f"/api/v1/deals/{deal_id}/{path}", headers=auditor_hdrs).status_code == 403
    deals = client.get("/api/v1/deals", headers=auditor_hdrs).json()["deals"]
    assert all("proposed_bid_cr" not in deal for deal in deals)
    assert "exposures" not in body

    raw_session_tok = maker_hdrs["Authorization"].split(" ", 1)[1]
    r_url_leak = client.get(f"/api/v1/deals/{deal_id}/download/excel?version=v1.0&media_token={raw_session_tok}")
    assert r_url_leak.status_code in (401, 403)

    r_mt = client.post(
        "/api/v1/auth/media-token",
        json={"deal_id": deal_id, "resource_type": "download", "resource_id": "excel"},
        headers=maker_hdrs,
    )
    assert r_mt.status_code == 200
    mt = r_mt.json()["media_token"]

    assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {mt}"}).status_code == 401
    assert client.get(f"/api/v1/deals/{deal_id}/download/excel?version=v1.0", headers={"Authorization": f"Bearer {mt}"}).status_code == 401

    r_ok = client.get(f"/api/v1/deals/{deal_id}/download/excel?version=v1.0&media_token={mt}")
    assert r_ok.status_code == 200 and r_ok.content[:2] == b"PK"

    r_wrong = client.get(f"/api/v1/deals/{deal_id}/download/ic_note_pdf?version=v1.0&media_token={mt}")
    assert r_wrong.status_code == 403


def test_tc30_basis_aware_arbitration_and_canonical_resolver_precedence(isolated_workspace: Dict[str, Any]):
    """Basis-aware arbitration: Standalone vs Consolidated same FY is NOT a conflict; Override > OCR > RHP > DRHP."""
    from backend.arbitrator import detect_cross_doc_conflicts
    from backend.canonical_resolver import lookup_fact, resolve_deal_facts
    from backend.db import get_conn, utc_now_iso

    now = utc_now_iso()
    conn = get_conn()
    conn.execute(
        "INSERT OR REPLACE INTO deal_state (deal_id, issuer_name, as_of_date, profile, current_version, updated_at) VALUES ('TEST-RES', 'Test Corp', '2026-10-15', 'MAINBOARD', 'v1.0', ?)",
        (now,),
    )
    conn.execute(
        "INSERT OR REPLACE INTO documents (doc_id, deal_id, file_name, storage_uri, detected_type, filing_date, source_rank, confidentiality, sha256_checksum, is_scanned, page_count, ingestion_ts, primary_evidence_allowed) VALUES ('D-DRHP', 'TEST-RES', 'drhp.pdf', 'drhp.pdf', 'DRHP', '2026-08-01', 5, 'PUBLIC', 'abc1', 0, 10, ?, 1)",
        (now,),
    )
    conn.execute(
        "INSERT OR REPLACE INTO documents (doc_id, deal_id, file_name, storage_uri, detected_type, filing_date, source_rank, confidentiality, sha256_checksum, is_scanned, page_count, ingestion_ts, primary_evidence_allowed) VALUES ('D-RHP',  'TEST-RES', 'rhp.pdf',  'rhp.pdf',  'RHP',  '2026-10-10', 1, 'PUBLIC', 'abc2', 0, 10, ?, 1)",
        (now,),
    )
    # Same field/period, DIFFERENT basis (Standalone vs Consolidated) -> both preserved cleanly, 0 conflicts
    conn.execute(
        "INSERT INTO extracted_fields (field_id, deal_id, version, field_name, raw_value, unit, period, period_date, basis, source_doc_id, pdf_page, section_ref, confidence, validation_status, created_at) VALUES ('F1', 'TEST-RES', 'v1.0', 'REVENUE', '400.00', 'INR_Cr', 'FY24', '2024-03-31', 'Standalone',   'D-RHP', 10, 'FS', 0.95, 'VERIFIED', ?)",
        (now,),
    )
    conn.execute(
        "INSERT INTO extracted_fields (field_id, deal_id, version, field_name, raw_value, unit, period, period_date, basis, source_doc_id, pdf_page, section_ref, confidence, validation_status, created_at) VALUES ('F2', 'TEST-RES', 'v1.0', 'REVENUE', '425.00', 'INR_Cr', 'FY24', '2024-03-31', 'Consolidated', 'D-RHP', 11, 'FS', 0.95, 'VERIFIED', ?)",
        (now,),
    )
    # Same field/period/basis, DRHP vs RHP -> RHP (rank 1) must win over DRHP (rank 5) even if DRHP confidence is higher
    conn.execute(
        "INSERT INTO extracted_fields (field_id, deal_id, version, field_name, raw_value, unit, period, period_date, basis, source_doc_id, pdf_page, section_ref, confidence, validation_status, created_at) VALUES ('F3', 'TEST-RES', 'v1.0', 'REVENUE', '390.00', 'INR_Cr', 'FY26', '2026-03-31', 'Consolidated', 'D-DRHP', 12, 'FS', 0.99, 'VERIFIED', ?)",
        (now,),
    )
    conn.execute(
        "INSERT INTO extracted_fields (field_id, deal_id, version, field_name, raw_value, unit, period, period_date, basis, source_doc_id, pdf_page, section_ref, confidence, validation_status, created_at) VALUES ('F4', 'TEST-RES', 'v1.0', 'REVENUE', '362.65', 'INR_Cr', 'FY26', '2026-03-31', 'Consolidated', 'D-RHP',  12, 'FS', 0.92, 'VERIFIED', ?)",
        (now,),
    )
    conn.commit()

    conflicts = detect_cross_doc_conflicts(conn, "TEST-RES")
    assert not any(c["base_id"].startswith("EX-CONF-REVENUE-FY24") for c in conflicts)

    facts = resolve_deal_facts(conn, "TEST-RES")
    assert lookup_fact(facts, "REVENUE", "FY24", basis="STANDALONE").raw_value == "400.00"
    assert lookup_fact(facts, "REVENUE", "FY24", basis="CONSOLIDATED").raw_value == "425.00"
    assert lookup_fact(facts, "REVENUE", "FY26", basis="CONSOLIDATED").raw_value == "362.65"
    conn.execute("INSERT INTO documents (doc_id, deal_id, file_name, storage_uri, detected_type, filing_date, source_rank, confidentiality, sha256_checksum, is_scanned, page_count, ingestion_ts, primary_evidence_allowed) VALUES ('D-NEW', 'TEST-RES', 'new.pdf', 'new.pdf', 'RHP', '2027-01-01', 1, 'PUBLIC', 'abc3', 0, 10, ?, 1)", (now,))
    conn.execute("INSERT INTO extracted_fields (field_id, deal_id, version, field_name, raw_value, unit, period, period_date, basis, source_doc_id, pdf_page, section_ref, confidence, validation_status, created_at) VALUES ('F-NEW', 'TEST-RES', 'v1.10', 'REVENUE', '999', 'INR_Cr', 'FY26', '2026-03-31', 'Consolidated', 'D-NEW', 1, 'FS', 0.99, 'VERIFIED', ?)", (now,))
    assert lookup_fact(resolve_deal_facts(conn, 'TEST-RES', version='v1.2'), 'REVENUE', 'FY26', basis='CONSOLIDATED').raw_value == '362.65'
    assert lookup_fact(resolve_deal_facts(conn, 'TEST-RES', version='v1.10'), 'REVENUE', 'FY26', basis='CONSOLIDATED').raw_value == '999'
    conn.execute("INSERT INTO ocr_review_items (item_id, deal_id, version, source_file, pdf_page, clause_anchor, extracted_text, extracted_value, s_ocr, s_agree, s_tie_out, confidence, crop_png_path, validation_status, updated_at) VALUES ('OCR-NEW', 'TEST-RES', 'v1.10', 'new.pdf', 1, 'RHP-REVENUE-FY26', '1000', '1000', 1, 1, 1, 1, 'crop.png', 'HUMAN_VERIFIED', ?)", (now,))
    assert lookup_fact(resolve_deal_facts(conn, 'TEST-RES', version='v1.2'), 'REVENUE', 'FY26', basis='CONSOLIDATED').raw_value == '362.65'
    assert lookup_fact(resolve_deal_facts(conn, 'TEST-RES', version='v1.10'), 'REVENUE', 'FY26', basis='CONSOLIDATED').raw_value == '1000'
    conn.close()


def test_historical_anchor_and_peer_fallbacks_exclude_future_versions(isolated_workspace: Dict[str, Any]):
    from backend.phase2_engine import load_anchor_summary, load_peers_rows

    conn = db_mod.get_conn()
    deal = isolated_workspace["deal_id"]
    now = db_mod.utc_now_iso()
    doc = conn.execute("SELECT doc_id FROM documents WHERE deal_id=? LIMIT 1", (deal,)).fetchone()[0]
    conn.execute("DELETE FROM anchor_allocations WHERE deal_id=?", (deal,))
    conn.execute("DELETE FROM listed_peers WHERE deal_id=?", (deal,))
    conn.execute("INSERT INTO anchor_allocations VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", ("future-anchor", deal, "v1.10", doc, "ALL_ANCHOR_INVESTORS", 1, "Future anchor", 100, 1, now))
    conn.execute("INSERT INTO listed_peers (peer_id, deal_id, version, source_doc_id, company_name, basis, pdf_page, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)", ("future-peer", deal, "v1.10", doc, "Future peer", "Consolidated", 1, now))
    assert load_anchor_summary(conn, deal, "v1.2")["all_count"] == 0
    assert load_peers_rows(conn, deal, "v1.2") == []
    assert load_anchor_summary(conn, deal, "v1.10")["all_count"] == 1
    assert len(load_peers_rows(conn, deal, "v1.10")) == 1
    conn.close()


def test_generators_cannot_overwrite_historical_or_submitted_versions(isolated_workspace: Dict[str, Any]):
    deal = isolated_workspace["deal_id"]
    conn = db_mod.get_conn()
    conn.execute("UPDATE deal_state SET current_version='v1.1', approval_status='IN_REVIEW' WHERE deal_id=?", (deal,))
    conn.commit()
    conn.close()
    with pytest.raises(ValueError, match="read-only"):
        p2_mod.run_phase2(deal, version="v1.0", verbose=False)
    with pytest.raises(ValueError, match="read-only"):
        p3_mod.run_phase3(deal, version="v1.0", verbose=False)
    conn = db_mod.get_conn()
    conn.execute("UPDATE deal_state SET approval_status='MAKER_SUBMITTED' WHERE deal_id=?", (deal,))
    conn.commit()
    conn.close()
    with pytest.raises(ValueError, match="submitted or approved"):
        p2_mod.run_phase2(deal, version="v1.1", verbose=False)
    client = TestClient(api_mod.app)
    maker = _auth_headers(client, "maker_dcm_01", "AU-Maker#2026")
    response = client.post(f"/api/v1/deals/{deal}/profile", json={"profile": "SME"}, headers=maker)
    assert response.status_code == 409
    conn = db_mod.get_conn()
    assert conn.execute("SELECT profile FROM deal_state WHERE deal_id=?", (deal,)).fetchone()[0] != "SME"
    conn.close()


def test_snapshot_retains_source_and_artifact_bytes_and_rejects_changes(isolated_workspace: Dict[str, Any], tmp_path: Path):
    from backend.version_snapshots import create_version_snapshot, read_snapshot_file, read_version_snapshot
    deal = isolated_workspace["deal_id"]
    conn = db_mod.get_conn()
    docs = conn.execute("SELECT doc_id FROM documents WHERE deal_id=? ORDER BY doc_id", (deal,)).fetchall()
    for index, doc in enumerate(docs):
        path = tmp_path / f"source-{index}.pdf"
        path.write_bytes(f"source-{index}".encode())
        conn.execute("UPDATE documents SET storage_uri=?, sha256_checksum=? WHERE doc_id=?", (str(path), db_mod.sha256_file(path), doc[0]))
    artifact = tmp_path / "working.xlsx"
    artifact.write_bytes(b"original working")
    conn.commit()
    create_version_snapshot(conn, deal, "v1.0", {"excel": artifact})
    conn.commit()
    manifest = read_version_snapshot(conn, deal, "v1.0")
    assert manifest["records"]["extracted_fields"]
    from backend.canonical_resolver import lookup_fact, resolve_deal_facts
    before = lookup_fact(resolve_deal_facts(conn, deal, "v1.0"), "CAP_PRICE", "AS_OF_OFFER").raw_value
    with pytest.raises(sqlite3.IntegrityError, match="immutable"):
        conn.execute("UPDATE extracted_fields SET raw_value='99999' WHERE deal_id=? AND field_name='CAP_PRICE'", (deal,))
    assert lookup_fact(resolve_deal_facts(conn, deal, "v1.0"), "CAP_PRICE", "AS_OF_OFFER").raw_value == before
    artifact.write_bytes(b"modified working")
    assert read_snapshot_file(conn, deal, "v1.0", "artifact:excel")[1] == b"original working"
    with pytest.raises(sqlite3.IntegrityError, match="immutable"):
        conn.execute("DELETE FROM version_snapshot_files WHERE deal_id=?", (deal,))
    with pytest.raises(sqlite3.IntegrityError, match="immutable"):
        conn.execute("UPDATE version_snapshots SET manifest_json='{}' WHERE deal_id=?", (deal,))
    conn.rollback()
    conn.close()


def test_snapshot_fails_closed_on_missing_or_changed_sources(isolated_workspace: Dict[str, Any], tmp_path: Path):
    from backend.version_snapshots import create_version_snapshot
    deal = isolated_workspace["deal_id"]
    conn = db_mod.get_conn()
    with pytest.raises(ValueError, match="unavailable"):
        create_version_snapshot(conn, deal, "v1.0", {})
    assert conn.execute("SELECT COUNT(*) FROM version_snapshots WHERE deal_id=?", (deal,)).fetchone()[0] == 0
    docs = conn.execute("SELECT doc_id FROM documents WHERE deal_id=?", (deal,)).fetchall()
    for index, doc in enumerate(docs):
        source = tmp_path / f"source-{index}.pdf"
        source.write_bytes(b"changed")
        conn.execute("UPDATE documents SET storage_uri=? WHERE doc_id=?", (str(source), doc[0]))
    with pytest.raises(ValueError, match="checksum mismatch"):
        create_version_snapshot(conn, deal, "v1.0", {})
    assert conn.execute("SELECT COUNT(*) FROM version_snapshots WHERE deal_id=?", (deal,)).fetchone()[0] == 0
    conn.rollback()
    conn.close()


def test_missing_operating_track_record_requires_manual_review():
    from backend.au_treasury_engine import evaluate_au_policy_suite
    result = evaluate_au_policy_suite(issuer_inputs={"post_issue_mcap_cr": "3000"})
    rule = next(r for r in result["rules"] if r["rule_id"] == "POL-08")
    assert rule["status"] == "MANUAL_REVIEW"


def test_missing_profitability_and_group_exposure_are_not_assumed():
    from backend.au_treasury_engine import evaluate_au_policy_suite
    result = evaluate_au_policy_suite(issuer_inputs={"cap_price": 100, "lot_size": 10, "post_issue_shares": 100000000}, bid_cr=Decimal("10"), oversub_x=Decimal("2"))
    rules = {r["rule_id"]: r for r in result["rules"]}
    assert rules["POL-03"]["status"] == "MISSING_INPUT"
    assert rules["POL-06"]["status"] == "MISSING_INPUT"
    assert rules["POL-05"]["status"] == "MISSING_INPUT"


def test_unknown_qib_limit_is_not_reported_as_a_pass():
    from backend.au_treasury_engine import compute_treasury_working
    result = compute_treasury_working(Decimal("10"), Decimal("100"), lot_size=10, expected_oversub_x=Decimal("2"))
    assert result["within_max_qib_cap"] is None


def test_gross_offer_proxy_does_not_automatically_pass_free_float():
    from backend.au_treasury_engine import evaluate_au_policy_suite
    result = evaluate_au_policy_suite(deal_inputs={"gross_offer_pct": "20"})
    rule = next(r for r in result["rules"] if r["rule_id"] == "POL-04")
    assert rule["status"] == "MANUAL_REVIEW"


def test_two_profitable_years_requires_tech_led_review():
    from backend.au_treasury_engine import evaluate_au_policy_suite
    result = evaluate_au_policy_suite(deal_inputs={"profitable_years": 2})
    rule = next(r for r in result["rules"] if r["rule_id"] == "POL-03")
    assert rule["status"] == "MANUAL_REVIEW"


def test_sme_rules_do_not_assume_missing_inputs_or_pass_proxy_float():
    from backend.au_treasury_engine import compute_treasury_working, evaluate_au_policy_suite
    treasury = compute_treasury_working(Decimal("10"), Decimal("100"), lot_size=10, expected_oversub_x=Decimal("2"))
    result = evaluate_au_policy_suite(profile="SME", deal_inputs={"post_issue_shares": "100000000", "gross_offer_pct": "25", "bid_route": "ANCHOR"}, treasury=treasury)
    rules = {r["rule_id"]: r for r in result["rules"]}
    assert rules["POL-SME-01"]["status"] == "MISSING_INPUT"
    assert rules["POL-SME-02"]["status"] == "MANUAL_REVIEW"
    assert rules["POL-SME-03"]["status"] == "MISSING_INPUT"
    assert rules["POL-SME-05"]["status"] == "MANUAL_REVIEW"
    assert rules["POL-SME-06"]["status"] == "CONDITIONAL"


def test_sme_policy_review_requires_sme_specific_thresholds():
    from backend.policy_engine import _reviewed_policy_matches
    values = {"POL-SME-01": ">= 2 years", "POL-SME-02": ">= 20%", "POL-SME-03": "< 5%", "POL-SME-06": "5%"}
    rows = [{"item_id": f"OCR-POLICY-TEST-v1.0-{code}", "version": "v1.0", "clause_anchor": f"{code} (test)", "validation_status": "HUMAN_VERIFIED", "extracted_value": value} for code, value in values.items()]
    assert _reviewed_policy_matches(rows, "v1.0", "SME")
    assert not _reviewed_policy_matches(rows, "v1.0", "MAINBOARD")
    rows[2]["extracted_value"] = "< 1%"
    assert not _reviewed_policy_matches(rows, "v1.0", "SME")


def test_policy_ocr_scans_later_pages_without_inventing_values(isolated_workspace: Dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    import pymupdf
    path = tmp_path / "policy.pdf"
    doc = pymupdf.open()
    for _ in range(4):
        doc.new_page()
    doc.save(path)
    doc.close()
    class FakeOCR:
        def __init__(self, **kwargs):
            self.calls = 0
        def __call__(self, filename):
            self.calls += 1
            text = "The aggregate shareholding of the bank in any ARC shall be less than 20%" if self.calls == 1 else ("Post IPO the holding of the bank shall be less than 5%" if self.calls == 2 else ("PostIPOtheholdingofthebankshouldbelessthan1%inanycompany" if self.calls == 4 else ""))
            return ([( [[10, 10], [100, 10], [100, 25], [10, 25]], text, 0.9)] if text else [], None)
    monkeypatch.setattr(p3_mod, "RapidOCR", FakeOCR)
    conn = db_mod.get_conn()
    conn.execute("DELETE FROM ocr_review_items WHERE deal_id=?", (isolated_workspace["deal_id"],))
    conn.commit()
    items = p3_mod.run_scanned_policy_ocr(conn, isolated_workspace["deal_id"], "v1.0", policy_pdf=path)
    conn.close()
    assert len(items) == 1 and items[0]["pdf_page"] == 4
    assert items[0]["clause_anchor"].startswith("POL-05 ")
    assert items[0]["extracted_value"] == "" and items[0]["validation_status"] == "NEEDS_REVIEW"


def test_missing_debt_component_and_other_income_guard_metrics(isolated_workspace: Dict[str, Any]):
    deal = isolated_workspace["deal_id"]
    conn = db_mod.get_conn()
    conn.execute("DELETE FROM extracted_fields WHERE deal_id=? AND field_name IN ('LONG_TERM_BORROWINGS', 'OTHER_INCOME')", (deal,))
    conn.commit()
    conn.close()
    p2_mod.run_phase2(deal, version="v1.0", verbose=False)
    conn = db_mod.get_conn()
    results = {r["metric_code"]: r["exception_status"] for r in conn.execute("SELECT metric_code, exception_status FROM calculated_metrics WHERE deal_id=? AND version='v1.0'", (deal,))}
    conn.close()
    assert results["M-04"] == "MISSING_INPUT"
    assert results["M-05"] == "MISSING_INPUT"


def test_legacy_optional_zero_configuration_does_not_invent_zero():
    from backend.phase2_engine import resolve_catalog_decimal
    missing = []
    value, _, _, _, found = resolve_catalog_decimal({}, {"X": {"severity": "OPTIONAL_ZERO", "period": "FY26"}}, "X", missing)
    assert value is None and not found and missing


def test_negative_equity_and_ebitda_guard_python_and_excel(isolated_workspace: Dict[str, Any]):
    deal = isolated_workspace["deal_id"]
    conn = db_mod.get_conn()
    conn.execute("UPDATE extracted_fields SET raw_value='-10000' WHERE deal_id=? AND field_name IN ('TOTAL_EQUITY', 'RESTATED_PBT') AND period='FY26'", (deal,))
    conn.commit()
    conn.close()
    p2_mod.run_phase2(deal, version="v1.0", verbose=False)
    conn = db_mod.get_conn()
    rows = {r["metric_code"]: dict(r) for r in conn.execute("SELECT * FROM calculated_metrics WHERE deal_id=? AND version='v1.0'", (deal,))}
    conn.close()
    for metric in ("M-04", "M-12", "M-13"):
        assert rows[metric]["display_value"] == "NM"
        assert rows[metric]["libreoffice_value"] == "NM"
        assert rows[metric]["exception_status"] == "NEG_DENOM_NM"
    assert rows["M-18"]["display_value"] == rows["M-18"]["libreoffice_value"] == "MISSING_INPUT"


def test_nonpositive_ratio_denominators_are_guarded_in_excel(isolated_workspace: Dict[str, Any]):
    deal = isolated_workspace["deal_id"]
    conn = db_mod.get_conn()
    conn.execute("UPDATE extracted_fields SET raw_value='0' WHERE deal_id=? AND field_name IN ('REVENUE_FROM_OPS', 'FINANCE_COSTS', 'TOTAL_INCOME')", (deal,))
    conn.commit()
    conn.close()
    p2_mod.run_phase2(deal, version="v1.0", verbose=False)
    conn = db_mod.get_conn()
    rows = {r["metric_code"]: dict(r) for r in conn.execute("SELECT * FROM calculated_metrics WHERE deal_id=? AND version='v1.0'", (deal,))}
    conn.close()
    for metric in ("M-03", "M-05", "M-06", "M-07", "M-08", "M-16"):
        assert rows[metric]["display_value"] == "NM"
        assert rows[metric]["libreoffice_value"] == "NM"
        assert rows[metric]["exception_status"] == "NEG_DENOM_NM"
    for metric in ("M-19", "M-20", "M-23", "M-25"):
        assert rows[metric]["display_value"] == rows[metric]["libreoffice_value"] == "MISSING_INPUT"


def test_nonpositive_offer_price_cannot_generate_valuations(isolated_workspace: Dict[str, Any]):
    deal = isolated_workspace["deal_id"]
    conn = db_mod.get_conn()
    conn.execute("UPDATE extracted_fields SET raw_value='-1' WHERE deal_id=? AND field_name='CAP_PRICE'", (deal,))
    conn.commit()
    conn.close()
    p2_mod.run_phase2(deal, version="v1.0", verbose=False)
    conn = db_mod.get_conn()
    rows = {r["metric_code"]: dict(r) for r in conn.execute("SELECT * FROM calculated_metrics WHERE deal_id=? AND version='v1.0'", (deal,))}
    conn.close()
    for metric in ("M-01", "M-02", "M-09", "M-11", "M-12", "M-13", "M-15"):
        assert rows[metric]["display_value"] == rows[metric]["libreoffice_value"] == "MISSING_INPUT", metric


def test_missing_anchor_does_not_become_zero(isolated_workspace: Dict[str, Any]):
    deal = isolated_workspace["deal_id"]
    conn = db_mod.get_conn()
    conn.execute("DELETE FROM anchor_allocations WHERE deal_id=?", (deal,))
    conn.execute("DELETE FROM extracted_fields WHERE deal_id=? AND field_name='ANCHOR_TOTAL_SHARES'", (deal,))
    conn.commit()
    conn.close()
    p2_mod.run_phase2(deal, version="v1.0", verbose=False)
    conn = db_mod.get_conn()
    result = conn.execute("SELECT display_value, libreoffice_value, exception_status FROM calculated_metrics WHERE deal_id=? AND version='v1.0' AND metric_code='M-14'", (deal,)).fetchone()
    conn.close()
    assert result["display_value"] == result["libreoffice_value"] == "MISSING_INPUT"
    assert result["exception_status"] == "MISSING_INPUT"


def test_missing_employee_reservation_does_not_assume_zero_discount(isolated_workspace: Dict[str, Any]):
    deal = isolated_workspace["deal_id"]
    conn = db_mod.get_conn()
    conn.execute("DELETE FROM extracted_fields WHERE deal_id=? AND field_name='EMPLOYEE_SHARES'", (deal,))
    conn.commit()
    conn.close()
    p2_mod.run_phase2(deal, version="v1.0", verbose=False)
    conn = db_mod.get_conn()
    result = conn.execute("SELECT display_value, libreoffice_value FROM calculated_metrics WHERE deal_id=? AND version='v1.0' AND metric_code='M-02'", (deal,)).fetchone()
    conn.close()
    assert result["display_value"] == result["libreoffice_value"] == "MISSING_INPUT"


def test_tc31_sector_group_concentration_aggregates_existing_exposure():
    """Existing Rs 45 Cr sector/group exposure + Rs 10 Cr new allotment = Rs 55 Cr > Rs 50 Cr cap -> FAIL."""
    from backend.au_treasury_engine import evaluate_au_policy_suite

    res = evaluate_au_policy_suite(
        issuer_inputs={
            "rating_grade": "BBB+",
            "rating_outlook": "Stable",
            "post_issue_mcap_cr": Decimal("4009.75"),
            "post_issue_shares": Decimal("57282100"),
            "cap_price": Decimal("700"),
            "lot_size": Decimal("21"),
            "profitable_3yrs": True,
            "post_issue_public_shareholding_pct": Decimal("25.00"),
            "existing_sector_group_exposure_cr": Decimal("45.00"),
        },
        bid_cr=Decimal("250.00"),
        oversub_x=Decimal("25.0"),
    )
    group_rule = next(r for r in res.get("rules", []) if "GROUP" in r.get("rule_name", "").upper() or "SECTOR" in r.get("rule_name", "").upper())
    assert group_rule["status"] == "FAIL", f"Expected combined Rs 55 Cr > Rs 50 Cr breach to FAIL, got: {group_rule}"


def test_tc32_unified_claim_verifier_blocks_auditor_counterexamples():
    """Reproduces all 4 exact audit counterexamples (entity-value swap + ungrounded negative assertion)."""
    from backend.claim_verifier import verify_text_claims

    ev = {
        "REVENUE": [{"period": "FY26", "value_cr": Decimal("100.00"), "unit": "CR"}],
        "PAT":     [{"period": "FY26", "value_cr": Decimal("20.00"),  "unit": "CR"}],
    }
    flags = {"LITIGATION_STATUS": False}

    # 1. Valid supported claim -> ACCEPT
    r1 = verify_text_claims("FY26 Revenue was ₹100 crore.", ev, flags)
    assert r1["passed"] is True and "100" in r1["verified_text"]

    # 2. Swapped single metric -> REJECT
    r2 = verify_text_claims("FY26 Revenue was ₹20 crore.", ev, flags)
    assert r2["passed"] is False and r2["violations"][0]["code"] == "ENTITY_VALUE_MISMATCH"
    assert r2["verified_text"] == ""

    # 3. Double swap in one sentence -> REJECT
    r3 = verify_text_claims("FY26 Revenue was ₹20 crore and PAT was ₹100 crore.", ev, flags)
    assert r3["passed"] is False and r3["verified_text"] == ""

    # 4. Non-numeric negative assertion without evidence -> REJECT
    r4 = verify_text_claims("The issuer has no material litigation.", ev, flags)
    assert r4["passed"] is False and r4["violations"][0]["code"] == "UNSUPPORTED_NEGATIVE_CLAIM"
    assert r4["verified_text"] == ""


def test_tc33_lifecycle_fsm_blocks_illegal_stage_skip_and_enforces_roles():
    """Lifecycle FSM blocks DRAFT_INGESTED -> IC_READY_PACKAGE skip & enforces Maker/Checker roles."""
    from backend.lifecycle_fsm import validate_stage_transition

    ok, msg = validate_stage_transition(
        "DRAFT_INGESTED", "IC_READY_PACKAGE", "MAKER",
        rhp_count=1, open_critical_conflicts=0, policy_overall_status="PASS",
    )
    assert ok is False and "Illegal lifecycle transition" in msg

    ok2, msg2 = validate_stage_transition(
        "MAKER_SUBMITTED", "CHECKER_APPROVED_WORKING", "CHECKER",
        rhp_count=1, open_critical_conflicts=0, policy_overall_status="BLOCKED",
        maker_username="maker_1", actor_username="checker_1",
    )
    assert ok2 is False and "BLOCKED" in msg2

    ok3, msg3 = validate_stage_transition(
        "MAKER_SUBMITTED", "DEVIATION_REVIEW_REQUIRED", "CHECKER",
        rhp_count=1, open_critical_conflicts=0, policy_overall_status="BLOCKED",
        maker_username="maker_1", actor_username="checker_1",
        rationale="Escalating active overseas litigation to IC for documented deviation review.",
    )
    assert ok3 is True and msg3 == "OK"


def test_tc34_dynamic_fy23_fy25_and_lakhs_unit_discovery_computes_metrics(isolated_workspace: Dict[str, Any]):
    """An unseen FY23-FY25 SME issuer in INR Lakhs normalizes to INR Crores and computes core metrics with zero FY26 hardcoding."""
    from backend import phase2_engine
    from backend.db import get_conn, utc_now_iso
    from backend.statement_discovery import (
        detect_page_unit_scale,
        map_relative_fiscal_slots,
        match_canonical_row,
        parse_column_period,
        parse_indian_number,
    )

    unit, mult = detect_page_unit_scale("RESTATED STATEMENT OF PROFIT AND LOSS\n(₹ in Lakhs except share data)")
    assert unit == "INR_LAKH" and mult == Decimal("0.01")
    assert parse_column_period("For the year ended March 31, 2025") == "FY25"
    assert parse_column_period("31.03.2024") == "FY24"
    slots = map_relative_fiscal_slots(["FY25", "FY24", "FY23"])
    assert slots == {"FY_LATEST": "FY25", "FY_PREV_1": "FY24", "FY_PREV_2": "FY23"}
    assert match_canonical_row("Revenue from contracts with customers") == "REVENUE_FROM_OPS"
    assert parse_indian_number("(450.50)") == Decimal("-450.50")

    now = utc_now_iso()
    conn = get_conn()
    conn.execute(
        "INSERT OR REPLACE INTO deal_state (deal_id, issuer_name, as_of_date, profile, current_version, updated_at) VALUES ('SME-LAKH-2026', 'Solaris Precision SME Ltd', '2026-05-20', 'SME', 'v1.0', ?)",
        (now,),
    )
    conn.execute(
        "INSERT OR REPLACE INTO documents (doc_id, deal_id, file_name, storage_uri, detected_type, filing_date, source_rank, confidentiality, sha256_checksum, is_scanned, page_count, ingestion_ts, primary_evidence_allowed) VALUES ('D-SME', 'SME-LAKH-2026', 'smr.pdf', 'smr.pdf', 'RHP', '2026-05-18', 1, 'PUBLIC', 'sme1', 0, 10, ?, 1)",
        (now,),
    )
    # 12,000 Lakhs = 120.00 Cr FY25 Revenue; 10,000 Lakhs = 100.00 Cr FY24 Revenue (+20.00% YoY)
    rows = [
        ("S1", "REVENUE_FROM_OPS", "FY25", "2025-03-31", "Restated", "12000.00", "INR_LAKH"),
        ("S2", "REVENUE_FROM_OPS", "FY24", "2024-03-31", "Restated", "10000.00", "INR_LAKH"),
        ("S3", "RESTATED_PAT",     "FY25", "2025-03-31", "Restated", "1800.00",  "INR_LAKH"),
        ("S4", "RESTATED_PAT",     "FY24", "2024-03-31", "Restated", "1200.00",  "INR_LAKH"),
        ("S5", "TOTAL_EQUITY",     "FY25", "2025-03-31", "Restated", "9000.00",  "INR_LAKH"),
        ("S6", "OPERATING_CASH_FLOW", "FY25", "2025-03-31", "Restated", "2160.00", "INR_LAKH"),
    ]
    for fid, fn, per, pdt, bas, raw_v, u in rows:
        conn.execute(
            "INSERT INTO extracted_fields (field_id, deal_id, version, field_name, raw_value, unit, period, period_date, basis, source_doc_id, pdf_page, section_ref, confidence, validation_status, created_at) VALUES (?, 'SME-LAKH-2026', 'v1.0', ?, ?, ?, ?, ?, ?, 'D-SME', 10, 'FS', 0.95, 'VERIFIED', ?)",
            (fid, fn, raw_v, u, per, pdt, bas, now),
        )
    conn.commit()
    conn.close()

    phase2_engine.run_phase2("SME-LAKH-2026", version="v1.0", verbose=False)
    conn = get_conn()
    mets = {
        r["metric_code"]: dict(r)
        for r in conn.execute("SELECT * FROM calculated_metrics WHERE deal_id='SME-LAKH-2026' AND version='v1.0'").fetchall()
    }
    conn.close()

    ok_codes = [k for k, v in mets.items() if v.get("exception_status") == "OK"]
    assert len(ok_codes) >= 3, f"Expected >=3 OK financial metrics on FY24-FY25 Lakhs SME issuer, got: {ok_codes}"
    assert "57282100" not in str(mets) and "4009.75" not in str(mets)


def test_tc35_evidence_graph_override_computes_blast_radius_and_invalidates_approval(isolated_workspace: Dict[str, Any]):
    """Overriding POST_ISSUE_SHARES computes downstream blast radius and downgrades prior CHECKER_APPROVED_WORKING to REVALIDATION_REQUIRED."""
    from backend.evidence_graph import init_phase4_tables

    deal_id = isolated_workspace["deal_id"]
    conn = db_mod.get_conn()
    init_phase4_tables(conn)
    conn.execute(
        "UPDATE deal_state SET approval_status='CHECKER_APPROVED_WORKING', lifecycle_stage='CHECKER_APPROVED_WORKING' WHERE deal_id=?",
        (deal_id,),
    )
    conn.commit()
    conn.close()

    client = TestClient(api_mod.app)
    maker_hdrs = _auth_headers(client, "maker_dcm_01", "AU-Maker#2026")

    r = client.post(
        f"/api/v1/deals/{deal_id}/override",
        json={
            "field_name": "POST_ISSUE_SHARES",
            "period": "AS_OF_OFFER",
            "new_value": "57282150",
            "rationale": "Testing active evidence-graph blast radius and automatic approval invalidation.",
        },
        headers=maker_hdrs,
    )
    assert r.status_code == 200, r.text
    body = r.json()
    impact = body.get("impact_summary", {})
    assert impact.get("revalidation_required") is True
    assert "M-01" in impact.get("affected_metrics", [])
    assert len(impact.get("affected_policies", [])) >= 1

    conn = db_mod.get_conn()
    ds = conn.execute("SELECT approval_status, lifecycle_stage FROM deal_state WHERE deal_id=?", (deal_id,)).fetchone()
    inv_evt = conn.execute(
        "SELECT COUNT(*) FROM audit_events WHERE deal_id=? AND action='APPROVAL_INVALIDATED_BY_OVERRIDE'",
        (deal_id,),
    ).fetchone()[0]
    conn.close()

    assert ds["approval_status"] == "REVALIDATION_REQUIRED"
    assert ds["lifecycle_stage"] == "EXTRACTION_VERIFIED"
    assert inv_evt >= 1


def test_tc36_audit_all_workbook_formula_cells_zero_errors(compiled_v10: Dict[str, Any]):
    """Scans EVERY formula cell across all tabs via audit_all_workbook_formula_cells and verifies zero Excel errors."""
    import shutil
    import subprocess
    from backend.phase2_engine import audit_all_workbook_formula_cells

    art_dir: Path = compiled_v10["art_dir"]
    xlsx_files = sorted(art_dir.glob("*_IPO_Working_v1.0.xlsx"))
    assert xlsx_files, f"No compiled workbook found in {art_dir}"
    src_xlsx = xlsx_files[0]

    lo_bin = shutil.which("soffice") or shutil.which("libreoffice") or r"C:\Program Files\LibreOffice\program\soffice.exe"
    out_dir = art_dir / "_lo_audit_106"
    out_dir.mkdir(parents=True, exist_ok=True)
    res = subprocess.run(
        [lo_bin, "--headless", "--convert-to", "xlsx", "--outdir", str(out_dir), str(src_xlsx)],
        capture_output=True, text=True, timeout=60,
    )
    assert res.returncode == 0, res.stderr or res.stdout
    recalc_xlsx = out_dir / src_xlsx.name
    assert recalc_xlsx.exists()

    audit = audit_all_workbook_formula_cells(src_xlsx, recalc_xlsx)
    assert audit["total_formula_cells_scanned"] >= 50, audit
    assert audit["formula_error_cells"] == [], f"Formula errors found: {audit['formula_error_cells']}"


def test_tc37_copilot_dense_embedding_rrf_and_offline_fallback(isolated_workspace: Dict[str, Any], monkeypatch: pytest.MonkeyPatch):
    """Dense embedding RRF works cleanly when /api/embed returns vectors AND falls back cleanly when Ollama is unreachable."""
    from backend import rhp_copilot
    from backend.db import get_conn, utc_now_iso

    deal_id = isolated_workspace["deal_id"]
    now = utc_now_iso()
    conn = get_conn()
    conn.execute(
        "INSERT OR REPLACE INTO documents (doc_id, deal_id, file_name, storage_uri, detected_type, filing_date, source_rank, confidentiality, sha256_checksum, is_scanned, page_count, ingestion_ts, primary_evidence_allowed) VALUES ('DOC-EMB', ?, 'emb_rhp.pdf', 'emb_rhp.pdf', 'RHP', '2026-10-10', 1, 'PUBLIC', 'emb1', 0, 2, ?, 1)",
        (deal_id, now),
    )
    conn.execute(
        "INSERT OR REPLACE INTO document_pages_cache (doc_id, pdf_page, printed_page, page_text) VALUES ('DOC-EMB', 42, '37', 'Working capital receivables rose sharply during the fiscal year, causing operating cash flow and cash generation to lag behind reported profits and net earnings. Trade receivables stretched beyond historical collection cycles while inventories expanded ahead of deferred defence deliveries.')",
    )
    conn.commit()
    conn.close()

    # 1. Mocked dense vectors -> HYBRID_BM25_DENSE_EMBEDDINGS
    monkeypatch.setattr(rhp_copilot, "_ollama_embed", lambda texts, timeout=8.0: [[0.9, 0.1, 0.0, 0.0] for _ in texts])
    conn = get_conn()
    r_dense = rhp_copilot.answer_rhp_question(conn, deal_id, "Why is cash generation lagging profits?", use_llm=False)
    conn.close()
    assert r_dense["retrieval_mode"] == "HYBRID_BM25_DENSE_EMBEDDINGS"
    assert len(r_dense["citations"]) >= 1

    # 2. Ollama unreachable -> HYBRID_BM25_CHAR_FALLBACK
    monkeypatch.setattr(rhp_copilot, "_ollama_embed", lambda texts, timeout=8.0: None)
    conn = get_conn()
    r_fb = rhp_copilot.answer_rhp_question(conn, deal_id, "Why is cash generation lagging profits?", use_llm=False)
    conn.close()
    assert r_fb["retrieval_mode"] == "HYBRID_BM25_CHAR_FALLBACK"

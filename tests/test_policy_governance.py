from __future__ import annotations

import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import backend.api_server as api_mod
import backend.bank_desk as desk_mod
import backend.db as db_mod
from backend.policy_governance import (
    evaluate_ocr_policy_candidates,
    get_policy_governance_status,
    init_policy_governance_tables,
    record_qualitative_review,
    validate_exposure_inputs,
)


def _bind_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    db_path = tmp_path / "pg_test.db"

    def _conn(path=None):
        c = sqlite3.connect(path or db_path)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode = WAL;")
        return c

    monkeypatch.setattr(db_mod, "DB_PATH", db_path)
    monkeypatch.setattr(db_mod, "get_conn", _conn)
    monkeypatch.setattr(api_mod, "DB_PATH", db_path)
    monkeypatch.setattr(api_mod, "get_conn", _conn)
    conn = db_mod.init_all_tables()
    init_policy_governance_tables(conn)
    now = db_mod.utc_now_iso()
    conn.execute(
        "INSERT OR REPLACE INTO deal_state (deal_id, issuer_name, as_of_date, profile, current_version, updated_at) VALUES ('PG-MB-1', 'Mainboard Corp', '2026-10-15', 'MAINBOARD', 'v1.0', ?)",
        (now,),
    )
    conn.execute(
        "INSERT OR REPLACE INTO deal_state (deal_id, issuer_name, as_of_date, profile, current_version, updated_at) VALUES ('PG-SME-1', 'SME Corp', '2026-10-15', 'SME', 'v1.0', ?)",
        (now,),
    )
    conn.commit()
    conn.close()
    desk_mod.init_bank_desk_tables()
    return db_path


def _insert_ocr(conn: sqlite3.Connection, item_id: str, deal_id: str, anchor: str, val: str, status: str, reason: str = ""):
    now = db_mod.utc_now_iso()
    conn.execute(
        """
        INSERT OR REPLACE INTO ocr_review_items
            (item_id, deal_id, version, source_file, pdf_page, clause_anchor, extracted_text,
             extracted_value, s_ocr, s_agree, s_tie_out, confidence, crop_png_path,
             validation_status, reviewer_id, reviewer_reason, updated_at)
        VALUES (?, ?, 'v1.0', 'policy.pdf', 5, ?, ?, ?, 0.99, 1.0, 1.0, 0.95, 'crop.png', ?, 'rev_01', ?, ?)
        """,
        (item_id, deal_id, anchor, val, val, status, reason, now),
    )
    conn.commit()


def test_mainboard_ocr_missing_rejected_contradictory_and_approved(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    _bind_db(tmp_path, monkeypatch)
    conn = db_mod.get_conn()

    # 1. Missing
    r_miss = evaluate_ocr_policy_candidates(conn, "PG-MB-1", "v1.0", "MAINBOARD")
    assert r_miss["all_approved"] is False
    assert all(c["status"] == "MISSING" for c in r_miss["candidates"])

    # 2. Rejected
    _insert_ocr(conn, "OCR-POLICY-POL05", "PG-MB-1", "POL-05 (Holding)", "less than 1%", "REJECTED", "Clause unclear")
    _insert_ocr(conn, "OCR-POLICY-POL06", "PG-MB-1", "POL-06 (Group)", "at most 50 crore", "HUMAN_VERIFIED")
    _insert_ocr(conn, "OCR-POLICY-POL07", "PG-MB-1", "POL-07 (SL)", "5%", "HUMAN_VERIFIED")
    r_rej = evaluate_ocr_policy_candidates(conn, "PG-MB-1", "v1.0", "MAINBOARD")
    assert r_rej["all_approved"] is False and r_rej["has_rejected"] is True

    # 3. Contradictory threshold (2% instead of 1%)
    _insert_ocr(conn, "OCR-POLICY-POL05", "PG-MB-1", "POL-05 (Holding)", "less than 2%", "HUMAN_VERIFIED")
    r_con = evaluate_ocr_policy_candidates(conn, "PG-MB-1", "v1.0", "MAINBOARD")
    assert r_con["all_approved"] is False and r_con["has_contradictory"] is True

    # 4. Contradictory duplicate verified candidates
    _insert_ocr(conn, "OCR-POLICY-POL05", "PG-MB-1", "POL-05 (Holding)", "less than 1%", "HUMAN_VERIFIED")
    _insert_ocr(conn, "OCR-POLICY-POL05-B", "PG-MB-1", "POL-05 (Holding Dup)", "less than 3%", "HUMAN_VERIFIED")
    r_dup = evaluate_ocr_policy_candidates(conn, "PG-MB-1", "v1.0", "MAINBOARD")
    assert r_dup["all_approved"] is False and r_dup["has_contradictory"] is True

    # 5. Clean approved Mainboard set
    conn.execute("DELETE FROM ocr_review_items WHERE item_id='OCR-POLICY-POL05-B'")
    conn.commit()
    r_ok = evaluate_ocr_policy_candidates(conn, "PG-MB-1", "v1.0", "MAINBOARD")
    assert r_ok["all_approved"] is True
    conn.close()


def test_sme_ocr_policy_coverage_separate_from_mainboard(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    _bind_db(tmp_path, monkeypatch)
    conn = db_mod.get_conn()
    # Mainboard approvals must NOT satisfy SME rules
    _insert_ocr(conn, "OCR-POLICY-POL05", "PG-SME-1", "POL-05 (Holding)", "less than 1%", "HUMAN_VERIFIED")
    _insert_ocr(conn, "OCR-POLICY-POL06", "PG-SME-1", "POL-06 (Group)", "at most 50 crore", "HUMAN_VERIFIED")
    _insert_ocr(conn, "OCR-POLICY-POL07", "PG-SME-1", "POL-07 (SL)", "5%", "HUMAN_VERIFIED")
    r_bad = evaluate_ocr_policy_candidates(conn, "PG-SME-1", "v1.0", "SME")
    assert r_bad["all_approved"] is False

    _insert_ocr(conn, "OCR-POLICY-SME01", "PG-SME-1", "POL-SME-01 (Profit)", "at least 2 years", "HUMAN_VERIFIED")
    _insert_ocr(conn, "OCR-POLICY-SME02", "PG-SME-1", "POL-SME-02 (Float)", "at least 20%", "HUMAN_VERIFIED")
    _insert_ocr(conn, "OCR-POLICY-SME03", "PG-SME-1", "POL-SME-03 (Holding)", "below 5%", "HUMAN_VERIFIED")
    _insert_ocr(conn, "OCR-POLICY-SME06", "PG-SME-1", "POL-SME-06 (SL)", "5%", "HUMAN_VERIFIED")
    r_ok = evaluate_ocr_policy_candidates(conn, "PG-SME-1", "v1.0", "SME")
    assert r_ok["all_approved"] is True
    conn.close()


def test_exposure_validation_flags_seed_stale_contradictory_and_clean(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    _bind_db(tmp_path, monkeypatch)
    conn = db_mod.get_conn()

    # 1. Default DEMO seed is SANDBOX_SEED -> NEEDS_VERIFICATION
    e_seed = validate_exposure_inputs(conn, "PG-MB-1")
    assert e_seed["status"] == "NEEDS_VERIFICATION"
    assert any(f["code"] == "UNVERIFIED_EXPOSURE_PROVENANCE" for f in e_seed["findings"])

    # 2. Stale authorized record
    old_ts = (datetime.now(timezone.utc) - timedelta(days=45)).isoformat()
    conn.execute("UPDATE bank_capital_config SET provenance='AUTHORIZED_BANK_RECORD', as_of_utc=? WHERE id=1", (old_ts,))
    conn.commit()
    e_stale = validate_exposure_inputs(conn, "PG-MB-1")
    assert any(f["code"] == "STALE_EXPOSURE_BASELINE" for f in e_stale["findings"])

    # 3. Fresh authorized record -> VALIDATED
    fresh_ts = datetime.now(timezone.utc).isoformat()
    conn.execute("UPDATE bank_capital_config SET provenance='AUTHORIZED_BANK_RECORD', as_of_utc=? WHERE id=1", (fresh_ts,))
    conn.commit()
    e_ok = validate_exposure_inputs(conn, "PG-MB-1")
    assert e_ok["status"] == "VALIDATED" and e_ok["findings"] == []

    # 4. Contradictory uploaded CME_SUMMARY field -> BLOCKED
    conn.execute(
        "INSERT INTO extracted_fields (field_id, deal_id, version, field_name, raw_value, unit, period, period_date, basis, source_doc_id, pdf_page, section_ref, confidence, validation_status, created_at) VALUES ('CF1', 'PG-MB-1', 'v1.0', 'CME_TIER1_CAPITAL_CR', '12000.00', 'INR_Cr', 'AS_OF_CME', '2026-10-01', 'STATIC', 'D1', 1, 'CME', 0.99, 'VERIFIED', ?)",
        (fresh_ts,),
    )
    conn.commit()
    e_con = validate_exposure_inputs(conn, "PG-MB-1")
    assert e_con["status"] == "BLOCKED"
    assert any(f["code"] == "EXPOSURE_CONTRADICTION" for f in e_con["findings"])
    conn.close()


def test_qualitative_review_contradiction_rejection_and_api_rbac(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    _bind_db(tmp_path, monkeypatch)
    conn = db_mod.get_conn()
    # Contradictory approval blocked when litigation flag is true
    with pytest.raises(RuntimeError, match="CONTRADICTORY_EVIDENCE"):
        record_qualitative_review(
            conn, "PG-MB-1", "v1.0", "MAINBOARD", "POL-09", "APPROVED",
            "RHP p.420", "Claiming clean litigation despite active court suit flag.",
            "checker_dcm_02", "CHECKER", has_material_litigation=True,
        )

    # Rejection recorded cleanly and blocks readiness
    rev = record_qualitative_review(
        conn, "PG-MB-1", "v1.0", "MAINBOARD", "POL-10", "REJECTED",
        "Rating Rationale p.3", "Payment default identified in FY24 audited note.",
        "checker_dcm_02", "CHECKER", has_payment_default=True,
    )
    assert rev["determination"] == "REJECTED"
    stat = get_policy_governance_status(conn, "PG-MB-1", "v1.0", "MAINBOARD")
    assert stat["qualitative_has_rejected"] is True and stat["ready_for_approval"] is False
    conn.close()

    client = TestClient(api_mod.app)
    r_login_m = client.post("/api/v1/auth/login", json={"username": "maker_dcm_01", "password": "AU-Maker#2026"})
    r_login_a = client.post("/api/v1/auth/login", json={"username": "auditor_acb_01", "password": "AU-Auditor#2026"})
    m_hdrs = {"Authorization": f"Bearer {r_login_m.json()['access_token']}"}
    a_hdrs = {"Authorization": f"Bearer {r_login_a.json()['access_token']}"}

    assert client.get("/api/v1/deals/PG-MB-1/policy/governance").status_code == 401
    assert client.get("/api/v1/deals/PG-MB-1/policy/governance", headers=a_hdrs).status_code == 403
    r_gov = client.get("/api/v1/deals/PG-MB-1/policy/governance", headers=m_hdrs)
    assert r_gov.status_code == 200 and r_gov.json()["ready_for_approval"] is False

    r_bad = client.post(
        "/api/v1/deals/PG-MB-1/policy/qualitative-review",
        json={"rule_id": "POL-11", "determination": "APPROVED", "evidence_ref": "x", "rationale": "short"},
        headers=m_hdrs,
    )
    assert r_bad.status_code == 400

    r_ok = client.post(
        "/api/v1/deals/PG-MB-1/policy/qualitative-review",
        json={
            "rule_id": "POL-11",
            "determination": "APPROVED",
            "evidence_ref": "NSE/BSE Filing p.1",
            "rationale": "Confirmed mainboard listing eligibility on both BSE and NSE.",
        },
        headers=m_hdrs,
    )
    assert r_ok.status_code == 200 and r_ok.json()["audit_hash"]

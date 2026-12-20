from __future__ import annotations

import hashlib
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import backend.api_server as api_mod
import backend.bank_desk as desk_mod
import backend.chart_builder as chart_mod
import backend.db as db_mod
import backend.exception_report as exc_mod
import backend.phase2_engine as p2_mod
import backend.phase3_ocr_and_ic as p3_mod
from backend.arbitrator import detect_cross_doc_conflicts, detect_stale_snapshots
from backend.evidence_graph import init_phase4_tables
from backend.policy_governance import init_policy_governance_tables
from backend.version_snapshots import read_snapshot_file


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _login(client: TestClient, username: str, password: str) -> Dict[str, str]:
    r = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _setup_e2e_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, deal_id: str = "E2E-IPO-2026") -> Dict[str, Any]:
    tmp_db = tmp_path / "e2e_au_nirnay.db"
    tmp_art = tmp_path / "artifacts"
    tmp_crops = tmp_art / "crops"
    tmp_charts = tmp_art / "charts"
    tmp_uploads = tmp_path / "uploads"
    for d in (tmp_art, tmp_crops, tmp_charts, tmp_uploads):
        d.mkdir(parents=True, exist_ok=True)

    def _conn(path=None):
        c = sqlite3.connect(path or tmp_db)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode = WAL;")
        return c

    monkeypatch.setattr(db_mod, "DB_PATH", tmp_db)
    monkeypatch.setattr(db_mod, "ARTIFACTS_DIR", tmp_art)
    monkeypatch.setattr(db_mod, "CROPS_DIR", tmp_crops)
    monkeypatch.setattr(db_mod, "UPLOAD_DIR", tmp_uploads)
    monkeypatch.setattr(db_mod, "get_conn", _conn)

    monkeypatch.setattr(p2_mod, "ARTIFACTS_DIR", tmp_art)
    monkeypatch.setattr(p3_mod, "ARTIFACTS_DIR", tmp_art)
    monkeypatch.setattr(p3_mod, "CROPS_DIR", tmp_crops)
    monkeypatch.setattr(exc_mod, "ARTIFACTS_DIR", tmp_art)
    monkeypatch.setattr(chart_mod, "CHARTS_DIR", tmp_charts)

    monkeypatch.setattr(api_mod, "DB_PATH", tmp_db)
    monkeypatch.setattr(api_mod, "ARTIFACTS_DIR", tmp_art)
    monkeypatch.setattr(api_mod, "CROPS_DIR", tmp_crops)
    monkeypatch.setattr(api_mod, "UPLOAD_DIR", tmp_uploads)
    monkeypatch.setattr(api_mod, "get_conn", _conn)

    conn = db_mod.init_all_tables()
    init_phase4_tables(conn)
    init_policy_governance_tables(conn)
    desk_mod.init_bank_desk_tables()

    now = db_mod.utc_now_iso()
    conn.execute(
        """
        INSERT OR REPLACE INTO deal_state
            (deal_id, issuer_name, as_of_date, profile, current_version, overall_policy_status,
             approval_status, lifecycle_stage, proposed_bid_cr, expected_qib_oversub_x, updated_at)
        VALUES (?, 'E2E Precision Systems Ltd', '2026-10-15', 'MAINBOARD', 'v1.0', 'BLOCKED',
                'IN_REVIEW', 'EXTRACTION_VERIFIED', '25.00', '25.0', ?)
        """,
        (deal_id, now),
    )
    rhp_file = tmp_uploads / "E2E_RHP.pdf"
    rhp_file.write_bytes(b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n")
    conn.execute(
        """
        INSERT INTO documents
            (doc_id, deal_id, file_name, storage_uri, detected_type, filing_date, source_rank,
             confidentiality, sha256_checksum, is_scanned, page_count, ingestion_ts, primary_evidence_allowed)
        VALUES ('E2E-DOC-RHP', ?, 'E2E_RHP.pdf', ?, 'RHP', '2026-10-10', 1,
                'PUBLIC', ?, 0, 5, ?, 1)
        """,
        (deal_id, str(rhp_file), _sha256(rhp_file.read_bytes()), now),
    )

    seed_fields = [
        ("REVENUE_FROM_OPS", "362.65", "INR_Cr", "FY26", "2026-03-31", "CONSOLIDATED"),
        ("REVENUE_FROM_OPS", "469.08", "INR_Cr", "FY25", "2025-03-31", "CONSOLIDATED"),
        ("REVENUE_FROM_OPS", "400.00", "INR_Cr", "FY24", "2024-03-31", "STANDALONE"),
        ("TOTAL_INCOME", "375.00", "INR_Cr", "FY26", "2026-03-31", "CONSOLIDATED"),
        ("RESTATED_PAT", "50.88", "INR_Cr", "FY26", "2026-03-31", "CONSOLIDATED"),
        ("RESTATED_PAT", "72.76", "INR_Cr", "FY25", "2025-03-31", "CONSOLIDATED"),
        ("RESTATED_PAT", "68.54", "INR_Cr", "FY24", "2024-03-31", "STANDALONE"),
        ("RESTATED_PBT", "68.00", "INR_Cr", "FY26", "2026-03-31", "CONSOLIDATED"),
        ("FINANCE_COSTS", "12.00", "INR_Cr", "FY26", "2026-03-31", "CONSOLIDATED"),
        ("DEPRECIATION", "10.00", "INR_Cr", "FY26", "2026-03-31", "CONSOLIDATED"),
        ("OTHER_INCOME", "5.00", "INR_Cr", "FY26", "2026-03-31", "CONSOLIDATED"),
        ("TOTAL_EQUITY", "300.00", "INR_Cr", "FY26", "2026-03-31", "CONSOLIDATED"),
        ("SHORT_TERM_BORROWINGS", "50.00", "INR_Cr", "FY26", "2026-03-31", "CONSOLIDATED"),
        ("LONG_TERM_BORROWINGS", "20.00", "INR_Cr", "FY26", "2026-03-31", "CONSOLIDATED"),
        ("SHORT_TERM_BORROWINGS", "60.00", "INR_Cr", "Q1_FY27", "2026-06-30", "CONSOLIDATED"),
        ("CASH_AND_BANK", "30.00", "INR_Cr", "FY26", "2026-03-31", "CONSOLIDATED"),
        ("OTHER_BANK_BALANCES", "10.00", "INR_Cr", "FY26", "2026-03-31", "CONSOLIDATED"),
        ("DILUTED_EPS", "9.35", "INR", "FY26", "2026-03-31", "CONSOLIDATED"),
        ("DILUTED_EPS", "-1.20", "INR", "Q1_FY27", "2026-06-30", "CONSOLIDATED"),
        ("POST_ISSUE_SHARES", "50000000", "SHARES", "AS_OF_OFFER", "2026-10-10", "OFFER_BASIS"),
        ("OFS_SHARES", "10000000", "SHARES", "AS_OF_OFFER", "2026-10-10", "OFFER_BASIS"),
        ("FRESH_ISSUE_SHARES", "0", "SHARES", "AS_OF_OFFER", "2026-10-10", "OFFER_BASIS"),
        ("CAP_PRICE", "500", "INR", "AS_OF_OFFER", "2026-10-10", "OFFER_BASIS"),
        ("FLOOR_PRICE", "475", "INR", "AS_OF_OFFER", "2026-10-10", "OFFER_BASIS"),
        ("BID_LOT_SIZE", "30", "SHARES", "AS_OF_OFFER", "2026-10-10", "OFFER_BASIS"),
        ("CREDIT_RATING", "BBB+/Stable", "TEXT", "AS_OF_OFFER", "2026-10-10", "STATIC"),
        ("PEER_DISCLOSURE_DATE", "2026-10-07", "DATE", "AS_OF_OFFER", "2026-10-07", "STATIC"),
        ("ANCHOR_TOTAL_SHARES", "3000000", "SHARES", "AS_OF_OFFER", "2026-10-14", "OFFER_BASIS"),
        ("TRACK_RECORD_YEARS", "12", "YEARS", "AS_OF_OFFER", "2026-10-10", "STATIC"),
    ]
    for i, (fn, val, unit, per, pdt, bas) in enumerate(seed_fields):
        conn.execute(
            """
            INSERT INTO extracted_fields
                (field_id, deal_id, version, field_name, raw_value, unit, period, period_date,
                 basis, source_doc_id, printed_page, pdf_page, section_ref, confidence,
                 validation_status, created_at)
            VALUES (?, ?, 'v1.0', ?, ?, ?, ?, ?, ?, 'E2E-DOC-RHP', '10', 10, 'FS', 0.99, 'VERIFIED', ?)
            """,
            (f"E2E-F-{i}", deal_id, fn, val, unit, per, pdt, bas, now),
        )
    conn.commit()
    conn.close()
    return {"deal_id": deal_id, "db_path": tmp_db, "art_dir": tmp_art, "uploads": tmp_uploads}


def test_e2e_rejection_override_v11_and_immutable_v10_snapshot(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """E2E: v1.0 compile -> Maker submit -> Checker reject -> Override -> v1.1 recompile -> v1.0 bytes stay identical & audit intact."""
    env = _setup_e2e_env(tmp_path, monkeypatch)
    deal_id = env["deal_id"]
    p2_mod.run_phase2(deal_id=deal_id, version="v1.0", actor_id="maker_dcm_01", verbose=False)
    p3_mod.run_phase3(deal_id=deal_id, version="v1.0", actor_id="maker_dcm_01", use_llm=False, skip_ocr=True, reuse_narratives=False, verbose=False)

    client = TestClient(api_mod.app)
    maker = _login(client, "maker_dcm_01", "AU-Maker#2026")
    checker = _login(client, "checker_dcm_02", "AU-Checker#2026")

    # 1a. Submitting with open CRITICAL/HIGH exceptions MUST be blocked (409)
    r_sub_blk = client.post(
        f"/api/v1/deals/{deal_id}/approve",
        json={"action": "SUBMIT_DRAFT", "rationale": "Attempting submit before resolving exceptions."},
        headers=maker,
    )
    assert r_sub_blk.status_code == 409, r_sub_blk.text

    # 1b. Resolve open CRITICAL/HIGH exceptions, then Maker submits v1.0 (seals snapshot)
    conn = db_mod.get_conn()
    conn.execute(
        "UPDATE exceptions SET adjudication_status='RESOLVED', reviewer_id='maker_dcm_01', rationale='Resolved for E2E submission test.', resolved_at=? WHERE deal_id=? AND version='v1.0'",
        (db_mod.utc_now_iso(), deal_id),
    )
    conn.commit()
    conn.close()

    # Regenerate outputs after resolving exceptions so artifacts bind cleanly to current inputs
    p2_mod.run_phase2(deal_id=deal_id, version="v1.0", actor_id="maker_dcm_01", verbose=False)
    p3_mod.run_phase3(deal_id=deal_id, version="v1.0", actor_id="maker_dcm_01", use_llm=False, skip_ocr=True, reuse_narratives=True, verbose=False)

    r_sub = client.post(
        f"/api/v1/deals/{deal_id}/approve",
        json={"action": "SUBMIT_DRAFT", "rationale": "Submitting v1.0 working package for review."},
        headers=maker,
    )
    assert r_sub.status_code == 200, r_sub.text

    # Capture sealed v1.0 Excel checksum directly via authenticated download
    r_v10_xlsx = client.get(f"/api/v1/deals/{deal_id}/download/excel?version=v1.0", headers=maker)
    assert r_v10_xlsx.status_code == 200 and r_v10_xlsx.content[:2] == b"PK"
    v10_sha_before = _sha256(r_v10_xlsx.content)

    # 2. Checker rejects / returns v1.0 for correction
    r_ret = client.post(
        f"/api/v1/deals/{deal_id}/approve",
        json={"action": "RETURN_FOR_CORRECTION", "rationale": "Please verify cap price adjustment and resubmit updated draft."},
        headers=checker,
    )
    assert r_ret.status_code == 200, r_ret.text
    assert r_ret.json()["approval_status"] == "RETURNED_FOR_CORRECTION"

    # 3. Maker records override (creates v1.1) and regenerates v1.1
    r_ov = client.post(
        f"/api/v1/deals/{deal_id}/overrides",
        json={
            "field_name": "CAP_PRICE",
            "period": "AS_OF_OFFER",
            "override_value": "520",
            "unit": "INR",
            "reason": "Corrected upper price band per addendum filing.",
        },
        headers=maker,
    )
    assert r_ov.status_code == 200, r_ov.text
    assert r_ov.json()["applies_to_version"] == "v1.1"
    assert "M-01" in r_ov.json()["impact_summary"]["affected_metrics"]

    p2_mod.run_phase2(deal_id=deal_id, version="v1.1", actor_id="maker_dcm_01", verbose=False)
    p3_mod.run_phase3(deal_id=deal_id, version="v1.1", actor_id="maker_dcm_01", use_llm=False, skip_ocr=True, reuse_narratives=True, verbose=False)

    # 4. Historical v1.0 download MUST remain byte-for-byte identical
    r_v10_after = client.get(f"/api/v1/deals/{deal_id}/download/excel?version=v1.0", headers=maker)
    assert r_v10_after.status_code == 200
    assert _sha256(r_v10_after.content) == v10_sha_before

    # 5. Regenerating historical sealed v1.0 MUST be blocked
    with pytest.raises((ValueError, RuntimeError)):
        p2_mod.run_phase2(deal_id=deal_id, version="v1.0", actor_id="maker_dcm_01", verbose=False)

    # 6. Audit hash chain stays intact across entire lifecycle
    conn = db_mod.get_conn()
    chain = db_mod.verify_audit_chain(conn)
    conn.close()
    assert chain["intact"] is True


def test_e2e_role_access_matrix_across_all_roles(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """E2E: Verifies access restrictions for unauthenticated, AUDITOR_READONLY, MAKER, and CHECKER."""
    env = _setup_e2e_env(tmp_path, monkeypatch)
    deal_id = env["deal_id"]
    client = TestClient(api_mod.app)
    maker = _login(client, "maker_dcm_01", "AU-Maker#2026")
    checker = _login(client, "checker_dcm_02", "AU-Checker#2026")
    auditor = _login(client, "auditor_acb_01", "AU-Auditor#2026")

    # Unauthenticated -> 401
    for path in (
        "/api/v1/deals",
        f"/api/v1/deals/{deal_id}/summary",
        f"/api/v1/deals/{deal_id}/download/excel?version=v1.0",
        f"/api/v1/deals/{deal_id}/policy/governance",
    ):
        assert client.get(path).status_code == 401, path

    # Auditor -> 403 on restricted exports, governance & mutations
    assert client.get(f"/api/v1/deals/{deal_id}/download/excel?version=v1.0", headers=auditor).status_code == 403
    assert client.get(f"/api/v1/deals/{deal_id}/policy/governance", headers=auditor).status_code == 403
    assert client.post(f"/api/v1/deals/{deal_id}/approve", json={"action": "SUBMIT_DRAFT"}, headers=auditor).status_code == 403
    assert client.post(
        f"/api/v1/deals/{deal_id}/overrides",
        json={"field_name": "CAP_PRICE", "period": "AS_OF_OFFER", "override_value": "510", "unit": "INR", "reason": "Auditor attempt"},
        headers=auditor,
    ).status_code == 403

    # Maker cannot execute Checker-only actions
    assert client.post(f"/api/v1/deals/{deal_id}/approve", json={"action": "APPROVE_WORKING"}, headers=maker).status_code == 403
    assert client.post(
        "/api/v1/desk/policy/verify",
        json={"policy_version": "AU_POLICY_2026", "policy_source_ref": "Policy p.1"},
        headers=maker,
    ).status_code == 403

    # Checker cannot approve blocked deal as compliance-cleared -> 409
    r_blk = client.post(
        f"/api/v1/deals/{deal_id}/approve",
        json={"action": "APPROVE_WORKING", "rationale": "Attempting approval while blocked."},
        headers=checker,
    )
    assert r_blk.status_code == 409


def test_e2e_stale_snapshot_conflicting_sources_and_basis_isolation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """E2E: Exercises stale PUBLIC_SNAPSHOT (>24h), RHP vs portal conflict, and Standalone vs Consolidated non-conflict."""
    env = _setup_e2e_env(tmp_path, monkeypatch)
    deal_id = env["deal_id"]
    conn = db_mod.get_conn()
    stale_ts = (datetime.now(timezone.utc) - timedelta(hours=40)).isoformat()
    conn.execute(
        """
        INSERT INTO documents
            (doc_id, deal_id, file_name, storage_uri, detected_type, filing_date, source_rank,
             confidentiality, sha256_checksum, is_scanned, page_count, ingestion_ts, retrieval_ts, primary_evidence_allowed)
        VALUES ('E2E-DOC-PORTAL', ?, 'portal_snap.csv', 'portal_snap.csv', 'PUBLIC_SNAPSHOT', '2026-10-12', 5,
                'PUBLIC', 'p1', 0, 1, ?, ?, 1)
        """,
        (deal_id, stale_ts, stale_ts),
    )
    # Conflicting Revenue vs RHP FY26 Consolidated (362.65 Cr)
    conn.execute(
        """
        INSERT INTO extracted_fields
            (field_id, deal_id, version, field_name, raw_value, unit, period, period_date,
             basis, source_doc_id, printed_page, pdf_page, section_ref, confidence,
             validation_status, created_at)
        VALUES ('E2E-F-PORTAL', ?, 'v1.0', 'REVENUE_FROM_OPS', '399.99', 'INR_Cr', 'FY26', '2026-03-31',
                'CONSOLIDATED', 'E2E-DOC-PORTAL', '1', 1, 'PORTAL', 0.90, 'VERIFIED', ?)
        """,
        (deal_id, stale_ts),
    )
    # Same FY24 Standalone vs Consolidated -> MUST NOT conflict
    conn.execute(
        """
        INSERT INTO extracted_fields
            (field_id, deal_id, version, field_name, raw_value, unit, period, period_date,
             basis, source_doc_id, printed_page, pdf_page, section_ref, confidence,
             validation_status, created_at)
        VALUES ('E2E-F-FY24C', ?, 'v1.0', 'REVENUE_FROM_OPS', '430.00', 'INR_Cr', 'FY24', '2024-03-31',
                'CONSOLIDATED', 'E2E-DOC-RHP', '11', 11, 'FS', 0.99, 'VERIFIED', ?)
        """,
        (deal_id, stale_ts),
    )
    conn.commit()

    stale_ex, stale_docs = detect_stale_snapshots(conn, deal_id, ttl_hours=24.0)
    assert len(stale_ex) == 1 and len(stale_docs) == 1
    assert stale_ex[0]["category"] == "STALE_SNAPSHOT"

    conflicts = detect_cross_doc_conflicts(conn, deal_id)
    assert any(c["category"] == "PORTAL_CONFLICT" and "REVENUE_FROM_OPS" in c["base_id"] for c in conflicts)
    assert not any("FY24" in c["base_id"] for c in conflicts)
    conn.close()

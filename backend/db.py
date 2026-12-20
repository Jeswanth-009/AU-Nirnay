from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = Path(os.environ["AU_DB_PATH"]) if os.environ.get("AU_DB_PATH") else (ROOT / "au_nirnay.db")
DB_PATH.parent.mkdir(parents=True, exist_ok=True)
DATA_DIR = ROOT / "data" / "tonbo"
SUB_DIR = ROOT / "data" / "substitutes"
UPLOAD_DIR = ROOT / "data" / "uploads"
CONFIG_DIR = ROOT / "config"
ARTIFACTS_DIR = ROOT / "artifacts"
CROPS_DIR = ARTIFACTS_DIR / "crops"

for _d in (DATA_DIR, SUB_DIR, UPLOAD_DIR, CONFIG_DIR, ARTIFACTS_DIR, CROPS_DIR):
    _d.mkdir(parents=True, exist_ok=True)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def get_conn(db_path: Path = DB_PATH) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL;")
    return conn


def _ensure_column(conn: sqlite3.Connection, table: str, col: str, ddl: str) -> None:
    existing = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    if col not in existing:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")


def init_all_tables(conn: Optional[sqlite3.Connection] = None) -> sqlite3.Connection:
    if conn is None:
        conn = get_conn()

    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS deal_state (
            deal_id TEXT PRIMARY KEY,
            issuer_name TEXT NOT NULL,
            as_of_date TEXT NOT NULL,
            profile TEXT NOT NULL DEFAULT 'MAINBOARD',
            current_version TEXT NOT NULL DEFAULT 'v1.0',
            overall_policy_status TEXT NOT NULL DEFAULT 'BLOCKED',
            approval_status TEXT NOT NULL DEFAULT 'IN_REVIEW',
            maker_id TEXT,
            checker_id TEXT,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS documents (
            doc_id TEXT PRIMARY KEY,
            deal_id TEXT NOT NULL,
            file_name TEXT NOT NULL,
            storage_uri TEXT NOT NULL,
            detected_type TEXT NOT NULL,
            filing_date TEXT,
            source_rank INTEGER NOT NULL,
            confidentiality TEXT NOT NULL,
            sha256_checksum TEXT NOT NULL,
            is_scanned INTEGER NOT NULL,
            page_count INTEGER NOT NULL,
            ingestion_ts TEXT NOT NULL,
            retrieval_ts TEXT,
            version_date TEXT,
            source_owner TEXT DEFAULT 'FILING',
            primary_evidence_allowed INTEGER NOT NULL DEFAULT 1,
            license_flag TEXT DEFAULT 'STANDARD'
        );

        CREATE TABLE IF NOT EXISTS extracted_fields (
            field_id TEXT PRIMARY KEY,
            deal_id TEXT NOT NULL,
            version TEXT NOT NULL,
            field_name TEXT NOT NULL,
            raw_value TEXT NOT NULL,
            unit TEXT NOT NULL,
            period TEXT NOT NULL,
            period_date TEXT NOT NULL,
            basis TEXT NOT NULL,
            source_doc_id TEXT NOT NULL,
            printed_page TEXT,
            pdf_page INTEGER NOT NULL,
            page_offset INTEGER,
            section_ref TEXT NOT NULL,
            bbox_json TEXT,
            s_parser_agree REAL NOT NULL DEFAULT 1.0,
            confidence REAL NOT NULL,
            validation_status TEXT NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS field_overrides (
            override_id TEXT PRIMARY KEY,
            deal_id TEXT NOT NULL,
            version TEXT NOT NULL,
            field_name TEXT NOT NULL,
            period TEXT NOT NULL,
            original_value TEXT,
            override_value TEXT NOT NULL,
            unit TEXT NOT NULL,
            reviewer_id TEXT NOT NULL,
            reason TEXT NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS anchor_allocations (
            alloc_id TEXT PRIMARY KEY,
            deal_id TEXT NOT NULL,
            version TEXT NOT NULL,
            source_doc_id TEXT NOT NULL,
            category TEXT NOT NULL,
            sno INTEGER NOT NULL,
            investor_name TEXT NOT NULL,
            shares INTEGER NOT NULL,
            pdf_page INTEGER NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS listed_peers (
            peer_id TEXT PRIMARY KEY,
            deal_id TEXT NOT NULL,
            version TEXT NOT NULL,
            source_doc_id TEXT NOT NULL,
            company_name TEXT NOT NULL,
            basis TEXT NOT NULL,
            face_value TEXT,
            revenue_cr TEXT,
            eps TEXT,
            nav TEXT,
            pe_ratio TEXT,
            ronw_pct TEXT,
            disclosure_date TEXT,
            printed_page TEXT,
            pdf_page INTEGER NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS narrative_facts (
            fact_id TEXT PRIMARY KEY,
            deal_id TEXT NOT NULL,
            version TEXT NOT NULL,
            source_doc_id TEXT NOT NULL,
            section_key TEXT NOT NULL,
            fact_category TEXT NOT NULL,
            fact_text TEXT NOT NULL,
            printed_page TEXT,
            pdf_page INTEGER NOT NULL,
            engine_used TEXT NOT NULL,
            claim_verified INTEGER NOT NULL DEFAULT 1,
            dropped_claims_json TEXT NOT NULL DEFAULT '[]',
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS calculated_metrics (
            metric_id TEXT PRIMARY KEY,
            deal_id TEXT NOT NULL,
            version TEXT NOT NULL,
            metric_code TEXT NOT NULL,
            sheet_target TEXT NOT NULL,
            excel_cell TEXT NOT NULL,
            metric_name TEXT NOT NULL,
            result_decimal TEXT,
            display_value TEXT NOT NULL,
            formula_excel TEXT NOT NULL,
            libreoffice_value TEXT,
            parity_delta TEXT,
            parity_passed INTEGER NOT NULL,
            lineage_note TEXT NOT NULL,
            exception_status TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS compliance_tests (
            test_id TEXT PRIMARY KEY,
            deal_id TEXT NOT NULL,
            version TEXT NOT NULL,
            rule_id TEXT NOT NULL,
            rule_name TEXT NOT NULL,
            policy_clause TEXT NOT NULL,
            threshold_expr TEXT NOT NULL,
            actual_value TEXT,
            headroom_value TEXT,
            status TEXT NOT NULL,
            reviewer_note TEXT
        );

        CREATE TABLE IF NOT EXISTS exceptions (
            exception_id TEXT PRIMARY KEY,
            deal_id TEXT NOT NULL,
            version TEXT NOT NULL,
            origin TEXT NOT NULL,
            category TEXT NOT NULL,
            severity TEXT NOT NULL,
            detected_condition TEXT NOT NULL,
            competing_values_json TEXT,
            selected_value TEXT,
            adjudication_status TEXT NOT NULL,
            reviewer_id TEXT,
            rationale TEXT,
            resolved_at TEXT
        );

        CREATE TABLE IF NOT EXISTS ocr_review_items (
            item_id TEXT PRIMARY KEY,
            deal_id TEXT NOT NULL,
            version TEXT NOT NULL,
            source_file TEXT NOT NULL,
            pdf_page INTEGER NOT NULL,
            clause_anchor TEXT NOT NULL,
            extracted_text TEXT NOT NULL,
            extracted_value TEXT NOT NULL,
            s_ocr REAL NOT NULL,
            s_agree REAL NOT NULL,
            s_tie_out REAL NOT NULL,
            confidence REAL NOT NULL,
            crop_png_path TEXT NOT NULL,
            validation_status TEXT NOT NULL,
            reviewer_id TEXT,
            reviewer_reason TEXT,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS ic_note_sections (
            section_id TEXT PRIMARY KEY,
            deal_id TEXT NOT NULL,
            version TEXT NOT NULL,
            section_number INTEGER NOT NULL,
            section_name TEXT NOT NULL,
            verified_facts_json TEXT NOT NULL,
            calculated_facts_json TEXT NOT NULL,
            narrative_ai_synth TEXT NOT NULL,
            claim_verifier_passed INTEGER NOT NULL,
            dropped_claims_json TEXT NOT NULL,
            sources_json TEXT NOT NULL,
            reviewer_status TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS reviewer_comments (
            comment_id TEXT PRIMARY KEY,
            deal_id TEXT NOT NULL,
            target_type TEXT NOT NULL,
            target_id TEXT NOT NULL,
            author_id TEXT NOT NULL,
            author_role TEXT NOT NULL,
            body TEXT NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS deal_versions (
            version_pk TEXT PRIMARY KEY,
            deal_id TEXT NOT NULL,
            version TEXT NOT NULL,
            parent_version TEXT,
            created_by TEXT NOT NULL,
            reason TEXT NOT NULL,
            parity_summary TEXT NOT NULL,
            overall_policy TEXT NOT NULL,
            diff_json TEXT NOT NULL DEFAULT '{}',
            artifacts_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS version_snapshots (
            deal_id TEXT NOT NULL,
            version TEXT NOT NULL,
            manifest_json TEXT NOT NULL,
            manifest_sha256 TEXT NOT NULL,
            created_at TEXT NOT NULL,
            PRIMARY KEY (deal_id, version)
        );
        CREATE TABLE IF NOT EXISTS version_snapshot_files (
            deal_id TEXT NOT NULL,
            version TEXT NOT NULL,
            file_key TEXT NOT NULL,
            filename TEXT NOT NULL,
            sha256 TEXT NOT NULL,
            content BLOB NOT NULL,
            PRIMARY KEY (deal_id, version, file_key),
            FOREIGN KEY (deal_id, version) REFERENCES version_snapshots(deal_id, version)
        );
        CREATE TABLE IF NOT EXISTS version_decisions (
            deal_id TEXT NOT NULL,
            version TEXT NOT NULL,
            status TEXT NOT NULL,
            checker_id TEXT NOT NULL,
            rationale TEXT NOT NULL,
            decided_at TEXT NOT NULL,
            snapshot_sha256 TEXT NOT NULL,
            PRIMARY KEY (deal_id, version)
        );
        CREATE TABLE IF NOT EXISTS artifact_evaluation_bindings (
            deal_id TEXT NOT NULL,
            version TEXT NOT NULL,
            artifact_key TEXT NOT NULL,
            artifact_sha256 TEXT NOT NULL,
            evaluation_sha256 TEXT NOT NULL,
            PRIMARY KEY (deal_id, version, artifact_key)
        );
        CREATE TRIGGER IF NOT EXISTS version_snapshots_no_update BEFORE UPDATE ON version_snapshots BEGIN
            SELECT RAISE(ABORT, 'Version snapshot is immutable');
        END;
        CREATE TRIGGER IF NOT EXISTS version_snapshots_no_delete BEFORE DELETE ON version_snapshots BEGIN
            SELECT RAISE(ABORT, 'Version snapshot is immutable');
        END;
        CREATE TRIGGER IF NOT EXISTS version_snapshot_files_no_update BEFORE UPDATE ON version_snapshot_files BEGIN
            SELECT RAISE(ABORT, 'Version snapshot file is immutable');
        END;
        CREATE TRIGGER IF NOT EXISTS version_snapshot_files_no_delete BEFORE DELETE ON version_snapshot_files BEGIN
            SELECT RAISE(ABORT, 'Version snapshot file is immutable');
        END;
        CREATE TRIGGER IF NOT EXISTS version_decisions_no_update BEFORE UPDATE ON version_decisions BEGIN
            SELECT RAISE(ABORT, 'Version decision is immutable');
        END;
        CREATE TRIGGER IF NOT EXISTS version_decisions_no_delete BEFORE DELETE ON version_decisions BEGIN
            SELECT RAISE(ABORT, 'Version decision is immutable');
        END;


        CREATE TABLE IF NOT EXISTS document_pages_cache (
            doc_id TEXT NOT NULL,
            pdf_page INTEGER NOT NULL,
            printed_page TEXT,
            page_text TEXT NOT NULL,
            PRIMARY KEY (doc_id, pdf_page)
        );

        CREATE TABLE IF NOT EXISTS chunk_embeddings (
            deal_id TEXT NOT NULL,
            chunk_key TEXT NOT NULL,
            model_name TEXT NOT NULL,
            vector_json TEXT NOT NULL,
            PRIMARY KEY (deal_id, chunk_key, model_name)
        );

        CREATE TABLE IF NOT EXISTS policy_evaluations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            deal_id TEXT NOT NULL,
            version TEXT NOT NULL,
            regime TEXT NOT NULL DEFAULT 'AU_SFB',
            overall_status TEXT NOT NULL,
            rules_json TEXT NOT NULL,
            treasury_json TEXT NOT NULL,
            bank_desk_provenance TEXT NOT NULL DEFAULT 'SANDBOX_SEED',
            evaluated_at_utc TEXT NOT NULL,
            UNIQUE(deal_id, version, regime)
        );

        CREATE TABLE IF NOT EXISTS audit_events (
            seq_no INTEGER PRIMARY KEY AUTOINCREMENT,
            event_id TEXT UNIQUE NOT NULL,
            deal_id TEXT NOT NULL,
            version TEXT NOT NULL,
            actor_id TEXT NOT NULL,
            action TEXT NOT NULL,
            target_ref TEXT NOT NULL,
            after_value TEXT,
            reason TEXT NOT NULL,
            timestamp_utc TEXT NOT NULL,
            prev_hash TEXT NOT NULL,
            event_hash TEXT NOT NULL
        );
        """
    )

    _ensure_column(conn, "deal_state", "profile", "TEXT NOT NULL DEFAULT 'MAINBOARD'")
    _ensure_column(conn, "deal_state", "stale_watermark", "INTEGER NOT NULL DEFAULT 0")
    _ensure_column(conn, "deal_state", "stale_watermark_note", "TEXT")
    # Lock version-scoped rows once their submitted snapshot exists.  The
    # immutable snapshot remains authoritative even if unversioned live state
    # changes later.
    for table in ("extracted_fields", "field_overrides", "anchor_allocations", "listed_peers", "narrative_facts", "calculated_metrics", "compliance_tests", "exceptions", "ocr_review_items", "ic_note_sections", "policy_evaluations", "artifact_evaluation_bindings"):
        for operation, ref in (("INSERT", "NEW"), ("UPDATE", "OLD"), ("DELETE", "OLD")):
            conn.execute(f"""CREATE TRIGGER IF NOT EXISTS protect_{table}_{operation.lower()}
                BEFORE {operation} ON {table}
                WHEN EXISTS (SELECT 1 FROM version_snapshots WHERE deal_id={ref}.deal_id AND version={ref}.version)
                BEGIN SELECT RAISE(ABORT, 'Version snapshot is immutable'); END""")
        conn.execute(f"""CREATE TRIGGER IF NOT EXISTS protect_{table}_update_target
            BEFORE UPDATE ON {table}
            WHEN EXISTS (SELECT 1 FROM version_snapshots WHERE deal_id=NEW.deal_id AND version=NEW.version)
            BEGIN SELECT RAISE(ABORT, 'Version snapshot is immutable'); END""")

    _ensure_column(conn, "deal_state", "proposed_bid_cr", "TEXT DEFAULT '25.00'")
    _ensure_column(conn, "deal_state", "bid_price", "TEXT")
    _ensure_column(conn, "deal_state", "bid_route", "TEXT NOT NULL DEFAULT 'QIB_NON_ANCHOR'")
    _ensure_column(conn, "deal_state", "stop_loss_waiver", "INTEGER NOT NULL DEFAULT 0")
    _ensure_column(conn, "deal_state", "bank_mode", "TEXT NOT NULL DEFAULT 'AU_SFB'")
    _ensure_column(conn, "documents", "retrieval_ts", "TEXT")
    _ensure_column(conn, "documents", "version_date", "TEXT")
    _ensure_column(conn, "documents", "source_owner", "TEXT DEFAULT 'FILING'")
    _ensure_column(conn, "documents", "primary_evidence_allowed", "INTEGER NOT NULL DEFAULT 1")
    _ensure_column(conn, "documents", "license_flag", "TEXT DEFAULT 'STANDARD'")
    _ensure_column(conn, "policy_evaluations", "evaluation_inputs_json", "TEXT")
    _ensure_column(conn, "artifact_evaluation_bindings", "exception_state_sha256", "TEXT")
    _ensure_column(conn, "artifact_evaluation_bindings", "report_inputs_sha256", "TEXT")
    _ensure_column(conn, "extracted_fields", "s_parser_agree", "REAL NOT NULL DEFAULT 1.0")

    conn.commit()
    from backend.uc2_schema import ensure_uc2_schema_extensions
    ensure_uc2_schema_extensions(conn)
    return conn


def ensure_deal(
    conn: sqlite3.Connection,
    deal_id: str,
    issuer_name: Optional[str] = None,
    as_of_date: str = "2026-10-15",
    profile: str = "MAINBOARD",
    version: str = "v1.0",
) -> Dict[str, Any]:
    row = conn.execute("SELECT * FROM deal_state WHERE deal_id=?", (deal_id,)).fetchone()
    if row:
        return dict(row)
    name = issuer_name or ("Tonbo Imaging India Ltd." if deal_id == "TONBO-2026" else deal_id)
    now = utc_now_iso()
    conn.execute(
        """
        INSERT INTO deal_state
            (deal_id, issuer_name, as_of_date, profile, current_version, overall_policy_status, approval_status, maker_id, checker_id, updated_at)
        VALUES (?, ?, ?, ?, ?, 'BLOCKED', 'IN_REVIEW', 'maker_dcm_01', NULL, ?)
        """,
        (deal_id, name, as_of_date, profile.upper(), version, now),
    )
    conn.commit()
    return dict(conn.execute("SELECT * FROM deal_state WHERE deal_id=?", (deal_id,)).fetchone())


def append_audit(
    conn: sqlite3.Connection,
    deal_id: str,
    version: str,
    actor_id: str,
    action: str,
    target_ref: str,
    after_value: Any,
    reason: str,
) -> str:
    row = conn.execute("SELECT event_hash FROM audit_events ORDER BY seq_no DESC LIMIT 1").fetchone()
    prev_hash = row["event_hash"] if row else "0" * 64
    payload = {
        "event_id": f"AUD-{uuid.uuid4().hex[:10].upper()}",
        "deal_id": deal_id,
        "version": version,
        "actor_id": actor_id,
        "action": action,
        "target_ref": target_ref,
        "after_value": str(after_value),
        "reason": reason,
        "timestamp_utc": utc_now_iso(),
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    event_hash = hashlib.sha256(f"{prev_hash}|{canonical}".encode("utf-8")).hexdigest()
    conn.execute(
        """
        INSERT INTO audit_events
            (event_id, deal_id, version, actor_id, action, target_ref, after_value, reason, timestamp_utc, prev_hash, event_hash)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            payload["event_id"], deal_id, version, actor_id, action, target_ref,
            payload["after_value"], reason, payload["timestamp_utc"], prev_hash, event_hash,
        ),
    )
    conn.commit()
    return event_hash


def verify_audit_chain(conn: sqlite3.Connection) -> Dict[str, Any]:
    rows = conn.execute("SELECT * FROM audit_events ORDER BY seq_no ASC").fetchall()
    expected_prev = "0" * 64
    for idx, r in enumerate(rows):
        if r["prev_hash"] != expected_prev:
            return {"intact": False, "total": len(rows), "broken_at": idx, "head_hash": None}
        payload = {
            "event_id": r["event_id"],
            "deal_id": r["deal_id"],
            "version": r["version"],
            "actor_id": r["actor_id"],
            "action": r["action"],
            "target_ref": r["target_ref"],
            "after_value": r["after_value"],
            "reason": r["reason"],
            "timestamp_utc": r["timestamp_utc"],
        }
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        recomputed = hashlib.sha256(f"{expected_prev}|{canonical}".encode("utf-8")).hexdigest()
        if recomputed != r["event_hash"]:
            return {"intact": False, "total": len(rows), "broken_at": idx, "head_hash": None}
        expected_prev = r["event_hash"]
    return {"intact": True, "total": len(rows), "broken_at": None, "head_hash": expected_prev if rows else None}


def version_tuple(ver: str) -> tuple[int, int]:
    """Converts 'v1.10' -> (1, 10) for reliable additive version comparisons."""
    try:
        parts = ver.strip().lstrip("vV").split(".")
        return int(parts[0]), int(parts[1]) if len(parts) > 1 else 0
    except Exception:
        return (1, 0)


def next_minor_version(ver: str) -> str:
    major, minor = version_tuple(ver)
    return f"v{major}.{minor + 1}"


def assert_version_writable(conn: sqlite3.Connection, deal_id: str, version: str) -> None:
    """Prevent generators from rewriting an older or approved working in place."""
    state = conn.execute("SELECT current_version, approval_status FROM deal_state WHERE deal_id=?", (deal_id,)).fetchone()
    if not state:
        return
    current = state["current_version"] or "v1.0"
    if conn.execute("SELECT 1 FROM version_snapshots WHERE deal_id=? AND version=?", (deal_id, version)).fetchone():
        raise ValueError(f"Version {version} has an immutable snapshot; create a new version.")
    if version_tuple(version) < version_tuple(current):
        raise ValueError(f"Historical version {version} is read-only; create a new version.")
    if version_tuple(version) == version_tuple(current) and str(state["approval_status"] or "").upper() in {"MAKER_SUBMITTED", "CHECKER_APPROVED_WORKING", "DEVIATION_REVIEW_REQUIRED", "IC_READY_PACKAGE"}:
        raise ValueError(f"Version {version} is submitted or approved and cannot be regenerated in place.")


def record_version_snapshot(
    conn: sqlite3.Connection,
    deal_id: str,
    version: str,
    parent_version: Optional[str],
    created_by: str,
    reason: str,
    parity_summary: str,
    overall_policy: str,
    diff_obj: Optional[Dict[str, Any]] = None,
    artifacts_obj: Optional[Dict[str, str]] = None,
) -> None:
    if conn.execute("SELECT 1 FROM version_snapshots WHERE deal_id=? AND version=?", (deal_id, version)).fetchone():
        raise ValueError(f"Version {version} has an immutable snapshot; metadata cannot be replaced.")
    conn.execute(
        """
        INSERT OR REPLACE INTO deal_versions
            (version_pk, deal_id, version, parent_version, created_by, reason,
             parity_summary, overall_policy, diff_json, artifacts_json, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            f"{deal_id}@{version}",
            deal_id,
            version,
            parent_version,
            created_by,
            reason,
            parity_summary,
            overall_policy,
            json.dumps(diff_obj or {}),
            json.dumps(artifacts_obj or {}),
            utc_now_iso(),
        ),
    )
    conn.commit()

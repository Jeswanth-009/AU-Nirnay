"""Capture and verify the data and files belonging to one submitted working.

The caller owns the transaction. Snapshot creation is all-or-nothing and never
commits independently of the workflow transition that invokes it.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import asdict
from pathlib import Path
from typing import Mapping

from backend.db import CONFIG_DIR, utc_now_iso, version_tuple

_VERSIONED_TABLES = (
    "extracted_fields", "field_overrides", "anchor_allocations", "listed_peers",
    "narrative_facts", "calculated_metrics", "compliance_tests", "exceptions",
    "ocr_review_items", "ic_note_sections", "policy_evaluations", "artifact_evaluation_bindings",
)


def policy_source_context(conn: sqlite3.Connection, deal_id: str, version: str, live_fields: dict | None = None, state_input: dict | None = None, ocr_rows: list | None = None) -> dict:
    if live_fields is None:
        from backend.phase2_engine import load_live_fields
        live_fields = load_live_fields(conn, deal_id, version)
    state = dict(state_input) if state_input is not None else dict(conn.execute("SELECT * FROM deal_state WHERE deal_id=?", (deal_id,)).fetchone())
    keys = ("profile", "bank_mode", "proposed_bid_cr", "bid_price", "bid_route", "stop_loss_waiver", "expected_qib_oversub_x")
    facts = [value for _, value in sorted(live_fields.items())]
    if ocr_rows is None:
        ocr_rows = [dict(r) for r in conn.execute("SELECT * FROM ocr_review_items WHERE deal_id=? AND clause_anchor LIKE 'POL-%'", (deal_id,))]
    ocr = [{k: r[k] for k in ("item_id", "version", "clause_anchor", "extracted_value", "validation_status")} for r in ocr_rows if version_tuple(r["version"]) <= version_tuple(version)]
    ocr.sort(key=lambda r: r["item_id"])
    return json.loads(json.dumps({"state": {k: state.get(k) for k in keys}, "facts": facts, "policy_ocr": ocr}, default=str, sort_keys=True))


def policy_evaluation_digest(conn: sqlite3.Connection, deal_id: str, version: str) -> str:
    state = conn.execute("SELECT bank_mode FROM deal_state WHERE deal_id=?", (deal_id,)).fetchone()
    row = conn.execute("SELECT overall_status, rules_json, treasury_json, evaluation_inputs_json FROM policy_evaluations WHERE deal_id=? AND version=? AND regime=?", (deal_id, version, (state[0] or "AU_SFB").upper())).fetchone() if state else None
    if not row or not row["evaluation_inputs_json"] or row["evaluation_inputs_json"] == "null":
        raise ValueError("A policy evaluation with recorded inputs is required")
    data = json.dumps(dict(row), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def exception_state_digest(conn: sqlite3.Connection, deal_id: str, version: str) -> str:
    rows = [dict(r) for r in conn.execute("SELECT * FROM exceptions WHERE deal_id=? AND version=? ORDER BY exception_id", (deal_id, version))]
    return hashlib.sha256(json.dumps(rows, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")).hexdigest()


def report_inputs_digest(conn: sqlite3.Connection, deal_id: str, version: str, artifact_key: str) -> str:
    from backend.phase2_engine import load_anchor_summary, load_peers_rows
    tables = ("field_overrides", "calculated_metrics", "extracted_fields", "ocr_review_items")
    if artifact_key in ("ic_note", "ic_note_pdf"):
        tables += ("narrative_facts", "ic_note_sections")
    state = dict(conn.execute("SELECT * FROM deal_state WHERE deal_id=?", (deal_id,)).fetchone())
    for key in ("current_version", "overall_policy_status", "approval_status", "maker_id", "checker_id", "updated_at", "lifecycle_stage"):
        state.pop(key, None)
    documents = [dict(r) for r in conn.execute("SELECT * FROM documents WHERE deal_id=? ORDER BY doc_id", (deal_id,))]
    result = {"deal_inputs": state, "documents": documents, "anchors": load_anchor_summary(conn, deal_id, version), "peers": load_peers_rows(conn, deal_id, version)}
    for table in tables:
        rows = [dict(r) for r in conn.execute(f"SELECT * FROM {table} WHERE deal_id=?", (deal_id,)) if version_tuple(r["version"]) <= version_tuple(version)]
        if table == "ic_note_sections":
            # Review status is workflow metadata, not part of generated note text.
            for row in rows:
                row.pop("reviewer_status", None)
        result[table] = sorted(rows, key=lambda r: json.dumps(r, sort_keys=True, default=str))
    return hashlib.sha256(json.dumps(result, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")).hexdigest()


def bind_artifact_evaluation(conn: sqlite3.Connection, deal_id: str, version: str, paths: Mapping[str, Path], expected_digest: str | None = None) -> None:
    digest = policy_evaluation_digest(conn, deal_id, version)
    if expected_digest is not None and digest != expected_digest:
        raise ValueError("Policy evaluation changed during artifact generation")
    for key, path in paths.items():
        content_hash = hashlib.sha256(Path(path).read_bytes()).hexdigest()
        conn.execute("INSERT OR REPLACE INTO artifact_evaluation_bindings (deal_id, version, artifact_key, artifact_sha256, evaluation_sha256, exception_state_sha256, report_inputs_sha256) VALUES (?, ?, ?, ?, ?, ?, ?)", (deal_id, version, key, content_hash, digest, exception_state_digest(conn, deal_id, version), report_inputs_digest(conn, deal_id, version, key)))
    conn.commit()


def verify_artifact_evaluations(conn: sqlite3.Connection, deal_id: str, version: str, paths: Mapping[str, Path]) -> None:
    digest = policy_evaluation_digest(conn, deal_id, version)
    row = conn.execute("SELECT evaluation_inputs_json FROM policy_evaluations WHERE deal_id=? AND version=? AND regime=(SELECT UPPER(COALESCE(bank_mode, 'AU_SFB')) FROM deal_state WHERE deal_id=?)", (deal_id, version, deal_id)).fetchone()
    inputs = json.loads(row["evaluation_inputs_json"])
    from backend.bank_desk import get_bank_desk_snapshot
    from backend.au_treasury_engine import load_policy_config
    current_desk = get_bank_desk_snapshot(exclude_deal_id=deal_id, conn=conn)
    if inputs.get("desk") != current_desk or inputs.get("policy_config") != load_policy_config():
        raise ValueError("Policy inputs changed after evaluation; regenerate the outputs")
    if inputs.get("source_context") != policy_source_context(conn, deal_id, version):
        raise ValueError("Deal or evidence inputs changed after evaluation; regenerate the outputs")
    for key, path in paths.items():
        row = conn.execute("SELECT artifact_sha256, evaluation_sha256, exception_state_sha256, report_inputs_sha256 FROM artifact_evaluation_bindings WHERE deal_id=? AND version=? AND artifact_key=?", (deal_id, version, key)).fetchone()
        if not row or row["evaluation_sha256"] != digest or row["exception_state_sha256"] != exception_state_digest(conn, deal_id, version) or row["report_inputs_sha256"] != report_inputs_digest(conn, deal_id, version, key) or row["artifact_sha256"] != hashlib.sha256(Path(path).read_bytes()).hexdigest():
            raise ValueError(f"Artifact {key} does not match the recorded policy evaluation; regenerate the outputs")


def create_version_snapshot(conn: sqlite3.Connection, deal_id: str, version: str,
                            artifacts: Mapping[str, Path]) -> str:
    """Freeze source bytes, output bytes and versioned records in one transaction.

    Missing or altered source files fail closed. Callers must roll back on error.
    """
    if conn.execute("SELECT 1 FROM version_snapshots WHERE deal_id=? AND version=?", (deal_id, version)).fetchone():
        raise ValueError(f"Snapshot already exists for {deal_id} {version}")
    state = conn.execute("SELECT * FROM deal_state WHERE deal_id=?", (deal_id,)).fetchone()
    if not state or state["current_version"] != version:
        raise ValueError("Snapshots can only be created for the current deal version")
    documents = [dict(row) for row in conn.execute("SELECT * FROM documents WHERE deal_id=? ORDER BY doc_id", (deal_id,))]
    if not documents:
        raise ValueError("No source documents are registered for this version")
    records = {}
    for table in _VERSIONED_TABLES:
        rows = [dict(row) for row in conn.execute(f"SELECT * FROM {table} WHERE deal_id=?", (deal_id,))]
        records[table] = [row for row in rows if version_tuple(str(row["version"])) <= version_tuple(version)]
    policy_inputs = {}
    for table in ("bank_capital_config", "bank_portfolio_exposures"):
        exists = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()
        policy_inputs[table] = [dict(row) for row in conn.execute(f"SELECT * FROM {table}")] if exists else None

    files = []
    for doc in documents:
        path = Path(doc["storage_uri"])
        if not path.is_file():
            raise ValueError(f"Source document unavailable: {doc['doc_id']}")
        content = path.read_bytes()
        digest = hashlib.sha256(content).hexdigest()
        if digest != doc["sha256_checksum"]:
            raise ValueError(f"Source document checksum mismatch: {doc['doc_id']}")
        files.append((f"document:{doc['doc_id']}", doc["file_name"], digest, content))
    for key, path in sorted(artifacts.items()):
        path = Path(path)
        if not path.is_file():
            raise ValueError(f"Artifact unavailable: {key}")
        content = path.read_bytes()
        files.append((f"artifact:{key}", path.name, hashlib.sha256(content).hexdigest(), content))

    for path in sorted(CONFIG_DIR.glob("*.yaml")):
        content = path.read_bytes()
        files.append((f"config:{path.name}", path.name, hashlib.sha256(content).hexdigest(), content))

    from backend.canonical_resolver import resolve_deal_facts
    canonical = [asdict(fact) for fact in resolve_deal_facts(conn, deal_id, version).values()]

    comments = [dict(row) for row in conn.execute("SELECT * FROM reviewer_comments WHERE deal_id=? ORDER BY created_at, comment_id", (deal_id,))]
    manifest = {"schema_version": 1, "deal_id": deal_id, "version": version, "reviewer_comments": comments,
                "deal_state": dict(state), "documents": documents, "records": records, "canonical_facts": canonical, "policy_inputs": policy_inputs,
                "files": [{"key": k, "filename": n, "sha256": h} for k, n, h, _ in files]}
    encoded = json.dumps(manifest, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)
    digest = hashlib.sha256(encoded.encode("utf-8")).hexdigest()
    conn.execute("INSERT INTO version_snapshots VALUES (?, ?, ?, ?, ?)", (deal_id, version, encoded, digest, utc_now_iso()))
    conn.executemany("INSERT INTO version_snapshot_files VALUES (?, ?, ?, ?, ?, ?)",
                     [(deal_id, version, key, name, sha, content) for key, name, sha, content in files])
    return digest


def read_version_snapshot(conn: sqlite3.Connection, deal_id: str, version: str) -> dict:
    row = conn.execute("SELECT manifest_json, manifest_sha256 FROM version_snapshots WHERE deal_id=? AND version=?", (deal_id, version)).fetchone()
    if not row:
        raise KeyError((deal_id, version))
    if hashlib.sha256(row["manifest_json"].encode("utf-8")).hexdigest() != row["manifest_sha256"]:
        raise ValueError("Snapshot manifest integrity check failed")
    return json.loads(row["manifest_json"])


def read_snapshot_file(conn: sqlite3.Connection, deal_id: str, version: str, key: str) -> tuple[str, bytes]:
    manifest = read_version_snapshot(conn, deal_id, version)
    entry = next((item for item in manifest["files"] if item["key"] == key), None)
    row = conn.execute("SELECT filename, sha256, content FROM version_snapshot_files WHERE deal_id=? AND version=? AND file_key=?", (deal_id, version, key)).fetchone()
    if not entry or not row:
        raise KeyError(key)
    content = bytes(row["content"])
    if row["filename"] != entry["filename"] or row["sha256"] != entry["sha256"] or hashlib.sha256(content).hexdigest() != entry["sha256"]:
        raise ValueError("Snapshot file integrity check failed")
    return row["filename"], content

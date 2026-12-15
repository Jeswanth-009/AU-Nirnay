from __future__ import annotations

import csv
import io
import json
import os
import shutil
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel
import yaml

if str(Path(__file__).resolve().parent.parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.db import (
    ARTIFACTS_DIR,
    CONFIG_DIR,
    CROPS_DIR,
    DB_PATH,
    UPLOAD_DIR,
    append_audit,
    ensure_deal,
    get_conn,
    init_all_tables,
    next_minor_version,
    record_version_snapshot,
    utc_now_iso,
    verify_audit_chain,
)
from backend.phase1_run import ingest_single_document
from backend.phase2_engine import run_phase2
from backend.phase3_ocr_and_ic import convert_docx_to_pdf, run_phase3, run_scanned_policy_ocr

APP_MODE = os.getenv("APP_MODE", "LOCAL").upper()

app = FastAPI(title="AU Nirnay API", version="1.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["Accept-Ranges", "Content-Length", "Content-Range"],
)


@app.on_event("startup")
def on_startup() -> None:
    conn = init_all_tables()
    ensure_deal(conn, "TONBO-2026", "Tonbo Imaging India Ltd.", "2026-10-15")
    items = run_scanned_policy_ocr(conn, "TONBO-2026", "v1.0", skip_if_exists=True)
    conn.close()
    print(f"[AU Nirnay API] Ready in {APP_MODE} mode | OCR Review Queue items: {len(items)}")


METRIC_LINEAGE_MAP: Dict[str, List[tuple]] = {
    "M-01": [("POST_ISSUE_SHARES", "AS_OF_OFFER"), ("CAP_PRICE", "AS_OF_OFFER")],
    "M-02": [("OFS_SHARES", "AS_OF_OFFER"), ("CAP_PRICE", "AS_OF_OFFER")],
    "M-03": [("REVENUE_FROM_OPS", "FY26"), ("REVENUE_FROM_OPS", "FY25")],
    "M-04": [("SHORT_TERM_BORROWINGS", "FY26"), ("TOTAL_EQUITY", "FY26")],
    "M-05": [("RESTATED_PBT", "FY26"), ("REVENUE_FROM_OPS", "FY26"), ("DEPRECIATION", "FY26")],
    "M-06": [("RESTATED_PAT", "FY26"), ("REVENUE_FROM_OPS", "FY26")],
    "M-07": [("RESTATED_PAT", "FY26"), ("TOTAL_INCOME", "FY26")],
    "M-08": [("FINANCE_COSTS", "FY26"), ("RESTATED_PBT", "FY26")],
    "M-09": [("CAP_PRICE", "AS_OF_OFFER"), ("DILUTED_EPS", "FY26")],
    "M-10": [("DILUTED_EPS", "FY26")],
    "M-11": [("DILUTED_EPS", "Q1_FY27")],
    "M-12": [("TOTAL_EQUITY", "FY26"), ("POST_ISSUE_SHARES", "AS_OF_OFFER")],
    "M-13": [("SHORT_TERM_BORROWINGS", "FY26"), ("CASH_AND_BANK", "FY26"), ("OTHER_BANK_BALANCES", "FY26")],
    "M-14": [("OFS_SHARES", "AS_OF_OFFER"), ("ANCHOR_TOTAL_SHARES", "AS_OF_OFFER"), ("POST_ISSUE_SHARES", "AS_OF_OFFER")],
    "M-15": [("POST_ISSUE_SHARES", "AS_OF_OFFER"), ("CAP_PRICE", "AS_OF_OFFER")],
    "M-16": [("ORDER_BOOK", "FY26"), ("REVENUE_FROM_OPS", "FY26")],
    "M-17": [("RESTATED_PBT", "FY26"), ("TOTAL_EQUITY", "FY26"), ("SHORT_TERM_BORROWINGS", "FY26")],
    "M-18": [("RESTATED_PAT", "FY26"), ("TOTAL_EQUITY", "FY26")],
    "M-19": [("INVENTORIES", "FY26"), ("TRADE_RECEIVABLES", "FY26"), ("REVENUE_FROM_OPS", "FY26")],
    "M-20": [("REVENUE_FROM_OPS", "FY26"), ("COST_OF_MATERIALS", "FY26")],
    "M-21": [("NET_OCF", "FY26"), ("RESTATED_PAT", "FY26")],
    "GT-01": [("SHORT_TERM_BORROWINGS", "Q1_FY27"), ("TOTAL_EQUITY", "FY26")],
    "GT-02": [("REVENUE_FROM_OPS", "FY24"), ("REVENUE_FROM_OPS", "FY26")],
    "GT-03": [("PEER_DISCLOSURE_DATE", "AS_OF_OFFER")],
}


class OcrVerifyReq(BaseModel):
    confirmed_value: str
    clause_anchor: str
    reason: str
    action: str = "CONFIRM"


class ExceptionResolveReq(BaseModel):
    selected_value: str
    selected_source: str
    rationale: str


class CommentReq(BaseModel):
    target_type: str
    target_id: str
    body: str


class RegenerateReq(BaseModel):
    reason: str
    use_llm: bool = False


class FieldOverrideReq(BaseModel):
    field_name: str
    period: str = "AS_OF_OFFER"
    override_value: str
    unit: str = "INR"
    reason: str
    version: Optional[str] = None


class ApproveReq(BaseModel):
    approval_note: str


class SimulateBidReq(BaseModel):
    proposed_bid_cr: float
    bid_price: Optional[float] = None
    bid_route: str = "QIB_NON_ANCHOR"
    stop_loss_waiver: bool = False


@app.get("/api/v1/health")
def health() -> Dict[str, Any]:
    return {"status": "ok", "mode": APP_MODE, "db_exists": DB_PATH.exists()}


@app.get("/api/v1/deals/{deal_id}/summary")
def get_deal_summary(deal_id: str) -> Dict[str, Any]:
    conn = get_conn()
    st = conn.execute("SELECT * FROM deal_state WHERE deal_id=?", (deal_id,)).fetchone()
    if not st:
        conn.close()
        raise HTTPException(status_code=404, detail="Deal not found")
    state = dict(st)
    ver = state["current_version"]

    docs = [dict(r) for r in conn.execute("SELECT * FROM documents WHERE deal_id=? ORDER BY doc_id", (deal_id,))]
    now_utc = datetime.now(timezone.utc)
    for d in docs:
        d["stale_24h"] = False
        if d.get("detected_type") == "PUBLIC_SNAPSHOT" and d.get("retrieval_ts"):
            try:
                rts = datetime.fromisoformat(d["retrieval_ts"].replace("Z", "+00:00"))
                d["stale_24h"] = (now_utc - rts) > timedelta(hours=24)
            except Exception:
                pass

    ef_rows = conn.execute(
        """
        SELECT ef.*, d.file_name, d.detected_type
        FROM extracted_fields ef
        JOIN documents d ON ef.source_doc_id = d.doc_id
        WHERE ef.deal_id = ?
        ORDER BY CASE d.detected_type WHEN 'RHP' THEN 1 WHEN 'ANCHOR_LETTER' THEN 2 WHEN 'DRHP' THEN 3 ELSE 4 END
        """,
        (deal_id,),
    ).fetchall()
    field_lookup: Dict[tuple, Dict[str, Any]] = {}
    for r in ef_rows:
        key = (r["field_name"], r["period"])
        if key not in field_lookup:
            item = dict(r)
            item["bbox"] = json.loads(item["bbox_json"]) if item.get("bbox_json") else None
            field_lookup[key] = item

    metrics_raw = [dict(r) for r in conn.execute("SELECT * FROM calculated_metrics WHERE deal_id=? AND version=? ORDER BY rowid", (deal_id, ver))]
    if not metrics_raw:
        metrics_raw = [dict(r) for r in conn.execute("SELECT * FROM calculated_metrics WHERE deal_id=? AND version='v1.0' ORDER BY rowid", (deal_id,))]

    metrics = []
    for m in metrics_raw:
        m["lineage_fields"] = [
            field_lookup[(fn, per)]
            for fn, per in METRIC_LINEAGE_MAP.get(m["metric_code"], [])
            if (fn, per) in field_lookup
        ]
        metrics.append(m)

    passed_count = sum(1 for m in metrics if m["parity_passed"] == 1)
    compliance = [dict(r) for r in conn.execute("SELECT * FROM compliance_tests WHERE deal_id=? AND version=? ORDER BY rule_id", (deal_id, ver))]
    if not compliance:
        compliance = [dict(r) for r in conn.execute("SELECT * FROM compliance_tests WHERE deal_id=? AND version='v1.0' ORDER BY rule_id", (deal_id,))]

    exceptions = [dict(r) for r in conn.execute("SELECT * FROM exceptions WHERE deal_id=? AND version=? ORDER BY exception_id", (deal_id, ver))]
    if not exceptions:
        exceptions = [dict(r) for r in conn.execute("SELECT * FROM exceptions WHERE deal_id=? AND version='v1.0' ORDER BY exception_id", (deal_id,))]
    for ex in exceptions:
        ex["competing_values"] = json.loads(ex["competing_values_json"]) if ex.get("competing_values_json") else []

    ocr_items = [dict(r) for r in conn.execute("SELECT * FROM ocr_review_items WHERE deal_id=? ORDER BY item_id", (deal_id,))]
    comments = [dict(r) for r in conn.execute("SELECT * FROM reviewer_comments WHERE deal_id=? ORDER BY created_at DESC", (deal_id,))]
    audit_rows = [dict(r) for r in conn.execute("SELECT * FROM audit_events WHERE deal_id=? ORDER BY seq_no DESC LIMIT 50", (deal_id,))]
    peers = [dict(r) for r in conn.execute("SELECT * FROM listed_peers WHERE deal_id=? ORDER BY company_name", (deal_id,))]
    anchor_rows = [dict(r) for r in conn.execute("SELECT * FROM anchor_allocations WHERE deal_id=? ORDER BY category, sno", (deal_id,))]
    narrative_facts = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM narrative_facts WHERE deal_id=? AND version=? ORDER BY section_key, rowid",
            (deal_id, ver),
        ).fetchall()
    ]
    if not narrative_facts:
        narrative_facts = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM narrative_facts WHERE deal_id=? ORDER BY section_key, rowid",
                (deal_id,),
            ).fetchall()
        ]
    versions = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM deal_versions WHERE deal_id=? ORDER BY created_at ASC",
            (deal_id,),
        ).fetchall()
    ]
    overrides = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM field_overrides WHERE deal_id=? ORDER BY created_at DESC",
            (deal_id,),
        ).fetchall()
    ]
    chain = verify_audit_chain(conn)
    conn.close()

    return {
        "deal": state,
        "app_mode": APP_MODE,
        "parity_summary": {"passed": passed_count, "total": len(metrics), "max_delta": "0.000000"},
        "documents": docs,
        "metrics": metrics,
        "compliance": compliance,
        "exceptions": exceptions,
        "ocr_items": ocr_items,
        "listed_peers": peers,
        "anchor_allocations": anchor_rows,
        "narrative_facts": narrative_facts,
        "versions": versions,
        "overrides": overrides,
        "comments": comments,
        "audit_events": audit_rows,
        "audit_chain": chain,
    }


@app.get("/api/v1/documents/{doc_id}/stream")
def stream_document(doc_id: str) -> FileResponse:
    conn = get_conn()
    row = conn.execute("SELECT storage_uri, file_name FROM documents WHERE doc_id=?", (doc_id,)).fetchone()
    conn.close()
    if not row:
        raise HTTPException(status_code=404, detail="Document not found")
    path = Path(row["storage_uri"])
    if not path.exists():
        raise HTTPException(status_code=404, detail=f"File missing on disk: {path.name}")
    return FileResponse(path, media_type="application/pdf", filename=row["file_name"])


@app.get("/api/v1/crops/{filename}")
def get_crop_image(filename: str) -> FileResponse:
    path = CROPS_DIR / Path(filename).name
    if not path.exists():
        raise HTTPException(status_code=404, detail="Crop PNG not found")
    return FileResponse(path, media_type="image/png")


@app.post("/api/v1/deals/{deal_id}/ingest")
async def ingest_document(
    deal_id: str,
    file: UploadFile = File(...),
    doc_type: str = Form("AUTO"),
    confidentiality: str = Form("PUBLIC"),
    retrieval_ts: Optional[str] = Form(None),
    version_date: Optional[str] = Form(None),
    source_owner: str = Form("FILING"),
    primary_evidence_allowed: bool = Form(True),
    license_flag: str = Form("STANDARD"),
    x_actor_id: str = Header("maker_dcm_01"),
) -> Dict[str, Any]:
    if APP_MODE == "SANDBOX" and confidentiality.upper() == "RESTRICTED":
        raise HTTPException(status_code=403, detail="RESTRICTED uploads blocked in Public Sandbox.")

    content = await file.read()
    safe_name = Path(file.filename or "upload.bin").name
    dest = UPLOAD_DIR / f"{uuid.uuid4().hex[:6]}_{safe_name}"
    dest.write_bytes(content)

    conn = get_conn()
    st = ensure_deal(conn, deal_id)
    res = ingest_single_document(
        conn=conn,
        deal_id=deal_id,
        pdf_path=dest,
        version=st["current_version"],
        doc_type_override=doc_type,
        confidentiality=confidentiality,
        actor_id=x_actor_id,
        retrieval_ts=retrieval_ts,
        version_date=version_date,
        source_owner=source_owner,
        primary_evidence_allowed=primary_evidence_allowed,
        license_flag=license_flag,
        verbose=False,
    )
    conn.close()
    return res


@app.post("/api/v1/ocr/{item_id}/verify")
def verify_ocr_item(item_id: str, req: OcrVerifyReq, x_actor_id: str = Header("maker_dcm_01")) -> Dict[str, Any]:
    conn = get_conn()
    row = conn.execute("SELECT * FROM ocr_review_items WHERE item_id=?", (item_id,)).fetchone()
    if not row:
        conn.close()
        raise HTTPException(status_code=404, detail="OCR item not found")

    new_status = "HUMAN_VERIFIED" if req.action.upper() == "CONFIRM" else "REJECTED_REENTERED"
    now_ts = utc_now_iso()
    conn.execute(
        """
        UPDATE ocr_review_items
        SET extracted_value=?, clause_anchor=?, validation_status=?, reviewer_id=?, reviewer_reason=?, updated_at=?
        WHERE item_id=?
        """,
        (req.confirmed_value, req.clause_anchor, new_status, x_actor_id, req.reason, now_ts, item_id),
    )

    override_recorded = False
    if item_id.startswith("RHP-") and "|" in row["clause_anchor"]:
        parts = [p.strip() for p in row["clause_anchor"].split("|")]
        if len(parts) >= 2:
            field_name, period = parts[0], parts[1]
            conn.execute(
                "UPDATE extracted_fields SET validation_status='HUMAN_VERIFIED' WHERE deal_id=? AND field_name=? AND period=?",
                (row["deal_id"], field_name, period),
            )
            if req.confirmed_value.strip() != str(row["extracted_value"]).strip() or new_status == "REJECTED_REENTERED":
                ef = conn.execute(
                    "SELECT raw_value, unit FROM extracted_fields WHERE deal_id=? AND field_name=? AND period=? LIMIT 1",
                    (row["deal_id"], field_name, period),
                ).fetchone()
                orig_val = ef["raw_value"] if ef else row["extracted_value"]
                unit = ef["unit"] if ef else "INR_Mn"
                conn.execute(
                    """
                    INSERT INTO field_overrides
                        (override_id, deal_id, version, field_name, period, original_value, override_value, unit, reviewer_id, reason, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        f"OVR-{uuid.uuid4().hex[:8].upper()}", row["deal_id"], row["version"],
                        field_name, period, orig_val, req.confirmed_value.strip(), unit,
                        x_actor_id, req.reason, now_ts,
                    ),
                )
                override_recorded = True

    ev_hash = append_audit(
        conn, row["deal_id"], row["version"], x_actor_id,
        "OCR_VERIFY", item_id, req.confirmed_value,
        f"{req.reason} (override={override_recorded})",
    )
    conn.close()
    return {
        "item_id": item_id,
        "validation_status": new_status,
        "override_recorded": override_recorded,
        "audit_hash": ev_hash,
    }


@app.post("/api/v1/exceptions/{exception_id}/resolve")
def resolve_exception(exception_id: str, req: ExceptionResolveReq, x_actor_id: str = Header("maker_dcm_01")) -> Dict[str, Any]:
    conn = get_conn()
    row = conn.execute("SELECT * FROM exceptions WHERE exception_id=? ORDER BY version DESC LIMIT 1", (exception_id,)).fetchone()
    if not row:
        conn.close()
        raise HTTPException(status_code=404, detail="Exception not found")

    now_ts = utc_now_iso()
    conn.execute(
        """
        UPDATE exceptions
        SET selected_value=?, adjudication_status='RESOLVED', reviewer_id=?, rationale=?, resolved_at=?
        WHERE exception_id=? AND version=?
        """,
        (f"{req.selected_value} ({req.selected_source})", x_actor_id, req.rationale, now_ts, exception_id, row["version"]),
    )

    watermark_applied = False
    if row["category"] == "STALE_SNAPSHOT":
        choice = req.selected_value.upper()
        if "WATERMARK" in choice or "PROCEED" in choice:
            note = f"STALE MARKET DATA WATERMARK — Approved by {x_actor_id} ({now_ts[:10]}): {req.rationale}"
            conn.execute(
                "UPDATE deal_state SET stale_watermark=1, stale_watermark_note=?, updated_at=? WHERE deal_id=?",
                (note, now_ts, row["deal_id"]),
            )
            append_audit(conn, row["deal_id"], row["version"], x_actor_id, "STALE_WATERMARK_APPLIED", exception_id, "WATERMARK=ON", req.rationale)
            watermark_applied = True
        elif "EXCLUDE" in choice:
            # Extract doc_id from EX-STALE-<DOC_ID> and exclude it from primary evidence
            base_id = exception_id.split("@")[0]
            stale_doc_id = base_id.replace("EX-STALE-", "", 1)
            conn.execute(
                "UPDATE documents SET primary_evidence_allowed=0 WHERE deal_id=? AND doc_id=?",
                (row["deal_id"], stale_doc_id),
            )
            append_audit(conn, row["deal_id"], row["version"], x_actor_id, "STALE_DOC_EXCLUDED", stale_doc_id, "primary_evidence_allowed=0", req.rationale)

    ev_hash = append_audit(conn, row["deal_id"], row["version"], x_actor_id, "RESOLVE_EXCEPTION", exception_id, req.selected_value, req.rationale)
    conn.close()
    return {
        "exception_id": exception_id,
        "adjudication_status": "RESOLVED",
        "original_source_preserved": True,
        "stale_watermark_applied": watermark_applied,
        "audit_hash": ev_hash,
    }


@app.post("/api/v1/deals/{deal_id}/comments")
def add_comment(
    deal_id: str,
    req: CommentReq,
    x_actor_id: str = Header("maker_dcm_01"),
    x_actor_role: str = Header("MAKER"),
) -> Dict[str, Any]:
    conn = get_conn()
    cid = f"CMT-{uuid.uuid4().hex[:8].upper()}"
    now_ts = utc_now_iso()
    conn.execute(
        "INSERT INTO reviewer_comments VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (cid, deal_id, req.target_type, req.target_id, x_actor_id, x_actor_role.upper(), req.body, now_ts),
    )
    st = ensure_deal(conn, deal_id)
    ev_hash = append_audit(conn, deal_id, st["current_version"], x_actor_id, "ADD_COMMENT", f"{req.target_type}:{req.target_id}", req.body[:80], "Threaded reviewer comment")
    conn.close()
    return {"comment_id": cid, "created_at": now_ts, "audit_hash": ev_hash}


def compute_version_diff(conn, deal_id: str, base_ver: str, target_ver: str) -> Dict[str, Any]:
    base_metrics = {
        r["metric_code"]: dict(r)
        for r in conn.execute(
            "SELECT metric_code, metric_name, display_value FROM calculated_metrics WHERE deal_id=? AND version=?",
            (deal_id, base_ver),
        ).fetchall()
    }
    target_metrics = {
        r["metric_code"]: dict(r)
        for r in conn.execute(
            "SELECT metric_code, metric_name, display_value FROM calculated_metrics WHERE deal_id=? AND version=?",
            (deal_id, target_ver),
        ).fetchall()
    }
    metrics_changed: List[Dict[str, Any]] = []
    for code in sorted(set(base_metrics) | set(target_metrics)):
        b_val = base_metrics.get(code, {}).get("display_value")
        t_val = target_metrics.get(code, {}).get("display_value")
        if b_val != t_val:
            metrics_changed.append({
                "metric_code": code,
                "metric_name": (target_metrics.get(code) or base_metrics.get(code) or {}).get("metric_name", code),
                "before": b_val,
                "after": t_val,
            })

    base_comp = {
        r["rule_id"]: dict(r)
        for r in conn.execute(
            "SELECT rule_id, rule_name, status, actual_value FROM compliance_tests WHERE deal_id=? AND version=?",
            (deal_id, base_ver),
        ).fetchall()
    }
    target_comp = {
        r["rule_id"]: dict(r)
        for r in conn.execute(
            "SELECT rule_id, rule_name, status, actual_value FROM compliance_tests WHERE deal_id=? AND version=?",
            (deal_id, target_ver),
        ).fetchall()
    }
    compliance_changed: List[Dict[str, Any]] = []
    for rid in sorted(set(base_comp) | set(target_comp)):
        b_st = base_comp.get(rid, {}).get("status")
        t_st = target_comp.get(rid, {}).get("status")
        b_act = base_comp.get(rid, {}).get("actual_value")
        t_act = target_comp.get(rid, {}).get("actual_value")
        if b_st != t_st or b_act != t_act:
            compliance_changed.append({
                "rule_id": rid,
                "rule_name": (target_comp.get(rid) or base_comp.get(rid) or {}).get("rule_name", rid),
                "before": f"{b_st} ({b_act})",
                "after": f"{t_st} ({t_act})",
            })

    base_exc = {
        r["exception_id"].split("@")[0]: dict(r)
        for r in conn.execute(
            "SELECT exception_id, severity, adjudication_status FROM exceptions WHERE deal_id=? AND version=?",
            (deal_id, base_ver),
        ).fetchall()
    }
    target_exc = {
        r["exception_id"].split("@")[0]: dict(r)
        for r in conn.execute(
            "SELECT exception_id, severity, adjudication_status FROM exceptions WHERE deal_id=? AND version=?",
            (deal_id, target_ver),
        ).fetchall()
    }
    exceptions_changed: List[Dict[str, Any]] = []
    for eid in sorted(set(base_exc) | set(target_exc)):
        b_st = base_exc.get(eid, {}).get("adjudication_status")
        t_st = target_exc.get(eid, {}).get("adjudication_status")
        if b_st != t_st:
            exceptions_changed.append({
                "exception_id": eid,
                "before": b_st,
                "after": t_st,
            })

    return {
        "base_version": base_ver,
        "target_version": target_ver,
        "metrics_changed": metrics_changed,
        "compliance_changed": compliance_changed,
        "exceptions_changed": exceptions_changed,
    }


@app.post("/api/v1/deals/{deal_id}/overrides")
def add_field_override(
    deal_id: str,
    req: FieldOverrideReq,
    x_actor_id: str = Header("maker_dcm_01"),
) -> Dict[str, Any]:
    conn = get_conn()
    st = conn.execute("SELECT * FROM deal_state WHERE deal_id=?", (deal_id,)).fetchone()
    if not st:
        conn.close()
        raise HTTPException(status_code=404, detail="Deal not found")

    target_ver = req.version or next_minor_version(st["current_version"])
    orig_row = conn.execute(
        "SELECT raw_value FROM extracted_fields WHERE deal_id=? AND field_name=? AND period=? ORDER BY created_at DESC LIMIT 1",
        (deal_id, req.field_name, req.period),
    ).fetchone()
    original_val = orig_row["raw_value"] if orig_row else "MISSING_INPUT"

    ov_id = f"OV-{uuid.uuid4().hex[:8].upper()}"
    conn.execute(
        """
        INSERT INTO field_overrides
            (override_id, deal_id, version, field_name, period, original_value, override_value, unit, reviewer_id, reason, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            ov_id, deal_id, target_ver, req.field_name, req.period,
            original_val, req.override_value, req.unit, x_actor_id, req.reason, utc_now_iso(),
        ),
    )
    ev_hash = append_audit(
        conn, deal_id, target_ver, x_actor_id, "ADD_FIELD_OVERRIDE",
        f"{req.field_name}:{req.period}", req.override_value, req.reason,
    )
    conn.close()
    return {
        "override_id": ov_id,
        "deal_id": deal_id,
        "target_version": target_ver,
        "field_name": req.field_name,
        "period": req.period,
        "override_value": req.override_value,
        "audit_hash": ev_hash,
    }


@app.post("/api/v1/deals/{deal_id}/regenerate")
def regenerate_version(deal_id: str, req: RegenerateReq, x_actor_id: str = Header("maker_dcm_01")) -> Dict[str, Any]:
    conn = get_conn()
    st = conn.execute("SELECT * FROM deal_state WHERE deal_id=?", (deal_id,)).fetchone()
    if not st:
        conn.close()
        raise HTTPException(status_code=404, detail="Deal not found")
    old_ver = st["current_version"]
    new_ver = next_minor_version(old_ver)
    now_ts = utc_now_iso()

    conn.execute(
        "UPDATE deal_state SET current_version=?, approval_status='MAKER_SUBMITTED', maker_id=?, checker_id=NULL, updated_at=? WHERE deal_id=?",
        (new_ver, x_actor_id, now_ts, deal_id),
    )
    conn.commit()
    conn.close()

    p2 = run_phase2(deal_id=deal_id, version=new_ver, actor_id=x_actor_id, verbose=False)
    p3 = run_phase3(
        deal_id=deal_id,
        version=new_ver,
        actor_id=x_actor_id,
        use_llm=req.use_llm,
        verbose=False,
        skip_ocr=True,
        reuse_narratives=True,
    )

    conn = get_conn()
    diff_obj = compute_version_diff(conn, deal_id, old_ver, new_ver)
    slug = deal_id.replace("-", "_")
    prefix = "Tonbo" if deal_id == "TONBO-2026" else deal_id
    record_version_snapshot(
        conn,
        deal_id=deal_id,
        version=new_ver,
        parent_version=old_ver,
        created_by=x_actor_id,
        reason=req.reason,
        parity_summary=f"{p2['parity_passed']}/{p2['parity_total']}",
        overall_policy=p2["overall_policy"],
        diff_obj=diff_obj,
        artifacts_obj={
            "excel": f"{prefix}_IPO_Working_{new_ver}.xlsx",
            "ic_note": f"{prefix}_IC_Note_{new_ver}.docx",
            "ic_note_pdf": Path(p3["pdf_path"]).name if p3.get("pdf_path") else "",
            "exception_xlsx": f"{slug}_Exception_Report_{new_ver}.xlsx",
            "exception_csv": f"{slug}_Exception_Report_{new_ver}.csv",
        },
    )
    ev_hash = append_audit(conn, deal_id, new_ver, x_actor_id, "REGENERATE_ADDITIVE", deal_id, f"{old_ver} -> {new_ver}", req.reason)
    conn.close()
    return {
        "deal_id": deal_id,
        "previous_version": old_ver,
        "new_version": new_ver,
        "parity": f"{p2['parity_passed']}/{p2['parity_total']}",
        "overall_policy": p2["overall_policy"],
        "ic_note": p3["docx_path"],
        "diff": diff_obj,
        "audit_hash": ev_hash,
    }


@app.get("/api/v1/deals/{deal_id}/versions")
def list_versions(deal_id: str) -> Dict[str, Any]:
    conn = get_conn()
    rows = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM deal_versions WHERE deal_id=? ORDER BY created_at ASC",
            (deal_id,),
        ).fetchall()
    ]
    conn.close()
    return {"deal_id": deal_id, "versions": rows}


@app.get("/api/v1/deals/{deal_id}/diff")
def get_version_diff(deal_id: str, base: str = "v1.0", target: Optional[str] = None) -> Dict[str, Any]:
    conn = get_conn()
    if not target:
        st = conn.execute("SELECT current_version FROM deal_state WHERE deal_id=?", (deal_id,)).fetchone()
        target = st["current_version"] if st else "v1.0"
    diff_obj = compute_version_diff(conn, deal_id, base, target)
    conn.close()
    return diff_obj


@app.post("/api/v1/deals/{deal_id}/simulate-bid")
def simulate_bid(
    deal_id: str,
    req: SimulateBidReq,
    x_actor_id: str = Header("maker_dcm_01"),
) -> Dict[str, Any]:
    conn = get_conn()
    st = conn.execute("SELECT * FROM deal_state WHERE deal_id=?", (deal_id,)).fetchone()
    if not st:
        conn.close()
        raise HTTPException(status_code=404, detail="Deal not found")
    route = req.bid_route.upper()
    if route not in ("QIB_NON_ANCHOR", "ANCHOR"):
        conn.close()
        raise HTTPException(status_code=400, detail="bid_route must be QIB_NON_ANCHOR or ANCHOR")

    conn.execute(
        """
        UPDATE deal_state
        SET proposed_bid_cr=?, bid_price=?, bid_route=?, stop_loss_waiver=?, updated_at=?
        WHERE deal_id=?
        """,
        (
            f"{req.proposed_bid_cr:.2f}",
            f"{req.bid_price:.2f}" if req.bid_price else None,
            route,
            int(req.stop_loss_waiver),
            utc_now_iso(),
            deal_id,
        ),
    )
    conn.commit()
    append_audit(
        conn, deal_id, st["current_version"], x_actor_id, "SIMULATE_BID", deal_id,
        f"Bid={req.proposed_bid_cr:.2f} Cr | Route={route} | Waiver={req.stop_loss_waiver}",
        "Updated proposed bid & route for live Policy/CME evaluation",
    )
    conn.close()

    res = run_phase2(deal_id=deal_id, version=st["current_version"], actor_id=x_actor_id, verbose=False)
    return {
        "deal_id": deal_id,
        "version": st["current_version"],
        "overall_policy": res["overall_policy"],
        "policy_result": res["policy_result"],
        "parity": f"{res['parity_passed']}/{res['parity_total']}",
    }


@app.post("/api/v1/deals/{deal_id}/approve")
def checker_approve(
    deal_id: str,
    req: ApproveReq,
    x_actor_id: str = Header("checker_dcm_02"),
    x_actor_role: str = Header("CHECKER"),
) -> Dict[str, Any]:
    conn = get_conn()
    st = conn.execute("SELECT * FROM deal_state WHERE deal_id=?", (deal_id,)).fetchone()
    if not st:
        conn.close()
        raise HTTPException(status_code=404, detail="Deal not found")
    if x_actor_role.upper() != "CHECKER":
        conn.close()
        raise HTTPException(status_code=403, detail="Only a CHECKER role can lock final approval.")
    if st["maker_id"] and x_actor_id == st["maker_id"]:
        conn.close()
        raise HTTPException(
            status_code=409,
            detail=f"4-Eyes Governance Violation: checker_id ('{x_actor_id}') cannot equal maker_id ('{st['maker_id']}').",
        )

    conn.execute(
        "UPDATE deal_state SET approval_status='CHECKER_APPROVED', checker_id=?, updated_at=? WHERE deal_id=?",
        (x_actor_id, utc_now_iso(), deal_id),
    )
    ev_hash = append_audit(conn, deal_id, st["current_version"], x_actor_id, "CHECKER_APPROVE", deal_id, "CHECKER_APPROVED", req.approval_note)
    conn.close()
    return {"deal_id": deal_id, "version": st["current_version"], "approval_status": "CHECKER_APPROVED", "checker_id": x_actor_id, "audit_hash": ev_hash}


class ProfileUpdateReq(BaseModel):
    profile: str  # MAINBOARD or SME


@app.get("/api/v1/profiles")
def get_profiles() -> Dict[str, Any]:
    prof_path = CONFIG_DIR / "profiles.yaml"
    if not prof_path.exists():
        return {"profiles": {}}
    return yaml.safe_load(prof_path.read_text(encoding="utf-8")) or {"profiles": {}}


@app.post("/api/v1/deals/{deal_id}/profile")
def update_deal_profile(
    deal_id: str,
    req: ProfileUpdateReq,
    x_actor_id: str = Header("maker_dcm_01"),
) -> Dict[str, Any]:
    prof = req.profile.strip().upper()
    if prof not in ("MAINBOARD", "SME"):
        raise HTTPException(status_code=400, detail="profile must be MAINBOARD or SME")
    conn = get_conn()
    st = conn.execute("SELECT * FROM deal_state WHERE deal_id=?", (deal_id,)).fetchone()
    if not st:
        conn.close()
        raise HTTPException(status_code=404, detail="Deal not found")
    conn.execute("UPDATE deal_state SET profile=?, updated_at=? WHERE deal_id=?", (prof, utc_now_iso(), deal_id))
    conn.commit()
    append_audit(conn, deal_id, st["current_version"], x_actor_id, "SET_PROFILE", deal_id, prof, f"Switched IPO profile to {prof}")
    conn.close()
    res = run_phase2(deal_id=deal_id, version=st["current_version"], actor_id=x_actor_id, verbose=False)
    return {"deal_id": deal_id, "profile": prof, "overall_policy": res["overall_policy"], "parity": f"{res['parity_passed']}/{res['parity_total']}"}


@app.get("/api/v1/deals/{deal_id}/download/{artifact}")
def download_artifact(deal_id: str, artifact: str, version: Optional[str] = None) -> Any:
    conn = get_conn()
    st = conn.execute("SELECT current_version FROM deal_state WHERE deal_id=?", (deal_id,)).fetchone()
    ver = version or (st["current_version"] if st else "v1.0")
    prefix = "Tonbo" if deal_id == "TONBO-2026" else deal_id
    slug = deal_id.replace("-", "_")

    if artifact == "excel":
        p = ARTIFACTS_DIR / f"{prefix}_IPO_Working_{ver}.xlsx"
        if not p.exists() and version is None:
            p = ARTIFACTS_DIR / f"{prefix}_IPO_Working_v1.0.xlsx"
        conn.close()
        if not p.exists():
            raise HTTPException(status_code=404, detail=f"Artifact not found for {ver}")
        return FileResponse(p, filename=p.name)

    if artifact == "ic_note":
        p = ARTIFACTS_DIR / f"{prefix}_IC_Note_{ver}.docx"
        if not p.exists() and version is None:
            p = ARTIFACTS_DIR / f"{prefix}_IC_Note_v1.0.docx"
        conn.close()
        if not p.exists():
            raise HTTPException(status_code=404, detail=f"Artifact not found for {ver}")
        return FileResponse(p, filename=p.name)

    if artifact == "ic_note_pdf":
        p_pdf = ARTIFACTS_DIR / f"{prefix}_IC_Note_{ver}.pdf"
        if not p_pdf.exists():
            p_docx = ARTIFACTS_DIR / f"{prefix}_IC_Note_{ver}.docx"
            if not p_docx.exists() and version is None:
                p_docx = ARTIFACTS_DIR / f"{prefix}_IC_Note_v1.0.docx"
            if p_docx.exists():
                converted = convert_docx_to_pdf(p_docx)
                if converted:
                    p_pdf = converted
        conn.close()
        if not p_pdf.exists():
            raise HTTPException(status_code=404, detail="IC Note PDF not available")
        return FileResponse(p_pdf, media_type="application/pdf", filename=p_pdf.name)

    if artifact == "exceptions":
        p = ARTIFACTS_DIR / f"{slug}_Exception_Report_{ver}.xlsx"
        if not p.exists() and version is None:
            p = ARTIFACTS_DIR / f"{slug}_Exception_Report_v1.0.xlsx"
        conn.close()
        if not p.exists():
            raise HTTPException(status_code=404, detail=f"Exception report not found for {ver}")
        return FileResponse(p, filename=p.name)

    if artifact == "exceptions_csv":
        p = ARTIFACTS_DIR / f"{slug}_Exception_Report_{ver}.csv"
        if not p.exists() and version is None:
            p = ARTIFACTS_DIR / f"{slug}_Exception_Report_v1.0.csv"
        conn.close()
        if not p.exists():
            raise HTTPException(status_code=404, detail=f"Exception CSV not found for {ver}")
        return FileResponse(p, filename=p.name, media_type="text/csv")

    rows = [dict(r) for r in conn.execute("SELECT * FROM audit_events WHERE deal_id=? ORDER BY seq_no ASC", (deal_id,))]
    chain = verify_audit_chain(conn)
    conn.close()

    if artifact == "audit_json":
        return JSONResponse(content={"deal_id": deal_id, "version": ver, "chain_verification": chain, "events": rows})

    if artifact == "audit_csv":
        buf = io.StringIO()
        if rows:
            writer = csv.DictWriter(buf, fieldnames=list(rows[0].keys()))
            writer.writeheader()
            writer.writerows(rows)
        return StreamingResponse(
            iter([buf.getvalue()]),
            media_type="text/csv",
            headers={"Content-Disposition": f"attachment; filename=AU_Nirnay_Audit_{deal_id}_{ver}.csv"},
        )
    raise HTTPException(status_code=400, detail="Unknown artifact type")

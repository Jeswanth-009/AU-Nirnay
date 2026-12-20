from __future__ import annotations

import csv
import io
import json
import os
import re
import sqlite3
import sys
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Query, UploadFile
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
    ROOT,
    UPLOAD_DIR,
    append_audit,
    assert_version_writable,
    ensure_deal,
    get_conn,
    init_all_tables,
    next_minor_version,
    record_version_snapshot,
    utc_now_iso,
    verify_audit_chain,
    version_tuple,
)
from backend.bootstrap_sandbox import bootstrap_if_empty
from backend.bank_desk import (
    get_bank_desk_snapshot,
    upsert_deal_desk_exposure,
    verify_bank_policy_by_checker,
)
from backend.evidence_graph import (
    LIFECYCLE_STAGES,
    infer_lifecycle_stage,
    init_phase4_tables,
    rebuild_deal_evidence_graph,
    trace_evidence_node,
    update_lifecycle_stage,
)
from backend.exception_report import build_exception_report
from backend.forensics import (
    compute_anchor_sebi_audit,
    compute_filing_deltas,
    compute_forensic_flags,
)
from backend.rhp_copilot import answer_rhp_question
from backend.phase1_run import ingest_single_document
from backend.phase2_engine import run_phase2
from backend.phase3_ocr_and_ic import convert_docx_to_pdf, run_phase3, run_scanned_policy_ocr
from backend.security import (
    AU_APP_MODE,
    AuthUser,
    _extract_bearer,
    assert_confidentiality_access,
    assert_deal_access,
    authenticate_user,
    create_access_token,
    create_media_token,
    decode_and_verify_token,
    get_current_user,
    get_current_user_for_media,
    init_auth_tables,
    read_validated_upload,
    redact_for_role,
    require_roles,
    revoke_token,
    verify_media_token,
)

APP_MODE = os.getenv("APP_MODE", "LOCAL").upper()
READONLY_ROLES = {"AUDITOR_READONLY", "AUDITOR", "GUEST"}


def _require_writable_version(conn: Any, deal_id: str, version: str) -> None:
    try:
        assert_version_writable(conn, deal_id, version)
    except ValueError as exc:
        conn.close()
        raise HTTPException(status_code=409, detail=str(exc)) from exc

init_auth_tables()

DEFAULT_ORIGINS = (
    "http://localhost:5173,"
    "http://127.0.0.1:5173,"
    "http://localhost:3000,"
    "http://127.0.0.1:3000,"
    "https://au-nirnay.vercel.app"
)
ALLOWED_ORIGINS = [
    o.strip().rstrip("/")
    for o in os.environ.get("ALLOWED_ORIGINS", DEFAULT_ORIGINS).split(",")
    if o.strip()
]

app = FastAPI(title="AU Nirnay API", version="1.2.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
    expose_headers=["Accept-Ranges", "Content-Length", "Content-Range"],
)


def _is_restricted_doc(doc: Dict[str, Any]) -> bool:
    conf = str(doc.get("confidentiality") or "").upper()
    lic = str(doc.get("license_flag") or "").upper()
    return conf == "RESTRICTED" or "RESTRICTED" in lic


class LoginRequest(BaseModel):
    username: str
    password: str


@app.post("/api/v1/auth/login")
def auth_login(req: LoginRequest) -> Dict[str, Any]:
    user_row = authenticate_user(req.username, req.password)
    if not user_row:
        raise HTTPException(status_code=401, detail="Invalid credentials.")
    token, exp, _jti = create_access_token(user_row)
    return {
        "access_token": token,
        "token_type": "bearer",
        "expires_at": exp,
        "user": {
            "actor_id": user_row["actor_id"],
            "role": user_row["role"],
            "display_name": user_row["display_name"],
            "deal_scope": user_row["deal_scope"],
        },
    }


@app.post("/api/v1/auth/logout")
def auth_logout(user: AuthUser = Depends(get_current_user)) -> Dict[str, Any]:
    revoke_token(user.jti, user.exp)
    return {"status": "REVOKED", "actor_id": user.actor_id}


@app.get("/api/v1/auth/me")
def auth_me(user: AuthUser = Depends(get_current_user)) -> Dict[str, Any]:
    return {
        "actor_id": user.actor_id,
        "role": user.role,
        "display_name": user.display_name,
        "deal_scope": user.deal_scope,
        "exp": user.exp,
    }


class MediaTokenReq(BaseModel):
    deal_id: str
    resource_type: str = "download"  # download | pdf | crop
    resource_id: str = "*"


@app.post("/api/v1/auth/media-token")
def issue_media_token(
    req: MediaTokenReq,
    user: AuthUser = Depends(get_current_user),
) -> Dict[str, Any]:
    assert_deal_access(user, req.deal_id)
    mt = create_media_token(
        user=user,
        deal_id=req.deal_id,
        resource_type=req.resource_type,
        resource_id=req.resource_id,
        ttl_sec=60,
    )
    return {"media_token": mt, "expires_in_sec": 60}


@app.on_event("startup")
def on_startup() -> None:
    conn = init_all_tables()
    doc_cnt = conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
    if doc_cnt == 0:
        conn.close()
        boot = bootstrap_if_empty(APP_MODE)
        print(f"[AU Nirnay API] Bootstrapped fresh {APP_MODE} container: {boot}")
        return
    if conn.execute("SELECT 1 FROM deal_state WHERE deal_id='TONBO-2026'").fetchone():
        run_scanned_policy_ocr(conn, "TONBO-2026", "v1.0", skip_if_exists=True)
    conn.close()
    print(f"[AU Nirnay API] Ready in {APP_MODE} mode | Existing documents: {doc_cnt}")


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
    "M-10": [("FLOOR_PRICE", "AS_OF_OFFER"), ("DILUTED_EPS", "FY26")],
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


class CreateDealReq(BaseModel):
    deal_id: str
    issuer_name: str
    as_of_date: str = "2026-12-15"
    profile: str = "MAINBOARD"


class RunPipelineReq(BaseModel):
    use_llm: bool = False
    reingest_docs: bool = False


class ProfileUpdateReq(BaseModel):
    profile: str


class BankModeUpdateReq(BaseModel):
    bank_mode: str  # AU_SFB or AU_UNIVERSAL_TRANSITION


class CopilotAskReq(BaseModel):
    question: str
    use_llm: bool = True


class SimulateBidReq(BaseModel):
    proposed_bid_cr: float
    bid_price: Optional[float] = None
    bid_route: str = "QIB_NON_ANCHOR"
    stop_loss_waiver: bool = False
    expected_qib_oversub_x: float = 25.0
    treps_rate_pct: float = 6.50
    fd_7d_rate_pct: float = 5.50
    gmp_inr: Optional[float] = None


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


class FieldOverrideReq(BaseModel):
    field_name: str
    period: str = "AS_OF_OFFER"
    override_value: str
    unit: str = "INR"
    reason: str


class RegenerateReq(BaseModel):
    reason: str
    use_llm: bool = False


class ApproveReq(BaseModel):
    action: str = "APPROVE_WORKING"  # SUBMIT_DRAFT | APPROVE_WORKING | MARK_DEVIATION_REVIEW | RETURN_FOR_CORRECTION
    approval_note: str = ""
    rationale: str = ""


class IcSectionReviewReq(BaseModel):
    reviewer_status: str  # APPROVED, NEEDS_REVISION, PENDING
    note: str = ""


@app.get("/api/v1/health")
def health() -> Dict[str, Any]:
    return {"status": "ok", "mode": APP_MODE, "app_mode": AU_APP_MODE, "db_exists": DB_PATH.exists()}


@app.get("/api/v1/profiles")
def get_profiles() -> Dict[str, Any]:
    prof_path = CONFIG_DIR / "profiles.yaml"
    if not prof_path.exists():
        return {"profiles": {}}
    return yaml.safe_load(prof_path.read_text(encoding="utf-8")) or {"profiles": {}}


@app.get("/api/v1/deals")
def list_deals(user: AuthUser = Depends(get_current_user)) -> Dict[str, Any]:
    conn = get_conn()
    rows = [dict(r) for r in conn.execute("SELECT * FROM deal_state ORDER BY updated_at DESC")]
    if user.deal_scope != "*":
        allowed = {d.strip() for d in user.deal_scope.split(",") if d.strip()}
        rows = [r for r in rows if r["deal_id"] in allowed]
    for r in rows:
        r["doc_count"] = conn.execute("SELECT COUNT(*) FROM documents WHERE deal_id=?", (r["deal_id"],)).fetchone()[0]
    conn.close()
    if user.role == "AUDITOR_READONLY":
        rows = [{k: r.get(k) for k in ("deal_id", "issuer_name", "profile", "current_version", "approval_status", "updated_at", "doc_count")} for r in rows]
    return {"deals": rows}


@app.post("/api/v1/deals")
def create_deal(
    req: CreateDealReq,
    user: AuthUser = Depends(require_roles("MAKER", "CHECKER")),
) -> Dict[str, Any]:
    clean_id = re.sub(r"[^A-Za-z0-9_-]", "-", req.deal_id.strip().upper())
    if len(clean_id) < 3:
        raise HTTPException(status_code=400, detail="deal_id must be at least 3 characters.")
    prof = req.profile.strip().upper()
    if prof not in ("MAINBOARD", "SME"):
        raise HTTPException(status_code=400, detail="profile must be MAINBOARD or SME.")

    conn = get_conn()
    existing = conn.execute("SELECT deal_id FROM deal_state WHERE deal_id=?", (clean_id,)).fetchone()
    if existing:
        conn.close()
        raise HTTPException(status_code=409, detail=f"Deal '{clean_id}' already exists.")

    deal = ensure_deal(conn, clean_id, issuer_name=req.issuer_name.strip(), as_of_date=req.as_of_date.strip(), profile=prof, version="v1.0")
    ev_hash = append_audit(conn, clean_id, "v1.0", user.actor_id, "CREATE_DEAL", clean_id, f"{req.issuer_name.strip()} ({prof})", "Created new IPO appraisal deal workspace")
    conn.close()
    return {"deal": deal, "audit_hash": ev_hash}


@app.post("/api/v1/deals/{deal_id}/profile")
def update_deal_profile(
    deal_id: str,
    req: ProfileUpdateReq,
    user: AuthUser = Depends(require_roles("MAKER", "CHECKER")),
) -> Dict[str, Any]:
    assert_deal_access(user, deal_id)
    prof = req.profile.strip().upper()
    if prof not in ("MAINBOARD", "SME"):
        raise HTTPException(status_code=400, detail="profile must be MAINBOARD or SME")
    conn = get_conn()
    st = conn.execute("SELECT * FROM deal_state WHERE deal_id=?", (deal_id,)).fetchone()
    if not st:
        conn.close()
        raise HTTPException(status_code=404, detail="Deal not found")
    _require_writable_version(conn, deal_id, st["current_version"])
    conn.execute("UPDATE deal_state SET profile=?, updated_at=? WHERE deal_id=?", (prof, utc_now_iso(), deal_id))
    conn.commit()
    append_audit(conn, deal_id, st["current_version"], user.actor_id, "SET_PROFILE", deal_id, prof, f"Switched IPO profile to {prof}")
    conn.close()
    res = run_phase2(deal_id=deal_id, version=st["current_version"], actor_id=user.actor_id, verbose=False)
    return {"deal_id": deal_id, "profile": prof, "overall_policy": res["overall_policy"], "parity": f"{res['parity_passed']}/{res['parity_total']}"}


@app.post("/api/v1/deals/{deal_id}/bank-mode")
def update_bank_mode(
    deal_id: str,
    req: BankModeUpdateReq,
    user: AuthUser = Depends(require_roles("MAKER", "CHECKER")),
) -> Dict[str, Any]:
    assert_deal_access(user, deal_id)
    mode = req.bank_mode.strip().upper()
    if mode not in ("AU_SFB", "AU_UNIVERSAL_TRANSITION"):
        raise HTTPException(status_code=400, detail="bank_mode must be AU_SFB or AU_UNIVERSAL_TRANSITION")
    conn = get_conn()
    st = conn.execute("SELECT * FROM deal_state WHERE deal_id=?", (deal_id,)).fetchone()
    if not st:
        conn.close()
        raise HTTPException(status_code=404, detail="Deal not found")
    _require_writable_version(conn, deal_id, st["current_version"])
    conn.execute("UPDATE deal_state SET bank_mode=?, updated_at=? WHERE deal_id=?", (mode, utc_now_iso(), deal_id))
    conn.commit()
    append_audit(
        conn, deal_id, st["current_version"], user.actor_id, "SET_BANK_MODE", deal_id, mode,
        f"Switched RBI CME governance mode to {mode}",
    )
    conn.close()
    res = run_phase2(deal_id=deal_id, version=st["current_version"], actor_id=user.actor_id, verbose=False)
    return {
        "deal_id": deal_id,
        "bank_mode": mode,
        "overall_policy": res["overall_policy"],
        "parity": f"{res['parity_passed']}/{res['parity_total']}",
    }


@app.post("/api/v1/deals/{deal_id}/ask")
def ask_rhp_copilot(
    deal_id: str,
    req: CopilotAskReq,
    user: AuthUser = Depends(require_roles("MAKER", "CHECKER")),
) -> Dict[str, Any]:
    assert_deal_access(user, deal_id)
    exclude_restricted = (user.role in READONLY_ROLES) or (APP_MODE == "SANDBOX")
    conn = get_conn()
    st = conn.execute("SELECT deal_id FROM deal_state WHERE deal_id=?", (deal_id,)).fetchone()
    if not st:
        conn.close()
        raise HTTPException(status_code=404, detail="Deal not found")
    try:
        result = answer_rhp_question(
            conn=conn,
            deal_id=deal_id,
            question=req.question,
            use_llm=req.use_llm,
            exclude_restricted=exclude_restricted,
        )
    except ValueError as exc:
        conn.close()
        raise HTTPException(status_code=400, detail=str(exc))
    conn.close()
    return redact_for_role(result, user.role)


@app.post("/api/v1/deals/{deal_id}/run-pipeline")
def run_deal_pipeline(
    deal_id: str,
    req: RunPipelineReq,
    user: AuthUser = Depends(require_roles("MAKER", "CHECKER")),
) -> Dict[str, Any]:
    assert_deal_access(user, deal_id)
    conn = get_conn()
    st = conn.execute("SELECT * FROM deal_state WHERE deal_id=?", (deal_id,)).fetchone()
    if not st:
        conn.close()
        raise HTTPException(status_code=404, detail="Deal not found")
    ver = st["current_version"]
    _require_writable_version(conn, deal_id, ver)
    docs = [dict(r) for r in conn.execute("SELECT * FROM documents WHERE deal_id=? ORDER BY doc_id", (deal_id,))]
    if not docs:
        conn.close()
        raise HTTPException(status_code=400, detail="Upload at least one document (e.g. RHP/DRHP PDF) before running the pipeline.")

    t0 = time.perf_counter()
    timings: Dict[str, float] = {}

    if req.reingest_docs:
        t1 = time.perf_counter()
        for drow in docs:
            p = Path(drow["storage_uri"])
            if p.exists():
                ingest_single_document(
                    conn=conn,
                    deal_id=deal_id,
                    pdf_path=p,
                    version=ver,
                    doc_id=drow["doc_id"],
                    doc_type_override=drow["detected_type"],
                    confidentiality=drow["confidentiality"],
                    actor_id=user.actor_id,
                    retrieval_ts=drow.get("retrieval_ts"),
                    version_date=drow.get("version_date"),
                    source_owner=drow.get("source_owner") or "FILING",
                    primary_evidence_allowed=bool(drow.get("primary_evidence_allowed", 1)),
                    license_flag=drow.get("license_flag") or "STANDARD",
                    verbose=False,
                )
        timings["reingest_sec"] = round(time.perf_counter() - t1, 2)
    conn.close()

    t2 = time.perf_counter()
    p2 = run_phase2(deal_id=deal_id, version=ver, actor_id=user.actor_id, verbose=False)
    timings["phase2_sec"] = round(time.perf_counter() - t2, 2)

    t3 = time.perf_counter()
    p3 = run_phase3(deal_id=deal_id, version=ver, actor_id=user.actor_id, use_llm=req.use_llm, skip_ocr=False, reuse_narratives=False, verbose=False)
    timings["phase3_sec"] = round(time.perf_counter() - t3, 2)
    timings["total_sec"] = round(time.perf_counter() - t0, 2)

    return {
        "deal_id": deal_id,
        "version": ver,
        "parity": f"{p2['parity_passed']}/{p2['parity_total']}",
        "overall_policy": p2["overall_policy"],
        "charts": list((p3.get("charts") or {}).keys()),
        "pdf_ready": bool(p3.get("pdf_path")),
        "timings": timings,
    }


@app.get("/api/v1/deals/{deal_id}/summary")
def get_deal_summary(
    deal_id: str,
    user: AuthUser = Depends(require_roles("MAKER", "CHECKER")),
) -> Dict[str, Any]:
    assert_deal_access(user, deal_id)
    role = user.role
    is_readonly = role in READONLY_ROLES

    conn = get_conn()
    st = conn.execute("SELECT * FROM deal_state WHERE deal_id=?", (deal_id,)).fetchone()
    if not st:
        conn.close()
        raise HTTPException(status_code=404, detail="Deal not found")
    state = dict(st)
    ver = state["current_version"]

    docs = [dict(r) for r in conn.execute("SELECT * FROM documents WHERE deal_id=? ORDER BY doc_id", (deal_id,))]
    now_utc = datetime.now(timezone.utc)
    restricted_doc_ids = set()
    for d in docs:
        d["stale_24h"] = False
        if d.get("detected_type") == "PUBLIC_SNAPSHOT" and d.get("retrieval_ts"):
            try:
                rts = datetime.fromisoformat(d["retrieval_ts"].replace("Z", "+00:00"))
                d["stale_24h"] = (now_utc - rts) > timedelta(hours=24)
            except Exception:
                pass
        d["redacted"] = False
        if _is_restricted_doc(d):
            restricted_doc_ids.add(d["doc_id"])
            if is_readonly:
                d["redacted"] = True
                d["file_name"] = f"[REDACTED — {d['confidentiality']} / {d.get('license_flag', 'RESTRICTED')}]"
                d["storage_uri"] = "[REDACTED]"

    ef_rows = conn.execute(
        """
        SELECT ef.*, d.file_name, d.detected_type, d.confidentiality, d.license_flag
        FROM extracted_fields ef
        JOIN documents d ON ef.source_doc_id = d.doc_id
        WHERE ef.deal_id = ? AND d.primary_evidence_allowed = 1
        ORDER BY CASE d.detected_type WHEN 'RHP' THEN 1 WHEN 'PRICE_BAND_AD' THEN 2 WHEN 'ANCHOR_LETTER' THEN 3 WHEN 'DRHP' THEN 4 ELSE 5 END
        """,
        (deal_id,),
    ).fetchall()
    field_lookup: Dict[tuple, Dict[str, Any]] = {}
    for r in ef_rows:
        key = (r["field_name"], r["period"])
        if key not in field_lookup:
            item = dict(r)
            item["bbox"] = json.loads(item["bbox_json"]) if item.get("bbox_json") else None
            if is_readonly and item["source_doc_id"] in restricted_doc_ids:
                item["raw_value"] = "[REDACTED]"
                item["file_name"] = "[REDACTED — RESTRICTED]"
                item["bbox"] = None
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

    # P-20: Mask confidential Bank CME exposure figures for AUDITOR_READONLY while keeping status verifiable
    if is_readonly:
        for c_row in compliance:
            if c_row["rule_id"] in {"POL-05", "POL-06", "POL-07", "POL-08", "POL-09", "POL-10"}:
                if c_row.get("actual_value") and "Pending" not in str(c_row["actual_value"]):
                    c_row["actual_value"] = "[REDACTED — RESTRICTED CME]"
                if c_row.get("headroom_value") and c_row["headroom_value"] not in ("PENDING", "N/A"):
                    c_row["headroom_value"] = "[REDACTED]"

    exceptions = [dict(r) for r in conn.execute("SELECT * FROM exceptions WHERE deal_id=? AND version=? ORDER BY severity, exception_id", (deal_id, ver))]
    if not exceptions:
        exceptions = [dict(r) for r in conn.execute("SELECT * FROM exceptions WHERE deal_id=? AND version='v1.0' ORDER BY severity, exception_id", (deal_id,))]
    for ex in exceptions:
        ex["competing_values"] = json.loads(ex["competing_values_json"]) if ex.get("competing_values_json") else []

    ocr_items = [dict(r) for r in conn.execute("SELECT * FROM ocr_review_items WHERE deal_id=? ORDER BY item_id", (deal_id,))]
    if is_readonly:
        for o in ocr_items:
            if o["item_id"].startswith("OCR-POL-"):
                o["extracted_text"] = "[REDACTED — RESTRICTED INTERNAL POLICY EXTRACT]"

    comments = [dict(r) for r in conn.execute("SELECT * FROM reviewer_comments WHERE deal_id=? ORDER BY created_at DESC", (deal_id,))]
    audit_rows = [dict(r) for r in conn.execute("SELECT * FROM audit_events WHERE deal_id=? ORDER BY seq_no DESC LIMIT 50", (deal_id,))]
    peers = [dict(r) for r in conn.execute("SELECT * FROM listed_peers WHERE deal_id=? ORDER BY company_name", (deal_id,))]
    anchor_rows = [dict(r) for r in conn.execute("SELECT * FROM anchor_allocations WHERE deal_id=? ORDER BY category, sno", (deal_id,))]
    narrative_facts = [dict(r) for r in conn.execute("SELECT * FROM narrative_facts WHERE deal_id=? AND version=? ORDER BY section_key, rowid", (deal_id, ver))]
    if not narrative_facts:
        narrative_facts = [dict(r) for r in conn.execute("SELECT * FROM narrative_facts WHERE deal_id=? ORDER BY section_key, rowid", (deal_id,))]

    ic_sections = [dict(r) for r in conn.execute("SELECT * FROM ic_note_sections WHERE deal_id=? AND version=? ORDER BY section_number ASC", (deal_id, ver))]
    if not ic_sections:
        ic_sections = [dict(r) for r in conn.execute("SELECT * FROM ic_note_sections WHERE deal_id=? AND version='v1.0' ORDER BY section_number ASC", (deal_id,))]
    for sec in ic_sections:
        sec["verified_facts"] = json.loads(sec["verified_facts_json"]) if sec.get("verified_facts_json") else []
        sec["calculated_facts"] = json.loads(sec["calculated_facts_json"]) if sec.get("calculated_facts_json") else []
        sec["dropped_claims"] = json.loads(sec["dropped_claims_json"]) if sec.get("dropped_claims_json") else []
        sec["sources"] = json.loads(sec["sources_json"]) if sec.get("sources_json") else []

    versions = [dict(r) for r in conn.execute("SELECT * FROM deal_versions WHERE deal_id=? ORDER BY created_at DESC", (deal_id,))]
    for vrow in versions:
        vrow["diff"] = json.loads(vrow["diff_json"]) if vrow.get("diff_json") else {}
        vrow["artifacts"] = json.loads(vrow["artifacts_json"]) if vrow.get("artifacts_json") else {}
    overrides = [dict(r) for r in conn.execute("SELECT * FROM field_overrides WHERE deal_id=? ORDER BY created_at DESC", (deal_id,))]

    cap_rec = field_lookup.get(("CAP_PRICE", "AS_OF_OFFER"))
    cap_dec = None
    if cap_rec and not str(cap_rec.get("raw_value", "")).startswith("[REDACTED"):
        try:
            from decimal import Decimal
            cap_dec = Decimal(str(cap_rec["raw_value"]).replace(",", ""))
        except Exception:
            cap_dec = None

    filing_deltas = compute_filing_deltas(conn, deal_id)
    anchor_sebi_audit = compute_anchor_sebi_audit(conn, deal_id, ver, cap_dec)
    if anchor_sebi_audit.get("available"):
        from decimal import Decimal as _AncDec
        from backend.organizer_parsers import compute_anchor_sebi_nov2025_cap
        _all_anc = [
            {"name": r["investor_name"], "shares": r["shares"]}
            for r in anchor_rows
            if r.get("category") == "ALL_ANCHOR_INVESTORS"
        ]
        if _all_anc:
            anchor_sebi_audit["sebi_nov2025_investor_cap"] = compute_anchor_sebi_nov2025_cap(
                _all_anc,
                _AncDec(str(anchor_sebi_audit.get("total_amount_cr") or "0")),
            )
    forensic_radar = compute_forensic_flags(
        conn=conn,
        deal_id=deal_id,
        version=ver,
        metrics_list=metrics,
        field_lookup=field_lookup,
        anchor_audit=anchor_sebi_audit,
        filing_deltas=filing_deltas,
    )

    rhp_peers = [
        dict(r)
        for r in conn.execute(
            """
            SELECT lp.* FROM listed_peers lp
            JOIN documents d ON lp.source_doc_id = d.doc_id
            WHERE lp.deal_id=? AND d.detected_type='RHP'
            ORDER BY lp.company_name
            """,
            (deal_id,),
        )
    ]
    if rhp_peers:
        peers = rhp_peers

    def _field_cr(fname: str, period: str) -> Optional[float]:
        rec = field_lookup.get((fname, period))
        if not rec or str(rec.get("raw_value", "")).startswith("[REDACTED"):
            return None
        try:
            v = float(str(rec["raw_value"]).replace(",", ""))
            if rec.get("unit") == "INR_Mn":
                return round(v / 10.0, 2)
            if rec.get("unit") == "INR_Lakh":
                return round(v / 100.0, 2)
            return round(v, 2)
        except Exception:
            return None

    def _field_raw(fname: str, period: str) -> Optional[float]:
        rec = field_lookup.get((fname, period))
        if not rec or str(rec.get("raw_value", "")).startswith("[REDACTED"):
            return None
        try:
            return float(str(rec["raw_value"]).replace(",", ""))
        except Exception:
            return None

    financial_trajectory = [
        {
            "period": per,
            "revenue_cr": _field_cr("REVENUE_FROM_OPS", per),
            "pat_cr": _field_cr("RESTATED_PAT", per),
            "ocf_cr": _field_cr("NET_OCF", per),
        }
        for per in ("FY24", "FY25", "FY26")
    ]

    pbt_26_f = _field_cr("RESTATED_PBT", "FY26")
    oi_26_f = _field_cr("OTHER_INCOME", "FY26")
    fin_26_f = _field_cr("FINANCE_COSTS", "FY26")
    dep_26_f = _field_cr("DEPRECIATION", "FY26")
    ebitda_26_f = (
        round((pbt_26_f - (oi_26_f or 0.0)) + fin_26_f + dep_26_f, 2)
        if all(x is not None for x in (pbt_26_f, fin_26_f, dep_26_f))
        else None
    )
    post_sh_f = _field_raw("POST_ISSUE_SHARES", "AS_OF_OFFER")
    eq_26_f = _field_cr("TOTAL_EQUITY", "FY26")
    nav_26_f = round((eq_26_f * 1e7) / post_sh_f, 4) if (eq_26_f and post_sh_f) else None
    st_debt_f = _field_cr("SHORT_TERM_BORROWINGS", "FY26")
    lt_debt_f = _field_cr("LONG_TERM_BORROWINGS", "FY26")
    debt_26_f = ((st_debt_f or 0.0) + (lt_debt_f or 0.0)) if st_debt_f is not None else None
    cash_main_f = _field_cr("CASH_AND_BANK", "FY26")
    cash_other_f = _field_cr("OTHER_BANK_BALANCES", "FY26")
    cash_26_f = (cash_main_f + cash_other_f) if (cash_main_f is not None and cash_other_f is not None) else None
    ofs_raw_f = _field_raw("OFS_SHARES", "AS_OF_OFFER")
    fresh_raw_f = _field_raw("FRESH_ISSUE_SHARES", "AS_OF_OFFER")
    ofs_sh_f = ((ofs_raw_f or 0.0) + (fresh_raw_f or 0.0)) if (ofs_raw_f is not None or fresh_raw_f is not None) else None

    sensitivity_inputs = {
        "post_shares": post_sh_f,
        "offer_shares": ofs_sh_f,
        "cap_price": _field_raw("CAP_PRICE", "AS_OF_OFFER"),
        "floor_price": _field_raw("FLOOR_PRICE", "AS_OF_OFFER"),
        "eps_fy26": _field_raw("DILUTED_EPS", "FY26"),
        "nav_fy26": nav_26_f,
        "debt_fy26_cr": round(debt_26_f, 2) if debt_26_f is not None else None,
        "cash_fy26_cr": round(cash_26_f, 2) if cash_26_f is not None else None,
        "ebitda_fy26_cr": ebitda_26_f,
    }

    from decimal import Decimal as _Dec
    from backend.au_treasury_engine import compute_treasury_working, evaluate_au_policy_suite, load_dynamic_deal_inputs

    chain = verify_audit_chain(conn)
    dyn = load_dynamic_deal_inputs(conn, deal_id, state, version=ver)
    conn.close()
    _cap_raw = sensitivity_inputs.get("cap_price") or dyn.get("cap_price")
    _post_raw = sensitivity_inputs.get("post_shares") or dyn.get("post_issue_shares")
    _cap_p = _Dec(str(_cap_raw)) if _cap_raw not in (None, "", "MISSING_INPUT") else None
    _post_sh = _Dec(str(_post_raw)) if _post_raw not in (None, "", "MISSING_INPUT") else None
    _mcap_val = (_post_sh * _cap_p) / _Dec("10000000") if (_post_sh and _cap_p) else None
    _bid_val = _Dec(str(state["proposed_bid_cr"])) if state.get("proposed_bid_cr") not in (None, "", "MISSING_INPUT") else None
    _oversub = _Dec(str(state["expected_qib_oversub_x"])) if state.get("expected_qib_oversub_x") not in (None, "", "MISSING_INPUT") else None
    _treps = _Dec(str(state.get("treps_rate_pct") or "6.50"))
    _fd7 = _Dec(str(state.get("fd_7d_rate_pct") or "5.50"))
    _gmp = dyn["gmp_inr"]

    au_treasury = compute_treasury_working(
        proposed_bid_cr=_bid_val,
        cap_price=_cap_p,
        lot_size=dyn["lot_size"],
        max_qib_shares=dyn["max_qib_shares"],
        expected_oversub_x=_oversub,
        treps_rate_pct=_treps,
        fd_7d_rate_pct=_fd7,
        gmp_inr=_gmp,
        gmp_timestamp=dyn["gmp_timestamp"] or ("16 Oct 2026 (Approved Snapshot)" if _gmp else ""),
    )
    _m14 = next((m for m in metrics if m["metric_code"] == "M-14"), None)
    _ff_str = str(_m14["display_value"]).replace("%", "") if (_m14 and _m14.get("display_value") not in (None, "MISSING_INPUT", "N/A")) else None
    _cr_field = field_lookup.get(("CREDIT_RATING", "AS_OF_OFFER"))
    _cr_str = str(_cr_field["raw_value"]) if _cr_field else (dyn["credit_rating"] or "")
    _ofs_f = field_lookup.get(("OFS_SHARES", "AS_OF_OFFER"))
    _fresh_f = field_lookup.get(("FRESH_ISSUE_SHARES", "AS_OF_OFFER"))
    _pub_ff_str = _ff_str
    try:
        _tot_off = float(str(_ofs_f["raw_value"]).replace(",", "")) if _ofs_f else 0.0
        _tot_off += float(str(_fresh_f["raw_value"]).replace(",", "")) if _fresh_f else 0.0
        if _tot_off > 0 and _post_sh:
            _pub_ff_str = f"{(_tot_off / float(_post_sh)) * 100.0:.2f}"
    except Exception:
        pass
    _rev24_b = str((field_lookup.get(("REVENUE_FROM_OPS", "FY24")) or {}).get("basis") or "")
    _rev26_b = str((field_lookup.get(("REVENUE_FROM_OPS", "FY26")) or {}).get("basis") or "")
    _basis_note = dyn.get("accounting_basis_note") or (
        f"FY24 {_rev24_b}; FY25-FY26 {_rev26_b}" if (_rev24_b and _rev26_b and _rev24_b != _rev26_b) else ""
    )

    au_policy_suite = evaluate_au_policy_suite(
        profile=str(state.get("profile") or "MAINBOARD"),
        bank_mode=str(state.get("bank_mode") or "AU_SFB"),
        deal_inputs={
            "deal_id": deal_id,
            "paid_up_reserves_cr": state.get("paid_up_reserves_cr"),
            "net_worth_cr": state.get("net_worth_cr"),
            "capital_funds_cr": state.get("capital_funds_cr"),
            "existing_cme_sep_cr": state.get("existing_cme_sep_cr"),
            "existing_equity_cr": state.get("existing_equity_cr"),
            "existing_mb_ipo_pipeline_cr": state.get("existing_mb_ipo_pipeline_cr"),
            "mcap_cap_cr": str(_mcap_val) if _mcap_val is not None else None,
            "free_float_pct": _pub_ff_str,
            "post_issue_public_float_pct": _pub_ff_str,
            "ex_anchor_float_pct": _ff_str,
            "profitable_years": (sum(1 for value in (_field_raw("RESTATED_PAT", "FY24"), _field_raw("RESTATED_PAT", "FY25"), _field_raw("RESTATED_PAT", "FY26")) if value > 0) if all(_field_raw("RESTATED_PAT", period) is not None for period in ("FY24", "FY25", "FY26")) else None),
            "accounting_basis_note": _basis_note,
            "credit_rating": _cr_str,
            "track_record_years": dyn["track_record_years"],
            "has_material_litigation": dyn["has_material_litigation"],
            "litigation_note": dyn["litigation_note"],
            "minor_statutory_delay": dyn["minor_statutory_delay"],
            "cap_price": str(_cap_p) if _cap_p is not None else None,
            "bid_route": str(state.get("bid_route") or "QIB_NON_ANCHOR"),
            "stop_loss_waiver": bool(state.get("stop_loss_waiver")),
            "post_issue_shares": str(_post_sh) if _post_sh is not None else None,
            "existing_bank_shares": _field_raw("EXISTING_BANK_SHARES", "AS_OF_OFFER"),
        },
        treasury=au_treasury,
        is_auditor_readonly=is_readonly,
    )

    init_phase4_tables()
    _p4_conn = get_conn()
    _waca_rows = [
        dict(r)
        for r in _p4_conn.execute(
            "SELECT * FROM selling_shareholders WHERE deal_id=? ORDER BY id ASC", (deal_id,)
        ).fetchall()
    ]
    _board_rows = [
        dict(r)
        for r in _p4_conn.execute(
            "SELECT * FROM board_directors WHERE deal_id=? ORDER BY id ASC", (deal_id,)
        ).fetchall()
    ]
    _p4_conn.close()
    _lifecycle = infer_lifecycle_stage(deal_id)

    return redact_for_role({
        "deal": state,
        "app_mode": APP_MODE,
        "active_role": role,
        "readonly_mode": is_readonly,
        "parity_summary": {"passed": passed_count, "total": len(metrics), "max_delta": "0.000000"},
        "documents": docs,
        "extracted_fields": [dict(r) for r in ef_rows],
        "metrics": metrics,
        "compliance": compliance,
        "exceptions": exceptions,
        "ocr_items": ocr_items,
        "comments": comments,
        "audit_events": audit_rows,
        "audit_chain": chain,
        "listed_peers": peers,
        "anchor_allocations": anchor_rows,
        "narrative_facts": narrative_facts,
        "ic_sections": ic_sections,
        "versions": versions,
        "overrides": overrides,
        "filing_deltas": filing_deltas,
        "anchor_sebi_audit": anchor_sebi_audit,
        "forensic_radar": forensic_radar,
        "financial_trajectory": financial_trajectory,
        "sensitivity_inputs": sensitivity_inputs,
        "au_treasury": au_treasury,
        "au_policy_suite": au_policy_suite,
        "selling_shareholders": _waca_rows,
        "board_directors": _board_rows,
        "lifecycle_stage": _lifecycle,
        "lifecycle_stages": [{"code": c, "label": l} for c, l in LIFECYCLE_STAGES],
    }, role)


@app.get("/api/v1/documents/{doc_id}/stream")
def stream_document(
    doc_id: str,
    authorization: Optional[str] = Header(None),
    media_token: Optional[str] = Query(None),
    token: Optional[str] = Query(None),
) -> FileResponse:
    conn = get_conn()
    row = conn.execute(
        "SELECT deal_id, storage_uri, file_name, confidentiality, license_flag FROM documents WHERE doc_id=?",
        (doc_id,),
    ).fetchone()
    conn.close()
    if not row:
        raise HTTPException(status_code=404, detail="Document not found")
    user = get_current_user_for_media(
        authorization=authorization,
        media_token=media_token,
        token=token,
        expected_deal_id=row["deal_id"],
        expected_type="pdf",
        expected_resource_id=doc_id,
    )
    assert_deal_access(user, row["deal_id"])
    assert_confidentiality_access(user, row["confidentiality"])
    if (user.role in READONLY_ROLES or APP_MODE == "SANDBOX") and _is_restricted_doc(dict(row)):
        raise HTTPException(
            status_code=403,
            detail="Confidentiality Guard: RESTRICTED document stream is blocked for AUDITOR_READONLY or Public SANDBOX mode.",
        )
    path = Path(row["storage_uri"])
    if not path.exists():
        raise HTTPException(status_code=404, detail=f"File missing on disk: {path.name}")
    return FileResponse(path, media_type="application/pdf", filename=row["file_name"])


@app.get("/api/v1/crops/{filename}")
def get_crop_image(
    filename: str,
    authorization: Optional[str] = Header(None),
    media_token: Optional[str] = Query(None),
    token: Optional[str] = Query(None),
) -> FileResponse:
    if not authorization and not media_token and not token:
        raise HTTPException(status_code=401, detail="Authentication required to access crops.")
    safe_name = Path(filename).name
    target = (CROPS_DIR / safe_name).resolve()
    if not target.is_relative_to(CROPS_DIR.resolve()):
        raise HTTPException(status_code=400, detail="Path traversal blocked.")

    conn = get_conn()
    rows = conn.execute(
        """
        SELECT o.deal_id, o.item_id, o.source_file, d.confidentiality, d.license_flag, o.crop_png_path
        FROM ocr_review_items o
        LEFT JOIN documents d ON o.deal_id = d.deal_id AND o.source_file = d.file_name
        WHERE o.crop_png_path LIKE ?
        """,
        (f"%{safe_name}",),
    ).fetchall()
    conn.close()
    rows = [r for r in rows if Path(str(r["crop_png_path"]).replace("\\", "/")).name == safe_name]
    if len(rows) != 1:
        raise HTTPException(status_code=404, detail="Crop has no authorised source document.")
    row = rows[0]
    is_synthetic_crop = (
        str(row["item_id"] or "").upper().startswith("OCR-POL-")
        or "synthetic" in str(row["source_file"] or "").lower()
    )
    if not row["confidentiality"] and not is_synthetic_crop:
        raise HTTPException(status_code=404, detail="Crop has no authorised source document.")
    user = get_current_user_for_media(
        authorization=authorization,
        media_token=media_token,
        token=token,
        expected_deal_id=row["deal_id"] if row else "*",
        expected_type="crop",
        expected_resource_id=safe_name,
    )
    if row:
        assert_deal_access(user, row["deal_id"])
        assert_confidentiality_access(user, row["confidentiality"] or ("INTERNAL" if is_synthetic_crop else "PUBLIC"))
        if user.role in READONLY_ROLES and (is_synthetic_crop or _is_restricted_doc(dict(row))):
            raise HTTPException(status_code=403, detail="Restricted source crop is unavailable.")

    if not target.exists():
        raise HTTPException(status_code=404, detail="Crop PNG not found")
    return FileResponse(target, media_type="image/png")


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
    user: AuthUser = Depends(require_roles("MAKER", "CHECKER")),
) -> Dict[str, Any]:
    assert_deal_access(user, deal_id)
    conn = get_conn()
    state = conn.execute("SELECT current_version FROM deal_state WHERE deal_id=?", (deal_id,)).fetchone()
    if state:
        _require_writable_version(conn, deal_id, state["current_version"])
    conn.close()
    if APP_MODE == "SANDBOX" and confidentiality.upper() == "RESTRICTED":
        raise HTTPException(status_code=403, detail="RESTRICTED uploads blocked in Public Sandbox.")

    safe_name, content = await read_validated_upload(file)
    dest = (UPLOAD_DIR / f"{uuid.uuid4().hex[:6]}_{safe_name}").resolve()
    if not dest.is_relative_to(UPLOAD_DIR.resolve()):
        raise HTTPException(status_code=400, detail="Path traversal blocked.")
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
        actor_id=user.actor_id,
        retrieval_ts=retrieval_ts,
        version_date=version_date,
        source_owner=source_owner,
        primary_evidence_allowed=primary_evidence_allowed,
        license_flag=license_flag,
        verbose=False,
    )
    conn.close()
    return res


@app.post("/api/v1/deals/{deal_id}/simulate-bid")
def simulate_bid(
    deal_id: str,
    req: SimulateBidReq,
    user: AuthUser = Depends(require_roles("MAKER", "CHECKER")),
) -> Dict[str, Any]:
    assert_deal_access(user, deal_id)
    conn = get_conn()
    st = conn.execute("SELECT * FROM deal_state WHERE deal_id=?", (deal_id,)).fetchone()
    if not st:
        conn.close()
        raise HTTPException(status_code=404, detail="Deal not found")
    _require_writable_version(conn, deal_id, st["current_version"])
    route = req.bid_route.upper()
    if route not in ("QIB_NON_ANCHOR", "ANCHOR"):
        conn.close()
        raise HTTPException(status_code=400, detail="bid_route must be QIB_NON_ANCHOR or ANCHOR")

    conn.execute(
        """
        UPDATE deal_state
        SET proposed_bid_cr=?, bid_price=?, bid_route=?, stop_loss_waiver=?,
            expected_qib_oversub_x=?, treps_rate_pct=?, fd_7d_rate_pct=?, gmp_inr=?, updated_at=?
        WHERE deal_id=?
        """,
        (
            f"{req.proposed_bid_cr:.2f}",
            f"{req.bid_price:.2f}" if req.bid_price else None,
            route,
            int(req.stop_loss_waiver),
            f"{req.expected_qib_oversub_x:.2f}",
            f"{req.treps_rate_pct:.2f}",
            f"{req.fd_7d_rate_pct:.2f}",
            f"{req.gmp_inr:.2f}" if req.gmp_inr is not None else "",
            utc_now_iso(),
            deal_id,
        ),
    )
    conn.commit()
    append_audit(
        conn, deal_id, st["current_version"], user.actor_id, "SIMULATE_BID", deal_id,
        f"Bid={req.proposed_bid_cr:.2f} Cr | Route={route} | Waiver={req.stop_loss_waiver}",
        "Updated proposed bid & route for live Policy/CME evaluation",
    )
    conn.close()

    res = run_phase2(deal_id=deal_id, version=st["current_version"], actor_id=user.actor_id, verbose=False)
    return {
        "deal_id": deal_id,
        "version": st["current_version"],
        "overall_policy": res["overall_policy"],
        "policy_result": res["policy_result"],
        "parity": f"{res['parity_passed']}/{res['parity_total']}",
    }


@app.post("/api/v1/ocr/{item_id}/verify")
def verify_ocr_item(
    item_id: str,
    req: OcrVerifyReq,
    user: AuthUser = Depends(require_roles("MAKER", "CHECKER")),
) -> Dict[str, Any]:
    if req.action.upper() not in ("CONFIRM", "REJECT", "REJECT_REENTER"):
        raise HTTPException(status_code=400, detail="Unsupported OCR review action.")
    if not req.confirmed_value.strip() or not req.clause_anchor.strip() or not req.reason.strip():
        raise HTTPException(status_code=400, detail="A reviewed value, clause reference and reason are required.")
    conn = get_conn()
    row = conn.execute("SELECT * FROM ocr_review_items WHERE item_id=?", (item_id,)).fetchone()
    if not row:
        conn.close()
        raise HTTPException(status_code=404, detail="OCR item not found")
    assert_deal_access(user, row["deal_id"])
    _require_writable_version(conn, row["deal_id"], row["version"])

    new_status = "HUMAN_VERIFIED" if req.action.upper() == "CONFIRM" else "REJECTED_REENTERED"
    now_ts = utc_now_iso()
    conn.execute(
        """
        UPDATE ocr_review_items
        SET extracted_value=?, clause_anchor=?, validation_status=?, reviewer_id=?, reviewer_reason=?, updated_at=?
        WHERE item_id=?
        """,
        (req.confirmed_value, req.clause_anchor, new_status, user.actor_id, req.reason, now_ts, item_id),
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
                        f"OVR-{uuid.uuid4().hex[:8].upper()}", row["deal_id"], next_minor_version(row["version"]),
                        field_name, period, orig_val, req.confirmed_value.strip(), unit,
                        user.actor_id, req.reason, now_ts,
                    ),
                )
                override_recorded = True

    ev_hash = append_audit(
        conn, row["deal_id"], row["version"], user.actor_id,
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
def resolve_exception(
    exception_id: str,
    req: ExceptionResolveReq,
    user: AuthUser = Depends(require_roles("MAKER", "CHECKER")),
) -> Dict[str, Any]:
    conn = get_conn()
    row = conn.execute("SELECT * FROM exceptions WHERE exception_id=? ORDER BY version DESC LIMIT 1", (exception_id,)).fetchone()
    if not row:
        conn.close()
        raise HTTPException(status_code=404, detail="Exception not found")
    assert_deal_access(user, row["deal_id"])
    _require_writable_version(conn, row["deal_id"], row["version"])

    now_ts = utc_now_iso()
    conn.execute(
        """
        UPDATE exceptions
        SET selected_value=?, adjudication_status='RESOLVED', reviewer_id=?, rationale=?, resolved_at=?
        WHERE exception_id=? AND version=?
        """,
        (f"{req.selected_value} ({req.selected_source})", user.actor_id, req.rationale, now_ts, exception_id, row["version"]),
    )

    watermark_applied = False
    if row["category"] == "STALE_SNAPSHOT":
        choice = req.selected_value.upper()
        if "WATERMARK" in choice or "PROCEED" in choice:
            note = f"STALE MARKET DATA WATERMARK — Approved by {user.actor_id} ({now_ts[:10]}): {req.rationale}"
            conn.execute(
                "UPDATE deal_state SET stale_watermark=1, stale_watermark_note=?, updated_at=? WHERE deal_id=?",
                (note, now_ts, row["deal_id"]),
            )
            append_audit(conn, row["deal_id"], row["version"], user.actor_id, "STALE_WATERMARK_APPLIED", exception_id, "WATERMARK=ON", req.rationale)
            watermark_applied = True
        elif "EXCLUDE" in choice:
            base_id = exception_id.split("@")[0]
            stale_doc_id = base_id.replace("EX-STALE-", "", 1)
            conn.execute(
                "UPDATE documents SET primary_evidence_allowed=0 WHERE deal_id=? AND doc_id=?",
                (row["deal_id"], stale_doc_id),
            )
            append_audit(conn, row["deal_id"], row["version"], user.actor_id, "STALE_DOC_EXCLUDED", stale_doc_id, "primary_evidence_allowed=0", req.rationale)

    ev_hash = append_audit(conn, row["deal_id"], row["version"], user.actor_id, "RESOLVE_EXCEPTION", exception_id, req.selected_value, req.rationale)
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
    user: AuthUser = Depends(require_roles("MAKER", "CHECKER")),
) -> Dict[str, Any]:
    assert_deal_access(user, deal_id)
    conn = get_conn()
    cid = f"CMT-{uuid.uuid4().hex[:8].upper()}"
    now_ts = utc_now_iso()
    conn.execute(
        "INSERT INTO reviewer_comments VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (cid, deal_id, req.target_type, req.target_id, user.actor_id, user.role, req.body, now_ts),
    )
    st = ensure_deal(conn, deal_id)
    ev_hash = append_audit(conn, deal_id, st["current_version"], user.actor_id, "ADD_COMMENT", f"{req.target_type}:{req.target_id}", req.body[:80], "Threaded reviewer comment")
    conn.close()
    return {"comment_id": cid, "created_at": now_ts, "audit_hash": ev_hash}


@app.post("/api/v1/deals/{deal_id}/ic-sections/{section_id}/review")
def review_ic_section(
    deal_id: str,
    section_id: str,
    req: IcSectionReviewReq,
    user: AuthUser = Depends(require_roles("MAKER", "CHECKER")),
) -> Dict[str, Any]:
    assert_deal_access(user, deal_id)
    status = req.reviewer_status.strip().upper()
    if status not in ("APPROVED", "NEEDS_REVISION", "PENDING"):
        raise HTTPException(status_code=400, detail="reviewer_status must be APPROVED, NEEDS_REVISION, or PENDING")

    conn = get_conn()
    row = conn.execute(
        "SELECT * FROM ic_note_sections WHERE deal_id=? AND section_id=?",
        (deal_id, section_id),
    ).fetchone()
    if not row:
        conn.close()
        raise HTTPException(status_code=404, detail="IC Note section not found")
    _require_writable_version(conn, deal_id, row["version"])
    if int(row["section_number"]) == 10:
        conn.close()
        raise HTTPException(status_code=400, detail="Section 10 (Human Decision Fields) must remain BLANK_FOR_HUMAN and is locked at final IC sign-off.")

    conn.execute(
        "UPDATE ic_note_sections SET reviewer_status=? WHERE deal_id=? AND section_id=?",
        (status, deal_id, section_id),
    )
    ev_hash = append_audit(
        conn, deal_id, row["version"], user.actor_id, "REVIEW_IC_SECTION", section_id,
        f"{status} ({user.role})", req.note or f"Section {row['section_number']} marked {status}",
    )
    conn.close()
    return {"section_id": section_id, "reviewer_status": status, "audit_hash": ev_hash}


@app.get("/api/v1/deals/{deal_id}/impact/{field_name}")
def preview_field_impact(
    deal_id: str,
    field_name: str,
    period: Optional[str] = None,
    user: AuthUser = Depends(require_roles("MAKER", "CHECKER")),
) -> Dict[str, Any]:
    assert_deal_access(user, deal_id)
    from backend.evidence_graph import compute_blast_radius

    conn = get_conn()
    try:
        return compute_blast_radius(conn, deal_id, field_name, period=period)
    finally:
        conn.close()


class FieldOverrideAliasReq(BaseModel):
    field_name: str
    period: str = "AS_OF_OFFER"
    override_value: Optional[str] = None
    new_value: Optional[str] = None
    unit: Optional[str] = None
    reason: Optional[str] = None
    rationale: Optional[str] = None


@app.post("/api/v1/deals/{deal_id}/override")
def add_field_override_alias(
    deal_id: str,
    req: FieldOverrideAliasReq,
    user: AuthUser = Depends(require_roles("MAKER", "CHECKER")),
) -> Dict[str, Any]:
    val = (req.override_value if req.override_value is not None else req.new_value) or ""
    rsn = (req.reason if req.reason is not None else req.rationale) or ""
    return add_field_override(
        deal_id=deal_id,
        req=FieldOverrideReq(
            field_name=req.field_name,
            period=req.period,
            override_value=str(val),
            unit=req.unit or "",
            reason=str(rsn),
        ),
        user=user,
    )


@app.post("/api/v1/deals/{deal_id}/overrides")
def add_field_override(
    deal_id: str,
    req: FieldOverrideReq,
    user: AuthUser = Depends(require_roles("MAKER", "CHECKER")),
) -> Dict[str, Any]:
    assert_deal_access(user, deal_id)
    if not req.reason.strip():
        raise HTTPException(status_code=400, detail="Mandatory reason required for field override.")
    from backend.evidence_graph import compute_blast_radius

    conn = get_conn()
    st = conn.execute("SELECT * FROM deal_state WHERE deal_id=?", (deal_id,)).fetchone()
    if not st:
        conn.close()
        raise HTTPException(status_code=404, detail="Deal not found")

    target_ver = next_minor_version(st["current_version"])
    fname = req.field_name.strip().upper()
    period = req.period.strip().upper()
    orig = conn.execute(
        "SELECT raw_value, unit FROM extracted_fields WHERE deal_id=? AND field_name=? AND period=? ORDER BY created_at DESC LIMIT 1",
        (deal_id, fname, period),
    ).fetchone()
    orig_val = orig["raw_value"] if orig else None
    unit = req.unit or (orig["unit"] if orig else "INR")
    oid = f"OVR-{uuid.uuid4().hex[:8].upper()}"
    now_ts = utc_now_iso()

    conn.execute(
        """
        INSERT INTO field_overrides
            (override_id, deal_id, version, field_name, period, original_value, override_value, unit, reviewer_id, reason, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (oid, deal_id, target_ver, fname, period, orig_val, req.override_value.strip(), unit, user.actor_id, req.reason.strip(), now_ts),
    )
    ev_hash = append_audit(
        conn, deal_id, target_ver, user.actor_id, "FIELD_OVERRIDE", f"{fname}:{period}",
        f"{orig_val or 'MISSING'} -> {req.override_value.strip()} {unit}", req.reason.strip(),
    )
    impact = compute_blast_radius(conn, deal_id, fname, period=period)
    if impact["revalidation_required"]:
        conn.execute(
            "UPDATE deal_state SET approval_status='REVALIDATION_REQUIRED', lifecycle_stage='EXTRACTION_VERIFIED', updated_at=? WHERE deal_id=?",
            (now_ts, deal_id),
        )
        append_audit(
            conn,
            deal_id,
            target_ver,
            user.actor_id,
            "APPROVAL_INVALIDATED_BY_OVERRIDE",
            f"{fname}:{period}",
            "REVALIDATION_REQUIRED",
            f"Affected metrics={impact['affected_metrics']}, policies={impact['affected_policies']}, sections={impact['affected_ic_sections']}",
        )
    conn.close()
    return {
        "override_id": oid,
        "deal_id": deal_id,
        "applies_to_version": target_ver,
        "field_name": fname,
        "period": period,
        "original_value": orig_val,
        "override_value": req.override_value.strip(),
        "original_source_preserved": True,
        "impact_summary": impact,
        "audit_hash": ev_hash,
    }


def compute_version_diff(conn, deal_id: str, from_ver: str, to_ver: str) -> Dict[str, Any]:
    def version_rows(table: str, version: str) -> List[Dict[str, Any]]:
        if conn.execute("SELECT 1 FROM version_snapshots WHERE deal_id=? AND version=?", (deal_id, version)).fetchone():
            from backend.version_snapshots import read_version_snapshot
            rows = read_version_snapshot(conn, deal_id, version)["records"][table]
            return [r for r in rows if r["version"] == version]
        return [dict(r) for r in conn.execute(f"SELECT * FROM {table} WHERE deal_id=? AND version=?", (deal_id, version))]

    m_old = {r["metric_code"]: r for r in version_rows("calculated_metrics", from_ver)}
    m_new = {r["metric_code"]: r for r in version_rows("calculated_metrics", to_ver)}
    metrics_changed = []
    for code in sorted(set(m_old) | set(m_new)):
        a, b = m_old.get(code), m_new.get(code)
        if not a or not b or a["display_value"] != b["display_value"] or a["exception_status"] != b["exception_status"]:
            metrics_changed.append({
                "metric_code": code,
                "metric_name": (b or a)["metric_name"],
                "before": a["display_value"] if a else None,
                "after": b["display_value"] if b else None,
                "status_before": a["exception_status"] if a else None,
                "status_after": b["exception_status"] if b else None,
            })

    c_old = {r["rule_id"]: r for r in version_rows("compliance_tests", from_ver)}
    c_new = {r["rule_id"]: r for r in version_rows("compliance_tests", to_ver)}
    compliance_changed = []
    for rid in sorted(set(c_old) | set(c_new)):
        a, b = c_old.get(rid), c_new.get(rid)
        if not a or not b or a["status"] != b["status"] or a["actual_value"] != b["actual_value"]:
            compliance_changed.append({
                "rule_id": rid,
                "rule_name": (b or a)["rule_name"],
                "status_before": a["status"] if a else None,
                "status_after": b["status"] if b else None,
                "actual_before": a["actual_value"] if a else None,
                "actual_after": b["actual_value"] if b else None,
            })

    e_old = {r["exception_id"].split("@")[0]: r for r in version_rows("exceptions", from_ver)}
    e_new = {r["exception_id"].split("@")[0]: r for r in version_rows("exceptions", to_ver)}
    exceptions_changed = []
    for bid in sorted(set(e_old) | set(e_new)):
        a, b = e_old.get(bid), e_new.get(bid)
        if not a:
            exceptions_changed.append({"base_id": bid, "change": "ADDED", "before": None, "after": b["adjudication_status"]})
        elif not b:
            exceptions_changed.append({"base_id": bid, "change": "CLEARED", "before": a["adjudication_status"], "after": "CLEARED"})
        elif a["adjudication_status"] != b["adjudication_status"] or a["selected_value"] != b["selected_value"]:
            exceptions_changed.append({"base_id": bid, "change": "UPDATED", "before": a["adjudication_status"], "after": b["adjudication_status"]})

    to_vt = version_tuple(to_ver)
    overrides = [
        dict(r)
        for r in conn.execute("SELECT * FROM field_overrides WHERE deal_id=? ORDER BY created_at ASC", (deal_id,))
        if version_tuple(r["version"]) <= to_vt
    ]
    if conn.execute("SELECT 1 FROM version_snapshots WHERE deal_id=? AND version=?", (deal_id, to_ver)).fetchone():
        from backend.version_snapshots import read_version_snapshot
        overrides = read_version_snapshot(conn, deal_id, to_ver)["records"]["field_overrides"]
    return {
        "from_version": from_ver,
        "to_version": to_ver,
        "metrics_changed": metrics_changed,
        "compliance_changed": compliance_changed,
        "exceptions_changed": exceptions_changed,
        "overrides_applied": overrides,
    }


@app.post("/api/v1/deals/{deal_id}/regenerate")
def regenerate_version(
    deal_id: str,
    req: RegenerateReq,
    user: AuthUser = Depends(require_roles("MAKER")),
) -> Dict[str, Any]:
    assert_deal_access(user, deal_id)
    conn = get_conn()
    st = conn.execute("SELECT * FROM deal_state WHERE deal_id=?", (deal_id,)).fetchone()
    if not st:
        conn.close()
        raise HTTPException(status_code=404, detail="Deal not found")
    old_ver = st["current_version"]
    new_ver = next_minor_version(old_ver)
    conn.close()

    p2 = run_phase2(deal_id=deal_id, version=new_ver, actor_id=user.actor_id, verbose=False)
    p3 = run_phase3(
        deal_id=deal_id,
        version=new_ver,
        actor_id=user.actor_id,
        use_llm=req.use_llm,
        skip_ocr=True,
        reuse_narratives=True,
        verbose=False,
    )

    conn = get_conn()
    diff = compute_version_diff(conn, deal_id, old_ver, new_ver)
    parity_str = f"{p2['parity_passed']}/{p2['parity_total']}"
    artifacts_map = {
        "excel": Path(p2["xlsx_path"]).name,
        "ic_note": Path(p3["docx_path"]).name,
        "ic_note_pdf": Path(p3["pdf_path"]).name if p3.get("pdf_path") else "",
        "exceptions_xlsx": Path(p2["exception_report"]["xlsx_path"]).name,
        "exceptions_csv": Path(p2["exception_report"]["csv_path"]).name,
    }
    record_version_snapshot(
        conn=conn,
        deal_id=deal_id,
        version=new_ver,
        parent_version=old_ver,
        created_by=user.actor_id,
        reason=req.reason,
        parity_summary=parity_str,
        overall_policy=p2["overall_policy"],
        diff_obj=diff,
        artifacts_obj=artifacts_map,
    )
    conn.execute(
        "UPDATE deal_state SET current_version=?, overall_policy_status=?, approval_status='REVALIDATION_REQUIRED', maker_id=NULL, checker_id=NULL, updated_at=? WHERE deal_id=?",
        (new_ver, p2["overall_policy"], utc_now_iso(), deal_id),
    )
    ev_hash = append_audit(
        conn, deal_id, new_ver, user.actor_id, "REGENERATE_ADDITIVE", deal_id,
        f"{old_ver} -> {new_ver} | Parity {parity_str} | Policy={p2['overall_policy']} | "
        f"MetricsChanged={len(diff['metrics_changed'])}, ExcChanged={len(diff['exceptions_changed'])}",
        req.reason,
    )
    conn.close()
    return {
        "deal_id": deal_id,
        "previous_version": old_ver,
        "new_version": new_ver,
        "parity": parity_str,
        "overall_policy": p2["overall_policy"],
        "diff": diff,
        "artifacts": artifacts_map,
        "audit_hash": ev_hash,
    }


@app.get("/api/v1/deals/{deal_id}/versions")
def list_deal_versions(deal_id: str, user: AuthUser = Depends(require_roles("MAKER", "CHECKER"))) -> Dict[str, Any]:
    assert_deal_access(user, deal_id)
    conn = get_conn()
    rows = [dict(r) for r in conn.execute("SELECT v.*, s.manifest_sha256 AS snapshot_sha256, s.created_at AS snapshot_created_at, d.status AS decision_status, d.checker_id AS decision_checker, d.decided_at FROM deal_versions v LEFT JOIN version_snapshots s ON s.deal_id=v.deal_id AND s.version=v.version LEFT JOIN version_decisions d ON d.deal_id=v.deal_id AND d.version=v.version WHERE v.deal_id=? ORDER BY v.created_at DESC", (deal_id,))]
    conn.close()
    for r in rows:
        r["diff"] = json.loads(r["diff_json"]) if r.get("diff_json") else {}
        r["artifacts"] = json.loads(r["artifacts_json"]) if r.get("artifacts_json") else {}
    return {"deal_id": deal_id, "versions": rows}


@app.get("/api/v1/deals/{deal_id}/versions/{version}/snapshot")
def get_version_snapshot(deal_id: str, version: str, user: AuthUser = Depends(require_roles("MAKER", "CHECKER"))) -> Dict[str, Any]:
    from backend.version_snapshots import read_version_snapshot
    assert_deal_access(user, deal_id)
    conn = get_conn()
    try:
        return read_version_snapshot(conn, deal_id, version)
    except KeyError:
        raise HTTPException(status_code=404, detail="No immutable snapshot exists for this version.")
    finally:
        conn.close()


@app.get("/api/v1/deals/{deal_id}/versions/{version}/source/{doc_id}")
def get_snapshot_source(deal_id: str, version: str, doc_id: str, user: AuthUser = Depends(require_roles("MAKER", "CHECKER"))) -> Any:
    from backend.version_snapshots import read_snapshot_file
    assert_deal_access(user, deal_id)
    conn = get_conn()
    try:
        filename, content = read_snapshot_file(conn, deal_id, version, f"document:{doc_id}")
    except KeyError:
        raise HTTPException(status_code=404, detail="Source not found in snapshot.")
    finally:
        conn.close()
    return StreamingResponse(iter([content]), media_type="application/octet-stream", headers={"Content-Disposition": f'attachment; filename="{Path(filename).name}"', "Cache-Control": "no-store"})


@app.get("/api/v1/deals/{deal_id}/diff")
def get_deal_diff(
    deal_id: str,
    from_ver: str = "v1.0",
    to_ver: Optional[str] = None,
    user: AuthUser = Depends(require_roles("MAKER", "CHECKER")),
) -> Dict[str, Any]:
    assert_deal_access(user, deal_id)
    conn = get_conn()
    st = conn.execute("SELECT current_version FROM deal_state WHERE deal_id=?", (deal_id,)).fetchone()
    if not st:
        conn.close()
        raise HTTPException(status_code=404, detail="Deal not found")
    target = to_ver or st["current_version"]
    diff = compute_version_diff(conn, deal_id, from_ver, target)
    conn.close()
    return diff


@app.post("/api/v1/deals/{deal_id}/approve")
def checker_approve(
    deal_id: str,
    req: ApproveReq,
    user: AuthUser = Depends(require_roles("MAKER", "CHECKER")),
) -> Dict[str, Any]:
    assert_deal_access(user, deal_id)
    valid_actions = {"SUBMIT_DRAFT", "APPROVE_WORKING", "MARK_DEVIATION_REVIEW", "RETURN_FOR_CORRECTION"}
    action = (req.action or "APPROVE_WORKING").strip().upper()
    if action not in valid_actions:
        raise HTTPException(status_code=400, detail=f"Invalid approval action '{action}'.")

    if action == "SUBMIT_DRAFT":
        if user.role != "MAKER":
            raise HTTPException(status_code=403, detail="Only MAKER role can submit drafts.")
        conn = get_conn()
        conn.execute("BEGIN IMMEDIATE")
        st = conn.execute("SELECT * FROM deal_state WHERE deal_id=?", (deal_id,)).fetchone()
        if not st:
            conn.close()
            raise HTTPException(status_code=404, detail="Deal not found")
        ver = st["current_version"] or "v1.0"
        rationale = (req.rationale or req.approval_note or "").strip()
        unresolved = conn.execute(
            "SELECT COUNT(*) FROM exceptions WHERE deal_id=? AND version=? AND severity IN ('CRITICAL','HIGH') AND adjudication_status IN ('OPEN','NEEDS_REVIEW')",
            (deal_id, ver),
        ).fetchone()[0]
        if unresolved:
            conn.close()
            raise HTTPException(status_code=409, detail="Resolve critical and high-severity exceptions before submitting.")
        from backend.version_snapshots import create_version_snapshot, verify_artifact_evaluations
        artifact_paths = {key: _resolve_exact_artifact_path(deal_id, key, ver) for key in ("excel", "ic_note", "exceptions", "exceptions_csv")}
        missing_artifacts = [key for key, path in artifact_paths.items() if path is None]
        if missing_artifacts:
            conn.close()
            raise HTTPException(status_code=409, detail=f"Generate required artifacts before submission: {', '.join(missing_artifacts)}")
        for optional in ("ic_note_pdf",):
            path = _resolve_exact_artifact_path(deal_id, optional, ver)
            if path:
                artifact_paths[optional] = path
        try:
            verify_artifact_evaluations(conn, deal_id, ver, artifact_paths)
            snapshot_hash = create_version_snapshot(conn, deal_id, ver, artifact_paths)
        except (ValueError, OSError, sqlite3.IntegrityError) as exc:
            conn.rollback()
            conn.close()
            raise HTTPException(status_code=409, detail=f"Cannot freeze version: {exc}") from exc
        conn.execute(
            "UPDATE deal_state SET approval_status='MAKER_SUBMITTED', maker_id=?, checker_id=NULL, updated_at=? WHERE deal_id=?",
            (user.actor_id, utc_now_iso(), deal_id),
        )
        ev_hash = append_audit(conn, deal_id, ver, user.actor_id, "MAKER_SUBMIT", deal_id, f"MAKER_SUBMITTED snapshot={snapshot_hash}", rationale or "Submitted working draft for Checker review")
        conn.close()
        return {"deal_id": deal_id, "version": ver, "approval_status": "MAKER_SUBMITTED", "maker_id": user.actor_id, "audit_hash": ev_hash}

    if user.role != "CHECKER":
        raise HTTPException(status_code=403, detail="Only CHECKER role can review or approve submitted drafts.")

    conn = get_conn()
    st = conn.execute("SELECT * FROM deal_state WHERE deal_id=?", (deal_id,)).fetchone()
    if not st:
        conn.close()
        raise HTTPException(status_code=404, detail="Deal not found")

    ver = st["current_version"] or "v1.0"
    rationale = (req.rationale or req.approval_note or "").strip()

    if st["approval_status"] != "MAKER_SUBMITTED" or not st["maker_id"]:
        conn.close()
        raise HTTPException(status_code=409, detail="A Maker must submit this working before Checker review.")

    if st["maker_id"] and user.actor_id == st["maker_id"]:
        conn.close()
        raise HTTPException(
            status_code=409,
            detail=f"4-Eyes Governance Violation: checker_id ('{user.actor_id}') cannot equal maker_id ('{st['maker_id']}').",
        )

    if action == "APPROVE_WORKING":
        from backend.version_snapshots import read_version_snapshot
        try:
            frozen = read_version_snapshot(conn, deal_id, ver)
        except KeyError:
            conn.close()
            raise HTTPException(status_code=409, detail="An immutable submission snapshot is required before approval.")
        pol_rows = [r for r in frozen["records"]["compliance_tests"] if r["version"] == ver]
        overall_policy = str(frozen["deal_state"].get("overall_policy_status") or "").upper()
        open_crit = sum(1 for r in frozen["records"]["exceptions"] if r["version"] == ver and r["severity"] in ("CRITICAL", "HIGH") and r["adjudication_status"] in ("OPEN", "NEEDS_REVIEW"))
    else:
        pol_rows = conn.execute("SELECT rule_id, status FROM compliance_tests WHERE deal_id=? AND version=?", (deal_id, ver)).fetchall()
        overall_policy = str(dict(st).get("overall_policy_status") or "").upper()
        open_crit = conn.execute("SELECT COUNT(*) FROM exceptions WHERE deal_id=? AND version=? AND severity IN ('CRITICAL','HIGH') AND adjudication_status IN ('OPEN','NEEDS_REVIEW')", (deal_id, ver)).fetchone()[0]

    if action == "APPROVE_WORKING" and not pol_rows:
        conn.close()
        raise HTTPException(status_code=409, detail="A compliance evaluation for this version is required before approval.")
    allowed_statuses = {"PASS", "PASS_WITH_BASIS_NOTE", "PASS_WITH_NOTE", "NOT_APPLICABLE", "N/A"}
    blocking_rules = [r["rule_id"] for r in pol_rows if str(r["status"] or "").strip().upper() not in allowed_statuses]
    if overall_policy != "PASS" and not blocking_rules:
        blocking_rules.append("OVERALL_POLICY_BLOCKED")
    is_blocked = bool(blocking_rules) or open_crit > 0

    if action == "APPROVE_WORKING":
        if is_blocked:
            conn.close()
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "COMPLIANCE_BLOCKED_APPROVAL_DENIED",
                    "message": "Cannot grant CHECKER_APPROVED_WORKING while compliance gates are BLOCKED or critical exceptions remain open. Use MARK_DEVIATION_REVIEW with documented rationale or RETURN_FOR_CORRECTION.",
                    "blocking_rules": blocking_rules,
                    "open_critical_exceptions": int(open_crit),
                },
            )
        new_status = "CHECKER_APPROVED_WORKING"
    elif action == "MARK_DEVIATION_REVIEW":
        if len(rationale) < 20:
            conn.close()
            raise HTTPException(status_code=400, detail="MARK_DEVIATION_REVIEW requires a written rationale of at least 20 characters.")
        new_status = "DEVIATION_REVIEW_REQUIRED"
    else:
        if len(rationale) < 10:
            conn.close()
            raise HTTPException(status_code=400, detail="RETURN_FOR_CORRECTION requires a written reason of at least 10 characters.")
        new_status = "RETURNED_FOR_CORRECTION"

    snapshot_row = conn.execute("SELECT manifest_sha256 FROM version_snapshots WHERE deal_id=? AND version=?", (deal_id, ver)).fetchone()
    if snapshot_row:
        conn.execute("INSERT INTO version_decisions (deal_id, version, status, checker_id, rationale, decided_at, snapshot_sha256) VALUES (?, ?, ?, ?, ?, ?, ?)", (deal_id, ver, new_status, user.actor_id, rationale, utc_now_iso(), snapshot_row["manifest_sha256"]))
    conn.execute(
        "UPDATE deal_state SET approval_status=?, checker_id=?, updated_at=? WHERE deal_id=?",
        (new_status, user.actor_id, utc_now_iso(), deal_id),
    )
    ev_hash = append_audit(conn, deal_id, ver, user.actor_id, f"CHECKER_{action}", deal_id, new_status, rationale)
    conn.close()
    return {"deal_id": deal_id, "version": ver, "approval_status": new_status, "checker_id": user.actor_id, "audit_hash": ev_hash}


ARTIFACT_SPECS: Dict[str, Dict[str, Any]] = {
    "excel": {
        "patterns": ["{prefix}_IPO_Working_{version}.xlsx", "{deal_id}_IPO_Working_{version}.xlsx"],
        "media_type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "restricted_for_auditor": False,
    },
    "ic_note": {
        "patterns": ["{prefix}_IC_Note_{version}.docx", "{deal_id}_IC_Note_{version}.docx"],
        "media_type": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "restricted_for_auditor": False,
    },
    "ic_note_docx": {
        "patterns": ["{prefix}_IC_Note_{version}.docx", "{deal_id}_IC_Note_{version}.docx"],
        "media_type": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "restricted_for_auditor": False,
    },
    "ic_note_pdf": {
        "patterns": ["{prefix}_IC_Note_{version}.pdf", "{deal_id}_IC_Note_{version}.pdf"],
        "media_type": "application/pdf",
        "restricted_for_auditor": False,
    },
    "exceptions": {
        "patterns": ["{slug}_Exception_Report_{version}.xlsx", "{prefix}_Exception_Report_{version}.xlsx"],
        "media_type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "restricted_for_auditor": False,
    },
    "exception_report": {
        "patterns": ["{slug}_Exception_Report_{version}.xlsx", "{prefix}_Exception_Report_{version}.xlsx"],
        "media_type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "restricted_for_auditor": False,
    },
    "exceptions_csv": {
        "patterns": ["{slug}_Exception_Report_{version}.csv", "{prefix}_Exception_Report_{version}.csv"],
        "media_type": "text/csv; charset=utf-8",
        "restricted_for_auditor": False,
    },
    "treasury_internal": {
        "patterns": ["{prefix}_Treasury_Internal_{version}.xlsx"],
        "media_type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "restricted_for_auditor": True,
    },
}


def _resolve_exact_artifact_path(deal_id: str, artifact_type: str, version: str) -> Optional[Path]:
    spec = ARTIFACT_SPECS.get(artifact_type)
    if not spec:
        return None
    prefix = "Tonbo" if deal_id.upper().startswith("TONBO") else deal_id
    slug = deal_id.replace("-", "_")
    search_roots = [
        ARTIFACTS_DIR / deal_id / version,
        ARTIFACTS_DIR / deal_id,
        ARTIFACTS_DIR,
        ROOT / "submission_pack" / "deliverables",
    ]
    for base in search_roots:
        if not base.exists():
            continue
        for pat in spec["patterns"]:
            cand = base / pat.format(prefix=prefix, deal_id=deal_id, slug=slug, version=version)
            if cand.is_file() and cand.stat().st_size > 0 and cand.resolve().is_relative_to(base.resolve()):
                return cand
    return None


@app.get("/api/v1/deals/{deal_id}/download/{artifact_type}")
def download_artifact(
    deal_id: str,
    artifact_type: str,
    version: Optional[str] = None,
    authorization: Optional[str] = Header(None),
    media_token: Optional[str] = Query(None),
    token: Optional[str] = Query(None),
) -> Any:
    user = get_current_user_for_media(
        authorization=authorization,
        media_token=media_token,
        token=token,
        expected_deal_id=deal_id,
        expected_type="download",
        expected_resource_id=artifact_type,
    )
    assert_deal_access(user, deal_id)

    all_types = set(ARTIFACT_SPECS.keys()) | {"audit_json", "audit_csv"}
    if artifact_type not in all_types:
        raise HTTPException(status_code=400, detail=f"Unsupported artifact_type: {artifact_type}")

    if user.role == "AUDITOR_READONLY":
        raise HTTPException(status_code=403, detail="Generated exports are unavailable to auditors until their contents are classified for auditor access.")

    if artifact_type in ARTIFACT_SPECS and user.role == "AUDITOR_READONLY" and ARTIFACT_SPECS[artifact_type]["restricted_for_auditor"]:
        raise HTTPException(status_code=403, detail="AUDITOR_READONLY cannot download restricted internal artifacts.")

    conn = get_conn()
    try:
        row = conn.execute("SELECT current_version FROM deal_state WHERE deal_id=?", (deal_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail=f"Deal {deal_id} not found.")
        target_version = (version or row["current_version"] or "v1.0").strip()

        if artifact_type in ARTIFACT_SPECS and conn.execute("SELECT 1 FROM version_snapshots WHERE deal_id=? AND version=?", (deal_id, target_version)).fetchone():
            from backend.version_snapshots import read_snapshot_file
            key = {"ic_note_docx": "ic_note", "exception_report": "exceptions"}.get(artifact_type, artifact_type)
            try:
                filename, content = read_snapshot_file(conn, deal_id, target_version, f"artifact:{key}")
            except KeyError:
                raise HTTPException(status_code=404, detail="Artifact was not present in the version snapshot.")
            return StreamingResponse(iter([content]), media_type=ARTIFACT_SPECS[artifact_type]["media_type"], headers={"Content-Disposition": f'attachment; filename="{Path(filename).name}"', "X-AU-Artifact-Version": target_version, "Cache-Control": "no-store"})

        if artifact_type in ("audit_json", "audit_csv"):
            rows = [dict(r) for r in conn.execute("SELECT * FROM audit_events WHERE deal_id=? AND version=? ORDER BY seq_no ASC", (deal_id, target_version))]
            if not rows and version is not None:
                raise HTTPException(status_code=404, detail=f"No audit trail found for '{deal_id}' at version '{target_version}'.")
            if not rows:
                rows = [dict(r) for r in conn.execute("SELECT * FROM audit_events WHERE deal_id=? ORDER BY seq_no ASC", (deal_id,))]
            chain = verify_audit_chain(conn)
            if artifact_type == "audit_json":
                return JSONResponse(content=redact_for_role({"deal_id": deal_id, "version": target_version, "chain_verification": chain, "events": rows}, user.role))
            buf = io.StringIO()
            fieldnames = ["seq_no", "timestamp_utc", "actor_id", "action", "target_ref", "after_value", "reason", "version", "prev_hash", "event_hash"]
            writer = csv.DictWriter(buf, fieldnames=fieldnames)
            writer.writeheader()
            for r in rows:
                writer.writerow({k: r.get(k, "") for k in fieldnames})
            return StreamingResponse(
                iter([buf.getvalue()]),
                media_type="text/csv; charset=utf-8",
                headers={
                    "Content-Disposition": f"attachment; filename=AU_Nirnay_Audit_{deal_id}_{target_version}.csv",
                    "X-AU-Artifact-Version": target_version,
                    "Cache-Control": "no-store",
                },
            )
    finally:
        conn.close()

    file_path = _resolve_exact_artifact_path(deal_id, artifact_type, target_version)
    if not file_path:
        raise HTTPException(
            status_code=404,
            detail=f"Artifact '{artifact_type}' for deal '{deal_id}' at exact version '{target_version}' not found.",
        )

    return FileResponse(
        path=str(file_path),
        media_type=ARTIFACT_SPECS[artifact_type]["media_type"],
        filename=file_path.name,
        headers={"X-AU-Artifact-Version": target_version, "Cache-Control": "no-store"},
    )


class DeskCommitReq(BaseModel):
    deal_id: str
    issuer_name: Optional[str] = None
    profile: str = "MAINBOARD"
    committed_bid_cr: float
    expected_allotment_cr: float = 0.0
    status: str = "ACTIVE"


class PolicyVerifyReq(BaseModel):
    policy_version: str = "AU_INVESTMENT_POLICY_2026_REV1"
    policy_source_ref: str = "Board Approved AU Investment Policy"


class LifecycleUpdateRequest(BaseModel):
    stage: str
    note: str = ""


@app.get("/api/v1/desk/portfolio")
def get_desk_portfolio(user: AuthUser = Depends(get_current_user)) -> Dict[str, Any]:
    snapshot = get_bank_desk_snapshot()
    if user.role == "AUDITOR_READONLY":
        return {"capital_base": {key: "[REDACTED]" for key in snapshot.get("capital_base", {})}}
    return snapshot


@app.post("/api/v1/desk/exposures/commit")
def commit_desk_exposure(
    req: DeskCommitReq,
    user: AuthUser = Depends(require_roles("MAKER", "CHECKER")),
) -> Dict[str, Any]:
    assert_deal_access(user, req.deal_id)
    conn = get_conn()
    st = conn.execute("SELECT issuer_name, current_version, profile FROM deal_state WHERE deal_id=?", (req.deal_id,)).fetchone()
    issuer = req.issuer_name or (st["issuer_name"] if st else req.deal_id)
    prof = req.profile or (st["profile"] if st else "MAINBOARD")
    ver = st["current_version"] if st else "v1.0"
    from decimal import Decimal
    snap = upsert_deal_desk_exposure(
        deal_id=req.deal_id,
        issuer_name=issuer,
        profile=prof,
        committed_bid_cr=Decimal(str(req.committed_bid_cr)),
        expected_allotment_cr=Decimal(str(req.expected_allotment_cr)),
        actor_id=user.actor_id,
        status=req.status,
    )
    append_audit(
        conn,
        req.deal_id,
        ver,
        user.actor_id,
        "DESK_EXPOSURE_COMMITTED",
        req.deal_id,
        f"INR {req.committed_bid_cr:.2f} Cr ({req.status})",
        f"Updated shared AU Treasury Desk pipeline ({prof})",
    )
    conn.close()
    return snap


@app.post("/api/v1/desk/policy/verify")
def verify_desk_policy(
    req: PolicyVerifyReq,
    user: AuthUser = Depends(require_roles("CHECKER")),
) -> Dict[str, Any]:
    snap = verify_bank_policy_by_checker(
        checker_id=user.actor_id,
        policy_version=req.policy_version,
        policy_source_ref=req.policy_source_ref,
    )
    conn = get_conn()
    append_audit(
        conn,
        "DESK-POLICY",
        "v1.0",
        user.actor_id,
        "POLICY_CONFIG_VERIFIED",
        req.policy_version,
        "HUMAN_VERIFIED",
        req.policy_source_ref,
    )
    conn.close()
    return snap


@app.get("/api/v1/deals/{deal_id}/evidence-graph/{node_id}")
def get_evidence_graph(
    deal_id: str,
    node_id: str,
    version: Optional[str] = None,
    user: AuthUser = Depends(require_roles("MAKER", "CHECKER")),
) -> Dict[str, Any]:
    assert_deal_access(user, deal_id)
    res = trace_evidence_node(deal_id, node_id, version=version)
    if not res["upstream_lineage"] and not res["downstream_impact"]:
        rebuild_deal_evidence_graph(deal_id, res["version"])
        res = trace_evidence_node(deal_id, node_id, version=res["version"])
    return redact_for_role(res, user.role)


@app.post("/api/v1/deals/{deal_id}/lifecycle")
def set_deal_lifecycle(
    deal_id: str,
    req: LifecycleUpdateRequest,
    user: AuthUser = Depends(require_roles("MAKER", "CHECKER")),
) -> Dict[str, Any]:
    assert_deal_access(user, deal_id)
    from backend.lifecycle_fsm import STAGES as FSM_STAGES, validate_stage_transition

    conn = get_conn()
    st_row = conn.execute("SELECT * FROM deal_state WHERE deal_id=?", (deal_id,)).fetchone()
    if not st_row:
        conn.close()
        raise HTTPException(status_code=404, detail="Deal not found")
    st = dict(st_row)
    ver = st.get("current_version") or "v1.0"
    tgt_upper = (req.stage or "").strip().upper()
    cur_stage = str(st.get("lifecycle_stage") or "DRAFT_INGESTED").strip().upper()

    if tgt_upper in {"MAKER_SUBMITTED", "CHECKER_APPROVED_WORKING", "DEVIATION_REVIEW_REQUIRED", "RETURNED_FOR_CORRECTION", "IC_READY_PACKAGE"}:
        conn.close()
        raise HTTPException(status_code=409, detail="Approval status is controlled by the approval workflow.")


    if tgt_upper in FSM_STAGES:
        if cur_stage not in FSM_STAGES:
            cur_stage = "DRAFT_INGESTED"
        rhp_cnt = conn.execute(
            "SELECT COUNT(*) FROM documents WHERE deal_id=? AND UPPER(detected_type)='RHP'",
            (deal_id,),
        ).fetchone()[0]
        open_crit = conn.execute(
            "SELECT COUNT(*) FROM exceptions WHERE deal_id=? AND version=? AND severity IN ('CRITICAL','HIGH') AND adjudication_status IN ('OPEN','NEEDS_REVIEW')",
            (deal_id, ver),
        ).fetchone()[0]
        ok, msg = validate_stage_transition(
            cur_stage,
            tgt_upper,
            user.role,
            rhp_count=int(rhp_cnt),
            open_critical_conflicts=int(open_crit),
            policy_overall_status=str(st.get("overall_policy_status") or "BLOCKED"),
            maker_username=str(st.get("maker_id") or ""),
            actor_username=user.actor_id,
            rationale=req.note or "",
        )
        if not ok:
            conn.close()
            raise HTTPException(status_code=409, detail=msg)
        conn.execute(
            "UPDATE deal_state SET lifecycle_stage=?, updated_at=? WHERE deal_id=?",
            (tgt_upper, utc_now_iso(), deal_id),
        )
        ev_hash = append_audit(
            conn,
            deal_id,
            ver,
            user.actor_id,
            "LIFECYCLE_TRANSITION",
            f"lifecycle:{cur_stage}->{tgt_upper}",
            tgt_upper,
            req.note or f"FSM transition {cur_stage} -> {tgt_upper}",
        )
        conn.close()
        return {"deal_id": deal_id, "lifecycle_stage": tgt_upper, "audit_hash": ev_hash}

    conn.close()
    try:
        new_stage = update_lifecycle_stage(deal_id, req.stage)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    conn = get_conn()
    append_audit(
        conn,
        deal_id,
        ver,
        user.actor_id,
        "UPDATE_LIFECYCLE_STAGE",
        f"lifecycle:{new_stage}",
        new_stage,
        req.note or f"Advanced deal lifecycle to {new_stage}",
    )
    conn.close()
    return {"deal_id": deal_id, "lifecycle_stage": new_stage}


class QualitativePolicyReviewReq(BaseModel):
    rule_id: str
    determination: str  # APPROVED | REJECTED | EXCEPTION_REQUESTED
    evidence_ref: str
    rationale: str
    version: Optional[str] = None


@app.get("/api/v1/deals/{deal_id}/policy/governance")
def get_deal_policy_governance(
    deal_id: str,
    version: Optional[str] = None,
    user: AuthUser = Depends(require_roles("MAKER", "CHECKER")),
) -> Dict[str, Any]:
    assert_deal_access(user, deal_id)
    from backend.policy_governance import get_policy_governance_status

    conn = get_conn()
    try:
        st_row = conn.execute("SELECT current_version, profile FROM deal_state WHERE deal_id=?", (deal_id,)).fetchone()
        if not st_row:
            raise HTTPException(status_code=404, detail="Deal not found")
        ver = (version or st_row["current_version"] or "v1.0").strip()
        prof = str(st_row["profile"] or "MAINBOARD").upper()
        return get_policy_governance_status(conn, deal_id, ver, prof)
    finally:
        conn.close()


@app.post("/api/v1/deals/{deal_id}/policy/qualitative-review")
def submit_qualitative_policy_review(
    deal_id: str,
    req: QualitativePolicyReviewReq,
    user: AuthUser = Depends(require_roles("MAKER", "CHECKER")),
) -> Dict[str, Any]:
    assert_deal_access(user, deal_id)
    from backend.au_treasury_engine import load_dynamic_deal_inputs
    from backend.policy_governance import record_qualitative_review

    conn = get_conn()
    try:
        st_row = conn.execute("SELECT * FROM deal_state WHERE deal_id=?", (deal_id,)).fetchone()
        if not st_row:
            raise HTTPException(status_code=404, detail="Deal not found")
        st = dict(st_row)
        ver = (req.version or st.get("current_version") or "v1.0").strip()
        prof = str(st.get("profile") or "MAINBOARD").upper()
        dyn = load_dynamic_deal_inputs(conn, deal_id, st)
        try:
            review = record_qualitative_review(
                conn,
                deal_id=deal_id,
                version=ver,
                profile=prof,
                rule_id=req.rule_id,
                determination=req.determination,
                evidence_ref=req.evidence_ref,
                rationale=req.rationale,
                reviewer_id=user.actor_id,
                reviewer_role=user.role,
                has_material_litigation=bool(dyn.get("has_material_litigation")),
                has_payment_default=bool(dyn.get("minor_statutory_delay")),
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc))

        ev_hash = append_audit(
            conn,
            deal_id,
            ver,
            user.actor_id,
            "QUALITATIVE_POLICY_REVIEW",
            f"policy:{review['rule_id']}",
            review["determination"],
            f"{review['evidence_ref']} | {review['rationale']}",
        )
        review["audit_hash"] = ev_hash
        return review
    finally:
        conn.close()

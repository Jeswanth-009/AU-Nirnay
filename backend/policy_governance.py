from __future__ import annotations

import re
import sqlite3
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional, Tuple

import backend.db as db_mod
from backend.db import utc_now_iso, version_tuple

QUALITATIVE_RULES_MAINBOARD: Dict[str, str] = {
    "POL-08": "Operating Track Record (>= 5 Years)",
    "POL-09": "Material Legal Cases (Economic / Civil)",
    "POL-10": "5-Year Payment Default History",
    "POL-11": "Registered Indian Stock Exchange Listing",
    "POL-12": "AU Bank Conflict of Interest & RBI Defaulter Check",
}

QUALITATIVE_RULES_SME: Dict[str, str] = {
    "POL-SME-05": "SME 2Y Track Record & Zero Default",
}

REQUIRED_OCR_CANDIDATES_MAINBOARD: List[Tuple[str, Decimal, str, Optional[str]]] = [
    ("POL-05", Decimal("1"), r"%|per\s*cent", r"<(?!=)|less\s+than|below"),
    ("POL-06", Decimal("50"), r"\bcr(?:ore)?s?\b", r"<=|≤|not\s+more\s+than|at\s+most"),
    ("POL-07", Decimal("5"), r"%|per\s*cent", None),
]

REQUIRED_OCR_CANDIDATES_SME: List[Tuple[str, Decimal, str, Optional[str]]] = [
    ("POL-SME-01", Decimal("2"), r"\byears?\b", r">=|≥|at\s+least|minimum"),
    ("POL-SME-02", Decimal("20"), r"%|per\s*cent", r">=|≥|at\s+least|minimum"),
    ("POL-SME-03", Decimal("5"), r"%|per\s*cent", r"<(?!=)|less\s+than|below"),
    ("POL-SME-06", Decimal("5"), r"%|per\s*cent", None),
]

VALID_DETERMINATIONS = {"APPROVED", "REJECTED", "EXCEPTION_REQUESTED"}


def init_policy_governance_tables(existing_conn: Optional[sqlite3.Connection] = None) -> None:
    conn = existing_conn or db_mod.get_conn()
    owns = existing_conn is None
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS policy_qualitative_reviews (
            review_id TEXT PRIMARY KEY,
            deal_id TEXT NOT NULL,
            version TEXT NOT NULL,
            profile TEXT NOT NULL,
            rule_id TEXT NOT NULL,
            determination TEXT NOT NULL, -- APPROVED | REJECTED | EXCEPTION_REQUESTED
            evidence_ref TEXT NOT NULL,
            rationale TEXT NOT NULL,
            reviewer_id TEXT NOT NULL,
            reviewer_role TEXT NOT NULL,
            reviewed_at_utc TEXT NOT NULL,
            UNIQUE(deal_id, version, rule_id)
        )
        """
    )
    conn.commit()
    if owns:
        conn.close()


def _parse_dec(val: Any) -> Optional[Decimal]:
    if val is None or str(val).strip() == "":
        return None
    try:
        return Decimal(str(val).replace(",", "").strip())
    except InvalidOperation:
        return None


def _check_threshold_text(
    value_text: str,
    expected: Decimal,
    unit_regex: str,
    direction_regex: Optional[str],
) -> Tuple[bool, str]:
    s = str(value_text or "").strip()
    if not s:
        return False, "BLANK_VALUE"
    nums = re.findall(r"(?<![\w.])\d+(?:\.\d+)?", s.replace(",", ""))
    if len(nums) != 1:
        return False, f"AMBIGUOUS_NUMBER_COUNT({len(nums)})"
    if Decimal(nums[0]) != expected:
        return False, f"THRESHOLD_MISMATCH(got={nums[0]}, expected={expected})"
    if not re.search(unit_regex, s, re.IGNORECASE):
        return False, "UNIT_MISMATCH"
    if direction_regex is not None and not re.search(direction_regex, s, re.IGNORECASE):
        return False, "DIRECTION_MISMATCH"
    return True, "MATCH"


def evaluate_ocr_policy_candidates(
    conn: sqlite3.Connection,
    deal_id: str,
    version: str,
    profile: str = "MAINBOARD",
) -> Dict[str, Any]:
    """Evaluates each required Mainboard/SME OCR policy candidate for APPROVED/REJECTED/MISSING/CONTRADICTORY."""
    prof = "SME" if str(profile).upper() == "SME" else "MAINBOARD"
    specs = REQUIRED_OCR_CANDIDATES_SME if prof == "SME" else REQUIRED_OCR_CANDIDATES_MAINBOARD

    rows = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM ocr_review_items WHERE deal_id=? AND clause_anchor LIKE 'POL-%' ORDER BY pdf_page, clause_anchor",
            (deal_id,),
        ).fetchall()
    ]
    target_vt = version_tuple(version)
    by_code: Dict[str, List[Dict[str, Any]]] = {}
    for row in rows:
        if not str(row.get("item_id") or "").startswith("OCR-POLICY-"):
            continue
        if version_tuple(str(row.get("version") or "v1.0")) > target_vt:
            continue
        code = str(row.get("clause_anchor") or "").split(" ", 1)[0].strip().upper()
        by_code.setdefault(code, []).append(row)

    items: List[Dict[str, Any]] = []
    all_approved = True
    has_rejected = False
    has_contradictory = False

    for code, expected, unit_re, dir_re in specs:
        cands = by_code.get(code, [])
        if not cands:
            items.append({"rule_id": code, "status": "MISSING", "detail": "No OCR-POLICY candidate found", "reviewed_value": None})
            all_approved = False
            continue

        # Detect contradictory multiple verified values for the same rule code
        verified_vals = {
            str(c.get("extracted_value") or "").strip()
            for c in cands
            if str(c.get("validation_status") or "").upper() == "HUMAN_VERIFIED"
        }
        if len(verified_vals) > 1:
            items.append({
                "rule_id": code,
                "status": "CONTRADICTORY",
                "detail": f"Multiple conflicting verified values: {sorted(verified_vals)}",
                "reviewed_value": sorted(verified_vals),
            })
            all_approved = False
            has_contradictory = True
            continue

        latest = max(cands, key=lambda r: (version_tuple(str(r.get("version") or "v1.0")), str(r.get("updated_at") or "")))
        vst = str(latest.get("validation_status") or "").upper()
        val_txt = str(latest.get("extracted_value") or "").strip()

        if vst in ("REJECTED", "REJECTED_REENTERED"):
            items.append({"rule_id": code, "status": "REJECTED", "detail": str(latest.get("reviewer_reason") or "Rejected by reviewer"), "reviewed_value": val_txt})
            all_approved = False
            has_rejected = True
            continue
        if vst != "HUMAN_VERIFIED":
            items.append({"rule_id": code, "status": "PENDING_REVIEW", "detail": f"validation_status={vst}", "reviewed_value": val_txt})
            all_approved = False
            continue

        ok, reason = _check_threshold_text(val_txt, expected, unit_re, dir_re)
        if not ok:
            items.append({"rule_id": code, "status": "CONTRADICTORY", "detail": reason, "reviewed_value": val_txt})
            all_approved = False
            has_contradictory = True
        else:
            items.append({"rule_id": code, "status": "APPROVED", "detail": "MATCH", "reviewed_value": val_txt})

    return {
        "profile": prof,
        "all_approved": all_approved,
        "has_rejected": has_rejected,
        "has_contradictory": has_contradictory,
        "candidates": items,
    }


def record_qualitative_review(
    conn: sqlite3.Connection,
    deal_id: str,
    version: str,
    profile: str,
    rule_id: str,
    determination: str,
    evidence_ref: str,
    rationale: str,
    reviewer_id: str,
    reviewer_role: str,
    has_material_litigation: bool = False,
    has_payment_default: bool = False,
) -> Dict[str, Any]:
    """
    Records a structured qualitative policy review.
    Blocks contradictory APPROVED determinations when active litigation/default evidence exists.
    """
    init_policy_governance_tables(conn)
    prof = "SME" if str(profile).upper() == "SME" else "MAINBOARD"
    allowed_rules = QUALITATIVE_RULES_SME if prof == "SME" else QUALITATIVE_RULES_MAINBOARD
    rid = str(rule_id or "").strip().upper()
    det = str(determination or "").strip().upper()
    ev_ref = str(evidence_ref or "").strip()
    rsn = str(rationale or "").strip()

    if rid not in allowed_rules:
        raise ValueError(f"Unsupported qualitative rule '{rid}' for profile '{prof}'. Allowed: {sorted(allowed_rules.keys())}.")
    if det not in VALID_DETERMINATIONS:
        raise ValueError(f"Invalid determination '{det}'. Allowed: {sorted(VALID_DETERMINATIONS)}.")
    if len(ev_ref) < 3:
        raise ValueError("evidence_ref is required (>= 3 characters).")
    if len(rsn) < 15:
        raise ValueError("rationale is required (>= 15 characters).")

    # Contradictory evidence check
    if det == "APPROVED":
        if rid == "POL-09" and has_material_litigation:
            raise RuntimeError("CONTRADICTORY_EVIDENCE: Cannot mark POL-09 APPROVED while material litigation flag is active. Use REJECTED or EXCEPTION_REQUESTED.")
        if rid in ("POL-10", "POL-SME-05") and has_payment_default:
            raise RuntimeError("CONTRADICTORY_EVIDENCE: Cannot mark default-history rule APPROVED while payment default evidence is active. Use REJECTED or EXCEPTION_REQUESTED.")

    now = utc_now_iso()
    review_id = f"QREV-{deal_id}-{version}-{rid}"
    conn.execute(
        """
        INSERT OR REPLACE INTO policy_qualitative_reviews
            (review_id, deal_id, version, profile, rule_id, determination, evidence_ref, rationale, reviewer_id, reviewer_role, reviewed_at_utc)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (review_id, deal_id, version, prof, rid, det, ev_ref, rsn, reviewer_id, reviewer_role, now),
    )
    conn.commit()
    return {
        "review_id": review_id,
        "deal_id": deal_id,
        "version": version,
        "profile": prof,
        "rule_id": rid,
        "rule_name": allowed_rules[rid],
        "determination": det,
        "evidence_ref": ev_ref,
        "rationale": rsn,
        "reviewer_id": reviewer_id,
        "reviewer_role": reviewer_role,
        "reviewed_at_utc": now,
    }


def validate_exposure_inputs(
    conn: sqlite3.Connection,
    deal_id: str,
    max_age_days: int = 30,
) -> Dict[str, Any]:
    """
    Validates bank capital & CME exposure inputs against authorized bank records.
    Flags missing baseline, SANDBOX_SEED provenance, stale as_of_utc, and contradictions
    between bank_capital_config and uploaded CME_SUMMARY extracted_fields.
    """
    findings: List[Dict[str, str]] = []
    cfg_row = None
    try:
        cfg_row = conn.execute("SELECT * FROM bank_capital_config WHERE id=1").fetchone()
    except sqlite3.OperationalError:
        cfg_row = None

    if not cfg_row:
        findings.append({"code": "MISSING_BANK_CAPITAL_CONFIG", "severity": "BLOCKER", "detail": "No bank_capital_config record present."})
        return {"status": "BLOCKED", "provenance": "MISSING_CME_DATA", "findings": findings}

    cfg = dict(cfg_row)
    prov = str(cfg.get("provenance") or "SANDBOX_SEED").upper()
    if prov != "AUTHORIZED_BANK_RECORD":
        findings.append({
            "code": "UNVERIFIED_EXPOSURE_PROVENANCE",
            "severity": "HIGH",
            "detail": f"bank_capital_config provenance is '{prov}' (expected 'AUTHORIZED_BANK_RECORD').",
        })

    as_of_raw = cfg.get("as_of_utc")
    if not as_of_raw:
        findings.append({"code": "MISSING_EXPOSURE_AS_OF", "severity": "HIGH", "detail": "bank_capital_config.as_of_utc is missing."})
    else:
        try:
            as_of_dt = datetime.fromisoformat(str(as_of_raw).replace("Z", "+00:00"))
            if as_of_dt.tzinfo is None:
                as_of_dt = as_of_dt.replace(tzinfo=timezone.utc)
            if datetime.now(timezone.utc) - as_of_dt > timedelta(days=max_age_days):
                findings.append({
                    "code": "STALE_EXPOSURE_BASELINE",
                    "severity": "HIGH",
                    "detail": f"Exposure baseline older than {max_age_days} days ({as_of_raw}).",
                })
        except ValueError:
            findings.append({"code": "INVALID_EXPOSURE_AS_OF", "severity": "HIGH", "detail": f"Unparseable as_of_utc: {as_of_raw}."})

    # Cross-check uploaded CME_SUMMARY fields (if present for this deal) against bank_capital_config
    cme_pairs = [
        ("CME_TIER1_CAPITAL_CR", "net_worth_cr"),
        ("CME_AGGREGATE_EXPOSURE_CR", "sep_cme_existing_cr"),
        ("CME_DIRECT_EXPOSURE_CR", "existing_equity_portfolio_cr"),
    ]
    for ef_name, cfg_col in cme_pairs:
        ef_row = conn.execute(
            "SELECT raw_value FROM extracted_fields WHERE deal_id=? AND field_name=? ORDER BY created_at DESC LIMIT 1",
            (deal_id, ef_name),
        ).fetchone()
        if not ef_row:
            continue
        ef_val = _parse_dec(ef_row["raw_value"])
        cfg_val = _parse_dec(cfg.get(cfg_col))
        if ef_val is None or cfg_val is None:
            continue
        denom = max(abs(ef_val), abs(cfg_val), Decimal("1"))
        if abs(ef_val - cfg_val) / denom > Decimal("0.01"):
            findings.append({
                "code": "EXPOSURE_CONTRADICTION",
                "severity": "BLOCKER",
                "detail": f"{ef_name} ({ef_val}) contradicts bank_capital_config.{cfg_col} ({cfg_val}) by >1%.",
            })

    has_blocker = any(f["severity"] == "BLOCKER" for f in findings)
    has_high = any(f["severity"] == "HIGH" for f in findings)
    status = "BLOCKED" if has_blocker else ("NEEDS_VERIFICATION" if has_high else "VALIDATED")
    return {"status": status, "provenance": prov, "findings": findings}


def get_policy_governance_status(
    conn: sqlite3.Connection,
    deal_id: str,
    version: str,
    profile: str = "MAINBOARD",
) -> Dict[str, Any]:
    """Unified Phase 4 readiness report for policy clauses, qualitative reviews, and bank exposures."""
    init_policy_governance_tables(conn)
    prof = "SME" if str(profile).upper() == "SME" else "MAINBOARD"
    ocr_eval = evaluate_ocr_policy_candidates(conn, deal_id, version, prof)
    exp_eval = validate_exposure_inputs(conn, deal_id)

    qual_rules = QUALITATIVE_RULES_SME if prof == "SME" else QUALITATIVE_RULES_MAINBOARD
    q_rows = {
        r["rule_id"]: dict(r)
        for r in conn.execute(
            "SELECT * FROM policy_qualitative_reviews WHERE deal_id=? AND version=?",
            (deal_id, version),
        ).fetchall()
    }
    qual_items: List[Dict[str, Any]] = []
    qual_all_approved = True
    qual_has_rejected = False
    for rid, rname in qual_rules.items():
        rev = q_rows.get(rid)
        if not rev:
            qual_items.append({"rule_id": rid, "rule_name": rname, "determination": "PENDING", "reviewer_id": None, "evidence_ref": None})
            qual_all_approved = False
        else:
            det = rev["determination"]
            if det != "APPROVED":
                qual_all_approved = False
            if det == "REJECTED":
                qual_has_rejected = True
            qual_items.append({
                "rule_id": rid,
                "rule_name": rname,
                "determination": det,
                "reviewer_id": rev["reviewer_id"],
                "reviewer_role": rev["reviewer_role"],
                "evidence_ref": rev["evidence_ref"],
                "rationale": rev["rationale"],
                "reviewed_at_utc": rev["reviewed_at_utc"],
            })

    desk_verified = False
    try:
        cfg_r = conn.execute("SELECT policy_verified_by_human FROM bank_capital_config WHERE id=1").fetchone()
        desk_verified = bool(cfg_r and cfg_r["policy_verified_by_human"])
    except sqlite3.OperationalError:
        desk_verified = False

    ready = (
        ocr_eval["all_approved"]
        and qual_all_approved
        and desk_verified
        and exp_eval["status"] == "VALIDATED"
        and not qual_has_rejected
    )
    return {
        "deal_id": deal_id,
        "version": version,
        "profile": prof,
        "desk_policy_verified": desk_verified,
        "ocr_policy_candidates": ocr_eval,
        "qualitative_reviews": qual_items,
        "qualitative_all_approved": qual_all_approved,
        "qualitative_has_rejected": qual_has_rejected,
        "exposure_validation": exp_eval,
        "ready_for_approval": ready,
    }

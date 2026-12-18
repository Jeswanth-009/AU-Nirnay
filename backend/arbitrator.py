from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional, Tuple

from backend.canonical_resolver import norm_basis

# 6-Tier Source Hierarchy: (tier_rank, tie_breaker_priority) — lower is more authoritative
DOC_HIERARCHY: Dict[str, Tuple[int, int]] = {
    "RHP": (1, 10),
    "PRICE_BAND_AD": (2, 20),
    "EXCHANGE_FILING": (2, 22),
    "ANCHOR_LETTER": (3, 30),
    "RATING_RATIONALE": (3, 32),
    "INVESTMENT_POLICY": (4, 40),
    "CME_SUMMARY": (4, 42),
    "DRHP": (1, 45),             # Statutory Tier 1, superseded by later RHP / Exchange / Anchor
    "PUBLIC_SNAPSHOT": (5, 50),
    "SAMPLE_NOTE": (6, 60),
    "PRIOR_WORKING": (6, 65),
}


def _to_comparable(raw_value: str, unit: str) -> Tuple[Optional[Decimal], str]:
    """Normalizes INR_Mn -> INR_Cr so cross-document values compare on identical units."""
    try:
        dec = Decimal(str(raw_value).strip().replace(",", ""))
    except (InvalidOperation, ValueError):
        return None, unit
    if unit == "INR_Mn":
        return dec / Decimal("10"), "INR_Cr"
    return dec, unit


def _values_conflict(v1: Optional[Decimal], s1: str, v2: Optional[Decimal], s2: str, unit: str) -> bool:
    if v1 is not None and v2 is not None:
        denom = max(abs(v1), abs(v2), Decimal("1e-9"))
        rel_diff = abs(v1 - v2) / denom
        tol = Decimal("0.0001") if unit == "SHARES" else Decimal("0.0005")
        return rel_diff > tol
    return str(s1).strip().lower() != str(s2).strip().lower()


def _format_val(dec: Optional[Decimal], raw_s: str, norm_unit: str) -> str:
    if dec is None:
        return raw_s
    if norm_unit == "SHARES":
        return f"{int(dec):,} shares"
    if norm_unit == "INR_Cr":
        return f"{dec:.2f} Cr"
    if norm_unit == "PCT":
        return f"{dec:.2f}%"
    return f"{dec:.2f} {norm_unit}".strip()


def detect_cross_doc_conflicts(conn: sqlite3.Connection, deal_id: str) -> List[Dict[str, Any]]:
    """
    Scans all primary-evidence documents for a deal, groups extracted values by
    (field_name, period, reporting_basis), normalizes units, ranks competing sources
    via the 6-tier hierarchy, and distinguishes FILING_REVISION from UNRESOLVED_CONFLICT.
    """
    rows = conn.execute(
        """
        SELECT ef.field_name, ef.period, ef.basis, ef.raw_value, ef.unit, ef.printed_page, ef.pdf_page,
               d.doc_id, d.file_name, d.detected_type, d.filing_date, d.source_rank
        FROM extracted_fields ef
        JOIN documents d ON ef.source_doc_id = d.doc_id
        WHERE ef.deal_id = ? AND d.primary_evidence_allowed = 1
        ORDER BY ef.created_at DESC
        """,
        (deal_id,),
    ).fetchall()

    # Keep latest extraction per (field_name, period, reporting_basis, doc_id)
    grouped: Dict[Tuple[str, str, str], Dict[str, Dict[str, Any]]] = {}
    for r in rows:
        key = (r["field_name"], r["period"], norm_basis(r["basis"]))
        by_doc = grouped.setdefault(key, {})
        if r["doc_id"] not in by_doc:
            by_doc[r["doc_id"]] = dict(r)

    conflicts: List[Dict[str, Any]] = []
    for (fname, period, basis), doc_map in sorted(grouped.items()):
        if len(doc_map) < 2:
            continue

        candidates = list(doc_map.values())
        candidates.sort(key=lambda x: DOC_HIERARCHY.get(x["detected_type"], (5, 55))[1])
        winner = candidates[0]
        w_dec, w_unit = _to_comparable(winner["raw_value"], winner["unit"])

        disagreeing = []
        for cand in candidates[1:]:
            c_dec, c_unit = _to_comparable(cand["raw_value"], cand["unit"])
            if _values_conflict(w_dec, winner["raw_value"], c_dec, cand["raw_value"], w_unit):
                disagreeing.append((cand, c_dec, c_unit))

        if not disagreeing:
            continue

        competing_json_list = [
            {
                "rank": DOC_HIERARCHY.get(winner["detected_type"], (5, 55))[0],
                "doc_id": winner["doc_id"],
                "doc_type": winner["detected_type"],
                "source": f"{winner['detected_type']} ({winner['file_name']}, p.{winner['printed_page'] or winner['pdf_page']})",
                "value": f"{w_dec:.2f}" if (w_dec is not None and w_unit == "INR_Cr") else winner["raw_value"],
                "unit": w_unit,
            }
        ]
        for cand, c_dec, c_unit in disagreeing:
            competing_json_list.append(
                {
                    "rank": DOC_HIERARCHY.get(cand["detected_type"], (5, 55))[0],
                    "doc_id": cand["doc_id"],
                    "doc_type": cand["detected_type"],
                    "source": f"{cand['detected_type']} ({cand['file_name']}, p.{cand['printed_page'] or cand['pdf_page']})",
                    "value": f"{c_dec:.2f}" if (c_dec is not None and c_unit == "INR_Cr") else cand["raw_value"],
                    "unit": c_unit,
                }
            )

        types_involved = {winner["detected_type"]} | {c[0]["detected_type"] for c in disagreeing}
        top_prio = DOC_HIERARCHY.get(winner["detected_type"], (5, 55))[1]
        same_prio_clash = any(
            DOC_HIERARCHY.get(c[0]["detected_type"], (5, 55))[1] == top_prio for c in disagreeing
        )

        w_disp = _format_val(w_dec, winner["raw_value"], w_unit)
        c0, c0_dec, c0_unit = disagreeing[0]
        c_disp = _format_val(c0_dec, c0["raw_value"], c0_unit)

        basis_tag = f"[{basis}] " if basis != "UNSPECIFIED" else ""
        if "PUBLIC_SNAPSHOT" in types_involved:
            category = "PORTAL_CONFLICT"
            exception_type = "UNRESOLVED_CONFLICT"
            severity = "HIGH"
            status = "OPEN"
            selected_val = None
            cond = (
                f"{fname} ({period}) {basis_tag}conflict: {winner['detected_type']} ({w_disp}) "
                f"vs {c0['detected_type']} '{c0['file_name']}' ({c_disp}). Requires Maker adjudication."
            )
        elif same_prio_clash:
            category = "SAME_RANK_CONFLICT"
            exception_type = "UNRESOLVED_CONFLICT"
            severity = "BLOCKER"
            status = "OPEN"
            selected_val = None
            cond = (
                f"Equal-rank conflict on {fname} ({period}) {basis_tag}: {winner['file_name']} ({w_disp}) "
                f"vs {c0['file_name']} ({c_disp}). Manual verification mandatory."
            )
        elif types_involved <= {"RHP", "POST_ANCHOR", "DRHP"} and "DRHP" in types_involved:
            category = "FILING_REVISION"
            exception_type = "FILING_REVISION"
            severity = "MEDIUM"
            status = "AUTO_RESOLVED_BY_HIERARCHY"
            selected_val = f"{w_disp} ({winner['detected_type']} supersedes DRHP)"
            cond = (
                f"DRHP-to-RHP revision on {fname} ({period}) {basis_tag}: DRHP ({c_disp}) -> RHP ({w_disp}). "
                f"Auto-selected authoritative RHP (Tier 1)."
            )
        else:
            category = "SOURCE_CONFLICT"
            exception_type = "UNRESOLVED_CONFLICT"
            severity = "HIGH"
            status = "OPEN"
            selected_val = None
            cond = (
                f"{fname} ({period}) {basis_tag}variance between {winner['detected_type']} ({w_disp}) "
                f"and {c0['detected_type']} ({c_disp})."
            )

        base_id = f"EX-CONF-{fname}-{period}-{basis}" if basis != "UNSPECIFIED" else f"EX-CONF-{fname}-{period}"
        conflicts.append(
            {
                "base_id": base_id,
                "origin": "SOURCE_ARBITRATOR",
                "category": category,
                "exception_type": exception_type,
                "severity": severity,
                "detected_condition": cond,
                "competing_values_json": json.dumps(competing_json_list),
                "selected_value": selected_val,
                "adjudication_status": status,
            }
        )
    return conflicts


def detect_stale_snapshots(
    conn: sqlite3.Connection, deal_id: str, ttl_hours: float = 24.0
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """
    P-10: Detects PUBLIC_SNAPSHOT files whose retrieval_ts is older than 24h TTL.
    Returns (stale_exceptions, stale_doc_records).
    """
    rows = conn.execute(
        """
        SELECT doc_id, file_name, retrieval_ts, ingestion_ts, primary_evidence_allowed
        FROM documents
        WHERE deal_id = ? AND detected_type = 'PUBLIC_SNAPSHOT' AND primary_evidence_allowed = 1
        ORDER BY doc_id
        """,
        (deal_id,),
    ).fetchall()

    now_utc = datetime.now(timezone.utc)
    stale_ex: List[Dict[str, Any]] = []
    stale_docs: List[Dict[str, Any]] = []

    for r in rows:
        ts_raw = r["retrieval_ts"] or r["ingestion_ts"]
        if not ts_raw:
            continue
        try:
            rts = datetime.fromisoformat(ts_raw.replace("Z", "+00:00"))
            if rts.tzinfo is None:
                rts = rts.replace(tzinfo=timezone.utc)
        except ValueError:
            continue

        age_hours = (now_utc - rts).total_seconds() / 3600.0
        if age_hours > ttl_hours:
            stale_docs.append({"doc_id": r["doc_id"], "file_name": r["file_name"], "age_hours": round(age_hours, 1)})
            stale_ex.append(
                {
                    "base_id": f"EX-STALE-{r['doc_id']}",
                    "origin": "FRESHNESS_GUARD",
                    "category": "STALE_SNAPSHOT",
                    "severity": "HIGH",
                    "detected_condition": (
                        f"Public snapshot '{r['file_name']}' ({r['doc_id']}) is {age_hours:.1f}h old (>24h TTL; "
                        f"retrieved {ts_raw[:19]} UTC). Refresh before IC or explicitly proceed with Stale Watermark."
                    ),
                    "competing_values_json": json.dumps(
                        [
                            {
                                "rank": 1,
                                "source": "Proceed with Stale Market Data Watermark on Excel & IC Note",
                                "value": "PROCEED_WITH_STALE_WATERMARK",
                            },
                            {
                                "rank": 2,
                                "source": f"Exclude stale snapshot ({r['doc_id']}) from primary evidence",
                                "value": "EXCLUDE_STALE_SNAPSHOT",
                            },
                        ]
                    ),
                    "selected_value": None,
                    "adjudication_status": "OPEN",
                }
            )
    return stale_ex, stale_docs


def build_live_exceptions(
    conn: sqlite3.Connection,
    deal_id: str,
    context: Dict[str, Any],
) -> Tuple[List[Dict[str, Any]], bool]:
    """
    Replaces hardcoded EX-001..EX-007 with 100% live exceptions from:
      1. Mathematical Guard triggers (period mismatch, basis mismatch, negative EPS, disclosure lag)
      2. Policy fail-closed checks (missing Policy/CME, Anchor stop-loss lock-in conflict)
      3. Live 6-tier Cross-Document Conflict Arbitrator (P-09)
      4. Live 24-hour Stale Snapshot TTL Guard (P-10)
      5. Field Catalog missing mandatory fields (P-08)
    Preserves any previously RESOLVED human adjudications for the same deal.
    """
    existing_resolved: Dict[str, Dict[str, Any]] = {}
    for row in conn.execute(
        "SELECT * FROM exceptions WHERE deal_id=? AND adjudication_status='RESOLVED' ORDER BY resolved_at DESC",
        (deal_id,),
    ).fetchall():
        base = row["exception_id"].split("@")[0]
        if base not in existing_resolved:
            existing_resolved[base] = dict(row)

    out: List[Dict[str, Any]] = []

    # 1. Dynamic Code-Guard Exceptions
    debt_q1 = context.get("debt_q1")
    debt_26 = context.get("debt_26")
    if debt_q1 is not None and debt_26 is not None and context.get("debt_q1_dt") != context.get("eq_26_dt"):
        out.append({
            "base_id": "EX-GUARD-PERIOD",
            "origin": "CODE_GUARD",
            "category": "PERIOD_MISMATCH",
            "severity": "BLOCKER",
            "detected_condition": (
                f"Blocked {context.get('debt_q1_dt')} stub debt ({debt_q1:.2f} Cr) from entering "
                f"{context.get('eq_26_dt')} D/E; retained period-matched debt ({debt_26:.2f} Cr)."
            ),
            "competing_values_json": None,
            "selected_value": f"{debt_26:.2f} Cr",
            "adjudication_status": "ENGINE_FIXED",
        })

    if context.get("rev_24_b") and context.get("rev_26_b") and context.get("rev_24_b") != context.get("rev_26_b"):
        rev_yoy = context.get("rev_yoy")
        yoy_txt = f"{rev_yoy * 100:.2f}% YoY" if isinstance(rev_yoy, Decimal) else "N/A"
        out.append({
            "base_id": "EX-GUARD-BASIS",
            "origin": "CODE_GUARD",
            "category": "BASIS_MISMATCH",
            "severity": "BLOCKER",
            "detected_condition": (
                f"Blocked 2-Yr CAGR across FY24 ({context['rev_24_b']}) and FY26 ({context['rev_26_b']}); "
                f"reported comparable FY25-26 Consolidated YoY ({yoy_txt})."
            ),
            "competing_values_json": None,
            "selected_value": yoy_txt,
            "adjudication_status": "ENGINE_FIXED",
        })

    eps_q1 = context.get("eps_q1")
    if eps_q1 is not None and eps_q1 <= 0:
        out.append({
            "base_id": "EX-GUARD-NEGEPS",
            "origin": "CODE_GUARD",
            "category": "NEG_DENOM",
            "severity": "MEDIUM",
            "detected_condition": f"Q1 FY27 stub Diluted EPS ({eps_q1:.2f}) <= 0 invalidates P/E ratio; masked to NM.",
            "competing_values_json": None,
            "selected_value": "NM",
            "adjudication_status": "ENGINE_FIXED",
        })

    peer_dt_s = context.get("peer_dt_s")
    effective_as_of = context.get("effective_as_of")
    if peer_dt_s and effective_as_of and peer_dt_s < effective_as_of:
        out.append({
            "base_id": "EX-GUARD-PEERLAG",
            "origin": "CODE_GUARD",
            "category": "DISCLOSURE_LAG",
            "severity": "MEDIUM",
            "detected_condition": (
                f"Listed peer market prices dated {peer_dt_s} lag appraisal as-of date ({effective_as_of}); "
                f"refresh NSE/BSE closing prices prior to IC sign-off."
            ),
            "competing_values_json": None,
            "selected_value": None,
            "adjudication_status": "OPEN",
        })

    # 2. Dynamic Policy Exceptions
    if not context.get("policy_verified") or not context.get("cme_loaded"):
        missing_parts = []
        if not context.get("policy_verified"):
            missing_parts.append("Verified AU Investment Policy")
        if not context.get("cme_loaded"):
            missing_parts.append("Bank CME / Tier 1 Summary")
        out.append({
            "base_id": "EX-POL-MISSING",
            "origin": "POLICY_ENGINE",
            "category": "MISSING_DOCS",
            "severity": "BLOCKER",
            "detected_condition": f"Missing {' & '.join(missing_parts)}; overall policy verdict fail-closed at BLOCKED.",
            "competing_values_json": None,
            "selected_value": "BLOCKED",
            "adjudication_status": "OPEN",
        })

    if context.get("has_anchor_book", True):
        out.append({
            "base_id": "EX-POL-LOCKIN",
            "origin": "POLICY_ENGINE",
            "category": "LOCKIN_CONFLICT",
            "severity": "HIGH",
            "detected_condition": (
                "5% stop-loss covenant conflicts with SEBI mandatory 30-day (50%) / 90-day (50%) anchor lock-in "
                "if bidding via Anchor route; use QIB Non-Anchor route or record IC waiver."
            ),
            "competing_values_json": json.dumps([
                {"rank": 1, "source": "Confirm QIB Non-Anchor Route (No SEBI Lock-In)", "value": "QIB_NON_ANCHOR"},
                {"rank": 2, "source": "Anchor Route with Explicit IC Stop-Loss Waiver", "value": "ANCHOR_WITH_WAIVER"},
            ]),
            "selected_value": None,
            "adjudication_status": "OPEN",
        })

    # 3. Live Cross-Document Conflict Arbitrator (P-09)
    out.extend(detect_cross_doc_conflicts(conn, deal_id))

    # 4. Live 24-Hour Stale Snapshot TTL Detector (P-10)
    stale_ex, stale_docs = detect_stale_snapshots(conn, deal_id)
    out.extend(stale_ex)

    # 5. Live Field Catalog Missing Mandatory Fields (P-08)
    for cat_key, sev, desc in context.get("missing_log", []):
        out.append({
            "base_id": f"EX-MISS-{cat_key}",
            "origin": "FIELD_CATALOG",
            "category": "MISSING_MANDATORY_FIELD",
            "severity": sev,
            "detected_condition": f"Catalog field {cat_key} absent in ingested documents ({desc}). Dependent cells set to MISSING_INPUT.",
            "competing_values_json": None,
            "selected_value": None,
            "adjudication_status": "OPEN",
        })

    # Re-apply any human RESOLVED state so decisions survive re-runs
    for item in out:
        prev = existing_resolved.get(item["base_id"])
        if prev:
            item["selected_value"] = prev["selected_value"]
            item["adjudication_status"] = "RESOLVED"
            item["reviewer_id"] = prev["reviewer_id"]
            item["rationale"] = prev["rationale"]
            item["resolved_at"] = prev["resolved_at"]
        else:
            item.setdefault("reviewer_id", None)
            item.setdefault("rationale", None)
            item.setdefault("resolved_at", None)

    has_stale_active = len(stale_docs) > 0
    return out, has_stale_active

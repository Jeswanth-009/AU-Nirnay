from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional, Tuple

from backend.db import version_tuple

SOURCE_RANK_MAP: Dict[str, int] = {
    "RHP": 1,
    "POST_ANCHOR": 2,
    "PRICE_BAND_AD": 2,
    "EXCHANGE_FILING": 2,
    "ANCHOR_LETTER": 3,
    "RATING_RATIONALE": 3,
    "INVESTMENT_POLICY": 4,
    "POLICY": 4,
    "CME_SUMMARY": 4,
    "CME_REPORT": 4,
    "NSE_INFO": 4,
    "DRHP": 5,
    "PUBLIC_SNAPSHOT": 5,
    "CREDIT_RATING": 6,
    "SAMPLE_NOTE": 6,
    "PRIOR_WORKING": 6,
}


@dataclass(frozen=True)
class CanonicalFact:
    deal_id: str
    field_name: str
    period: str
    reporting_basis: str
    raw_value: str
    raw_unit: str
    normalized_value: Optional[Decimal]
    normalized_cr: Optional[Decimal]
    doc_id: Optional[str]
    doc_type: str
    source_rank: int
    filing_date: str
    printed_page: Optional[str]
    pdf_page: Optional[int]
    bbox_json: Optional[str]
    confidence: float
    verification_status: str   # OVERRIDDEN | OCR_VERIFIED | EXTRACTED
    resolution_source: str     # OVERRIDE | OCR_CONFIRMED | RANKED_EXTRACTION
    period_date: str = ""


def _to_dec(val: Any) -> Optional[Decimal]:
    if val is None:
        return None
    s = str(val).replace(",", "").replace("₹", "").replace("%", "").strip()
    if not s or s.upper() in ("N/A", "NA", "NONE", "MISSING_INPUT", "NM", "-"):
        return None
    try:
        return Decimal(s)
    except InvalidOperation:
        return None


def _to_cr(dec: Optional[Decimal], unit: str) -> Optional[Decimal]:
    if dec is None:
        return None
    u = (unit or "").strip().upper()
    if u in ("INR_MN", "MN", "MILLION"):
        return dec / Decimal("10")
    if u in ("INR_LAKH", "INR_LAKHS", "LAKH", "LAKHS"):
        return dec / Decimal("100")
    return dec


def norm_basis(val: Optional[str]) -> str:
    b = (val or "").strip().upper()
    if "CONSOL" in b:
        return "CONSOLIDATED"
    if "STAND" in b:
        return "STANDALONE"
    if "RESTAT" in b:
        return "RESTATED"
    return b or "UNSPECIFIED"


def _doc_rank(doc_type: Optional[str], stored_rank: Optional[int]) -> int:
    dt = (doc_type or "").strip().upper()
    # Explicit SOURCE_RANK_MAP ensures DRHP (5) never outranks RHP (1)
    if dt in SOURCE_RANK_MAP:
        return SOURCE_RANK_MAP[dt]
    if stored_rank is not None and int(stored_rank) > 0:
        return int(stored_rank)
    return 9


def resolve_deal_facts(
    conn: sqlite3.Connection,
    deal_id: str,
    version: Optional[str] = None,
    preferred_basis: Optional[str] = None,
) -> Dict[Tuple[str, str, str], CanonicalFact]:
    """
    Single authoritative source resolver for a deal.
    Key: (field_name, period, reporting_basis)
    Precedence:
      1. Approved Human Override (field_overrides, latest timestamp, version <= target)
      2. Human-Confirmed OCR Item (ocr_review_items where validation_status IN ('HUMAN_VERIFIED', 'CONFIRMED'))
      3. Lowest source_rank -> Latest filing_date -> Highest extraction confidence
    """
    resolved: Dict[Tuple[str, str, str], CanonicalFact] = {}

    if version is not None:
        try:
            sealed = conn.execute("SELECT 1 FROM version_snapshots WHERE deal_id=? AND version=?", (deal_id, version)).fetchone()
        except sqlite3.OperationalError as exc:
            if "no such table" not in str(exc).lower():
                raise
            sealed = None
        if sealed:
            from backend.version_snapshots import read_version_snapshot
            snapshot = read_version_snapshot(conn, deal_id, version)
            for row in snapshot["canonical_facts"]:
                for key in ("normalized_value", "normalized_cr"):
                    if row[key] is not None:
                        row[key] = Decimal(row[key])
                fact = CanonicalFact(**row)
                resolved[(fact.field_name, fact.period, fact.reporting_basis)] = fact
            return resolved

    rows = conn.execute(
        """
        SELECT ef.*,
               d.detected_type AS doc_type,
               d.source_rank AS doc_source_rank,
               d.filing_date AS doc_filing_date,
               d.primary_evidence_allowed AS doc_primary_allowed
        FROM extracted_fields ef
        LEFT JOIN documents d ON ef.source_doc_id = d.doc_id
        WHERE ef.deal_id = ?
          AND COALESCE(d.primary_evidence_allowed, 1) = 1
        """,
        (deal_id,),
    ).fetchall()

    grouped: Dict[Tuple[str, str, str], List[Dict[str, Any]]] = {}
    for r in rows:
        d = dict(r)
        if version is not None and version_tuple(str(d.get("version") or "v1.0")) > version_tuple(version):
            continue
        key = (
            str(d["field_name"]).strip().upper(),
            str(d.get("period") or "AS_OF_OFFER").strip().upper(),
            norm_basis(d.get("basis")),
        )
        grouped.setdefault(key, []).append(d)

    for key, candidates in grouped.items():
        # Deterministic sort: lowest rank first, then latest filing_date DESC, then highest confidence DESC
        best = min(
            candidates,
            key=lambda x: (
                _doc_rank(x.get("doc_type"), x.get("doc_source_rank")),
                -int("".join(ch for ch in str(x.get("doc_filing_date") or "0") if ch.isdigit())[:8] or "0"),
                -float(x.get("confidence") or 0.0),
            ),
        )
        raw_val = str(best.get("raw_value") or "")
        raw_unit = str(best.get("unit") or "")
        norm_val = _to_dec(raw_val)
        resolved[key] = CanonicalFact(
            deal_id=deal_id,
            field_name=key[0],
            period=key[1],
            reporting_basis=key[2],
            raw_value=raw_val,
            raw_unit=raw_unit,
            normalized_value=norm_val,
            normalized_cr=_to_cr(norm_val, raw_unit),
            doc_id=best.get("source_doc_id"),
            doc_type=str(best.get("doc_type") or "UNKNOWN"),
            source_rank=_doc_rank(best.get("doc_type"), best.get("doc_source_rank")),
            filing_date=str(best.get("doc_filing_date") or ""),
            printed_page=str(best.get("printed_page")) if best.get("printed_page") is not None else None,
            pdf_page=int(best["pdf_page"]) if best.get("pdf_page") is not None else None,
            bbox_json=best.get("bbox_json"),
            confidence=float(best.get("confidence") or 0.0),
            verification_status="EXTRACTED",
            resolution_source="RANKED_EXTRACTION",
            period_date=str(best.get("period_date") or ""),
        )

    # 2. Overlay Human-Confirmed OCR items (precedence #2)
    try:
        ocr_rows = conn.execute(
            """
            SELECT * FROM ocr_review_items
            WHERE deal_id = ?
              AND UPPER(validation_status) IN ('HUMAN_VERIFIED', 'CONFIRMED')
            ORDER BY updated_at ASC
            """,
            (deal_id,),
        ).fetchall()
        for r in ocr_rows:
            d = dict(r)
            if version is not None and version_tuple(str(d.get("version") or "v1.0")) > version_tuple(version):
                continue
            anchor = str(d.get("clause_anchor") or "").strip().upper()
            # Only overlay items mapped to an explicit field anchor (e.g. PRICE_BAND_CAP_PRICE or RHP-REVENUE_FROM_OPS-FY26)
            fname = ""
            period = "AS_OF_OFFER"
            if anchor.startswith("RHP-"):
                parts = anchor.split("-")
                if len(parts) >= 2:
                    fname = parts[1]
                if len(parts) >= 3:
                    period = parts[2]
            elif anchor in ("FLOOR_PRICE", "CAP_PRICE", "BID_LOT_SIZE", "FACE_VALUE"):
                fname = anchor
            if not fname:
                continue

            existing = [k for k in resolved if k[0] == fname and k[1] == period]
            key = existing[0] if existing else (fname, period, "UNSPECIFIED")
            prev = resolved.get(key)
            val = str(d.get("extracted_value") or "")
            raw_unit = prev.raw_unit if prev else ""
            norm_val = _to_dec(val)
            resolved[key] = CanonicalFact(
                deal_id=deal_id,
                field_name=key[0],
                period=key[1],
                reporting_basis=key[2],
                raw_value=val,
                raw_unit=raw_unit,
                normalized_value=norm_val,
                normalized_cr=_to_cr(norm_val, raw_unit),
                doc_id=prev.doc_id if prev else None,
                doc_type="OCR_VERIFIED",
                source_rank=0,
                filing_date=str(d.get("updated_at") or ""),
                printed_page=prev.printed_page if prev else None,
                pdf_page=int(d["pdf_page"]) if d.get("pdf_page") is not None else None,
                bbox_json=prev.bbox_json if prev else None,
                confidence=1.0,
                verification_status="OCR_VERIFIED",
                resolution_source="OCR_CONFIRMED",
            )
    except Exception:
        pass

    # 3. Overlay Approved Human Overrides (precedence #1 — highest authority)
    try:
        ov_rows = conn.execute(
            "SELECT * FROM field_overrides WHERE deal_id = ? ORDER BY created_at ASC",
            (deal_id,),
        ).fetchall()
        target_vt = version_tuple(version) if version else None
        for r in ov_rows:
            d = dict(r)
            if target_vt is not None and version_tuple(str(d.get("version") or "v1.0")) > target_vt:
                continue
            fname = str(d.get("field_name") or "").strip().upper()
            period = str(d.get("period") or "AS_OF_OFFER").strip().upper()
            existing = [k for k in resolved if k[0] == fname and k[1] == period]
            if preferred_basis:
                pref_key = (fname, period, norm_basis(preferred_basis))
                match_key = pref_key if pref_key in resolved else (existing[0] if existing else pref_key)
            else:
                match_key = existing[0] if existing else (fname, period, "UNSPECIFIED")
            prev = resolved.get(match_key)
            new_val = str(d.get("override_value") or "")
            raw_unit = str(d.get("unit") or (prev.raw_unit if prev else ""))
            norm_val = _to_dec(new_val)
            resolved[match_key] = CanonicalFact(
                deal_id=deal_id,
                field_name=match_key[0],
                period=match_key[1],
                reporting_basis=match_key[2],
                raw_value=new_val,
                raw_unit=raw_unit,
                normalized_value=norm_val,
                normalized_cr=_to_cr(norm_val, raw_unit),
                doc_id=prev.doc_id if prev else None,
                doc_type=prev.doc_type if prev else "OVERRIDE",
                source_rank=0,
                filing_date=str(d.get("created_at") or ""),
                printed_page=prev.printed_page if prev else None,
                pdf_page=prev.pdf_page if prev else None,
                bbox_json=prev.bbox_json if prev else None,
                confidence=1.0,
                verification_status="OVERRIDDEN",
                resolution_source="OVERRIDE",
                period_date=prev.period_date if prev else "",
            )
    except Exception:
        pass

    return resolved


def lookup_fact(
    facts: Dict[Tuple[str, str, str], CanonicalFact],
    field_name: str,
    period: str = "AS_OF_OFFER",
    basis: Optional[str] = None,
) -> Optional[CanonicalFact]:
    """Deterministic lookup preferring explicit basis, then CONSOLIDATED > RESTATED > STANDALONE > UNSPECIFIED."""
    fn, per = field_name.strip().upper(), period.strip().upper()
    if basis:
        exact = facts.get((fn, per, norm_basis(basis)))
        if exact:
            return exact
    for b in ("CONSOLIDATED", "RESTATED", "STANDALONE", "UNSPECIFIED"):
        hit = facts.get((fn, per, b))
        if hit:
            return hit
    # Fallback to any basis matching (fn, per)
    for k, v in facts.items():
        if k[0] == fn and k[1] == per:
            return v
    return None

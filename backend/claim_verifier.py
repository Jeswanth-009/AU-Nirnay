from __future__ import annotations

import re
import sqlite3
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional, Tuple

from backend.canonical_resolver import resolve_deal_facts

# Canonical metric aliases (order matters: longest phrases first)
METRIC_ALIAS_PATTERNS: List[Tuple[str, re.Pattern]] = [
    ("OPERATING_CASH_FLOW", re.compile(r"\b(operating cash flow|cash flow from operations|ocf)\b", re.I)),
    ("NET_WORTH", re.compile(r"\b(net worth|total equity|shareholders'? equity)\b", re.I)),
    ("MARKET_CAP", re.compile(r"\b(post-?issue market cap(?:italization)?|market cap|mcap)\b", re.I)),
    ("ORDER_BOOK", re.compile(r"\b(confirmed order book|order book)\b", re.I)),
    ("EBITDA_MARGIN", re.compile(r"\b(ebitda margin)\b", re.I)),
    ("PAT_MARGIN", re.compile(r"\b(pat margin|net profit margin)\b", re.I)),
    ("EBITDA", re.compile(r"\b(operating ebitda|ebitda)\b", re.I)),
    ("PAT", re.compile(r"\b(restated pat|profit after tax|net profit|pat)\b", re.I)),
    ("REVENUE", re.compile(r"\b(revenue from operations|total revenue|top-?line|revenue)\b", re.I)),
    ("TOTAL_DEBT", re.compile(r"\b(total borrowings|total debt|borrowings)\b", re.I)),
    ("DILUTED_EPS", re.compile(r"\b(diluted eps|basic eps|eps)\b", re.I)),
    ("ISSUE_SIZE", re.compile(r"\b(net ofs|issue size|offer size|ofs size)\b", re.I)),
]

PERIOD_RE = re.compile(r"\b(FY\s*2[0-9]|Q[1-4]\s*FY\s*2[0-9])\b", re.I)
NUMBER_RE = re.compile(
    r"(?:₹|Rs\.?|INR)?\s*(-?\d{1,3}(?:,\d{2,3})*(?:\.\d+)?|-?\d+(?:\.\d+)?)\s*(crore|cr\.?|million|mn\.?|lakh|lakhs|%|x)?\b",
    re.I,
)

UP_WORDS = re.compile(r"\b(grew|increased|rose|expanded|jumped|surged|up by|higher)\b", re.I)
DOWN_WORDS = re.compile(r"\b(fell|dropped|declined|contracted|decreased|down by|lower|shrank)\b", re.I)

# High-risk non-numeric negative assertions that MUST have explicit verified proof
ABSOLUTE_NEGATIVE_PATTERNS: List[Tuple[str, re.Pattern, str]] = [
    ("LITIGATION_NONE", re.compile(r"\b(no|zero|without any)\s+(material\s+)?(litigation|legal proceedings|lawsuits|disputes|court cases)\b", re.I), "LITIGATION_STATUS"),
    ("DEFAULTS_NONE", re.compile(r"\b(no|zero)\s+(loan\s+|debt\s+|credit\s+)?(defaults?|overdue|npa)\b", re.I), "DEFAULT_STATUS"),
    ("REGULATORY_NONE", re.compile(r"\b(no|zero)\s+(sebi|rbi|regulatory)\s+(action|penalt|violation|sanction)\b", re.I), "REGULATORY_STATUS"),
    ("DEBT_FREE", re.compile(r"\b(debt-?free|zero debt|no borrowings)\b", re.I), "TOTAL_DEBT_ZERO"),
    ("NO_DEVIATION", re.compile(r"\b(no deviation|zero deviations?|fully compliant across all rules)\b", re.I), "POLICY_CLEAR"),
]

FIELD_TO_CLAIM_KEY: Dict[str, str] = {
    "REVENUE_FROM_OPS": "REVENUE",
    "REVENUE_FROM_OPERATIONS": "REVENUE",
    "REVENUE": "REVENUE",
    "RESTATED_PAT": "PAT",
    "PAT": "PAT",
    "NET_OCF": "OPERATING_CASH_FLOW",
    "TOTAL_EQUITY": "NET_WORTH",
    "SHORT_TERM_BORROWINGS": "TOTAL_DEBT",
    "LONG_TERM_BORROWINGS": "TOTAL_DEBT",
    "ORDER_BOOK": "ORDER_BOOK",
    "DILUTED_EPS": "DILUTED_EPS",
}


def _normalize_period(p: Optional[str]) -> Optional[str]:
    if not p:
        return None
    return re.sub(r"\s+", "", p.upper())


def _normalize_number_to_cr(num_str: str, unit_str: Optional[str]) -> Tuple[Decimal, str]:
    val = Decimal(num_str.replace(",", ""))
    u = (unit_str or "").strip().lower().rstrip(".")
    if u in ("cr", "crore"):
        return val, "CR"
    if u in ("mn", "million"):
        return (val / Decimal("10")), "CR"
    if u in ("lakh", "lakhs"):
        return (val / Decimal("100")), "CR"
    if u == "%":
        return val, "PCT"
    if u == "x":
        return val, "X"
    return val, "RAW"


def _split_clauses(sentence: str) -> List[str]:
    """Splits compound financial sentences into atomic entity-value clauses."""
    parts = re.split(
        r"(?:;\s*|\s+and\s+|\s+while\s+|\s+whereas\s+|\s+versus\s+|\s+compared to\s+|,\s+(?=(?:while|whereas|and|with|pat|revenue|ebitda|ocf|net worth|market cap)))",
        sentence,
        flags=re.I,
    )
    return [p.strip() for p in parts if p and p.strip()]


def _value_matches_allowed(val: Decimal, unit_kind: str, allowed_vals: List[Decimal], tol_pct: Decimal = Decimal("0.015")) -> bool:
    for ref in allowed_vals:
        if ref == Decimal("0"):
            if abs(val) <= Decimal("0.01"):
                return True
        else:
            if abs(val - ref) <= max(Decimal("0.05"), abs(ref) * tol_pct):
                return True
    return False


def verify_text_claims(
    text: str,
    evidence_index: Dict[str, List[dict]],
    verified_flags: Optional[Dict[str, bool]] = None,
) -> dict:
    """
    Authoritative Entity-, Period-, Unit- & Negative-Assertion Claim Verifier.
    """
    flags = verified_flags or {}
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", (text or "").strip()) if s.strip()]
    verified_sentences: List[str] = []
    violations: List[dict] = []

    all_evidence_vals: List[Decimal] = []
    for entries in evidence_index.values():
        for e in entries:
            if e.get("value") is not None:
                all_evidence_vals.append(Decimal(str(e["value"])))
            elif e.get("value_cr") is not None:
                all_evidence_vals.append(Decimal(str(e["value_cr"])))

    for sent in sentences:
        sent_bad = False

        # 1. Check high-risk non-numeric negative assertions FIRST
        for neg_code, neg_re, req_flag in ABSOLUTE_NEGATIVE_PATTERNS:
            if neg_re.search(sent):
                if not flags.get(req_flag, False):
                    violations.append({
                        "code": "UNSUPPORTED_NEGATIVE_CLAIM",
                        "rule": neg_code,
                        "sentence": sent,
                    })
                    sent_bad = True
                    break
        if sent_bad:
            continue

        # 2. Clause-level Entity + Period + Value + Direction verification
        clauses = _split_clauses(sent)
        for clause in clauses:
            matched_metrics = [m_name for m_name, pat in METRIC_ALIAS_PATTERNS if pat.search(clause)]
            periods = [_normalize_period(m.group(1)) for m in PERIOD_RE.finditer(clause)]
            raw_nums = []
            for m in NUMBER_RE.finditer(clause):
                start_ctx = clause[max(0, m.start() - 5):m.start()].lower()
                if re.search(r"(fy|p\.|pp\.|page\s*|sec\s*|pol-|lim-|m-)$", start_ctx):
                    continue
                if m.group(1) in ("2023", "2024", "2025", "2026", "2027") and not m.group(2):
                    continue
                val_dec, uk = _normalize_number_to_cr(m.group(1), m.group(2))
                raw_nums.append((val_dec, uk, m.group(0).strip()))

            if not raw_nums:
                continue

            if matched_metrics:
                primary_metric = matched_metrics[0]
                entries = evidence_index.get(primary_metric, [])
                if not entries:
                    violations.append({
                        "code": "UNGROUNDED_METRIC_ENTITY",
                        "metric": primary_metric,
                        "clause": clause,
                        "sentence": sent,
                    })
                    sent_bad = True
                    break

                scoped_entries = entries
                if periods:
                    p_matches = [e for e in entries if _normalize_period(e.get("period")) in periods]
                    if p_matches:
                        scoped_entries = p_matches
                    else:
                        violations.append({
                            "code": "PERIOD_MISMATCH",
                            "metric": primary_metric,
                            "periods_claimed": periods,
                            "clause": clause,
                            "sentence": sent,
                        })
                        sent_bad = True
                        break

                allowed_vals = [
                    Decimal(str(e["value_cr"] if e.get("value_cr") is not None else e["value"]))
                    for e in scoped_entries
                    if (e.get("value_cr") is not None or e.get("value") is not None)
                ]

                for val_dec, uk, raw_tok in raw_nums:
                    if not _value_matches_allowed(val_dec, uk, allowed_vals):
                        violations.append({
                            "code": "ENTITY_VALUE_MISMATCH",
                            "metric": primary_metric,
                            "claimed": raw_tok,
                            "allowed": [str(a) for a in allowed_vals],
                            "clause": clause,
                            "sentence": sent,
                        })
                        sent_bad = True
                        break

                if not sent_bad:
                    dirs = {str(e.get("direction") or "").upper() for e in scoped_entries if e.get("direction")}
                    if "DECREASE" in dirs and UP_WORDS.search(clause):
                        violations.append({"code": "DIRECTION_MISMATCH", "metric": primary_metric, "clause": clause, "sentence": sent})
                        sent_bad = True
                    elif "INCREASE" in dirs and DOWN_WORDS.search(clause):
                        violations.append({"code": "DIRECTION_MISMATCH", "metric": primary_metric, "clause": clause, "sentence": sent})
                        sent_bad = True
            else:
                for val_dec, uk, raw_tok in raw_nums:
                    if all_evidence_vals and not _value_matches_allowed(val_dec, uk, all_evidence_vals):
                        violations.append({
                            "code": "UNGROUNDED_NUMERIC_CLAIM",
                            "claimed": raw_tok,
                            "clause": clause,
                            "sentence": sent,
                        })
                        sent_bad = True
                        break

            if sent_bad:
                break

        if not sent_bad:
            verified_sentences.append(sent)

    return {
        "verified_text": " ".join(verified_sentences).strip(),
        "passed": len(violations) == 0,
        "stripped_count": len(violations),
        "violations": violations,
    }


def build_evidence_index_for_deal(
    conn: sqlite3.Connection,
    deal_id: str,
    version: Optional[str] = None,
) -> Tuple[Dict[str, List[dict]], Dict[str, bool]]:
    """
    Builds the structured entity-bound evidence index and verified_flags
    from canonical_resolver.resolve_deal_facts() + calculated_metrics + policy_evaluations.
    """
    facts = resolve_deal_facts(conn, deal_id, version=version)
    ev: Dict[str, List[dict]] = {}

    for (_fn, _per, _b), f in facts.items():
        claim_key = FIELD_TO_CLAIM_KEY.get(f.field_name)
        if not claim_key or f.normalized_cr is None:
            continue
        ev.setdefault(claim_key, []).append(
            {
                "period": f.period,
                "value_cr": f.normalized_cr,
                "unit": "CR",
                "basis": f.reporting_basis,
            }
        )

    # Also include calculated_metrics (M-01..M-25)
    st_row = conn.execute("SELECT current_version, overall_policy_status FROM deal_state WHERE deal_id=?", (deal_id,)).fetchone()
    ver = version or (st_row["current_version"] if st_row else "v1.0")
    for r in conn.execute("SELECT metric_code, metric_name, result_decimal, display_value FROM calculated_metrics WHERE deal_id=? AND version=?", (deal_id, ver)).fetchall():
        code = r["metric_code"]
        val_s = r["result_decimal"]
        if val_s is None:
            continue
        try:
            dval = Decimal(str(val_s))
        except InvalidOperation:
            continue
        target_key = None
        if code == "M-01":
            target_key = "MARKET_CAP"
        elif code == "M-02":
            target_key = "ISSUE_SIZE"
        elif code == "M-03":
            target_key = "REVENUE"
        elif code == "M-05":
            target_key = "EBITDA_MARGIN"
        elif code in ("M-06", "M-07"):
            target_key = "PAT_MARGIN"
        if target_key:
            ev.setdefault(target_key, []).append({"period": "FY26", "value_cr": dval, "unit": "CR"})

    # Verified flags (never assume clean litigation/defaults unless explicitly verified)
    pol_row = conn.execute(
        "SELECT overall_status, rules_json FROM policy_evaluations WHERE deal_id=? AND version=? ORDER BY id DESC LIMIT 1",
        (deal_id, ver),
    ).fetchone()
    litigation_ok = False
    policy_clear = False
    if pol_row:
        policy_clear = str(pol_row["overall_status"]).upper() == "PASS"
    elif st_row:
        policy_clear = str(st_row["overall_policy_status"]).upper() == "PASS"

    # Check if POL-09 is explicitly PASS in compliance_tests
    pol09 = conn.execute(
        "SELECT status FROM compliance_tests WHERE deal_id=? AND version=? AND rule_id='POL-09'",
        (deal_id, ver),
    ).fetchone()
    if pol09 and str(pol09["status"]).upper() == "PASS":
        litigation_ok = True

    flags = {
        "LITIGATION_STATUS": litigation_ok,
        "DEFAULT_STATUS": False,
        "REGULATORY_STATUS": False,
        "TOTAL_DEBT_ZERO": False,
        "POLICY_CLEAR": policy_clear,
    }
    return ev, flags

from __future__ import annotations

import re
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml

from backend.bank_desk import get_bank_desk_snapshot

ROOT = Path(__file__).resolve().parent.parent
POLICY_YAML = ROOT / "config" / "policy_rules.yaml"

ALLOWED_PASS_OUTLOOKS = {"STABLE", "POSITIVE"}
FAIL_OUTLOOKS = {
    "NEGATIVE",
    "WATCH NEGATIVE",
    "CREDIT WATCH WITH NEGATIVE IMPLICATIONS",
    "DEVELOPING",
    "WATCH DEVELOPING",
}

RATING_ORDER = [
    "D", "C", "CC", "CCC-", "CCC", "CCC+",
    "B-", "B", "B+", "BB-", "BB", "BB+",
    "BBB-", "BBB", "BBB+", "A-", "A", "A+",
    "AA-", "AA", "AA+", "AAA",
]


def _d(val: Any, default: str = "0") -> Decimal:
    try:
        s = str(val if val is not None and str(val).strip() != "" else default).replace(",", "").strip()
        return Decimal(s)
    except Exception:
        return Decimal(default)


def _q2(val: Decimal) -> str:
    return str(val.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _q4(val: Decimal) -> str:
    return str(val.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP))


def _rating_rank(rating_text: str) -> int:
    up = str(rating_text or "").upper()
    for grade in sorted(RATING_ORDER, key=len, reverse=True):
        if re.search(rf"(?<![A-Z]){re.escape(grade)}(?![A-Z+-])", up):
            return RATING_ORDER.index(grade)
    return -1


def parse_structured_credit_rating(raw_rating: Any) -> Dict[str, Any]:
    """
    Parses a rating string or structured dict into:
      {rating_grade, rating_outlook, rating_agency, rating_date, raw}
    Rejects Negative / Watch Developing outlooks independently of grade rank.
    """
    if isinstance(raw_rating, dict):
        grade = str(raw_rating.get("rating_grade") or "").strip().upper()
        outlook = str(raw_rating.get("rating_outlook") or "").strip().upper()
        agency = str(raw_rating.get("rating_agency") or "UNKNOWN").strip()
        rdate = str(raw_rating.get("rating_date") or "").strip()
        return {
            "rating_grade": grade,
            "rating_outlook": outlook or "MISSING",
            "rating_agency": agency,
            "rating_date": rdate,
            "raw": f"{agency} {grade}/{outlook}".strip(),
        }

    s = str(raw_rating or "").strip()
    if not s or s.upper() in ("NOT UPLOADED", "N/A", "NONE", "UNKNOWN"):
        return {
            "rating_grade": "",
            "rating_outlook": "MISSING",
            "rating_agency": "",
            "rating_date": "",
            "raw": "",
        }

    agency = "UNKNOWN"
    for ag in ("CRISIL", "ICRA", "CARE", "IND-RA", "INDIA RATINGS", "ACUITE", "BRICKWORK", "INFOMERICS"):
        if re.search(rf"\b{re.escape(ag)}\b", s, re.I):
            agency = ag
            break

    grade = ""
    if m := re.search(r"(?<![A-Z])(AAA|AA\+|AA-|AA|A\+|A-|A|BBB\+|BBB-|BBB|BB\+|BB-|BB|B\+|B-|B|C|D)(?![A-Z+-])", s.upper()):
        grade = m.group(1)

    outlook = "MISSING"
    if m := re.search(r"(WATCH\s+NEGATIVE|WATCH\s+DEVELOPING|NEGATIVE|STABLE|POSITIVE|DEVELOPING)", s.upper()):
        outlook = re.sub(r"\s+", " ", m.group(1))

    return {
        "rating_grade": grade,
        "rating_outlook": outlook,
        "rating_agency": agency,
        "rating_date": "",
        "raw": s,
    }


def load_policy_config() -> Dict[str, Any]:
    return yaml.safe_load(POLICY_YAML.read_text(encoding="utf-8"))


def compute_net_offer_size(
    ofs_shares: int,
    fresh_shares: int,
    cap_price: Decimal,
    floor_price: Decimal,
    employee_shares: int = 0,
    employee_discount: Decimal = Decimal("0"),
) -> Dict[str, str]:
    """Reconciles Gross OFS/Offer Size vs. Employee-Discount-Adjusted Net Issue Size (INR Cr)."""
    tot_shares = Decimal(ofs_shares + fresh_shares)
    emp_disc_cr = (Decimal(employee_shares) * employee_discount) / Decimal("1e7")
    gross_cap_cr = (tot_shares * cap_price) / Decimal("1e7")
    net_cap_cr = gross_cap_cr - emp_disc_cr
    gross_floor_cr = (tot_shares * floor_price) / Decimal("1e7")
    net_floor_cr = gross_floor_cr - emp_disc_cr
    return {
        "gross_cap_cr": _q2(gross_cap_cr),
        "net_cap_cr": _q2(net_cap_cr),
        "gross_floor_cr": _q2(gross_floor_cr),
        "net_floor_cr": _q2(net_floor_cr),
        "employee_discount_cr": _q4(emp_disc_cr),
    }


def compute_treasury_working(
    proposed_bid_cr: Optional[Decimal],
    cap_price: Optional[Decimal],
    lot_size: Optional[int] = None,
    max_qib_shares: int = 0,
    expected_oversub_x: Optional[Decimal] = None,
    treps_rate_pct: Decimal = Decimal("6.50"),
    fd_7d_rate_pct: Decimal = Decimal("5.50"),
    fd_share_pct: Decimal = Decimal("90.0"),
    money_blocked_days: int = 3,
    ca_days: int = 2,
    gmp_inr: Optional[Decimal] = None,
    gmp_source: str = "InvestorGain / Market Desk (Unregulated Indicator — Non-Reliance Caveat)",
    gmp_timestamp: str = "",
) -> Dict[str, Any]:
    """
    Fail-closed AU Treasury Dual-Track Bid & Funding Engine.
    NEVER substitutes Tonbo defaults (₹700, 25x, 85,12,014 sh) or clamps <=0 prices to ₹1.
    """
    errors: List[str] = []
    if proposed_bid_cr is None or proposed_bid_cr <= 0:
        errors.append("proposed_bid_cr must be a positive Decimal (no silent default).")
    if cap_price is None or cap_price <= 0:
        errors.append("cap_price must be a positive Decimal (no silent ₹1 or ₹700 fallback).")
    if lot_size is None or int(lot_size) <= 0:
        errors.append("lot_size must be a positive integer.")
    if expected_oversub_x is None or expected_oversub_x <= 0:
        errors.append("expected_oversub_x must be positive (no silent 25x fallback).")

    if errors:
        status = (
            "MISSING_INPUT"
            if any(x is None for x in (proposed_bid_cr, cap_price, lot_size, expected_oversub_x))
            else "INVALID_INPUT"
        )
        return {
            "input_status": status,
            "validation_errors": errors,
            "lot_size": int(lot_size or 0),
            "snapped_lots": 0,
            "snapped_shares": 0,
            "max_qib_shares": int(max_qib_shares or 0),
            "within_max_qib_cap": None,
            "application_bid_cr": "MISSING_INPUT",
            "application_bid_exact_cr": "0.00",
            "money_blocked_days": money_blocked_days,
            "treps_rate_pct": _q2(treps_rate_pct),
            "fd_7d_rate_pct": _q2(fd_7d_rate_pct),
            "funding_spread_pct": _q2(treps_rate_pct - fd_7d_rate_pct),
            "fd_placement_cr": "0.00",
            "current_account_cr": "0.00",
            "cost_of_funds_cr": "0.0000",
            "cost_of_funds_lakhs": "0.00",
            "total_outlay_cr": "0.00",
            "expected_oversub_x": str(expected_oversub_x) if expected_oversub_x is not None else "MISSING_INPUT",
            "expected_allotment_shares": 0,
            "expected_allotment_cr": "MISSING_INPUT",
            "expected_allotment_50x_cr": "MISSING_INPUT",
            "stop_loss_per_share": "MISSING_INPUT",
            "stop_loss_trigger_price": "MISSING_INPUT",
            "mat_80pct_trigger_price": "MISSING_INPUT",
            "gmp_inr": None,
            "gmp_premium_pct": None,
            "gmp_source": None,
            "gmp_timestamp": None,
            "gmp_caveat": None,
            "pro_rata_matrix": [],
        }

    assert proposed_bid_cr is not None and cap_price is not None and lot_size is not None and expected_oversub_x is not None
    lot = int(lot_size)
    raw_shares = int((proposed_bid_cr * Decimal("1e7")) // cap_price)
    capped_shares = min(raw_shares, max_qib_shares) if max_qib_shares > 0 else raw_shares
    snapped_lots = capped_shares // lot
    snapped_shares = snapped_lots * lot
    exact_bid_cr = (Decimal(snapped_shares) * cap_price) / Decimal("1e7")

    spread_dec = (treps_rate_pct - fd_7d_rate_pct) / Decimal("100")
    treps_dec = treps_rate_pct / Decimal("100")
    fd_frac = fd_share_pct / Decimal("100")
    ca_frac = Decimal("1") - fd_frac

    fd_amt_cr = exact_bid_cr * fd_frac
    ca_amt_cr = exact_bid_cr * ca_frac
    fd_cost_cr = fd_amt_cr * spread_dec * Decimal(money_blocked_days) / Decimal("365")
    ca_cost_cr = ca_amt_cr * treps_dec * Decimal(ca_days) / Decimal("365")
    total_cof_cr = fd_cost_cr + ca_cost_cr
    total_outlay_cr = exact_bid_cr + total_cof_cr

    exp_mult = expected_oversub_x
    exp_allot_shares = Decimal(snapped_shares) / exp_mult
    exp_allot_cr = (exp_allot_shares * cap_price) / Decimal("1e7")
    exp_allot_50x_cr = ((Decimal(snapped_shares) / Decimal("50")) * cap_price) / Decimal("1e7")

    matrix: List[Dict[str, Any]] = []
    for mult in (25, 50, 75, 100, 150, 200):
        m_dec = Decimal(mult)
        a_sh = Decimal(snapped_shares) / m_dec
        a_cr = (a_sh * cap_price) / Decimal("1e7")
        row: Dict[str, Any] = {
            "oversub_x": mult,
            "allot_shares": int(a_sh.quantize(Decimal("1"), rounding=ROUND_HALF_UP)),
            "allot_cr": float(a_cr.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
            "cost_of_funds_cr": float(total_cof_cr.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)),
        }
        if gmp_inr is not None and gmp_inr > 0:
            gross_gain = (a_sh * gmp_inr) / Decimal("1e7")
            net_gain = gross_gain - total_cof_cr
            ann_ret = (
                (net_gain / (total_outlay_cr * (Decimal(money_blocked_days) / Decimal("365")))) * Decimal("100")
                if total_outlay_cr > 0
                else Decimal("0")
            )
            row["gross_gain_cr"] = float(gross_gain.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
            row["net_gain_cr"] = float(net_gain.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
            row["annualized_return_pct"] = float(ann_ret.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))
        else:
            row["gross_gain_cr"] = None
            row["net_gain_cr"] = None
            row["annualized_return_pct"] = None
        matrix.append(row)

    sl_per_share = cap_price * Decimal("0.05")
    sl_trigger = cap_price - sl_per_share
    mat_price = cap_price - (sl_per_share * Decimal("0.80"))

    return {
        "input_status": "VALID",
        "validation_errors": [],
        "lot_size": lot,
        "snapped_lots": snapped_lots,
        "snapped_shares": snapped_shares,
        "max_qib_shares": max_qib_shares,
        "within_max_qib_cap": snapped_shares <= max_qib_shares if max_qib_shares > 0 else None,
        "application_bid_cr": _q2(exact_bid_cr),
        "application_bid_exact_cr": _q4(exact_bid_cr),
        "money_blocked_days": money_blocked_days,
        "treps_rate_pct": _q2(treps_rate_pct),
        "fd_7d_rate_pct": _q2(fd_7d_rate_pct),
        "funding_spread_pct": _q2(treps_rate_pct - fd_7d_rate_pct),
        "fd_placement_cr": _q2(fd_amt_cr),
        "current_account_cr": _q2(ca_amt_cr),
        "cost_of_funds_cr": _q4(total_cof_cr),
        "cost_of_funds_lakhs": _q2(total_cof_cr * Decimal("100")),
        "total_outlay_cr": _q4(total_outlay_cr),
        "expected_oversub_x": _q2(exp_mult),
        "expected_allotment_shares": int(exp_allot_shares.quantize(Decimal("1"), rounding=ROUND_HALF_UP)),
        "expected_allotment_cr": _q2(exp_allot_cr),
        "expected_allotment_50x_cr": _q2(exp_allot_50x_cr),
        "stop_loss_per_share": _q2(sl_per_share),
        "stop_loss_trigger_price": _q2(sl_trigger),
        "mat_80pct_trigger_price": _q2(mat_price),
        "gmp_inr": _q2(gmp_inr) if gmp_inr is not None and gmp_inr > 0 else None,
        "gmp_premium_pct": _q2((gmp_inr / cap_price) * Decimal("100")) if gmp_inr is not None and gmp_inr > 0 else None,
        "gmp_source": gmp_source if gmp_inr is not None and gmp_inr > 0 else None,
        "gmp_timestamp": gmp_timestamp or None,
        "gmp_caveat": "UNREGULATED INDICATOR — NON-RELIANCE CAVEAT (Indicative only; excluded from policy pass/fail)"
        if gmp_inr is not None and gmp_inr > 0
        else None,
        "pro_rata_matrix": matrix,
    }


def evaluate_au_policy_suite(
    profile: str = "MAINBOARD",
    bank_mode: str = "AU_SFB",
    deal_inputs: Optional[Dict[str, Any]] = None,
    treasury: Optional[Dict[str, Any]] = None,
    is_auditor_readonly: bool = False,
    *,
    issuer_inputs: Optional[Dict[str, Any]] = None,
    bid_cr: Optional[Decimal] = None,
    oversub_x: Optional[Decimal] = None,
) -> Dict[str, Any]:
    """
    Evaluates AU Bank's complete Policy-as-Code suite from config/policy_rules.yaml:
      - MAINBOARD: 7 Mandatory + 5 Qualitative + 7 Exposure Limits (+ POL-UB-01 in Universal Bank mode)
      - SME      : 6 Mandatory SME Rules + Exposure Limits
    Separates Application Amount (subscription caps) from Expected Allotment (concentration & equity caps).
    """
    if deal_inputs is None:
        deal_inputs = dict(issuer_inputs or {})
        if "mcap_cap_cr" not in deal_inputs and "post_issue_mcap_cr" in deal_inputs:
            deal_inputs["mcap_cap_cr"] = deal_inputs["post_issue_mcap_cr"]
        if "credit_rating" not in deal_inputs and deal_inputs.get("rating_grade"):
            deal_inputs["credit_rating"] = f"{deal_inputs.get('rating_grade')} / {deal_inputs.get('rating_outlook', 'Stable')}".strip()
        if "profitable_years" not in deal_inputs and deal_inputs.get("profitable_3yrs") is True:
            deal_inputs["profitable_years"] = 3

    if treasury is None:
        treasury = compute_treasury_working(
            proposed_bid_cr=bid_cr,
            cap_price=_d(deal_inputs.get("cap_price"), "0"),
            lot_size=int(_d(deal_inputs.get("lot_size"), "0")),
            expected_oversub_x=oversub_x,
        )

    cfg = load_policy_config()
    cap_base = cfg["bank_capital_baseline"]
    prof_key = "SME" if str(profile).upper() == "SME" else "MAINBOARD"

    desk = get_bank_desk_snapshot(exclude_deal_id=deal_inputs.get("deal_id"))
    desk_cap = desk["capital_base"]
    desk_exp = desk["active_exposures_cr"]
    desk_gov = desk["policy_governance"]
    policy_verified = bool(desk_gov.get("policy_verified_by_human"))
    rule_version = str(desk_gov.get("policy_version") or cfg.get("policy_version") or "AU_INVESTMENT_POLICY_2026_REV1")
    effective_date = str(cfg.get("effective_date") or "2026-04-01")

    paid_up_res = _d(deal_inputs.get("paid_up_reserves_cr"), desk_cap["paid_up_cap_reserves_cr"])
    net_worth = _d(deal_inputs.get("net_worth_cr"), desk_cap["net_worth_cr"])
    cap_funds = _d(deal_inputs.get("capital_funds_cr"), desk_cap["capital_funds_cr"])
    cme_sep = _d(deal_inputs.get("existing_cme_sep_cr"), desk_cap["sep_cme_existing_cr"])
    exist_eq = _d(deal_inputs.get("existing_equity_cr"), desk_exp["existing_equity"])
    exist_mb = _d(deal_inputs.get("existing_mb_ipo_pipeline_cr"), desk_exp["mainboard_pipeline"])
    exist_sme = _d(deal_inputs.get("existing_sme_ipo_pipeline_cr"), desk_exp.get("sme_pipeline", "0"))
    tot_tent = exist_eq + exist_mb + exist_sme

    treas_valid = treasury.get("input_status", "VALID") == "VALID"
    app_cr = _d(treasury.get("application_bid_cr")) if treas_valid else Decimal("0")
    allot_cr = _d(treasury.get("expected_allotment_cr")) if treas_valid else Decimal("0")
    allot_sh = Decimal(treasury.get("expected_allotment_shares") or 0) if treas_valid else Decimal("0")

    post_shares = _d(deal_inputs.get("post_issue_shares"), "0")
    cap_p = _d(deal_inputs.get("cap_price"), "0")
    face_value = _d(deal_inputs.get("face_value"), "2")
    mcap_cr = _d(deal_inputs.get("mcap_cap_cr"), "0")

    raw_verified_float = deal_inputs.get("verified_free_float_pct")
    raw_pub_sh = deal_inputs.get("post_issue_public_shareholding_pct")
    raw_gross_off = deal_inputs.get("gross_offer_pct")
    raw_public_ff = raw_verified_float
    float_fallback_note = ""
    if raw_public_ff in (None, "", "MISSING_INPUT"):
        raw_public_ff = raw_pub_sh if raw_pub_sh not in (None, "", "MISSING_INPUT") else deal_inputs.get("post_issue_public_float_pct")
        if raw_public_ff in (None, "", "MISSING_INPUT"):
            raw_public_ff = raw_gross_off if raw_gross_off not in (None, "", "MISSING_INPUT") else deal_inputs.get("free_float_pct")
        if raw_public_ff not in (None, "", "MISSING_INPUT"):
            float_fallback_note = "PROXY_ONLY (free float excluding locked shares is not verified)"
    public_ff_pct = _d(raw_public_ff, "0") if raw_public_ff not in (None, "", "MISSING_INPUT") else None
    gross_offer_pct = _d(raw_gross_off, "0") if raw_gross_off not in (None, "", "MISSING_INPUT") else None

    raw_ex_anchor_ff = deal_inputs.get("ex_anchor_tradable_float_pct") or deal_inputs.get("ex_anchor_float_pct")
    ex_anchor_ff_pct = _d(raw_ex_anchor_ff, "0") if raw_ex_anchor_ff not in (None, "", "MISSING_INPUT") else None

    profitability_missing = deal_inputs.get("profitable_years") is None
    profitable_years = int(deal_inputs.get("profitable_years") or 0)
    accounting_basis_note = str(deal_inputs.get("accounting_basis_note") or "").strip()
    mixed_basis_flag = bool(deal_inputs.get("mixed_reporting_basis")) or (
        "standalone" in accounting_basis_note.lower() and "consolidated" in accounting_basis_note.lower()
    )
    rating_input = deal_inputs.get("credit_rating")
    parsed_rating = parse_structured_credit_rating(rating_input)
    track_years = int(deal_inputs.get("track_record_years") or 0)
    has_material_litigation = bool(deal_inputs.get("has_material_litigation", False))
    litigation_note = str(deal_inputs.get("litigation_note", ""))
    minor_stat_delay = bool(deal_inputs.get("minor_statutory_delay", False))
    bid_route = str(deal_inputs.get("bid_route", "QIB_NON_ANCHOR")).upper()
    sl_waiver = bool(deal_inputs.get("stop_loss_waiver", False))
    is_financial_inst = bool(deal_inputs.get("is_financial_institution", False))

    raw_exist_bank_sh = deal_inputs.get("existing_bank_shares")
    if raw_exist_bank_sh in (None, "", "MISSING_INPUT"):
        existing_bank_shares: Optional[Decimal] = None
    else:
        existing_bank_shares = _d(raw_exist_bank_sh, "0")

    raw_group_exposure = deal_inputs.get("existing_sector_group_exposure_cr")
    existing_sector_group_exposure_cr = _d(raw_group_exposure) if raw_group_exposure not in (None, "", "MISSING_INPUT") else None
    total_bank_shares = (existing_bank_shares + allot_sh) if existing_bank_shares is not None else allot_sh
    bank_hold_pct = (total_bank_shares / post_shares * Decimal("100")) if post_shares > 0 else Decimal("0")
    allot_fv_cr = (allot_sh * face_value) / Decimal("1e7")
    investee_paidup_cr = (post_shares * face_value) / Decimal("1e7")

    rules: List[Dict[str, Any]] = []

    def add_rule(
        rid: str,
        group: str,
        name: str,
        clause: str,
        threshold: str,
        actual: str,
        headroom: str,
        status: str,
        note: str = "",
        required_inputs: Optional[List[str]] = None,
    ):
        redacted = is_auditor_readonly and group == "EXPOSURE_LIMIT"
        act_out = "[REDACTED]" if redacted else actual
        head_out = "[REDACTED]" if redacted else headroom
        rules.append({
            "rule_id": rid,
            "rule_version": rule_version,
            "effective_date": effective_date,
            "group": group,
            "rule_name": name,
            "clause": clause,
            "policy_clause": clause,
            "threshold_expr": threshold,
            "required_inputs": required_inputs or [],
            "actual": act_out,
            "actual_value": act_out,
            "headroom": head_out,
            "headroom_value": head_out,
            "status": status,
            "provisional_flag": not policy_verified,
            "note": note,
        })

    if prof_key == "MAINBOARD":
        # 1-7 Mandatory AU Mainboard Checks
        grade = parsed_rating["rating_grade"]
        outlook = parsed_rating["rating_outlook"]
        if not grade:
            pol01_status, pol01_actual, pol01_headroom = "MANUAL_REVIEW", "NOT UPLOADED", "Pending Rating Letter"
        else:
            notches = _rating_rank(grade) - _rating_rank("BBB-")
            if notches < 0:
                pol01_status = "FAIL"
                pol01_headroom = f"{notches} notches (below BBB-)"
            elif outlook in FAIL_OUTLOOKS:
                pol01_status = "FAIL"
                pol01_headroom = f"+{notches} notches grade, FAIL outlook ({outlook})"
            elif outlook not in ALLOWED_PASS_OUTLOOKS:
                pol01_status = "MANUAL_REVIEW"
                pol01_headroom = f"+{notches} notches grade; outlook unverified ({outlook})"
            else:
                pol01_status = "PASS"
                pol01_headroom = f"+{notches} notches ({outlook})"
            agency = str(parsed_rating.get("rating_agency") or "").strip()
            if agency.upper() in ("", "UNKNOWN", "UNSPECIFIED", "N/A"):
                agency = ""
            pol01_actual = f"{agency} {grade}/{outlook}".strip()
        add_rule(
            "POL-01",
            "MANDATORY",
            "Minimum Long-Term Credit Rating",
            "Sec vi (p.40)",
            ">= BBB- Stable",
            pol01_actual,
            pol01_headroom,
            pol01_status,
            required_inputs=["credit_rating"],
        )

        m_status = "MANUAL_REVIEW" if mcap_cr <= 0 else ("PASS" if mcap_cr >= Decimal("2000") else "FAIL")
        add_rule("POL-02", "MANDATORY", "Minimum Post-Issue Market Cap", "Sec vi (p.40)", ">= Rs 2,000.00 Cr",
                 f"Rs {_q2(mcap_cr)} Cr", f"Rs {_q2(mcap_cr - Decimal('2000'))} Cr", m_status,
                 required_inputs=["mcap_cap_cr", "post_issue_shares", "cap_price"])

        if profitability_missing:
            p_status = "MISSING_INPUT"
            p_actual = "MISSING_INPUT"
            p_head = "Three comparable years required"
            p_note = "Profitability cannot be determined from incomplete PAT data"
        elif profitable_years == 2 and deal_inputs.get("is_tech_led") is not False:
            p_status = "MANUAL_REVIEW"
            p_actual = "2/3 FYs profitable"
            p_head = "Tech-led classification required"
            p_note = "Two profitable years require confirmation of the policy's tech-led exception"
        elif profitable_years < 3:
            p_status = "FAIL"
            p_actual = f"{profitable_years}/3 FYs Profitable"
            p_head = "Loss year present"
            p_note = "Does not meet 3-year positive PAT requirement"
        elif "unverifiable" in accounting_basis_note.lower():
            p_status = "MANUAL_REVIEW"
            p_actual = f"{profitable_years}/3 FYs Profitable (Basis Unverifiable)"
            p_head = "Basis verification required"
            p_note = accounting_basis_note
        elif mixed_basis_flag:
            p_status = "PASS_WITH_BASIS_NOTE"
            p_actual = f"{profitable_years}/3 FYs Profitable ({accounting_basis_note or 'Mixed Standalone/Consolidated'})"
            p_head = "Non-comparable basis: FY24 Standalone vs Consolidated"
            p_note = "Mixed reporting basis flagged for IC comparability note"
        else:
            p_status = "PASS"
            p_actual = f"{profitable_years}/3 FYs Profitable"
            p_head = "FY24-FY26 PAT > 0 (Uniform Basis)"
            p_note = "Q1 FY27 stub loss flagged separately"
        add_rule(
            "POL-03",
            "MANDATORY",
            "Preceding 3-Year Profitability (Tech-Led: 2Y)",
            "Sec vi (p.40)",
            "3Y Profitable (Tech: 2Y)",
            p_actual,
            p_head,
            p_status,
            p_note,
            required_inputs=["profitable_years", "accounting_basis_note"],
        )

        if public_ff_pct is None:
            ff_status = "MISSING_INPUT"
            ff_actual = "MISSING_INPUT"
            ff_head = "MISSING_INPUT"
        elif float_fallback_note:
            ff_status = "MANUAL_REVIEW"
            ff_actual = f"{_q2(public_ff_pct)}% Offer Float (Ex-Anchor: {_q2(ex_anchor_ff_pct)}%)" if ex_anchor_ff_pct is not None else f"{_q2(public_ff_pct)}% Offer Float"
            ff_head = f"+{_q2(public_ff_pct - Decimal('10'))}%"
        else:
            ff_status = "PASS" if public_ff_pct >= Decimal("10") else "FAIL"
            ff_actual = f"{_q2(public_ff_pct)}% Public Float (Ex-Anchor Tradable: {_q2(ex_anchor_ff_pct)}%)" if ex_anchor_ff_pct is not None else f"{_q2(public_ff_pct)}% Public Float"
            ff_head = f"+{_q2(public_ff_pct - Decimal('10'))}%"
        ff_note = float_fallback_note or "Evaluated on post-issue public shareholding; gross offer & ex-anchor tradable float tracked separately"
        add_rule("POL-04", "MANDATORY", "Minimum Post-Issue Public Free Float", "Sec vi (p.40)", ">= 10.00% post-IPO",
                 ff_actual, ff_head, ff_status,
                 ff_note,
                 required_inputs=["verified_free_float_pct"])

        if not treas_valid or post_shares <= 0 or cap_p <= 0 or existing_bank_shares is None:
            add_rule("POL-05", "MANDATORY", "Maximum Bank Equity Holding Post-IPO", "Sec vi (p.40)", "< 1.00% post-issue",
                     "MISSING_INPUT", "MISSING_INPUT", "MISSING_INPUT")
        else:
            h_status = "PASS" if bank_hold_pct < Decimal("1.00") else "FAIL"
            one_pct_cr = (post_shares * Decimal("0.01") * cap_p) / Decimal("1e7")
            add_rule("POL-05", "MANDATORY", "Maximum Bank Equity Holding Post-IPO", "Sec vi (p.40)", "< 1.00% post-issue",
                     f"{_q2(bank_hold_pct)}% (Existing {int(existing_bank_shares):,} + Allot {int(allot_sh):,} sh)", f"Cap Rs {_q2(one_pct_cr)} Cr", h_status)

        if not treas_valid:
            add_rule("POL-06", "MANDATORY", "Industry / Group Allotment Concentration", "Sec vi (p.40)", "<= Rs 50.00 Cr allotment",
                     "MISSING_INPUT", "MISSING_INPUT", "MISSING_INPUT")
            add_rule("POL-07", "MANDATORY", "Stop-Loss (5%) & 80% MAT Governance", "Sec VI (p.46)", "5% SL + 80% MAT",
                     "MISSING_INPUT", "MISSING_INPUT", "MISSING_INPUT")
        else:
            if existing_sector_group_exposure_cr is None:
                add_rule("POL-06", "MANDATORY", "Industry / Group Allotment Concentration", "Sec vi (p.40)", "<= Rs 50.00 Cr combined",
                         "MISSING_INPUT", "MISSING_INPUT", "MISSING_INPUT")
            else:
                combined_group_exposure_cr = existing_sector_group_exposure_cr + allot_cr
                c_status = "PASS" if combined_group_exposure_cr <= Decimal("50") else "FAIL"
                add_rule("POL-06", "MANDATORY", "Industry / Group Allotment Concentration", "Sec vi (p.40)", "<= Rs 50.00 Cr combined",
                         f"Rs {_q2(combined_group_exposure_cr)} Cr (Existing Rs {_q2(existing_sector_group_exposure_cr)} + Allot Rs {_q2(allot_cr)} Cr @{treasury['expected_oversub_x']}x)",
                         f"Rs {_q2(Decimal('50') - combined_group_exposure_cr)} Cr", c_status)

            if bid_route == "ANCHOR" and not sl_waiver:
                sl_status = "CONDITIONAL"
                sl_note = "Anchor 30d/90d lock-in blocks 5% stop-loss; IC waiver required"
            else:
                sl_status = "PASS"
                sl_note = f"5% SL = Rs {treasury['stop_loss_per_share']}/sh (Trigger Rs {treasury['stop_loss_trigger_price']}; 80% MAT Rs {treasury['mat_80pct_trigger_price']})"
            add_rule("POL-07", "MANDATORY", "Stop-Loss (5%) & 80% MAT Governance", "Sec VI (p.46)", "5% SL + 80% MAT",
                     f"Rs {treasury['stop_loss_per_share']}/sh ({bid_route})", f"Trigger Rs {treasury['stop_loss_trigger_price']}", sl_status, sl_note)

        # 8-12 Qualitative & Governance Conditions (Policy p.40)
        add_rule("POL-08", "QUALITATIVE", "Operating Track Record (>= 5 Years)", "Sec vi Other (p.40)", ">= 5 years",
                 f"{track_years} years" if track_years else "Verify RHP", f"+{max(0, track_years - 5)} yrs",
                 "PASS" if track_years >= 5 else "MANUAL_REVIEW")

        add_rule("POL-09", "QUALITATIVE", "No Material Legal Cases (Economic / Civil)", "Sec vi Other (p.40)", "Zero material cases",
                 "Material Civil Suit Flagged" if has_material_litigation else "Evidence requires review",
                 "IC Deviation / Review" if has_material_litigation else "Manual verification required",
                 "MANUAL_REVIEW", litigation_note)

        add_rule("POL-10", "QUALITATIVE", "Zero Obligation Defaults (Last 5 Years)", "Sec vi Other (p.40)", "Zero defaults (5Y)",
                 "Minor PF/TDS Delay Flagged" if minor_stat_delay else "Default history not independently verified",
                 "Monitor Statutory Dues" if minor_stat_delay else "Manual verification required",
                 "MANUAL_REVIEW")

        add_rule("POL-LISTING", "QUALITATIVE", "Registered Indian Stock Exchange Listing", "Sec vi Other (p.40)", "BSE / NSE",
                 "Listing evidence requires review", "Manual verification required", "MANUAL_REVIEW")

        add_rule("POL-12", "QUALITATIVE", "AU Bank Conflict of Interest & RBI Defaulter Check", "Sec vi Other (p.40)", "No Conflict / Not Defaulter",
                 "Pending Internal Sign-Off", "Manual Compliance Attestation", "MANUAL_REVIEW")
    else:
        # SME IPO Rules (Policy Sec vii, p.42)
        sme_cap = net_worth * Decimal("0.015")
        add_rule("POL-SME-01", "MANDATORY", "Preceding 2-Year Profitability (SME)", "Sec vii (p.42)", ">= 2Y Profitable",
                 "MISSING_INPUT" if profitability_missing else f"{profitable_years} FYs", "SME Gate", "MISSING_INPUT" if profitability_missing else ("PASS" if profitable_years >= 2 else "FAIL"))
        add_rule("POL-SME-02", "MANDATORY", "Minimum Post-Issue Free Float (SME)", "Sec vii (p.42)", ">= 20.00%",
                 f"{_q2(public_ff_pct)}%" if public_ff_pct is not None else "MISSING_INPUT",
                 f"{_q2(public_ff_pct - Decimal('20'))}%" if public_ff_pct is not None else "MISSING_INPUT",
                 "MISSING_INPUT" if public_ff_pct is None else ("MANUAL_REVIEW" if float_fallback_note else ("PASS" if public_ff_pct >= Decimal("20") else "FAIL")))
        add_rule("POL-SME-03", "MANDATORY", "Max Bank Equity Holding (SME)", "Sec vii (p.42)", "< 5.00% post-issue",
                 f"{_q2(bank_hold_pct)}%" if (treas_valid and post_shares > 0 and existing_bank_shares is not None) else "MISSING_INPUT",
                 f"{_q2(Decimal('5') - bank_hold_pct)}%" if (treas_valid and post_shares > 0 and existing_bank_shares is not None) else "MISSING_INPUT",
                 "MISSING_INPUT" if (not treas_valid or post_shares <= 0 or existing_bank_shares is None) else ("PASS" if bank_hold_pct < Decimal("5") else "FAIL"))
        add_rule("POL-SME-04", "MANDATORY", "Internal SME IPO Limit (1.5% Net Worth)", "Sec vii (p.42)", f"<= Rs {_q2(sme_cap)} Cr",
                 f"Rs {_q2(app_cr)} Cr" if treas_valid else "MISSING_INPUT",
                 f"Rs {_q2(sme_cap - app_cr)} Cr" if treas_valid else "MISSING_INPUT",
                 "MISSING_INPUT" if not treas_valid else ("PASS" if app_cr <= sme_cap else "FAIL"))
        add_rule("POL-SME-05", "QUALITATIVE", "SME 2Y Track Record & Zero Default", "Sec vii (p.42)", ">= 2Y / Zero Default",
                 f"{track_years} yrs" if track_years else "Verify RHP", "Verify track record and default history", "MANUAL_REVIEW")
        add_rule("POL-SME-06", "MANDATORY", "SME Stop-Loss (5%) & 80% MAT", "Sec VI (p.46)", "5% SL + 80% MAT",
                 f"Rs {treasury['stop_loss_per_share']}/sh" if treas_valid else "MISSING_INPUT",
                 f"Trigger Rs {treasury['stop_loss_trigger_price']}" if treas_valid else "MISSING_INPUT",
                 ("CONDITIONAL" if bid_route == "ANCHOR" and not sl_waiver else "PASS") if treas_valid else "MISSING_INPUT")

    # Regulatory & Internal Exposure Limits (Dual-Track: Application vs. Allotment)
    if not treas_valid or post_shares <= 0:
        add_rule("LIM-01", "EXPOSURE_LIMIT", "Sec 19(2) BR Act Statutory Shareholding Cap", "Sec 8.6 (p.25) / Sec vi (p.39)",
                 "<= 30% Investee Paid-Up Capital", "MISSING_INPUT", "MISSING_INPUT", "MISSING_INPUT")
    else:
        sec19_cap_fv = min(investee_paidup_cr * Decimal("0.30"), paid_up_res * Decimal("0.30"))
        add_rule("LIM-01", "EXPOSURE_LIMIT", "Sec 19(2) BR Act Statutory Shareholding Cap", "Sec 8.6 (p.25) / Sec vi (p.39)",
                 f"<= Rs {_q2(sec19_cap_fv)} Cr FV (30%)", f"Allot FV Rs {_q4(allot_fv_cr)} Cr",
                 f"Rs {_q2(sec19_cap_fv - allot_fv_cr)} Cr FV", "PASS" if allot_fv_cr <= sec19_cap_fv else "FAIL")

    reg_agg_cap = paid_up_res * Decimal("0.40")
    reg_agg_post = cme_sep + allot_cr
    add_rule("LIM-02", "EXPOSURE_LIMIT", "Regulatory Aggregate CME (40% Cap & Reserves)", "RBI 2025 CME / Sec vi (p.39)",
             f"<= Rs {_q2(reg_agg_cap)} Cr (40%)",
             f"Rs {_q2(reg_agg_post)} Cr (Sep {cme_sep} + Allot {allot_cr})" if treas_valid else "MISSING_INPUT",
             f"Rs {_q2(reg_agg_cap - reg_agg_post)} Cr" if treas_valid else "MISSING_INPUT",
             "MISSING_INPUT" if not treas_valid else ("PASS" if reg_agg_post <= reg_agg_cap else "FAIL"))

    reg_dir_cap = paid_up_res * Decimal("0.20")
    reg_dir_avail = reg_dir_cap - tot_tent
    add_rule("LIM-03", "EXPOSURE_LIMIT", "Regulatory Direct CME (20% Cap & Reserves)", "RBI 2025 CME / Sec vi (p.39)",
             f"<= Rs {_q2(reg_dir_cap)} Cr (20%)",
             f"App Rs {_q2(app_cr)} Cr (Pipeline Rs {_q2(tot_tent)} Cr)" if treas_valid else "MISSING_INPUT",
             f"Rs {_q2(reg_dir_avail - app_cr)} Cr post-bid" if treas_valid else "MISSING_INPUT",
             "MISSING_INPUT" if not treas_valid else ("PASS" if app_cr <= reg_dir_avail else "FAIL"))

    int_mb_cap = net_worth * Decimal("0.15")
    int_mb_avail = int_mb_cap - exist_mb
    add_rule("LIM-04", "EXPOSURE_LIMIT", "Internal Total Mainboard IPO Cap (15% NW)", "Sec vi (p.40) & Sec V (p.45)",
             f"<= Rs {_q2(int_mb_cap)} Cr (15% NW)",
             f"App Rs {_q2(app_cr)} Cr (MB Pipeline Rs {_q2(exist_mb)} Cr)" if treas_valid else "MISSING_INPUT",
             f"Rs {_q2(int_mb_avail - app_cr)} Cr post-bid" if treas_valid else "MISSING_INPUT",
             "MISSING_INPUT" if not treas_valid else ("PASS" if app_cr <= int_mb_avail else "FAIL"))

    int_single_cap = net_worth * Decimal("0.10")
    add_rule("LIM-05", "EXPOSURE_LIMIT", "Internal Single-IPO Cap (10% NW)", "Sec vi (p.40)",
             f"<= Rs {_q2(int_single_cap)} Cr (10% NW)",
             f"App Rs {_q2(app_cr)} Cr" if treas_valid else "MISSING_INPUT",
             f"Rs {_q2(int_single_cap - app_cr)} Cr" if treas_valid else "MISSING_INPUT",
             "MISSING_INPUT" if not treas_valid else ("PASS" if app_cr <= int_single_cap else "FAIL"))

    sb_cap = cap_funds * Decimal("0.10")
    gb_cap = cap_funds * Decimal("0.15")
    add_rule("LIM-06", "EXPOSURE_LIMIT", "Single (10%) / Group (15%) Borrower Exposure", "RBI Prudential Norms",
             f"SB <= Rs {_q2(sb_cap)} / GB <= Rs {_q2(gb_cap)} Cr",
             f"App Rs {_q2(app_cr)} Cr" if treas_valid else "MISSING_INPUT",
             f"SB Headroom Rs {_q2(sb_cap - app_cr)} Cr" if treas_valid else "MISSING_INPUT",
             "MISSING_INPUT" if not treas_valid else ("PASS" if app_cr <= sb_cap else "FAIL"))

    add_rule("LIM-07", "EXPOSURE_LIMIT", "Cross-Holding Limit (Banks / Financial Institutions)", "RBI Cross-Holding Norms",
             "5% Investee / 10% Reg / 7.5% Internal", "Non-FI Issuer (Defence OEM)" if not is_financial_inst else "Financial Institution",
             "N.A." if not is_financial_inst else "Review", "NOT_APPLICABLE" if not is_financial_inst else "MANUAL_REVIEW")

    if str(bank_mode).upper() == "AU_UNIVERSAL_TRANSITION":
        add_rule("POL-UB-01", "EXPOSURE_LIMIT", "Universal Bank Transition CRAR & CCB Buffer", "RBI SFB-to-Universal & Sec vi (p.39)",
                 "CRAR >= Min + CCB & 2Y Net Profit", "Transition Stress Check Active",
                 "Verify Post-Bid CRAR", "CONDITIONAL")

    statuses = [r["status"] for r in rules]
    if "FAIL" in statuses:
        overall = "FAIL"
    elif "MISSING_INPUT" in statuses or desk.get("bank_desk_provenance") == "MISSING_CME_DATA":
        overall = "BLOCKED"
    elif "MANUAL_REVIEW" in statuses or "CONDITIONAL" in statuses:
        overall = "MANUAL_REVIEW"
    else:
        overall = "PASS"

    return {
        "policy_version": rule_version,
        "evaluation_inputs": {"desk": desk, "policy_config": cfg, "deal_inputs": deal_inputs, "treasury": treasury, "profile": prof_key, "bank_mode": bank_mode},
        "rule_version": rule_version,
        "policy_verified_by_human": policy_verified,
        "bank_desk_provenance": desk.get("bank_desk_provenance", "SANDBOX_SEED"),
        "desk_snapshot": desk,
        "profile": prof_key,
        "bank_mode": bank_mode,
        "overall_status": overall,
        "float_definitions": {
            "gross_offer_pct": float(gross_offer_pct.quantize(Decimal("0.01"))) if gross_offer_pct is not None else None,
            "post_issue_public_shareholding_pct": float(public_ff_pct.quantize(Decimal("0.01"))) if public_ff_pct is not None else None,
            "ex_anchor_tradable_float_pct": float(ex_anchor_ff_pct.quantize(Decimal("0.01"))) if ex_anchor_ff_pct is not None else None,
            "methodology_note": float_fallback_note or "Evaluated on post-issue public shareholding",
        },
        "governance": cfg["governance"],
        "capital_gauges": {
            "mb_15pct_cap_cr": float(int_mb_cap.quantize(Decimal("0.01"))),
            "mb_15pct_used_cr": float((exist_mb + app_cr).quantize(Decimal("0.01"))),
            "mb_15pct_headroom_cr": float((int_mb_avail - app_cr).quantize(Decimal("0.01"))),
            "mb_15pct_util_pct": float((((exist_mb + app_cr) / int_mb_cap) * Decimal("100")).quantize(Decimal("0.1"))) if int_mb_cap > 0 else 0.0,
            "dir_20pct_cap_cr": float(reg_dir_cap.quantize(Decimal("0.01"))),
            "dir_20pct_used_cr": float((tot_tent + app_cr).quantize(Decimal("0.01"))),
            "dir_20pct_headroom_cr": float((reg_dir_avail - app_cr).quantize(Decimal("0.01"))),
            "dir_20pct_util_pct": float((((tot_tent + app_cr) / reg_dir_cap) * Decimal("100")).quantize(Decimal("0.1"))) if reg_dir_cap > 0 else 0.0,
            "allot_50cr_used_cr": float(allot_cr.quantize(Decimal("0.01"))),
            "allot_50cr_util_pct": float(((allot_cr / Decimal("50")) * Decimal("100")).quantize(Decimal("0.1"))),
            "bank_1pct_used_pct": float(bank_hold_pct.quantize(Decimal("0.01"))),
        },
        "rules": rules,
    }


def load_dynamic_deal_inputs(conn: Any, deal_id: str, deal_row: Dict[str, Any], version: Optional[str] = None) -> Dict[str, Any]:
    """
    Loads lot size, employee discount, max QIB cap, credit rating, track record,
    litigation flag, and GMP strictly from canonical_resolver.resolve_deal_facts() + deal_state.
    """
    from backend.canonical_resolver import lookup_fact, resolve_deal_facts

    facts = resolve_deal_facts(conn, deal_id, version=version)

    def _fact_str(key: str) -> str:
        f = lookup_fact(facts, key, "AS_OF_OFFER")
        if not f:
            for (fn, _per, _b), cand in facts.items():
                if fn == key:
                    f = cand
                    break
        return str(f.raw_value) if f else ""

    def _int_opt(key: str) -> Optional[int]:
        raw = _fact_str(key)
        if not raw or raw.strip() in ("N/A", "MISSING_INPUT"):
            return None
        try:
            return int(Decimal(raw.replace(",", "")))
        except Exception:
            return None

    def _dec_opt(key: str) -> Optional[Decimal]:
        raw = _fact_str(key)
        if not raw or raw.strip() in ("N/A", "MISSING_INPUT"):
            return None
        try:
            return Decimal(raw.replace(",", ""))
        except Exception:
            return None

    gmp_raw = str(deal_row.get("gmp_inr") or _fact_str("GMP_INR") or "").strip()
    return {
        "lot_size": _int_opt("LOT_SIZE") or _int_opt("BID_LOT_SIZE"),
        "max_qib_shares": _int_opt("MAX_QIB_BID_SHARES") or 0,
        "employee_shares": _int_opt("EMPLOYEE_SHARES"),
        "employee_discount": _dec_opt("EMPLOYEE_DISCOUNT"),
        "cap_price": _dec_opt("CAP_PRICE"),
        "floor_price": _dec_opt("FLOOR_PRICE"),
        "post_issue_shares": _int_opt("POST_ISSUE_SHARES"),
        "credit_rating": _fact_str("CREDIT_RATING_LT") or _fact_str("CREDIT_RATING"),
        "track_record_years": _int_opt("TRACK_RECORD_YEARS"),
        "has_material_litigation": bool(_fact_str("MATERIAL_CIVIL_LITIGATION")),
        "litigation_note": _fact_str("MATERIAL_CIVIL_LITIGATION"),
        "minor_statutory_delay": bool(_fact_str("MINOR_STATUTORY_DUES_DELAY")),
        "gmp_inr": Decimal(gmp_raw) if gmp_raw else None,
        "gmp_source": str(deal_row.get("gmp_source") or "Approved Public Snapshot"),
        "gmp_timestamp": str(deal_row.get("gmp_timestamp") or ""),
        "contingent_liabilities_bg_mn": _fact_str("CONTINGENT_LIABILITIES_BG_MN") or None,
        "accounting_basis_note": _fact_str("ACCOUNTING_BASIS_NOTE") or None,
    }

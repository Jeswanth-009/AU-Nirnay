from __future__ import annotations

import re
import sqlite3
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import yaml

from backend.au_treasury_engine import (
    compute_treasury_working,
    evaluate_au_policy_suite,
    parse_structured_credit_rating,
)

# Credit rating ordinal scale (higher = stronger investment grade)
RATING_ORDER: List[str] = [
    "D", "C", "CC", "CCC-", "CCC", "CCC+",
    "B-", "B", "B+", "BB-", "BB", "BB+",
    "BBB-", "BBB", "BBB+", "A-", "A", "A+",
    "AA-", "AA", "AA+", "AAA",
]


def _rating_rank(raw: Optional[str]) -> Optional[int]:
    if not raw:
        return None
    m = re.search(r"\b(AAA|AA[+-]?|A[+-]?|BBB[+-]?|BB[+-]?|B[+-]?|CCC[+-]?|CC|C|D)\b", raw.upper())
    if not m:
        return None
    grade = m.group(1)
    return RATING_ORDER.index(grade) if grade in RATING_ORDER else None


def _extract_first_decimal(text: str) -> Optional[Decimal]:
    m = re.search(r"(\d[\d,]*(?:\.\d+)?)", str(text or ""))
    if not m:
        return None
    try:
        return Decimal(m.group(1).replace(",", ""))
    except InvalidOperation:
        return None


def _get_live_dec(live: Dict[Tuple[str, str], Dict[str, Any]], key: str, period: str = "AS_OF_CME") -> Optional[Decimal]:
    rec = live.get((key, period))
    if not rec:
        return None
    try:
        return Decimal(str(rec["raw_value"]).replace(",", ""))
    except InvalidOperation:
        return None


def load_profile_config(config_dir: Path, profile_name: str) -> Dict[str, Any]:
    prof_path = config_dir / "profiles.yaml"
    key = (profile_name or "MAINBOARD").upper()
    if not prof_path.exists():
        return {"profile": key, "label": key, "market_maker_required": key == "SME", "min_market_maker_pct": 5.0 if key == "SME" else 0.0, "min_lot_application_inr": 200000 if key == "SME" else 15000, "ic_note_disclosures": []}
    data = yaml.safe_load(prof_path.read_text(encoding="utf-8")) or {}
    profs = data.get("profiles", {})
    chosen = dict(profs.get(key, profs.get("MAINBOARD", {})))
    chosen["profile"] = key
    return chosen


def evaluate_policy_rules(
    conn: sqlite3.Connection,
    deal_id: str,
    policy_yaml_path: Path,
    live_fields: Dict[Tuple[str, str], Dict[str, Any]],
    deal_state: Dict[str, Any],
    metrics_ctx: Dict[str, Any],
    critical_missing: List[str],
) -> Dict[str, Any]:
    """
    Dynamically executes all 11 rules from config/policy_rules.yaml against:
      - Live extracted/overridden deal metrics (Market Cap, PAT 3-Yr, Free Float, Credit Rating)
      - Screen 3 OCR-confirmed policy overrides (unlocks policy_verified automatically)
      - Uploaded CME Summary / Pillar 3 balances (Tier 1 Capital, Aggregate/Direct/Sector/Issuer/YTD CME)
      - Live Proposed Bid simulator inputs (proposed_bid_cr, bid_price, bid_route, stop_loss_waiver)
    """
    cfg = yaml.safe_load(policy_yaml_path.read_text(encoding="utf-8")) or {}
    meta = cfg.get("policy_metadata", {})
    thr = dict(cfg.get("thresholds", {}))
    clauses = cfg.get("clauses", {})

    profile_cfg = load_profile_config(policy_yaml_path.parent, str(deal_state.get("profile") or "MAINBOARD"))
    is_sme = profile_cfg["profile"] == "SME"
    bank_mode = str(deal_state.get("bank_mode") or "AU_SFB").upper()
    if bank_mode not in ("AU_SFB", "AU_UNIVERSAL_TRANSITION"):
        bank_mode = "AU_SFB"
    is_universal = bank_mode == "AU_UNIVERSAL_TRANSITION"
    bank_label = "Universal Bank Transition" if is_universal else "SFB"
    if is_sme and "min_post_issue_mcap_cr" in profile_cfg:
        thr["min_post_issue_mcap_cr"] = float(profile_cfg["min_post_issue_mcap_cr"])

    # 1. Check Screen 3 OCR policy verifications (automatically unlocks policy_verified & applies edited thresholds)
    ocr_pol_rows = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM ocr_review_items WHERE deal_id=? AND (item_id LIKE 'OCR-POL-%' OR item_id LIKE '%-POL-%')",
            (deal_id,),
        ).fetchall()
    ]
    all_ocr_pol_verified = bool(ocr_pol_rows) and all(
        r["validation_status"] in ("HUMAN_VERIFIED", "REJECTED_REENTERED") for r in ocr_pol_rows
    )
    policy_verified = bool(meta.get("policy_verified_by_human")) or all_ocr_pol_verified

    for r in ocr_pol_rows:
        if r["validation_status"] in ("HUMAN_VERIFIED", "REJECTED_REENTERED"):
            num = _extract_first_decimal(r["extracted_value"])
            if num is None:
                continue
            if "POL-06" in r["item_id"]:
                thr["max_bank_holding_pct"] = float(num)
            elif "POL-07" in r["item_id"]:
                thr["max_sector_exposure_cr"] = float(num)
            elif "POL-11" in r["item_id"]:
                thr["stop_loss_pct"] = float(num)

    # 2. Load live CME balances (from uploaded CME_SUMMARY CSV/XLSX/Pillar 3 PDF or human overrides)
    tier1_cr = _get_live_dec(live_fields, "CME_TIER1_CAPITAL_CR")
    agg_cme_cr = _get_live_dec(live_fields, "CME_AGGREGATE_EXPOSURE_CR")
    dir_cme_cr = _get_live_dec(live_fields, "CME_DIRECT_EXPOSURE_CR")
    sec_cme_cr = _get_live_dec(live_fields, "CME_SECTOR_EXPOSURE_CR")
    iss_exist_cr = _get_live_dec(live_fields, "CME_ISSUER_EXISTING_CR")
    ytd_ipo_cr = _get_live_dec(live_fields, "CME_YTD_IPO_ALLOTMENT_CR")

    cme_loaded = tier1_cr is not None and tier1_cr > 0
    if cme_loaded:
        agg_cme_cr = agg_cme_cr if agg_cme_cr is not None else Decimal("0")
        dir_cme_cr = dir_cme_cr if dir_cme_cr is not None else Decimal("0")
        sec_cme_cr = sec_cme_cr if sec_cme_cr is not None else Decimal("0")
        iss_exist_cr = iss_exist_cr if iss_exist_cr is not None else Decimal("0")
        ytd_ipo_cr = ytd_ipo_cr if ytd_ipo_cr is not None else Decimal("0")

    # 3. Proposed Bid parameters from deal_state
    try:
        bid_cr = Decimal(str(deal_state.get("proposed_bid_cr") or "25.00"))
    except InvalidOperation:
        bid_cr = Decimal("25.00")

    cap_price: Optional[Decimal] = metrics_ctx.get("cap_price")
    try:
        bid_price = Decimal(str(deal_state["bid_price"])) if deal_state.get("bid_price") else cap_price
    except InvalidOperation:
        bid_price = cap_price

    bid_route = str(deal_state.get("bid_route") or "QIB_NON_ANCHOR").upper()
    sl_waiver = bool(deal_state.get("stop_loss_waiver"))

    # YAML thresholds as Decimal
    min_rating_str = str(thr.get("min_credit_rating", "BBB-"))
    min_mcap = Decimal(str(thr.get("min_post_issue_mcap_cr", 2000.0)))
    min_ff_pct = Decimal(str(thr.get("min_post_issue_free_float_pct", 10.0)))
    max_single_ipo = Decimal(str(thr.get("max_single_issuer_ipo_cr", 30.0)))
    max_hold_pct = Decimal(str(thr.get("max_bank_holding_pct", 1.0)))
    max_sector_cr = Decimal(str(thr.get("max_sector_exposure_cr", 50.0)))
    max_annual_ipo = Decimal(str(thr.get("max_annual_ipo_allotment_cr", 250.0)))
    rbi_agg_pct = Decimal(str(thr.get("rbi_sfb_aggregate_cme_pct_tier1", 40.0)))
    rbi_dir_pct = Decimal(str(thr.get("rbi_sfb_direct_cme_pct_tier1", 20.0)))
    sl_pct = Decimal(str(thr.get("stop_loss_pct", 5.0)))

    pass_tag = "PASS" if policy_verified else "PASS (Provisional)"
    cl = lambda rid: str(clauses.get(rid, "AU Policy Cl. [TBD]"))
    cme_clause_09 = (
        "RBI CME Directions 2025 (Universal Bank Schedule — 40% Tier 1)"
        if is_universal
        else cl("POL-09")
    )
    cme_clause_10 = (
        "RBI CME Directions 2025 (Universal Bank Schedule — 20% Direct)"
        if is_universal
        else cl("POL-10")
    )

    mcap_cr = metrics_ctx.get("mcap_cr")
    ex_anchor_ff = metrics_ctx.get("ex_anchor_ff")
    public_ff = metrics_ctx.get("public_ff") or ex_anchor_ff
    pat_24 = metrics_ctx.get("pat_24")
    pat_25 = metrics_ctx.get("pat_25")
    pat_26 = metrics_ctx.get("pat_26")
    rating_s = metrics_ctx.get("rating_s")
    rating_cit = metrics_ctx.get("rating_cit", "")

    # Delegate core AU policy evaluation to the single authoritative engine (backend.au_treasury_engine)
    prof_years = sum(1 for x in (pat_24, pat_25, pat_26) if isinstance(x, Decimal) and x > 0)
    lot_sz_val = _get_live_dec(live_fields, "BID_LOT_SIZE", "AS_OF_OFFER")
    post_sh_ctx = metrics_ctx.get("post_issue_shares")
    tr_ctx = metrics_ctx.get("track_record_years")
    oversub_ctx = deal_state.get("expected_qib_oversub_x")
    oversub_dec = Decimal(str(oversub_ctx)) if oversub_ctx not in (None, "", "MISSING_INPUT") else Decimal("25")
    auth_treasury = compute_treasury_working(
        proposed_bid_cr=bid_cr,
        cap_price=cap_price,
        lot_size=int(lot_sz_val) if (cap_price and lot_sz_val is not None) else None,
        expected_oversub_x=oversub_dec,
    )
    auth_suite = evaluate_au_policy_suite(
        profile=profile_cfg["profile"],
        bank_mode=bank_mode,
        deal_inputs={
            "deal_id": deal_id,
            "mcap_cap_cr": str(mcap_cr) if isinstance(mcap_cr, Decimal) else None,
            "post_issue_shares": str(post_sh_ctx) if post_sh_ctx not in (None, "", "MISSING_INPUT") else None,
            "post_issue_public_float_pct": str(public_ff * Decimal("100")) if isinstance(public_ff, Decimal) else None,
            "ex_anchor_float_pct": str(ex_anchor_ff * Decimal("100")) if isinstance(ex_anchor_ff, Decimal) else None,
            "profitable_years": prof_years,
            "accounting_basis_note": str(metrics_ctx.get("accounting_basis_note") or ""),
            "credit_rating": rating_s or "",
            "track_record_years": int(tr_ctx) if tr_ctx not in (None, "", "MISSING_INPUT") else None,
            "cap_price": str(cap_price) if cap_price else None,
            "bid_route": bid_route,
            "stop_loss_waiver": sl_waiver,
        },
        treasury=auth_treasury,
    )
    auth_by_id = {r["rule_id"]: r for r in auth_suite.get("rules", [])}

    rows: List[Tuple[str, str, str, str, str, str, str, str]] = []

    # POL-01: Credit Rating (from authoritative structured rating + outlook parser)
    a01 = auth_by_id.get("POL-01")
    if a01:
        p01_st = pass_tag if a01["status"] == "PASS" else ("MANUAL REVIEW" if a01["status"] == "MANUAL_REVIEW" else a01["status"])
        rows.append(("POL-01", "Credit Rating", cl("POL-01"), f">= {min_rating_str} / Stable", a01["actual_value"], a01["headroom_value"], p01_st, f"Source: {rating_cit}"))
    else:
        parsed_r = parse_structured_credit_rating(rating_s)
        r_actual = _rating_rank(parsed_r["rating_grade"])
        r_min = _rating_rank(min_rating_str)
        if r_actual is not None and r_min is not None:
            p01_st = pass_tag if r_actual >= r_min else "FAIL"
            p01_head = f"+{r_actual - r_min} notches" if r_actual >= r_min else f"{r_actual - r_min} notches"
        else:
            p01_st, p01_head = "MANUAL REVIEW", "N/A"
        rows.append(("POL-01", "Credit Rating", cl("POL-01"), f">= {min_rating_str} / Stable", rating_s or "MISSING_INPUT", p01_head, p01_st, f"Source: {rating_cit}"))

    # POL-02: Post-Issue Market Cap
    if isinstance(mcap_cr, Decimal):
        p02_head = mcap_cr - min_mcap
        p02_st = pass_tag if mcap_cr >= min_mcap else "FAIL"
        rows.append(("POL-02", "Post-Issue Market Cap", cl("POL-02"), f">= INR {min_mcap:,.0f} Cr", f"INR {mcap_cr:,.2f} Cr", f"{p02_head:+,.2f} Cr", p02_st, f"Evaluated at INR {cap_price or 0:.0f} cap"))
    else:
        rows.append(("POL-02", "Post-Issue Market Cap", cl("POL-02"), f">= INR {min_mcap:,.0f} Cr", "MISSING_INPUT", "N/A", "BLOCKED", "Missing POST_SHARES or CAP_PRICE"))

    # POL-03: 3-Year Profitability (basis-aware via authoritative engine)
    pat_disp = " / ".join(f"{x:.2f}" if isinstance(x, Decimal) else "N/A" for x in (pat_24, pat_25, pat_26)) + " Cr"
    a03 = auth_by_id.get("POL-03")
    if all(isinstance(x, Decimal) for x in (pat_24, pat_25, pat_26)):
        p03_ok = all(x > 0 for x in (pat_24, pat_25, pat_26))
        p03_st = (a03["status"] if a03 and a03["status"] == "PASS_WITH_BASIS_NOTE" else pass_tag) if p03_ok else "FAIL"
        p03_head = a03["headroom_value"] if (a03 and p03_ok) else ("3/3 yrs > 0" if p03_ok else "Loss year present")
        rows.append(("POL-03", "3-Year Profitability", cl("POL-03"), "Positive PAT (3 yrs)", pat_disp, p03_head, p03_st, a03["note"] if a03 else "Verify reporting basis & OCF"))
    else:
        rows.append(("POL-03", "3-Year Profitability", cl("POL-03"), "Positive PAT (3 yrs)", pat_disp, "Incomplete", "MANUAL REVIEW", "Less than 3 full PAT years extracted"))

    # POL-04: Post-Issue Free Float
    if isinstance(public_ff, Decimal):
        ff_pct = public_ff * Decimal("100")
        p04_head = ff_pct - min_ff_pct
        p04_st = pass_tag if ff_pct >= min_ff_pct else "FAIL"
        ex_note = f"Ex-anchor: {ex_anchor_ff * Decimal('100'):.2f}%" if isinstance(ex_anchor_ff, Decimal) else "Offer public float"
        rows.append(("POL-04", "Post-Issue Free Float", cl("POL-04"), f">= {min_ff_pct:.2f}%", f"{ff_pct:.2f}% (Offer Float)", f"{p04_head:+.2f}%", p04_st, ex_note))
    else:
        rows.append(("POL-04", "Post-Issue Free Float", cl("POL-04"), f">= {min_ff_pct:.2f}%", "MISSING_INPUT", "N/A", "BLOCKED", "Missing offer shares or post-issue shares"))

    # POL-05: Single-Issuer IPO Limit
    if cme_loaded:
        post_iss = iss_exist_cr + bid_cr
        h05 = max_single_ipo - post_iss
        st05 = pass_tag if post_iss <= max_single_ipo else "FAIL"
        rows.append(("POL-05", "Single-Issuer IPO Limit", cl("POL-05"), f"<= INR {max_single_ipo:.2f} Cr", f"INR {post_iss:.2f} Cr (Bid {bid_cr:.2f} + Exist {iss_exist_cr:.2f})", f"{h05:+.2f} Cr", st05, "Evaluated live against CME & Bid"))
    else:
        rows.append(("POL-05", "Single-Issuer IPO Limit", cl("POL-05"), f"<= INR {max_single_ipo:.2f} Cr", f"Pending CME (Bid {bid_cr:.2f} Cr)", "PENDING", "MANUAL REVIEW", "Upload CME Summary CSV/PDF"))

    # POL-06: Bank Holding (<1%)
    bank_ceil = (mcap_cr * max_hold_pct / Decimal("100")) if isinstance(mcap_cr, Decimal) else None
    if bank_ceil is not None and cme_loaded:
        post_hold = iss_exist_cr + bid_cr
        hold_pct = (post_hold / mcap_cr) * Decimal("100")
        h06 = bank_ceil - post_hold
        st06 = pass_tag if post_hold < bank_ceil else "FAIL"
        rows.append(("POL-06", f"Bank Holding (<{max_hold_pct:.2f}%)", cl("POL-06"), f"< INR {bank_ceil:.2f} Cr ({max_hold_pct:.2f}%)", f"INR {post_hold:.2f} Cr ({hold_pct:.3f}%)", f"{h06:+.2f} Cr", st06, "Live post-bid bank ownership"))
    else:
        ceil_txt = f"< INR {bank_ceil:.2f} Cr" if bank_ceil is not None else "MISSING_INPUT"
        rows.append(("POL-06", f"Bank Holding (<{max_hold_pct:.2f}%)", cl("POL-06"), ceil_txt, "Pending CME", "PENDING", "MANUAL REVIEW", "Bank1% - (Existing + Bid)"))

    # POL-07: Sector / Group Cap
    if cme_loaded:
        post_sec = sec_cme_cr + bid_cr
        h07 = max_sector_cr - post_sec
        st07 = pass_tag if post_sec <= max_sector_cr else "FAIL"
        rows.append(("POL-07", "Sector / Group Cap", cl("POL-07"), f"<= INR {max_sector_cr:.2f} Cr", f"INR {post_sec:.2f} Cr (Exist {sec_cme_cr:.2f} + Bid {bid_cr:.2f})", f"{h07:+.2f} Cr", st07, "Live sector concentration check"))
    else:
        rows.append(("POL-07", "Sector / Group Cap", cl("POL-07"), f"<= INR {max_sector_cr:.2f} Cr", "Pending CME", "PENDING", "MANUAL REVIEW", f"{max_sector_cr:.2f} - (SectorCME + Bid)"))

    # POL-08: Annual IPO Allotment Cap
    if cme_loaded:
        post_ytd = ytd_ipo_cr + bid_cr
        h08 = max_annual_ipo - post_ytd
        st08 = pass_tag if post_ytd <= max_annual_ipo else "FAIL"
        rows.append(("POL-08", "Annual IPO Allotment Cap", cl("POL-08"), f"<= INR {max_annual_ipo:.2f} Cr", f"INR {post_ytd:.2f} Cr (YTD {ytd_ipo_cr:.2f} + Bid {bid_cr:.2f})", f"{h08:+.2f} Cr", st08, "Live FY annual allotment budget"))
    else:
        rows.append(("POL-08", "Annual IPO Allotment Cap", cl("POL-08"), f"<= INR {max_annual_ipo:.2f} Cr", "Pending CME", "PENDING", "MANUAL REVIEW", "CapFY27 - (YTD + Bid)"))

    # POL-09: RBI 2025 CME Directions (eff. Apr 1, 2026) — Aggregate CME <= 40% Tier 1
    if cme_loaded and tier1_cr is not None:
        max_agg = tier1_cr * (rbi_agg_pct / Decimal("100"))
        post_agg = agg_cme_cr + bid_cr
        agg_util_pct = (post_agg / tier1_cr) * Decimal("100")
        h09 = max_agg - post_agg
        st09 = pass_tag if post_agg <= max_agg else "FAIL"
        rows.append((
            "POL-09", f"{bank_label} Aggregate CME", cme_clause_09,
            f"<= {rbi_agg_pct:.0f}% Tier 1 (INR {max_agg:,.2f} Cr)",
            f"INR {post_agg:,.2f} Cr ({agg_util_pct:.2f}% of T1 {tier1_cr:,.2f})",
            f"{h09:+,.2f} Cr", st09,
            "Excl. statutory financial infra/subsidiaries; no lending against locked-in shares",
        ))
    else:
        rows.append((
            "POL-09", f"{bank_label} Aggregate CME", cme_clause_09,
            f"<= {rbi_agg_pct:.0f}% Tier 1", "Pending CME / Pillar 3", "PENDING", "MANUAL REVIEW",
            "0.40*T1 - (AggCME + Bid); verify RBI 2025 statutory exclusions",
        ))

    # POL-10: RBI 2025 CME Directions (eff. Apr 1, 2026) — Direct Exposure <= 20% Tier 1
    if cme_loaded and tier1_cr is not None:
        max_dir = tier1_cr * (rbi_dir_pct / Decimal("100"))
        post_dir = dir_cme_cr + bid_cr
        dir_util_pct = (post_dir / tier1_cr) * Decimal("100")
        h10 = max_dir - post_dir
        st10 = pass_tag if post_dir <= max_dir else "FAIL"
        rows.append((
            "POL-10", f"{bank_label} Direct Equity CME", cme_clause_10,
            f"<= {rbi_dir_pct:.0f}% Tier 1 (INR {max_dir:,.2f} Cr)",
            f"INR {post_dir:,.2f} Cr ({dir_util_pct:.2f}% of T1 {tier1_cr:,.2f})",
            f"{h10:+,.2f} Cr", st10,
            "Direct equity ceiling under RBI CME Directions 2025",
        ))
    else:
        rows.append((
            "POL-10", f"{bank_label} Direct Equity CME", cme_clause_10,
            f"<= {rbi_dir_pct:.0f}% Tier 1", "Pending CME / Pillar 3", "PENDING", "MANUAL REVIEW",
            "0.20*T1 - (DirectCME + Bid)",
        ))

    # POL-11: Stop-Loss Covenant vs SEBI Anchor Lock-In
    sl_trigger = (bid_price * (Decimal("1") - sl_pct / Decimal("100"))) if bid_price else None
    sl_thr_txt = f"INR {sl_trigger:.2f} ({sl_pct:.2f}% off {bid_price:.0f})" if sl_trigger and bid_price else f"{sl_pct:.2f}% off bid price"
    if bid_route == "QIB_NON_ANCHOR":
        p11_st = pass_tag
        p11_act = "QIB Non-Anchor (No Lock-In)"
        p11_note = "Stop-loss executable on listing day"
    elif sl_waiver:
        p11_st = "CONDITIONAL"
        p11_act = "Anchor Route (IC Waiver Logged)"
        p11_note = "30d/90d SEBI lock-in waived by IC condition"
    else:
        p11_st = "FAIL"
        p11_act = "ANCHOR -> LOCKIN_CONFLICT"
        p11_note = "SEBI 30d (50%) / 90d (50%) lock-in blocks stop-loss"
    rows.append(("POL-11", f"{sl_pct:.0f}% Stop-Loss Covenant", cl("POL-11"), sl_thr_txt, p11_act, "N/A", p11_st, p11_note))

    # P-16: SME-Specific Regulatory & Liquidity Rules (SEBI ICDR Chapter IX / Reg 261)
    if is_sme:
        min_mm_pct = Decimal(str(profile_cfg.get("min_market_maker_pct", 5.0)))
        mm_sh = _get_live_dec(live_fields, "MARKET_MAKER_SHARES", "AS_OF_OFFER")
        offer_sh = metrics_ctx.get("offer_total_shares")
        if mm_sh is not None and isinstance(offer_sh, Decimal) and offer_sh > 0:
            mm_pct = (mm_sh / offer_sh) * Decimal("100")
            mm_head = mm_pct - min_mm_pct
            rows.append((
                "POL-SME-01", "SME Market Maker Reservation", "SEBI ICDR Reg 261",
                f">= {min_mm_pct:.2f}% of Issue", f"{mm_pct:.2f}% ({int(mm_sh):,} sh)",
                f"{mm_head:+.2f}%", pass_tag if mm_pct >= min_mm_pct else "FAIL",
                "Mandatory 3-yr Market Maker inventory check",
            ))
        else:
            req_sh = f"{int(offer_sh * min_mm_pct / Decimal('100')):,} sh" if isinstance(offer_sh, Decimal) else "5% of Issue"
            rows.append((
                "POL-SME-01", "SME Market Maker Reservation", "SEBI ICDR Reg 261",
                f">= {min_mm_pct:.2f}% ({req_sh})", "Pending SME Offer Breakdown",
                "PENDING", "MANUAL REVIEW", "Verify Market Maker reservation in SME RHP",
            ))

        min_lot_inr = Decimal(str(profile_cfg.get("min_lot_application_inr", 200000)))
        lot_sz = _get_live_dec(live_fields, "BID_LOT_SIZE", "AS_OF_OFFER")
        if lot_sz is not None and cap_price is not None:
            two_lot_val = lot_sz * Decimal("2") * cap_price
            rows.append((
                "POL-SME-02", "SME 2-Lot Minimum Ticket & Liquidity", "SEBI SME Norms (2025)",
                f">= INR {min_lot_inr:,.0f} (2 lots)", f"INR {two_lot_val:,.0f} ({int(lot_sz * 2)} sh @ {cap_price:.0f})",
                f"{two_lot_val - min_lot_inr:+,.0f} INR", "CONDITIONAL" if two_lot_val >= min_lot_inr else "FAIL",
                "Elevated post-listing SME illiquidity & stop-loss gap risk",
            ))
        else:
            rows.append((
                "POL-SME-02", "SME 2-Lot Minimum Ticket & Liquidity", "SEBI SME Norms (2025)",
                f">= INR {min_lot_inr:,.0f} (2 lots)", "Pending Bid Lot Size",
                "PENDING", "MANUAL REVIEW", "Confirm 2-lot ticket & SME exit liquidity plan",
            ))

    # U-10: AU Universal Bank Transition Governance Check
    if is_universal:
        rows.append((
            "POL-UB-01",
            "Universal Bank Transition Board Limit Alignment",
            "RBI In-Principle Approval / Board Policy",
            "Board-realigned Universal Bank CME Sub-Limits",
            "Transition Monitoring Active",
            "N/A",
            "CONDITIONAL",
            "Confirm Treasury sub-limits align with post-transition Universal Bank Board ICAAP & RBI Apr 2026 CME Directions",
        ))

    # 4. Overall Fail-Closed Verdict
    statuses = [r[6] for r in rows]
    if critical_missing or not policy_verified or not cme_loaded:
        overall = "BLOCKED"
    elif any(s == "FAIL" for s in statuses):
        overall = "FAIL"
    elif any(s in ("CONDITIONAL", "MANUAL REVIEW") for s in statuses):
        overall = "CONDITIONAL"
    else:
        overall = "PASS"

    return {
        "rows": rows,
        "overall_policy": overall,
        "policy_verified": policy_verified,
        "cme_loaded": cme_loaded,
        "proposed_bid_cr": str(bid_cr),
        "bid_price": str(bid_price) if bid_price else None,
        "bid_route": bid_route,
        "stop_loss_waiver": sl_waiver,
        "tier1_cr": str(tier1_cr) if tier1_cr else None,
        "profile": profile_cfg["profile"],
        "bank_mode": bank_mode,
    }


def evaluate_deal_policy(deal_id: str, version: str = "v1.0") -> Dict[str, Any]:
    """Convenience wrapper loading live SQLite deal_state & extracted_fields and returning the authoritative policy suite."""
    import backend.db as db_mod
    from backend.au_treasury_engine import load_dynamic_deal_inputs

    conn = db_mod.get_conn()
    ds = dict(conn.execute("SELECT * FROM deal_state WHERE deal_id=?", (deal_id,)).fetchone() or {})
    dyn = load_dynamic_deal_inputs(conn, deal_id, ds)
    ef_rows = conn.execute(
        "SELECT field_name, period, raw_value FROM extracted_fields WHERE deal_id=? ORDER BY confidence DESC",
        (deal_id,),
    ).fetchall()
    cm_rows = {
        r["metric_code"]: dict(r)
        for r in conn.execute("SELECT metric_code, display_value, exception_status FROM calculated_metrics WHERE deal_id=? AND version=?", (deal_id, version)).fetchall()
    }
    conn.close()

    ef = {(r["field_name"], r["period"]): str(r["raw_value"]) for r in ef_rows}
    post_sh = dyn.get("post_issue_shares")
    cap_p = dyn.get("cap_price")
    mcap_cr = None
    if post_sh and cap_p:
        mcap_cr = str((Decimal(post_sh) * cap_p) / Decimal("1e7"))

    lot_sz = dyn.get("lot_size")
    bid_cr_raw = ds.get("proposed_bid_cr")
    oversub_raw = ds.get("expected_qib_oversub_x")
    treasury = compute_treasury_working(
        proposed_bid_cr=Decimal(str(bid_cr_raw)) if bid_cr_raw else None,
        cap_price=cap_p,
        lot_size=lot_sz,
        max_qib_shares=dyn.get("max_qib_shares") or 0,
        expected_oversub_x=Decimal(str(oversub_raw)) if oversub_raw else Decimal("25"),
    )
    return evaluate_au_policy_suite(
        profile=str(ds.get("profile") or "MAINBOARD"),
        bank_mode=str(ds.get("bank_mode") or "AU_SFB"),
        deal_inputs={
            "deal_id": deal_id,
            "mcap_cap_cr": mcap_cr,
            "post_issue_shares": post_sh,
            "credit_rating": dyn.get("credit_rating"),
            "track_record_years": dyn.get("track_record_years"),
            "cap_price": str(cap_p) if cap_p else None,
            "profitable_years": sum(
                1 for p in ("FY24", "FY25", "FY26")
                if ef.get(("RESTATED_PAT", p)) and Decimal(str(ef[("RESTATED_PAT", p)]).replace(",", "")) > 0
            ),
            "accounting_basis_note": dyn.get("accounting_basis_note") or "",
        },
        treasury=treasury,
    )

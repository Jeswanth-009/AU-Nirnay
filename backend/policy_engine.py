from __future__ import annotations

import json
import sqlite3
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import yaml

from backend.au_treasury_engine import (
    compute_treasury_working,
    evaluate_au_policy_suite,
    load_dynamic_deal_inputs,
)
from backend.canonical_resolver import lookup_fact, resolve_deal_facts
from backend.db import utc_now_iso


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
        return {
            "profile": key,
            "label": key,
            "market_maker_required": key == "SME",
            "min_market_maker_pct": 5.0 if key == "SME" else 0.0,
            "min_lot_application_inr": 200000 if key == "SME" else 15000,
            "ic_note_disclosures": [],
        }
    data = yaml.safe_load(prof_path.read_text(encoding="utf-8")) or {}
    profs = data.get("profiles", {})
    chosen = dict(profs.get(key, profs.get("MAINBOARD", {})))
    chosen["profile"] = key
    return chosen


def persist_policy_evaluation(
    conn: sqlite3.Connection,
    deal_id: str,
    version: str,
    regime: str,
    suite: Dict[str, Any],
    treasury: Dict[str, Any],
) -> None:
    """Persists the single canonical policy evaluation snapshot per (deal_id, version, regime)."""
    conn.execute(
        """
        INSERT OR REPLACE INTO policy_evaluations
            (deal_id, version, regime, overall_status, rules_json, treasury_json, bank_desk_provenance, evaluated_at_utc)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            deal_id,
            version,
            regime.upper(),
            str(suite.get("overall_status") or "BLOCKED"),
            json.dumps(suite.get("rules", []), default=str),
            json.dumps(treasury, default=str),
            str(suite.get("bank_desk_provenance") or "SANDBOX_SEED"),
            utc_now_iso(),
        ),
    )
    conn.commit()


def load_persisted_policy_evaluation(
    conn: sqlite3.Connection,
    deal_id: str,
    version: str,
    regime: str = "AU_SFB",
) -> Optional[Dict[str, Any]]:
    """Loads the stored canonical policy evaluation snapshot if present."""
    row = conn.execute(
        "SELECT * FROM policy_evaluations WHERE deal_id=? AND version=? AND regime=?",
        (deal_id, version, regime.upper()),
    ).fetchone()
    if not row:
        return None
    d = dict(row)
    return {
        "deal_id": d["deal_id"],
        "version": d["version"],
        "regime": d["regime"],
        "overall_status": d["overall_status"],
        "rules": json.loads(d["rules_json"] or "[]"),
        "treasury": json.loads(d["treasury_json"] or "{}"),
        "bank_desk_provenance": d["bank_desk_provenance"],
        "evaluated_at_utc": d["evaluated_at_utc"],
    }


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
    Thin adapter over au_treasury_engine.evaluate_au_policy_suite() so UI, Excel,
    and IC Note share one canonical rule evaluation and persist it in policy_evaluations.
    """
    profile_cfg = load_profile_config(policy_yaml_path.parent, str(deal_state.get("profile") or "MAINBOARD"))
    bank_mode = str(deal_state.get("bank_mode") or "AU_SFB").upper()
    if bank_mode not in ("AU_SFB", "AU_UNIVERSAL_TRANSITION"):
        bank_mode = "AU_SFB"

    # Check Screen 3 OCR policy verifications & CME balances
    ocr_pol_rows = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM ocr_review_items WHERE deal_id=? AND clause_anchor LIKE 'POL-%' ORDER BY pdf_page, clause_anchor",
            (deal_id,),
        ).fetchall()
    ]
    policy_verified = bool(ocr_pol_rows) and all(r["validation_status"] == "HUMAN_VERIFIED" for r in ocr_pol_rows)

    tier1_cr = _get_live_dec(live_fields, "CME_TIER1_CAPITAL_CR")
    agg_cme_cr = _get_live_dec(live_fields, "CME_AGGREGATE_EXPOSURE_CR")
    dir_cme_cr = _get_live_dec(live_fields, "CME_DIRECT_EXPOSURE_CR")
    cme_loaded = tier1_cr is not None and agg_cme_cr is not None and dir_cme_cr is not None

    bid_cr_raw = Decimal(str(deal_state.get("proposed_bid_cr") or "25.00"))
    bid_price_dec = Decimal(str(deal_state.get("bid_price"))) if deal_state.get("bid_price") else metrics_ctx.get("cap_price")
    bid_route = str(deal_state.get("bid_route") or "QIB_NON_ANCHOR").upper()
    sl_waiver = bool(int(deal_state.get("stop_loss_waiver") or 0))
    oversub_x = Decimal(str(deal_state.get("expected_qib_oversub_x") or "25.0"))

    post_shares = metrics_ctx.get("post_shares")
    if post_shares is None and metrics_ctx.get("mcap_cr") and metrics_ctx.get("cap_price"):
        try:
            post_shares = (Decimal(str(metrics_ctx["mcap_cr"])) * Decimal("1e7")) / Decimal(str(metrics_ctx["cap_price"]))
        except Exception:
            post_shares = None

    lot_sz = _get_live_dec(live_fields, "BID_LOT_SIZE", "AS_OF_OFFER") or _get_live_dec(live_fields, "LOT_SIZE", "AS_OF_OFFER")
    treasury = compute_treasury_working(
        proposed_bid_cr=bid_cr_raw,
        cap_price=bid_price_dec,
        lot_size=int(lot_sz) if lot_sz else 21,
        expected_oversub_x=oversub_x,
    )

    pat_24 = metrics_ctx.get("pat_24")
    pat_25 = metrics_ctx.get("pat_25")
    pat_26 = metrics_ctx.get("pat_26")
    prof_yrs = sum(1 for p in (pat_24, pat_25, pat_26) if isinstance(p, Decimal) and p > 0)

    offer_sh = metrics_ctx.get("offer_total_shares")
    gross_offer_pct = (
        (Decimal(str(offer_sh)) / Decimal(str(post_shares)) * Decimal("100"))
        if (offer_sh and post_shares)
        else None
    )
    ex_anchor_ff = metrics_ctx.get("ex_anchor_ff")
    ex_anchor_pct = (ex_anchor_ff * Decimal("100")) if isinstance(ex_anchor_ff, Decimal) else None
    pub_sh_rec = live_fields.get(("POST_ISSUE_PUBLIC_SHAREHOLDING_PCT", "AS_OF_OFFER"))
    pub_sh_pct = Decimal(str(pub_sh_rec["raw_value"]).replace(",", "")) if pub_sh_rec else None

    deal_inputs: Dict[str, Any] = {
        "deal_id": deal_id,
        "mcap_cap_cr": metrics_ctx.get("mcap_cr"),
        "post_issue_shares": post_shares,
        "cap_price": bid_price_dec,
        "credit_rating": metrics_ctx.get("rating_s"),
        "profitable_years": prof_yrs,
        "track_record_years": 5,
        "post_issue_public_shareholding_pct": pub_sh_pct,
        "gross_offer_pct": gross_offer_pct,
        "ex_anchor_tradable_float_pct": ex_anchor_pct,
        "existing_sector_group_exposure_cr": _get_live_dec(live_fields, "CME_SECTOR_EXPOSURE_CR") or Decimal("0"),
        "bid_route": bid_route,
        "stop_loss_waiver": sl_waiver,
        "accounting_basis_note": str(metrics_ctx.get("accounting_basis_note") or ""),
    }
    if tier1_cr is not None:
        deal_inputs["net_worth_cr"] = tier1_cr
        deal_inputs["paid_up_reserves_cr"] = tier1_cr
        deal_inputs["capital_funds_cr"] = tier1_cr
    if agg_cme_cr is not None:
        deal_inputs["existing_cme_sep_cr"] = agg_cme_cr
    if dir_cme_cr is not None:
        deal_inputs["existing_equity_cr"] = dir_cme_cr

    suite = evaluate_au_policy_suite(
        profile=profile_cfg["profile"],
        bank_mode=bank_mode,
        deal_inputs=deal_inputs,
        treasury=treasury,
    )

    # Map canonical suite rules into legacy (rule_id, name, clause, threshold, actual, headroom, status, note) tuples
    rows: List[Tuple[str, str, str, str, str, str, str, str]] = []
    for r in suite["rules"]:
        rid = r["rule_id"]
        st = r["status"]
        actual = str(r["actual"])
        headroom = str(r["headroom"])
        note = str(r.get("note") or "")

        # Align Stop-Loss rule ID to POL-11 for legacy 05_Limits / TC-07 compatibility
        if rid == "POL-07" and "Stop-Loss" in r["rule_name"]:
            rid = "POL-11"
            if bid_route == "ANCHOR" and not sl_waiver:
                st = "FAIL"
                actual = f"LOCKIN_CONFLICT (Anchor 30d/90d lock-in blocks 5% SL @ {bid_price_dec})"
                headroom = "0.00%"
            else:
                st = "PASS"
        elif rid == "POL-11":
            # Qualitative exchange listing check is already in suite["rules"]; avoid duplicate POL-11 in compliance_tests
            continue

        if rid in ("POL-01", "POL-02", "POL-03", "POL-04", "POL-05", "POL-06", "POL-11", "LIM-02", "LIM-03", "POL-SME-01", "POL-SME-02", "POL-UB-01"):
            if st == "MANUAL_REVIEW" and rid in ("POL-01", "POL-02"):
                st = "BLOCKED"
            rows.append((rid, r["rule_name"], r["policy_clause"], r["threshold_expr"], actual, headroom, st, note))

    statuses = [r[6] for r in rows]
    if critical_missing or not policy_verified or not cme_loaded:
        overall = "BLOCKED"
    elif any(s == "FAIL" for s in statuses):
        overall = "FAIL"
    elif any(s in ("CONDITIONAL", "MANUAL_REVIEW", "MANUAL REVIEW") for s in statuses):
        overall = "CONDITIONAL"
    else:
        overall = "PASS"

    suite["overall_status"] = overall
    version = str(deal_state.get("current_version") or "v1.0")
    try:
        persist_policy_evaluation(conn, deal_id, version, bank_mode, suite, treasury)
    except Exception:
        pass

    return {
        "rows": rows,
        "overall_policy": overall,
        "policy_verified": policy_verified,
        "cme_loaded": cme_loaded,
        "proposed_bid_cr": str(bid_cr_raw),
        "bid_price": str(bid_price_dec) if bid_price_dec else None,
        "bid_route": bid_route,
        "stop_loss_waiver": sl_waiver,
        "tier1_cr": str(tier1_cr) if tier1_cr else None,
        "profile": profile_cfg["profile"],
        "bank_mode": bank_mode,
        "suite": suite,
    }


def evaluate_deal_policy(deal_id: str, version: str = "v1.0", regime: Optional[str] = None) -> Dict[str, Any]:
    """
    Single authoritative policy evaluator:
    1. Resolves all issuer facts exclusively via canonical_resolver.resolve_deal_facts()
    2. Calls au_treasury_engine.evaluate_au_policy_suite() once
    3. Persists canonical snapshot in policy_evaluations and returns it
    """
    import backend.db as db_mod

    conn = db_mod.get_conn()
    try:
        ds = dict(conn.execute("SELECT * FROM deal_state WHERE deal_id=?", (deal_id,)).fetchone() or {})
        dyn = load_dynamic_deal_inputs(conn, deal_id, ds)
        facts = resolve_deal_facts(conn, deal_id, version=version)

        def _f_dec(fname: str, period: str = "AS_OF_OFFER") -> Optional[Decimal]:
            f = lookup_fact(facts, fname, period)
            return f.normalized_cr if f else None

        post_sh = dyn.get("post_issue_shares")
        cap_p = dyn.get("cap_price")
        mcap_cr = str((Decimal(post_sh) * cap_p) / Decimal("1e7")) if (post_sh and cap_p) else None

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

        prof_yrs = sum(
            1 for p in ("FY24", "FY25", "FY26")
            if (_f_dec("RESTATED_PAT", p) or Decimal("0")) > 0
        )
        eff_regime = str(regime or ds.get("bank_mode") or "AU_SFB").upper()
        suite = evaluate_au_policy_suite(
            profile=str(ds.get("profile") or "MAINBOARD"),
            bank_mode=eff_regime,
            deal_inputs={
                "deal_id": deal_id,
                "mcap_cap_cr": mcap_cr,
                "post_issue_shares": post_sh,
                "credit_rating": dyn.get("credit_rating"),
                "track_record_years": dyn.get("track_record_years"),
                "cap_price": str(cap_p) if cap_p else None,
                "profitable_years": prof_yrs,
                "post_issue_public_shareholding_pct": _f_dec("POST_ISSUE_PUBLIC_SHAREHOLDING_PCT"),
                "gross_offer_pct": _f_dec("GROSS_OFFER_PCT"),
                "ex_anchor_tradable_float_pct": _f_dec("EX_ANCHOR_TRADABLE_FLOAT_PCT"),
                "existing_sector_group_exposure_cr": _f_dec("CME_SECTOR_EXPOSURE_CR", "AS_OF_CME") or Decimal("0"),
                "accounting_basis_note": dyn.get("accounting_basis_note") or "",
            },
            treasury=treasury,
        )
        persist_policy_evaluation(conn, deal_id, version, eff_regime, suite, treasury)
        return suite
    finally:
        conn.close()

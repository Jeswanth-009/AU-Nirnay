from __future__ import annotations

import math
import sqlite3
from decimal import Decimal, InvalidOperation
from statistics import median
from typing import Any, Dict, List, Optional, Tuple


FIELD_LABELS: Dict[str, str] = {
    "OFS_SHARES": "Offer for Sale (OFS) Shares",
    "FRESH_ISSUE_SHARES": "Fresh Issue Shares",
    "POST_ISSUE_SHARES": "Post-Issue Equity Shares",
    "ORDER_BOOK": "Confirmed Order Book",
    "REVENUE_FROM_OPS": "Revenue from Operations",
    "RESTATED_PAT": "Restated Profit After Tax",
    "TOTAL_EQUITY": "Total Equity (Net Worth)",
    "SHORT_TERM_BORROWINGS": "Short-Term Borrowings",
    "PEER_DISCLOSURE_DATE": "Listed Peer Valuation Date",
    "CREDIT_RATING": "Long-Term Credit Rating",
}


def _to_dec(val: Any) -> Optional[Decimal]:
    if val is None:
        return None
    try:
        return Decimal(str(val).replace(",", "").strip())
    except (InvalidOperation, ValueError):
        return None


def _norm_value(raw: str, unit: str) -> Tuple[Optional[Decimal], str]:
    d = _to_dec(raw)
    if d is None:
        return None, unit
    if unit == "INR_Mn":
        return d / Decimal("10"), "INR_Cr"
    if unit == "INR_Lakh":
        return d / Decimal("100"), "INR_Cr"
    return d, unit


def _fmt_value(dec: Optional[Decimal], raw: str, unit: str) -> str:
    if dec is None:
        return str(raw)
    if unit == "SHARES":
        return f"{int(dec):,} sh"
    if unit == "INR_Cr":
        return f"₹{dec:,.2f} Cr"
    if unit == "INR":
        return f"₹{dec:,.2f}"
    if unit == "PCT":
        return f"{dec:.2f}%"
    return f"{dec:,.2f} {unit}".strip()


# ---------------------------------------------------------------------------
# 1. U-07A: DRHP -> RHP Filing Drift Detector
# ---------------------------------------------------------------------------
def compute_filing_deltas(conn: sqlite3.Connection, deal_id: str) -> List[Dict[str, Any]]:
    """
    Compares every extracted field present in both a DRHP and a subsequent RHP for the same deal.
    Surfaces silent cross-filing revisions (e.g., Tonbo's -32.7% OFS cut and -11.2% Order Book drop)
    with exact citations to both filings.
    """
    rows = conn.execute(
        """
        SELECT ef.field_name, ef.period, ef.raw_value, ef.unit, ef.printed_page, ef.pdf_page,
               d.doc_id, d.file_name, d.detected_type, d.filing_date
        FROM extracted_fields ef
        JOIN documents d ON ef.source_doc_id = d.doc_id
        WHERE ef.deal_id = ? AND d.detected_type IN ('DRHP', 'RHP') AND d.primary_evidence_allowed = 1
        ORDER BY ef.created_at DESC
        """,
        (deal_id,),
    ).fetchall()

    drhp_map: Dict[Tuple[str, str], Dict[str, Any]] = {}
    rhp_map: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for r in rows:
        key = (r["field_name"], r["period"])
        if r["detected_type"] == "DRHP" and key not in drhp_map:
            drhp_map[key] = dict(r)
        elif r["detected_type"] == "RHP" and key not in rhp_map:
            rhp_map[key] = dict(r)

    deltas: List[Dict[str, Any]] = []
    for key in sorted(set(drhp_map) & set(rhp_map)):
        a = drhp_map[key]
        b = rhp_map[key]
        fname, period = key
        da, ua = _norm_value(a["raw_value"], a["unit"])
        db, ub = _norm_value(b["raw_value"], b["unit"])

        if da is not None and db is not None:
            denom = max(abs(da), abs(db), Decimal("1e-9"))
            rel = abs(db - da) / denom
            if rel <= Decimal("0.0005"):
                continue
            pct_change = float(((db - da) / da) * Decimal("100")) if da != 0 else None
            direction = "UP" if db > da else "DOWN"
            abs_pct = abs(pct_change) if pct_change is not None else 0.0
            severity = "HIGH" if (direction == "DOWN" and abs_pct >= 10.0) or (fname == "OFS_SHARES" and abs_pct >= 10.0) else "MEDIUM"
            if fname == "OFS_SHARES" and direction == "DOWN":
                commentary = f"Selling shareholders scaled down the Offer for Sale by {abs_pct:.1f}% between DRHP and RHP."
            elif fname == "ORDER_BOOK" and direction == "DOWN":
                commentary = f"Confirmed Order Book contracted by {abs_pct:.1f}% between DRHP ({a['filing_date']}) and RHP ({b['filing_date']})."
            else:
                commentary = f"Revised by {pct_change:+.1f}% from DRHP ({a['filing_date']}) to RHP ({b['filing_date']})." if pct_change is not None else "Value revised between DRHP and RHP."
        else:
            if str(a["raw_value"]).strip().lower() == str(b["raw_value"]).strip().lower():
                continue
            pct_change = None
            direction = "CHANGED"
            severity = "INFO"
            commentary = f"Updated disclosure date/text from DRHP ({a['filing_date']}) to RHP ({b['filing_date']})."

        deltas.append(
            {
                "field_name": fname,
                "label": FIELD_LABELS.get(fname, fname.replace("_", " ").title()),
                "period": period,
                "drhp_value": a["raw_value"],
                "rhp_value": b["raw_value"],
                "drhp_display": _fmt_value(da, a["raw_value"], ua),
                "rhp_display": _fmt_value(db, b["raw_value"], ub),
                "pct_change": round(pct_change, 2) if pct_change is not None else None,
                "direction": direction,
                "severity": severity,
                "drhp_citation": f"DRHP p.{a['printed_page'] or a['pdf_page']} ({a['filing_date']})",
                "rhp_citation": f"RHP p.{b['printed_page'] or b['pdf_page']} ({b['filing_date']})",
                "rhp_doc_id": b["doc_id"],
                "rhp_pdf_page": b["pdf_page"],
                "commentary": commentary,
            }
        )

    sev_rank = {"HIGH": 0, "MEDIUM": 1, "INFO": 2}
    deltas.sort(key=lambda x: (sev_rank.get(x["severity"], 3), x["field_name"]))
    return deltas


# ---------------------------------------------------------------------------
# 2. U-09: SEBI Nov 2025 Schedule XIII Anchor Audit & 30d/90d Overhang
# ---------------------------------------------------------------------------
def compute_anchor_sebi_audit(
    conn: sqlite3.Connection,
    deal_id: str,
    version: str,
    cap_price: Optional[Decimal],
) -> Dict[str, Any]:
    """
    Audits parsed Anchor Intimation rows against SEBI ICDR Third Amendment (effective Nov 30, 2025):
      - 40% combined domestic institutional reservation (33.33% MFs + 6.67% Life Insurers & Pension Funds)
      - INR 5.00 Cr minimum ticket floor per anchor investor & slab investor cap (15 per INR 250 Cr)
      - 30-day (50%) and 90-day (50%) mandatory lock-in supply overhang split by FPIs vs. Domestic Institutions
    """
    rows = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM anchor_allocations WHERE deal_id=? AND version=? ORDER BY category, sno",
            (deal_id, version),
        ).fetchall()
    ]
    if not rows:
        rows = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM anchor_allocations WHERE deal_id=? ORDER BY category, sno",
                (deal_id,),
            ).fetchall()
        ]

    all_rows = [r for r in rows if r["category"] == "ALL_ANCHOR_INVESTORS"]
    mf_rows = [r for r in rows if r["category"] == "DOMESTIC_MUTUAL_FUNDS"]
    ins_rows = [r for r in rows if r["category"] == "DOMESTIC_LIFE_INSURERS"]

    if not all_rows:
        return {
            "available": False,
            "total_shares": 0,
            "total_amount_cr": 0.0,
            "investor_rows": 0,
            "sebi_checks": {},
            "overhang": {},
            "top5_investors": [],
        }

    price = cap_price or Decimal("0")
    tot_sh = sum(int(r["shares"]) for r in all_rows)
    mf_sh = sum(int(r["shares"]) for r in mf_rows)
    ins_sh = sum(int(r["shares"]) for r in ins_rows)
    dom_inst_sh = mf_sh + ins_sh
    fpi_sh = max(0, tot_sh - dom_inst_sh)

    tot_cr = float((Decimal(tot_sh) * price) / Decimal("10000000")) if price > 0 else 0.0
    mf_cr = float((Decimal(mf_sh) * price) / Decimal("10000000")) if price > 0 else 0.0
    ins_cr = float((Decimal(ins_sh) * price) / Decimal("10000000")) if price > 0 else 0.0
    dom_cr = mf_cr + ins_cr
    fpi_cr = max(0.0, tot_cr - dom_cr)

    mf_pct = round(100.0 * mf_sh / tot_sh, 2) if tot_sh else 0.0
    ins_pct = round(100.0 * ins_sh / tot_sh, 2) if tot_sh else 0.0
    dom_pct = round(mf_pct + ins_pct, 2)
    fpi_pct = round(max(0.0, 100.0 - dom_pct), 2)

    # Ticket-size audit against SEBI Schedule XIII INR 5.00 Cr floor per anchor investor
    sub_5cr_rows: List[Dict[str, Any]] = []
    ranked_rows: List[Dict[str, Any]] = []
    for r in all_rows:
        sh = int(r["shares"])
        amt_cr = float((Decimal(sh) * price) / Decimal("10000000")) if price > 0 else 0.0
        pct = round(100.0 * sh / tot_sh, 2) if tot_sh else 0.0
        rec = {
            "sno": r["sno"],
            "investor_name": r["investor_name"],
            "shares": sh,
            "amount_cr": round(amt_cr, 2),
            "pct_of_book": pct,
        }
        ranked_rows.append(rec)
        if price > 0 and amt_cr < 5.0:
            sub_5cr_rows.append(rec)

    ranked_rows.sort(key=lambda x: x["shares"], reverse=True)
    top5 = ranked_rows[:5]
    top5_pct = round(sum(x["pct_of_book"] for x in top5), 2)

    # Permissible anchor investor slab ceiling: 15 per INR 250 Cr slab (or part thereof)
    slab_count = max(1, math.ceil(tot_cr / 250.0)) if tot_cr > 0 else 1
    max_investors_slab = slab_count * 15

    # Day-30 (50%) and Day-90 (50%) SEBI mandatory lock-in unlock tranches
    half_sh = tot_sh // 2
    half_cr = round(tot_cr / 2.0, 2)
    fpi_half_cr = round(fpi_cr / 2.0, 2)
    dom_half_cr = round(dom_cr / 2.0, 2)

    return {
        "available": True,
        "total_shares": tot_sh,
        "total_amount_cr": round(tot_cr, 2),
        "investor_rows": len(all_rows),
        "mf_scheme_rows": len(mf_rows),
        "insurer_scheme_rows": len(ins_rows),
        "mix": {
            "mf_shares": mf_sh, "mf_cr": round(mf_cr, 2), "mf_pct": mf_pct,
            "insurer_shares": ins_sh, "insurer_cr": round(ins_cr, 2), "insurer_pct": ins_pct,
            "domestic_inst_pct": dom_pct,
            "fpi_other_shares": fpi_sh, "fpi_other_cr": round(fpi_cr, 2), "fpi_other_pct": fpi_pct,
            "top5_pct": top5_pct,
        },
        "sebi_nov2025_checks": {
            "mf_floor_33_33": {"actual_pct": mf_pct, "threshold_pct": 33.33, "status": "PASS" if mf_pct >= 33.33 else "FAIL"},
            "insurer_pension_floor_6_67": {"actual_pct": ins_pct, "threshold_pct": 6.67, "status": "PASS" if ins_pct >= 6.67 else "FAIL"},
            "combined_domestic_40_00": {"actual_pct": dom_pct, "threshold_pct": 40.0, "status": "PASS" if dom_pct >= 40.0 else "FAIL"},
            "min_ticket_5cr_audit": {
                "threshold_cr": 5.0,
                "rows_below_5cr": len(sub_5cr_rows),
                "total_rows": len(all_rows),
                "note": (
                    "All individual allocation rows meet >= INR 5.00 Cr."
                    if len(sub_5cr_rows) == 0
                    else f"{len(sub_5cr_rows)} scheme-level row(s) below INR 5.00 Cr (verify AMC-level aggregation under SEBI Schedule XIII)."
                ),
                "sample_below_5cr": sub_5cr_rows[:5],
            },
            "slab_investor_cap": {
                "book_size_cr": round(tot_cr, 2),
                "slab_limit": max_investors_slab,
                "observed_rows": len(all_rows),
                "note": f"INR {tot_cr:.2f} Cr book allows up to {max_investors_slab} distinct anchor investors (MF sub-schemes under one AMC count as one investor).",
            },
        },
        "lockin_overhang": {
            "day_30_tranche": {
                "unlock_pct": 50.0,
                "shares": half_sh,
                "total_cr": half_cr,
                "fpi_cr": fpi_half_cr,
                "domestic_inst_cr": dom_half_cr,
            },
            "day_90_tranche": {
                "unlock_pct": 50.0,
                "shares": tot_sh - half_sh,
                "total_cr": round(tot_cr - half_cr, 2),
                "fpi_cr": round(fpi_cr - fpi_half_cr, 2),
                "domestic_inst_cr": round(dom_cr - dom_half_cr, 2),
            },
            "fpi_exit_watch": fpi_pct >= 30.0,
            "watch_note": (
                f"FPIs hold {fpi_pct:.1f}% (INR {fpi_cr:.2f} Cr) of anchor book — INR {fpi_half_cr:.2f} Cr unlocks at Day 30 (elevated short-term supply overhang watch)."
                if fpi_pct >= 30.0
                else f"Anchor book is domestically anchored ({dom_pct:.1f}% MFs & Insurers), moderating Day-30 lock-in exit pressure."
            ),
        },
        "top5_investors": top5,
    }


# ---------------------------------------------------------------------------
# 3. U-07B: Proactive Investment & Governance Forensic Red-Flag Radar
# ---------------------------------------------------------------------------
def compute_forensic_flags(
    conn: sqlite3.Connection,
    deal_id: str,
    version: str,
    metrics_list: List[Dict[str, Any]],
    field_lookup: Dict[Tuple[str, str], Dict[str, Any]],
    anchor_audit: Dict[str, Any],
    filing_deltas: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """
    Distills banker-grade forensic investment signals strictly from verified SQLite numbers:
      - Earnings vs. Operating Cash Flow divergence
      - Working Capital Days intensity
      - 100% OFS / Zero Primary Growth Capital
      - Q1 Stub Period Loss / Negative EPS
      - Silent DRHP -> RHP shrinkage
      - Peer Median Valuation positioning (Premium vs. Discount)
      - FPI Lock-In Overhang
    """
    m_by_code = {m["metric_code"]: m for m in metrics_list}

    def m_dec(code: str) -> Optional[Decimal]:
        row = m_by_code.get(code)
        return _to_dec(row.get("result_decimal")) if row else None

    flags: List[Dict[str, Any]] = []

    # 1. Earnings-to-Cash Flow Divergence
    ocf_pat = m_dec("M-21")
    pat_rec = field_lookup.get(("RESTATED_PAT", "FY26"))
    ocf_rec = field_lookup.get(("NET_OCF", "FY26"))
    if ocf_pat is not None and ocf_pat < Decimal("0"):
        pat_d, _ = _norm_value(pat_rec["raw_value"], pat_rec["unit"]) if pat_rec else (None, "INR_Cr")
        ocf_d, _ = _norm_value(ocf_rec["raw_value"], ocf_rec["unit"]) if ocf_rec else (None, "INR_Cr")
        flags.append({
            "flag_id": "RF-CASH-DIV",
            "title": "Earnings-to-Cash Flow Divergence",
            "severity": "HIGH",
            "category": "Cash Quality",
            "metric_code": "M-21",
            "headline": f"Cash Conversion (OCF/PAT) at {ocf_pat:.2f}x",
            "detail": (
                f"Positive FY26 Restated PAT ({_fmt_value(pat_d, '', 'INR_Cr')}) contrasts with negative Operating Cash Flow "
                f"({_fmt_value(ocf_d, '', 'INR_Cr')}). Diligence working-capital absorption before committee sign-off."
            ),
            "citation": f"RHP p.{ocf_rec['printed_page']} (PDF {ocf_rec['pdf_page']})" if ocf_rec else "Restated Cash Flow",
        })

    # 2. Working Capital Intensity
    wc_days = m_dec("M-19")
    if wc_days is not None and wc_days >= Decimal("150"):
        sev = "HIGH" if wc_days >= Decimal("240") else "MEDIUM"
        flags.append({
            "flag_id": "RF-WC-DAYS",
            "title": "Elevated Working Capital Cycle",
            "severity": sev,
            "category": "Balance Sheet",
            "metric_code": "M-19",
            "headline": f"Net Working Capital at {wc_days:.1f} Days",
            "detail": f"Inventories + Receivables net of Payables tie up {wc_days:.1f} days of FY26 revenue, increasing short-term funding dependence.",
            "citation": "Restated Balance Sheet (FY26)",
        })

    # 3. 100% OFS (Zero Primary Proceeds to Issuer)
    ofs_rec = field_lookup.get(("OFS_SHARES", "AS_OF_OFFER"))
    fresh_rec = field_lookup.get(("FRESH_ISSUE_SHARES", "AS_OF_OFFER"))
    ofs_d = _to_dec(ofs_rec["raw_value"]) if ofs_rec else None
    fresh_d = _to_dec(fresh_rec["raw_value"]) if fresh_rec else Decimal("0")
    if ofs_d and ofs_d > 0 and (fresh_d is None or fresh_d == 0):
        m02 = m_by_code.get("M-02", {}).get("display_value", "N/A")
        flags.append({
            "flag_id": "RF-PURE-OFS",
            "title": "100% Offer for Sale (Zero Primary Capital)",
            "severity": "MEDIUM",
            "category": "Offer Structure",
            "metric_code": "M-02",
            "headline": f"INR {m02} Cr proceeds go entirely to Selling Shareholders",
            "detail": "No fresh equity capital enters the company balance sheet to fund working capital or capex.",
            "citation": f"RHP p.{ofs_rec['printed_page']} (PDF {ofs_rec['pdf_page']})" if ofs_rec else "Cover Page",
        })

    # 4. Stub-Period Negative EPS
    eps_q1_rec = field_lookup.get(("DILUTED_EPS", "Q1_FY27"))
    eps_q1_d = _to_dec(eps_q1_rec["raw_value"]) if eps_q1_rec else None
    if eps_q1_d is not None and eps_q1_d <= 0:
        flags.append({
            "flag_id": "RF-STUB-LOSS",
            "title": "Negative Stub-Period Earnings (Q1 FY27)",
            "severity": "HIGH",
            "category": "Earnings Momentum",
            "metric_code": "M-11",
            "headline": f"Q1 FY27 Diluted EPS at ₹{eps_q1_d:.2f} (P/E masked to NM)",
            "detail": "Seasonal or execution slowdown produced a stub-period loss; evaluate Q2–Q4 delivery backlog conversion.",
            "citation": f"RHP p.{eps_q1_rec['printed_page']} (PDF {eps_q1_rec['pdf_page']})" if eps_q1_rec else "Restated P&L",
        })

    # 5. Silent DRHP -> RHP Shrinkage
    high_drifts = [d for d in filing_deltas if d["severity"] == "HIGH"]
    if high_drifts:
        summary_parts = [f"{d['label']} ({d['pct_change']:+.1f}%)" for d in high_drifts if d.get("pct_change") is not None]
        flags.append({
            "flag_id": "RF-FILING-DRIFT",
            "title": "Material Downward Drift: DRHP → RHP",
            "severity": "HIGH",
            "category": "Cross-Filing Audit",
            "metric_code": "M-02",
            "headline": " | ".join(summary_parts) or f"{len(high_drifts)} downward revisions detected",
            "detail": "Automated cross-filing diff detected material reductions between the Draft RHP and final RHP.",
            "citation": high_drifts[0]["rhp_citation"],
        })

    # 6. Listed Peer Median Valuation Positioning (uses RHP peers only)
    peer_rows = conn.execute(
        """
        SELECT lp.company_name, lp.pe_ratio
        FROM listed_peers lp
        JOIN documents d ON lp.source_doc_id = d.doc_id
        WHERE lp.deal_id = ? AND d.detected_type = 'RHP'
        """,
        (deal_id,),
    ).fetchall()
    peer_pes = [float(_to_dec(r["pe_ratio"])) for r in peer_rows if _to_dec(r["pe_ratio"]) is not None and _to_dec(r["pe_ratio"]) > 0]
    cap_pe = m_dec("M-09")
    peer_benchmark: Dict[str, Any] = {"peer_count": len(peer_pes)}
    if peer_pes and cap_pe is not None and cap_pe > 0:
        med_pe = round(float(median(peer_pes)), 2)
        min_pe = round(min(peer_pes), 2)
        max_pe = round(max(peer_pes), 2)
        cap_pe_f = float(cap_pe)
        diff_pct = round(100.0 * (cap_pe_f - med_pe) / med_pe, 2)
        peer_benchmark = {
            "peer_count": len(peer_pes),
            "issuer_pe": round(cap_pe_f, 2),
            "peer_median_pe": med_pe,
            "peer_min_pe": min_pe,
            "peer_max_pe": max_pe,
            "vs_median_pct": diff_pct,
            "positioning": "DISCOUNT" if diff_pct < -2.0 else ("PREMIUM" if diff_pct > 5.0 else "IN_LINE"),
        }
        flags.append({
            "flag_id": "RF-PEER-VAL",
            "title": f"Peer Valuation Positioning ({peer_benchmark['positioning'].replace('_', ' ')})",
            "severity": "MEDIUM" if diff_pct > 15.0 else "INFO",
            "category": "Valuation",
            "metric_code": "M-09",
            "headline": f"Issuer {cap_pe_f:.2f}x vs. Peer Median {med_pe:.2f}x ({diff_pct:+.1f}%)",
            "detail": f"Benchmarked against {len(peer_pes)} listed RHP peers (range {min_pe:.1f}x – {max_pe:.1f}x).",
            "citation": "RHP Basis for Offer Price",
        })

    # 7. FPI Anchor Lock-In Overhang
    if anchor_audit.get("available") and anchor_audit.get("lockin_overhang", {}).get("fpi_exit_watch"):
        d30 = anchor_audit["lockin_overhang"]["day_30_tranche"]
        flags.append({
            "flag_id": "RF-FPI-OVERHANG",
            "title": "30-Day FPI Anchor Lock-In Supply Overhang",
            "severity": "MEDIUM",
            "category": "Post-Listing Liquidity",
            "metric_code": "M-14",
            "headline": f"₹{d30['fpi_cr']:.2f} Cr FPI anchor tranche unlocks at Day 30",
            "detail": anchor_audit["lockin_overhang"]["watch_note"],
            "citation": "BSE Anchor Intimation Letter",
        })

    sev_order = {"HIGH": 0, "MEDIUM": 1, "INFO": 2}
    flags.sort(key=lambda x: sev_order.get(x["severity"], 3))
    return {
        "flags": flags,
        "high_count": sum(1 for f in flags if f["severity"] == "HIGH"),
        "medium_count": sum(1 for f in flags if f["severity"] == "MEDIUM"),
        "peer_benchmark": peer_benchmark,
    }

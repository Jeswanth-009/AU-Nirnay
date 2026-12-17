from __future__ import annotations

import sqlite3
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Dict, List, Optional

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

from backend.db import ARTIFACTS_DIR, version_tuple

CHARTS_DIR = ARTIFACTS_DIR / "charts"
CHARTS_DIR.mkdir(parents=True, exist_ok=True)


def _to_float(val: Any) -> Optional[float]:
    if val is None:
        return None
    try:
        return float(Decimal(str(val).replace(",", "").strip()))
    except (InvalidOperation, ValueError):
        return None


def _load_metric_cr(conn: sqlite3.Connection, deal_id: str, field_name: str, periods: List[str]) -> List[Optional[float]]:
    rows = conn.execute(
        """
        SELECT ef.period, ef.raw_value, ef.unit
        FROM extracted_fields ef
        JOIN documents d ON ef.source_doc_id = d.doc_id
        WHERE ef.deal_id = ? AND ef.field_name = ? AND d.primary_evidence_allowed = 1
        ORDER BY CASE d.detected_type WHEN 'RHP' THEN 1 WHEN 'DRHP' THEN 2 ELSE 3 END, ef.created_at DESC
        """,
        (deal_id, field_name),
    ).fetchall()
    by_per: Dict[str, float] = {}
    for r in rows:
        if r["period"] not in by_per:
            v = _to_float(r["raw_value"])
            if v is not None:
                by_per[r["period"]] = (v / 10.0) if r["unit"] == "INR_Mn" else ((v / 100.0) if r["unit"] == "INR_Lakh" else v)
    return [by_per.get(p) for p in periods]


def build_ic_charts(
    conn: sqlite3.Connection,
    deal_id: str,
    version: str,
    issuer_name: str,
    issuer_pe: Optional[float],
    peers: List[Dict[str, Any]],
    anchor_summary: Dict[str, Any],
) -> Dict[str, Path]:
    """Builds up to 3 print-ready matplotlib PNG charts directly from SQLite deal data."""
    charts: Dict[str, Path] = {}
    safe_id = deal_id.replace(" ", "_")

    plt.rcParams.update({
        "figure.facecolor": "#FFFFFF",
        "axes.facecolor": "#F8FAFC",
        "axes.edgecolor": "#CBD5E1",
        "axes.grid": True,
        "grid.color": "#E2E8F0",
        "grid.linestyle": "--",
        "grid.alpha": 0.8,
        "font.size": 8.5,
    })

    # ------------------------------------------------------------------
    # Chart 1: Multi-Year Revenue, Restated PAT & Operating Cash Flow
    # ------------------------------------------------------------------
    periods = ["FY24", "FY25", "FY26"]
    rev = _load_metric_cr(conn, deal_id, "REVENUE_FROM_OPS", periods)
    pat = _load_metric_cr(conn, deal_id, "RESTATED_PAT", periods)
    ocf = _load_metric_cr(conn, deal_id, "NET_OCF", periods)

    if any(x is not None for x in rev + pat + ocf):
        fig, ax = plt.subplots(figsize=(6.4, 3.0), dpi=180)
        xs = list(range(len(periods)))
        w = 0.25

        rev_v = [v or 0.0 for v in rev]
        pat_v = [v or 0.0 for v in pat]
        ocf_v = [v or 0.0 for v in ocf]

        b1 = ax.bar([x - w for x in xs], rev_v, width=w, label="Revenue (Cr)", color="#1E3A8A")
        b2 = ax.bar(xs, pat_v, width=w, label="Restated PAT (Cr)", color="#059669")
        b3 = ax.bar([x + w for x in xs], ocf_v, width=w, label="Operating Cash Flow (Cr)", color="#D97706")

        ax.axhline(0, color="#475569", linewidth=0.9)
        ax.set_xticks(xs)
        ax.set_xticklabels(periods, fontweight="bold")
        ax.set_ylabel("INR Crore")
        ax.set_title(f"{issuer_name} — Revenue, PAT & OCF Trajectory (FY24–FY26)", fontweight="bold", pad=8)
        ax.legend(frameon=True, facecolor="#FFFFFF", edgecolor="#CBD5E1", fontsize=7.5, loc="best")

        for bars in (b1, b2, b3):
            for bar in bars:
                h = bar.get_height()
                if abs(h) > 0.01:
                    va = "bottom" if h >= 0 else "top"
                    off = 3 if h >= 0 else -3
                    ax.annotate(
                        f"{h:.1f}",
                        xy=(bar.get_x() + bar.get_width() / 2, h),
                        xytext=(0, off),
                        textcoords="offset points",
                        ha="center",
                        va=va,
                        fontsize=6.8,
                        color="#0F172A",
                    )

        fig.tight_layout(pad=1.6)
        p1 = CHARTS_DIR / f"chart_fin_{safe_id}_{version}.png"
        fig.savefig(p1, dpi=220, bbox_inches="tight", pad_inches=0.25)
        plt.close(fig)
        charts["financial_trajectory"] = p1

    # ------------------------------------------------------------------
    # Chart 2: Listed Peer P/E Valuation Comparison
    # ------------------------------------------------------------------
    peer_labels: List[str] = []
    peer_pes: List[float] = []
    bar_colors: List[str] = []

    if issuer_pe is not None and issuer_pe > 0:
        peer_labels.append(f"{issuer_name[:22]} (Cap)")
        peer_pes.append(issuer_pe)
        bar_colors.append("#D97706")

    for pr in peers:
        pe_f = _to_float(pr.get("pe_ratio"))
        if pe_f is not None and pe_f > 0:
            short_name = pr["company_name"].replace("Limited", "Ltd.").strip()
            if len(short_name) > 26:
                short_name = short_name[:25] + "…"
            peer_labels.append(short_name)
            peer_pes.append(pe_f)
            bar_colors.append("#1E40AF")

    if len(peer_pes) >= 2:
        fig, ax = plt.subplots(figsize=(6.4, 2.9), dpi=180)
        y_pos = list(range(len(peer_labels)))
        bars = ax.barh(y_pos, peer_pes, color=bar_colors, height=0.58)
        ax.set_yticks(y_pos)
        ax.set_yticklabels(peer_labels, fontsize=8)
        ax.invert_yaxis()
        ax.set_xlabel("Price / Diluted EPS (x)")
        ax.set_title("Peer Valuation Benchmarking — P/E Multiple (x)", fontweight="bold", pad=8)

        max_pe = max(peer_pes) * 1.18
        ax.set_xlim(0, max_pe)
        for bar in bars:
            w_val = bar.get_width()
            ax.annotate(
                f"{w_val:.1f}x",
                xy=(w_val, bar.get_y() + bar.get_height() / 2),
                xytext=(4, 0),
                textcoords="offset points",
                ha="left",
                va="center",
                fontsize=7.5,
                fontweight="bold",
                color="#0F172A",
            )

        fig.tight_layout(pad=1.6)
        p2 = CHARTS_DIR / f"chart_peers_{safe_id}_{version}.png"
        fig.savefig(p2, dpi=220, bbox_inches="tight", pad_inches=0.25)
        plt.close(fig)
        charts["peer_valuation"] = p2

    # ------------------------------------------------------------------
    # Chart 3: Anchor Book Institutional Mix
    # ------------------------------------------------------------------
    tot_anc = anchor_summary.get("total_shares", 0)
    if tot_anc > 0:
        mf_sh = anchor_summary.get("mf_shares", 0)
        ins_sh = anchor_summary.get("ins_shares", 0)
        fpi_sh = anchor_summary.get("fpi_shares", max(0, tot_anc - mf_sh - ins_sh))
        slices = [
            (f"Domestic MFs ({anchor_summary.get('mf_count', 0)})", mf_sh, "#059669"),
            (f"Life Insurers ({anchor_summary.get('ins_count', 0)})", ins_sh, "#2563EB"),
            ("FPIs & Others", fpi_sh, "#64748B"),
        ]
        slices = [s for s in slices if s[1] > 0]
        if slices:
            fig, ax = plt.subplots(figsize=(5.8, 2.7), dpi=180)
            ax.pie(
                [s[1] for s in slices],
                labels=[f"{s[0]}\n{100.0 * s[1] / tot_anc:.2f}%" for s in slices],
                colors=[s[2] for s in slices],
                startangle=140,
                wedgeprops={"width": 0.45, "edgecolor": "#FFFFFF", "linewidth": 1.5},
                textprops={"fontsize": 8},
            )
            ax.set_title(
                f"Anchor Book Mix ({anchor_summary.get('all_count', 0)} Investors | {tot_anc:,} Shares)",
                fontweight="bold",
                pad=6,
            )
            fig.tight_layout(pad=1.6)
            p3 = CHARTS_DIR / f"chart_anchor_{safe_id}_{version}.png"
            fig.savefig(p3, dpi=220, bbox_inches="tight", pad_inches=0.25)
            plt.close(fig)
            charts["anchor_mix"] = p3

    return charts

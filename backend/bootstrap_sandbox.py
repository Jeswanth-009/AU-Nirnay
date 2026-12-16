from __future__ import annotations

from pathlib import Path
from typing import Dict

import pymupdf

from backend.db import ROOT, ensure_deal, init_all_tables
from backend.phase1_run import ingest_single_document
from backend.phase2_engine import run_phase2
from backend.phase3_ocr_and_ic import run_phase3
from eval.run_unseen_ipo_and_benchmark import build_unseen_ipo_rhp


def _build_apex_drhp(dest_pdf: Path) -> Path:
    """Builds earlier Aug 2026 DRHP so DRHP -> RHP Filing Drift shows live downward revisions."""
    doc = pymupdf.open()
    p1 = doc.new_page(width=595, height=842)
    p1.insert_text((160, 65), "DRAFT RED HERRING PROSPECTUS", fontsize=14, fontname="hebo")
    p1.insert_text((215, 90), "Dated August 12, 2026", fontsize=10, fontname="helv")
    p1.insert_text((130, 145), "APEX PRECISION AERO LIMITED", fontsize=15, fontname="hebo")
    p1.insert_text((45, 200), "INITIAL PUBLIC OFFER OF UP TO 7,000,000 EQUITY SHARES OF FACE VALUE OF Rs. 10 EACH", fontsize=10, fontname="helv")
    p1.insert_text((45, 230), "COMPRISING A FRESH ISSUE OF UP TO 4,500,000 EQUITY SHARES AND AN OFFER FOR SALE", fontsize=10, fontname="helv")
    p1.insert_text((45, 250), "OF UP TO 2,500,000 EQUITY SHARES BY SELLING SHAREHOLDERS.", fontsize=10, fontname="helv")
    p1.insert_text((285, 795), "1", fontsize=9.5, fontname="helv")

    p2 = doc.new_page(width=595, height=842)
    p2.insert_text((50, 70), "SUMMARY FINANCIAL INFORMATION", fontsize=13, fontname="hebo")
    p2.insert_text((50, 110), "Confirmed Order Book as of March 31, 2026 stood at Rs. 6,180.00 million across civil and defence aero-structures.", fontsize=10, fontname="helv")
    p2.insert_text((285, 795), "11", fontsize=9.5, fontname="helv")

    dest_pdf.parent.mkdir(parents=True, exist_ok=True)
    doc.save(dest_pdf)
    doc.close()
    return dest_pdf


def _build_apex_anchor_letter(dest_pdf: Path) -> Path:
    """Builds BSE/NSE Anchor Intimation Letter so all 3 browser charts & SEBI Nov 2025 checks render live."""
    doc = pymupdf.open()
    p1 = doc.new_page(width=595, height=842)
    p1.insert_text((145, 55), "ANCHOR INVESTOR ALLOCATION INTIMATION", fontsize=13, fontname="hebo")
    p1.insert_text((130, 78), "APEX PRECISION AERO LIMITED — Dated October 24, 2026", fontsize=10, fontname="helv")
    p1.insert_text(
        (42, 112),
        "The IPO Committee has finalized allocation of 1,800,000 Equity Shares to Anchor Investors at Anchor Investor Allocation Price of Rs. 260.00 per Equity Share.",
        fontsize=9.5,
        fontname="helv",
    )

    # Table 1: All Anchor Investors (1,800,000 shares @ Rs. 260 = Rs. 46.80 Cr)
    allocations = [
        (1, "SBI Mutual Fund — SBI Contra Fund", 420000),
        (2, "ICICI Prudential Technology & Manufacturing Fund", 310000),
        (3, "HDFC Life Insurance Company Limited", 185000),
        (4, "Nomura India Investment Fund Mother Fund", 245000),
        (5, "Government Pension Fund Global (Norges Bank)", 220000),
        (6, "Nippon Life India Trustee Ltd — Small Cap Fund", 190000),
        (7, "Goldman Sachs Funds — India Equity Portfolio", 140000),
        (8, "Axis Mutual Fund — Axis Growth Opportunities Fund", 90000),
    ]
    y = 152
    p1.insert_text((42, y), "S.No   Name of Anchor Investor                              Equity Shares Allocated", fontsize=9, fontname="hebo")
    y += 18
    for sno, inv, sh in allocations:
        p1.insert_text((42, y), f"{sno:<6} {inv:<52} {sh:>12,}", fontsize=8.8, fontname="cour")
        y += 16
    p1.insert_text((42, y + 6), f"{'Total':<59} {'1,800,000':>12}", fontsize=9, fontname="hebo")

    # Table 2: Domestic Mutual Funds (1,010,000 shares = 56.11% >= 33.33% SEBI Nov 2025 floor)
    y += 34
    p1.insert_text((42, y), "Domestic Mutual Funds Allocation Summary", fontsize=9.5, fontname="hebo")
    y += 16
    for idx, (inv, sh) in enumerate(
        [
            ("SBI Mutual Fund — SBI Contra Fund", 420000),
            ("ICICI Prudential Technology & Manufacturing Fund", 310000),
            ("Nippon Life India Trustee Ltd — Small Cap Fund", 190000),
            ("Axis Mutual Fund — Axis Growth Opportunities Fund", 90000),
        ],
        start=1,
    ):
        p1.insert_text((42, y), f"{idx:<6} {inv:<52} {sh:>12,}", fontsize=8.8, fontname="cour")
        y += 15
    p1.insert_text((42, y + 4), f"{'Total Domestic Mutual Funds':<59} {'1,010,000':>12}", fontsize=9, fontname="hebo")

    # Table 3: Life Insurers & Pension Funds (185,000 shares = 10.28% >= 6.67% SEBI Nov 2025 floor)
    y += 30
    p1.insert_text((42, y), "Domestic Life Insurance Companies & Pension Funds Allocation", fontsize=9.5, fontname="hebo")
    y += 16
    p1.insert_text((42, y), f"{1:<6} {'HDFC Life Insurance Company Limited':<52} {'185,000':>12}", fontsize=8.8, fontname="cour")
    p1.insert_text((42, y + 18), f"{'Total Life Insurers & Pension Funds':<59} {'185,000':>12}", fontsize=9, fontname="hebo")

    dest_pdf.parent.mkdir(parents=True, exist_ok=True)
    doc.save(dest_pdf)
    doc.close()
    return dest_pdf


def bootstrap_if_empty(app_mode: str = "LOCAL") -> Dict[str, str]:
    """
    When running in a fresh container / Render Sandbox with zero ingested documents,
    generates and compiles a complete 3-document demo deal (DRHP + RHP + Anchor Letter)
    so all 3 Recharts graphs, DRHP->RHP Filing Drift, SEBI Nov 2025 Anchor Overhang,
    PDF.js BBox highlighting, 25/25 LibreOffice parity, and all 4 deliverables work immediately.
    """
    conn = init_all_tables()
    doc_cnt = conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
    if doc_cnt > 0:
        conn.close()
        return {"bootstrapped": "false", "reason": f"DB already has {doc_cnt} document(s)"}

    demo_dir = ROOT / "data" / "sandbox_demo"
    demo_dir.mkdir(parents=True, exist_ok=True)
    drhp_pdf = _build_apex_drhp(demo_dir / "Apex_Precision_Aero_DRHP.pdf")
    rhp_pdf = build_unseen_ipo_rhp(demo_dir / "Apex_Precision_Aero_RHP.pdf")
    anc_pdf = _build_apex_anchor_letter(demo_dir / "Apex_Precision_Aero_Anchor.pdf")

    deal_id = "APEX-AERO-2026"
    ensure_deal(conn, deal_id, "Apex Precision Aero Ltd.", "2026-10-25", "MAINBOARD", "v1.0")
    ingest_single_document(conn, deal_id, drhp_pdf, version="v1.0", doc_id="APEX-DOC-DRHP", doc_type_override="DRHP", confidentiality="PUBLIC", actor_id="sandbox_bootstrap", verbose=False)
    ingest_single_document(conn, deal_id, rhp_pdf, version="v1.0", doc_id="APEX-DOC-RHP", doc_type_override="RHP", confidentiality="PUBLIC", actor_id="sandbox_bootstrap", verbose=False)
    ingest_single_document(conn, deal_id, anc_pdf, version="v1.0", doc_id="APEX-DOC-ANC", doc_type_override="ANCHOR_LETTER", confidentiality="PUBLIC", actor_id="sandbox_bootstrap", verbose=False)
    conn.close()

    p2 = run_phase2(deal_id=deal_id, version="v1.0", actor_id="sandbox_bootstrap", verbose=False)
    p3 = run_phase3(deal_id=deal_id, version="v1.0", actor_id="sandbox_bootstrap", use_llm=False, verbose=False)
    return {
        "bootstrapped": "true",
        "mode": app_mode,
        "deal_id": deal_id,
        "parity": f"{p2['parity_passed']}/{p2['parity_total']}",
        "charts": str(list((p3.get("charts") or {}).keys())),
        "pdf_ready": str(bool(p3.get("pdf_path"))),
    }

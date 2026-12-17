from __future__ import annotations

from pathlib import Path
from typing import Dict, List

import pymupdf

from backend.db import ROOT, ensure_deal, init_all_tables
from backend.phase1_run import ingest_single_document
from backend.phase2_engine import run_phase2
from backend.phase3_ocr_and_ic import run_phase3
from backend.rhp_copilot import _ensure_doc_pages_cached


def _draw_grid_table(
    page: pymupdf.Page,
    col_xs: List[float],
    top_y: float,
    row_h: float,
    headers: List[str],
    rows: List[List[str]],
    font_size: float = 8.0,
) -> float:
    """Draws real vector grid lines so pdfplumber.extract_tables() parses every cell reliably."""
    total_rows = 1 + len(rows)
    row_ys = [top_y + i * row_h for i in range(total_rows + 1)]
    for y in row_ys:
        page.draw_line((col_xs[0], y), (col_xs[-1], y))
    for x in col_xs:
        page.draw_line((x, row_ys[0]), (x, row_ys[-1]))

    for ci, h in enumerate(headers):
        page.insert_text((col_xs[ci] + 4, top_y + row_h * 0.68), h, fontsize=font_size, fontname="hebo")

    for ri, rdata in enumerate(rows):
        y_txt = top_y + (ri + 1) * row_h + row_h * 0.68
        for ci, val in enumerate(rdata):
            page.insert_text((col_xs[ci] + 4, y_txt), str(val), fontsize=font_size, fontname="helv")

    return row_ys[-1]


def _build_apex_drhp(dest_pdf: Path) -> Path:
    """Builds earlier Aug 2026 DRHP so DRHP -> RHP Filing Drift surfaces live downward revisions."""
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
    p2.insert_text((210, 70), "TABLE OF CONTENTS", fontsize=13, fontname="hebo")
    p2.insert_text((50, 120), "SUMMARY FINANCIAL INFORMATION", fontsize=10.5, fontname="helv")
    p2.insert_text((500, 120), "3", fontsize=10.5, fontname="helv")

    p3 = doc.new_page(width=595, height=842)
    p3.insert_text((50, 70), "SUMMARY FINANCIAL INFORMATION", fontsize=13, fontname="hebo")
    p3.insert_text(
        (50, 110),
        "Confirmed Order Book as of March 31, 2026 stood at Rs. 6,180.00 million across civil and defence aero-structures.",
        fontsize=10,
        fontname="helv",
    )
    p3.insert_text((285, 795), "3", fontsize=9.5, fontname="helv")

    dest_pdf.parent.mkdir(parents=True, exist_ok=True)
    doc.save(dest_pdf)
    doc.close()
    return dest_pdf


def _build_apex_rhp(dest_pdf: Path) -> Path:
    """
    Builds a self-contained 23-page unseen IPO RHP (Apex Precision Aero Ltd.) with:
      - Drawn-grid Peer Valuation table (unlocks peer_valuation chart)
      - Realistic forensic red flags (FY26 OCF -185.40 Mn vs PAT 555.00 Mn, 211.7d NWC, Q1 stub loss -2.15 EPS)
      - Exact Balance Sheet & Cash Flow tie-outs (0.000 Cr delta)
    """
    doc = pymupdf.open()

    def new_pg(printed_num: int | None = None) -> pymupdf.Page:
        p = doc.new_page(width=595, height=842)
        if printed_num is not None:
            p.insert_text((285, 795), str(printed_num), fontsize=9.5, fontname="helv")
        return p

    # PDF p.1: Cover Page
    p1 = new_pg(None)
    p1.insert_text((175, 65), "RED HERRING PROSPECTUS", fontsize=14, fontname="hebo")
    p1.insert_text((215, 90), "Dated October 22, 2026", fontsize=10, fontname="helv")
    p1.insert_text((130, 145), "APEX PRECISION AERO LIMITED", fontsize=15, fontname="hebo")
    p1.insert_text((45, 200), "INITIAL PUBLIC OFFER OF UP TO 6,000,000 EQUITY SHARES OF FACE VALUE OF Rs. 10 EACH", fontsize=10, fontname="helv")
    p1.insert_text((45, 230), "COMPRISING A FRESH ISSUE OF UP TO 4,500,000 EQUITY SHARES AND AN OFFER FOR SALE", fontsize=10, fontname="helv")
    p1.insert_text((45, 250), "OF UP TO 1,500,000 EQUITY SHARES BY SELLING SHAREHOLDERS.", fontsize=10, fontname="helv")
    p1.insert_text((45, 290), "Price Band: Rs. 240 to Rs. 260 per Equity Share of face value of Rs. 10 each.", fontsize=10.5, fontname="hebo")
    p1.insert_text((45, 325), "Proposed listing on NSE Mainboard and BSE Mainboard.", fontsize=10, fontname="helv")

    # PDF p.2: Table of Contents
    p2 = new_pg(None)
    p2.insert_text((210, 70), "TABLE OF CONTENTS", fontsize=13, fontname="hebo")
    toc_rows = [
        ("RISK FACTORS", 10),
        ("SUMMARY FINANCIAL INFORMATION", 11),
        ("CAPITAL STRUCTURE", 12),
        ("OBJECTS OF THE OFFER", 13),
        ("BASIS FOR OFFER PRICE", 14),
        ("OUR BUSINESS", 16),
        ("RESTATED CONSOLIDATED FINANCIAL STATEMENTS", 18),
        ("MANAGEMENT'S DISCUSSION AND ANALYSIS", 22),
        ("OUTSTANDING LITIGATION", 23),
    ]
    y = 120
    for title, pg_no in toc_rows:
        p2.insert_text((50, y), title, fontsize=10.5, fontname="helv")
        p2.insert_text((500, y), str(pg_no), fontsize=10.5, fontname="helv")
        y += 28

    for i in range(3, 10):
        pf = new_pg(i)
        pf.insert_text((50, 80), f"GENERAL INFORMATION & DEFINITIONS (Section {i})", fontsize=10, fontname="helv")

    # PDF p.10: Risk Factors + Credit Rating
    p10 = new_pg(10)
    p10.insert_text((50, 70), "RISK FACTORS", fontsize=13, fontname="hebo")
    p10.insert_text((50, 110), "1. Top three aerospace OEM customers contributed 61.40% of our FY26 revenue from operations; loss of any single program would adversely affect our business.", fontsize=9.5, fontname="helv")
    p10.insert_text((50, 150), "2. Negative operating cash flows of Rs. (185.40) million in FY26 reflect milestone receivables and strategic titanium forging inventory build-up.", fontsize=9.5, fontname="helv")
    p10.insert_text((50, 190), "3. As on the date of this RHP, our banking facilities carry an ICRA A-/Stable long-term credit rating.", fontsize=9.5, fontname="helv")

    # PDF p.11: Summary Financial Information
    p11 = new_pg(11)
    p11.insert_text((50, 70), "SUMMARY FINANCIAL INFORMATION", fontsize=13, fontname="hebo")
    p11.insert_text((50, 110), "Confirmed Order Book as of March 31, 2026 stood at Rs. 5,455.00 million across civil and defence aero-structures.", fontsize=10, fontname="helv")

    # PDF p.12: Capital Structure
    p12 = new_pg(12)
    p12.insert_text((50, 70), "CAPITAL STRUCTURE", fontsize=13, fontname="hebo")
    p12.insert_text((50, 120), "ISSUED, SUBSCRIBED AND PAID-UP SHARE CAPITAL BEFORE THE OFFER", fontsize=10, fontname="hebo")
    p12.insert_text((50, 145), "17,500,000 Equity Shares of face value of Rs. 10 each", fontsize=10, fontname="helv")
    p12.insert_text((50, 195), "ISSUED, SUBSCRIBED AND PAID-UP SHARE CAPITAL AFTER THE OFFER", fontsize=10, fontname="hebo")
    p12.insert_text((50, 220), "22,000,000 Equity Shares of face value of Rs. 10 each", fontsize=10, fontname="helv")

    # PDF p.13: Objects of the Offer
    p13 = new_pg(13)
    p13.insert_text((50, 70), "OBJECTS OF THE OFFER", fontsize=13, fontname="hebo")
    p13.insert_text((50, 110), "The Offer comprises a Fresh Issue of 4,500,000 Equity Shares and an Offer for Sale of 1,500,000 Equity Shares.", fontsize=10, fontname="helv")
    p13.insert_text((50, 145), "Net Proceeds from the Fresh Issue will fund precision 5-axis machining capacity expansion in Bengaluru and repayment of term debt.", fontsize=10, fontname="helv")

    # PDF p.14-15: Basis for Offer Price + Drawn Grid Listed Industry Peers Table
    p14 = new_pg(14)
    p14.insert_text((50, 70), "BASIS FOR OFFER PRICE", fontsize=13, fontname="hebo")
    p14.insert_text((50, 105), "Comparison of accounting ratios with listed industry peers (Rs. in million, except per share data):", fontsize=10, fontname="hebo")
    p14.insert_text((50, 130), "P/E ratios are computed based on closing market price on NSE as on October 18, 2026.", fontsize=9.5, fontname="helv")

    _draw_grid_table(
        page=p14,
        col_xs=[35, 190, 255, 315, 370, 415, 470, 520, 565],
        top_y=155,
        row_h=28,
        headers=["Name of the Company", "Basis", "Revenue", "Face Value", "P/E", "Diluted EPS", "RoNW (%)", "NAV"],
        rows=[
            ["MTAR Technologies Limited", "Consolidated", "6820.40", "10", "64.20", "24.50", "12.40", "225.80"],
            ["Azad Engineering Limited", "Consolidated", "4580.10", "2", "82.15", "18.90", "14.10", "148.60"],
            ["Dynamatic Technologies Limited", "Consolidated", "14290.00", "10", "51.40", "112.30", "11.80", "980.40"],
            ["Data Patterns (India) Limited", "Consolidated", "7083.50", "2", "87.29", "39.49", "14.69", "310.08"],
        ],
        font_size=7.6,
    )

    p15 = new_pg(15)
    p15.insert_text((50, 70), "BASIS FOR OFFER PRICE (CONTINUED)", fontsize=11, fontname="hebo")

    # PDF p.16-17: Our Business
    p16 = new_pg(16)
    p16.insert_text((50, 70), "OUR BUSINESS", fontsize=13, fontname="hebo")
    p16.insert_text((50, 110), "We design and manufacture high-precision aero-engine components, actuator housings, and satellite propulsion valves for global OEMs.", fontsize=10, fontname="helv")
    p16.insert_text((50, 145), "Our Company operates two AS9100D-certified manufacturing facilities in Bengaluru with 48 multi-axis CNC machining centres and exports to 14 countries.", fontsize=10, fontname="helv")
    p17 = new_pg(17)
    p17.insert_text((50, 70), "OUR BUSINESS — COMPETITIVE STRENGTHS", fontsize=11, fontname="hebo")

    def write_fin_table(page: pymupdf.Page, title: str, rows: List[tuple]) -> None:
        page.insert_text((45, 65), title, fontsize=12, fontname="hebo")
        page.insert_text((45, 85), "(Rs. in million, except EPS)", fontsize=9, fontname="helv")
        page.insert_text((45, 110), "Particulars", fontsize=9.5, fontname="hebo")
        page.insert_text((260, 110), "June 30, 2026", fontsize=8.8, fontname="hebo")
        page.insert_text((345, 110), "March 31, 2026", fontsize=8.8, fontname="hebo")
        page.insert_text((430, 110), "March 31, 2025", fontsize=8.8, fontname="hebo")
        page.insert_text((512, 110), "March 31, 2024", fontsize=8.8, fontname="hebo")
        y = 136
        for item in rows:
            lbl = item[0]
            page.insert_text((45, y), lbl, fontsize=9.2, fontname="hebo" if len(item) == 1 else "helv")
            if len(item) == 5:
                for col_x, val_s in zip((265, 350, 435, 515), item[1:]):
                    page.insert_text((col_x, y), val_s, fontsize=9.2, fontname="helv")
            y += 23

    # PDF p.18: Restated Balance Sheet (Exact tie-out: Equity 2850.00 + Liab 1250.00 == Assets 4100.00)
    p18 = new_pg(18)
    write_fin_table(p18, "RESTATED CONSOLIDATED BALANCE SHEET", [
        ("Non-Current Assets",),
        ("Intangible Assets", "185.00", "180.00", "150.00", "120.00"),
        ("Current Assets",),
        ("Inventories", "1,180.00", "1,120.00", "710.00", "540.00"),
        ("Trade Receivables", "1,120.00", "1,070.00", "680.00", "520.00"),
        ("Cash and Cash Equivalents", "240.00", "310.00", "240.00", "190.00"),
        ("Other Bank Balances", "110.00", "120.00", "90.00", "70.00"),
        ("Total Assets", "4,180.00", "4,100.00", "3,450.00", "2,920.00"),
        ("Equity",),
        ("Total Equity", "2,812.00", "2,850.00", "2,290.00", "1,850.00"),
        ("Non-Current Liabilities",),
        ("Borrowings", "410.00", "420.00", "460.00", "480.00"),
        ("Current Liabilities",),
        ("Borrowings", "265.00", "210.00", "190.00", "170.00"),
        ("Trade Payables", "395.00", "380.00", "310.00", "260.00"),
        ("Total Current Liabilities", "958.00", "830.00", "700.00", "590.00"),
        ("Total Liabilities", "1,368.00", "1,250.00", "1,160.00", "1,070.00"),
        ("Total Equity and Liabilities", "4,180.00", "4,100.00", "3,450.00", "2,920.00"),
    ])

    # PDF p.19: Restated Statement of Profit and Loss (Q1 FY27 stub loss -2.15 EPS for NM guard)
    p19 = new_pg(19)
    write_fin_table(p19, "RESTATED CONSOLIDATED STATEMENT OF PROFIT AND LOSS", [
        ("Revenue from Operations", "540.00", "3,120.00", "2,540.00", "2,010.00"),
        ("Other Income", "9.00", "45.00", "35.00", "28.00"),
        ("Total Income", "549.00", "3,165.00", "2,575.00", "2,038.00"),
        ("Cost of Materials Consumed", "260.00", "1,310.00", "1,080.00", "870.00"),
        ("Changes in Inventories", "(12.00)", "(30.00)", "(20.00)", "(15.00)"),
        ("Employee Benefits Expense", "145.00", "540.00", "450.00", "370.00"),
        ("Finance Costs", "18.00", "58.00", "64.00", "68.00"),
        ("Depreciation and Amortisation", "44.00", "162.00", "138.00", "115.00"),
        ("Other Expenses", "142.00", "385.00", "323.00", "270.00"),
        ("Total Expenses", "597.00", "2,425.00", "2,035.00", "1,678.00"),
        ("Restated Profit before Tax", "(48.00)", "740.00", "540.00", "360.00"),
        ("Restated Profit for the Year", "(37.60)", "555.00", "405.00", "270.00"),
        ("Diluted EPS", "(2.15)", "31.71", "23.14", "15.43"),
    ])

    # PDF p.20: Restated Statement of Cash Flows (FY26 OCF -185.40 vs PAT 555.00; exact tie-out 0.000 Cr)
    p20 = new_pg(20)
    write_fin_table(p20, "RESTATED CONSOLIDATED STATEMENT OF CASH FLOWS", [
        ("Cash flow from Operating Activities",),
        ("Net Cash from Operating Activities (A)", "(62.00)", "(185.40)", "360.00", "245.00"),
        ("Cash flow from Investing Activities",),
        ("Net Cash used in Investing Activities (B)", "(48.00)", "(142.60)", "(240.00)", "(180.00)"),
        ("Cash flow from Financing Activities",),
        ("Net Cash from Financing Activities (C)", "40.00", "398.00", "(70.00)", "(45.00)"),
        ("Net Increase/(Decrease) in cash & cash equivalents", "(70.00)", "70.00", "50.00", "20.00"),
        ("Cash and cash equivalents at the end of the year", "240.00", "310.00", "240.00", "190.00"),
    ])

    p21 = new_pg(21)
    p21.insert_text((50, 70), "NOTES TO RESTATED CONSOLIDATED FINANCIAL STATEMENTS", fontsize=11, fontname="hebo")

    p22 = new_pg(22)
    p22.insert_text((50, 70), "MANAGEMENT'S DISCUSSION AND ANALYSIS", fontsize=13, fontname="hebo")
    p22.insert_text((50, 110), "Revenue from operations grew 22.83% YoY in FY26 driven by European civil aviation Tier-1 deliveries, while working capital expanded to 211.7 days.", fontsize=10, fontname="helv")

    p23 = new_pg(23)
    p23.insert_text((50, 70), "OUTSTANDING LITIGATION AND MATERIAL DEVELOPMENTS", fontsize=13, fontname="hebo")
    p23.insert_text((50, 110), "There are 2 indirect tax proceedings involving the Company with an aggregate quantifiable amount of Rs. 14.80 million and zero criminal cases.", fontsize=10, fontname="helv")

    dest_pdf.parent.mkdir(parents=True, exist_ok=True)
    doc.save(dest_pdf)
    doc.close()
    return dest_pdf


def _build_apex_anchor_letter(dest_pdf: Path) -> Path:
    """
    Builds a drawn-grid BSE/NSE Anchor Intimation Letter so pdfplumber extracts all 3
    Anchor tables cleanly and renders the anchor_mix chart + SEBI Nov 2025 checks.
    """
    doc = pymupdf.open()
    p1 = doc.new_page(width=595, height=842)
    p1.insert_text((145, 45), "ANCHOR INVESTOR ALLOCATION INTIMATION", fontsize=13, fontname="hebo")
    p1.insert_text((130, 65), "APEX PRECISION AERO LIMITED — Dated October 24, 2026", fontsize=10, fontname="helv")
    p1.insert_text(
        (40, 92),
        "The IPO Committee has finalized allocation of 1,800,000 Equity Shares to Anchor Investors at Anchor Investor Allocation Price of Rs. 260.00 per Equity Share.",
        fontsize=9.0,
        fontname="helv",
    )

    # Table 1: All Anchor Investors (1,800,000 shares @ Rs. 260 = Rs. 46.80 Cr)
    p1.insert_text((40, 118), "Part A: Details of Anchor Investor Allocation", fontsize=9.5, fontname="hebo")
    y1 = _draw_grid_table(
        page=p1,
        col_xs=[40, 78, 375, 475, 555],
        top_y=124,
        row_h=21,
        headers=["S.No", "Name of Anchor Investor", "Shares Allocated", "% of Anchor"],
        rows=[
            ["1", "SBI Mutual Fund — SBI Contra Fund", "420,000", "23.33%"],
            ["2", "ICICI Prudential Technology & Manufacturing Fund", "310,000", "17.22%"],
            ["3", "HDFC Life Insurance Company Limited", "185,000", "10.28%"],
            ["4", "Nomura India Investment Fund Mother Fund", "245,000", "13.61%"],
            ["5", "Government Pension Fund Global (Norges Bank)", "220,000", "12.22%"],
            ["6", "Nippon Life India Trustee Ltd — Small Cap Fund", "190,000", "10.56%"],
            ["7", "Goldman Sachs Funds — India Equity Portfolio", "140,000", "7.78%"],
            ["8", "Axis Mutual Fund — Axis Growth Opportunities Fund", "90,000", "5.00%"],
            ["", "Total", "1,800,000", "100.00%"],
        ],
        font_size=8.0,
    )

    # Table 2: Domestic Mutual Funds (1,010,000 shares = 56.11% >= 33.33% SEBI Nov 2025 floor)
    y2_top = y1 + 26
    p1.insert_text((40, y2_top - 6), "Part B: Domestic Mutual Funds Allocation Summary", fontsize=9.5, fontname="hebo")
    y2 = _draw_grid_table(
        page=p1,
        col_xs=[40, 78, 375, 475, 555],
        top_y=y2_top,
        row_h=20,
        headers=["S.No", "Name of Mutual Fund Scheme", "Shares Allocated", "% of Anchor"],
        rows=[
            ["1", "SBI Mutual Fund — SBI Contra Fund", "420,000", "23.33%"],
            ["2", "ICICI Prudential Technology & Manufacturing Fund", "310,000", "17.22%"],
            ["3", "Nippon Life India Trustee Ltd — Small Cap Fund", "190,000", "10.56%"],
            ["4", "Axis Mutual Fund — Axis Growth Opportunities Fund", "90,000", "5.00%"],
            ["", "Total Domestic Mutual Funds", "1,010,000", "56.11%"],
        ],
        font_size=8.0,
    )

    # Table 3: Domestic Life Insurers & Pension Funds (185,000 shares = 10.28% >= 6.67% SEBI Nov 2025 floor)
    y3_top = y2 + 26
    p1.insert_text((40, y3_top - 6), "Part C: Domestic Life Insurance Companies & Pension Funds Allocation", fontsize=9.5, fontname="hebo")
    _draw_grid_table(
        page=p1,
        col_xs=[40, 78, 375, 475, 555],
        top_y=y3_top,
        row_h=20,
        headers=["S.No", "Name of Life Insurance / Pension Fund", "Shares Allocated", "% of Anchor"],
        rows=[
            ["1", "HDFC Life Insurance Company Limited", "185,000", "10.28%"],
            ["", "Total Life Insurers & Pension Funds", "185,000", "10.28%"],
        ],
        font_size=8.0,
    )

    dest_pdf.parent.mkdir(parents=True, exist_ok=True)
    doc.save(dest_pdf)
    doc.close()
    return dest_pdf


PUBLIC_SKIP_TOKENS = ("restricted", "policy", "cme", "pillar", "internal", "sample", "confidential")


def _detect_public_tonbo_type(filename: str) -> str:
    low = filename.lower()
    if "anchor" in low:
        return "ANCHOR_LETTER"
    if "drhp" in low:
        return "DRHP"
    if "price" in low and "band" in low:
        return "PRICE_BAND_AD"
    if "rating" in low:
        return "RATING_RATIONALE"
    return "AUTO"


def _bootstrap_public_tonbo(conn) -> Dict[str, str] | None:
    """
    Pre-bakes TONBO-2026 strictly from public SEBI/BSE filings present in data/tonbo/.
    Skips any internal/restricted policy or CME documents so SANDBOX stays 100% public-safe.
    """
    tonbo_dir = ROOT / "data" / "tonbo"
    if not tonbo_dir.exists():
        return None

    public_pdfs = sorted(
        p for p in tonbo_dir.glob("*.pdf")
        if not any(tok in p.name.lower() for tok in PUBLIC_SKIP_TOKENS)
    )
    if not public_pdfs:
        return None

    deal_id = "TONBO-2026"
    ensure_deal(conn, deal_id, "Tonbo Imaging India Limited", "2026-10-16", "MAINBOARD", "v1.0")

    ingested = 0
    for idx, pdf_path in enumerate(public_pdfs, start=1):
        dtype = _detect_public_tonbo_type(pdf_path.name)
        ingest_single_document(
            conn,
            deal_id,
            pdf_path,
            version="v1.0",
            doc_id=f"TONBO-PUB-{idx:02d}",
            doc_type_override=dtype,
            confidentiality="PUBLIC",
            actor_id="sandbox_bootstrap",
            verbose=False,
        )
        ingested += 1

    # Pre-index RHP/DRHP pages into SQLite document_pages_cache during Docker build
    # so Ask RHP Copilot answers in <150ms on Render's 512MB runtime without re-parsing 554 pages
    primary_docs = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM documents WHERE deal_id=? AND detected_type IN ('RHP', 'DRHP') AND primary_evidence_allowed=1",
            (deal_id,),
        ).fetchall()
    ]
    cached_pages = sum(_ensure_doc_pages_cached(conn, d) for d in primary_docs)
    conn.commit()

    p2 = run_phase2(deal_id=deal_id, version="v1.0", actor_id="sandbox_bootstrap", verbose=False)
    p3 = run_phase3(deal_id=deal_id, version="v1.0", actor_id="sandbox_bootstrap", use_llm=False, verbose=False)

    # Seed public scanned Price Band Ad OCR crop if bundled in data/tonbo/
    pb_pdf = tonbo_dir / "TIIL_Price Band Ad_FE_12.10.2026.pdf"
    if pb_pdf.exists():
        from backend.db import CROPS_DIR
        from backend.organizer_parsers import parse_price_band_ad

        pb = parse_price_band_ad(pb_pdf, crops_dir=CROPS_DIR)
        if pb.get("crop_png"):
            conn2 = init_all_tables()
            conn2.execute(
                """
                INSERT OR IGNORE INTO ocr_review_items
                    (item_id, deal_id, version, source_file, pdf_page, clause_anchor,
                     extracted_text, extracted_value, s_ocr, s_agree, s_tie_out,
                     confidence, crop_png_path, validation_status)
                VALUES (?, ?, 'v1.0', ?, 1, 'STATUTORY_PRICE_BAND_AD',
                        'PRICE BAND: RS. 665 TO RS. 700 PER EQUITY SHARE | BID LOT: 21 SHARES',
                        '665 - 700', 0.96, 1.0, 1.0, 0.84, ?, 'NEEDS_REVIEW')
                """,
                ("OCR-PB-TONBO-01", deal_id, pb_pdf.name, pb["crop_png"]),
            )
            conn2.commit()
            conn2.close()

    return {
        "deal_id": deal_id,
        "docs": str(ingested),
        "cached_pages": str(cached_pages),
        "parity": f"{p2['parity_passed']}/{p2['parity_total']}",
        "charts": str(list((p3.get("charts") or {}).keys())),
        "pdf_ready": str(bool(p3.get("pdf_path"))),
    }


def bootstrap_if_empty(app_mode: str = "LOCAL") -> Dict[str, str]:
    """
    When running in a fresh container / Render Sandbox with zero ingested documents,
    pre-bakes:
      1. Sanitized public TONBO-2026 (if public RHP/DRHP/Anchor PDFs are bundled in data/tonbo/)
      2. Full 3-document synthetic APEX-AERO-2026 (multi-issuer proof)
    """
    conn = init_all_tables()
    doc_cnt = conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
    if doc_cnt > 0:
        conn.close()
        return {"bootstrapped": "false", "reason": f"DB already has {doc_cnt} document(s)"}

    tonbo_res = _bootstrap_public_tonbo(conn)

    demo_dir = ROOT / "data" / "sandbox_demo"
    demo_dir.mkdir(parents=True, exist_ok=True)
    drhp_pdf = _build_apex_drhp(demo_dir / "Apex_Precision_Aero_DRHP.pdf")
    rhp_pdf = _build_apex_rhp(demo_dir / "Apex_Precision_Aero_RHP.pdf")
    anc_pdf = _build_apex_anchor_letter(demo_dir / "Apex_Precision_Aero_Anchor.pdf")

    deal_id = "APEX-AERO-2026"
    ensure_deal(conn, deal_id, "Apex Precision Aero Ltd.", "2026-10-25", "MAINBOARD", "v1.0")

    ingest_single_document(conn, deal_id, drhp_pdf, version="v1.0", doc_id="APEX-DOC-DRHP", doc_type_override="DRHP", confidentiality="PUBLIC", actor_id="sandbox_bootstrap", verbose=False)
    ingest_single_document(conn, deal_id, rhp_pdf, version="v1.0", doc_id="APEX-DOC-RHP", doc_type_override="RHP", confidentiality="PUBLIC", actor_id="sandbox_bootstrap", verbose=False)
    ingest_single_document(conn, deal_id, anc_pdf, version="v1.0", doc_id="APEX-DOC-ANC", doc_type_override="ANCHOR_LETTER", confidentiality="PUBLIC", actor_id="sandbox_bootstrap", verbose=False)

    apex_rhps = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM documents WHERE deal_id=? AND detected_type IN ('RHP', 'DRHP')",
            (deal_id,),
        ).fetchall()
    ]
    for d in apex_rhps:
        _ensure_doc_pages_cached(conn, d)
    conn.close()

    p2 = run_phase2(deal_id=deal_id, version="v1.0", actor_id="sandbox_bootstrap", verbose=False)
    p3 = run_phase3(deal_id=deal_id, version="v1.0", actor_id="sandbox_bootstrap", use_llm=False, verbose=False)
    return {
        "bootstrapped": "true",
        "mode": app_mode,
        "tonbo": str(tonbo_res),
        "apex_deal_id": deal_id,
        "apex_parity": f"{p2['parity_passed']}/{p2['parity_total']}",
        "apex_charts": str(list((p3.get("charts") or {}).keys())),
        "apex_pdf_ready": str(bool(p3.get("pdf_path"))),
    }

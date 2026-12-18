from __future__ import annotations

from typing import Any, Dict, List

from docx import Document
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import nsdecls
from docx.shared import Inches, Pt, RGBColor

AU_PURPLE = RGBColor(0x42, 0x26, 0x5E)
AU_ORANGE = RGBColor(0xEC, 0x69, 0x1F)
DARK_TEXT = RGBColor(0x1E, 0x1B, 0x29)


def _shade_cell(cell, hex_color: str) -> None:
    shading = parse_xml(f'<w:shd {nsdecls("w")} w:fill="{hex_color}"/>')
    cell._tc.get_or_add_tcPr().append(shading)


def _style_table_header(row, bg_hex: str = "42265E") -> None:
    for cell in row.cells:
        _shade_cell(cell, bg_hex)
        for p in cell.paragraphs:
            for r in p.runs:
                r.bold = True
                r.font.color.rgb = RGBColor(0xFF, 0xFF, 0xFF)
                r.font.size = Pt(9)


def apply_table_print_hygiene(tbl) -> None:
    """Prevents awkward mid-row PDF splits and repeats table headers across page breaks."""
    for idx, row in enumerate(tbl.rows):
        trPr = row._tr.get_or_add_trPr()
        trPr.append(OxmlElement("w:cantSplit"))
        if idx == 0:
            trPr.append(OxmlElement("w:tblHeader"))


def add_executive_summary_grid(
    doc: Document,
    issuer_name: str,
    symbol: str,
    extracted_map: Dict[str, Dict[str, Any]],
    net_offer: Dict[str, str],
    mcap_cap_cr: str,
    pe_cap: str,
    pe_floor: str,
) -> None:
    """Adds AU DCM's structured Executive Summary & Offer Metadata table in Section 1."""
    def _v(key: str, default: str = "N/A") -> str:
        rec = extracted_map.get(key)
        return str(rec["raw_value"]).strip() if rec and rec.get("raw_value") else default

    rows = [
        ("Issuer / Symbol", f"{issuer_name} ({symbol})"),
        ("Issue Structure & Size", f"100% OFS · Net Issue Size: Rs {net_offer['net_cap_cr']} Cr @ Cap / Rs {net_offer['net_floor_cr']} Cr @ Floor (Employee Disc Adj: Rs {net_offer['employee_discount_cr']} Cr)"),
        ("Price Band / Lot / Face Value", f"Rs {_v('FLOOR_PRICE', '665')} – Rs {_v('CAP_PRICE', '700')} | Lot Size: {_v('LOT_SIZE', '21')} shares | Face Value: Rs 2"),
        ("Offer Timetable & Listing", f"Open: {_v('ISSUE_OPEN_DATE')} | Close: {_v('ISSUE_CLOSE_DATE')} | Exchanges: BSE & NSE (Designated: NSE)"),
        ("BRLMs & Registrar", f"BRLMs: {_v('BRLMS')} | Registrar: {_v('REGISTRAR')}"),
        ("Valuation & Basis Notes", f"Post-Issue Mcap: Rs {mcap_cap_cr} Cr | Cap/Floor P/E: {pe_cap} / {pe_floor} | Free Float: 21.25% Total Offer (14.88% Ex-Anchor) | ROE: 9.20% Closing Eq (9.75% RHP Avg NW)"),
        ("Credit Rating", _v("CREDIT_RATING_LT", "Refer Section 9")),
    ]
    tbl = doc.add_table(rows=len(rows), cols=2)
    tbl.style = "Table Grid"
    for idx, (k, v) in enumerate(rows):
        c0, c1 = tbl.rows[idx].cells
        c0.width = Inches(2.0)
        c1.width = Inches(4.8)
        _shade_cell(c0, "F3EEF9")
        r0 = c0.paragraphs[0].add_run(k)
        r0.bold = True
        r0.font.size = Pt(8.5)
        r1 = c1.paragraphs[0].add_run(v)
        r1.font.size = Pt(8.5)
    apply_table_print_hygiene(tbl)
    doc.add_paragraph("")


def add_au_dcm_memo_header(
    doc: Document,
    issuer_name: str,
    as_of_date: str,
    version: str,
    profile: str,
    overall_policy: str,
) -> None:
    """Adds AU Bank Treasury Front Office institutional memo header block at top of IC Note."""
    tbl = doc.add_table(rows=5, cols=2)
    tbl.style = "Table Grid"
    rows_data = [
        ("Date / Version", f"{as_of_date}  |  Appraisal Pack {version} ({profile})"),
        ("To", "Investment Committee, AU Small Finance Bank"),
        ("From", "Treasury Front Office — Debt Capital Markets (DCM)"),
        ("Subject", f"Appraisal Note for Proposed IPO Investment: {issuer_name}"),
        ("System Gate", f"Policy & CME Gate: {overall_policy}  |  ZERO AUTO-DECISIONS (Human IC Approval Mandatory)"),
    ]
    for idx, (k, v) in enumerate(rows_data):
        c0, c1 = tbl.rows[idx].cells
        c0.width = Inches(1.8)
        c1.width = Inches(5.0)
        _shade_cell(c0, "42265E" if idx < 4 else "EC691F")
        p0 = c0.paragraphs[0]
        r0 = p0.add_run(k)
        r0.bold = True
        r0.font.size = Pt(9)
        r0.font.color.rgb = RGBColor(0xFF, 0xFF, 0xFF)

        p1 = c1.paragraphs[0]
        r1 = p1.add_run(v)
        r1.bold = idx in (3, 4)
        r1.font.size = Pt(9)
        r1.font.color.rgb = DARK_TEXT
    apply_table_print_hygiene(tbl)
    doc.add_paragraph("")


def add_forensic_and_dictionary_block(
    doc: Document,
    extracted_map: Dict[str, Dict[str, Any]],
) -> None:
    """
    Renders dynamic forensic quality & UC2 Data Dictionary disclosures extracted from RHP/NSE filings
    (zero hardcoding — skips absent fields cleanly or marks N/A).
    """
    items: List[tuple[str, str, str]] = []
    specs = [
        ("ACCOUNTING_BASIS_NOTE", "Accounting Consolidation Basis", "CRITICAL"),
        ("EBITDA_WARRANTY_WRITEBACK_MN", "FY26 Warranty Write-Back (EBITDA Quality)", "HIGH"),
        ("CONTINGENT_LIABILITIES_BG_MN", "Contingent Liabilities — Bank Guarantees (INR Mn)", "CRITICAL"),
        ("CONTINGENT_GST_DISPUTES_MN", "Unprovided GST Tax Disputes (INR Mn)", "MEDIUM"),
        ("MATERIAL_CIVIL_LITIGATION", "Material Civil Litigation Status", "CRITICAL"),
        ("LITIGATION_AGGREGATE_MN", "Quantified Company Tax/Legal Exposure (INR Mn)", "HIGH"),
        ("MINOR_STATUTORY_DUES_DELAY", "Statutory Dues Payment Track Record", "MEDIUM"),
        ("REGULATORY_COMPLAINTS_FLAG", "SEBI / Ministry Regulatory Complaints", "MEDIUM"),
        ("EXPORT_REV_SHARE_FY25_PCT", "FY25 Export Revenue Share (% — Check FY26 Shift)", "MEDIUM"),
        ("BRLMS", "Book Running Lead Managers (BRLMs)", "INFO"),
        ("REGISTRAR", "Registrar to the Offer", "INFO"),
        ("LOT_SIZE", "Minimum Bid Lot (Equity Shares)", "INFO"),
    ]
    for key, label, sev in specs:
        rec = extracted_map.get(key)
        if not rec:
            continue
        val = str(rec.get("raw_value", "")).strip()
        if key == "EBITDA_WARRANTY_WRITEBACK_MN" and "EBITDA_WRITEBACK_MARGIN_IMPACT_PCT" in extracted_map:
            imp = extracted_map["EBITDA_WRITEBACK_MARGIN_IMPACT_PCT"].get("raw_value", "")
            val = f"Rs {val} Mn net write-back (+{imp}% EBITDA margin boost)"
        pg = rec.get("printed_page") or rec.get("pdf_page") or "—"
        items.append((label, val, f"[EXT | p.{pg} | {sev}]"))

    if not items:
        return

    h = doc.add_heading("Forensic Disclosures, Litigation & Offer Metadata [EXT]", level=2)
    for r in h.runs:
        r.font.color.rgb = AU_PURPLE

    tbl = doc.add_table(rows=1 + len(items), cols=3)
    tbl.style = "Table Grid"
    hdr = tbl.rows[0].cells
    hdr[0].text, hdr[1].text, hdr[2].text = "Disclosure Item", "Verified Extracted Fact", "Provenance"
    _style_table_header(tbl.rows[0], "42265E")

    for i, (lbl, val, prov) in enumerate(items, start=1):
        row = tbl.rows[i].cells
        row[0].text, row[1].text, row[2].text = lbl, val, prov
        for c in row:
            for p in c.paragraphs:
                for r in p.runs:
                    r.font.size = Pt(8.5)
    apply_table_print_hygiene(tbl)
    doc.add_paragraph("")


def add_au_treasury_and_policy_block(
    doc: Document,
    treasury: Dict[str, Any],
    policy_suite: Dict[str, Any],
) -> None:
    """
    Embeds AU Treasury Dual-Track Bid Proposal (Application vs. Expected Allotment),
    GMP non-reliance caveat, grouped Policy-as-Code table, and Governance Routing.
    """
    h = doc.add_heading("AU Treasury Dual-Track Bid Proposal & Policy Compliance [CALC]", level=2)
    for r in h.runs:
        r.font.color.rgb = AU_PURPLE

    p_rows = [
        ("Proposed Bid Application (Lot-Snapped)", f"Rs {treasury['application_bid_cr']} Cr ({treasury['snapped_shares']:,} sh = {treasury['snapped_lots']:,} lots of {treasury['lot_size']})"),
        ("ASBA Block & Funding Spread", f"{treasury['money_blocked_days']} days blocked | TREPS {treasury['treps_rate_pct']}% vs 7d FD {treasury['fd_7d_rate_pct']}% | Est. CoF: Rs {treasury['cost_of_funds_lakhs']} Lakhs"),
        ("Expected Pro-Rata Allotment (25x – 50x QIB)", f"Rs {treasury['expected_allotment_cr']} Cr (@{treasury['expected_oversub_x']}x) to Rs {treasury['expected_allotment_50x_cr']} Cr (@50x)"),
        ("Stop-Loss & 80% MAT Governance (Policy p.46)", f"5% SL = Rs {treasury['stop_loss_per_share']}/sh (Trigger Rs {treasury['stop_loss_trigger_price']}; 80% MAT Rs {treasury['mat_80pct_trigger_price']})"),
    ]
    if treasury.get("gmp_inr"):
        p_rows.append((
            "Indicative GMP (Non-Reliance Caveat)",
            f"Rs {treasury['gmp_inr']} (+{treasury['gmp_premium_pct']}%) | {treasury.get('gmp_timestamp') or 'Snapshot'} — {treasury['gmp_caveat']}",
        ))

    ptbl = doc.add_table(rows=1 + len(p_rows), cols=2)
    ptbl.style = "Table Grid"
    ptbl.rows[0].cells[0].text, ptbl.rows[0].cells[1].text = "Treasury Parameter", "Verified Calculation / Caveat"
    _style_table_header(ptbl.rows[0], "EC691F")
    for idx, (k, v) in enumerate(p_rows, start=1):
        ptbl.rows[idx].cells[0].text = k
        ptbl.rows[idx].cells[1].text = v
        for c in ptbl.rows[idx].cells:
            for p in c.paragraphs:
                for r in p.runs:
                    r.font.size = Pt(8.5)

    doc.add_paragraph("")

    rules = policy_suite.get("rules", [])
    rtbl = doc.add_table(rows=1 + len(rules), cols=5)
    rtbl.style = "Table Grid"
    for ci, title in enumerate(("Rule ID", "Policy Check & Clause", "Threshold", "Actual / Headroom", "Status")):
        rtbl.rows[0].cells[ci].text = title
    _style_table_header(rtbl.rows[0], "42265E")

    for idx, rl in enumerate(rules, start=1):
        rc = rtbl.rows[idx].cells
        rc[0].text = rl["rule_id"]
        rc[1].text = f"{rl['rule_name']} ({rl['policy_clause']})"
        rc[2].text = rl["threshold_expr"]
        rc[3].text = f"{rl['actual_value']} | Headroom: {rl['headroom_value']}"
        rc[4].text = rl["status"]
        for c in rc:
            for p in c.paragraphs:
                for r in p.runs:
                    r.font.size = Pt(8)
    apply_table_print_hygiene(rtbl)

    gov = policy_suite.get("governance", {})
    p_gov = doc.add_paragraph()
    r_gov = p_gov.add_run(
        f"Approval Routing: {', '.join(gov.get('mainboard_committee', []))} -> "
        f"{gov.get('final_approving_authority', 'CFO')} | "
        f"Surveillance: {gov.get('post_investment_surveillance', 'ACB')} | "
        f"Valuation: {gov.get('mtm_valuation_policy', 'Weekly MTM lower close')}."
    )
    r_gov.font.size = Pt(8.5)
    r_gov.italic = True


def add_blank_section10_signoff_vault(doc: Document) -> None:
    """
    Appends AU Bank's strictly BLANK Section 10 Committee Decision & 4-Eyes Sign-Off Block.
    Enforces ZERO AUTO-DECISIONS governance guardrail.
    """
    doc.add_page_break()
    h = doc.add_heading("10. Investment Committee Decision, Deviation & 4-Eyes Sign-Off", level=1)
    for r in h.runs:
        r.font.color.rgb = AU_ORANGE

    warn = doc.add_paragraph()
    rw = warn.add_run(
        "ZERO AUTO-DECISIONS GUARDRAIL: AU Nirnay does not recommend, approve, or execute investments. "
        "All decision fields below are intentionally left BLANK for AU Bank Investment Committee / CFO sign-off."
    )
    rw.bold = True
    rw.font.size = Pt(8.5)
    rw.font.color.rgb = AU_ORANGE

    tbl = doc.add_table(rows=6, cols=2)
    tbl.style = "Table Grid"
    blank_rows = [
        ("Committee Decision (Bid / Do Not Bid / Defer)", ""),
        ("Approved Bid Amount (INR Cr) & Max Shares / Price", ""),
        ("Policy Deviation Approved (if any) & Rationale", ""),
        ("Proposed By (Maker — DCM Front Office / Date)", ""),
        ("Checked By (4-Eyes — TMO / Market Risk / Date)", ""),
        ("Approved By (CFO / Investment Committee / Date)", ""),
    ]
    for idx, (k, v) in enumerate(blank_rows):
        c0, c1 = tbl.rows[idx].cells
        _shade_cell(c0, "F3EEF9")
        p0 = c0.paragraphs[0]
        r0 = p0.add_run(k)
        r0.bold = True
        r0.font.size = Pt(8.5)
        c1.paragraphs[0].add_run(v)
    apply_table_print_hygiene(tbl)


def add_selling_shareholder_waca_block(
    doc: Document,
    shareholders: List[Dict[str, Any]],
    cap_price: Any = None,
) -> None:
    """Renders Selling Shareholder WACA & Exit-Multiple @ Cap table in Section 3 (Issue Details)."""
    if not shareholders:
        return
    h = doc.add_heading("Selling Shareholder OFS WACA & Exit Multiple @ Cap [EXT / CALC]", level=2)
    for r in h.runs:
        r.font.color.rgb = AU_PURPLE

    tbl = doc.add_table(rows=1 + len(shareholders), cols=6)
    tbl.style = "Table Grid"
    hdr = tbl.rows[0].cells
    hdr[0].text = "Selling Shareholder"
    hdr[1].text = "Category"
    hdr[2].text = "Shares Offered"
    hdr[3].text = "WACA (INR)"
    hdr[4].text = f"Exit Multiple (@ Rs {cap_price or 'Cap'})"
    hdr[5].text = "Source"
    _style_table_header(tbl.rows[0], "42265E")

    for idx, sh in enumerate(shareholders, start=1):
        row = tbl.rows[idx].cells
        sh_cnt = f"{int(sh['shares_offered']):,}" if sh.get("shares_offered") else "N/A"
        row[0].text = str(sh.get("shareholder_name") or "")
        row[1].text = str(sh.get("category") or "")
        row[2].text = sh_cnt
        row[3].text = str(sh.get("waca_display") or "N/A")
        row[4].text = str(sh.get("exit_multiple_display") or "N/A")
        row[5].text = f"p.{sh.get('pdf_page') or '—'}"
        for c in row:
            for p in c.paragraphs:
                for r in p.runs:
                    r.font.size = Pt(8)
    apply_table_print_hygiene(tbl)
    doc.add_paragraph("")


def add_verified_board_governance_block(
    doc: Document,
    directors: List[Dict[str, Any]],
) -> None:
    """Renders verified Board of Directors roster in Section 2 (Company & Governance)."""
    if not directors:
        return
    h = doc.add_heading("Verified Board of Directors Roster (RHP Our Management) [EXT]", level=2)
    for r in h.runs:
        r.font.color.rgb = AU_PURPLE

    tbl = doc.add_table(rows=1 + len(directors), cols=5)
    tbl.style = "Table Grid"
    hdr = tbl.rows[0].cells
    hdr[0].text = "Director Name"
    hdr[1].text = "Verified RHP Designation"
    hdr[2].text = "Category"
    hdr[3].text = "DIN"
    hdr[4].text = "Source"
    _style_table_header(tbl.rows[0], "42265E")

    for idx, d in enumerate(directors, start=1):
        row = tbl.rows[idx].cells
        row[0].text = str(d.get("director_name") or "")
        row[1].text = str(d.get("designation") or "")
        row[2].text = str(d.get("category") or "")
        row[3].text = str(d.get("din") or "—")
        row[4].text = f"p.{d.get('pdf_page') or '—'}"
        for c in row:
            for p in c.paragraphs:
                for r in p.runs:
                    r.font.size = Pt(8)
    apply_table_print_hygiene(tbl)
    doc.add_paragraph("")

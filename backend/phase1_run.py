from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
import uuid
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pdfplumber
import pymupdf

if str(Path(__file__).resolve().parent.parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.db import (
    CROPS_DIR,
    DATA_DIR,
    DB_PATH,
    append_audit,
    ensure_deal,
    init_all_tables,
    sha256_file,
    utc_now_iso,
)
from backend.doc_parsers import (
    parse_cme_summary,
    parse_price_band_ad,
    parse_public_snapshot,
    parse_rating_rationale,
)

DEC_TOKEN_RE = re.compile(r"^\(?-?\d[\d,]*\.\d{2}\)?$")


# ---------------------------------------------------------------------------
# 1. Task 1 Ingestion, Date Parsing & TOC Routing Helpers
# ---------------------------------------------------------------------------
def parse_date_to_iso(raw: str) -> Optional[str]:
    cleaned = re.sub(r"(\d+)(st|nd|rd|th)", r"\1", raw.strip(), flags=re.IGNORECASE)
    cleaned = re.sub(r"\s+", " ", cleaned)
    for fmt in (
        "%B %d, %Y", "%b %d, %Y", "%d %B %Y", "%d %b %Y",
        "%d %B, %Y", "%d-%m-%Y", "%d/%m/%Y", "%Y-%m-%d",
    ):
        try:
            return datetime.strptime(cleaned, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return None


def detect_doc_type_and_date(doc: pymupdf.Document) -> Tuple[str, str, int, bool]:
    cover = "\n".join(doc[i].get_text("text") for i in range(min(3, len(doc))))
    upper = cover.upper()
    is_scanned = len(cover.strip()) < 100

    if "DRAFT RED HERRING PROSPECTUS" in upper:
        dtype, rank = "DRHP", 1
    elif "RED HERRING PROSPECTUS" in upper:
        dtype, rank = "RHP", 1
    elif "ANCHOR INVESTOR" in upper and ("ALLOCATION" in upper or "ALLOTMENT" in upper):
        dtype, rank = "ANCHOR_LETTER", 3
    elif "PRICE BAND" in upper and ("ADVERTISEMENT" in upper or "FLOOR PRICE" in upper or "BID LOT" in upper):
        dtype, rank = "PRICE_BAND_AD", 2
    elif "INVESTMENT POLICY" in upper:
        dtype, rank = "INVESTMENT_POLICY", 4
    elif "CAPITAL MARKET EXPOSURE" in upper or "PILLAR 3" in upper or "BASEL III" in upper:
        dtype, rank = "CME_SUMMARY", 4
    elif "RATING RATIONALE" in upper or ("CRISIL" in upper and "RATING" in upper and len(doc) <= 25):
        dtype, rank = "RATING_RATIONALE", 3
    elif "SAMPLE" in upper and ("IC NOTE" in upper or "APPRAISAL" in upper):
        dtype, rank = "SAMPLE_NOTE", 6
    else:
        dtype, rank = "EXCHANGE_FILING", 2

    m_date = re.search(
        r"(?:Dated|Date[:\s]*)\s*([A-Z][a-z]+\s+\d{1,2},\s+20\d{2}|\d{1,2}\s+[A-Z][a-z]+\s+20\d{2})",
        cover,
        re.IGNORECASE,
    )
    filing_date = m_date.group(1) if m_date else "UNKNOWN"
    return dtype, filing_date, rank, is_scanned


def read_printed_page_number(page: pymupdf.Page) -> Optional[int]:
    rect = page.rect
    footer_clip = pymupdf.Rect(0, rect.height * 0.88, rect.width, rect.height)
    txt = page.get_text("text", clip=footer_clip).strip()
    for line in reversed(txt.splitlines()):
        m = re.match(r"^(?:Page\s*)?(\d{1,4})$", line.strip(), re.IGNORECASE)
        if m:
            num = int(m.group(1))
            if not (1900 <= num <= 2100):
                return num
    return None


def find_toc_sections(doc: pymupdf.Document) -> Dict[str, int]:
    targets = {
        "SUMMARY_FINANCIALS": r"SUMMARY\s+FINANCIAL\s+INFORMATION",
        "CAPITAL_STRUCTURE": r"CAPITAL\s+STRUCTURE",
        "OBJECTS_OF_OFFER": r"OBJECTS\s+OF\s+THE\s+OFFER",
        "BASIS_FOR_OFFER_PRICE": r"BASIS\s+FOR\s+OFFER\s+PRICE",
        "OUR_BUSINESS": r"OUR\s+BUSINESS",
        "RISK_FACTORS": r"RISK\s+FACTORS",
        "RESTATED_FINANCIALS": r"RESTATED\s+CONSOLIDATED\s+FINANCIAL\s+STATEMENTS|RESTATED\s+FINANCIAL\s+STATEMENTS",
        "MDA": r"MANAGEMENT['’]S\s+DISCUSSION\s+AND\s+ANALYSIS",
        "LITIGATION": r"OUTSTANDING\s+LITIGATION",
    }
    found: Dict[str, int] = {}
    for pno in range(min(14, len(doc))):
        text = doc[pno].get_text("text")
        if "TABLE OF CONTENTS" not in text.upper():
            continue
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        for key, pat in targets.items():
            if key in found:
                continue
            for idx, ln in enumerate(lines):
                if re.search(pat, ln, re.IGNORECASE):
                    for candidate in lines[idx : idx + 2]:
                        nums = re.findall(r"\b(\d{2,3})\b", candidate)
                        if nums:
                            found[key] = int(nums[0])
                            break
                    if key in found:
                        break
    return found


def locate_pdf_page_by_printed(doc: pymupdf.Document, target_printed: int) -> Optional[int]:
    for guess in range(max(0, target_printed - 2), min(len(doc), target_printed + 25)):
        if read_printed_page_number(doc[guess]) == target_printed:
            return guess + 1
    return None


def find_statement_pages(doc: pymupdf.Document, start_pdf: int, end_pdf: int) -> List[int]:
    matched: List[int] = []
    for pno in range(max(1, start_pdf), min(len(doc), end_pdf) + 1):
        txt = doc[pno - 1].get_text("text").lower()
        is_bs = ("total equity" in txt or "shareholders" in txt) and "total assets" in txt
        is_bs_cont = "total current liabilities" in txt and "total equity and liabilities" in txt
        is_pl = "revenue from operations" in txt and ("profit" in txt or "loss" in txt)
        is_pl_cont = ("earnings per" in txt and "diluted" in txt) or ("other comprehensive income" in txt and "total comprehensive income" in txt)
        is_cf = "operating activities" in txt and ("investing activities" in txt or "taxes paid" in txt)
        is_cf_cont = "cash and cash equivalents at the end" in txt or "net increase" in txt and "cash and cash equivalents" in txt
        if is_bs or is_bs_cont or is_pl or is_pl_cont or is_cf or is_cf_cont:
            matched.append(pno)
    return matched


def find_token_bbox(page: pymupdf.Page, token: str) -> Optional[Dict[str, float]]:
    if not token:
        return None
    for cand in (token.strip(), token.strip().replace(",", "")):
        hits = page.search_for(cand)
        if hits:
            r = hits[0]
            return {
                "x0": round(r.x0, 2),
                "y0": round(r.y0, 2),
                "x1": round(r.x1, 2),
                "y1": round(r.y1, 2),
                "pageWidth": round(page.rect.width, 2),
                "pageHeight": round(page.rect.height, 2),
            }
    return None


# ---------------------------------------------------------------------------
# 2. Coordinate-Aligned Financial Statement Parser (P-03)
# ---------------------------------------------------------------------------
def clean_decimal(raw: str) -> Optional[Decimal]:
    s = raw.strip().replace(",", "").replace("₹", "").replace("Rs.", "").replace("INR", "").replace("/-", "").replace(" ", "")
    if not s or s in ("-", "–", "—", "Nil", "NIL", "NA", "N.A.", "N.A", "NM", "*", "^", "#"):
        return None
    neg = s.startswith("(") and s.endswith(")") and not re.match(r"^\(\d\)$", s)
    if neg:
        s = s[1:-1]
    else:
        # Strip trailing footnote markers like 117.74(1), 87.29*, 45.70^ without hurting negatives
        s = re.sub(r"(?:\(\d+\)|[%*#^†xX]+)+$", "", s)
    if not s:
        return None
    try:
        val = Decimal(s)
        return -val if neg else val
    except InvalidOperation:
        return None


def cluster_column_x1(words: List[Tuple], page_width: float, expected_cols: int) -> List[float]:
    xs = [w[2] for w in words if w[0] > page_width * 0.35 and DEC_TOKEN_RE.match(w[4])]
    if not xs:
        return []
    clusters: List[List[float]] = []
    for x in sorted(xs):
        placed = False
        for c in clusters:
            if abs(x - (sum(c) / len(c))) <= 14.0:
                c.append(x)
                placed = True
                break
        if not placed:
            clusters.append([x])
    clusters.sort(key=len, reverse=True)
    return sorted(sum(c) / len(c) for c in clusters[:expected_cols])


def group_words_into_lines(words: List[Tuple], y_tol: float = 4.0) -> List[List[Tuple]]:
    sorted_w = sorted(words, key=lambda w: ((w[1] + w[3]) / 2.0, w[0]))
    lines: List[List[Tuple]] = []
    for w in sorted_w:
        yc = (w[1] + w[3]) / 2.0
        if not lines:
            lines.append([w])
            continue
        prev_yc = sum((pw[1] + pw[3]) / 2.0 for pw in lines[-1]) / len(lines[-1])
        if abs(yc - prev_yc) <= y_tol:
            lines[-1].append(w)
        else:
            lines.append([w])
    for ln in lines:
        ln.sort(key=lambda w: w[0])
    return lines


def matches_plumber_word(nw: Tuple, val: Decimal, plumber_words: List[Dict[str, Any]]) -> bool:
    ny = (nw[1] + nw[3]) / 2.0
    nx1 = nw[2]
    raw_tok = nw[4].strip()

    for pw in plumber_words:
        py = (float(pw["top"]) + float(pw["bottom"])) / 2.0
        if abs(py - ny) > 10.0:
            continue
        if abs(float(pw["x1"]) - nx1) > 20.0:
            continue
        ptxt = pw["text"].strip()
        if ptxt == raw_tok:
            return True
        pval = clean_decimal(ptxt)
        if pval is not None and pval == val:
            return True
    return False


def crop_uncertain_field(
    f_page: pymupdf.Page,
    deal_id: str,
    doc_id: str,
    field_name: str,
    period: str,
    bbox: Dict[str, float],
) -> str:
    clip = pymupdf.Rect(
        28.0,
        max(0.0, bbox["y0"] - 18.0),
        min(f_page.rect.width - 12.0, max(bbox["x1"] + 36.0, f_page.rect.width * 0.92)),
        min(f_page.rect.height, bbox["y1"] + 18.0),
    )
    safe_deal = re.sub(r"[^A-Za-z0-9_-]", "", deal_id)
    safe_doc = re.sub(r"[^A-Za-z0-9_-]", "", doc_id)
    crop_name = f"crop_rhp_{safe_deal}_{safe_doc}_{field_name}_{period}.png"
    f_page.get_pixmap(clip=clip, dpi=220).save(CROPS_DIR / crop_name)
    return crop_name


def detect_statement_unit(page_text: str) -> Optional[str]:
    """Detects financial statement reporting unit from page header (Lakhs / Millions / Crores)."""
    head = (page_text or "")[:1600].lower()
    if re.search(r"(?:₹|rs\.?|inr|rupees|amount)?\s*(?:in\s+)?lakhs?\b|\(\s*in\s+lakhs?\s*\)", head):
        return "INR_Lakh"
    if re.search(r"(?:₹|rs\.?|inr|rupees|amount)?\s*(?:in\s+)?crores?\b|\(\s*in\s+crores?\s*\)", head):
        return "INR_Cr"
    if re.search(r"(?:₹|rs\.?|inr|rupees|amount)?\s*(?:in\s+)?millions?\b|\(\s*in\s+millions?\s*\)", head):
        return "INR_Mn"
    return None


def extract_financial_rows(
    pdf_path: Path,
    doc: pymupdf.Document,
    target_pdf_pages: List[int],
) -> List[Dict[str, Any]]:
    label_rules: List[Tuple[str, str, Optional[str]]] = [
        ("REVENUE_FROM_OPS", r"revenue\s+from\s+operations", "PL"),
        ("OTHER_INCOME", r"^other\s+income$", "PL"),
        ("TOTAL_INCOME", r"total\s+income", "PL"),
        ("COST_OF_MATERIALS", r"cost\s+of\s+materials\s+consumed", "PL"),
        ("CHANGES_IN_INVENTORIES", r"changes?\s+in\s+inventories", "PL"),
        ("EMPLOYEE_BENEFITS", r"employee\s+benefits?\s+expense", "PL"),
        ("FINANCE_COSTS", r"finance\s+costs?", "PL"),
        ("DEPRECIATION", r"depreciation\s+and\s+amortis", "PL"),
        ("OTHER_EXPENSES", r"^other\s+expenses$", "PL"),
        ("TOTAL_EXPENSES", r"total\s+expenses", "PL"),
        ("RESTATED_PBT", r"restated\s+profit.*before\s+tax|profit\s+before\s+tax", "PL"),
        ("RESTATED_PAT", r"restated\s+profit.*(?:for\s+the\s+(?:year|period)|after\s+tax)|profit\s+for\s+the\s+(?:year|period)", "PL"),
        ("DILUTED_EPS", r"^(?:diluted(?:\s*(?:\(|in\s*(?:₹|rs\.?|inr)|₹|rs\.?)|$)|diluted\s+(?:earnings|eps))", "PL"),
        ("INTANGIBLE_ASSETS", r"intangible\s+assets$", "BS"),
        ("INVENTORIES", r"^inventories$", "BS"),
        ("TRADE_RECEIVABLES", r"trade\s+receivables$", "BS"),
        ("CASH_AND_BANK", r"cash\s+and\s+(?:cash\s+equivalents|bank\s+balances)", "BS"),
        ("OTHER_BANK_BALANCES", r"other\s+bank\s+balances", "BS"),
        ("TOTAL_ASSETS", r"^total\s+assets$", "BS"),
        ("TOTAL_EQUITY", r"^total\s+equity$", "BS"),
        ("LONG_TERM_BORROWINGS", r"^(?:long[- ]term\s+)?borrowings\b", "BS_NCL"),
        ("SHORT_TERM_BORROWINGS", r"^(?:short[- ]term\s+)?borrowings\b", "BS_CL"),
        ("TRADE_PAYABLES", r"^(?:total\s+)?trade\s+payables\b|total\s+outstanding\s+dues\s+of\s+creditors\s+other\s+than\s+micro", "BS_CL"),
        ("OTHER_CURRENT_LIABILITIES", r"other\s+current\s+liabilities", "BS_CL"),
        ("TOTAL_CURRENT_LIABILITIES", r"total\s+current\s+liabilities", "BS"),
        ("TOTAL_LIABILITIES", r"^total\s+liabilities$", "BS"),
        ("TOTAL_EQUITY_AND_LIAB", r"total\s+equity\s+and\s+liabilities", "BS"),
        ("NET_OCF", r"net\s+cash.*operating\s+activities", "CF"),
        ("NET_ICF", r"net\s+cash.*investing\s+activities", "CF"),
        ("NET_FCF", r"net\s+cash.*financing\s+activities", "CF"),
        ("NET_CASH_CHANGE", r"net\s+(?:increase|decrease).{0,35}in\s+cash|\(\s*a\s*\+\s*b\s*\+\s*c\s*\)", "CF"),
        ("ENDING_CASH", r"cash\s+and\s+cash\s+equivalents\s+at\s+the\s+end", "CF"),
    ]

    extracted: List[Dict[str, Any]] = []
    seen: set = set()
    bs_subctx = "BS"
    active_unit = "INR_Mn"

    doc_has_q1 = any(
        bool(re.search(r"june\s+30,?\s*2026|30\s+june,?\s*2026|30[-/\.]06[-/\.]2026", doc[p - 1].get_text("text").lower()))
        for p in target_pdf_pages
    )

    with pdfplumber.open(pdf_path) as plumber_pdf:
        for pdf_pno in target_pdf_pages:
            f_page = doc[pdf_pno - 1]
            p_page = plumber_pdf.pages[pdf_pno - 1]
            page_txt = f_page.get_text("text")
            detected_u = detect_statement_unit(page_txt)
            if detected_u:
                active_unit = detected_u
            lower_txt = page_txt.lower()
            printed = read_printed_page_number(f_page)
            offset = (pdf_pno - printed) if printed is not None else None

            if (
                "statement of cash flow" in lower_txt
                or "cash flow from operating activities" in lower_txt
                or "cash flows from operating activities" in lower_txt
                or "cash flow from financing activities" in lower_txt
                or "cash and cash equivalents at the end" in lower_txt
            ):
                stmt_type = "CF"
            elif (
                "statement of profit and loss" in lower_txt
                or "revenue from operations" in lower_txt
                or ("earnings per" in lower_txt and "diluted" in lower_txt)
                or "other comprehensive income" in lower_txt
            ):
                stmt_type = "PL"
            elif "operating activities" in lower_txt:
                stmt_type = "CF"
            else:
                stmt_type = "BS"

            has_q1 = doc_has_q1 or bool(re.search(r"june\s+30,\s*2026|30\s+june\s+2026", lower_txt))
            periods = (
                [("Q1_FY27", "2026-06-30", "CONSOLIDATED"), ("FY26", "2026-03-31", "CONSOLIDATED"),
                 ("FY25", "2025-03-31", "CONSOLIDATED"), ("FY24", "2024-03-31", "STANDALONE")]
                if has_q1
                else [("FY26", "2026-03-31", "CONSOLIDATED"), ("FY25", "2025-03-31", "CONSOLIDATED"),
                      ("FY24", "2024-03-31", "STANDALONE")]
            )

            words = f_page.get_text("words")
            col_x1s = cluster_column_x1(words, f_page.rect.width, len(periods))
            if not col_x1s:
                continue
            label_cutoff = col_x1s[0] - 58.0
            plumber_words = p_page.extract_words(x_tolerance=1.2, y_tolerance=3) or []

            pending_wrapped_label = ""
            for line in group_words_into_lines(words):
                num_words = [w for w in line if w[0] > f_page.rect.width * 0.35 and DEC_TOKEN_RE.match(w[4])]
                # Dynamic per-line cutoff prevents truncating long labels (e.g. Investing Activities (B))
                line_cutoff = (min(w[0] for w in num_words) - 2.0) if num_words else label_cutoff
                label_words = [w[4] for w in line if w[2] < line_cutoff]
                raw_label = " ".join(label_words).strip()
                clean_label = re.sub(
                    r"^(?:(?:\([a-z0-9ivx]+\)|[IVX]+\.|[0-9]+\.|[a-z]\)|[-–—•])\s*)+",
                    "",
                    raw_label,
                    flags=re.IGNORECASE,
                ).strip()
                clean_label = re.sub(r"\s+\d{1,2}[A-Za-z]?(?:\([a-z0-9]+\))?$", "", clean_label).strip()
                low_lbl = clean_label.lower()

                if stmt_type == "BS":
                    if "total non-current liabilities" in low_lbl or "total non current liabilities" in low_lbl:
                        bs_subctx = "BS_CL"
                    elif "non-current liabilities" in low_lbl or "non current liabilities" in low_lbl:
                        bs_subctx = "BS_NCL"
                    elif "current liabilities" in low_lbl and "total" not in low_lbl and "other" not in low_lbl:
                        bs_subctx = "BS_CL"
                    elif "assets" in low_lbl and "non-current" in low_lbl and "total" not in low_lbl:
                        bs_subctx = "BS"

                if not num_words:
                    # Remember 2-line wrapped labels (e.g. "Net Increase/(Decrease) in cash & cash equivalents")
                    pending_wrapped_label = clean_label if (4 <= len(clean_label) <= 95) else ""
                    continue

                candidates = [c for c in (clean_label, f"{pending_wrapped_label} {clean_label}".strip() if pending_wrapped_label else "") if c]
                pending_wrapped_label = ""
                if not candidates:
                    continue

                matched_rule = None
                for cand_lbl in candidates:
                    for field_key, pat, req_ctx in label_rules:
                        if req_ctx == "PL" and stmt_type != "PL":
                            continue
                        if req_ctx == "CF" and stmt_type != "CF":
                            continue
                        if req_ctx == "BS" and stmt_type != "BS":
                            continue
                        if req_ctx in ("BS_NCL", "BS_CL") and (stmt_type != "BS" or bs_subctx != req_ctx):
                            continue
                        if re.search(pat, cand_lbl, re.IGNORECASE):
                            matched_rule = field_key
                            break
                    if matched_rule:
                        break

                if matched_rule:
                    for nw in num_words:
                        best_col = min(range(len(col_x1s)), key=lambda i: abs(nw[2] - col_x1s[i]))
                        if abs(nw[2] - col_x1s[best_col]) > 22.0 or best_col >= len(periods):
                            continue
                        per, pdate, basis = periods[best_col]
                        dedup = (matched_rule, per)
                        if dedup in seen:
                            continue
                        val = clean_decimal(nw[4])
                        if val is None:
                            continue
                        seen.add(dedup)

                        s_agree = 1.0 if matches_plumber_word(nw, val, plumber_words) else 0.5
                        conf = round(0.40 * 1.0 + 0.35 * s_agree + 0.25 * 1.0, 2)
                        bbox = {
                            "x0": round(nw[0], 2),
                            "y0": round(nw[1], 2),
                            "x1": round(nw[2], 2),
                            "y1": round(nw[3], 2),
                            "pageWidth": round(f_page.rect.width, 2),
                            "pageHeight": round(f_page.rect.height, 2),
                        }
                        extracted.append(
                            {
                                "field_name": matched_rule,
                                "raw_value": str(val),
                                "unit": "INR" if matched_rule == "DILUTED_EPS" else active_unit,
                                "period": per,
                                "period_date": pdate,
                                "basis": basis,
                                "printed_page": str(printed) if printed else None,
                                "pdf_page": pdf_pno,
                                "page_offset": offset,
                                "section_ref": f"Restated {stmt_type}",
                                "bbox": bbox,
                                "s_parser_agree": s_agree,
                                "confidence": conf,
                                "validation_status": "VERIFIED" if conf >= 0.85 else "NEEDS_REVIEW",
                            }
                        )
    return extracted


# ---------------------------------------------------------------------------
# 3. P-04: Dynamic Offer Metadata, Capital Structure, Order Book, Rating & Peers
# ---------------------------------------------------------------------------
def _make_meta_field(
    field_name: str,
    raw_value: str,
    unit: str,
    period: str,
    period_date: str,
    basis: str,
    page: pymupdf.Page,
    pdf_pno: int,
    section_ref: str,
    search_token: str,
    confidence: float = 0.95,
) -> Dict[str, Any]:
    printed = read_printed_page_number(page)
    offset = (pdf_pno - printed) if printed is not None else None
    bbox = find_token_bbox(page, search_token)
    return {
        "field_name": field_name,
        "raw_value": raw_value,
        "unit": unit,
        "period": period,
        "period_date": period_date,
        "basis": basis,
        "printed_page": str(printed) if printed is not None else ("Cover" if pdf_pno <= 2 else None),
        "pdf_page": pdf_pno,
        "page_offset": offset,
        "section_ref": section_ref,
        "bbox": bbox,
        "s_parser_agree": 1.0,
        "confidence": confidence,
        "validation_status": "VERIFIED" if confidence >= 0.85 else "NEEDS_REVIEW",
    }


def extract_offer_and_kpi_fields(
    doc: pymupdf.Document, toc: Dict[str, int], filing_date: str
) -> List[Dict[str, Any]]:
    """Dynamically extracts Offer shares, Capital Structure, Order Book & Credit Rating from RHP/DRHP."""
    found: Dict[str, Dict[str, Any]] = {}
    f_iso = parse_date_to_iso(filing_date) or "2026-10-10"

    # A. Cover & Offer Summary pages (PDF 1..4)
    for pno in range(1, min(5, len(doc)) + 1):
        page = doc[pno - 1]
        norm = re.sub(r"\s+", " ", page.get_text("text"))

        if "FACE_VALUE" not in found:
            m = re.search(
                r"face\s+value\s+of\s*(?:the\s+equity\s+shares\s+is\s*)?(?:₹|Rs\.?|INR)?\s*(\d+(?:\.\d+)?)\s*(?:/-|each)?",
                norm, re.IGNORECASE,
            )
            if m:
                found["FACE_VALUE"] = _make_meta_field(
                    "FACE_VALUE", m.group(1), "INR", "AS_OF_OFFER", f_iso, "OFFER_BASIS",
                    page, pno, "RHP Cover", m.group(1),
                )

        if "OFS_SHARES" not in found:
            # Handles both inline prose and multi-line cover blocks ("OFFER FOR SALE ... Up to 12,174,046 Equity Shares")
            for pat in (
                r"offer\s+for\s+sale\s+(?:of\s+)?(?:up\s+to\s+)?([\d,]{5,14})\s+equity\s+shares",
                r"offer\s+for\s+sale.{0,140}?(?:up\s+to\s+)?([\d,]{5,14})\s+equity\s+shares",
            ):
                m = re.search(pat, norm, re.IGNORECASE)
                if m and "fresh issue" not in m.group(0).lower():
                    clean_int = m.group(1).replace(",", "")
                    if clean_int.isdigit() and int(clean_int) >= 100000:
                        found["OFS_SHARES"] = _make_meta_field(
                            "OFS_SHARES", clean_int, "SHARES", "AS_OF_OFFER", f_iso, "OFFER_BASIS",
                            page, pno, "RHP Cover", m.group(1),
                        )
                        break

        if "FRESH_ISSUE_SHARES" not in found:
            m = re.search(
                r"fresh\s+issue.{0,90}?(?:up\s+to\s+)?([\d,]{5,14})\s+equity\s+shares",
                norm, re.IGNORECASE,
            )
            if m and "offer for sale" not in m.group(0).lower():
                clean_int = m.group(1).replace(",", "")
                if clean_int.isdigit() and int(clean_int) >= 100000:
                    found["FRESH_ISSUE_SHARES"] = _make_meta_field(
                        "FRESH_ISSUE_SHARES", clean_int, "SHARES", "AS_OF_OFFER", f_iso, "OFFER_BASIS",
                        page, pno, "RHP Cover", m.group(1),
                    )

        if "CAP_PRICE" not in found:
            m = re.search(
                r"price\s+band\s*(?:of|:)?\s*(?:₹|Rs\.?)\s*([\d,]+)\s*(?:to|–|-)\s*(?:₹|Rs\.?)\s*([\d,]+)",
                norm, re.IGNORECASE,
            )
            if m:
                found["FLOOR_PRICE"] = _make_meta_field(
                    "FLOOR_PRICE", m.group(1).replace(",", ""), "INR", "AS_OF_OFFER", f_iso, "OFFER_BASIS",
                    page, pno, "RHP Cover", m.group(1),
                )
                found["CAP_PRICE"] = _make_meta_field(
                    "CAP_PRICE", m.group(2).replace(",", ""), "INR", "AS_OF_OFFER", f_iso, "OFFER_BASIS",
                    page, pno, "RHP Cover", m.group(2),
                )

    if "OFS_SHARES" in found and "FRESH_ISSUE_SHARES" not in found:
        if "fresh issue" not in doc[0].get_text("text").lower():
            found["FRESH_ISSUE_SHARES"] = _make_meta_field(
                "FRESH_ISSUE_SHARES", "0", "SHARES", "AS_OF_OFFER", f_iso, "OFFER_BASIS",
                doc[0], 1, "RHP Cover (100% OFS)", found["OFS_SHARES"]["raw_value"],
            )

    # B. Post-Issue Paid-Up Equity Shares from Capital Structure (handles "SHARE CAPITAL AFTER/BEFORE THE OFFER")
    cap_printed = toc.get("CAPITAL_STRUCTURE")
    cap_pages: List[int] = []
    if cap_printed:
        cp_start = locate_pdf_page_by_printed(doc, cap_printed) or (cap_printed + 4)
        cap_pages.extend(range(cp_start, min(len(doc), cp_start + 8) + 1))
    cap_pages.extend(range(1, min(20, len(doc)) + 1))

    ofs_int = int(found["OFS_SHARES"]["raw_value"]) if "OFS_SHARES" in found else 0
    fresh_int = int(found["FRESH_ISSUE_SHARES"]["raw_value"]) if "FRESH_ISSUE_SHARES" in found else 0

    for pno in cap_pages:
        if "POST_ISSUE_SHARES" in found:
            break
        page = doc[pno - 1]
        norm = re.sub(r"\s+", " ", page.get_text("text"))
        for pat, add_fresh in (
            (r"paid-?up\s+(?:equity\s+)?share\s+capital\s+after\s+the\s+(?:offer|issue).{0,180}?([\d,]{6,14})\s+equity\s+shares", False),
            (r"post-?(?:offer|issue)\s+paid-?up\s+(?:equity\s+)?share\s+capital.{0,180}?([\d,]{6,14})\s+equity\s+shares", False),
            (r"paid-?up\s+(?:equity\s+)?share\s+capital\s+before\s+the\s+(?:offer|issue).{0,180}?([\d,]{6,14})\s+equity\s+shares", True),
        ):
            m = re.search(pat, norm, re.IGNORECASE)
            if m:
                val_int = int(m.group(1).replace(",", ""))
                if val_int > max(500_000, ofs_int):
                    post_val = val_int + fresh_int if (add_fresh and fresh_int > 0) else val_int
                    found["POST_ISSUE_SHARES"] = _make_meta_field(
                        "POST_ISSUE_SHARES", str(post_val), "SHARES", "AS_OF_OFFER", f_iso, "OFFER_BASIS",
                        page, pno, "Capital Structure", m.group(1),
                    )
                    break

    # C. Confirmed Order Book from Basis for Offer Price / Summary / Our Business
    ob_candidate_pages: List[int] = []
    for sec_key, span in (("BASIS_FOR_OFFER_PRICE", 14), ("SUMMARY_FINANCIALS", 10), ("OUR_BUSINESS", 16)):
        sp = toc.get(sec_key)
        if sp:
            st_pdf = locate_pdf_page_by_printed(doc, sp) or (sp + 4)
            ob_candidate_pages.extend(range(st_pdf, min(len(doc), st_pdf + span) + 1))

    for pno in ob_candidate_pages:
        if "ORDER_BOOK" in found:
            break
        page = doc[pno - 1]
        norm = re.sub(r"\s+", " ", page.get_text("text"))
        if "order book" not in norm.lower():
            continue
        m = re.search(
            r"order\s+book[^\.]{0,140}?(?:₹|Rs\.?|INR)\s*([\d,]+\.\d{2})\s*(million|crore|cr)",
            norm, re.IGNORECASE,
        )
        if m:
            dec = clean_decimal(m.group(1))
            if dec and dec > 0:
                unit_lbl = "INR_Mn" if "mill" in m.group(2).lower() else "INR_Cr"
                found["ORDER_BOOK"] = _make_meta_field(
                    "ORDER_BOOK", str(dec), unit_lbl, "FY26", "2026-03-31", "CONSOLIDATED",
                    page, pno, "KPI / Order Book", m.group(1),
                )
                break
        for ln in group_words_into_lines(page.get_text("words")):
            txt_ln = " ".join(w[4] for w in ln)
            if re.search(r"order\s+book", txt_ln, re.IGNORECASE):
                nums = [w for w in ln if DEC_TOKEN_RE.match(w[4])]
                if nums:
                    has_q1 = bool(re.search(r"june\s+30,\s*2026|30\s+june\s+2026", norm, re.IGNORECASE))
                    chosen = nums[1] if (has_q1 and len(nums) >= 4) else nums[0]
                    dec = clean_decimal(chosen[4])
                    if dec and dec > 0:
                        unit_lbl = "INR_Cr" if "in crore" in norm.lower() else "INR_Mn"
                        found["ORDER_BOOK"] = _make_meta_field(
                            "ORDER_BOOK", str(dec), unit_lbl, "FY26", "2026-03-31", "CONSOLIDATED",
                            page, pno, "KPI / Order Book", chosen[4],
                        )
                        break

    # D. Credit Rating scan across Summary/Risk/Financial Indebtedness/MDA (handles ratings with or without inline agency)
    rating_pages = list(range(1, min(110, len(doc)) + 1))
    if toc.get("MDA"):
        mp = locate_pdf_page_by_printed(doc, toc["MDA"]) or (toc["MDA"] + 4)
        rating_pages.extend(range(mp, min(len(doc), mp + 15) + 1))

    for pno in rating_pages:
        if "CREDIT_RATING" in found:
            break
        page = doc[pno - 1]
        norm = re.sub(r"\s+", " ", page.get_text("text"))
        if "rating" not in norm.lower() and "crisil" not in norm.lower() and "icra" not in norm.lower():
            continue

        # Priority 1: Agency + Rating together (e.g. "CRISIL BBB+/Stable")
        m1 = re.search(
            r"\b(CRISIL|ICRA|CARE|IND|India\s+Ratings|Acuit[eé]|Brickwork)\s+([A-D]{1,3}[+-]?(?:\s*/\s*(?:Stable|Positive|Negative|Watch))?)\b",
            norm,
        )
        if m1:
            rating_str = f"{m1.group(1)} {m1.group(2)}"
            found["CREDIT_RATING"] = _make_meta_field(
                "CREDIT_RATING", rating_str, "RATING", "AS_OF_OFFER", f_iso, "ISSUER_RATING",
                page, pno, "Credit Rating Disclosure", m1.group(2),
            )
            break

        # Priority 2: "long term rating of BBB+/Stable" (looks ±250 chars for agency name if mentioned nearby)
        m2 = re.search(
            r"(?:long[- ]term\s+(?:credit\s+)?rating\s+of|assigned\s+a?\s*(?:long[- ]term\s+)?(?:credit\s+)?rating\s+of|credit\s+rating\s+of)\s*['\"‘“]?"
            r"([A-D]{1,3}[+-]?\s*/\s*(?:Stable|Positive|Negative|Watch)|[A-D]{1,3}[+-])",
            norm, re.IGNORECASE,
        )
        if m2:
            ctx = norm[max(0, m2.start() - 250) : min(len(norm), m2.end() + 250)]
            ag = re.search(r"\b(CRISIL|ICRA|CARE|India\s+Ratings|Acuit[eé]|Brickwork)\b", ctx)
            rating_val = re.sub(r"\s*/\s*", "/", m2.group(1).strip())
            rating_str = f"{ag.group(1)} {rating_val}" if ag else rating_val
            found["CREDIT_RATING"] = _make_meta_field(
                "CREDIT_RATING", rating_str, "RATING", "AS_OF_OFFER", f_iso, "ISSUER_RATING",
                page, pno, "Credit Rating Disclosure", m2.group(1).strip(),
            )
            break

    return list(found.values())


def parse_peer_numeric_row(row_text: str) -> Dict[str, Any]:
    """
    Robust row parser for SEBI RHP 'Comparison of accounting ratios with listed industry peers'
    tables: captures Basis (Standalone/Consolidated), P/E, Diluted EPS, RoNW (%), and NAV
    even when pdfplumber merges or shifts columns.
    """
    basis = "Standalone" if re.search(r"\bStandalone\b", row_text, re.I) else "Consolidated"
    after_basis = re.split(r"\b(?:Consolidated|Standalone)\b", row_text, maxsplit=1, flags=re.I)[-1]
    tokens = re.findall(r"(?:\d[\d,]*\.\d+|\d[\d,]*|\bN\.?A\.?\b)", after_basis, re.I)
    out: Dict[str, Any] = {"basis": basis, "eps": None, "pe_ratio": None, "ronw_pct": None, "nav": None}
    if len(tokens) >= 7:
        nav_raw = tokens[-1].replace(",", "")
        ronw_raw = tokens[-2].replace(",", "")
        eps_raw = tokens[-3].replace(",", "")
        pe_raw = tokens[-5].replace(",", "")
        out["nav"] = None if nav_raw.upper().startswith("N") else nav_raw
        out["ronw_pct"] = None if ronw_raw.upper().startswith("N") else ronw_raw
        out["eps"] = None if eps_raw.upper().startswith("N") else eps_raw
        out["pe_ratio"] = None if pe_raw.upper().startswith("N") else pe_raw
    return out


def _backfill_peer_pe_from_pymupdf(
    doc: pymupdf.Document,
    peers: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """
    If pdfplumber table extraction leaves pe_ratio, eps, or ronw_pct blank on any peer (due to
    wrapped 3-row headers, footnote superscripts, or spacer columns), locate the peer row on
    its PDF page via PyMuPDF word geometry and backfill aligned values.
    """
    missing = [p for p in peers if not str(p.get("pe_ratio") or "").strip() or not str(p.get("eps") or "").strip()]
    if not missing:
        return peers

    pages_needed = sorted({int(p["pdf_page"]) for p in missing if p.get("pdf_page")})
    for pno in pages_needed:
        if pno < 1 or pno > len(doc):
            continue
        page = doc[pno - 1]
        words = page.get_text("words")
        if not words:
            continue

        lines = group_words_into_lines(words)
        for pr in missing:
            if int(pr.get("pdf_page") or 0) != pno:
                continue
            key_tokens = [t.lower() for t in re.findall(r"[A-Za-z]{3,}", pr["company_name"]) if t.lower() not in ("and", "the", "for", "limited", "india", "technologies", "products")][:2]
            if not key_tokens:
                continue
            for li, ln in enumerate(lines):
                ln_txt = " ".join(w[4] for w in ln)
                next_txt = " ".join(w[4] for w in lines[li + 1]) if li + 1 < len(lines) else ""
                combined_raw = f"{ln_txt} {next_txt}".strip()
                if key_tokens[0] in ln_txt.lower() and all(kt in combined_raw.lower() for kt in key_tokens):
                    parsed = parse_peer_numeric_row(combined_raw)
                    if parsed.get("basis"):
                        pr["basis"] = parsed["basis"]
                    if not pr.get("pe_ratio") and parsed.get("pe_ratio"):
                        pr["pe_ratio"] = parsed["pe_ratio"]
                    if not pr.get("eps") and parsed.get("eps"):
                        pr["eps"] = parsed["eps"]
                    if not pr.get("ronw_pct") and parsed.get("ronw_pct"):
                        pr["ronw_pct"] = parsed["ronw_pct"]
                    if not pr.get("nav") and parsed.get("nav"):
                        pr["nav"] = parsed["nav"]
                    break

        # 1. Find the x-center of the "P/E" or "P / E" or "Price/Earnings" header column
        pe_x_center: Optional[float] = None
        for idx, w in enumerate(words):
            tok = re.sub(r"[^a-zA-Z/]", "", w[4]).upper()
            if tok in ("P/E", "PE") or tok.startswith("P/E"):
                pe_x_center = (w[0] + w[2]) / 2.0
                break
            if tok == "P" and idx + 2 < len(words):
                nxt = re.sub(r"[^a-zA-Z/]", "", words[idx + 1][4]).upper()
                nxt2 = re.sub(r"[^a-zA-Z/]", "", words[idx + 2][4]).upper()
                if nxt == "/" and nxt2 == "E" and abs(words[idx + 2][1] - w[1]) < 8:
                    pe_x_center = (w[0] + words[idx + 2][2]) / 2.0
                    break
        if pe_x_center is None:
            continue

        # 2. Group words into horizontal lines and match each peer's first 2 distinctive words
        for pr in missing:
            if int(pr.get("pdf_page") or 0) != pno or str(pr.get("pe_ratio") or "").strip():
                continue
            key_tokens = [t.lower() for t in re.findall(r"[A-Za-z]{3,}", pr["company_name"]) if t.lower() not in ("and", "the", "for", "limited", "india", "technologies", "products")][:2]
            if not key_tokens:
                continue

            for li, ln in enumerate(lines):
                ln_txt = " ".join(w[4] for w in ln).lower()
                next_txt = " ".join(w[4] for w in lines[li + 1]).lower() if li + 1 < len(lines) else ""
                combined_txt = f"{ln_txt} {next_txt}".strip()
                if key_tokens[0] not in ln_txt or not all(kt in combined_txt for kt in key_tokens):
                    continue
                candidate_words = list(ln)
                if li + 1 < len(lines) and abs(lines[li + 1][0][1] - ln[0][1]) < 24:
                    candidate_words.extend(lines[li + 1])

                best_val: Optional[str] = None
                best_dx = 999.0
                for cw in candidate_words:
                    cx = (cw[0] + cw[2]) / 2.0
                    dx = abs(cx - pe_x_center)
                    if dx > 42.0:
                        continue
                    dec = clean_decimal(cw[4])
                    if dec is not None and Decimal("1") <= dec <= Decimal("1000") and dx < best_dx:
                        best_dx = dx
                        best_val = str(dec)
                if best_val:
                    pr["pe_ratio"] = best_val
                    break
    return peers


def _parse_peers_from_pdfplumber_tables(
    tables: List[List[List[Optional[str]]]],
    in_crore: bool,
    printed: Optional[int],
    pdf_pno: int,
    seen_names: set,
) -> List[Dict[str, Any]]:
    peers: List[Dict[str, Any]] = []
    for tbl in tables:
        if not tbl or len(tbl) < 2:
            continue

        # Build merged header (handles 1-row, 2-row, or 3-row wrapped headers + footnote markers)
        hdr_idx = -1
        col_map: Dict[str, int] = {}
        headers: List[str] = []
        for r_i in range(min(4, len(tbl))):
            row = tbl[r_i]
            joined = " ".join((c or "").lower() for c in row)
            if ("name" in joined or "company" in joined) and ("p/e" in joined or "eps" in joined or "nav" in joined or "face value" in joined or "price" in joined):
                hdr_idx = r_i
                hdr_rows = [r for r in tbl[r_i : min(len(tbl), r_i + 3)] if r and not any("limited" in str(c or "").lower() for c in r[:2])]
                ncols = max(len(r) for r in hdr_rows)
                headers = []
                for c_i in range(ncols):
                    parts = [re.sub(r"\s+", " ", str(r[c_i] or "")).strip() for r in hdr_rows if c_i < len(r) and r[c_i]]
                    cl = re.sub(r"\s+", " ", " ".join(parts)).lower()
                    cl = re.sub(r"\s*/\s*", "/", cl)
                    cl = re.sub(r"\(\d+\)|\*|#|†", "", cl).strip()
                    headers.append(cl)
                    if "name" in cl or "company" in cl:
                        col_map.setdefault("name", c_i)
                    elif "standalone" in cl or "consolidated" in cl or "basis" in cl:
                        col_map.setdefault("basis", c_i)
                    elif "revenue" in cl or "total income" in cl:
                        col_map.setdefault("rev", c_i)
                    elif "face" in cl:
                        col_map.setdefault("fv", c_i)
                    elif "closing" in cl:
                        col_map.setdefault("close", c_i)
                    elif any(re.search(pat, cl) for pat in (r"\bp/e\b", r"\bp\.e\b", r"price/earn", r"price\s+to\s+earn", r"\bpe\s*ratio\b")):
                        col_map.setdefault("pe", c_i)
                    elif "diluted" in cl:
                        col_map["eps_diluted"] = c_i
                    elif "basic" in cl:
                        col_map.setdefault("eps_basic", c_i)
                    elif "eps" in cl:
                        col_map.setdefault("eps", c_i)
                    elif "ronw" in cl or "return on net" in cl:
                        col_map.setdefault("ronw", c_i)
                    elif "nav" in cl or "net asset" in cl:
                        col_map.setdefault("nav", c_i)
                hdr_idx = r_i + len(hdr_rows) - 1
                break

        if hdr_idx < 0 or "name" not in col_map:
            continue

        eps_col = col_map.get("eps_diluted", col_map.get("eps", col_map.get("eps_basic")))

        for row in tbl[hdr_idx + 1 :]:
            cells = [re.sub(r"\s+", " ", (c or "")).strip() for c in row]
            if col_map["name"] >= len(cells):
                continue
            cname = cells[col_map["name"]]
            cname_clean = re.sub(r"\s*\(\d+\)$", "", cname).rstrip("*^# ").strip()
            cname_low = cname_clean.lower()
            if not cname_clean or len(cname_clean) < 4 or cname_low in ("our", "company"):
                continue
            if any(
                skip in cname_low
                for skip in ("our company", "tonbo", "average", "median", "industry", "peer group", "note", "source", "particulars", "total", "lowest", "highest")
            ):
                continue
            if cname_low in seen_names:
                continue

            def _cell(k: Optional[int]) -> str:
                return cells[k] if (k is not None and k < len(cells)) else ""

            def _cell_num_dec(k: Optional[int]) -> Optional[Decimal]:
                if k is None:
                    return None
                for probe in (k, k + 1, k - 1):
                    if 0 <= probe < len(cells):
                        if probe != k and probe < len(headers) and headers[probe]:
                            continue
                        v = clean_decimal(cells[probe])
                        if v is not None:
                            return v
                return None

            pe_dec = _cell_num_dec(col_map.get("pe"))
            eps_dec = _cell_num_dec(eps_col)
            rev_dec = _cell_num_dec(col_map.get("rev"))
            nav_dec = _cell_num_dec(col_map.get("nav"))
            fv_dec = clean_decimal(_cell(col_map.get("fv")))
            ronw_dec = _cell_num_dec(col_map.get("ronw"))

            if pe_dec is None and eps_dec is None and rev_dec is None:
                continue

            rev_cr = rev_dec if (rev_dec is None or in_crore) else (rev_dec / Decimal("10"))
            raw_basis = _cell(col_map.get("basis")).lower()
            if "standalone" in raw_basis or "standalone" in cname_low:
                basis_val = "Standalone"
            else:
                basis_val = "Consolidated"

            seen_names.add(cname_low)
            peers.append(
                {
                    "company_name": cname_clean,
                    "basis": basis_val,
                    "face_value": f"{fv_dec:.0f}" if fv_dec is not None else "",
                    "revenue_cr": f"{rev_cr:.2f}" if rev_cr is not None else "",
                    "eps": f"{eps_dec:.2f}" if eps_dec is not None else "",
                    "nav": f"{nav_dec:.2f}" if nav_dec is not None else "",
                    "pe_ratio": f"{pe_dec:.2f}" if pe_dec is not None else "",
                    "ronw_pct": f"{ronw_dec:.2f}" if ronw_dec is not None else "",
                    "disclosure_date": "",
                    "printed_page": str(printed) if printed else None,
                    "pdf_page": pdf_pno,
                }
            )
    return peers


def _parse_peers_pymupdf_fallback(
    f_page: pymupdf.Page, in_crore: bool, printed: Optional[int], pdf_pno: int, seen_names: set
) -> List[Dict[str, Any]]:
    """Fallback for borderless peer tables: clusters rows containing 'Limited' + Consolidated/Standalone."""
    peers: List[Dict[str, Any]] = []
    lines = group_words_into_lines(f_page.get_text("words"), y_tol=5.0)
    # Merge multi-line company rows into logical blocks starting when Consolidated/Standalone appears
    for idx, ln in enumerate(lines):
        txt = " ".join(w[4] for w in ln)
        m_basis = re.search(r"\b(Consolidated|Standalone)\b", txt, re.IGNORECASE)
        if not m_basis:
            continue
        # Company name sits to the left of Consolidated/Standalone (and possibly the line right above/below)
        basis_x = next((w[0] for w in ln if re.match(r"^(Consolidated|Standalone)", w[4], re.IGNORECASE)), 180.0)
        name_parts = [w[4] for w in ln if w[2] < basis_x]
        if idx > 0:
            prev_txt = " ".join(w[4] for w in lines[idx - 1] if w[2] < basis_x)
            if prev_txt and not any(k in prev_txt.lower() for k in ("name of", "our company", "consolidated", "standalone", "face value", "revenue")):
                if len(lines[idx - 1]) <= 6 and not any(DEC_TOKEN_RE.match(w[4]) for w in lines[idx - 1]):
                    name_parts = prev_txt.split() + name_parts
        if idx + 1 < len(lines):
            next_left = [w[4] for w in lines[idx + 1] if w[2] < basis_x]
            next_nums = [w for w in lines[idx + 1] if w[0] >= basis_x and clean_decimal(w[4]) is not None]
            if next_left and not next_nums and any(t.lower() in ("limited", "ltd", "ltd.", "technologies", "products") for t in next_left):
                name_parts = name_parts + next_left

        cname = re.sub(r"\s+", " ", " ".join(name_parts)).rstrip("*^# ").strip()
        cname_low = cname.lower()
        if not cname or any(s in cname_low for s in ("our company", "tonbo", "name of", "peer group")):
            continue
        if cname_low in seen_names:
            continue

        # Parse numeric tokens to the right of Consolidated/Standalone:
        # Typical RHP order: [Revenue, FaceValue, ClosingPrice, P/E, EPS_Basic, EPS_Diluted, RoNW, NAV]
        right_nums = [clean_decimal(w[4]) for w in ln if w[0] > basis_x]
        right_nums = [n for n in right_nums if n is not None]
        if len(right_nums) < 5:
            continue

        rev_dec = right_nums[0]
        fv_dec = right_nums[1]
        # 8 numbers = [Rev, FV, Close, PE, BasicEPS, DilutedEPS, RoNW, NAV]
        if len(right_nums) >= 8:
            pe_dec, eps_dec, ronw_dec, nav_dec = right_nums[3], right_nums[5], right_nums[6], right_nums[7]
        elif len(right_nums) == 7:
            pe_dec, eps_dec, ronw_dec, nav_dec = right_nums[2], right_nums[4], right_nums[5], right_nums[6]
        else:
            pe_dec, eps_dec, ronw_dec, nav_dec = right_nums[2], right_nums[3], None, right_nums[-1]

        rev_cr = rev_dec if in_crore else (rev_dec / Decimal("10"))
        seen_names.add(cname_low)
        peers.append(
            {
                "company_name": cname,
                "basis": "Standalone" if "standalone" in m_basis.group(1).lower() else "Consolidated",
                "face_value": f"{fv_dec:.0f}",
                "revenue_cr": f"{rev_cr:.2f}",
                "eps": f"{eps_dec:.2f}",
                "nav": f"{nav_dec:.2f}",
                "pe_ratio": f"{pe_dec:.2f}",
                "ronw_pct": f"{ronw_dec:.2f}" if ronw_dec is not None else "",
                "disclosure_date": "",
                "printed_page": str(printed) if printed else None,
                "pdf_page": pdf_pno,
            }
        )
    return peers


def extract_listed_peers(
    pdf_path: Path, doc: pymupdf.Document, toc: Dict[str, int]
) -> Tuple[List[Dict[str, Any]], Optional[Dict[str, Any]]]:
    """Extracts Listed Industry Peers & exact closing-price disclosure date from Basis for Offer Price."""
    bp_printed = toc.get("BASIS_FOR_OFFER_PRICE")
    if not bp_printed:
        return [], None

    start_pdf = locate_pdf_page_by_printed(doc, bp_printed) or (bp_printed + 4)
    end_pdf = min(len(doc), start_pdf + 18)

    peers: List[Dict[str, Any]] = []
    seen_names: set = set()
    disclosure_field: Optional[Dict[str, Any]] = None
    disc_iso: Optional[str] = None
    fallback_date_field: Optional[Dict[str, Any]] = None

    with pdfplumber.open(pdf_path) as plumber_pdf:
        for pno in range(start_pdf, end_pdf + 1):
            f_page = doc[pno - 1]
            txt = f_page.get_text("text")
            norm = re.sub(r"\s+", " ", txt)
            low = norm.lower()

            # Priority 1: Strictly match "closing (market) price ... as on <DATE>" (ignores auditor/RHP filing date)
            if not disc_iso:
                m_close = re.search(
                    r"closing\s+(?:market\s+)?price(?:\s+on\s+(?:NSE|BSE))?\s*(?:as\s+on|as\s+of|dated)\s*"
                    r"([A-Z][a-z]+\s+\d{1,2},\s+20\d{2}|\d{1,2}\s+[A-Z][a-z]+\s+20\d{2})",
                    norm, re.IGNORECASE,
                )
                if m_close:
                    iso = parse_date_to_iso(m_close.group(1))
                    if iso:
                        disc_iso = iso
                        disclosure_field = _make_meta_field(
                            "PEER_DISCLOSURE_DATE", iso, "DATE", "AS_OF_OFFER", iso, "STATIC",
                            f_page, pno, "Basis for Offer Price (Peers)", m_close.group(1),
                        )

            is_peer_page = (
                ("listed industry peer" in low or "comparison of accounting ratios" in low or "peer group" in low)
                and ("p/e" in low or "nav" in low)
            )
            if not is_peer_page:
                continue

            if not fallback_date_field and not disc_iso:
                m_fb = re.search(
                    r"(?:as\s+on|as\s+of)\s+([A-Z][a-z]+\s+\d{1,2},\s+20\d{2}|\d{1,2}\s+[A-Z][a-z]+\s+20\d{2})",
                    norm, re.IGNORECASE,
                )
                if m_fb:
                    iso_fb = parse_date_to_iso(m_fb.group(1))
                    if iso_fb:
                        fallback_date_field = _make_meta_field(
                            "PEER_DISCLOSURE_DATE", iso_fb, "DATE", "AS_OF_OFFER", iso_fb, "STATIC",
                            f_page, pno, "Basis for Offer Price (Peers)", m_fb.group(1),
                        )

            printed = read_printed_page_number(f_page)
            in_crore = ("in crore" in low or "₹ crore" in low) and "in million" not in low
            p_page = plumber_pdf.pages[pno - 1]

            # Strategy A: pdfplumber default lines, then text-assisted
            found_on_page = _parse_peers_from_pdfplumber_tables(
                p_page.extract_tables() or [], in_crore, printed, pno, seen_names
            )
            if not found_on_page:
                found_on_page = _parse_peers_from_pdfplumber_tables(
                    p_page.extract_tables(table_settings={"vertical_strategy": "text", "horizontal_strategy": "lines"}) or [],
                    in_crore, printed, pno, seen_names,
                )
            # Strategy B: PyMuPDF word-coordinate fallback for borderless tables
            if not found_on_page:
                found_on_page = _parse_peers_pymupdf_fallback(f_page, in_crore, printed, pno, seen_names)

            peers.extend(found_on_page)

    if not disclosure_field and fallback_date_field:
        disclosure_field = fallback_date_field
        disc_iso = fallback_date_field["raw_value"]

    if disc_iso:
        for p in peers:
            p["disclosure_date"] = disc_iso

    peers = _backfill_peer_pe_from_pymupdf(doc, peers)
    return peers, disclosure_field


# ---------------------------------------------------------------------------
# 4. P-05: Full Anchor Investor Table + Anchor Allocation Price Extractor
# ---------------------------------------------------------------------------
def extract_anchor_tables(pdf_path: Path, doc: pymupdf.Document) -> Dict[str, Any]:
    tables_split: List[List[Dict[str, Any]]] = []
    current: List[Dict[str, Any]] = []
    last_sno = 0

    p1 = doc[0]
    p1_norm = re.sub(r"\s+", " ", p1.get_text("text"))
    anchor_price: Optional[Tuple[str, Optional[Dict[str, float]]]] = None
    m_price = re.search(
        r"(?:allocation\s+price|issue\s+price|offer\s+price|at\s+a\s+price)\s*(?:of|:)?\s*(?:₹|Rs\.?|INR)\s*([\d,]+(?:\.\d+)?)\s*(?:/-|per\s+equity\s+share)",
        p1_norm, re.IGNORECASE,
    )
    if m_price:
        p_clean = m_price.group(1).replace(",", "")
        anchor_price = (p_clean, find_token_bbox(p1, m_price.group(1)))

    with pdfplumber.open(pdf_path) as pdf:
        for p_idx, page in enumerate(pdf.pages, start=1):
            for tbl in page.extract_tables() or []:
                for row in tbl:
                    cells = [re.sub(r"\s+", " ", (c or "")).strip() for c in row]
                    if len(cells) >= 4 and re.match(r"^\d{1,3}\.?$", cells[0]):
                        sno = int(cells[0].rstrip("."))
                        shares = clean_decimal(cells[2])
                        if shares is None or shares <= 0:
                            continue
                        if sno == 1 and last_sno > 1:
                            tables_split.append(current)
                            current = []
                        current.append({"sno": sno, "investor": cells[1], "shares": int(shares), "pdf_page": p_idx})
                        last_sno = sno
    if current:
        tables_split.append(current)

    names = ["ALL_ANCHOR_INVESTORS", "DOMESTIC_MUTUAL_FUNDS", "DOMESTIC_LIFE_INSURERS"]
    summary: Dict[str, Any] = {"TABLES": {}, "ANCHOR_PRICE": anchor_price}
    for idx, rows in enumerate(tables_split):
        key = names[idx] if idx < len(names) else f"SUBTABLE_{idx + 1}"
        total = sum(r["shares"] for r in rows)
        top5 = sorted(rows, key=lambda x: x["shares"], reverse=True)[:5]
        summary["TABLES"][key] = rows
        summary[key] = {
            "row_count": len(rows),
            "sum_shares": total,
            "top5_pct": round(100.0 * sum(r["shares"] for r in top5) / total, 2) if total else 0.0,
        }

    if "ALL_ANCHOR_INVESTORS" in summary:
        tot = summary["ALL_ANCHOR_INVESTORS"]["sum_shares"]
        mf = summary.get("DOMESTIC_MUTUAL_FUNDS", {}).get("sum_shares", 0)
        ins = summary.get("DOMESTIC_LIFE_INSURERS", {}).get("sum_shares", 0)
        summary["SEBI_CHECKS"] = {
            "total_shares": tot,
            "mf_shares": mf,
            "insurer_shares": ins,
            "mf_pct": round(100.0 * mf / tot, 2),
            "mf_floor_33_33": "PASS" if (mf / tot) >= (1 / 3) else "FAIL",
            "insurer_pct": round(100.0 * ins / tot, 2),
            "insurer_floor_6_67": "PASS" if (ins / tot) >= 0.0667 else "FAIL",
            "fpi_other_pct": round(100.0 * (tot - mf - ins) / tot, 2),
            "top5_pct": summary["ALL_ANCHOR_INVESTORS"]["top5_pct"],
        }
    return summary


def run_tie_out_check(fields: List[Dict[str, Any]], period: str = "FY26") -> str:
    fmap = {f["field_name"]: Decimal(f["raw_value"]) for f in fields if f["period"] == period and clean_decimal(f["raw_value"]) is not None}
    msgs = []
    if {"TOTAL_EQUITY", "TOTAL_LIABILITIES", "TOTAL_ASSETS"}.issubset(fmap):
        bs_delta = (fmap["TOTAL_EQUITY"] + fmap["TOTAL_LIABILITIES"]) - fmap["TOTAL_ASSETS"]
        msgs.append(f"BS({period}) Delta={bs_delta} Mn [{'PASS' if abs(bs_delta) <= Decimal('0.02') else 'FAIL'}]")
    if {"NET_OCF", "NET_ICF", "NET_FCF", "NET_CASH_CHANGE"}.issubset(fmap):
        cf_delta = (fmap["NET_OCF"] + fmap["NET_ICF"] + fmap["NET_FCF"]) - fmap["NET_CASH_CHANGE"]
        msgs.append(f"CF({period}) Delta={cf_delta} Mn [{'PASS' if abs(cf_delta) <= Decimal('0.02') else 'FAIL'}]")
    return " | ".join(msgs) if msgs else "Tie-out fields incomplete"


# ---------------------------------------------------------------------------
# 5. Reusable Service Entrypoints
# ---------------------------------------------------------------------------
def ingest_single_document(
    conn: sqlite3.Connection,
    deal_id: str,
    pdf_path: Path,
    version: str = "v1.0",
    doc_id: Optional[str] = None,
    doc_type_override: Optional[str] = None,
    confidentiality: str = "PUBLIC",
    actor_id: str = "SYSTEM",
    retrieval_ts: Optional[str] = None,
    version_date: Optional[str] = None,
    source_owner: str = "FILING",
    primary_evidence_allowed: bool = True,
    license_flag: str = "STANDARD",
    verbose: bool = True,
) -> Dict[str, Any]:
    digest = sha256_file(pdf_path)
    now_ts = utc_now_iso()
    rank_map = {
        "RHP": 1, "DRHP": 1, "EXCHANGE_FILING": 2, "PRICE_BAND_AD": 2,
        "ANCHOR_LETTER": 3, "RATING_RATIONALE": 3,
        "INVESTMENT_POLICY": 4, "CME_SUMMARY": 4,
        "PUBLIC_SNAPSHOT": 5, "SAMPLE_NOTE": 6, "PRIOR_WORKING": 6,
    }

    if not doc_id:
        cnt = conn.execute("SELECT COUNT(*) FROM documents WHERE deal_id=?", (deal_id,)).fetchone()[0]
        doc_id = f"{deal_id}-DOC-{cnt + 1:02d}" if deal_id != "TONBO-2026" else f"DOC-{cnt + 1:02d}"

    is_pdf = pdf_path.suffix.lower() == ".pdf"
    if is_pdf:
        doc = pymupdf.open(pdf_path)
        detected_type, fdate, rank, is_scanned = detect_doc_type_and_date(doc)
        if doc_type_override and doc_type_override.upper() not in ("AUTO", ""):
            dtype = doc_type_override.upper()
            rank = rank_map.get(dtype, rank)
        else:
            dtype = detected_type
        page_count = len(doc)
        from backend.organizer_parsers import resolve_default_source_owner, resolve_smart_filing_date
        _first_txt = "\n".join(doc[i].get_text("text") or "" for i in range(min(3, page_count)))
        _smart_dt = resolve_smart_filing_date(pdf_path, _first_txt, dtype)
        if _smart_dt != "UNKNOWN":
            fdate = _smart_dt
        source_owner = resolve_default_source_owner(pdf_path, dtype, source_owner)
    else:
        doc = None
        dtype = (doc_type_override or "PUBLIC_SNAPSHOT").upper()
        fdate = version_date or now_ts[:10]
        rank = rank_map.get(dtype, 5)
        is_scanned = False
        page_count = 1
        from backend.organizer_parsers import resolve_default_source_owner
        source_owner = resolve_default_source_owner(pdf_path, dtype, source_owner)

    # Task 1 Rule: Sample notes & prior workings are layout references only — never primary evidence
    if dtype in ("SAMPLE_NOTE", "PRIOR_WORKING"):
        primary_evidence_allowed = False
    if confidentiality.upper() == "RESTRICTED" and license_flag == "STANDARD":
        license_flag = "RESTRICTED_INTERNAL"

    eff_version_date = version_date or fdate
    f_iso = parse_date_to_iso(eff_version_date) or now_ts[:10]

    def _save_doc_row() -> None:
        conn.execute(
            """
            INSERT OR REPLACE INTO documents
                (doc_id, deal_id, file_name, storage_uri, detected_type, filing_date, source_rank,
                 confidentiality, sha256_checksum, is_scanned, page_count, ingestion_ts,
                 retrieval_ts, version_date, source_owner, primary_evidence_allowed, license_flag)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                doc_id, deal_id, pdf_path.name, str(pdf_path), dtype, fdate, rank,
                confidentiality.upper(), digest, int(is_scanned), page_count, now_ts,
                retrieval_ts or now_ts, eff_version_date, source_owner,
                int(primary_evidence_allowed), license_flag,
            ),
        )
        conn.commit()

    def _insert_fields(fields_list: List[Dict[str, Any]]) -> None:
        conn.execute("DELETE FROM extracted_fields WHERE deal_id=? AND version=? AND source_doc_id=?", (deal_id, version, doc_id))
        for f in fields_list:
            conn.execute(
                """
                INSERT INTO extracted_fields
                    (field_id, deal_id, version, field_name, raw_value, unit, period, period_date,
                     basis, source_doc_id, printed_page, pdf_page, page_offset, section_ref,
                     bbox_json, s_parser_agree, confidence, validation_status, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    f"FLD-{uuid.uuid4().hex[:8].upper()}", deal_id, version,
                    f["field_name"], f["raw_value"], f["unit"], f["period"], f["period_date"],
                    f["basis"], doc_id, f["printed_page"], f["pdf_page"], f["page_offset"],
                    f["section_ref"], json.dumps(f["bbox"]) if f.get("bbox") else None,
                    f.get("s_parser_agree", 1.0), f["confidence"], f["validation_status"], now_ts,
                ),
            )
        conn.commit()

    _save_doc_row()
    ev_hash = append_audit(conn, deal_id, version, actor_id, "INGEST", doc_id, f"{dtype} ({eff_version_date})", f"Ingested {pdf_path.name}")

    extracted_count = 0
    uncertain_crops = 0
    peers_count = 0
    anchor_rows_saved = 0

    if verbose:
        print(f"[{doc_id}] {pdf_path.name} -> {dtype} ({eff_version_date}, {page_count} pp, primary={primary_evidence_allowed})")

    if not primary_evidence_allowed:
        append_audit(conn, deal_id, version, actor_id, "PRIMARY_EVIDENCE_BLOCKED", doc_id, dtype, "Reference/template document excluded from primary fact extraction")
        if doc is not None:
            doc.close()
        return {
            "doc_id": doc_id, "file_name": pdf_path.name, "detected_type": dtype,
            "filing_date": fdate, "sha256": digest, "extracted_count": 0,
            "primary_evidence_allowed": False, "license_flag": license_flag, "audit_hash": ev_hash,
        }

    if doc is not None and dtype in ("DRHP", "RHP"):
        toc = find_toc_sections(doc)
        printed_start = toc.get("RESTATED_FINANCIALS") or toc.get("SUMMARY_FINANCIALS") or 312
        pdf_start = locate_pdf_page_by_printed(doc, printed_start) or (printed_start + 4)
        stmt_pages = find_statement_pages(doc, pdf_start, pdf_start + 15)
        if not stmt_pages:
            stmt_pages = find_statement_pages(doc, 1, len(doc))

        fin_fields = extract_financial_rows(pdf_path, doc, stmt_pages)
        from backend.statement_discovery import (
            detect_cover_offer_structure,
            extract_generic_financial_statements_fallback,
            extract_listed_peers_generic,
        )

        if len(fin_fields) < 6:
            fb_fields = extract_generic_financial_statements_fallback(pdf_path, deal_id, doc_id)
            if fb_fields:
                fin_fields.extend(fb_fields)
        meta_fields = extract_offer_and_kpi_fields(doc, toc, fdate)
        peers_list, disc_field = extract_listed_peers(pdf_path, doc, toc)

        if not peers_list:
            gen_peers = extract_listed_peers_generic(str(pdf_path))
            if gen_peers["status"] == "EXTRACTED":
                peers_list = gen_peers["peers"]
            elif gen_peers["status"] == "VERIFIED_NO_LISTED_PEERS":
                meta_fields.append(
                    {
                        "field_name": "LISTED_PEERS_STATUS",
                        "raw_value": "VERIFIED_NO_LISTED_PEERS",
                        "unit": "TEXT",
                        "period": "AS_OF_OFFER",
                        "period_date": fdate or "",
                        "basis": "STATIC",
                        "printed_page": str(gen_peers.get("pdf_page") or 1),
                        "pdf_page": int(gen_peers.get("pdf_page") or 1),
                        "page_offset": 0,
                        "section_ref": "BASIS_FOR_OFFER_PRICE",
                        "bbox": None,
                        "s_parser_agree": 1.0,
                        "confidence": 0.95,
                        "validation_status": "VERIFIED",
                    }
                )
        cov_offer = detect_cover_offer_structure(doc)
        existing_meta_names = {m["field_name"] for m in meta_fields}
        if cov_offer.get("ISSUE_TYPE") and cov_offer["ISSUE_TYPE"] != "UNKNOWN" and "ISSUE_TYPE" not in existing_meta_names:
            meta_fields.append(
                {
                    "field_name": "ISSUE_TYPE",
                    "raw_value": cov_offer["ISSUE_TYPE"],
                    "unit": "TEXT",
                    "period": "AS_OF_OFFER",
                    "period_date": fdate or "",
                    "basis": "OFFER_BASIS",
                    "printed_page": "1",
                    "pdf_page": 1,
                    "page_offset": 0,
                    "section_ref": "COVER_PAGE",
                    "bbox": None,
                    "s_parser_agree": 1.0,
                    "confidence": 0.95,
                    "validation_status": "VERIFIED",
                }
            )
        if disc_field:
            meta_fields.append(disc_field)

        all_fields = fin_fields + meta_fields
        _insert_fields(all_fields)
        conn.execute("DELETE FROM ocr_review_items WHERE deal_id=? AND version=? AND item_id LIKE ?", (deal_id, version, f"RHP-{deal_id}-{doc_id}-%"))
        conn.execute("DELETE FROM listed_peers WHERE deal_id=? AND version=? AND source_doc_id=?", (deal_id, version, doc_id))

        for f in all_fields:
            if (f["confidence"] < 0.85 or f["s_parser_agree"] < 1.0) and f.get("bbox"):
                f_page = doc[f["pdf_page"] - 1]
                crop_name = crop_uncertain_field(f_page, deal_id, doc_id, f["field_name"], f["period"], f["bbox"])
                item_id = f"RHP-{deal_id}-{doc_id}-{f['field_name']}-{f['period']}"
                conn.execute(
                    """
                    INSERT OR REPLACE INTO ocr_review_items
                        (item_id, deal_id, version, source_file, pdf_page, clause_anchor,
                         extracted_text, extracted_value, s_ocr, s_agree, s_tie_out, confidence,
                         crop_png_path, validation_status, reviewer_id, reviewer_reason, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        item_id, deal_id, version, pdf_path.name, f["pdf_page"],
                        f"{f['field_name']} | {f['period']} | {f['section_ref']}",
                        f"Dual-parser disagreement on p.{f['printed_page']} (PDF {f['pdf_page']}): PyMuPDF={f['raw_value']} {f['unit']}",
                        f["raw_value"], 1.0, f["s_parser_agree"], 1.0, f["confidence"],
                        crop_name, "NEEDS_REVIEW", None, None, now_ts,
                    ),
                )
                uncertain_crops += 1

        for pr in peers_list:
            conn.execute(
                """
                INSERT INTO listed_peers
                    (peer_id, deal_id, version, source_doc_id, company_name, basis, face_value,
                     revenue_cr, eps, nav, pe_ratio, ronw_pct, disclosure_date, printed_page, pdf_page, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    f"PR-{uuid.uuid4().hex[:8].upper()}", deal_id, version, doc_id,
                    pr["company_name"], pr["basis"], pr["face_value"], pr["revenue_cr"],
                    pr["eps"], pr["nav"], pr["pe_ratio"], pr["ronw_pct"],
                    pr["disclosure_date"], pr["printed_page"], pr["pdf_page"], now_ts,
                ),
            )
        peers_count = len(peers_list)
        conn.commit()
        extracted_count = len(all_fields)

        if verbose:
            fin_agree = sum(1 for f in fin_fields if f["s_parser_agree"] >= 1.0)
            pct = (100.0 * fin_agree / len(fin_fields)) if fin_fields else 0.0
            meta_summary = {m["field_name"]: m["raw_value"] for m in meta_fields}
            print(f"   Statement Pgs : {stmt_pages} | Fin Fields: {len(fin_fields)} (Agree=1.0: {fin_agree}/{len(fin_fields)}, {pct:.1f}%)")
            print(f"   Offer & KPIs  : {meta_summary}")
            print(f"   Listed Peers  : {peers_count} peer(s) saved -> {[p['company_name'] for p in peers_list]}")
            print(f"   Uncertain Crop: {uncertain_crops} RHP row(s) queued to Screen 3")
            print(f"   Live Tie-Outs : {run_tie_out_check(fin_fields, 'FY26')}")

    elif doc is not None and dtype == "ANCHOR_LETTER":
        anchor = extract_anchor_tables(pdf_path, doc)
        sebi = anchor.get("SEBI_CHECKS", {})
        anchor_price = anchor.get("ANCHOR_PRICE")

        conn.execute("DELETE FROM anchor_allocations WHERE deal_id=? AND version=? AND source_doc_id=?", (deal_id, version, doc_id))
        for cat_name, rows in anchor.get("TABLES", {}).items():
            for r in rows:
                conn.execute(
                    """
                    INSERT INTO anchor_allocations
                        (alloc_id, deal_id, version, source_doc_id, category, sno, investor_name, shares, pdf_page, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        f"ANC-{uuid.uuid4().hex[:8].upper()}", deal_id, version, doc_id,
                        cat_name, r["sno"], r["investor"], r["shares"], r["pdf_page"], now_ts,
                    ),
                )
                anchor_rows_saved += 1

        summary_fields = []
        for fname, val, unit, bbox in [
            ("ANCHOR_TOTAL_SHARES", sebi.get("total_shares"), "SHARES", None),
            ("ANCHOR_MF_SHARES", sebi.get("mf_shares"), "SHARES", None),
            ("ANCHOR_INSURER_SHARES", sebi.get("insurer_shares"), "SHARES", None),
            ("ANCHOR_MF_PCT", sebi.get("mf_pct"), "PCT", None),
            ("ANCHOR_INSURER_PCT", sebi.get("insurer_pct"), "PCT", None),
            ("ANCHOR_FPI_OTHER_PCT", sebi.get("fpi_other_pct"), "PCT", None),
            ("ANCHOR_TOP5_PCT", sebi.get("top5_pct"), "PCT", None),
        ] + ([("CAP_PRICE", anchor_price[0], "INR", anchor_price[1])] if anchor_price else []):
            if val is not None:
                summary_fields.append({
                    "field_name": fname, "raw_value": str(val), "unit": unit,
                    "period": "AS_OF_OFFER", "period_date": f_iso, "basis": "OFFER_BASIS",
                    "printed_page": "1", "pdf_page": 1, "page_offset": 0,
                    "section_ref": "BSE Anchor Intimation", "bbox": bbox,
                    "s_parser_agree": 1.0, "confidence": 1.0, "validation_status": "VERIFIED",
                })
        _insert_fields(summary_fields)
        extracted_count = len(summary_fields)
        if verbose:
            print(f"   Anchor Price  : {anchor_price[0] if anchor_price else 'NOT_FOUND'} INR | Saved Rows: {anchor_rows_saved} across {len(anchor.get('TABLES', {}))} tables")
            print(f"   SEBI Checks   : {sebi}")

    elif doc is not None and dtype == "PRICE_BAND_AD":
        pba_fields, pba_ocr = parse_price_band_ad(pdf_path, doc, deal_id, doc_id, f_iso)
        _insert_fields(pba_fields)
        for it in pba_ocr:
            conn.execute(
                """
                INSERT OR REPLACE INTO ocr_review_items
                    (item_id, deal_id, version, source_file, pdf_page, clause_anchor,
                     extracted_text, extracted_value, s_ocr, s_agree, s_tie_out, confidence,
                     crop_png_path, validation_status, reviewer_id, reviewer_reason, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    it["item_id"], deal_id, version, it["source_file"], it["pdf_page"],
                    it["clause_anchor"], it["extracted_text"], it["extracted_value"],
                    it["s_ocr"], it["s_agree"], it["s_tie_out"], it["confidence"],
                    it["crop_png_path"], it["validation_status"], None, None, now_ts,
                ),
            )
            uncertain_crops += 1
        conn.commit()
        extracted_count = len(pba_fields)

    elif dtype == "CME_SUMMARY":
        cme_fields = parse_cme_summary(pdf_path, f_iso)
        _insert_fields(cme_fields)
        extracted_count = len(cme_fields)

    elif doc is not None and dtype == "RATING_RATIONALE":
        rat_fields, detected_lic = parse_rating_rationale(doc, f_iso)
        if detected_lic != "STANDARD":
            license_flag = detected_lic
            _save_doc_row()
        _insert_fields(rat_fields)
        extracted_count = len(rat_fields)

    elif dtype == "PUBLIC_SNAPSHOT" and not is_pdf:
        snap_fields = parse_public_snapshot(pdf_path, f_iso)
        _insert_fields(snap_fields)
        extracted_count = len(snap_fields)

    if doc is not None:
        doc.close()

    # Phase 2: Wire organizer_parsers & UC2 Data Dictionary / Forensic RHP extractors
    from backend.organizer_parsers import (
        detect_rhp_vs_crisil_conflicts,
        extract_board_governance_roster,
        extract_rhp_forensic_and_dictionary_fields,
        extract_selling_shareholder_waca,
        parse_cme_pptx,
        parse_nse_issue_info,
        parse_postanchor_parameters,
        parse_price_band_ad as org_parse_price_band_ad,
        parse_public_portal_snapshot,
        parse_rating_rationale as org_parse_rating_rationale,
    )
    from backend.evidence_graph import infer_lifecycle_stage, init_phase4_tables

    conn.execute("UPDATE documents SET source_owner=? WHERE doc_id=?", (source_owner, doc_id))

    extra_fields: Dict[str, Dict[str, Any]] = {}
    low_name = pdf_path.name.lower()

    if dtype == "RHP" and pdf_path.suffix.lower() == ".pdf" and primary_evidence_allowed:
        extra_fields.update(extract_rhp_forensic_and_dictionary_fields(pdf_path))
        init_phase4_tables(conn)
        cap_row = conn.execute(
            "SELECT raw_value FROM extracted_fields WHERE deal_id=? AND field_name='CAP_PRICE' ORDER BY confidence DESC LIMIT 1",
            (deal_id,),
        ).fetchone()
        cap_dec = None
        if cap_row:
            try:
                cap_dec = Decimal(str(cap_row["raw_value"]).replace(",", ""))
            except Exception:
                cap_dec = None
        waca_rows = extract_selling_shareholder_waca(pdf_path, cap_price=cap_dec)
        if waca_rows:
            conn.execute("DELETE FROM selling_shareholders WHERE deal_id=?", (deal_id,))
            now_iso = utc_now_iso()
            conn.executemany(
                """
                INSERT INTO selling_shareholders (
                    deal_id, shareholder_name, category, shares_offered,
                    waca_inr, waca_display, exit_multiple_display, exit_multiple_numeric,
                    pdf_page, source_file, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        deal_id, r["shareholder_name"], r["category"], r["shares_offered"],
                        r["waca_inr"], r["waca_display"], r["exit_multiple_display"],
                        r["exit_multiple_numeric"], r["pdf_page"], r["source_file"], now_iso,
                    )
                    for r in waca_rows
                ],
            )
        board_rows = extract_board_governance_roster(pdf_path)
        if board_rows:
            conn.execute("DELETE FROM board_directors WHERE deal_id=?", (deal_id,))
            now_iso = utc_now_iso()
            conn.executemany(
                """
                INSERT INTO board_directors (
                    deal_id, director_name, designation, category, din, pdf_page, source_file, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        deal_id, r["director_name"], r["designation"], r["category"],
                        r["din"], r["pdf_page"], r["source_file"], now_iso,
                    )
                    for r in board_rows
                ],
            )

    elif dtype == "NSE_ISSUE_INFO" or "issue information" in low_name:
        parsed = parse_nse_issue_info(pdf_path)
        extra_fields.update(parsed["fields"])
        if parsed.get("retrieval_timestamp"):
            conn.execute("UPDATE documents SET retrieval_ts=? WHERE doc_id=?", (parsed["retrieval_timestamp"], doc_id))

    elif dtype == "NSE_POSTANCHOR_PARAMS" or "postanchor" in low_name:
        extra_fields.update(parse_postanchor_parameters(pdf_path)["fields"])

    elif dtype == "PRICE_BAND_AD" or "price band" in low_name:
        pb = org_parse_price_band_ad(pdf_path, crops_dir=CROPS_DIR)
        extra_fields.update(pb["fields"])
        if pdf_path.suffix.lower() == ".pdf" and primary_evidence_allowed:
            init_phase4_tables(conn)
            cap_dec = None
            if "CAP_PRICE" in pb["fields"]:
                try:
                    cap_dec = Decimal(str(pb["fields"]["CAP_PRICE"]["value"]).replace(",", ""))
                except Exception:
                    cap_dec = None
            waca_rows = extract_selling_shareholder_waca(pdf_path, cap_price=cap_dec)
            if waca_rows:
                conn.execute("DELETE FROM selling_shareholders WHERE deal_id=?", (deal_id,))
                now_iso = utc_now_iso()
                conn.executemany(
                    """
                    INSERT INTO selling_shareholders (
                        deal_id, shareholder_name, category, shares_offered,
                        waca_inr, waca_display, exit_multiple_display, exit_multiple_numeric,
                        pdf_page, source_file, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        (
                            deal_id, r["shareholder_name"], r["category"], r["shares_offered"],
                            r["waca_inr"], r["waca_display"], r["exit_multiple_display"],
                            r["exit_multiple_numeric"], r["pdf_page"], r["source_file"], now_iso,
                        )
                        for r in waca_rows
                    ],
                )

    elif dtype == "CME_SUMMARY" and pdf_path.suffix.lower() == ".pptx":
        cme = parse_cme_pptx(pdf_path)
        extra_fields.update(cme["fields"])
        if "CME_EXISTING_EXPOSURE_CR" in cme["fields"]:
            conn.execute(
                "UPDATE deal_state SET existing_cme_sep_cr=? WHERE deal_id=?",
                (cme["fields"]["CME_EXISTING_EXPOSURE_CR"]["value"], deal_id),
            )

    elif dtype == "RATING_RATIONALE" or "rating rationale" in low_name:
        rr = org_parse_rating_rationale(pdf_path)
        extra_fields.update(rr["fields"])
        rev_row = conn.execute(
            "SELECT raw_value, unit FROM extracted_fields WHERE deal_id=? AND field_name='REVENUE_FROM_OPS' AND period='FY26' ORDER BY confidence DESC LIMIT 1",
            (deal_id,),
        ).fetchone()
        pat_row = conn.execute(
            "SELECT raw_value, unit FROM extracted_fields WHERE deal_id=? AND field_name='RESTATED_PAT' AND period='FY26' ORDER BY confidence DESC LIMIT 1",
            (deal_id,),
        ).fetchone()
        if rev_row and pat_row:
            def _as_cr(val: Any, unit: str) -> Decimal:
                d = Decimal(str(val).replace(",", ""))
                u = str(unit).upper()
                if "LAKH" in u:
                    return d / Decimal("100")
                if "MN" in u or "MILLION" in u:
                    return d / Decimal("10")
                return d
            conflicts = detect_rhp_vs_crisil_conflicts(
                _as_cr(rev_row["raw_value"], rev_row["unit"]),
                _as_cr(pat_row["raw_value"], pat_row["unit"]),
                rr,
            )
            for idx, cf in enumerate(conflicts, start=1):
                ex_id = f"EX-CRISIL-{deal_id}-{cf['field_name']}-{idx}"
                conn.execute(
                    """
                    INSERT OR REPLACE INTO exceptions (
                        exception_id, deal_id, version, category, severity,
                        detected_condition, competing_values_json, adjudication_status
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, 'OPEN')
                    """,
                    (
                        ex_id,
                        deal_id,
                        version,
                        cf["category"],
                        cf["severity"],
                        cf["detected_condition"],
                        json.dumps(cf["competing_values"]),
                    ),
                )

    elif dtype == "PUBLIC_SNAPSHOT":
        snap = parse_public_portal_snapshot(pdf_path, retrieval_ts=retrieval_ts or "")
        extra_fields.update(snap["fields"])
        if snap.get("stale_24h"):
            conn.execute("UPDATE documents SET stale_24h=1 WHERE doc_id=?", (doc_id,))
            conn.execute(
                """
                INSERT OR REPLACE INTO exceptions (
                    exception_id, deal_id, version, category, severity,
                    detected_condition, competing_values_json, adjudication_status
                ) VALUES (?, ?, ?, 'STALE_MARKET_DATA', 'MEDIUM', ?, '[]', 'OPEN')
                """,
                (
                    f"EX-STALE-{doc_id}",
                    deal_id,
                    version,
                    f"Public snapshot {pdf_path.name} is stale (>24h) or missing retrieval timestamp ({snap['retrieval_timestamp']}).",
                ),
            )
        if "GMP_INR" in snap["fields"]:
            conn.execute(
                "UPDATE deal_state SET gmp_inr=?, gmp_source=?, gmp_timestamp=? WHERE deal_id=?",
                (snap["fields"]["GMP_INR"]["value"], snap["source_owner"], snap["retrieval_timestamp"], deal_id),
            )

    for fname, meta in extra_fields.items():
        fid = f"EF-{doc_id}-{fname}"
        pg_int = int(meta.get("page", 1))
        conn.execute(
            """
            INSERT OR REPLACE INTO extracted_fields (
                field_id, deal_id, version, source_doc_id, field_name,
                raw_value, unit, period, period_date, basis,
                printed_page, pdf_page, page_offset, section_ref,
                bbox_json, s_parser_agree, confidence, validation_status,
                created_at, criticality
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 'AS_OF_OFFER', '', 'CONSOLIDATED', ?, ?, 0, ?, NULL, 1.0, 0.98, 'VERIFIED', ?, ?)
            """,
            (
                fid,
                deal_id,
                version,
                doc_id,
                fname,
                str(meta["value"]),
                str(meta.get("unit", "TEXT")),
                str(pg_int),
                pg_int,
                dtype,
                now_ts,
                str(meta.get("criticality", "NON-CRITICAL")),
            ),
        )
        extracted_count += 1
    conn.commit()
    try:
        infer_lifecycle_stage(deal_id)
    except Exception:
        pass

    return {
        "doc_id": doc_id,
        "file_name": pdf_path.name,
        "detected_type": dtype,
        "filing_date": fdate,
        "sha256": digest,
        "extracted_count": extracted_count,
        "uncertain_crops": uncertain_crops,
        "peers_count": peers_count,
        "anchor_rows_saved": anchor_rows_saved,
        "primary_evidence_allowed": primary_evidence_allowed,
        "license_flag": license_flag,
        "audit_hash": ev_hash,
    }


def run_phase1(
    deal_id: str = "TONBO-2026",
    data_dir: Optional[Path] = None,
    version: str = "v1.0",
    clean_existing: bool = True,
    actor_id: str = "SYSTEM",
    verbose: bool = True,
) -> Dict[str, Any]:
    conn = init_all_tables()
    ensure_deal(conn, deal_id, version=version)

    target_dir = data_dir or DATA_DIR
    pdfs = sorted(target_dir.glob("*.pdf"))
    if clean_existing:
        conn.execute("DELETE FROM extracted_fields WHERE deal_id=? AND version=?", (deal_id, version))
        conn.execute("DELETE FROM anchor_allocations WHERE deal_id=? AND version=?", (deal_id, version))
        conn.execute("DELETE FROM listed_peers WHERE deal_id=? AND version=?", (deal_id, version))
        conn.commit()

    if verbose:
        print(f"=== AU NIRNAY PHASE 1 INGEST & EXTRACTION ({deal_id} | {version} | {len(pdfs)} PDFs) ===\n")

    docs_out = []
    for idx, pdf_path in enumerate(pdfs, start=1):
        fixed_id = f"DOC-{idx:02d}" if deal_id == "TONBO-2026" else f"{deal_id}-DOC-{idx:02d}"
        res = ingest_single_document(
            conn=conn,
            deal_id=deal_id,
            pdf_path=pdf_path,
            version=version,
            doc_id=fixed_id,
            actor_id=actor_id,
            verbose=verbose,
        )
        docs_out.append(res)
        if verbose:
            print()

    total_rows = conn.execute("SELECT COUNT(*) FROM extracted_fields WHERE deal_id=? AND version=?", (deal_id, version)).fetchone()[0]
    total_anc = conn.execute("SELECT COUNT(*) FROM anchor_allocations WHERE deal_id=? AND version=?", (deal_id, version)).fetchone()[0]
    total_peers = conn.execute("SELECT COUNT(*) FROM listed_peers WHERE deal_id=? AND version=?", (deal_id, version)).fetchone()[0]
    conn.close()
    if verbose:
        print(f"Done. SQLite DB saved at: {DB_PATH} ({total_rows} fields | {total_anc} anchor rows | {total_peers} peers).")
    return {
        "deal_id": deal_id,
        "version": version,
        "documents": docs_out,
        "total_fields": total_rows,
        "total_anchor_rows": total_anc,
        "total_peers": total_peers,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="AU Nirnay Phase 1 Ingestion")
    parser.add_argument("--deal-id", default="TONBO-2026")
    parser.add_argument("--version", default="v1.0")
    parser.add_argument("--dir", default=str(DATA_DIR))
    args = parser.parse_args()
    run_phase1(deal_id=args.deal_id, data_dir=Path(args.dir), version=args.version)


if __name__ == "__main__":
    main()

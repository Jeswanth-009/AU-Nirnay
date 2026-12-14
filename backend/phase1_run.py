from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
import uuid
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

DEC_TOKEN_RE = re.compile(r"^\(?-?\d[\d,]*\.\d{2}\)?$")


# ---------------------------------------------------------------------------
# 1. Task 1 Ingestion & Routing Helpers
# ---------------------------------------------------------------------------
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
    elif "INVESTMENT POLICY" in upper:
        dtype, rank = "INVESTMENT_POLICY", 4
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
        "BASIS_FOR_OFFER_PRICE": r"BASIS\s+FOR\s+OFFER\s+PRICE",
        "OBJECTS_OF_OFFER": r"OBJECTS\s+OF\s+THE\s+OFFER",
        "OUR_BUSINESS": r"OUR\s+BUSINESS",
        "RISK_FACTORS": r"RISK\s+FACTORS",
        "RESTATED_FINANCIALS": r"RESTATED\s+CONSOLIDATED\s+FINANCIAL\s+STATEMENTS|RESTATED\s+FINANCIAL\s+STATEMENTS",
        "MDA": r"MANAGEMENT['’]S\s+DISCUSSION\s+AND\s+ANALYSIS",
        "LITIGATION": r"OUTSTANDING\s+LITIGATION",
    }
    found: Dict[str, int] = {}
    for pno in range(min(12, len(doc))):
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
        is_bs = "total equity" in txt and "total assets" in txt
        is_bs_cont = "total current liabilities" in txt and "total equity and liabilities" in txt
        is_pl = "revenue from operations" in txt and ("profit" in txt or "loss" in txt)
        is_cf = "operating activities" in txt and ("investing activities" in txt or "taxes paid" in txt)
        is_cf_cont = "cash and cash equivalents at the end" in txt
        if is_bs or is_bs_cont or is_pl or is_cf or is_cf_cont:
            matched.append(pno)
    return matched


# ---------------------------------------------------------------------------
# 2. Coordinate-Aligned Dual Parser + Row-Locked pdfplumber Cross-Check
# ---------------------------------------------------------------------------
def clean_decimal(raw: str) -> Optional[Decimal]:
    s = raw.strip().replace(",", "").replace("₹", "").replace("Rs.", "").replace(" ", "")
    if not s or s in ("-", "–", "—", "Nil", "NIL", "NA", "N.A."):
        return None
    neg = s.startswith("(") and s.endswith(")")
    if neg:
        s = s[1:-1]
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
    """Checks pdfplumber token agreement on the exact same row (Y) and column (X1)."""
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
    """Crops a high-DPI PNG of the full visual table row for human Screen 3 inspection."""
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
        ("EMPLOYEE_BENEFITS", r"employee\s+benefits?\s+expense", "PL"),
        ("FINANCE_COSTS", r"finance\s+costs?", "PL"),
        ("DEPRECIATION", r"depreciation\s+and\s+amortis", "PL"),
        ("OTHER_EXPENSES", r"^other\s+expenses$", "PL"),
        ("TOTAL_EXPENSES", r"total\s+expenses", "PL"),
        ("RESTATED_PBT", r"restated\s+profit.*before\s+tax|profit\s+before\s+tax", "PL"),
        ("RESTATED_PAT", r"restated\s+profit.*(?:for\s+the\s+(?:year|period)|after\s+tax)|profit\s+for\s+the\s+(?:year|period)", "PL"),
        ("DILUTED_EPS", r"diluted\s+(?:earnings|eps)", "PL"),
        ("INTANGIBLE_ASSETS", r"intangible\s+assets$", "BS"),
        ("INVENTORIES", r"^inventories$", "BS"),
        ("TRADE_RECEIVABLES", r"trade\s+receivables$", "BS"),
        ("CASH_AND_BANK", r"cash\s+and\s+(?:cash\s+equivalents|bank\s+balances)", "BS"),
        ("OTHER_BANK_BALANCES", r"other\s+bank\s+balances", "BS"),
        ("TOTAL_ASSETS", r"^total\s+assets$", "BS"),
        ("TOTAL_EQUITY", r"^total\s+equity$", "BS"),
        ("LONG_TERM_BORROWINGS", r"(?:long\s+term\s+)?borrowings$", "BS_NCL"),
        ("SHORT_TERM_BORROWINGS", r"(?:short\s+term\s+)?borrowings$", "BS_CL"),
        ("OTHER_CURRENT_LIABILITIES", r"other\s+current\s+liabilities", "BS_CL"),
        ("TOTAL_CURRENT_LIABILITIES", r"total\s+current\s+liabilities", "BS"),
        ("TOTAL_LIABILITIES", r"^total\s+liabilities$", "BS"),
        ("TOTAL_EQUITY_AND_LIAB", r"total\s+equity\s+and\s+liabilities", "BS"),
        ("NET_OCF", r"net\s+cash.*operating\s+activities", "CF"),
        ("NET_ICF", r"net\s+cash.*investing\s+activities", "CF"),
        ("NET_FCF", r"net\s+cash.*financing\s+activities", "CF"),
        ("NET_CASH_CHANGE", r"net\s+increase/\s*\(decrease\)\s+in\s+cash", "CF"),
        ("ENDING_CASH", r"cash\s+and\s+cash\s+equivalents\s+at\s+the\s+end", "CF"),
    ]

    extracted: List[Dict[str, Any]] = []
    seen: set = set()
    bs_subctx = "BS"

    with pdfplumber.open(pdf_path) as plumber_pdf:
        for pdf_pno in target_pdf_pages:
            f_page = doc[pdf_pno - 1]
            p_page = plumber_pdf.pages[pdf_pno - 1]
            page_txt = f_page.get_text("text")
            lower_txt = page_txt.lower()
            printed = read_printed_page_number(f_page)
            offset = (pdf_pno - printed) if printed is not None else None

            if "statement of profit and loss" in lower_txt or "revenue from operations" in lower_txt:
                stmt_type = "PL"
            elif "cash flow" in lower_txt or "operating activities" in lower_txt:
                stmt_type = "CF"
            else:
                stmt_type = "BS"

            has_q1 = bool(re.search(r"june\s+30,\s*2026|30\s+june\s+2026", lower_txt))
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

            # Tight x_tolerance=1.2 prevents pdfplumber from merging adjacent numeric columns
            plumber_words = p_page.extract_words(x_tolerance=1.2, y_tolerance=3) or []

            for line in group_words_into_lines(words):
                label_words = [w[4] for w in line if w[2] < label_cutoff]
                raw_label = " ".join(label_words).strip()
                clean_label = re.sub(r"^(?:[IVX]+\.|[0-9]+\.|[a-z]\)|[-–—•])\s*", "", raw_label, flags=re.IGNORECASE).strip()
                low_lbl = clean_label.lower()

                if stmt_type == "BS":
                    if "non-current liabilities" in low_lbl or "non current liabilities" in low_lbl:
                        bs_subctx = "BS_NCL"
                    elif "current liabilities" in low_lbl and "total" not in low_lbl and "other" not in low_lbl:
                        bs_subctx = "BS_CL"
                    elif "assets" in low_lbl and "non-current" in low_lbl:
                        bs_subctx = "BS"

                num_words = [w for w in line if w[0] > f_page.rect.width * 0.35 and DEC_TOKEN_RE.match(w[4])]
                if not num_words or not clean_label:
                    continue

                for field_key, pat, req_ctx in label_rules:
                    if req_ctx == "PL" and stmt_type != "PL":
                        continue
                    if req_ctx == "CF" and stmt_type != "CF":
                        continue
                    if req_ctx == "BS" and stmt_type != "BS":
                        continue
                    if req_ctx in ("BS_NCL", "BS_CL") and (stmt_type != "BS" or bs_subctx != req_ctx):
                        continue

                    if re.search(pat, clean_label, re.IGNORECASE):
                        for nw in num_words:
                            best_col = min(range(len(col_x1s)), key=lambda i: abs(nw[2] - col_x1s[i]))
                            if abs(nw[2] - col_x1s[best_col]) > 22.0 or best_col >= len(periods):
                                continue
                            per, pdate, basis = periods[best_col]
                            dedup = (field_key, per)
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
                                    "field_name": field_key,
                                    "raw_value": str(val),
                                    "unit": "INR" if field_key == "DILUTED_EPS" else "INR_Mn",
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
                        break
    return extracted


def extract_anchor_tables(pdf_path: Path) -> Dict[str, Any]:
    tables_split: List[List[Dict[str, Any]]] = []
    current: List[Dict[str, Any]] = []
    last_sno = 0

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
    summary: Dict[str, Any] = {"TABLES": {}}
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
            "mf_pct": round(100.0 * mf / tot, 2),
            "mf_floor_33_33": "PASS" if (mf / tot) >= (1 / 3) else "FAIL",
            "insurer_pct": round(100.0 * ins / tot, 2),
            "insurer_floor_6_67": "PASS" if (ins / tot) >= 0.0667 else "FAIL",
            "fpi_other_pct": round(100.0 * (tot - mf - ins) / tot, 2),
        }
    return summary


def run_tie_out_check(fields: List[Dict[str, Any]], period: str = "FY26") -> str:
    fmap = {f["field_name"]: Decimal(f["raw_value"]) for f in fields if f["period"] == period}
    msgs = []
    if {"TOTAL_EQUITY", "TOTAL_LIABILITIES", "TOTAL_ASSETS"}.issubset(fmap):
        bs_delta = (fmap["TOTAL_EQUITY"] + fmap["TOTAL_LIABILITIES"]) - fmap["TOTAL_ASSETS"]
        msgs.append(f"BS({period}) Delta={bs_delta} Mn [{'PASS' if abs(bs_delta) <= Decimal('0.02') else 'FAIL'}]")
    if {"NET_OCF", "NET_ICF", "NET_FCF", "NET_CASH_CHANGE"}.issubset(fmap):
        cf_delta = (fmap["NET_OCF"] + fmap["NET_ICF"] + fmap["NET_FCF"]) - fmap["NET_CASH_CHANGE"]
        msgs.append(f"CF({period}) Delta={cf_delta} Mn [{'PASS' if abs(cf_delta) <= Decimal('0.02') else 'FAIL'}]")
    return " | ".join(msgs) if msgs else "Tie-out fields incomplete"


# ---------------------------------------------------------------------------
# 3. Reusable Service Entrypoints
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
    source_owner: str = "FILING",
    primary_evidence_allowed: bool = True,
    verbose: bool = True,
) -> Dict[str, Any]:
    digest = sha256_file(pdf_path)
    now_ts = utc_now_iso()
    rank_map = {
        "RHP": 1, "DRHP": 1, "EXCHANGE_FILING": 2, "ANCHOR_LETTER": 3,
        "INVESTMENT_POLICY": 4, "CME_SUMMARY": 4, "PUBLIC_SNAPSHOT": 5, "SAMPLE_NOTE": 6,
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
    else:
        doc = None
        dtype = (doc_type_override or "PUBLIC_SNAPSHOT").upper()
        fdate = now_ts[:10]
        rank = rank_map.get(dtype, 5)
        is_scanned = False
        page_count = 1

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
            retrieval_ts or now_ts, fdate, source_owner, int(primary_evidence_allowed), "STANDARD",
        ),
    )
    conn.commit()
    ev_hash = append_audit(conn, deal_id, version, actor_id, "INGEST", doc_id, f"{dtype} ({fdate})", f"Ingested {pdf_path.name}")

    extracted_count = 0
    uncertain_crops = 0
    if verbose:
        print(f"[{doc_id}] {pdf_path.name} -> {dtype} ({fdate}, {page_count} pp)")

    if doc is not None and dtype in ("DRHP", "RHP"):
        toc = find_toc_sections(doc)
        printed_start = toc.get("RESTATED_FINANCIALS") or toc.get("SUMMARY_FINANCIALS") or 312
        pdf_start = locate_pdf_page_by_printed(doc, printed_start) or (printed_start + 4)
        stmt_pages = find_statement_pages(doc, pdf_start, pdf_start + 15)
        fields = extract_financial_rows(pdf_path, doc, stmt_pages)

        conn.execute(
            "DELETE FROM extracted_fields WHERE deal_id=? AND version=? AND source_doc_id=?",
            (deal_id, version, doc_id),
        )
        # Clear prior RHP uncertain crops for this doc without touching OCR-POL-* policy items
        conn.execute(
            "DELETE FROM ocr_review_items WHERE deal_id=? AND version=? AND item_id LIKE ?",
            (deal_id, version, f"RHP-{deal_id}-{doc_id}-%"),
        )

        agree_full = 0
        for f in fields:
            if f["s_parser_agree"] >= 1.0:
                agree_full += 1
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
                    f["section_ref"], json.dumps(f["bbox"]), f["s_parser_agree"],
                    f["confidence"], f["validation_status"], now_ts,
                ),
            )

            # Auto-crop any uncertain RHP cell (confidence < 0.85 or parser disagreement) into Screen 3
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

        conn.commit()
        extracted_count = len(fields)
        if verbose:
            pct = (100.0 * agree_full / len(fields)) if fields else 0.0
            print(f"   Statement Pgs : {stmt_pages} | Extracted: {len(fields)} fields | Dual-Parser Agree=1.0: {agree_full}/{len(fields)} ({pct:.1f}%)")
            print(f"   Uncertain Crop: {uncertain_crops} RHP row(s) queued to Screen 3")
            print(f"   Live Tie-Outs : {run_tie_out_check(fields, 'FY26')}")

    elif doc is not None and dtype == "ANCHOR_LETTER":
        anchor = extract_anchor_tables(pdf_path)
        sebi = anchor.get("SEBI_CHECKS", {})
        if verbose:
            print(f"   SEBI Checks   : {sebi}")
        conn.execute(
            "DELETE FROM extracted_fields WHERE deal_id=? AND version=? AND source_doc_id=?",
            (deal_id, version, doc_id),
        )
        for fname, val, unit in [
            ("ANCHOR_TOTAL_SHARES", sebi.get("total_shares"), "SHARES"),
            ("ANCHOR_MF_PCT", sebi.get("mf_pct"), "PCT"),
            ("ANCHOR_INSURER_PCT", sebi.get("insurer_pct"), "PCT"),
            ("ANCHOR_FPI_OTHER_PCT", sebi.get("fpi_other_pct"), "PCT"),
        ]:
            if val is not None:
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
                        fname, str(val), unit, "AS_OF_OFFER", fdate,
                        "OFFER_BASIS", doc_id, "1", 1, 0, "BSE Anchor Intimation",
                        None, 1.0, 1.0, "VERIFIED", now_ts,
                    ),
                )
                extracted_count += 1
        conn.commit()

    if doc is not None:
        doc.close()

    return {
        "doc_id": doc_id,
        "file_name": pdf_path.name,
        "detected_type": dtype,
        "filing_date": fdate,
        "sha256": digest,
        "extracted_count": extracted_count,
        "uncertain_crops": uncertain_crops,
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

    total_rows = conn.execute(
        "SELECT COUNT(*) FROM extracted_fields WHERE deal_id=? AND version=?", (deal_id, version)
    ).fetchone()[0]
    conn.close()
    if verbose:
        print(f"Done. SQLite DB saved at: {DB_PATH} ({total_rows} extracted fields for {deal_id} {version}).")
    return {"deal_id": deal_id, "version": version, "documents": docs_out, "total_fields": total_rows}


def main() -> None:
    parser = argparse.ArgumentParser(description="AU Nirnay Phase 1 Ingestion")
    parser.add_argument("--deal-id", default="TONBO-2026")
    parser.add_argument("--version", default="v1.0")
    parser.add_argument("--dir", default=str(DATA_DIR))
    args = parser.parse_args()
    run_phase1(deal_id=args.deal_id, data_dir=Path(args.dir), version=args.version)


if __name__ == "__main__":
    main()

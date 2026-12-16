from __future__ import annotations

import csv
import re
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import openpyxl
import pymupdf
from rapidocr_onnxruntime import RapidOCR

from backend.db import CROPS_DIR


def _clean_num(raw: Any) -> Optional[Decimal]:
    if raw is None:
        return None
    s = str(raw).strip().replace(",", "").replace("₹", "").replace("Rs.", "").replace("INR", "").replace("/-", "").replace("%", "").replace(" ", "")
    if not s or s in ("-", "–", "—", "NA", "N.A.", "Nil", "NIL"):
        return None
    neg = s.startswith("(") and s.endswith(")")
    if neg:
        s = s[1:-1]
    try:
        v = Decimal(s)
        return -v if neg else v
    except InvalidOperation:
        return None


def _bbox_for_token(page: pymupdf.Page, token: str) -> Optional[Dict[str, float]]:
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


def _ocr_page_text_and_crop(page: pymupdf.Page, deal_id: str, doc_id: str, pno: int) -> Tuple[str, float, str]:
    pix = page.get_pixmap(dpi=200)
    img_name = f"crop_doc_{re.sub(r'[^A-Za-z0-9_-]', '', deal_id)}_{doc_id}_p{pno}.png"
    img_path = CROPS_DIR / img_name
    pix.save(img_path)

    ocr = RapidOCR(det_limit_side_len=1800, det_box_thresh=0.3)
    res, _ = ocr(str(img_path))
    if not res:
        return "", 0.0, img_name
    texts = [r[1] for r in res]
    avg_sc = round(sum(float(r[2]) for r in res) / len(res), 3)
    return " ".join(texts), avg_sc, img_name


# ---------------------------------------------------------------------------
# 1. Price Band Advertisement Parser (Native PDF or Scanned OCR)
# ---------------------------------------------------------------------------
def parse_price_band_ad(
    pdf_path: Path,
    doc: pymupdf.Document,
    deal_id: str,
    doc_id: str,
    filing_iso: str,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    fields: List[Dict[str, Any]] = []
    ocr_items: List[Dict[str, Any]] = []
    found_keys: set = set()

    for pno in range(1, min(3, len(doc)) + 1):
        page = doc[pno - 1]
        raw_txt = page.get_text("text").strip()
        used_ocr = len(raw_txt) < 80
        s_ocr = 1.0
        crop_name = ""

        if used_ocr:
            raw_txt, s_ocr, crop_name = _ocr_page_text_and_crop(page, deal_id, doc_id, pno)

        norm = re.sub(r"\s+", " ", raw_txt)
        conf = round(0.55 * s_ocr + 0.45 * (0.5 if used_ocr else 1.0), 2) if used_ocr else 0.96
        val_status = "NEEDS_REVIEW" if used_ocr else "VERIFIED"

        # Pattern 1: Price Band: ₹665 to ₹700 (or Rs. 665 - Rs. 700)
        if "FLOOR_PRICE" not in found_keys or "CAP_PRICE" not in found_keys:
            m = re.search(
                r"price\s+band[^0-9]{0,45}(?:₹|Rs\.?|INR)?\s*([\d,]+(?:\.\d+)?)\s*(?:to|–|-)\s*(?:₹|Rs\.?|INR)?\s*([\d,]+(?:\.\d+)?)",
                norm, re.IGNORECASE,
            )
            if m:
                fl = _clean_num(m.group(1))
                cp = _clean_num(m.group(2))
                if fl and cp and cp >= fl > 0:
                    for key, raw_tok, val_dec in (
                        ("FLOOR_PRICE", m.group(1), fl),
                        ("CAP_PRICE", m.group(2), cp),
                    ):
                        found_keys.add(key)
                        fields.append(
                            {
                                "field_name": key,
                                "raw_value": str(val_dec),
                                "unit": "INR",
                                "period": "AS_OF_OFFER",
                                "period_date": filing_iso,
                                "basis": "OFFER_BASIS",
                                "printed_page": str(pno),
                                "pdf_page": pno,
                                "page_offset": 0,
                                "section_ref": "Price Band Advertisement",
                                "bbox": None if used_ocr else _bbox_for_token(page, raw_tok),
                                "s_parser_agree": 0.5 if used_ocr else 1.0,
                                "confidence": conf,
                                "validation_status": val_status,
                            }
                        )
                        if used_ocr and crop_name:
                            ocr_items.append(
                                {
                                    "item_id": f"PBA-{deal_id}-{key}",
                                    "source_file": pdf_path.name,
                                    "pdf_page": pno,
                                    "clause_anchor": f"{key} | AS_OF_OFFER | Price Band Ad",
                                    "extracted_text": m.group(0)[:220],
                                    "extracted_value": str(val_dec),
                                    "s_ocr": s_ocr,
                                    "s_agree": 0.5,
                                    "s_tie_out": 1.0,
                                    "confidence": conf,
                                    "crop_png_path": crop_name,
                                    "validation_status": "NEEDS_REVIEW",
                                }
                            )

        # Pattern 2: Individual Floor Price / Cap Price labels
        for key, pat in (
            ("FLOOR_PRICE", r"floor\s+price[^0-9]{0,25}(?:₹|Rs\.?|INR)?\s*([\d,]+(?:\.\d+)?)"),
            ("CAP_PRICE", r"cap\s+price[^0-9]{0,25}(?:₹|Rs\.?|INR)?\s*([\d,]+(?:\.\d+)?)"),
            ("BID_LOT_SIZE", r"(?:bid\s+lot|minimum\s+bid\s+lot)[^0-9]{0,25}([\d,]+)\s+equity\s+shares"),
            ("FACE_VALUE", r"face\s+value[^0-9]{0,25}(?:₹|Rs\.?|INR)?\s*(\d+(?:\.\d+)?)"),
        ):
            if key in found_keys:
                continue
            m = re.search(pat, norm, re.IGNORECASE)
            if m:
                v = _clean_num(m.group(1))
                if v and v > 0:
                    found_keys.add(key)
                    unit = "SHARES" if key == "BID_LOT_SIZE" else "INR"
                    fields.append(
                        {
                            "field_name": key,
                            "raw_value": str(v),
                            "unit": unit,
                            "period": "AS_OF_OFFER",
                            "period_date": filing_iso,
                            "basis": "OFFER_BASIS",
                            "printed_page": str(pno),
                            "pdf_page": pno,
                            "page_offset": 0,
                            "section_ref": "Price Band Advertisement",
                            "bbox": None if used_ocr else _bbox_for_token(page, m.group(1)),
                            "s_parser_agree": 0.5 if used_ocr else 1.0,
                            "confidence": conf,
                            "validation_status": val_status,
                        }
                    )

    return fields, ocr_items


# ---------------------------------------------------------------------------
# 2. CME Summary / Bank Pillar 3 Parser (CSV, XLSX, or PDF)
# ---------------------------------------------------------------------------
CME_KEY_PATTERNS: List[Tuple[str, str, str]] = [
    ("CME_TIER1_CAPITAL_CR", r"tier\s*[- ]?(?:1|i)\s+capital|common\s+equity\s+tier\s*1", "INR_Cr"),
    ("CME_AGGREGATE_EXPOSURE_CR", r"aggregate\s+(?:cme|capital\s+market\s+exposure)|total\s+(?:cme|capital\s+market\s+exposure)", "INR_Cr"),
    ("CME_DIRECT_EXPOSURE_CR", r"direct\s+(?:cme|equity|capital\s+market\s+exposure)", "INR_Cr"),
    ("CME_SECTOR_EXPOSURE_CR", r"sector\s+(?:cme|exposure)|industry\s+(?:cme|exposure)|group\s+exposure", "INR_Cr"),
    ("CME_ISSUER_EXISTING_CR", r"existing\s+(?:issuer\s+)?exposure|single[- ]issuer\s+existing", "INR_Cr"),
    ("CME_YTD_IPO_ALLOTMENT_CR", r"ytd\s+ipo\s+allotment|annual\s+ipo\s+utili", "INR_Cr"),
    ("CME_AS_OF_DATE", r"(?:cme\s+)?as[- ]of[- ]date|reporting\s+date", "DATE"),
]


def parse_cme_summary(file_path: Path, default_date: str) -> List[Dict[str, Any]]:
    ext = file_path.suffix.lower()
    fields: List[Dict[str, Any]] = []
    seen: set = set()

    def _add(key: str, raw_val: str, unit: str, pdf_page: int = 1, bbox: Optional[Dict[str, float]] = None) -> None:
        if key in seen:
            return
        seen.add(key)
        fields.append(
            {
                "field_name": key,
                "raw_value": raw_val,
                "unit": unit,
                "period": "AS_OF_CME",
                "period_date": default_date,
                "basis": "BANK_CME",
                "printed_page": str(pdf_page),
                "pdf_page": pdf_page,
                "page_offset": 0,
                "section_ref": "CME / Pillar 3 Disclosure",
                "bbox": bbox,
                "s_parser_agree": 1.0,
                "confidence": 0.96,
                "validation_status": "VERIFIED",
            }
        )

    rows_kv: List[Tuple[str, str]] = []
    if ext == ".csv":
        with file_path.open("r", encoding="utf-8-sig", newline="") as f:
            for row in csv.reader(f):
                if len(row) >= 2:
                    rows_kv.append((row[0].strip(), row[1].strip()))
    elif ext in (".xlsx", ".xlsm"):
        wb = openpyxl.load_workbook(file_path, data_only=True)
        for ws in wb.worksheets:
            for row in ws.iter_rows(values_only=True):
                vals = [str(v).strip() for v in row if v is not None and str(v).strip()]
                if len(vals) >= 2:
                    rows_kv.append((vals[0], vals[1]))
    elif ext == ".pdf":
        doc = pymupdf.open(file_path)
        for pno in range(1, min(len(doc), 40) + 1):
            page = doc[pno - 1]
            txt = page.get_text("text")
            is_lakh = "in lakh" in txt.lower()
            is_mn = "in million" in txt.lower()
            for line in txt.splitlines():
                low = line.lower()
                for key, pat, unit in CME_KEY_PATTERNS:
                    if key in seen or unit == "DATE":
                        continue
                    if re.search(pat, low):
                        nums = re.findall(r"([\d,]+\.\d{1,2}|\d[\d,]{2,})", line)
                        if nums:
                            dec = _clean_num(nums[-1])
                            if dec is not None and dec >= 0:
                                if is_lakh:
                                    dec = (dec / Decimal("100")).quantize(Decimal("0.01"))
                                elif is_mn:
                                    dec = (dec / Decimal("10")).quantize(Decimal("0.01"))
                                _add(key, str(dec), unit, pno, _bbox_for_token(page, nums[-1]))
        doc.close()
        return fields

    for k_txt, v_txt in rows_kv:
        for key, pat, unit in CME_KEY_PATTERNS:
            if key in seen:
                continue
            if re.search(pat, k_txt, re.IGNORECASE) or k_txt.strip().upper() == key:
                if unit == "DATE":
                    _add(key, v_txt, unit)
                else:
                    dec = _clean_num(v_txt)
                    if dec is not None:
                        _add(key, str(dec), unit)
    return fields


# ---------------------------------------------------------------------------
# 3. Credit Rating Rationale Parser (with RESTRICTED_LICENSE detection)
# ---------------------------------------------------------------------------
def parse_rating_rationale(
    doc: pymupdf.Document, filing_iso: str
) -> Tuple[List[Dict[str, Any]], str]:
    fields: List[Dict[str, Any]] = []
    license_flag = "STANDARD"
    found = False

    for pno in range(1, min(6, len(doc)) + 1):
        page = doc[pno - 1]
        norm = re.sub(r"\s+", " ", page.get_text("text"))
        if re.search(r"\b(CRISIL|ICRA|CARE|India\s+Ratings|Moody|S&P|Fitch)\b", norm, re.IGNORECASE):
            license_flag = "RESTRICTED_LICENSE"
        if not found:
            m = re.search(
                r"\b(CRISIL|ICRA|CARE|IND|India\s+Ratings|Acuit[eé]|Brickwork)\s+([A-D]{1,3}[+-]?(?:\s*/\s*(?:Stable|Positive|Negative|Watch))?)",
                norm,
            )
            if m:
                rating_part = re.sub(r"\s*/\s*", "/", m.group(2))
                rating_str = f"{m.group(1)} {rating_part}"
                fields.append(
                    {
                        "field_name": "CREDIT_RATING",
                        "raw_value": rating_str,
                        "unit": "RATING",
                        "period": "AS_OF_OFFER",
                        "period_date": filing_iso,
                        "basis": "ISSUER_RATING",
                        "printed_page": str(pno),
                        "pdf_page": pno,
                        "page_offset": 0,
                        "section_ref": "Credit Rating Rationale",
                        "bbox": _bbox_for_token(page, m.group(2)),
                        "s_parser_agree": 1.0,
                        "confidence": 0.96,
                        "validation_status": "VERIFIED",
                    }
                )
                found = True
    return fields, license_flag


# ---------------------------------------------------------------------------
# 4. Public Portal / Market Snapshot CSV/XLSX Parser (Rank 5)
# ---------------------------------------------------------------------------
def parse_public_snapshot(file_path: Path, default_date: str) -> List[Dict[str, Any]]:
    """
    Accepts CSV/XLSX with columns: field_name, period, value, unit (optional), period_date (optional), basis (optional).
    Ingested at source_rank=5 so P-09 Arbitrator can auto-detect PORTAL_CONFLICT against Rank-1 RHP.
    """
    ext = file_path.suffix.lower()
    records: List[Dict[str, str]] = []

    if ext == ".csv":
        with file_path.open("r", encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            for row in reader:
                records.append({(k or "").strip().lower(): (v or "").strip() for k, v in row.items()})
    elif ext in (".xlsx", ".xlsm"):
        wb = openpyxl.load_workbook(file_path, data_only=True)
        ws = wb.active
        all_rows = list(ws.iter_rows(values_only=True))
        if len(all_rows) >= 2:
            headers = [str(h or "").strip().lower() for h in all_rows[0]]
            for r in all_rows[1:]:
                records.append({headers[i]: str(r[i] if i < len(r) and r[i] is not None else "").strip() for i in range(len(headers))})

    fields: List[Dict[str, Any]] = []
    for idx, rec in enumerate(records, start=2):
        fname = (rec.get("field_name") or rec.get("metric") or rec.get("key") or "").upper()
        val_raw = rec.get("value") or rec.get("raw_value") or ""
        if not fname or not val_raw:
            continue
        dec = _clean_num(val_raw)
        val_clean = str(dec) if dec is not None else val_raw
        fields.append(
            {
                "field_name": fname,
                "raw_value": val_clean,
                "unit": rec.get("unit") or "INR_Cr",
                "period": (rec.get("period") or "FY26").upper(),
                "period_date": rec.get("period_date") or default_date,
                "basis": (rec.get("basis") or "CONSOLIDATED").upper(),
                "printed_page": f"Row {idx}",
                "pdf_page": 1,
                "page_offset": 0,
                "section_ref": "Public Portal Snapshot",
                "bbox": None,
                "s_parser_agree": 1.0,
                "confidence": 0.90,
                "validation_status": "VERIFIED",
            }
        )
    return fields

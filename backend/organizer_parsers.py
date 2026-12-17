from __future__ import annotations

import re
import xml.etree.ElementTree as ET
import zipfile
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, List, Optional

import pymupdf


def _clean_num(raw: str) -> str:
    return re.sub(r"[^0-9.\-]", "", str(raw or ""))


def _to_dec(raw: Any) -> Optional[Decimal]:
    s = _clean_num(str(raw or ""))
    if not s or s in ("-", "."):
        return None
    try:
        return Decimal(s)
    except Exception:
        return None


def _full_pdf_text(pdf_path: Path) -> List[str]:
    doc = pymupdf.open(pdf_path)
    pages = [page.get_text("text") or "" for page in doc]
    doc.close()
    return pages


def parse_nse_issue_info(pdf_path: Path) -> Dict[str, Any]:
    """Parses 'Issue Information - NSE India.pdf' including retrieval timestamp & QIB/NIB ceilings."""
    pages = _full_pdf_text(pdf_path)
    full = "\n".join(pages)
    out: Dict[str, Any] = {
        "doc_type": "NSE_ISSUE_INFO",
        "source_owner": "NSE / BSE Exchange",
        "source_file": pdf_path.name,
        "fields": {},
    }

    if m := re.search(r"Symbol\s*\n?\s*([A-Z0-9]{2,15})", full):
        out["fields"]["EXCHANGE_SYMBOL"] = {"value": m.group(1), "unit": "TEXT", "page": 1}

    if m := re.search(r"(\d{1,2}-[A-Za-z]{3}-\d{4})\s+to\s+(\d{1,2}-[A-Za-z]{3}-\d{4})", full):
        out["fields"]["ISSUE_OPEN_DATE"] = {"value": m.group(1), "unit": "DATE", "page": 1}
        out["fields"]["ISSUE_CLOSE_DATE"] = {"value": m.group(2), "unit": "DATE", "page": 1}

    if m := re.search(r"Bid Lot\s*\n?\s*(\d+)\s+Equity Shares", full, re.I):
        out["fields"]["LOT_SIZE"] = {"value": m.group(1), "unit": "SHARES", "page": 2}

    if m := re.search(r"Maximum Bid.*?QIB.*?([0-9,]+)\s+Equity Shares", full, re.I | re.S):
        out["fields"]["MAX_QIB_BID_SHARES"] = {"value": _clean_num(m.group(1)), "unit": "SHARES", "page": 2}

    if m := re.search(r"Maximum Bid.*?NIB.*?([0-9,]+)\s+Equity Shares", full, re.I | re.S):
        out["fields"]["MAX_NIB_BID_SHARES"] = {"value": _clean_num(m.group(1)), "unit": "SHARES", "page": 2}

    if m := re.search(r"Book Running Lead\s+Managers\s*\n?\s*([^\n]+)", full, re.I):
        out["fields"]["BRLMS"] = {"value": m.group(1).strip(), "unit": "TEXT", "page": 2}

    if m := re.search(r"Sponsor Bank\s*\n?\s*([^\n]+)", full, re.I):
        out["fields"]["SPONSOR_BANKS"] = {"value": m.group(1).strip(), "unit": "TEXT", "page": 2}

    if m := re.search(r"(\d{1,2}\s+[A-Za-z]{3}\s+\d{4}\s*\|\s*\d{1,2}:\d{2}\s*\(IST\))", full):
        out["retrieval_timestamp"] = m.group(1).strip()
        out["fields"]["MARKET_RETRIEVAL_TS"] = {"value": m.group(1).strip(), "unit": "TIMESTAMP", "page": len(pages)}

    return out


def parse_postanchor_parameters(pdf_path: Path) -> Dict[str, Any]:
    """Parses 'POSTANCHOR_PARAMETERS_TONBO.pdf' for post-anchor category shares, employee discount & max QIB bid."""
    pages = _full_pdf_text(pdf_path)
    full = "\n".join(pages)
    out: Dict[str, Any] = {
        "doc_type": "NSE_POSTANCHOR_PARAMS",
        "source_owner": "NSE / BSE Exchange",
        "source_file": pdf_path.name,
        "fields": {},
    }

    if m := re.search(r"Price Range\s*\n?\s*Rs\.?\s*([0-9,]+)\s*to\s*Rs\.?\s*([0-9,]+)", full, re.I):
        out["fields"]["FLOOR_PRICE"] = {"value": _clean_num(m.group(1)), "unit": "INR", "page": 1}
        out["fields"]["CAP_PRICE"] = {"value": _clean_num(m.group(2)), "unit": "INR", "page": 1}

    if m := re.search(r"Discount\s*\n?\s*Rs\.?\s*([0-9,]+)\s*per Equity Share", full, re.I):
        out["fields"]["EMPLOYEE_DISCOUNT"] = {"value": _clean_num(m.group(1)), "unit": "INR", "page": 1}

    if m := re.search(r"Employee Reservation Portion of up to\s*([0-9,]+)\s*Equity Shares", full, re.I):
        out["fields"]["EMPLOYEE_SHARES"] = {"value": _clean_num(m.group(1)), "unit": "SHARES", "page": 1}

    if m := re.search(r"Lot size\s*\n?\s*(\d+)\s*Equity shares", full, re.I):
        out["fields"]["LOT_SIZE"] = {"value": m.group(1), "unit": "SHARES", "page": 1}

    if m := re.search(r"Registrar to Issue\s*\n?\s*([^\n]+)", full, re.I):
        out["fields"]["REGISTRAR"] = {"value": m.group(1).strip(), "unit": "TEXT", "page": 1}

    if m := re.search(r"Not more than\s*([0-9,]+)\s*Equity Shares\s*\(Excluding\s*Anchor", full, re.I | re.S):
        out["fields"]["NET_QIB_SHARES"] = {"value": _clean_num(m.group(1)), "unit": "SHARES", "page": 2}

    if m := re.search(r"Total Issue Size.*?([0-9,]+)\s*Equity Shares", full, re.I | re.S):
        out["fields"]["POST_ANCHOR_NET_OFFER_SHARES"] = {"value": _clean_num(m.group(1)), "unit": "SHARES", "page": 2}

    if m := re.search(r"QIB\s+([0-9,]+)\s*Equity shares\s+Rs\.?\s*([0-9,]+)", full, re.I):
        out["fields"]["MAX_QIB_BID_SHARES"] = {"value": _clean_num(m.group(1)), "unit": "SHARES", "page": 2}
        max_val_cr = (Decimal(_clean_num(m.group(2))) / Decimal("1e7")).quantize(Decimal("0.01"))
        out["fields"]["MAX_QIB_BID_CR"] = {"value": str(max_val_cr), "unit": "INR_CR", "page": 2}

    return out


def parse_rating_rationale(pdf_path: Path) -> Dict[str, Any]:
    """
    Parses CRISIL 'Rating Rationale.pdf' (local/authorized use only per CRISIL license).
    Extracts Long/Short-Term ratings, rated quantum, liquidity ratios, and CRISIL FY26/FY25
    Key Financial Indicators for Rank-1 (RHP) vs. Rating Rationale conflict detection.
    """
    pages = _full_pdf_text(pdf_path)
    full = "\n".join(pages)
    out: Dict[str, Any] = {
        "doc_type": "RATING_RATIONALE",
        "source_owner": "Credit Rating Agency (CRISIL)",
        "source_file": pdf_path.name,
        "licensing_note": "Subject to CRISIL licensing; restricted to local/authorized evaluation only.",
        "fields": {},
    }

    if m := re.search(r"Long Term Rating\s*\n?\s*(Crisil\s+[A-Z+\-0-9]+/[A-Za-z]+)", full, re.I):
        out["fields"]["CREDIT_RATING_LT"] = {"value": m.group(1).strip(), "unit": "RATING", "page": 1}

    if m := re.search(r"Short Term Rating\s*\n?\s*(Crisil\s+[A-Z0-9+]+)", full, re.I):
        out["fields"]["CREDIT_RATING_ST"] = {"value": m.group(1).strip(), "unit": "RATING", "page": 1}

    if m := re.search(r"Total Bank Loan Facilities Rated\s*\n?\s*Rs\.?\s*([0-9,.]+)\s*Crore", full, re.I):
        out["fields"]["RATED_FACILITIES_CR"] = {"value": _clean_num(m.group(1)), "unit": "INR_CR", "page": 1}

    if m := re.search(r"gross current assets\s*\(GCA\)\s*of\s*(\d+)\s*days", full, re.I):
        out["fields"]["CRISIL_GCA_DAYS_FY26"] = {"value": m.group(1), "unit": "DAYS", "page": 1}

    if m := re.search(r"gearing of\s*([0-9.]+)", full, re.I):
        out["fields"]["CRISIL_GEARING_FY26"] = {"value": m.group(1), "unit": "RATIO", "page": 1}

    if m := re.search(r"Operating income\s+Rs crore\s+([0-9,.]+)\s+([0-9,.]+)", full, re.I):
        out["fields"]["CRISIL_REV_FY26_CR"] = {"value": _clean_num(m.group(1)), "unit": "INR_CR", "page": 2}
        out["fields"]["CRISIL_REV_FY25_CR"] = {"value": _clean_num(m.group(2)), "unit": "INR_CR", "page": 2}

    if m := re.search(r"Reported profit after tax\s+Rs crore\s+([0-9,.]+)\s+([0-9,.]+)", full, re.I):
        out["fields"]["CRISIL_PAT_FY26_CR"] = {"value": _clean_num(m.group(1)), "unit": "INR_CR", "page": 2}
        out["fields"]["CRISIL_PAT_FY25_CR"] = {"value": _clean_num(m.group(2)), "unit": "INR_CR", "page": 2}

    if m := re.search(r"(\d{1,2}/\d{1,2}/\d{2},\s*\d{1,2}:\d{2}\s*[AP]M)", full):
        out["retrieval_timestamp"] = m.group(1).strip()

    return out


def parse_price_band_ad(pdf_path: Path, crops_dir: Optional[Path] = None) -> Dict[str, Any]:
    """
    Parses Financial Express / Jansatta Price Band Advertisement PDF.
    Captures official Cap/Floor prices, employee-discount-adjusted OFS size, auditor-certified
    P/E multiples, peer average P/E, secondary WACA, and optionally renders a 200-DPI PNG crop
    of the Price Band statutory box for Screen 3 (OCR Studio) human verification.
    """
    pages = _full_pdf_text(pdf_path)
    full = "\n".join(pages)
    out: Dict[str, Any] = {
        "doc_type": "PRICE_BAND_AD",
        "source_owner": "Issuer / BRLM (Statutory Ad)",
        "source_file": pdf_path.name,
        "fields": {},
        "crop_png": None,
    }

    if m := re.search(r"PRICE BAND[:\s]+.*?([0-9]{2,5}(?:\.\d+)?)\s*TO\s*.*?([0-9]{2,5}(?:\.\d+)?)\s*PER EQUITY SHARE", full, re.I):
        out["fields"]["FLOOR_PRICE"] = {"value": m.group(1), "unit": "INR", "page": 1}
        out["fields"]["CAP_PRICE"] = {"value": m.group(2), "unit": "INR", "page": 1}

    if m := re.search(r"MINIMUM OF\s*(\d+)\s*EQUITY SHARES", full, re.I):
        out["fields"]["LOT_SIZE"] = {"value": m.group(1), "unit": "SHARES", "page": 1}

    if m := re.search(r"UPPER END OF THE PRICE BAND IS\s*([0-9.]+)\s*TIMES.*?LOWER END.*?IS\s*([0-9.]+)\s*TIMES", full, re.I | re.S):
        out["fields"]["OFFICIAL_PE_CAP"] = {"value": m.group(1), "unit": "X", "page": 1}
        out["fields"]["OFFICIAL_PE_FLOOR"] = {"value": m.group(2), "unit": "X", "page": 1}

    if m := re.search(r"AVERAGE INDUSTRY PEER GROUP P/E RATIO OF\s*([0-9.]+)\s*TIMES", full, re.I):
        out["fields"]["PEER_AVG_PE"] = {"value": m.group(1), "unit": "X", "page": 1}

    if m := re.search(r"Offer for Sale\s+12[,.]?174[,.]?046\s+([0-9,.]+).*?12[,.]?174[,.]?046\s+([0-9,.]+)", full, re.I | re.S):
        out["fields"]["OFS_FLOOR_NET_MN"] = {"value": _clean_num(m.group(1)), "unit": "INR_MN", "page": 1}
        out["fields"]["OFS_CAP_NET_MN"] = {"value": _clean_num(m.group(2)), "unit": "INR_MN", "page": 1}

    if m := re.search(r"employee discount of\s*[^0-9]*(\d+)\s*per Equity Share", full, re.I):
        out["fields"]["EMPLOYEE_DISCOUNT"] = {"value": m.group(1), "unit": "INR", "page": 1}

    if m := re.search(r"Cap Price is\s*([0-9.]+)\s*times the weighted average cost of acquisition based on Secondary", full, re.I):
        out["fields"]["CAP_TO_SECONDARY_WACA_X"] = {"value": m.group(1), "unit": "X", "page": 6}

    if crops_dir is not None:
        crops_dir.mkdir(parents=True, exist_ok=True)
        doc = pymupdf.open(pdf_path)
        p0 = doc[0]
        r = p0.rect
        # Crop middle price-band statutory banner on page 1 at 200 DPI
        clip = pymupdf.Rect(0, r.height * 0.34, r.width, r.height * 0.62)
        pix = p0.get_pixmap(dpi=200, clip=clip)
        crop_name = f"price_band_{pdf_path.stem[:24].replace(' ', '_')}_p1.png"
        pix.save(crops_dir / crop_name)
        doc.close()
        out["crop_png"] = crop_name

    return out


def parse_cme_pptx(pptx_path: Path) -> Dict[str, Any]:
    """
    Parses 'Capital Market Exposure as on Sep 2026.pptx' using Python stdlib zipfile + ElementTree
    (zero extra python-pptx dependency required).
    """
    texts: List[str] = []
    with zipfile.ZipFile(pptx_path, "r") as zf:
        slide_names = sorted(
            n for n in zf.namelist() if n.startswith("ppt/slides/slide") and n.endswith(".xml")
        )
        for sname in slide_names:
            root = ET.fromstring(zf.read(sname))
            for elem in root.iter():
                if elem.tag.endswith("}t") and elem.text:
                    texts.append(elem.text.strip())

    joined = " ".join(t for t in texts if t)
    out: Dict[str, Any] = {
        "doc_type": "CME_SUMMARY",
        "source_owner": "AU DCM Policy / Risk",
        "source_file": pptx_path.name,
        "raw_text": joined,
        "fields": {},
    }

    if m := re.search(r"(\d+(?:\.\d+)?)%\s*of\s*net\s*worth.*?(\d+(?:\.\d+)?)%\s*of\s*net\s*worth.*?(\d+(?:\.\d+)?)%\s*of\s*net\s*worth", joined, re.I):
        out["fields"]["CME_REG_LIMIT_PCT"] = {"value": m.group(1), "unit": "PCT_NW", "page": 1}
        out["fields"]["CME_INT_LIMIT_PCT"] = {"value": m.group(2), "unit": "PCT_NW", "page": 1}
        out["fields"]["CME_UTILIZED_PCT"] = {"value": m.group(3), "unit": "PCT_NW", "page": 1}

    if m := re.search(r"([0-9,]+\.\d+)\s*Crore", joined, re.I):
        out["fields"]["CME_EXISTING_EXPOSURE_CR"] = {"value": _clean_num(m.group(1)), "unit": "INR_CR", "page": 1}

    if m := re.search(r"as on\s+([A-Za-z]+\s+\d{1,2},\s*\d{4})", joined, re.I):
        out["fields"]["CME_AS_OF_DATE"] = {"value": m.group(1), "unit": "DATE", "page": 1}

    return out


def compute_anchor_metrics_strict(
    all_rows: List[Dict[str, Any]],
    mf_section_shares: Optional[int] = None,
    mf_house_count: Optional[int] = None,
    mf_scheme_count: Optional[int] = None,
    insurer_section_shares: Optional[int] = None,
    insurer_company_count: Optional[int] = None,
    insurer_scheme_count: Optional[int] = None,
) -> Dict[str, Any]:
    """
    Computes exact SEBI Nov 2025 Anchor metrics, strictly excluding foreign insurers
    (e.g., Prudential Assurance) from the domestic Life Insurer & Pension Fund bucket
    so Tonbo aligns 100% with the official Anchor Intimation Letter (7.83%, not 9.40%).
    Also computes Top-5 and Top-10 concentration required by UC2 Data Document Sec 4.4.
    """
    foreign_insurer_tokens = ("prudential assurance", "allianz", "blackrock", "goldman sachs", "nomura")
    domestic_ins_tokens = (
        "hdfc life", "axis max life", "max life", "kotak mahindra life", "tata aia",
        "sbi life", "icici prudential life", "lic ", "life insurance corporation",
        "bajaj allianz life", "birla sun life insurance", "pnb metlife", "canara hsbc",
    )

    total_shares = sum(int(r.get("shares", 0)) for r in all_rows)
    if total_shares <= 0:
        return {"available": False}

    sorted_shares = sorted((int(r.get("shares", 0)) for r in all_rows), reverse=True)
    top5_pct = round(sum(sorted_shares[:5]) / total_shares * 100.0, 2)
    top10_pct = round(sum(sorted_shares[:10]) / total_shares * 100.0, 2)

    if insurer_section_shares is None:
        insurer_section_shares = sum(
            int(r.get("shares", 0))
            for r in all_rows
            if any(tok in str(r.get("name", "")).lower() for tok in domestic_ins_tokens)
            and not any(ft in str(r.get("name", "")).lower() for ft in foreign_insurer_tokens)
        )

    insurer_pct = round(insurer_section_shares / total_shares * 100.0, 2)
    mf_pct = round((mf_section_shares or 0) / total_shares * 100.0, 2) if mf_section_shares else None

    return {
        "available": True,
        "total_shares": total_shares,
        "row_count": len(all_rows),
        "mf_shares": mf_section_shares,
        "mf_pct": mf_pct,
        "mf_house_count": mf_house_count,
        "mf_scheme_count": mf_scheme_count,
        "domestic_insurer_shares": insurer_section_shares,
        "domestic_insurer_pct": insurer_pct,
        "insurer_company_count": insurer_company_count,
        "insurer_scheme_count": insurer_scheme_count,
        "top5_concentration_pct": top5_pct,
        "top10_concentration_pct": top10_pct,
    }


def detect_rhp_vs_crisil_conflicts(
    rhp_rev_fy26_cr: Decimal,
    rhp_pat_fy26_cr: Decimal,
    crisil_parsed: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """
    Enforces UC2 Source Hierarchy (Rank 1 RHP > Rank 5 Rating Rationale) and emits explicit
    exception records whenever CRISIL's Key Financial Indicators diverge from Restated RHP figures.
    """
    conflicts: List[Dict[str, Any]] = []
    cfields = crisil_parsed.get("fields", {})

    c_rev = _to_dec((cfields.get("CRISIL_REV_FY26_CR") or {}).get("value"))
    if c_rev is not None and abs(c_rev - rhp_rev_fy26_cr) >= Decimal("0.05"):
        conflicts.append({
            "category": "SOURCE_CONFLICT",
            "severity": "MEDIUM",
            "field_name": "REVENUE_FROM_OPERATIONS",
            "period": "FY26",
            "detected_condition": (
                f"FY26 Revenue differs between RHP Restated Financials (Rs {rhp_rev_fy26_cr:.2f} Cr) "
                f"and CRISIL Rating Rationale p.2 (Rs {c_rev:.2f} Cr; delta Rs {abs(c_rev - rhp_rev_fy26_cr):.2f} Cr)."
            ),
            "competing_values": [
                {"rank": 1, "source": "RHP Restated Financials (Rank 1)", "value": f"{rhp_rev_fy26_cr:.2f} Cr"},
                {"rank": 5, "source": "CRISIL Rating Rationale p.2 (Rank 5)", "value": f"{c_rev:.2f} Cr"},
            ],
        })

    c_pat = _to_dec((cfields.get("CRISIL_PAT_FY26_CR") or {}).get("value"))
    if c_pat is not None and abs(c_pat - rhp_pat_fy26_cr) >= Decimal("0.10"):
        conflicts.append({
            "category": "SOURCE_CONFLICT",
            "severity": "HIGH",
            "field_name": "RESTATED_PAT",
            "period": "FY26",
            "detected_condition": (
                f"FY26 PAT differs materially between RHP Restated Financials (Rs {rhp_pat_fy26_cr:.2f} Cr) "
                f"and CRISIL Rating Rationale p.2 (Rs {c_pat:.2f} Cr; delta Rs {abs(c_pat - rhp_pat_fy26_cr):.2f} Cr)."
            ),
            "competing_values": [
                {"rank": 1, "source": "RHP Restated Financials (Rank 1)", "value": f"{rhp_pat_fy26_cr:.2f} Cr"},
                {"rank": 5, "source": "CRISIL Rating Rationale p.2 (Rank 5)", "value": f"{c_pat:.2f} Cr"},
            ],
        })

    return conflicts

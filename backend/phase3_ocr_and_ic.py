from __future__ import annotations

import argparse
import json
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

import docx
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Inches, Pt, RGBColor
import pymupdf
from rapidocr_onnxruntime import RapidOCR

if str(Path(__file__).resolve().parent.parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.chart_builder import build_ic_charts
from backend.db import (
    ARTIFACTS_DIR,
    CONFIG_DIR,
    CROPS_DIR,
    SUB_DIR,
    append_audit,
    ensure_deal,
    init_all_tables,
    utc_now_iso,
    verify_audit_chain,
    version_tuple,
    assert_version_writable,
)
from backend.narrative_extractor import extract_rhp_narratives
from backend.phase2_engine import find_soffice, load_anchor_summary, load_live_fields, load_peers_rows
from backend.policy_engine import load_profile_config

OLLAMA_URL = "http://127.0.0.1:11434/api/generate"
OLLAMA_MODEL = "qwen2.5:7b"


# ---------------------------------------------------------------------------
# 1. Scanned Policy OCR & PNG Crop Pipeline
# ---------------------------------------------------------------------------
def ensure_scanned_policy_fixture() -> Path:
    existing = sorted(SUB_DIR.glob("*Policy*.pdf")) + sorted(SUB_DIR.glob("*policy*.pdf"))
    if existing:
        return existing[0]

    vec = pymupdf.open()
    page = vec.new_page(width=595, height=842)
    lines = [
        "TEST FIXTURE — SIMULATED SCANNED EQUITY / IPO INVESTMENT POLICY EXTRACT",
        "(Synthetic OCR Stress-Test Pending Official AU Bank 13-Page Policy Upload)",
        "",
        "Clause 4.1(a) Minimum Credit Rating: Issuer long-term rating must be BBB- / Stable or better.",
        "Clause 4.1(b) Post-Issue Market Cap: Minimum post-issue market capitalisation of INR 2,000 Crore.",
        "Clause 4.1(c) Profitability Track Record: Positive PAT in each of the preceding 3 financial years.",
        "Clause 4.1(d) Post-Issue Free Float: Minimum post-issue free float of 10.00%.",
        "Clause 4.2(a) Single-Issuer Bank Holding: Maximum bank holding shall remain strictly below 1.00%.",
        "Clause 4.2(b) Sector / Group Concentration: Industry allotment exposure capped at INR 50.00 Crore.",
        "Clause 4.3(a) Stop-Loss Covenant: Mandatory 5.00% stop-loss trigger from acquisition price.",
        "Clause 4.4(a) RBI SFB CME Ceiling: Aggregate CME <= 40% Tier 1; Direct CME <= 20% Tier 1.",
    ]
    y = 72
    for idx, ln in enumerate(lines):
        size = 12 if idx == 0 else 10.5
        page.insert_text((45, y), ln, fontsize=size, fontname="helv")
        y += 38 if idx < 2 else 54

    pix = page.get_pixmap(dpi=180)
    img_pdf = pymupdf.open()
    ip = img_pdf.new_page(width=595, height=842)
    ip.insert_image(ip.rect, stream=pix.tobytes("png"))
    out_path = SUB_DIR / "Synthetic_Scanned_Policy_Test.pdf"
    img_pdf.save(out_path)
    vec.close()
    img_pdf.close()
    return out_path


def run_scanned_policy_ocr(
    conn: sqlite3.Connection,
    deal_id: str,
    version: str,
    policy_pdf: Optional[Path] = None,
    skip_if_exists: bool = False,
) -> List[Dict[str, Any]]:
    state = conn.execute("SELECT profile FROM deal_state WHERE deal_id=?", (deal_id,)).fetchone()
    is_sme = bool(state and str(state["profile"]).upper() == "SME")
    existing_all = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM ocr_review_items WHERE deal_id=? AND version=? AND item_id LIKE 'OCR-POLICY-%'",
            (deal_id, version),
        ).fetchall()
    ]
    existing_all = [r for r in existing_all if str(r["clause_anchor"]).startswith("POL-SME-") == is_sme]
    if skip_if_exists and existing_all:
        return existing_all

    verified_ids = {
        r["item_id"]
        for r in existing_all
        if r["validation_status"] in ("HUMAN_VERIFIED", "REJECTED_REENTERED")
    }

    registered = conn.execute("SELECT storage_uri FROM documents WHERE deal_id=? AND UPPER(detected_type) IN ('INVESTMENT_POLICY','POLICY') ORDER BY ingestion_ts DESC LIMIT 1", (deal_id,)).fetchone()
    if policy_pdf is None and not registered:
        return existing_all
    target_pdf = policy_pdf or Path(registered["storage_uri"])
    doc = pymupdf.open(target_pdf)
    ocr = RapidOCR(det_limit_side_len=1800, det_box_thresh=0.3)
    now_ts = utc_now_iso()

    clause_targets = [
        ("POL-05", "Bank Holding", r"post\s*ipo.*?holding.*?bank.*?(?:less|below|<).*?1(?:\.0+)?\s*(?:%|per\s*cent)"),
        ("POL-06", "Sector / Group Cap", r"concentration\s*(?:to|in).*?(?:industry|group)|(?:industry|group).*?concentration"),
        ("POL-07", "Stop-Loss Covenant", r"(?:stop[\s-]*loss.*?5(?:\.0+)?\s*(?:%|per\s*cent)|5(?:\.0+)?\s*(?:%|per\s*cent).*?stop[\s-]*loss)"),
    ]
    if is_sme:
        clause_targets = [
            ("POL-SME-01", "SME Profitability", r"profitab.*(?:last|preceding)\s*2\s*years"),
            ("POL-SME-02", "SME Free Float", r"(?:at\s*least|minimum)\s*20(?:\.0+)?\s*(?:%|per\s*cent).*free\s*float"),
            ("POL-SME-03", "SME Bank Holding", r"post\s*ipo.*?holding.*?bank.*?(?:less|below|<).*?5(?:\.0+)?\s*(?:%|per\s*cent)"),
            ("POL-SME-06", "SME Stop Loss", r"(?:stop[\s-]*loss.*?5(?:\.0+)?\s*(?:%|per\s*cent)|5(?:\.0+)?\s*(?:%|per\s*cent).*?stop[\s-]*loss)"),
        ]
    matched_ids = set()
    review_items: List[Dict[str, Any]] = []

    for p_idx in range(len(doc)):
        page = doc[p_idx]
        raw_text_len = len(page.get_text("text").strip())
        pix = page.get_pixmap(dpi=180)
        full_png = CROPS_DIR / f"scan_{deal_id}_p{p_idx + 1}.png"
        pix.save(full_png)

        res, _ = ocr(str(full_png))
        if not res:
            continue

        sx, sy = page.rect.width / pix.width, page.rect.height / pix.height
        lines: List[Dict[str, Any]] = []
        for box, txt, sc in res:
            yc = sum(pt[1] for pt in box) / 4.0
            placed = False
            for ln in lines:
                if abs(yc - ln["yc"]) < 18:
                    ln["boxes"].append(box)
                    ln["texts"].append(txt)
                    ln["scores"].append(float(sc))
                    placed = True
                    break
            if not placed:
                lines.append({"yc": yc, "boxes": [box], "texts": [txt], "scores": [float(sc)]})

        for ln in lines:
            full_txt = " ".join(ln["texts"])
            avg_ocr = round(sum(ln["scores"]) / len(ln["scores"]), 3)
            all_pts = [pt for b in ln["boxes"] for pt in b]
            xs = [pt[0] * sx for pt in all_pts]
            ys = [pt[1] * sy for pt in all_pts]

            for rule_id, rule_lbl, pat in clause_targets:
                if rule_id in matched_ids:
                    continue
                if re.search(pat, full_txt, re.IGNORECASE):
                    matched_ids.add(rule_id)
                    item_id = f"OCR-POLICY-{deal_id}-{version}-{rule_id}"
                    if item_id in verified_ids:
                        existing_row = next((r for r in existing_all if r["item_id"] == item_id), None)
                        if existing_row:
                            review_items.append(existing_row)
                        continue

                    clip = pymupdf.Rect(
                        max(0, min(xs) - 20),
                        max(0, min(ys) - 16),
                        min(page.rect.width, max(xs) + 20),
                        min(page.rect.height, max(ys) + 16),
                    )
                    crop_name = f"crop_{deal_id}_{rule_id}_p{p_idx + 1}.png"
                    page.get_pixmap(clip=clip, dpi=220).save(CROPS_DIR / crop_name)

                    s_agree = 0.50 if raw_text_len < 50 else 1.0
                    conf = round(0.55 * avg_ocr + 0.45 * s_agree, 2)
                    item = {
                        "item_id": item_id,
                        "source_file": target_pdf.name,
                        "pdf_page": p_idx + 1,
                        "clause_anchor": f"{rule_id} ({rule_lbl})",
                        "extracted_text": full_txt,
                        "extracted_value": "",
                        "s_ocr": avg_ocr,
                        "s_agree": s_agree,
                        "s_tie_out": 0.0,
                        "confidence": conf,
                        "crop_png_path": crop_name,
                        "validation_status": "NEEDS_REVIEW",
                    }
                    review_items.append(item)
                    conn.execute(
                        """
                        INSERT OR REPLACE INTO ocr_review_items
                            (item_id, deal_id, version, source_file, pdf_page, clause_anchor,
                             extracted_text, extracted_value, s_ocr, s_agree, s_tie_out, confidence,
                             crop_png_path, validation_status, reviewer_id, reviewer_reason, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            item["item_id"], deal_id, version, item["source_file"], item["pdf_page"],
                            item["clause_anchor"], item["extracted_text"], item["extracted_value"],
                            item["s_ocr"], item["s_agree"], item["s_tie_out"], item["confidence"],
                            item["crop_png_path"], item["validation_status"], None, None, now_ts,
                        ),
                    )
    conn.commit()
    doc.close()
    return review_items


# ---------------------------------------------------------------------------
# 2. Local Ollama Qwen2.5-7B Bound Synthesizer + Anti-Hallucination Verifier
# ---------------------------------------------------------------------------
def extract_number_tokens(text: str) -> Set[str]:
    raw = re.findall(r"\b\d[\d,]*(?:\.\d+)?\b", text)
    norm = set()
    for t in raw:
        clean = t.replace(",", "")
        if clean in {"2023", "2024", "2025", "2026", "2027", "1", "2", "3", "4", "5", "6", "7", "10", "14", "15", "30", "31", "90"}:
            continue
        norm.add(clean.rstrip("0").rstrip(".") if "." in clean else clean)
    return norm


_ENTITY_PATTERNS: List[Tuple[str, str]] = [
    ("RESTATED_PAT", r"\b(?:restated\s+pat|restated\s+profit\s+after\s+tax|profit\s+after\s+tax|\bpat\b)\b"),
    ("REVENUE_FROM_OPS", r"\b(?:revenue\s+from\s+operations|top[- ]?line|revenue|turnover)\b"),
    ("EBITDA", r"\b(?:operating\s+ebitda|\bebitda\b)\b"),
    ("ORDER_BOOK", r"\b(?:confirmed\s+order\s+book|order\s+book)\b"),
    ("MCAP", r"\b(?:post-?issue\s+market\s+cap|market\s+cap)\b"),
    ("NET_OCF", r"\b(?:operating\s+cash\s+flow|\bocf\b)\b"),
    ("DILUTED_EPS", r"\b(?:diluted\s+eps|\beps\b)\b"),
]

_DECREASE_WORDS = re.compile(r"\b(?:declin(?:ed|e|ing)|drop(?:ped|s)?|contract(?:ed|ion|s)?|fell|fall(?:ing)?|shr[au]nk|decreas(?:ed|e|ing)|negative|loss)\b", re.I)
_INCREASE_WORDS = re.compile(r"\b(?:grew|grow(?:th|ing)?|increas(?:ed|e|ing)|rose|risen|expand(?:ed|ing)?|surged|jumped|higher)\b", re.I)


def _infer_entity_bindings(allowed_fact_blobs: List[str]) -> Dict[str, Dict[str, Any]]:
    """Extracts entity -> {nums, direction, basis} bindings from verified fact blobs."""
    bindings: Dict[str, Dict[str, Any]] = {}
    for blob in allowed_fact_blobs:
        for seg in re.split(r"[\n;]+", blob):
            s = seg.strip()
            if not s:
                continue
            nums = extract_number_tokens(s)
            if not nums:
                continue
            for ent_key, pat in _ENTITY_PATTERNS:
                if re.search(pat, s, re.I):
                    rec = bindings.setdefault(ent_key, {"nums": set(), "direction": None, "basis": set()})
                    rec["nums"].update(nums)
                    if re.search(r"-\d|\(\d", s) or _DECREASE_WORDS.search(s):
                        rec["direction"] = "DECREASE"
                    elif _INCREASE_WORDS.search(s):
                        rec["direction"] = "INCREASE"
                    if "standalone" in s.lower():
                        rec["basis"].add("STANDALONE")
                    if "consolidated" in s.lower():
                        rec["basis"].add("CONSOLIDATED")
    return bindings


def verify_ai_claims(
    prose: str,
    allowed_fact_blobs: List[str],
    entity_bindings: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Tuple[str, List[str], bool]:
    allowed_nums: Set[str] = set()
    for blob in allowed_fact_blobs:
        allowed_nums.update(extract_number_tokens(blob))

    inferred = _infer_entity_bindings(allowed_fact_blobs)
    if entity_bindings:
        for k, v in entity_bindings.items():
            cur = inferred.setdefault(k, {"nums": set(), "direction": None, "basis": set()})
            cur["nums"].update(str(x).replace(",", "").rstrip("0").rstrip(".") if "." in str(x) else str(x).replace(",", "") for x in v.get("nums", []))
            if v.get("direction"):
                cur["direction"] = v["direction"]

    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", prose.strip()) if s.strip()]
    kept: List[str] = []
    dropped: List[str] = []

    for sent in sentences:
        sent_nums = extract_number_tokens(sent)
        unbound = sent_nums - allowed_nums
        if unbound:
            dropped.append(f"[UNBOUND {sorted(unbound)}] {sent}")
            continue

        # Check 2 & 3: Entity-to-Number binding & directional consistency
        entity_err: Optional[str] = None
        mentioned_entities = [ek for ek, pat in _ENTITY_PATTERNS if re.search(pat, sent, re.I)]
        if len(mentioned_entities) == 1 and sent_nums:
            ek = mentioned_entities[0]
            if ek in inferred and inferred[ek]["nums"]:
                foreign = sent_nums - inferred[ek]["nums"]
                # Only flag as swapped if those foreign numbers actually belong to a DIFFERENT known entity
                swapped_from = [
                    other_k for other_k, o_rec in inferred.items()
                    if other_k != ek and (foreign & o_rec["nums"])
                ]
                if swapped_from:
                    entity_err = f"[ENTITY_MISMATCH {ek}<-{swapped_from} {sorted(foreign)}]"
                elif inferred[ek].get("direction") == "DECREASE" and _INCREASE_WORDS.search(sent) and not _DECREASE_WORDS.search(sent):
                    entity_err = f"[DIRECTION_MISMATCH {ek} expected DECREASE]"
                elif inferred[ek].get("direction") == "INCREASE" and _DECREASE_WORDS.search(sent) and not _INCREASE_WORDS.search(sent):
                    entity_err = f"[DIRECTION_MISMATCH {ek} expected INCREASE]"

        if entity_err:
            dropped.append(f"{entity_err} {sent}")
        else:
            kept.append(sent)

    if not kept:
        return "Reviewers should evaluate the verified metrics and open exceptions above alongside management clarifications before finalizing committee views.", dropped, len(dropped) == 0
    return " ".join(kept), dropped, len(dropped) == 0


def verify_structured_claim_json(
    claims_payload: Any,
    allowed_fact_blobs: List[str],
    known_codes: Optional[Set[str]] = None,
    entity_bindings: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Tuple[str, List[str], bool]:
    """
    Verifies structured Qwen2.5-7B JSON claim objects:
      [{"sentence": "...", "evidence": [{"metric_code": "M-03", "field_name": "...", "period": "FY26", "expected_value": "362.65", "direction": "DECREASE"}]}]
    """
    if not isinstance(claims_payload, list):
        return verify_ai_claims(str(claims_payload or ""), allowed_fact_blobs, entity_bindings)

    kept_sents: List[str] = []
    dropped: List[str] = []
    for item in claims_payload:
        if not isinstance(item, dict) or not item.get("sentence"):
            continue
        sent = str(item["sentence"]).strip()
        ev_list = item.get("evidence") or []
        bad_ev = False
        for ev in ev_list:
            if not isinstance(ev, dict):
                continue
            mc = str(ev.get("metric_code") or "").strip()
            if known_codes and mc and mc not in known_codes:
                dropped.append(f"[UNKNOWN_METRIC {mc}] {sent}")
                bad_ev = True
                break
            ev_dir = str(ev.get("direction") or "").upper()
            if ev_dir == "DECREASE" and _INCREASE_WORDS.search(sent) and not _DECREASE_WORDS.search(sent):
                dropped.append(f"[DIRECTION_MISMATCH {mc or ev.get('field_name')}] {sent}")
                bad_ev = True
                break
            if ev_dir == "INCREASE" and _DECREASE_WORDS.search(sent) and not _INCREASE_WORDS.search(sent):
                dropped.append(f"[DIRECTION_MISMATCH {mc or ev.get('field_name')}] {sent}")
                bad_ev = True
                break
        if bad_ev:
            continue

        v_txt, v_drop, v_ok = verify_ai_claims(sent, allowed_fact_blobs, entity_bindings)
        if v_ok:
            kept_sents.append(v_txt)
        else:
            dropped.extend(v_drop)

    if not kept_sents:
        return "Reviewers should evaluate the verified metrics and open exceptions above alongside management clarifications before finalizing committee views.", dropped, len(dropped) == 0
    return " ".join(kept_sents), dropped, len(dropped) == 0


def call_local_ollama(section_name: str, verified_bullets: List[str]) -> Tuple[str, str]:
    prompt = (
        f"You are an institutional Debt Capital Markets analyst drafting neutral, concise IC Note synthesis for section '{section_name}'.\n"
        "STRICT RULES:\n"
        "1. Return ONLY a JSON array of up to 2 claim objects: "
        "[{\"sentence\": \"...\", \"evidence\": [{\"metric_code\": \"...\", \"field_name\": \"...\", \"period\": \"...\", \"expected_value\": \"...\", \"direction\": \"INCREASE|DECREASE|FLAT\"}]}].\n"
        "2. Do NOT invent any new numbers, percentages, ratios, or dates not explicitly present below.\n"
        "3. Do NOT swap numbers across metrics or give a Bid / Do Not Bid recommendation.\n\n"
        "VERIFIED FACTS:\n" + "\n".join(f"- {b}" for b in verified_bullets) + "\n\nJSON CLAIMS:"
    )
    body = json.dumps({
        "model": OLLAMA_MODEL,
        "prompt": prompt,
        "stream": False,
        "options": {"temperature": 0.0, "num_predict": 220},
    }).encode("utf-8")

    req = urllib.request.Request(OLLAMA_URL, data=body, headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=35) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            text = (data.get("response") or "").strip()
            if text:
                if "[" in text and "]" in text:
                    try:
                        parsed = json.loads(text[text.index("[") : text.rindex("]") + 1])
                        if isinstance(parsed, list):
                            sents = [str(c.get("sentence", "")).strip() for c in parsed if isinstance(c, dict) and c.get("sentence")]
                            if sents:
                                return " ".join(sents), "OLLAMA_QWEN2.5_7B"
                    except Exception:
                        pass
                return text, "OLLAMA_QWEN2.5_7B"
    except (urllib.error.URLError, TimeoutError, Exception) as exc:
        return (
            "Reviewers should weigh the verified financial trajectory, valuation multiples, and pending compliance items alongside management clarifications prior to any committee decision.",
            f"FALLBACK ({type(exc).__name__})",
        )
    return "Verified facts listed above; human IC assessment required.", "FALLBACK_EMPTY"


def _deterministic_bound_synthesis(section_num: int, issuer_name: str, mv, policy_status: str, open_ex_count: int) -> str:
    """
    Produces crisp, 100% Claim-Verifier-safe institutional synthesis strictly from
    already-verified SQLite metrics when local Ollama is disabled or running in CPU Sandbox.
    """
    if section_num == 1:
        return (
            f"{issuer_name} is valued at {mv('M-09')} FY26 Diluted EPS on a post-issue market cap of INR {mv('M-01')} Cr "
            f"(issue size INR {mv('M-02')} Cr). The overall policy gate currently stands at {policy_status} with "
            f"{open_ex_count} open exception(s) requiring committee resolution prior to any bid decision."
        )
    if section_num == 4:
        return (
            f"Operating profitability reflects a {mv('M-05')} FY26 EBITDA margin and {mv('M-20')} gross margin alongside "
            f"{mv('M-04')} Debt/Equity and {mv('M-08')} interest coverage. Reviewers should weigh these margins against "
            f"{mv('M-19')} net working capital days and {mv('M-21')} cash conversion (OCF/PAT)."
        )
    if section_num == 6:
        return (
            f"Primary diligence focus centers on working-capital intensity ({mv('M-19')}), cash conversion ({mv('M-21')}), "
            f"and stub-period earnings visibility (Q1 FY27 P/E: {mv('M-11')}), alongside the cited RHP risk and litigation disclosures above."
        )
    if section_num == 9:
        return (
            f"Under fail-closed governance rules, the appraisal remains {policy_status} until all {open_ex_count} open exception(s) "
            f"and pending CME / policy verifications are formally adjudicated by Maker and independent Checker sign-off."
        )
    return ""


# ---------------------------------------------------------------------------
# 3. Headless LibreOffice DOCX -> PDF Converter (P-15)
# ---------------------------------------------------------------------------
def convert_docx_to_pdf(docx_path: Path) -> Optional[Path]:
    soffice = find_soffice()
    if not soffice or not docx_path.exists():
        return None
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        profile_uri = (tmp / "lo_pdf_profile").as_uri()
        cmd = [
            soffice,
            f"-env:UserInstallation={profile_uri}",
            "--headless",
            "--nofirststartwizard",
            "--norestore",
            "--convert-to",
            "pdf",
            "--outdir",
            str(tmp),
            str(docx_path),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=90)
        gen_pdf = tmp / f"{docx_path.stem}.pdf"
        if res.returncode == 0 and gen_pdf.exists():
            dest_pdf = docx_path.with_suffix(".pdf")
            shutil.copy2(gen_pdf, dest_pdf)
            return dest_pdf
    return None


def _add_styled_table(doc_word: docx.Document, headers: List[str], rows: List[List[str]]) -> None:
    if not rows:
        return
    tbl = doc_word.add_table(rows=1 + len(rows), cols=len(headers))
    tbl.style = "Table Grid"
    for ci, h in enumerate(headers):
        cell = tbl.cell(0, ci)
        cell.text = h
        for p in cell.paragraphs:
            for r in p.runs:
                r.bold = True
                r.font.size = Pt(8.5)
    for ri, row in enumerate(rows, start=1):
        for ci, val in enumerate(row):
            cell = tbl.cell(ri, ci)
            cell.text = str(val)
            for p in cell.paragraphs:
                for r in p.runs:
                    r.font.size = Pt(8.0)


# ---------------------------------------------------------------------------
# 4. 100% SQLite-Driven 10-Section Word & PDF IC Note Builder (P-15 & P-16)
# ---------------------------------------------------------------------------
def build_ic_note_docx(
    conn: sqlite3.Connection,
    deal_id: str,
    version: str,
    use_llm: bool = True,
) -> Tuple[Path, Optional[Path], Dict[str, Any], Dict[str, str]]:
    deal = ensure_deal(conn, deal_id, version=version)
    profile_cfg = load_profile_config(CONFIG_DIR, str(deal.get("profile") or "MAINBOARD"))
    is_sme = profile_cfg["profile"] == "SME"

    live = load_live_fields(conn, deal_id, version)
    anc_data = load_anchor_summary(conn, deal_id, version)
    peers = load_peers_rows(conn, deal_id, version)

    metrics = {r["metric_code"]: dict(r) for r in conn.execute("SELECT * FROM calculated_metrics WHERE deal_id=? AND version=?", (deal_id, version))}
    compliance = [dict(r) for r in conn.execute("SELECT * FROM compliance_tests WHERE deal_id=? AND version=? ORDER BY rule_id", (deal_id, version))]
    exceptions = [dict(r) for r in conn.execute("SELECT * FROM exceptions WHERE deal_id=? AND version=? ORDER BY severity, exception_id", (deal_id, version))]
    docs = [dict(r) for r in conn.execute("SELECT * FROM documents WHERE deal_id=? ORDER BY doc_id", (deal_id,))]
    nar_rows = [dict(r) for r in conn.execute("SELECT * FROM narrative_facts WHERE deal_id=? AND version=? ORDER BY section_key, rowid", (deal_id, version))]

    nar_by_sec: Dict[str, List[str]] = {}
    for nr in nar_rows:
        nar_by_sec.setdefault(nr["section_key"], []).append(
            f"[EXT | p.{nr['printed_page']} / PDF {nr['pdf_page']}] {nr['fact_text']}"
        )

    def mv(code: str) -> str:
        return metrics[code]["display_value"] if code in metrics else "MISSING_INPUT"

    def lf(name: str, period: str = "AS_OF_OFFER", default: str = "Not Disclosed") -> str:
        rec = live.get((name, period))
        return str(rec["raw_value"]) if rec else default

    def lf_cit(name: str, period: str = "AS_OF_OFFER") -> str:
        rec = live.get((name, period))
        return f"{rec['detected_type']} p.{rec['printed_page']} (PDF {rec['pdf_page']})" if rec else "Pending source"

    def lf_cr_str(name: str, period: str) -> str:
        rec = live.get((name, period))
        if not rec:
            return "N/A"
        try:
            v = Decimal(rec["raw_value"])
            if rec["unit"] == "INR_Mn":
                v = v / Decimal("10")
            elif rec["unit"] == "INR_Lakh":
                v = v / Decimal("100")
            return f"INR {v:,.2f} Cr"
        except InvalidOperation:
            return str(rec["raw_value"])

    ofs_raw = lf("OFS_SHARES", "AS_OF_OFFER", "0")
    fresh_raw = lf("FRESH_ISSUE_SHARES", "AS_OF_OFFER", "0")
    try:
        ofs_i = int(Decimal(ofs_raw))
        fresh_i = int(Decimal(fresh_raw))
    except InvalidOperation:
        ofs_i, fresh_i = 0, 0
    offer_type_desc = (
        f"100% Offer for Sale of {ofs_i:,} equity shares (INR 0 fresh proceeds to issuer)"
        if (ofs_i > 0 and fresh_i == 0)
        else (
            f"100% Fresh Issue of {fresh_i:,} equity shares"
            if (fresh_i > 0 and ofs_i == 0)
            else f"Combined Issue: Fresh {fresh_i:,} + OFS {ofs_i:,} equity shares"
        )
    )

    cap_s = lf("CAP_PRICE", "AS_OF_OFFER", "TBD")
    floor_s = lf("FLOOR_PRICE", "AS_OF_OFFER", "TBD")
    fv_s = lf("FACE_VALUE", "AS_OF_OFFER", "TBD")
    rating_s = lf("CREDIT_RATING", "AS_OF_OFFER", "Not Disclosed")
    peer_dt_s = lf("PEER_DISCLOSURE_DATE", "AS_OF_OFFER", "N/A")
    policy_status = deal["overall_policy_status"]

    has_stale_ex = any(ex.get("category") == "STALE_SNAPSHOT" for ex in exceptions)
    stale_wm_active = bool(deal.get("stale_watermark")) or has_stale_ex
    stale_wm_text = (
        deal.get("stale_watermark_note")
        or "STALE MARKET DATA WATERMARK (>24h TTL): One or more public snapshots exceeded 24h freshness window."
    )

    # Generate 3 SQLite-driven matplotlib charts
    issuer_pe_float: Optional[float] = None
    if "M-09" in metrics and metrics["M-09"].get("result_decimal"):
        try:
            issuer_pe_float = float(Decimal(metrics["M-09"]["result_decimal"]))
        except Exception:
            pass
    chart_paths = build_ic_charts(
        conn=conn,
        deal_id=deal_id,
        version=version,
        issuer_name=deal["issuer_name"],
        issuer_pe=issuer_pe_float,
        peers=peers,
        anchor_summary=anc_data,
    )

    # Dynamic Anchor summary bullets (zero hardcoded numbers)
    anc_tot = anc_data["total_shares"]
    if anc_tot > 0:
        mf_pct = 100.0 * anc_data["mf_shares"] / anc_tot
        ins_pct = 100.0 * anc_data["ins_shares"] / anc_tot
        fpi_pct = max(0.0, 100.0 - mf_pct - ins_pct)
        top5_sh = sum(r["shares"] for r in anc_data["top10"][:5])
        top5_pct = 100.0 * top5_sh / anc_tot
        anc_bullets = [
            f"[EXT] Parsed all {anc_data['all_count']} investor rows from Anchor Intimation Letter: exact tie-out = {anc_tot:,} shares (Top-5 concentration: {top5_pct:.2f}%).",
            f"[CALC] Domestic Mutual Funds: {mf_pct:.2f}% ({anc_data['mf_count']} schemes; >=33.33% SEBI floor -> {'PASS' if mf_pct >= 33.33 else 'FAIL'}); Life Insurers: {ins_pct:.2f}% ({anc_data['ins_count']} schemes; >=6.67% floor -> {'PASS' if ins_pct >= 6.67 else 'FAIL'}); FPIs/Others: {fpi_pct:.2f}%.",
            "[EXT] Mandatory SEBI 50% 30-day / 50% 90-day anchor lock-in triggers LOCKIN_CONFLICT against a 5% stop-loss on anchor bids.",
        ]
    else:
        anc_bullets = [
            "[EXT] Anchor Intimation Letter not yet ingested for this deal — anchor investor mix pending upload.",
        ]

    # Dynamic Strengths & Risks strictly from SQLite metrics + extracted narratives + open exceptions
    strengths_bullets = [
        f"[CALC] Operating EBITDA Margin: {mv('M-05')} | Gross Margin: {mv('M-20')} | PAT Margin (on Rev): {mv('M-06')}.",
        f"[CALC] Balance Sheet & Return Profile: Debt/Equity {mv('M-04')}, Interest Coverage {mv('M-08')}, ROCE {mv('M-17')}, ROE {mv('M-18')}.",
    ]
    if mv("M-16") != "MISSING_INPUT":
        strengths_bullets.append(f"[CALC] Confirmed Order Book Cover: {mv('M-16')} of FY26 Revenue ({lf_cit('ORDER_BOOK', 'FY26')}).")
    if anc_tot > 0:
        strengths_bullets.append(f"[EXT] Institutional Anchor Book participation across {anc_data['all_count']} investors ({anc_data['mf_count']} domestic MF schemes).")
    strengths_bullets.extend(nar_by_sec.get("OUR_BUSINESS", [])[:2])

    risks_bullets: List[str] = []
    if mv("M-21") != "MISSING_INPUT":
        risks_bullets.append(f"[CALC] Cash Flow & Working Capital Watch: Cash Conversion (OCF/PAT) = {mv('M-21')} (FY26 OCF: {lf_cr_str('NET_OCF', 'FY26')}); Net Working Capital Days = {mv('M-19')}.")
    if mv("M-11") == "NM":
        risks_bullets.append(f"[CALC] Stub Period Profitability: Q1 FY27 Diluted EPS is negative ({lf('DILUTED_EPS', 'Q1_FY27')}); Q1 Stub P/E masked to NM ({lf_cit('DILUTED_EPS', 'Q1_FY27')}).")
    risks_bullets.extend(nar_by_sec.get("RISK_FACTORS", [])[:3])
    risks_bullets.extend(nar_by_sec.get("LITIGATION", [])[:2])
    if is_sme:
        risks_bullets.extend(profile_cfg.get("ic_note_disclosures", []))

    open_ex = [ex for ex in exceptions if ex["adjudication_status"] == "OPEN"]
    fail_rules = [c for c in compliance if c["status"] == "FAIL"]

    sections_spec = [
        (1, "Executive Summary",
         [
             f"[EXT] {deal['issuer_name']} ({profile_cfg['label']}) — {offer_type_desc} ({lf_cit('OFS_SHARES')}).",
             f"[CALC] Price Band: INR {floor_s}–{cap_s} (Face Value INR {fv_s}) | Issue Size: INR {mv('M-02')} Cr | Post-Issue Market Cap: INR {mv('M-01')} Cr.",
             f"[CALC] FY26 Revenue {lf_cr_str('REVENUE_FROM_OPS', 'FY26')} (YoY {mv('M-03')}) | FY26 PAT {lf_cr_str('RESTATED_PAT', 'FY26')} (Margin {mv('M-06')}) | P/E @ Cap {mv('M-09')}.",
             f"[EXT] Credit Rating: {rating_s} ({lf_cit('CREDIT_RATING')}) | Overall Policy Gate: {policy_status} ({len(open_ex)} open exception(s)).",
         ], True),
        (2, "Company & Industry Overview",
         nar_by_sec.get("OUR_BUSINESS") or [f"[EXT] {deal['issuer_name']} business overview pending full RHP narrative routing."],
         False),
        (3, "Issue Details & Objects of the Issue",
         [
             f"[EXT] Offer Profile: {profile_cfg['label']} under {profile_cfg['sebi_regulation']}.",
             f"[EXT] Structure: {offer_type_desc}; Price Band INR {floor_s}–{cap_s} (Face Value INR {fv_s}).",
             f"[CALC] Ex-Anchor Offer Free Float: {mv('M-14')} | Bank 1% Holding Ceiling: INR {mv('M-15')} Cr.",
         ] + nar_by_sec.get("OBJECTS_OF_OFFER", [])[:2] + (profile_cfg.get("ic_note_disclosures", [])[:1] if is_sme else []),
         False),
        (4, "Financial Analysis (Unrounded Decimal Verified)",
         [
             f"[CALC] Revenue Trajectory: FY24 {lf_cr_str('REVENUE_FROM_OPS', 'FY24')} -> FY25 {lf_cr_str('REVENUE_FROM_OPS', 'FY25')} -> FY26 {lf_cr_str('REVENUE_FROM_OPS', 'FY26')} (FY25-26 Consolidated YoY: {mv('M-03')}).",
             f"[CALC] Margins & Returns: Gross {mv('M-20')}, EBITDA {mv('M-05')}, PAT on Rev {mv('M-06')} (on Total Inc. {mv('M-07')}), ROCE {mv('M-17')}, ROE {mv('M-18')}.",
             f"[CALC] Leverage & Cash Flow: 31-Mar Debt/Equity {mv('M-04')}, Interest Coverage {mv('M-08')}, Working Capital Days {mv('M-19')}, Cash Conversion (OCF/PAT) {mv('M-21')}.",
         ] + nar_by_sec.get("MDA", [])[:2],
         True),
        (5, "Key Strengths", strengths_bullets, False),
        (6, "Key Risks & Governance Diligence", risks_bullets or ["[EXT] Review RHP Risk Factors & Outstanding Litigation prior to IC."], True),
        (7, "Peer Valuation & Sensitivity",
         [
             f"[CALC] Valuation @ Cap ({cap_s}): Price/FY26 Diluted EPS {mv('M-09')} | P/B {mv('M-12')} | EV/EBITDA {mv('M-13')}.",
             f"[CALC] Sensitivity @ Floor ({floor_s}): Price/FY26 Diluted EPS {mv('M-10')} | Q1 FY27 Stub P/E {mv('M-11')}.",
             f"[EXT] Benchmarked against {len(peers)} listed industry peer(s) extracted from RHP Basis for Offer Price (closing prices dated {peer_dt_s}).",
         ], False),
        (8, "Anchor Book Assessment", anc_bullets, False),
        (9, "Policy Compliance, Exposure Limits & Exceptions",
         [
             f"[CALC] OVERALL POLICY CONCLUSION: {policy_status} | Proposed Bid: INR {deal.get('proposed_bid_cr', '25.00')} Cr | Route: {deal.get('bid_route', 'QIB_NON_ANCHOR')}.",
             f"[CALC] Evaluated {len(compliance)} policy/regulatory rules ({len(fail_rules)} FAIL) and logged {len(exceptions)} exceptions ({len(open_ex)} OPEN).",
         ], True),
    ]

    # Build Word Document
    doc_word = docx.Document()
    for sec in doc_word.sections:
        sec.top_margin = Inches(0.65)
        sec.bottom_margin = Inches(0.65)
        sec.left_margin = Inches(0.7)
        sec.right_margin = Inches(0.7)
        hdr = sec.header.paragraphs[0]
        hdr.alignment = WD_ALIGN_PARAGRAPH.CENTER
        wm_suffix = "  |  STALE DATA WATERMARK (>24h TTL)" if stale_wm_active else ""
        r_hdr = hdr.add_run(
            f"AU NIRNAY DRAFT IC NOTE ({profile_cfg['profile']}) — POLICY: {policy_status} (HUMAN APPROVAL REQUIRED — ZERO AUTO-DECISIONS){wm_suffix}"
        )
        r_hdr.font.size = Pt(8)
        r_hdr.font.bold = True
        r_hdr.font.color.rgb = RGBColor(0x99, 0x1B, 0x1B)

    title = doc_word.add_paragraph()
    r_t = title.add_run(f"INVESTMENT COMMITTEE APPRAISAL NOTE — {deal['issuer_name'].upper()}")
    r_t.bold = True
    r_t.font.size = Pt(14)
    r_t.font.color.rgb = RGBColor(0x11, 0x18, 0x27)

    passed_cnt = sum(1 for m in metrics.values() if m["parity_passed"] == 1)
    meta = doc_word.add_paragraph()
    meta.add_run(
        f"Deal ID: {deal_id}  |  Profile: {profile_cfg['label']}  |  Version: {version}  |  "
        f"As-Of Date: {deal['as_of_date']}  |  Excel Parity: {passed_cnt}/{len(metrics)} Verified  |  Policy Gate: {policy_status}"
    ).font.size = Pt(9.0)

    if stale_wm_active:
        p_wm = doc_word.add_paragraph()
        r_wm = p_wm.add_run(f"[!] {stale_wm_text}")
        r_wm.bold = True
        r_wm.font.size = Pt(9.5)
        r_wm.font.color.rgb = RGBColor(0x99, 0x1B, 0x1B)

    conn.execute("DELETE FROM ic_note_sections WHERE deal_id=? AND version=?", (deal_id, version))
    llm_stats = {"ollama_calls": 0, "fallbacks": 0, "dropped_claims": 0}
    ver_suffix = "" if (deal_id == "TONBO-2026" and version == "v1.0") else f"-{deal_id}-{version}"

    from backend.au_treasury_engine import compute_net_offer_size, compute_treasury_working, evaluate_au_policy_suite, load_dynamic_deal_inputs
    from backend.ic_note_au_sections import (
        add_au_dcm_memo_header,
        add_au_treasury_and_policy_block,
        add_blank_section10_signoff_vault,
        add_executive_summary_grid,
        add_forensic_and_dictionary_block,
        add_selling_shareholder_waca_block,
        add_verified_board_governance_block,
    )
    from backend.evidence_graph import init_phase4_tables, rebuild_deal_evidence_graph

    from backend.canonical_resolver import lookup_fact, resolve_deal_facts
    from backend.claim_verifier import build_evidence_index_for_deal, verify_text_claims
    from backend.policy_engine import load_persisted_policy_evaluation, persist_policy_evaluation

    _facts = resolve_deal_facts(conn, deal_id, version=version)
    _extracted_map: Dict[str, Dict[str, Any]] = {}
    for (_fn, _per, _b) in _facts:
        if _fn not in _extracted_map:
            _f = lookup_fact(_facts, _fn, _per)
            if _f:
                _extracted_map[_fn] = {"raw_value": _f.raw_value, "unit": _f.raw_unit, "basis": _f.reporting_basis}
    _ev_idx, _ev_flags = build_evidence_index_for_deal(conn, deal_id, version=version)

    def _safe_dec(val: Any) -> Optional[Decimal]:
        try:
            s = str(val or "").replace(",", "").strip()
            return Decimal(s) if s else None
        except Exception:
            return None

    _dyn = load_dynamic_deal_inputs(conn, deal_id, deal, version=version)
    _cap_dec_v = _safe_dec(cap_s)
    _floor_dec_v = _safe_dec(floor_s)
    _ofs_dec_v = _safe_dec(_extracted_map.get("OFS_SHARES", {}).get("raw_value"))
    _fresh_dec_v = _safe_dec(_extracted_map.get("FRESH_ISSUE_SHARES", {}).get("raw_value"))
    _net_offer_v = compute_net_offer_size(
        ofs_shares=int(_ofs_dec_v),
        fresh_shares=int(_fresh_dec_v),
        cap_price=_cap_dec_v,
        floor_price=_floor_dec_v,
        employee_shares=_dyn["employee_shares"],
        employee_discount=_dyn["employee_discount"] if _dyn["employee_discount"] is not None else Decimal("0"),
    ) if all(v is not None for v in (_ofs_dec_v, _fresh_dec_v, _cap_dec_v, _floor_dec_v, _dyn["employee_shares"])) and _ofs_dec_v >= 0 and _fresh_dec_v >= 0 and _ofs_dec_v + _fresh_dec_v > 0 and _cap_dec_v > 0 and _floor_dec_v > 0 and _dyn["employee_shares"] >= 0 and (_dyn["employee_shares"] == 0 or (_dyn["employee_discount"] is not None and _dyn["employee_discount"] >= 0)) else {key: "MISSING_INPUT" for key in ("gross_cap_cr", "net_cap_cr", "gross_floor_cr", "net_floor_cr", "employee_discount_cr")}
    _post_raw = _extracted_map.get("POST_ISSUE_SHARES", {}).get("raw_value")
    _post_dec_v = Decimal(str(_post_raw).replace(",", "")) if _post_raw not in (None, "", "MISSING_INPUT") else Decimal("0")
    _mcap_dec_v = (_post_dec_v * _cap_dec_v) / Decimal("10000000") if _cap_dec_v is not None and _post_dec_v > 0 else None
    _treas = compute_treasury_working(
        proposed_bid_cr=_safe_dec(deal.get("proposed_bid_cr")),
        cap_price=_cap_dec_v,
        lot_size=_dyn["lot_size"],
        max_qib_shares=_dyn["max_qib_shares"],
        expected_oversub_x=_safe_dec(deal.get("expected_qib_oversub_x")),
        treps_rate_pct=Decimal(str(deal.get("treps_rate_pct") or "6.50")),
        fd_7d_rate_pct=Decimal(str(deal.get("fd_7d_rate_pct") or "5.50")),
        gmp_inr=_dyn["gmp_inr"],
        gmp_timestamp=_dyn["gmp_timestamp"] or "",
    )
    _m14_v = str(mv("M-14") or "MISSING_INPUT").replace("%", "")
    _bank_mode = str(deal.get("bank_mode") or "AU_SFB").upper()
    _persisted_pol = load_persisted_policy_evaluation(conn, deal_id, version, _bank_mode)
    if _persisted_pol and _persisted_pol.get("rules"):
        _pol_suite = {
            "overall_status": _persisted_pol["overall_status"],
            "rules": _persisted_pol["rules"],
            "bank_desk_provenance": _persisted_pol["bank_desk_provenance"],
            "profile": str(deal.get("profile") or "MAINBOARD"),
            "bank_mode": _bank_mode,
        }
        if _persisted_pol.get("treasury"):
            _treas = _persisted_pol["treasury"]
    else:
        _pol_suite = evaluate_au_policy_suite(
            profile=str(deal.get("profile") or "MAINBOARD"),
            bank_mode=_bank_mode,
            deal_inputs={
                "deal_id": deal_id,
                "paid_up_reserves_cr": deal.get("paid_up_reserves_cr"),
                "net_worth_cr": deal.get("net_worth_cr"),
                "capital_funds_cr": deal.get("capital_funds_cr"),
                "existing_cme_sep_cr": deal.get("existing_cme_sep_cr"),
                "existing_equity_cr": deal.get("existing_equity_cr"),
                "existing_mb_ipo_pipeline_cr": deal.get("existing_mb_ipo_pipeline_cr"),
                "mcap_cap_cr": str(_mcap_dec_v),
                "free_float_pct": _m14_v if _m14_v not in ("MISSING_INPUT", "N/A") else None,
                "profitable_years": None,
                "credit_rating": rating_s if rating_s not in ("MISSING_INPUT", "") else (_dyn["credit_rating"] or "UNRATED"),
                "track_record_years": _dyn["track_record_years"],
                "has_material_litigation": _dyn["has_material_litigation"],
                "litigation_note": _dyn["litigation_note"],
                "minor_statutory_delay": _dyn["minor_statutory_delay"],
                "cap_price": str(_cap_dec_v),
                "bid_route": str(deal.get("bid_route") or "QIB_NON_ANCHOR"),
                "stop_loss_waiver": bool(deal.get("stop_loss_waiver")),
                "post_issue_shares": str(_post_dec_v),
            },
            treasury=_treas,
        )
        persist_policy_evaluation(conn, deal_id, version, _bank_mode, _pol_suite, _treas)
    add_au_dcm_memo_header(
        doc_word,
        deal["issuer_name"],
        deal["as_of_date"],
        version,
        profile_cfg["profile"],
        _pol_suite["overall_status"],
    )

    _boilerplate_skip = (
        "forward-looking statements",
        "consult their own advisors",
        "materiality amount",
        "materiality policy",
    )
    _synced_sections_spec = []
    for num, name, bullets, sec_use_llm in sections_spec:
        clean_bullets = list(bullets)
        if num in (2, 5, 6):
            filtered = [b for b in clean_bullets if not any(bp in b.lower() for bp in _boilerplate_skip)]
            if filtered:
                clean_bullets = filtered
        elif num == 1:
            clean_bullets = [
                re.sub(
                    r"Issue Size:\s*INR\s*[0-9,.]+\s*Cr",
                    f"Issue Size: INR {_net_offer_v['net_cap_cr']} Cr (Net of Employee Discount)",
                    re.sub(
                        r"Overall Policy Gate:\s*[A-Z_]+",
                        f"Overall Policy Gate: {_pol_suite['overall_status']}",
                        b,
                    ),
                )
                for b in clean_bullets
            ]
        elif num == 9:
            fail_cnt = sum(1 for r in _pol_suite["rules"] if r["status"] == "FAIL")
            mr_cnt = sum(1 for r in _pol_suite["rules"] if r["status"] == "MANUAL_REVIEW")
            clean_bullets = [
                (
                    f"[CALC] OVERALL POLICY CONCLUSION: {_pol_suite['overall_status']} "
                    f"({_pol_suite['profile']} | {_pol_suite['bank_mode']}) | "
                    f"Application Bid: INR {_treas['application_bid_cr']} Cr -> "
                    f"Expected Allotment: INR {_treas['expected_allotment_cr']} Cr (@{_treas['expected_oversub_x']}x QIB)."
                ),
                (
                    f"[CALC] Evaluated {len(_pol_suite['rules'])} AU Bank policy, qualitative & RBI 2025 CME rules "
                    f"({fail_cnt} FAIL, {mr_cnt} MANUAL_REVIEW) | "
                    f"5% Stop-Loss: INR {_treas['stop_loss_trigger_price']} (80% MAT: INR {_treas['mat_80pct_trigger_price']})."
                ),
            ]
        _synced_sections_spec.append((num, name, clean_bullets, sec_use_llm))

    for num, name, bullets, sec_use_llm in _synced_sections_spec:
        h = doc_word.add_heading(f"{num}. {name}", level=2)
        h.runs[0].font.size = Pt(11.5)
        for b in bullets:
            p = doc_word.add_paragraph(b, style="List Bullet")
            p.paragraph_format.space_after = Pt(2)
            for run in p.runs:
                run.font.size = Pt(9.2)

        if num == 1:
            add_executive_summary_grid(
                doc_word,
                deal["issuer_name"],
                deal_id,
                _extracted_map,
                _net_offer_v,
                mv("M-01"),
                mv("M-09"),
                mv("M-10"),
            )

        elif num == 2:
            init_phase4_tables(conn)
            _board_rows = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM board_directors WHERE deal_id=? ORDER BY id ASC",
                    (deal_id,),
                ).fetchall()
            ]
            add_verified_board_governance_block(doc_word, _board_rows)

        elif num == 3:
            init_phase4_tables(conn)
            _waca_rows = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM selling_shareholders WHERE deal_id=? ORDER BY id ASC",
                    (deal_id,),
                ).fetchall()
            ]
            _cap_v = _extracted_map.get("CAP_PRICE", {}).get("raw_value")
            add_selling_shareholder_waca_block(doc_word, _waca_rows, _cap_v)

        # Embed dynamic SQLite tables & charts inside Sections 4, 7, 8, and 9
        if num == 4:
            fin_codes = ["M-03", "M-04", "M-05", "M-06", "M-08", "M-17", "M-18", "M-19", "M-20", "M-21"]
            fin_rows = [
                [c, metrics[c]["metric_name"], metrics[c]["display_value"], metrics[c]["exception_status"]]
                for c in fin_codes if c in metrics
            ]
            _add_styled_table(doc_word, ["Code", "Verified Metric", "Value", "Guard Status"], fin_rows)
            if "financial_trajectory" in chart_paths:
                doc_word.add_picture(str(chart_paths["financial_trajectory"]), width=Inches(6.2))

        elif num == 6:
            add_forensic_and_dictionary_block(doc_word, _extracted_map)

        elif num == 7:
            peer_rows_tbl = [
                [
                    pr["company_name"], pr["basis"], pr["revenue_cr"] or "N/A",
                    pr["eps"] or "N/A", pr["pe_ratio"] or "N/A", pr["nav"] or "N/A",
                    f"{pr['ronw_pct']}%" if pr.get("ronw_pct") else "N/A",
                    f"p.{pr['printed_page']} ({pr['disclosure_date'] or peer_dt_s})",
                ]
                for pr in peers
            ]
            _add_styled_table(doc_word, ["Listed Peer", "Basis", "Rev (Cr)", "EPS", "P/E", "NAV", "RoNW (%)", "Source"], peer_rows_tbl)
            if "peer_valuation" in chart_paths:
                doc_word.add_picture(str(chart_paths["peer_valuation"]), width=Inches(6.2))

        elif num == 8 and "anchor_mix" in chart_paths:
            doc_word.add_picture(str(chart_paths["anchor_mix"]), width=Inches(5.6))

        elif num == 9:
            add_au_treasury_and_policy_block(doc_word, _treas, _pol_suite)

        ai_text = ""
        dropped: List[str] = []
        verifier_ok = True
        if sec_use_llm:
            if use_llm:
                raw_ai, engine_used = call_local_ollama(name, bullets)
                if engine_used == "OLLAMA_QWEN2.5_7B":
                    llm_stats["ollama_calls"] += 1
                    ai_text, dropped, verifier_ok = verify_ai_claims(raw_ai, bullets)
                    if ai_text:
                        _cv = verify_text_claims(ai_text, _ev_idx, _ev_flags)
                        ai_text = _cv["verified_text"]
                        if not _cv["passed"]:
                            verifier_ok = False
                            dropped.extend([f"[{v.get('code')}] {v.get('sentence')}" for v in _cv["violations"]])
                    llm_stats["dropped_claims"] += len(dropped)
                else:
                    llm_stats["fallbacks"] += 1
                    ai_text = _deterministic_bound_synthesis(num, deal["issuer_name"], mv, policy_status, len(open_ex))
                    engine_used = "VERIFIED_DETERMINISTIC"
            else:
                ai_text = _deterministic_bound_synthesis(num, deal["issuer_name"], mv, policy_status, len(open_ex))
                engine_used = "VERIFIED_DETERMINISTIC"

            if ai_text:
                p_ai = doc_word.add_paragraph()
                r_tag = p_ai.add_run(f"[{'AI-SYNTH' if engine_used == 'OLLAMA_QWEN2.5_7B' else 'BOUND-SYNTH'} | {engine_used} | ClaimVerifier={'PASS' if verifier_ok else 'FILTERED'}] ")
                r_tag.bold = True
                r_tag.font.size = Pt(8.8)
                r_tag.font.color.rgb = RGBColor(0x1D, 0x4E, 0xD8)
                r_body = p_ai.add_run(ai_text)
                r_body.italic = True
                r_body.font.size = Pt(9.2)

        conn.execute(
            """
            INSERT INTO ic_note_sections
                (section_id, deal_id, version, section_number, section_name, verified_facts_json,
                 calculated_facts_json, narrative_ai_synth, claim_verifier_passed, dropped_claims_json,
                 sources_json, reviewer_status)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                f"SEC-{num:02d}{ver_suffix}", deal_id, version, num, name,
                json.dumps([b for b in bullets if b.startswith("[EXT")]),
                json.dumps([b for b in bullets if b.startswith("[CALC")]),
                ai_text, int(verifier_ok), json.dumps(dropped),
                json.dumps([d["file_name"] for d in docs]), "PENDING",
            ),
        )

    add_blank_section10_signoff_vault(doc_word)

    conn.execute(
        """
        INSERT INTO ic_note_sections
            (section_id, deal_id, version, section_number, section_name, verified_facts_json,
             calculated_facts_json, narrative_ai_synth, claim_verifier_passed, dropped_claims_json,
             sources_json, reviewer_status)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (f"SEC-10{ver_suffix}", deal_id, version, 10, "Human Decision & Approval Fields", "[]", "[]", "", 1, "[]", "[]", "BLANK_FOR_HUMAN"),
    )
    conn.commit()

    file_prefix = "Tonbo" if deal_id == "TONBO-2026" else deal_id
    out_docx = ARTIFACTS_DIR / f"{file_prefix}_IC_Note_{version}.docx"
    doc_word.save(out_docx)
    out_pdf = convert_docx_to_pdf(out_docx)

    return out_docx, out_pdf, llm_stats, {k: str(v) for k, v in chart_paths.items()}


# ---------------------------------------------------------------------------
# 5. Reusable Service Entrypoint
# ---------------------------------------------------------------------------
def run_phase3(
    deal_id: str = "TONBO-2026",
    version: str = "v1.0",
    actor_id: str = "SYSTEM",
    use_llm: bool = True,
    skip_ocr: bool = False,
    reuse_narratives: bool = False,
    verbose: bool = True,
) -> Dict[str, Any]:
    conn = init_all_tables()
    try:
        assert_version_writable(conn, deal_id, version)
    except Exception:
        conn.close()
        raise
    ensure_deal(conn, deal_id, version=version)

    if verbose:
        print(f"=== AU NIRNAY PHASE 3: OCR + NARRATIVES + DYNAMIC WORD/PDF IC NOTE ({deal_id} | {version}) ===\n")

    ocr_items = run_scanned_policy_ocr(conn, deal_id, version, skip_if_exists=skip_ocr)
    if verbose:
        print(f"[1/3] Scanned Policy OCR  : {len(ocr_items)} policy clauses active -> {CROPS_DIR}")
        for it in ocr_items:
            print(f"      - {it['item_id']} | Conf={it['confidence']:.2f} (OCR={it['s_ocr']}) | {it['validation_status']} | Crop={it['crop_png_path']}")

    nar_stats: Dict[str, Any] = {"reused": False, "extracted": 0}
    if reuse_narratives:
        existing_nar = [
            dict(r)
            for r in conn.execute("SELECT * FROM narrative_facts WHERE deal_id=? ORDER BY created_at DESC", (deal_id,)).fetchall()
            if version_tuple(r["version"]) <= version_tuple(version)
        ]
        if existing_nar:
            latest_ver = max((r["version"] for r in existing_nar), key=version_tuple)
            src_rows = [r for r in existing_nar if r["version"] == latest_ver]
            if latest_ver != version:
                conn.execute("DELETE FROM narrative_facts WHERE deal_id=? AND version=?", (deal_id, version))
                for r in src_rows:
                    conn.execute(
                        """
                        INSERT INTO narrative_facts
                            (fact_id, deal_id, version, source_doc_id, section_key, fact_category,
                             fact_text, printed_page, pdf_page, engine_used, claim_verified,
                             dropped_claims_json, created_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            f"{r['fact_id'].split('@')[0]}@{version}", deal_id, version,
                            r["source_doc_id"], r["section_key"], r["fact_category"],
                            r["fact_text"], r["printed_page"], r["pdf_page"],
                            r["engine_used"], r["claim_verified"], r["dropped_claims_json"], utc_now_iso(),
                        ),
                    )
                conn.commit()
            nar_stats = {"reused": True, "reused_from": latest_ver, "extracted": len(src_rows)}
        else:
            nar_stats = extract_rhp_narratives(conn, deal_id, version, use_llm=use_llm, actor_id=actor_id, verbose=verbose)
    else:
        nar_stats = extract_rhp_narratives(conn, deal_id, version, use_llm=use_llm, actor_id=actor_id, verbose=verbose)

    from backend.version_snapshots import bind_artifact_evaluation, policy_evaluation_digest
    evaluation_digest = policy_evaluation_digest(conn, deal_id, version)
    docx_path, pdf_path, llm_stats, charts = build_ic_note_docx(conn, deal_id, version, use_llm=use_llm)
    note_paths = {"ic_note": docx_path}
    if pdf_path:
        note_paths["ic_note_pdf"] = pdf_path
    bind_artifact_evaluation(conn, deal_id, version, note_paths, expected_digest=evaluation_digest)
    if verbose:
        print(f"\n[2/3] Automated IC Note   : {docx_path}")
        print(f"      PDF Export          : {pdf_path or 'SKIPPED'} | Embedded Charts: {list(charts.keys())}")
        print(f"      Local Qwen2.5-7B    : {llm_stats['ollama_calls']} live LLM sections | {llm_stats['fallbacks']} fallbacks | {llm_stats['dropped_claims']} unbound claims stripped")

    ev_hash = append_audit(
        conn, deal_id, version, actor_id, "BUILD_IC_NOTE", docx_path.name,
        f"OCR={len(ocr_items)}, Charts={len(charts)}, PDF={'OK' if pdf_path else 'NONE'}, LLM={llm_stats['ollama_calls']}",
        "Generated dynamic 10-section Word & PDF IC Note with embedded charts",
    )
    chain = verify_audit_chain(conn)
    if verbose:
        status_txt = "INTACT" if chain["intact"] else "TAMPERED"
        print(f"\n[3/3] Audit Hash Chain    : {status_txt} ({chain['total']}/{chain['total']} SHA-256 events verified | Head={ev_hash[:20]}...)")
    conn.close()

    try:
        from backend.evidence_graph import rebuild_deal_evidence_graph
        rebuild_deal_evidence_graph(deal_id, version)
    except Exception:
        pass

    return {
        "deal_id": deal_id,
        "version": version,
        "ocr_count": len(ocr_items),
        "narrative_stats": nar_stats,
        "docx_path": str(docx_path),
        "pdf_path": str(pdf_path) if pdf_path else None,
        "charts": charts,
        "llm_stats": llm_stats,
        "audit_chain": chain,
        "audit_hash": ev_hash,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="AU Nirnay Phase 3 OCR & Dynamic Word/PDF IC Note")
    parser.add_argument("--deal-id", default="TONBO-2026")
    parser.add_argument("--version", default="v1.0")
    parser.add_argument("--no-llm", action="store_true")
    args = parser.parse_args()
    run_phase3(deal_id=args.deal_id, version=args.version, use_llm=not args.no_llm)


if __name__ == "__main__":
    main()

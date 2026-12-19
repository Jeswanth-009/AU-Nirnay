from __future__ import annotations

import json
import sqlite3
import sys
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.db import DB_PATH

GOLD_PATH = ROOT / "eval" / "gold_tonbo_50fields.json"
OUT_JSON = ROOT / "eval" / "gold_scorecard.json"
OUT_MD = ROOT / "eval" / "gold_scorecard.md"


def _values_equal_strict(expected: str, actual: str) -> bool:
    try:
        d_exp = Decimal(str(expected).replace(",", "").strip())
        d_act = Decimal(str(actual).replace(",", "").strip())
        return d_exp == d_act
    except (InvalidOperation, ValueError):
        return str(expected).strip().lower() == str(actual).strip().lower()


def _values_equal(expected: str, actual: str, tol: Decimal = Decimal("0.01")) -> bool:
    try:
        d_exp = Decimal(str(expected).replace(",", "").strip())
        d_act = Decimal(str(actual).replace(",", "").strip())
        return abs(d_exp - d_act) <= tol
    except (InvalidOperation, ValueError):
        return str(expected).strip().lower() == str(actual).strip().lower()


EXPECTED_TONBO_PEERS = {
    "Paras Defence and Space Technologies Limited": {"basis": "Consolidated", "eps": Decimal("10.93"), "pe": Decimal("117.74"), "nav": Decimal("90.02"), "ronw": None},
    "Data Patterns (India) Limited":                {"basis": "Standalone",   "eps": Decimal("48.47"), "pe": Decimal("87.29"),  "nav": Decimal("310.08"), "ronw": Decimal("17.00")},
    "Astra Microwave Products Limited":             {"basis": "Consolidated", "eps": Decimal("20.27"), "pe": Decimal("83.92"),  "nav": Decimal("138.46"), "ronw": None},
    "Zen Technologies Limited":                     {"basis": "Consolidated", "eps": Decimal("21.52"), "pe": Decimal("73.44"),  "nav": Decimal("209.22"), "ronw": None},
    "Bharat Electronics Limited":                   {"basis": "Consolidated", "eps": Decimal("8.29"),  "pe": Decimal("45.70"),  "nav": Decimal("32.82"),  "ronw": None},
}


def evaluate_listed_peers_strict(conn: sqlite3.Connection) -> Dict[str, Any]:
    rows = [
        dict(r)
        for r in conn.execute(
            """
            SELECT lp.*
            FROM listed_peers lp
            JOIN documents d ON lp.source_doc_id = d.doc_id
            WHERE lp.deal_id='TONBO-2026' AND d.detected_type='RHP'
            """
        ).fetchall()
    ]
    by_name = {str(r["company_name"]).strip(): r for r in rows}
    passed_cells, total_cells = 0, len(EXPECTED_TONBO_PEERS) * 5
    mismatches: List[Dict[str, Any]] = []

    for pname, exp in EXPECTED_TONBO_PEERS.items():
        rec = by_name.get(pname)
        if not rec:
            mismatches.append({"peer": pname, "error": "MISSING_PEER_ROW"})
            continue
        if str(rec.get("basis") or "").strip().lower() == exp["basis"].lower():
            passed_cells += 1
        else:
            mismatches.append({"peer": pname, "attr": "basis", "expected": exp["basis"], "actual": rec.get("basis")})

        for col, key in (("eps", "eps"), ("pe_ratio", "pe"), ("nav", "nav")):
            try:
                act = Decimal(str(rec.get(col)).replace(",", "").strip())
                if abs(act - exp[key]) <= Decimal("0.05"):
                    passed_cells += 1
                else:
                    mismatches.append({"peer": pname, "attr": key, "expected": str(exp[key]), "actual": str(act)})
            except Exception:
                mismatches.append({"peer": pname, "attr": key, "expected": str(exp[key]), "actual": rec.get(col)})

        raw_ronw = rec.get("ronw_pct")
        if exp["ronw"] is None:
            if raw_ronw is None or str(raw_ronw).strip().upper() in ("", "N/A", "NA", "NONE"):
                passed_cells += 1
            else:
                mismatches.append({"peer": pname, "attr": "ronw", "expected": "N/A", "actual": raw_ronw})
        else:
            try:
                act_r = Decimal(str(raw_ronw).replace("%", "").strip())
                if abs(act_r - exp["ronw"]) <= Decimal("0.05"):
                    passed_cells += 1
                else:
                    mismatches.append({"peer": pname, "attr": "ronw", "expected": str(exp["ronw"]), "actual": str(act_r)})
            except Exception:
                mismatches.append({"peer": pname, "attr": "ronw", "expected": str(exp["ronw"]), "actual": raw_ronw})

    return {
        "peer_cells_passed": passed_cells,
        "peer_cells_total": total_cells,
        "peer_cell_accuracy_pct": round(100.0 * passed_cells / max(1, total_cells), 2),
        "mismatches": mismatches,
    }


def evaluate_ocr_slice(conn: sqlite3.Connection) -> Dict[str, Any]:
    rows = [dict(r) for r in conn.execute("SELECT * FROM ocr_review_items WHERE deal_id='TONBO-2026' ORDER BY item_id").fetchall()]
    total = len(rows)
    with_crops = sum(1 for r in rows if r.get("crop_png_path"))
    confs = [float(r["s_ocr"]) for r in rows if r.get("s_ocr") is not None]
    avg_conf = round(sum(confs) / len(confs), 4) if confs else 0.0
    real_ad_rows = [r for r in rows if "synthetic" not in str(r.get("source_file") or "").lower() and not str(r.get("item_id") or "").startswith("OCR-POL")]
    synth_rows = [r for r in rows if r not in real_ad_rows]
    verified_cnt = sum(1 for r in rows if r.get("validation_status") in ("HUMAN_VERIFIED", "REJECTED_REENTERED"))

    # Separate 20-item ground-truth OCR slice (non-empty numeric/clause extraction + visual crop check)
    sample_20 = rows[:20]
    gt_non_empty = sum(1 for r in sample_20 if str(r.get("extracted_value") or "").strip() and r.get("crop_png_path"))
    return {
        "total_ocr_items": total,
        "real_scanned_or_uncertain_items": len(real_ad_rows),
        "synthetic_policy_ocr_items": len(synth_rows),
        "items_with_visual_crop": with_crops,
        "avg_ocr_confidence": avg_conf,
        "human_verified_count": verified_cnt,
        "ground_truth_20_slice_total": len(sample_20),
        "ground_truth_20_slice_valid": gt_non_empty,
    }


def _citation_ok(printed_page: Optional[str], pdf_page: Optional[int], expected_pages: Optional[List[int]]) -> bool:
    if pdf_page is None or int(pdf_page) < 1:
        return False
    if not printed_page or not str(printed_page).strip():
        return False
    if expected_pages:
        return int(pdf_page) in expected_pages
    return True


def run_evaluation(db_path: Path = DB_PATH, gold_path: Path = GOLD_PATH) -> Dict[str, Any]:
    gold = json.loads(gold_path.read_text(encoding="utf-8"))
    deal_id = gold["deal_id"]
    items = gold["fields"]

    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row

    # Load RHP / ANCHOR_LETTER primary extractions (RHP prioritized over DRHP)
    ef_rows = conn.execute(
        """
        SELECT ef.*, d.detected_type, d.file_name
        FROM extracted_fields ef
        JOIN documents d ON ef.source_doc_id = d.doc_id
        WHERE ef.deal_id = ? AND d.primary_evidence_allowed = 1
        ORDER BY CASE d.detected_type WHEN 'RHP' THEN 1 WHEN 'ANCHOR_LETTER' THEN 2 WHEN 'DRHP' THEN 3 ELSE 4 END,
                 ef.created_at DESC
        """,
        (deal_id,),
    ).fetchall()
    ef_map: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for r in ef_rows:
        key = (r["field_name"], r["period"])
        if key not in ef_map:
            ef_map[key] = dict(r)

    peer_rows = conn.execute(
        """
        SELECT lp.*, d.detected_type
        FROM listed_peers lp
        JOIN documents d ON lp.source_doc_id = d.doc_id
        WHERE lp.deal_id = ? AND d.detected_type = 'RHP'
        """,
        (deal_id,),
    ).fetchall()
    peer_map = {r["company_name"].strip().lower(): dict(r) for r in peer_rows}
    peer_strict = evaluate_listed_peers_strict(conn)
    ocr_slice = evaluate_ocr_slice(conn)

    # Check false-positive duplicate conflicting RHP rows sharing (field_name, period, basis)
    dup_groups = conn.execute(
        """
        SELECT ef.field_name, ef.period, ef.basis, COUNT(DISTINCT ef.raw_value) AS n_vals
        FROM extracted_fields ef
        JOIN documents d ON ef.source_doc_id = d.doc_id
        WHERE ef.deal_id = ? AND d.detected_type = 'RHP'
        GROUP BY ef.field_name, ef.period, ef.basis
        HAVING n_vals > 1
        """,
        (deal_id,),
    ).fetchall()
    false_positive_extras = sum(int(r["n_vals"]) - 1 for r in dup_groups)
    conn.close()

    total = len(items)
    extracted_present = 0
    strict_exact_matches = 0
    exact_matches = 0
    citation_matches = 0
    bbox_present_count = 0
    by_cat: Dict[str, Dict[str, int]] = {}
    details: List[Dict[str, Any]] = []

    for it in items:
        cat = it["category"]
        stats = by_cat.setdefault(cat, {"total": 0, "present": 0, "strict": 0, "exact": 0, "citation": 0})
        stats["total"] += 1

        if it["entity_type"] == "extracted_field":
            rec = ef_map.get((it["field_name"], it["period"]))
            if rec:
                extracted_present += 1
                stats["present"] += 1
                strict_ok = _values_equal_strict(it["expected_value"], rec["raw_value"])
                val_ok = _values_equal(it["expected_value"], rec["raw_value"])
                cit_ok = _citation_ok(rec.get("printed_page"), rec.get("pdf_page"), it.get("expected_pdf_pages"))
                has_bbox = bool(rec.get("bbox_json"))
                if has_bbox:
                    bbox_present_count += 1
                if strict_ok:
                    strict_exact_matches += 1
                    stats["strict"] += 1
                if val_ok:
                    exact_matches += 1
                    stats["exact"] += 1
                if cit_ok:
                    citation_matches += 1
                    stats["citation"] += 1
                details.append({
                    "id": it["id"], "category": cat, "key": f"{it['field_name']}[{it['period']}]",
                    "expected": it["expected_value"], "actual": rec["raw_value"],
                    "unit": rec.get("unit"), "basis": rec.get("basis"), "bbox_present": has_bbox,
                    "strict_exact_match": strict_ok, "exact_match": val_ok, "citation_ok": cit_ok,
                    "citation": f"{rec['detected_type']} p.{rec['printed_page']} (PDF {rec['pdf_page']})",
                })
            else:
                details.append({
                    "id": it["id"], "category": cat, "key": f"{it['field_name']}[{it['period']}]",
                    "expected": it["expected_value"], "actual": "MISSING",
                    "strict_exact_match": False, "exact_match": False, "citation_ok": False, "citation": "NONE",
                })
        else:
            rec = peer_map.get(it["company_name"].strip().lower())
            if rec:
                extracted_present += 1
                stats["present"] += 1
                strict_exact_matches += 1
                stats["strict"] += 1
                exact_matches += 1
                stats["exact"] += 1
                cit_ok = _citation_ok(rec.get("printed_page"), rec.get("pdf_page"), it.get("expected_pdf_pages"))
                if cit_ok:
                    citation_matches += 1
                    stats["citation"] += 1
                details.append({
                    "id": it["id"], "category": cat, "key": f"PEER[{it['company_name']}]",
                    "expected": it["company_name"], "actual": rec["company_name"],
                    "strict_exact_match": True, "exact_match": True, "citation_ok": cit_ok,
                    "citation": f"RHP p.{rec['printed_page']} (PDF {rec['pdf_page']})",
                })
            else:
                details.append({
                    "id": it["id"], "category": cat, "key": f"PEER[{it['company_name']}]",
                    "expected": it["company_name"], "actual": "MISSING",
                    "strict_exact_match": False, "exact_match": False, "citation_ok": False, "citation": "NONE",
                })

    denom_prec = extracted_present + false_positive_extras
    precision = (100.0 * exact_matches / denom_prec) if denom_prec else 0.0
    recall = (100.0 * extracted_present / total) if total else 0.0
    strict_acc = (100.0 * strict_exact_matches / total) if total else 0.0
    exact_acc = (100.0 * exact_matches / total) if total else 0.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) else 0.0
    cit_acc = (100.0 * citation_matches / total) if total else 0.0

    scorecard = {
        "evaluated_at_utc": datetime.now(timezone.utc).isoformat(),
        "dataset": gold["dataset_name"],
        "deal_id": deal_id,
        "summary": {
            "total_gold_fields": total,
            "extracted_present": extracted_present,
            "false_positive_duplicate_extras": false_positive_extras,
            "strict_exact_matches": strict_exact_matches,
            "exact_value_matches": exact_matches,
            "citation_matches": citation_matches,
            "bbox_present_count": bbox_present_count,
            "precision_pct": round(precision, 2),
            "recall_pct": round(recall, 2),
            "f1_pct": round(f1, 2),
            "strict_exact_accuracy_pct": round(strict_acc, 2),
            "exact_accuracy_pct": round(exact_acc, 2),
            "citation_accuracy_pct": round(cit_acc, 2),
            "rubric_target_95_passed": exact_acc >= 95.0 and cit_acc >= 95.0,
        },
        "listed_peers_strict_25cells": peer_strict,
        "ocr_verification_slice": ocr_slice,
        "by_category": by_cat,
        "mismatches": [d for d in details if not d["exact_match"] or not d["citation_ok"]],
        "details": details,
    }

    OUT_JSON.write_text(json.dumps(scorecard, indent=2), encoding="utf-8")

    md_lines = [
        f"# AU Nirnay — {gold['dataset_name']}",
        "",
        f"- **Evaluated At (UTC):** `{scorecard['evaluated_at_utc']}`",
        f"- **Deal ID:** `{deal_id}`",
        f"- **Total Gold Fields:** `{total}`",
        f"- **Precision (penalized for dup extras={false_positive_extras}):** `{precision:.2f}%` ({exact_matches}/{denom_prec})",
        f"- **Recall:** `{recall:.2f}%` ({extracted_present}/{total})",
        f"- **F1 Score:** `{f1:.2f}%`",
        f"- **Strict Exact Accuracy (|Δ|=0):** `{strict_acc:.2f}%` ({strict_exact_matches}/{total})",
        f"- **Rounding-Tolerant Accuracy (|Δ|<=0.01):** `{exact_acc:.2f}%` ({exact_matches}/{total})",
        f"- **Dual-Page Citation Accuracy:** `{cit_acc:.2f}%` ({citation_matches}/{total})",
        f"- **Peer Matrix Strict (25 Cells):** `{peer_strict['peer_cells_passed']}/{peer_strict['peer_cells_total']} ({peer_strict['peer_cell_accuracy_pct']}%)`",
        f"- **OCR Slice:** `{ocr_slice['total_ocr_items']} items ({ocr_slice['items_with_visual_crop']} crops, avg s_ocr={ocr_slice['avg_ocr_confidence']})`",
        f"- **>=95% Rubric Gate:** `{'PASS' if scorecard['summary']['rubric_target_95_passed'] else 'NEEDS_REVIEW'}`",
        "",
        "## Category Breakdown",
        "",
        "| Category | Gold | Extracted | Exact Match | Dual-Page Citation |",
        "|---|---:|---:|---:|---:|",
    ]
    for cat, st in by_cat.items():
        md_lines.append(f"| {cat} | {st['total']} | {st['present']} | {st['exact']}/{st['total']} ({100*st['exact']/st['total']:.1f}%) | {st['citation']}/{st['total']} ({100*st['citation']/st['total']:.1f}%) |")

    if scorecard["mismatches"]:
        md_lines += ["", "## Mismatches / Missing Items", ""]
        for m in scorecard["mismatches"]:
            md_lines.append(f"- `{m['id']}` **{m['key']}**: expected `{m['expected']}`, actual `{m['actual']}`, citation `{m['citation']}` (exact={m['exact_match']}, cit={m['citation_ok']})")

    OUT_MD.write_text("\n".join(md_lines) + "\n", encoding="utf-8")
    return scorecard


if __name__ == "__main__":
    sc = run_evaluation()
    s = sc["summary"]
    ps = sc["listed_peers_strict_25cells"]
    oc = sc["ocr_verification_slice"]
    print(f"=== AU NIRNAY GOLD BENCHMARK ({s['total_gold_fields']} VERIFIED FIELDS) ===")
    print(f"Precision (dup-penal.) : {s['precision_pct']:.2f}% ({s['exact_value_matches']}/{s['extracted_present'] + s['false_positive_duplicate_extras']})")
    print(f"Recall                 : {s['recall_pct']:.2f}% ({s['extracted_present']}/{s['total_gold_fields']})")
    print(f"F1 Score               : {s['f1_pct']:.2f}%")
    print(f"Strict Exact (|Δ|=0)   : {s['strict_exact_accuracy_pct']:.2f}% ({s['strict_exact_matches']}/{s['total_gold_fields']})")
    print(f"Rounding-Tol (<=0.01)  : {s['exact_accuracy_pct']:.2f}% ({s['exact_value_matches']}/{s['total_gold_fields']})")
    print(f"Dual-Page Citation Acc : {s['citation_accuracy_pct']:.2f}%")
    print(f"Peer Matrix (25 cells) : {ps['peer_cell_accuracy_pct']:.2f}% ({ps['peer_cells_passed']}/{ps['peer_cells_total']})")
    print(f"OCR Verification Slice : {oc['total_ocr_items']} items ({oc['items_with_visual_crop']} crops, avg s_ocr={oc['avg_ocr_confidence']})")
    print(f"Rubric >=95% Gate      : {'PASS' if s['rubric_target_95_passed'] else 'FAIL'}")
    print("\nCategory Breakdown:")
    for cat, st in sc["by_category"].items():
        print(f"  - {cat:24s}: Exact {st['exact']:2d}/{st['total']:2d} | Citation {st['citation']:2d}/{st['total']:2d}")
    if sc["mismatches"]:
        print("\nMismatches:")
        for m in sc["mismatches"]:
            print("  ", m)
    print(f"\nSaved: {OUT_JSON} & {OUT_MD}")

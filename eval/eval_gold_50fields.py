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


def _values_equal(expected: str, actual: str, tol: Decimal = Decimal("0.01")) -> bool:
    try:
        d_exp = Decimal(str(expected).replace(",", "").strip())
        d_act = Decimal(str(actual).replace(",", "").strip())
        return abs(d_exp - d_act) <= tol
    except (InvalidOperation, ValueError):
        return str(expected).strip().lower() == str(actual).strip().lower()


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
    conn.close()

    total = len(items)
    extracted_present = 0
    exact_matches = 0
    citation_matches = 0
    by_cat: Dict[str, Dict[str, int]] = {}
    details: List[Dict[str, Any]] = []

    for it in items:
        cat = it["category"]
        stats = by_cat.setdefault(cat, {"total": 0, "present": 0, "exact": 0, "citation": 0})
        stats["total"] += 1

        if it["entity_type"] == "extracted_field":
            rec = ef_map.get((it["field_name"], it["period"]))
            if rec:
                extracted_present += 1
                stats["present"] += 1
                val_ok = _values_equal(it["expected_value"], rec["raw_value"])
                cit_ok = _citation_ok(rec.get("printed_page"), rec.get("pdf_page"), it.get("expected_pdf_pages"))
                if val_ok:
                    exact_matches += 1
                    stats["exact"] += 1
                if cit_ok:
                    citation_matches += 1
                    stats["citation"] += 1
                details.append({
                    "id": it["id"], "category": cat, "key": f"{it['field_name']}[{it['period']}]",
                    "expected": it["expected_value"], "actual": rec["raw_value"],
                    "exact_match": val_ok, "citation_ok": cit_ok,
                    "citation": f"{rec['detected_type']} p.{rec['printed_page']} (PDF {rec['pdf_page']})",
                })
            else:
                details.append({
                    "id": it["id"], "category": cat, "key": f"{it['field_name']}[{it['period']}]",
                    "expected": it["expected_value"], "actual": "MISSING",
                    "exact_match": False, "citation_ok": False, "citation": "NONE",
                })
        else:
            rec = peer_map.get(it["company_name"].strip().lower())
            if rec:
                extracted_present += 1
                stats["present"] += 1
                exact_matches += 1
                stats["exact"] += 1
                cit_ok = _citation_ok(rec.get("printed_page"), rec.get("pdf_page"), it.get("expected_pdf_pages"))
                if cit_ok:
                    citation_matches += 1
                    stats["citation"] += 1
                details.append({
                    "id": it["id"], "category": cat, "key": f"PEER[{it['company_name']}]",
                    "expected": it["company_name"], "actual": rec["company_name"],
                    "exact_match": True, "citation_ok": cit_ok,
                    "citation": f"RHP p.{rec['printed_page']} (PDF {rec['pdf_page']})",
                })
            else:
                details.append({
                    "id": it["id"], "category": cat, "key": f"PEER[{it['company_name']}]",
                    "expected": it["company_name"], "actual": "MISSING",
                    "exact_match": False, "citation_ok": False, "citation": "NONE",
                })

    precision = (100.0 * exact_matches / extracted_present) if extracted_present else 0.0
    recall = (100.0 * extracted_present / total) if total else 0.0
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
            "exact_value_matches": exact_matches,
            "citation_matches": citation_matches,
            "precision_pct": round(precision, 2),
            "recall_pct": round(recall, 2),
            "f1_pct": round(f1, 2),
            "exact_accuracy_pct": round(exact_acc, 2),
            "citation_accuracy_pct": round(cit_acc, 2),
            "rubric_target_95_passed": exact_acc >= 95.0 and cit_acc >= 95.0,
        },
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
        f"- **Precision:** `{precision:.2f}%` ({exact_matches}/{extracted_present})",
        f"- **Recall:** `{recall:.2f}%` ({extracted_present}/{total})",
        f"- **F1 Score:** `{f1:.2f}%`",
        f"- **Exact-Value Accuracy:** `{exact_acc:.2f}%` ({exact_matches}/{total})",
        f"- **Dual-Page Citation Accuracy:** `{cit_acc:.2f}%` ({citation_matches}/{total})",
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
    print(f"=== AU NIRNAY GOLD BENCHMARK ({s['total_gold_fields']} VERIFIED FIELDS) ===")
    print(f"Precision              : {s['precision_pct']:.2f}% ({s['exact_value_matches']}/{s['extracted_present']})")
    print(f"Recall                 : {s['recall_pct']:.2f}% ({s['extracted_present']}/{s['total_gold_fields']})")
    print(f"F1 Score               : {s['f1_pct']:.2f}%")
    print(f"Exact-Value Accuracy   : {s['exact_accuracy_pct']:.2f}%")
    print(f"Dual-Page Citation Acc : {s['citation_accuracy_pct']:.2f}%")
    print(f"Rubric >=95% Gate      : {'PASS' if s['rubric_target_95_passed'] else 'FAIL'}")
    print("\nCategory Breakdown:")
    for cat, st in sc["by_category"].items():
        print(f"  - {cat:24s}: Exact {st['exact']:2d}/{st['total']:2d} | Citation {st['citation']:2d}/{st['total']:2d}")
    if sc["mismatches"]:
        print("\nMismatches:")
        for m in sc["mismatches"]:
            print("  ", m)
    print(f"\nSaved: {OUT_JSON} & {OUT_MD}")

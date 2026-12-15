from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict

import docx
import openpyxl
import pymupdf
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import backend.api_server as api_mod
import backend.chart_builder as chart_mod
import backend.db as db_mod
import backend.exception_report as exc_mod
import backend.phase1_run as p1_mod
import backend.phase2_engine as p2_mod
import backend.phase3_ocr_and_ic as p3_mod

SUB_DIR = db_mod.SUB_DIR
OUT_JSON = ROOT / "eval" / "substitute_stress_report.json"
OUT_MD = ROOT / "eval" / "substitute_stress_report.md"


def ensure_substitute_fixtures() -> Dict[str, Path]:
    """Uses any real public PDFs placed in data/substitutes/, or creates realistic fixtures for missing ones."""
    SUB_DIR.mkdir(parents=True, exist_ok=True)

    # 1. AU Pillar 3 / CME Disclosure PDF
    cme_candidates = sorted(SUB_DIR.glob("*Pillar*.pdf")) + sorted(SUB_DIR.glob("*CME*.pdf"))
    if cme_candidates:
        cme_pdf = cme_candidates[0]
    else:
        cme_pdf = SUB_DIR / "AU_SFB_Pillar3_CME_Substitute.pdf"
        doc = pymupdf.open()
        p = doc.new_page(width=595, height=842)
        lines = [
            "AU SMALL FINANCE BANK LIMITED — BASEL III PILLAR 3 & CME SUMMARY",
            "Capital Market Exposure Position as on September 30, 2026 (INR in Crore)",
            "",
            "Tier 1 Capital                                         16,420.50",
            "Aggregate Capital Market Exposure                       1,920.40",
            "Direct Capital Market Exposure                            710.25",
            "Sector Exposure (Aerospace & Defence)                      14.00",
            "Existing Issuer Exposure                                    0.00",
            "YTD IPO Allotment Utilised                                 38.50",
        ]
        y = 70
        for ln in lines:
            p.insert_text((45, y), ln, fontsize=10.5, fontname="cour")
            y += 28
        doc.save(cme_pdf)
        doc.close()

    # 2. Scanned Price Band Advertisement PDF (rasterized image-only -> forces RapidOCR)
    pba_candidates = sorted(SUB_DIR.glob("*Price_Band*.pdf")) + sorted(SUB_DIR.glob("*PriceBand*.pdf"))
    if pba_candidates:
        pba_pdf = pba_candidates[0]
    else:
        pba_pdf = SUB_DIR / "Tonbo_Scanned_PriceBand_Ad_Substitute.pdf"
        vec = pymupdf.open()
        vp = vec.new_page(width=595, height=420)
        vp.insert_text((42, 65), "PRICE BAND ADVERTISEMENT — TONBO IMAGING INDIA LIMITED", fontsize=12, fontname="helv")
        vp.insert_text((42, 115), "Price Band: Rs. 665 to Rs. 700 per Equity Share of Face Value Rs. 2 each", fontsize=11, fontname="helv")
        vp.insert_text((42, 160), "Minimum Bid Lot: 21 Equity Shares and in multiples of 21 Equity Shares thereafter", fontsize=10.5, fontname="helv")
        vp.insert_text((42, 205), "Bid/Offer Opens: October 15, 2026 | Bid/Offer Closes: October 19, 2026", fontsize=10.5, fontname="helv")
        pix = vp.get_pixmap(dpi=180)
        scan = pymupdf.open()
        sp = scan.new_page(width=595, height=420)
        sp.insert_image(sp.rect, stream=pix.tobytes("png"))
        scan.save(pba_pdf)
        vec.close()
        scan.close()

    # 3. Credit Rating Rationale PDF (RESTRICTED_LICENSE)
    rat_candidates = sorted(SUB_DIR.glob("*Rating*.pdf"))
    if rat_candidates:
        rat_pdf = rat_candidates[0]
    else:
        rat_pdf = SUB_DIR / "CRISIL_Rating_Rationale_Substitute.pdf"
        doc = pymupdf.open()
        p = doc.new_page(width=595, height=842)
        p.insert_text((45, 70), "CRISIL RATING RATIONALE — TONBO IMAGING INDIA LIMITED", fontsize=12, fontname="helv")
        p.insert_text((45, 115), "Dated: September 18, 2026", fontsize=10, fontname="helv")
        p.insert_text((45, 155), "Long-Term Rating: CRISIL BBB+/Stable (Reaffirmed)", fontsize=11, fontname="helv")
        p.insert_text((45, 195), "Notice: Proprietary CRISIL Ratings research — licensed distribution only.", fontsize=9.5, fontname="helv")
        doc.save(rat_pdf)
        doc.close()

    # 4. Sample Prior IC Note PDF (must be blocked from primary evidence)
    sample_pdf = SUB_DIR / "Prior_Sample_IC_Note_Template.pdf"
    if not sample_pdf.exists():
        doc = pymupdf.open()
        p = doc.new_page(width=595, height=842)
        p.insert_text((45, 70), "SAMPLE IC NOTE — FORMAT REFERENCE ONLY", fontsize=12, fontname="helv")
        p.insert_text((45, 115), "Revenue from Operations: 9999.99 (Do NOT ingest as primary evidence)", fontsize=10.5, fontname="helv")
        doc.save(sample_pdf)
        doc.close()

    # 5. Stale Conflicting Public Snapshot CSV (>24h TTL)
    stale_csv = SUB_DIR / "Public_Portal_Snapshot_Stale.csv"
    stale_csv.write_text(
        "field_name,period,value,unit,period_date,basis\n"
        "REVENUE_FROM_OPS,FY26,360.61,INR_Cr,2026-03-31,CONSOLIDATED\n",
        encoding="utf-8",
    )

    return {
        "policy_pdf": p3_mod.ensure_scanned_policy_fixture(),
        "cme_pdf": cme_pdf,
        "price_band_pdf": pba_pdf,
        "rating_pdf": rat_pdf,
        "sample_pdf": sample_pdf,
        "stale_csv": stale_csv,
    }


def run_stress_test() -> Dict[str, Any]:
    fixtures = ensure_substitute_fixtures()
    results: Dict[str, Any] = {"evaluated_at_utc": db_mod.utc_now_iso(), "fixtures": {k: v.name for k, v in fixtures.items()}, "checks": {}}

    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        tmp_db = tmp / "sub_test.db"
        tmp_art = tmp / "artifacts"
        tmp_crops = tmp_art / "crops"
        tmp_charts = tmp_art / "charts"
        tmp_uploads = tmp / "uploads"
        for d in (tmp_art, tmp_crops, tmp_charts, tmp_uploads):
            d.mkdir(parents=True, exist_ok=True)

        orig_get_conn = db_mod.get_conn
        orig_paths = (db_mod.DB_PATH, db_mod.ARTIFACTS_DIR, db_mod.CROPS_DIR, db_mod.UPLOAD_DIR)

        def _tmp_conn(db_path: Path | None = None) -> sqlite3.Connection:
            c = sqlite3.connect(db_path or tmp_db)
            c.row_factory = sqlite3.Row
            c.execute("PRAGMA journal_mode = WAL;")
            return c

        # Rebind module paths cleanly for isolated execution
        db_mod.DB_PATH, db_mod.ARTIFACTS_DIR, db_mod.CROPS_DIR, db_mod.UPLOAD_DIR = tmp_db, tmp_art, tmp_crops, tmp_uploads
        db_mod.get_conn = _tmp_conn
        p1_mod.DB_PATH, p1_mod.CROPS_DIR = tmp_db, tmp_crops
        p2_mod.ARTIFACTS_DIR = tmp_art
        p3_mod.ARTIFACTS_DIR, p3_mod.CROPS_DIR = tmp_art, tmp_crops
        exc_mod.ARTIFACTS_DIR = tmp_art
        chart_mod.CHARTS_DIR = tmp_charts
        api_mod.DB_PATH, api_mod.ARTIFACTS_DIR, api_mod.CROPS_DIR, api_mod.UPLOAD_DIR = tmp_db, tmp_art, tmp_crops, tmp_uploads
        api_mod.get_conn = _tmp_conn

        try:
            deal_id = "TONBO-SUB-2026"
            conn = db_mod.init_all_tables()
            db_mod.ensure_deal(conn, deal_id, "Tonbo Imaging India Ltd.", "2026-10-15", "MAINBOARD", "v1.0")

            # Ingest base Tonbo RHP + Anchor
            p1_mod.ingest_single_document(conn, deal_id, db_mod.DATA_DIR / "Tonbo_RHP_10Oct2026.pdf", version="v1.0", doc_id="SUB-RHP", verbose=False)
            p1_mod.ingest_single_document(conn, deal_id, db_mod.DATA_DIR / "Tonbo_Anchor_14Oct2026.pdf", version="v1.0", doc_id="SUB-ANC", verbose=False)

            # Baseline check before substitutes -> must be BLOCKED & M-10 = MISSING_INPUT
            base_p2 = p2_mod.run_phase2(deal_id=deal_id, version="v1.0", actor_id="stress_bot", verbose=False)
            results["checks"]["baseline_blocked"] = {
                "passed": base_p2["overall_policy"] == "BLOCKED",
                "overall_policy": base_p2["overall_policy"],
                "parity": f"{base_p2['parity_passed']}/{base_p2['parity_total']}",
            }

            # 1. Scanned Price Band Ad (RapidOCR)
            pba_res = p1_mod.ingest_single_document(conn, deal_id, fixtures["price_band_pdf"], version="v1.0", doc_id="SUB-PBA", doc_type_override="PRICE_BAND_AD", verbose=False)
            results["checks"]["scanned_price_band_ocr"] = {
                "passed": pba_res["extracted_count"] >= 2 and pba_res["uncertain_crops"] >= 1,
                "extracted_count": pba_res["extracted_count"],
                "ocr_crops": pba_res["uncertain_crops"],
            }

            # 2. AU Pillar 3 / CME PDF
            cme_res = p1_mod.ingest_single_document(conn, deal_id, fixtures["cme_pdf"], version="v1.0", doc_id="SUB-CME", doc_type_override="CME_SUMMARY", confidentiality="RESTRICTED", verbose=False)
            results["checks"]["cme_pillar3_parse"] = {
                "passed": cme_res["extracted_count"] >= 3,
                "extracted_count": cme_res["extracted_count"],
                "license_flag": cme_res["license_flag"],
            }

            # 3. Credit Rating Rationale (RESTRICTED_LICENSE)
            rat_res = p1_mod.ingest_single_document(conn, deal_id, fixtures["rating_pdf"], version="v1.0", doc_id="SUB-RAT", doc_type_override="RATING_RATIONALE", verbose=False)
            results["checks"]["rating_rationale_license"] = {
                "passed": rat_res["extracted_count"] >= 1 and rat_res["license_flag"] == "RESTRICTED_LICENSE",
                "extracted_count": rat_res["extracted_count"],
                "license_flag": rat_res["license_flag"],
            }

            # 4. Sample Note Primary-Evidence Exclusion
            smp_res = p1_mod.ingest_single_document(conn, deal_id, fixtures["sample_pdf"], version="v1.0", doc_id="SUB-SMP", doc_type_override="SAMPLE_NOTE", verbose=False)
            results["checks"]["sample_note_blocked"] = {
                "passed": smp_res["primary_evidence_allowed"] is False and smp_res["extracted_count"] == 0,
                "primary_evidence_allowed": smp_res["primary_evidence_allowed"],
                "extracted_count": smp_res["extracted_count"],
            }

            # 5. Scanned Policy OCR + Human Verification -> Unlock BLOCKED -> PASS!
            p3_mod.run_scanned_policy_ocr(conn, deal_id, "v1.0", policy_pdf=fixtures["policy_pdf"])
            conn.execute("UPDATE ocr_review_items SET validation_status='HUMAN_VERIFIED', reviewer_id='maker_dcm_01' WHERE deal_id=? AND item_id LIKE 'OCR-%'", (deal_id,))
            conn.commit()

            # 6. Stale Conflicting Public Snapshot CSV (40h old > 24h TTL)
            stale_ts = (datetime.now(timezone.utc) - timedelta(hours=40)).isoformat()
            p1_mod.ingest_single_document(conn, deal_id, fixtures["stale_csv"], version="v1.0", doc_id="SUB-STALE", doc_type_override="PUBLIC_SNAPSHOT", retrieval_ts=stale_ts, verbose=False)
            conn.close()

            # Run Phase 2 with all substitutes loaded
            sub_p2 = p2_mod.run_phase2(deal_id=deal_id, version="v1.0", actor_id="maker_dcm_01", verbose=False)
            conn = _tmp_conn()
            m10 = conn.execute("SELECT display_value FROM calculated_metrics WHERE deal_id=? AND metric_code='M-10'", (deal_id,)).fetchone()
            ex_rows = [dict(r) for r in conn.execute("SELECT * FROM exceptions WHERE deal_id=?", (deal_id,))]
            has_portal_conflict = any(e["category"] == "PORTAL_CONFLICT" for e in ex_rows)
            stale_ex = next((e for e in ex_rows if e["category"] == "STALE_SNAPSHOT"), None)
            conn.close()

            results["checks"]["policy_unlocked_to_pass"] = {
                "passed": sub_p2["overall_policy"] == "PASS" and m10 is not None and m10["display_value"] == "74.89x",
                "overall_policy": sub_p2["overall_policy"],
                "m10_floor_pe": m10["display_value"] if m10 else None,
                "parity": f"{sub_p2['parity_passed']}/{sub_p2['parity_total']}",
            }
            results["checks"]["portal_conflict_and_stale_ttl"] = {
                "passed": has_portal_conflict and stale_ex is not None,
                "portal_conflict_detected": has_portal_conflict,
                "stale_exception_id": stale_ex["exception_id"] if stale_ex else None,
            }

            # Resolve STALE_SNAPSHOT with PROCEED_WITH_STALE_WATERMARK & verify Excel + Word watermark + AUDITOR_READONLY 403
            client = TestClient(api_mod.app)
            r_wm = client.post(
                f"/api/v1/exceptions/{stale_ex['exception_id']}/resolve",
                json={
                    "selected_value": "PROCEED_WITH_STALE_WATERMARK",
                    "selected_source": "Maker Override",
                    "rationale": "Proceeding with visible Stale Watermark pending pre-IC refresh",
                },
                headers={"X-Actor-Id": "maker_dcm_01", "X-Actor-Role": "MAKER"},
            )
            sub_p2_wm = p2_mod.run_phase2(deal_id=deal_id, version="v1.0", actor_id="maker_dcm_01", verbose=False)
            sub_p3_wm = p3_mod.run_phase3(deal_id=deal_id, version="v1.0", actor_id="maker_dcm_01", use_llm=False, skip_ocr=True, reuse_narratives=True, verbose=False)

            wb_chk = openpyxl.load_workbook(sub_p2_wm["xlsx_path"])
            excel_has_wm = str(wb_chk["03_Peers"]["A1"].value or "").upper() == "STALE DATA WATERMARK"
            doc_chk = docx.Document(sub_p3_wm["docx_path"])
            word_has_wm = any("STALE" in p.text.upper() for p in doc_chk.paragraphs[:10])

            r_aud_stream = client.get("/api/v1/documents/SUB-RAT/stream", headers={"X-Actor-Role": "AUDITOR_READONLY"})
            conn = _tmp_conn()
            chain = db_mod.verify_audit_chain(conn)
            conn.close()

            results["checks"]["stale_watermark_stamped"] = {
                "passed": r_wm.status_code == 200 and excel_has_wm and word_has_wm,
                "excel_03_peers_watermarked": excel_has_wm,
                "word_ic_note_watermarked": word_has_wm,
            }
            results["checks"]["restricted_license_auditor_block"] = {
                "passed": r_aud_stream.status_code == 403,
                "http_status": r_aud_stream.status_code,
            }
            results["checks"]["audit_chain_intact"] = {
                "passed": bool(chain["intact"]),
                "events": chain["total"],
            }
        finally:
            db_mod.DB_PATH, db_mod.ARTIFACTS_DIR, db_mod.CROPS_DIR, db_mod.UPLOAD_DIR = orig_paths
            db_mod.get_conn = orig_get_conn

    all_passed = all(v["passed"] for v in results["checks"].values())
    results["all_passed"] = all_passed
    OUT_JSON.write_text(json.dumps(results, indent=2), encoding="utf-8")

    md = [
        "# AU Nirnay — Substitute Document End-to-End Stress Test (P-23)",
        "",
        f"- **Evaluated At (UTC):** `{results['evaluated_at_utc']}`",
        f"- **Overall Result:** `{'PASS' if all_passed else 'FAIL'}` ({sum(1 for v in results['checks'].values() if v['passed'])}/{len(results['checks'])} checks passed)",
        "",
        "| Check | Passed | Details |",
        "|---|---|---|",
    ]
    for k, v in results["checks"].items():
        det = ", ".join(f"{dk}={dv}" for dk, dv in v.items() if dk != "passed")
        md.append(f"| `{k}` | {'PASS' if v['passed'] else 'FAIL'} | {det} |")
    OUT_MD.write_text("\n".join(md) + "\n", encoding="utf-8")
    return results


if __name__ == "__main__":
    res = run_stress_test()
    print("=== P-23 SUBSTITUTE DOCUMENT END-TO-END STRESS TEST ===")
    for k, v in res["checks"].items():
        print(f"  [{'PASS' if v['passed'] else 'FAIL'}] {k:34s} -> {v}")
    print(f"\nOverall: {'ALL PASSED' if res['all_passed'] else 'FAILED'} | Saved: {OUT_MD}")
    sys.exit(0 if res["all_passed"] else 1)

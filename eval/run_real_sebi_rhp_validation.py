from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

REAL_RHP_DIR = ROOT / "eval" / "real_sebi_rhps"
OUT_JSON = ROOT / "eval" / "real_sebi_rhp_report.json"

TONBO_LEAK_TOKENS = ("tonbo", "57282100", "5,72,82,100", "4009.75", "8512014", "arvind kondangi")


def run_single_real_rhp(pdf_path: Path, profile: str = "MAINBOARD") -> dict:
    import backend.bank_desk as desk_mod
    import backend.chart_builder as chart_mod
    import backend.db as db_mod
    import backend.evidence_graph as eg_mod
    import backend.exception_report as exc_mod
    import backend.phase1_run as p1_mod
    import backend.phase2_engine as p2_mod
    import backend.phase3_ocr_and_ic as p3_mod

    deal_id = "REAL-" + "".join(ch for ch in pdf_path.stem.upper() if ch.isalnum())[:16]

    with tempfile.TemporaryDirectory(prefix="au_real_rhp_", ignore_cleanup_errors=True) as tmp:
        tmp_path = Path(tmp)
        tmp_db = tmp_path / "eval_real.db"
        tmp_art = tmp_path / "artifacts"
        tmp_crops = tmp_art / "crops"
        tmp_charts = tmp_art / "charts"
        for d in (tmp_art, tmp_crops, tmp_charts):
            d.mkdir(parents=True, exist_ok=True)

        orig_get_conn = db_mod.get_conn
        orig_paths = (db_mod.DB_PATH, db_mod.ARTIFACTS_DIR, db_mod.CROPS_DIR)

        def _tmp_conn(path=None):
            c = sqlite3.connect(path or tmp_db)
            c.row_factory = sqlite3.Row
            c.execute("PRAGMA journal_mode = WAL;")
            return c

        db_mod.DB_PATH, db_mod.ARTIFACTS_DIR, db_mod.CROPS_DIR = tmp_db, tmp_art, tmp_crops
        db_mod.get_conn = _tmp_conn
        p1_mod.DB_PATH, p1_mod.CROPS_DIR = tmp_db, tmp_crops
        p2_mod.ARTIFACTS_DIR = tmp_art
        p3_mod.ARTIFACTS_DIR, p3_mod.CROPS_DIR = tmp_art, tmp_crops
        exc_mod.ARTIFACTS_DIR = tmp_art
        chart_mod.CHARTS_DIR = tmp_charts

        t0 = time.perf_counter()
        summary = {
            "deal_id": deal_id,
            "file_name": pdf_path.name,
            "profile": profile,
            "provenance": "GENUINE_PUBLIC_SEBI_RHP",
            "status": "OK",
        }
        try:
            conn = db_mod.init_all_tables()
            db_mod.ensure_deal(conn, deal_id, pdf_path.stem.replace("_", " "), "2026-10-15", profile, "v1.0")
            p1_mod.ingest_single_document(conn, deal_id, pdf_path, version="v1.0", doc_id=f"{deal_id}-DOC1", verbose=False)
            conn.close()

            p2_res = p2_mod.run_phase2(deal_id, version="v1.0", actor_id="real_eval", verbose=False)
            p3_mod.run_phase3(deal_id, version="v1.0", actor_id="real_eval", use_llm=False, skip_ocr=True, reuse_narratives=False, verbose=False)

            c = _tmp_conn()
            fields = [dict(r) for r in c.execute("SELECT field_name, raw_value, unit, period, basis FROM extracted_fields WHERE deal_id=?", (deal_id,)).fetchall()]
            metrics = [dict(r) for r in c.execute("SELECT metric_code, display_value, exception_status FROM calculated_metrics WHERE deal_id=? AND version='v1.0'", (deal_id,)).fetchall()]
            peers = c.execute("SELECT COUNT(*) FROM listed_peers WHERE deal_id=?", (deal_id,)).fetchone()[0]
            waca = c.execute("SELECT COUNT(*) FROM selling_shareholders WHERE deal_id=?", (deal_id,)).fetchone()[0]
            board = c.execute("SELECT COUNT(*) FROM board_directors WHERE deal_id=?", (deal_id,)).fetchone()[0]
            c.close()

            blob = json.dumps({"fields": fields, "metrics": metrics}).lower()
            leaks = [tok for tok in TONBO_LEAK_TOKENS if tok in blob]

            units_detected = sorted({str(f.get("unit") or "UNKNOWN") for f in fields})
            detected_fiscal_periods = sorted({str(f.get("period") or "") for f in fields if str(f.get("period") or "").startswith("FY")})
            # Distinguish RHP-extractable financial metrics vs companion-doc-only metrics (Price Band / Anchor)
            companion_codes = {"M-01", "M-02", "M-09", "M-10", "M-11", "M-12", "M-13", "M-14", "M-15"}
            rhp_fin_codes = {"M-03", "M-04", "M-05", "M-06", "M-07", "M-08", "M-16", "M-17", "M-18", "M-19", "M-20", "M-21", "M-22", "M-23", "M-24", "M-25"}
            missing_metrics = [m["metric_code"] for m in metrics if m["exception_status"] in ("MISSING_INPUT", "DIV_ZERO", "NM")]
            ok_metrics = [m["metric_code"] for m in metrics if m["exception_status"] == "OK"]
            rhp_fin_ok = [c_code for c_code in ok_metrics if c_code in rhp_fin_codes]
            companion_guarded = [c_code for c_code in missing_metrics if c_code in companion_codes]
            peer_stat_row = next((f["raw_value"] for f in fields if f["field_name"] == "LISTED_PEERS_STATUS"), None)
            peers_status = "EXTRACTED" if peers > 0 else (peer_stat_row or "MISSING")

            summary.update({
                "runtime_sec": round(time.perf_counter() - t0, 2),
                "extracted_fields_count": len(fields),
                "detected_fiscal_periods": detected_fiscal_periods,
                "detected_units": units_detected,
                "units_detected": units_detected,
                "peers_extracted": peers,
                "peers_status": peers_status,
                "waca_rows_extracted": waca,
                "board_directors_extracted": board,
                "rhp_financial_metrics_ok": len(rhp_fin_ok),
                "rhp_financial_metrics_total": len(rhp_fin_codes),
                "companion_doc_guarded_metrics": companion_guarded,
                "metrics_calculated_ok": len(ok_metrics),
                "metrics_fail_closed_guarded": len(missing_metrics),
                "guarded_metric_codes": missing_metrics,
                "libreoffice_parity": f"{p2_res['parity_passed']}/{p2_res['parity_total']}",
                "cf_tie_out": p2_res.get("cf_tie_out"),
                "zero_tonbo_leak": len(leaks) == 0,
                "leak_hits": leaks,
            })
        except Exception as exc:
            summary.update({
                "status": "FAILED",
                "runtime_sec": round(time.perf_counter() - t0, 2),
                "error": f"{type(exc).__name__}: {exc}",
            })
        finally:
            db_mod.DB_PATH, db_mod.ARTIFACTS_DIR, db_mod.CROPS_DIR = orig_paths
            db_mod.get_conn = orig_get_conn

    return summary


def main() -> None:
    REAL_RHP_DIR.mkdir(parents=True, exist_ok=True)
    pdfs = sorted(REAL_RHP_DIR.glob("*.pdf"))
    if not pdfs:
        print(f"No PDFs found in {REAL_RHP_DIR}. Place 2-3 downloaded SEBI RHP PDFs there and re-run.")
        return

    results = []
    for pdf in pdfs:
        prof = "SME" if "sme" in pdf.name.lower() or "smr" in pdf.name.lower() else "MAINBOARD"
        print(f"\n>>> Running genuine public SEBI RHP: {pdf.name} ({prof}) ...")
        res = run_single_real_rhp(pdf, profile=prof)
        print(json.dumps(res, indent=2))
        results.append(res)

    report = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "total_real_rhps_tested": len(results),
        "all_zero_tonbo_leak": all(r.get("zero_tonbo_leak") for r in results if r.get("status") == "OK"),
        "results": results,
    }
    OUT_JSON.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"\nSaved genuine SEBI RHP validation report to {OUT_JSON}")


if __name__ == "__main__":
    main()

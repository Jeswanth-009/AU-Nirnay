from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path
from typing import Any, Dict, Optional

if str(Path(__file__).resolve().parent.parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.phase1_run import run_phase1
from backend.phase2_engine import run_phase2
from backend.phase3_ocr_and_ic import run_phase3


def run_full_pipeline(
    deal_id: str = "TONBO-2026",
    version: str = "v1.0",
    data_dir: Optional[Path] = None,
    run_ingest: bool = True,
    actor_id: str = "SYSTEM",
    use_llm: bool = True,
    verbose: bool = True,
) -> Dict[str, Any]:
    t0 = time.perf_counter()
    timings: Dict[str, float] = {}

    p1 = None
    if run_ingest:
        t = time.perf_counter()
        p1 = run_phase1(deal_id=deal_id, data_dir=data_dir, version=version, actor_id=actor_id, verbose=verbose)
        timings["phase1_sec"] = round(time.perf_counter() - t, 2)

    t = time.perf_counter()
    p2 = run_phase2(deal_id=deal_id, version=version, actor_id=actor_id, verbose=verbose)
    timings["phase2_sec"] = round(time.perf_counter() - t, 2)

    t = time.perf_counter()
    p3 = run_phase3(deal_id=deal_id, version=version, actor_id=actor_id, use_llm=use_llm, verbose=verbose)
    timings["phase3_sec"] = round(time.perf_counter() - t, 2)

    timings["total_sec"] = round(time.perf_counter() - t0, 2)
    if verbose:
        print(f"\n=== PIPELINE COMPLETE ({deal_id} {version}) in {timings['total_sec']}s | {timings} ===")
    return {"deal_id": deal_id, "version": version, "phase1": p1, "phase2": p2, "phase3": p3, "timings": timings}


def main() -> None:
    parser = argparse.ArgumentParser(description="Run full AU Nirnay end-to-end pipeline")
    parser.add_argument("--deal-id", default="TONBO-2026")
    parser.add_argument("--version", default="v1.0")
    parser.add_argument("--skip-ingest", action="store_true")
    parser.add_argument("--no-llm", action="store_true")
    args = parser.parse_args()
    run_full_pipeline(
        deal_id=args.deal_id,
        version=args.version,
        run_ingest=not args.skip_ingest,
        use_llm=not args.no_llm,
    )


if __name__ == "__main__":
    main()

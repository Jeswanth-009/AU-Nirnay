from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path

import pytest


@pytest.fixture(scope="session", autouse=True)
def isolate_test_database_and_artifacts(tmp_path_factory):
    """
    Runs the entire pytest suite against an isolated copy of au_nirnay.db and temp artifact dirs
    so running pytest NEVER mutates the live local TONBO-2026 workspace (profile, OCR queue, overrides).
    """
    import backend.api_server as api_mod
    import backend.chart_builder as chart_mod
    import backend.db as db_mod
    import backend.exception_report as exc_mod
    import backend.phase1_run as p1_mod
    import backend.phase2_engine as p2_mod
    import backend.phase3_ocr_and_ic as p3_mod

    tmp_root = tmp_path_factory.mktemp("au_nirnay_pytest_sandbox")
    tmp_db = tmp_root / "au_nirnay_test.db"
    tmp_art = tmp_root / "artifacts"
    tmp_crops = tmp_art / "crops"
    tmp_charts = tmp_art / "charts"
    tmp_art.mkdir(parents=True, exist_ok=True)
    tmp_crops.mkdir(parents=True, exist_ok=True)
    tmp_charts.mkdir(parents=True, exist_ok=True)

    live_db = Path(db_mod.DB_PATH)
    if live_db.exists():
        shutil.copy2(live_db, tmp_db)

    orig_get_conn = db_mod.get_conn
    orig_db_path = db_mod.DB_PATH
    orig_art_dir = db_mod.ARTIFACTS_DIR
    orig_crops_dir = db_mod.CROPS_DIR

    def _isolated_get_conn(path=None):
        conn = sqlite3.connect(path or tmp_db)
        conn.row_factory = sqlite3.Row
        return conn

    db_mod.DB_PATH = tmp_db
    db_mod.ARTIFACTS_DIR = tmp_art
    db_mod.CROPS_DIR = tmp_crops
    db_mod.get_conn = _isolated_get_conn

    for mod in (api_mod, p1_mod, p2_mod, p3_mod, exc_mod, chart_mod):
        if hasattr(mod, "DB_PATH"):
            setattr(mod, "DB_PATH", tmp_db)
        if hasattr(mod, "ARTIFACTS_DIR"):
            setattr(mod, "ARTIFACTS_DIR", tmp_art)
        if hasattr(mod, "CROPS_DIR"):
            setattr(mod, "CROPS_DIR", tmp_crops)
        if hasattr(mod, "CHARTS_DIR"):
            setattr(mod, "CHARTS_DIR", tmp_charts)
        if hasattr(mod, "get_conn"):
            setattr(mod, "get_conn", _isolated_get_conn)

    yield tmp_db

    db_mod.DB_PATH = orig_db_path
    db_mod.ARTIFACTS_DIR = orig_art_dir
    db_mod.CROPS_DIR = orig_crops_dir
    db_mod.get_conn = orig_get_conn

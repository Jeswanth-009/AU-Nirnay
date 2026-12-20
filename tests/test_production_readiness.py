from __future__ import annotations

import concurrent.futures
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import backend.db as db_mod
from backend.ops import backup_sqlite_db, restore_sqlite_db, verify_backup_integrity


def test_backup_verify_tamper_reject_and_restore(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Validates online SQLite backup, SHA-256 verification, tamper rejection, and clean restore."""
    src_db = tmp_path / "live.db"
    backup_dir = tmp_path / "backups"
    restored_db = tmp_path / "restored.db"

    def _conn(path=None):
        c = sqlite3.connect(path or src_db)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode = WAL;")
        return c

    monkeypatch.setattr(db_mod, "DB_PATH", src_db)
    monkeypatch.setattr(db_mod, "get_conn", _conn)

    conn = db_mod.init_all_tables()
    db_mod.ensure_deal(conn, "OPS-TEST-1", "Ops Test Corp", "2026-10-15", "MAINBOARD", "v1.0")
    db_mod.append_audit(conn, "OPS-TEST-1", "v1.0", "maker_01", "TEST_EVENT", "deal", "OK", "Backup test event")
    conn.close()

    meta = backup_sqlite_db(src_db, backup_dir, label="pre_deploy")
    bpath = Path(meta["backup_path"])
    assert bpath.is_file() and Path(meta["checksum_path"]).is_file()

    check_ok = verify_backup_integrity(bpath)
    assert check_ok["ok"] is True
    assert check_ok["sqlite_integrity"] == "ok"
    assert check_ok["audit_chain"]["intact"] is True

    # Restore cleanly
    res = restore_sqlite_db(bpath, restored_db)
    assert res["sqlite_integrity"] == "ok" and res["audit_chain"]["intact"] is True

    # Tamper sidecar checksum -> restore MUST refuse
    sidecar = Path(meta["checksum_path"])
    sidecar.write_text(f"{'0' * 64}  {bpath.name}\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="Refusing to restore invalid or tampered backup"):
        restore_sqlite_db(bpath, restored_db)


def test_enterprise_mode_fails_closed_on_weak_jwt_secret():
    """AU_APP_MODE=ENTERPRISE must refuse to start with a short/missing AU_JWT_SECRET."""
    env = dict(os.environ)
    env["AU_APP_MODE"] = "ENTERPRISE"
    env["AU_JWT_SECRET"] = "too-short"
    proc = subprocess.run(
        [sys.executable, "-c", "import backend.security"],
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert proc.returncode != 0
    assert "ENTERPRISE" in (proc.stderr + proc.stdout)


def test_concurrent_wal_reads_during_writes(tmp_path: Path):
    """Multiple threads reading audit_events concurrently during writes under WAL mode must succeed cleanly."""
    db_path = tmp_path / "wal_conc.db"
    conn = sqlite3.connect(db_path, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("CREATE TABLE items (id INTEGER PRIMARY KEY AUTOINCREMENT, val TEXT)")
    conn.commit()
    conn.close()

    def _write_batch(prefix: str) -> int:
        c = sqlite3.connect(db_path, timeout=10)
        for i in range(25):
            c.execute("INSERT INTO items (val) VALUES (?)", (f"{prefix}-{i}",))
        c.commit()
        c.close()
        return 25

    def _read_count(_: int) -> int:
        c = sqlite3.connect(db_path, timeout=10)
        n = c.execute("SELECT COUNT(*) FROM items").fetchone()[0]
        c.close()
        return int(n)

    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
        futs = [ex.submit(_write_batch, f"w{k}") for k in range(3)] + [ex.submit(_read_count, k) for k in range(6)]
        results = [f.result() for f in futs]

    assert sum(results[:3]) == 75
    c = sqlite3.connect(db_path)
    assert c.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 75
    c.close()


def test_dockerfile_and_ci_security_baseline():
    """Verifies Dockerfile runs non-root without baked tonbo PDFs and CI workflow exists."""
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "USER appuser" in dockerfile
    assert "COPY data/tonbo/" not in dockerfile
    assert "chmod -R 777" not in dockerfile

    ci_yml = ROOT / ".github" / "workflows" / "ci.yml"
    assert ci_yml.is_file()
    ci_txt = ci_yml.read_text(encoding="utf-8")
    assert "pytest" in ci_txt and "npm ci" in ci_txt and "npm run build" in ci_txt

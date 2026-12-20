from __future__ import annotations

import hashlib
import shutil
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict

from backend.db import verify_audit_chain


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def backup_sqlite_db(src_db: Path, backup_dir: Path, label: str = "backup") -> Dict[str, Any]:
    """Creates a WAL-safe online SQLite backup using sqlite3.Connection.backup() plus a .sha256 sidecar."""
    if not src_db.is_file():
        raise FileNotFoundError(f"Source database not found: {src_db}")
    backup_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    dest = backup_dir / f"{src_db.stem}_{label}_{ts}.db"

    src_conn = sqlite3.connect(src_db)
    dst_conn = sqlite3.connect(dest)
    try:
        src_conn.backup(dst_conn)
        dst_conn.commit()
    finally:
        dst_conn.close()
        src_conn.close()

    digest = sha256_file(dest)
    sidecar = dest.with_suffix(dest.suffix + ".sha256")
    sidecar.write_text(f"{digest}  {dest.name}\n", encoding="utf-8")
    return {
        "backup_path": str(dest),
        "checksum_path": str(sidecar),
        "sha256": digest,
        "size_bytes": dest.stat().st_size,
        "created_at_utc": ts,
    }


def verify_backup_integrity(backup_path: Path) -> Dict[str, Any]:
    """Verifies SHA-256 sidecar (if present), SQLite PRAGMA integrity_check, and audit chain integrity."""
    if not backup_path.is_file():
        raise FileNotFoundError(f"Backup file not found: {backup_path}")
    actual_sha = sha256_file(backup_path)
    sidecar = backup_path.with_suffix(backup_path.suffix + ".sha256")
    checksum_ok = True
    expected_sha = None
    if sidecar.is_file():
        expected_sha = sidecar.read_text(encoding="utf-8").strip().split()[0]
        checksum_ok = actual_sha == expected_sha

    conn = sqlite3.connect(backup_path)
    conn.row_factory = sqlite3.Row
    try:
        integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
        has_audit = conn.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='audit_events'"
        ).fetchone()[0]
        chain = verify_audit_chain(conn) if has_audit else {"intact": True, "checked": 0}
    finally:
        conn.close()

    return {
        "backup_path": str(backup_path),
        "sha256": actual_sha,
        "expected_sha256": expected_sha,
        "checksum_ok": checksum_ok,
        "sqlite_integrity": integrity,
        "audit_chain": chain,
        "ok": checksum_ok and integrity == "ok" and bool(chain.get("intact", False)),
    }


def restore_sqlite_db(backup_path: Path, dest_db: Path) -> Dict[str, Any]:
    """Verifies backup checksum & integrity before atomically replacing dest_db."""
    check = verify_backup_integrity(backup_path)
    if not check["ok"]:
        raise RuntimeError(f"Refusing to restore invalid or tampered backup: {check}")

    dest_db.parent.mkdir(parents=True, exist_ok=True)
    tmp_dest = dest_db.with_suffix(dest_db.suffix + ".restore_tmp")
    shutil.copy2(backup_path, tmp_dest)
    tmp_dest.replace(dest_db)
    return {
        "restored_to": str(dest_db),
        "sha256": check["sha256"],
        "sqlite_integrity": check["sqlite_integrity"],
        "audit_chain": check["audit_chain"],
    }

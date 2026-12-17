from __future__ import annotations

import sqlite3
from typing import Dict, List, Tuple


EXTRA_COLUMNS: Dict[str, List[Tuple[str, str]]] = {
    "documents": [
        ("source_owner", "TEXT DEFAULT 'Issuer / BRLM'"),
    ],
    "extracted_fields": [
        ("criticality", "TEXT DEFAULT 'CRITICAL'"),
    ],
    "deal_state": [
        ("paid_up_reserves_cr", "TEXT DEFAULT '19973.00'"),
        ("net_worth_cr", "TEXT DEFAULT '19626.95'"),
        ("capital_funds_cr", "TEXT DEFAULT '21708.57'"),
        ("existing_cme_sep_cr", "TEXT DEFAULT '902.71'"),
        ("existing_equity_cr", "TEXT DEFAULT '16.82'"),
        ("existing_mb_ipo_pipeline_cr", "TEXT DEFAULT '2328.84'"),
        ("expected_qib_oversub_x", "TEXT DEFAULT '25.0'"),
        ("treps_rate_pct", "TEXT DEFAULT '6.50'"),
        ("fd_7d_rate_pct", "TEXT DEFAULT '5.50'"),
        ("money_blocked_days", "INTEGER DEFAULT 3"),
        ("gmp_inr", "TEXT DEFAULT ''"),
        ("gmp_source", "TEXT DEFAULT ''"),
        ("gmp_timestamp", "TEXT DEFAULT ''"),
    ],
}


def ensure_uc2_schema_extensions(conn: sqlite3.Connection) -> List[str]:
    """Safely adds UC2 metadata and AU Treasury capital-limit columns without touching existing data."""
    added: List[str] = []
    for table, cols in EXTRA_COLUMNS.items():
        existing = {
            row[1]
            for row in conn.execute(f"PRAGMA table_info({table})").fetchall()
        }
        if not existing:
            continue
        for col_name, col_def in cols:
            if col_name not in existing:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {col_name} {col_def}")
                added.append(f"{table}.{col_name}")
    if added:
        conn.commit()
    return added

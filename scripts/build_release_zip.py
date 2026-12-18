from __future__ import annotations

import os
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT_ZIP = ROOT / "AU_Nirnay_Release_v1.0.zip"

EXCLUDE_DIRS = {
    ".git",
    "node_modules",
    "dist",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".venv",
    "venv",
    "env",
    ".idea",
    ".vscode",
    "real_sebi_rhps",
}

EXCLUDE_EXTENSIONS = {".db", ".db-wal", ".db-shm", ".sqlite", ".sqlite3", ".pyc", ".pyo", ".zip", ".log"}

RESTRICTED_TOKENS = (
    "rating rationale",
    "equity_investments",
    "capital market exposure",
    "tonbo imaging india limited.docx",
    "tonbo imaging india limited.xlsx",
)


def should_include(path: Path) -> bool:
    rel = path.relative_to(ROOT)
    parts_low = {p.lower() for p in rel.parts}
    if parts_low & EXCLUDE_DIRS:
        return False
    if path.suffix.lower() in EXCLUDE_EXTENSIONS:
        return False
    rel_str = str(rel).replace("\\", "/").lower()
    if any(tok in rel_str for tok in RESTRICTED_TOKENS):
        return False
    # Exclude raw large PDFs in data/ and duplicate working files in artifacts/ (final deliverables live in submission_pack/)
    if rel_str.startswith("data/") and path.suffix.lower() in (".pdf", ".pptx", ".xlsx", ".docx"):
        return False
    if rel_str.startswith("artifacts/"):
        return False
    return True


def main() -> None:
    if OUT_ZIP.exists():
        OUT_ZIP.unlink()

    included = 0
    with zipfile.ZipFile(OUT_ZIP, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for dirpath, dirnames, filenames in os.walk(ROOT):
            dirnames[:] = [d for d in dirnames if d.lower() not in EXCLUDE_DIRS]
            for fn in sorted(filenames):
                full = Path(dirpath) / fn
                if full.resolve() == OUT_ZIP.resolve():
                    continue
                if not should_include(full):
                    continue
                arcname = Path("AU_Nirnay") / full.relative_to(ROOT)
                zf.write(full, arcname.as_posix())
                included += 1

    size_mb = OUT_ZIP.stat().st_size / (1024 * 1024)
    print(f"Built clean release archive: {OUT_ZIP.name}")
    print(f"Files packaged: {included} | Size: {size_mb:.2f} MiB")
    if size_mb > 30.0:
        print("WARNING: Archive exceeds 30 MiB — inspect largest entries below:")
        with zipfile.ZipFile(OUT_ZIP, "r") as zf:
            top = sorted(zf.infolist(), key=lambda i: i.compress_size, reverse=True)[:10]
            for info in top:
                print(f"  {info.compress_size / (1024*1024):6.2f} MiB  {info.filename}")


if __name__ == "__main__":
    main()

# AU Nirnay — Deployment, Backup & Rollback Runbook

## 1. Required Environment Variables (`AU_APP_MODE=ENTERPRISE`)
| Variable | Requirement | Notes |
| --- | --- | --- |
| `AU_APP_MODE` | `ENTERPRISE` (prod) / `DEMO` (sandbox) | `ENTERPRISE` disables default user & sandbox seeding and fails closed on weak JWT secrets |
| `AU_JWT_SECRET` | `>= 32` random characters | Startup raises `RuntimeError` if missing or shorter than 32 chars in `ENTERPRISE` mode |
| `AU_DB_PATH` | Writable persistent volume path | e.g., `/app/data/au_nirnay.db` (SQLite WAL mode) |
| `AU_CORS_ORIGINS` | Comma-separated exact origins | Restrict to the deployed frontend domain(s) |
| `AU_MAX_UPLOAD_MB` | Optional (default `50`) | Streaming chunked upload cap |
| `OLLAMA_HOST` | Optional (`http://127.0.0.1:11434`) | Local GPU LLM/embedding endpoint; gracefully falls back when offline |

## 2. Container Security & Health Checks
- `Dockerfile` runs as non-root `USER appuser` with read-only `backend/` and `config/` permissions and writable `/app/data` and `/app/artifacts`.
- Health endpoint: `GET /api/v1/health` (returns service readiness and `app_mode`).
- Never bake `RESTRICTED_BANK_ONLY` files into Docker images; mount them at runtime only via encrypted volumes.

## 3. Online SQLite Backup & Verification
```bash
python -c "from pathlib import Path; from backend.ops import backup_sqlite_db; print(backup_sqlite_db(Path('au_nirnay.db'), Path('backups'), 'pre_release'))"
python -c "from pathlib import Path; from backend.ops import verify_backup_integrity; print(verify_backup_integrity(sorted(Path('backups').glob('*.db'))[-1]))"
```
- Backups use SQLite's online `Connection.backup()` API (safe under WAL mode) and emit a `.sha256` sidecar.
- Store off-host copies of `backups/` and `artifacts/` before every release.

## 4. Restore & Rollback Procedure
1. Stop the API process (`uvicorn`) cleanly so no writer holds the database lock.
2. Restore a verified backup (refuses to overwrite on checksum or integrity mismatch):
   ```bash
   python -c "from pathlib import Path; from backend.ops import restore_sqlite_db; print(restore_sqlite_db(Path('backups/<backup>.db'), Path('au_nirnay.db')))"
   ```
3. Redeploy the previous known-good Git commit / Docker image tag.
4. Verify `GET /api/v1/health` returns `200`, check audit chain integrity (`verify_audit_chain`), and confirm login + artifact download smoke checks pass.

## 5. CI Verification Gate
- `.github/workflows/ci.yml` runs on every push and pull request to `main`:
  - Full `pytest` suite (with LibreOffice Calc/Writer installed)
  - Frontend `npm ci && npx tsc --noEmit && npm run build`

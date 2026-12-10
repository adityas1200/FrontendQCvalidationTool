# RTB Python backend (`backend_py`)

FastAPI + PostgreSQL (AWS RDS) auth module. Does **not** replace the Deno gateway yet.

## Requirements

- Python **3.12.x** (pinned in `pyproject.toml`)
- Local tests: Postgres **18** container (`docker.io/library/postgres:18`) on a localhost port **other than 5433**

## Quick start (local)

```powershell
cd backend_py
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
```

Start test DB (example port 55432), load `db/rds` schema, stamp/run Alembic — see `tests/conftest.py`.

```powershell
$env:DATABASE_URL = "postgresql://rtb_app:rtb@127.0.0.1:55432/rtb"
$env:COOKIE_SECURE = "false"
uvicorn rtb_backend.main:app --reload --port 8100
```

Bootstrap first admin:

```powershell
$env:RTB_BOOTSTRAP_ADMIN_EMAIL = "admin@example.com"
$env:RTB_BOOTSTRAP_ADMIN_PASSWORD = "a-sufficiently-long-password"
python -m rtb_backend create-admin
```

## Migrations

```powershell
alembic upgrade head
```

Do **not** apply to staging RDS until explicitly approved.

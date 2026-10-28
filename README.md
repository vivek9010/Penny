# Penny — AI Expense Tracker

Step 1 foundation: React/TypeScript/Vite frontend, FastAPI backend, PostgreSQL configuration, SQLAlchemy models, and an initial Alembic migration.

## What works now

- Responsive overview and navigation to Transactions, Budgets, and Setup.
- Setup queries the real backend health endpoint and reports database connectivity separately.
- API documentation at http://127.0.0.1:8000/docs.
- Initial users, categories, and transactions database schema with exact decimal amounts.

This is a development scaffold. Transaction editing, authentication, CSV imports, AI, and reporting are later milestones. Dashboard figures are empty states, not connected financial analytics. Do not expose this unauthenticated scaffold publicly.

## Start with Docker (recommended)

Requirements: Node.js 22.12+ with npm or pnpm, and Docker Desktop with Compose.

1. Copy `.env.example` to `.env` in this folder and replace the example password with a long random alphanumeric password.
2. Run `docker compose up --build -d` from this folder. This starts PostgreSQL and the API, and applies migrations before serving requests.
3. In a second terminal:

```powershell
cd frontend
npm install
npm run dev
```

Open http://127.0.0.1:5173 and select Setup. API and database should both show Connected. A pnpm lockfile is supplied; for reproducible installation use `pnpm install --frozen-lockfile` followed by `pnpm dev`.

## Run the API without Docker

From `backend`, with Python 3.12+ installed:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Without DATABASE_URL, the API runs and reports `not_configured`. To use an existing PostgreSQL instance, set DATABASE_URL to `postgresql+psycopg://USER:PASSWORD@HOST:5432/DATABASE` in the backend terminal, then run `.\.venv\Scripts\python.exe -m alembic upgrade head` before starting the server. URL-encode special characters in connection credentials. The local API does not automatically read the root `.env`; Compose does.

## Checks

```powershell
# frontend
pnpm build
# backend, with dependencies installed
python -m compileall app migrations
# SQL generation check without connecting to PostgreSQL (DATABASE_URL required)
python -m alembic upgrade head --sql
```

`GET /api/health` checks service liveness and database connectivity; a connected database does not by itself confirm that migrations are applied. No transaction endpoints exist yet. Per-user access enforcement and category ownership validation must be implemented before exposing transaction operations.

## Next milestone

Add account records, a local development user strategy, validated transaction endpoints, an expense form, and a persistent transaction list. Then verify exact totals, edits, deletion, and persistence after refresh. Authentication is required before any multi-user/public deployment.

## Development choices

The initial interface uses plain CSS to keep setup small; Tailwind and Recharts can be introduced when reusable UI and reporting need them. INR is the initial schema default, not a currency conversion feature. Font loading falls back to system sans-serif when Google Fonts is unavailable.

## Verification status

See VERIFICATION.md for checks performed in the development environment and remaining limitations.

# Penny Expense Tracker

A working local full-stack expense tracker with PostgreSQL persistence, workspace permissions, budgets, charts, CSV imports/exports, and Groq GPT-OSS 120B category suggestions.

## Start the app

1. Start Docker Desktop.
2. Double-click `Start-Penny.cmd`, or run `docker compose up --build -d` from `D:\expense-tracker`.
3. Open http://127.0.0.1:8080.
4. Create an account (10+ character password). Existing accounts and workspaces are preserved; no passwords have been reset.

There is no default shared login. Registration creates your personal workspace and standard categories atomically. Previously created workspaces with no categories remain unchanged; add categories in Settings.

The app now runs entirely through Docker: web (8080), API (8000), PostgreSQL (internal). No separate Python or Node startup is needed. For frontend development, `cd frontend` then `corepack pnpm dev` serves port 5173 against the API.

## Everyday workflow

- Add expense: enter a merchant. With automatic suggestions enabled, leaving that field requests a Groq category. Add a description and click Suggest with AI for more context. Review the suggestion and save. Turn automatic suggestions off to enter records without sending data to Groq.
- Income, expenses, refunds and transfers are distinct. Refunds reduce net spending; transfers do not count as spending or income. There is no bank-account balance/reconciliation module.
- The currency selector keeps INR, USD, EUR and GBP reports separate. No exchange-rate conversion is performed.
- Edit/delete records in Transactions. Search by merchant/description and filter by category and month. Lists are paginated.
- Choose Remember this category to create an exact merchant rule, scoped to the workspace. Rules do not consume AI quota.
- Budgets are per category, month and currency. Saving the same combination updates the budget.
- CSV imports support up to 500 rows / 1 MB with exact headers: `date,merchant,amount`; optional `currency,kind,description,category`. Download a blank template in Import. Dates use YYYY-MM-DD and amounts are positive decimals with no more than two decimal places. Existing category names must match ignoring case. Preview and correct errors before confirming. Similar existing transactions are flagged; exact repeated imports are always skipped. Repeated identical rows within a file are preserved using an occurrence index. Imported uncategorized rows can be edited and categorized with AI individually; imports do not send entire statements to Groq.
- Export downloads the selected month and currency, with spreadsheet-formula injection protection. Export does not apply the transaction search/category filter.
- Create a household/business workspace in Workspace. Owners/admins can create email-bound invitation codes for members/viewers. Share the code yourself; Penny sends no emails. Codes expire in 7 days and can be accepted once by the matching signed-in email.
- Viewers cannot modify categories, transactions, budgets or request AI. Members can edit financial records. Owners/admins can invite.

## Groq configuration and privacy

Root `.env` contains `POSTGRES_PASSWORD`, `JWT_SECRET`, `GROQ_API_KEY`, and `GROQ_MODEL=openai/gpt-oss-120b`. JWT_SECRET must be at least 32 characters. Keep this file private; Git ignores it.

The backend calls Groq with a strict JSON schema and validates the returned category against this workspace. The API key never enters the frontend. Only merchant and description (limited to 500 characters each, long digit sequences redacted) plus category names are sent; amounts, emails, workspace IDs and full CSVs are not. This is data minimization, not a guarantee that all personal details in a description can be detected. Avoid entering sensitive information in AI-bound descriptions.

GPT-OSS 120B was chosen for structured text classification quality on Groq. It is a recommended default, not a proven winner against every model. Synthetic live classification was verified; representative accuracy evaluation is still required for your data. Groq free-tier quotas apply; model context capacity does not override them. Stay on the Free plan to avoid paid usage. Penny cannot inspect or enforce your provider billing plan.

Requests use low reasoning effort, at most 512 completion tokens, a 25-second provider timeout, and server-side throttling. Provider failures do not erase transactions; you may save uncategorized and retry later. No paid provider fallback is configured. After changing `.env`, run `docker compose up -d --force-recreate api`.

## Persistence, backups and source control

Existing data was preserved. Migration 0004 adds budgets, merchant rules, revocable login sessions, transaction category provenance and import keys. Earlier migrations were not rewritten.

The pre-product database backup is `work/penny-pre-product.dump`. The earlier `penny_before_workspace.sql` remains untouched. Neither is committed. Do not restore an older backup over current data without a separate recovery plan.

Create a new backup without PowerShell binary redirection:

```powershell
docker compose exec -T db pg_dump -U penny -d penny -Fc -f /tmp/penny-backup.dump
docker compose cp db:/tmp/penny-backup.dump ./work/penny-backup.dump
```

`docker compose down` stops services while preserving the database volume. Never add `-v` unless intentionally destroying the database.

## Verification

`backend/tests/integration.py` creates a uniquely named disposable PostgreSQL test database, applies the full migration history, runs real HTTP tests and removes only that database. Run after building the API:

```powershell
docker compose exec -T api python tests/integration.py
```

One synthetic Groq request is included and consumes free-tier quota. The tests cover registration/login/logout, workspace isolation, viewer restrictions, category ownership, exact monetary totals, invalid amounts, transfers/refunds, separate currencies, budgets, merchant rules, CSV duplicates/errors, exports, invitation acceptance and cross-origin rejection.

Frontend build: `corepack pnpm --dir frontend build`.

## Scope and deployment limits

This is a local MVP, not an audited public financial service. Cookie sessions are HttpOnly and SameSite=Strict, expire after 12 hours, and are revoked on logout. Passwords use Argon2. Write requests require an allowed Origin (when supplied) and a custom protection header. All financial endpoints enforce workspace membership server-side, and PostgreSQL additionally enforces category/workspace consistency.

Before public deployment: configure HTTPS and COOKIE_SECURE=true, set ALLOWED_ORIGINS for the deployed frontend, add email verification/password recovery, shared rate limiting for multi-process deployment, durable audit logs, invitation/member revocation UI, scheduled backup/restore exercises, and a security review. The current rate limiter is in-process. Services are bound to localhost. AI access is serialized per API process to reduce bursts.

Not included: receipt OCR, direct bank connections, mobile native app, multi-currency conversion, recurring transaction scheduling, or financial advice chatbot. Core tracking, categorization and charts are functional.

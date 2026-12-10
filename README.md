# Penny Expense Tracker

A full-stack expense tracker with Firebase Cloud Firestore persistence, workspace permissions, budgets, charts, CSV imports/exports, and optional Groq category suggestions.

## Start the app

1. Start Docker Desktop.
2. Keep the Firebase Admin service-account JSON outside the repository and set `FIREBASE_ADMIN_KEY_PATH` in the ignored `.env` file. Then double-click `Start-Penny.cmd`, or run `docker compose up --build -d` from `D:\expense-tracker`.
3. Open http://127.0.0.1:8080.
4. Create a new account (10+ character password). Firestore was reset at the user's request; no old Firebase accounts or financial records remain there.

New signups require email verification before Penny creates the user and personal workspace. The Netlify-hosted auth flow sends one-time codes; local Docker auth still uses the FastAPI development flow and Mailpit setup described below. For local email delivery, Compose runs Mailpit as a local-only email catcher at http://127.0.0.1:8025; messages are not delivered to real mailboxes. `APP_BASE_URL` must match the address users open. Restart the API with `docker compose up -d --force-recreate api` after changing `.env`.

There is no default shared login. Registration creates your personal workspace and standard categories atomically. Previously created workspaces with no categories remain unchanged; add categories in Settings.

## Netlify email verification and recovery

The Netlify API sends one-time signup and password-reset codes through SMTP. For the current Gmail sender, configure `SMTP_HOST=smtp.gmail.com`, `SMTP_PORT=465`, `SMTP_SECURE=true`, `SMTP_USERNAME=penny.expense@gmail.com`, `SMTP_PASSWORD` as a Google App Password, and `PENNY_FROM_EMAIL=Penny <penny.expense@gmail.com>`. In Netlify, store the password as a secret scoped to Functions and Production. Keep all mail credentials out of Git and frontend variables. New signups are only written to Firestore after the email code is verified; codes expire after 10 minutes and have resend/attempt limits.

Deploys also need the existing `FIREBASE_SERVICE_ACCOUNT_JSON` and `JWT_SECRET` function secrets. After adding or changing function secrets, redeploy the production branch from Netlify.

The app runs through Docker: web (8080) and FastAPI (8000). All active app reads and writes use Firestore in project `expense-tracker-dbf30`; PostgreSQL is not on the default startup path. Its old local volume is preserved as an optional rollback copy and can be started with `docker compose --profile legacy-db up -d db`. For frontend development, `cd frontend` then `corepack pnpm dev` serves port 5173 against the API.

The original PostgreSQL snapshot remains in the stopped local rollback volume. Firestore's 14 collection names are preserved with reserved marker documents, which the app ignores. The current showcase setup has a personal workspace plus `Home & Household` and `Freelance Studio`, with 48 clearly labeled demo transactions and 10 December budgets. Firebase client rules deny direct access; only the API's Admin SDK accesses user data, with workspace authorization enforced by the API.

Firestore's Spark quotas are limited. The compatibility query layer may read a whole collection on a cold query; a five-second server cache reduces repeat reads and clears on API writes. Check Firestore Usage before increasing traffic or data volume.

## Everyday workflow

- Add expense: enter a merchant. With automatic suggestions enabled, leaving that field requests a Groq category. Add a description and click Suggest with AI for more context. Review the suggestion and save. Turn automatic suggestions off to enter records without sending data to Groq.
- In Receipts, choose Scan with camera or Upload a receipt to extract a draft transaction from a JPEG, PNG or WebP image up to 20 MB. Penny resizes and compresses the selected image locally into a JPEG under 1.35 MB before sending it; its original metadata is not included. Camera access is requested only after you select that option. The image is sent to Groq's `qwen/qwen3.8-27b` only after you click Extract. Penny processes it in memory and does not store the image; review and correct the merchant, date, amount, currency and category before confirming the transaction. After saving, Penny opens Transactions using the saved record's month and currency so the new item is visible. Provider free-tier limits apply. Do not upload receipts containing information you do not want sent to Groq.
- Income, expenses, refunds and transfers are distinct. Refunds reduce net spending; transfers do not count as spending or income. There is no bank-account balance/reconciliation module.
- The currency selector keeps INR, USD, EUR and GBP reports separate. No exchange-rate conversion is performed.
- Edit/delete records in Transactions. Search by merchant/description and filter by category and month. Lists are paginated.
- Choose Remember this category to create an exact merchant rule, scoped to the workspace. Rules do not consume AI quota.
- Budgets are per category, month and currency. Saving the same combination updates the budget.
- Recurring schedules support weekly and monthly income or expense entries, optional categories and end dates. Penny does not post them automatically: open Recurring and choose Record due transactions. Each saved occurrence uses its scheduled date. Monthly schedules stay anchored to the original day (for example, a 31st schedule uses the last day of shorter months). You can pause or delete a schedule; transactions already recorded remain in the ledger.
- CSV imports support up to 500 rows / 1 MB with exact headers: `date,merchant,amount`; optional `currency,kind,description,category`. Download a blank template in Import. Dates use YYYY-MM-DD and amounts are positive decimals with no more than two decimal places. Existing category names must match ignoring case. Preview and correct errors before confirming. Similar existing transactions are flagged; exact repeated imports are always skipped. Repeated identical rows within a file are preserved using an occurrence index. Imported uncategorized rows can be edited and categorized with AI individually; imports do not send entire statements to Groq.
- Export downloads the selected month and currency, with spreadsheet-formula injection protection. Export does not apply the transaction search/category filter.
- Ask Penny opens from the top bar as a read-only assistant for spending, category and budget questions. It uses only selected-month/current-and-prior-month aggregate data for the active workspace and currency; it never receives raw transaction rows or has tools to change records. Text and the bounded conversation history go to Groq when you send a question. Voice recording is optional, starts only when you tap the microphone, stops after 60 seconds, and is sent to Groq Whisper for transcription; Penny does not store the audio. The transcript is placed in the composer for your review before you send it as a question. Free-tier limits apply.
- Analytics shows all-time expenses by category in a pie chart, expenses by month for the last 12 months, and the top expense merchants. It is scoped to the selected workspace and currency; currencies are not combined or converted. Income, refunds and transfers are summarized separately from the category expense chart.
- Create a household/business workspace in Workspace. Owners/admins can create email-bound invitation codes for members/viewers. Share the code yourself; Penny sends no emails. Codes expire in 7 days and can be accepted once by the matching signed-in email.
- In Workspace, owners/admins can review outstanding invitation codes, revoke pending invitations, and remove members. Owners cannot be removed; admins cannot remove owners or other admins. To change an administrator's access, the workspace owner must do it (role changes are not currently supported).
- Viewers cannot modify categories, transactions, budgets or request AI. Members can edit financial records. Owners/admins can invite.

## Groq configuration and privacy

Root `.env` contains `POSTGRES_PASSWORD`, `JWT_SECRET`, `GROQ_API_KEY`, and `GROQ_MODEL=openai/gpt-oss-120b`. JWT_SECRET must be at least 32 characters. Keep this file private; Git ignores it.

The backend calls Groq with a strict JSON schema and validates the returned category against this workspace. The API key never enters the frontend. Only merchant and description (limited to 500 characters each, long digit sequences redacted) plus category names are sent; amounts, emails, workspace IDs and full CSVs are not. This is data minimization, not a guarantee that all personal details in a description can be detected. Avoid entering sensitive information in AI-bound descriptions.

GPT-OSS 120B was chosen for structured text classification quality on Groq. It is a recommended default, not a proven winner against every model. Receipt extraction uses Qwen 3.8 27B because it accepts image input and JSON output. Synthetic live classification was verified; representative accuracy evaluation is still required for your data. Groq free-tier quotas apply; model context capacity does not override them. Stay on the Free plan to avoid paid usage. Penny cannot inspect or enforce your provider billing plan.

Requests use low reasoning effort, at most 512 completion tokens, a 25-second provider timeout, and server-side throttling. Provider failures do not erase transactions; you may save uncategorized and retry later. No paid provider fallback is configured. After changing `.env`, run `docker compose up -d --force-recreate api`.

## Persistence, backups and source control

Existing data was preserved. Migration 0004 adds budgets, merchant rules, revocable login sessions, transaction category provenance and import keys. Migration 0005 adds recurring schedules. Migration 0006 removes an end-date constraint that blocked completed schedules from advancing their cursor. Migration 0007 added account-token storage and a verification timestamp; registration now signs users in immediately, and the field remains for compatibility with migrated rows. Migration 0008 adds per-user category favorites. Earlier migrations were not rewritten. Backups taken before these migrations are available at `work/penny-before-recurring-20261028.dump`, `work/penny-before-0006-20261028.dump`, `work/penny-before-0007-20261028.dump`, and `work/penny-before-0008-20261028.dump`.

New workspaces receive starter categories for their selected type (personal, household, or business); existing workspaces and their categories are left untouched. Users can favorite categories privately. Natural-language transaction search sends the search phrase and workspace category names to Groq, then applies the returned structured filters against Penny's database. Spending alerts compare recent expenses with the median for the same category over the previous 180 days; at least three historical entries are required, and alerts are statistical prompts rather than fraud findings.

The pre-product database backup is `work/penny-pre-product.dump`. The earlier `penny_before_workspace.sql` remains untouched. Neither is committed. Do not restore an older backup over current data without a separate recovery plan.

The old PostgreSQL volume is only a point-in-time rollback copy. New Firestore writes are not mirrored back to it. Do not run `docker compose down -v`; that would delete this local copy.

## Verification

The PostgreSQL integration harness predates the Firestore switch and is not a valid Firestore integration test. The live smoke check exercised registration, login, workspace/category reads, a transaction write, and a summary read; it removed its temporary Firestore records afterward. Frontend build: `corepack pnpm --dir frontend build`.

Receipt response normalization checks (no image upload or provider request):

```powershell
docker compose run --rm --no-deps -w /app -e PYTHONPATH=/app api python tests/test_receipt_parser.py
```

## Scope and deployment limits

This is a local MVP, not an audited public financial service. Cookie sessions are HttpOnly and SameSite=Strict, expire after 12 hours, and are revoked on logout. Passwords use Argon2. Write requests require an allowed Origin (when supplied) and a custom protection header. Financial endpoints enforce workspace membership and category ownership in the API; Firestore does not provide PostgreSQL-style foreign-key constraints.

Before public deployment: configure HTTPS and COOKIE_SECURE=true, set ALLOWED_ORIGINS for the deployed frontend, configure real email delivery for password recovery, shared rate limiting for multi-process deployment, durable audit logs, scheduled backup/restore exercises, and a security review. The current rate limiter is in-process. Services are bound to localhost. AI access is serialized per API process to reduce bursts.

Not included: direct bank connections, a native mobile app, multi-currency conversion, or a financial advice chatbot. Receipt scanning depends on browser camera support/permission or a user-selected image upload. Core tracking, categorization and charts are functional.


### Chart rendering

Overview, Analytics, and budget charts use authenticated FastAPI requests to render Matplotlib PNG images. Charts follow the selected theme and expose exact amounts in expandable data lists. The renderer does not persist submitted chart data; responses use Cache-Control: no-store. Run chart smoke tests with `docker compose exec api python -m unittest discover -s tests -p test_charts.py`.

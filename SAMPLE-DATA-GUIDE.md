# Penny CSV test data

Four synthetic CSVs are available in `sample-data/`. Each file contains 164 transactions dated January 1 through October 28, 2026, and is tailored to one workspace’s category list. Every merchant starts with `TEST -`; these are fictional records.

| File | Import into workspace | Rows |
|---|---|---:|
| `sample-data/business-shop-2026-01-to-2026-10-28.csv` | `shop` (Business) | 164 |
| `sample-data/business-shop-2-2026-01-to-2026-10-28.csv` | `shop 2` (Business) | 164 |
| `sample-data/household-house-2026-01-to-2026-10-28.csv` | `house` (Household) | 164 |
| `sample-data/personal-2026-01-to-2026-10-28.csv` | `Personal` (Personal) | 164 |

## Import steps

1. In Penny, select the matching workspace from the workspace selector.
2. Open **Transactions → Import CSV**.
3. Choose only that workspace’s CSV and click **Preview import**.
4. Review the preview, then click **Confirm import**.
5. Set the dashboard month to `2026-10` to inspect October, or select another month to inspect its data.

Import each file into its matching workspace. The categories have been matched to those workspaces. These files contain 164 rows each, below the importer’s 500-row limit. Re-importing the same file should skip already imported rows.

## Coverage

- Full monthly date coverage from January through October 28, 2026.
- INR, USD, and EUR transactions, so currency summaries can be exercised.
- Expenses, income, refunds, and transfers.
- Repeated merchants and recurring-like transactions for search, category rules, and duplicate review.
- Two intentionally repeated same-day merchant/amount pairs per file to exercise possible duplicate alerts.
- A few blank category cells for AI or manual category suggestions.
- Large and unusual month-end expenses to exercise spending anomaly alerts and budget suggestions.
- Descriptions suitable for natural-language transaction search, plus varied values for category summaries, charts, and spending trends.

All rows are synthetic. Importing changes the selected workspace ledger. To undo the sample import, use the app’s transaction deletion controls or delete the imported test rows individually; do not import these into a workspace with important records unless you want the sample transactions there.

## Existing October sample

The earlier `sample-test-transactions.csv` remains available as a smaller 23-row October-only sample for a quick import check. Use the four files above for the full-year-to-date dataset.

## Features these CSVs cannot exercise

Receipt camera/upload and OCR, recurring schedule creation, workspace invitations, and voice capture have their own flows and are not created by CSV import. The CSVs also provide examples for testing AI features; they do not automatically invoke Groq. AI suggestions require an explicit action and available Groq API configuration/quota.

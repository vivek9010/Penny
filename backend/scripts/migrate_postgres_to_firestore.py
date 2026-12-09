"""Copy the local Penny PostgreSQL tables into Firestore collections.

The source database is read only. Documents are written with their relational
primary keys as Firestore document IDs; composite keys are URL-safe encoded.
Run with GOOGLE_APPLICATION_CREDENTIALS pointing at an authorized service
account key. No credential is read from or written into the repository.
"""

from __future__ import annotations

import argparse
import base64
import json
import subprocess
from decimal import Decimal
from urllib.parse import quote

from google.auth.transport.requests import AuthorizedSession
from google.oauth2 import service_account


PROJECT_ID = "expense-tracker-dbf30"
DATABASE_ID = "(default)"
TABLES = (
    "users",
    "workspaces",
    "workspace_memberships",
    "workspace_invitations",
    "categories",
    "category_favorites",
    "transactions",
    "budgets",
    "merchant_rules",
    "login_sessions",
    "account_tokens",
    "recurring_transactions",
    "client_state",
    "alembic_version",
)
PRIMARY_KEYS = {
    "category_favorites": ("user_id", "workspace_id", "category_id"),
    "client_state": ("user_id", "scope"),
    "alembic_version": ("version_num",),
}
COMMIT_LIMIT = 400


def psql(sql: str) -> list[str]:
    result = subprocess.run(
        [
            "docker",
            "compose",
            "exec",
            "-T",
            "db",
            "psql",
            "-U",
            "penny",
            "-d",
            "penny",
            "-X",
            "-q",
            "-A",
            "-t",
            "-c",
            sql,
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    return [line for line in result.stdout.splitlines() if line]


def document_id(table: str, row: dict) -> str:
    keys = PRIMARY_KEYS.get(table, ("id",))
    if len(keys) == 1:
        return str(row[keys[0]])
    joined = "\0".join(str(row[key]) for key in keys).encode("utf-8")
    return base64.urlsafe_b64encode(joined).decode("ascii").rstrip("=")


def timestamp_value(value: str) -> str:
    normalized = value.replace(" ", "T", 1)
    if normalized.endswith("+00:00"):
        normalized = normalized[:-6] + "Z"
    elif normalized.endswith("+00"):
        normalized = normalized[:-3] + "Z"
    elif not (normalized.endswith("Z") or "+" in normalized[10:] or "-" in normalized[10:]):
        normalized += "Z"
    return normalized


def firestore_value(value, data_type: str):
    if value is None:
        return {"nullValue": "NULL_VALUE"}
    if data_type in ("timestamp with time zone", "timestamp without time zone"):
        return {"timestampValue": timestamp_value(str(value))}
    if data_type == "boolean":
        return {"booleanValue": bool(value)}
    if data_type in ("smallint", "integer", "bigint"):
        return {"integerValue": str(int(value))}
    if data_type in ("numeric", "decimal", "real", "double precision"):
        return {"doubleValue": float(value)}
    return {"stringValue": str(value)}


def source_rows(table: str) -> tuple[dict[str, str], list[dict]]:
    column_lines = psql(
        "SELECT column_name || chr(9) || data_type "
        "FROM information_schema.columns "
        f"WHERE table_schema='public' AND table_name='{table}' "
        "ORDER BY ordinal_position"
    )
    columns = dict(line.split("\t", 1) for line in column_lines)
    if not columns:
        raise RuntimeError(f"Source table public.{table} was not found")
    primary_key = PRIMARY_KEYS.get(table, ("id",))
    order_by = ", ".join('"' + key + '"' for key in primary_key)
    raw_rows = psql(
        f'SELECT row_to_json(source_row)::text FROM '
        f'(SELECT * FROM public."{table}" ORDER BY {order_by}) AS source_row'
    )
    rows = [json.loads(line, parse_float=Decimal, parse_int=int) for line in raw_rows]
    return columns, rows


def encode_document(table: str, columns: dict[str, str], row: dict) -> dict:
    fields = {
        name: firestore_value(value, columns[name])
        for name, value in row.items()
    }
    # Firestore has no decimal type. Keep the regular numeric amount for the
    # UI and an integer minor-unit value for exact currency arithmetic.
    amount = row.get("amount")
    if isinstance(amount, Decimal):
        fields["_amount_minor"] = {"integerValue": str(int(amount * 100))}
    name = (
        f"projects/{PROJECT_ID}/databases/{DATABASE_ID}/documents/"
        f"{table}/{quote(document_id(table, row), safe='-_.~') }"
    )
    return {"update": {"name": name, "fields": fields}}


def list_collections(session: AuthorizedSession) -> list[str]:
    url = (
        f"https://firestore.googleapis.com/v1/projects/{PROJECT_ID}/"
        f"databases/{DATABASE_ID}/documents:listCollectionIds"
    )
    response = session.post(url, json={"pageSize": 100}, timeout=30)
    response.raise_for_status()
    return response.json().get("collectionIds", [])


def commit(session: AuthorizedSession, writes: list[dict]) -> None:
    url = (
        f"https://firestore.googleapis.com/v1/projects/{PROJECT_ID}/"
        f"databases/{DATABASE_ID}/documents:commit"
    )
    for start in range(0, len(writes), COMMIT_LIMIT):
        response = session.post(
            url,
            json={"writes": writes[start : start + COMMIT_LIMIT]},
            timeout=60,
        )
        if not response.ok:
            message = response.json().get("error", {}).get("message", "write failed")
            raise RuntimeError(
                f"Firestore batch {start // COMMIT_LIMIT + 1} failed "
                f"(HTTP {response.status_code}): {message[:300]}"
            )


def collection_count(session: AuthorizedSession, collection: str) -> int:
    url = (
        f"https://firestore.googleapis.com/v1/projects/{PROJECT_ID}/"
        f"databases/{DATABASE_ID}/documents/{quote(collection, safe='-_.~')}"
    )
    total = 0
    token = None
    while True:
        params = {"pageSize": 1000}
        if token:
            params["pageToken"] = token
        response = session.get(url, params=params, timeout=30)
        response.raise_for_status()
        body = response.json()
        total += len(body.get("documents", []))
        token = body.get("nextPageToken")
        if not token:
            break
    return total


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true", help="Read source counts without writing")
    parser.add_argument("--resume", action="store_true", help="Allow idempotent overwrites after a partial run")
    args = parser.parse_args()

    credentials_path = __import__("os").environ.get("GOOGLE_APPLICATION_CREDENTIALS")
    if not credentials_path:
        raise SystemExit("Set GOOGLE_APPLICATION_CREDENTIALS to the service account key path")
    credentials = service_account.Credentials.from_service_account_file(
        credentials_path,
        scopes=["https://www.googleapis.com/auth/cloud-platform"],
    )
    session = AuthorizedSession(credentials)

    existing = list_collections(session)
    if existing and not args.resume:
        raise SystemExit(
            "Firestore is not empty; refusing to overwrite existing collections. "
            "Inspect the destination or rerun with --resume."
        )

    all_writes: list[dict] = []
    source_counts: dict[str, int] = {}
    for table in TABLES:
        columns, rows = source_rows(table)
        source_counts[table] = len(rows)
        if rows:
            all_writes.extend(encode_document(table, columns, row) for row in rows)
        else:
            # Firestore doesn't retain empty collections, so a small marker
            # makes an empty source table visible and can be ignored by apps.
            marker = (
                f"projects/{PROJECT_ID}/databases/{DATABASE_ID}/documents/"
                f"{table}/empty-table-marker"
            )
            all_writes.append(
                {"update": {"name": marker, "fields": {"_collection_marker": {"booleanValue": True}}}}
            )

    print("Source table row counts:")
    for table, count in source_counts.items():
        print(f"  {table}: {count}")
    print(f"Firestore writes planned: {len(all_writes)}")
    if args.dry_run:
        return

    commit(session, all_writes)
    print("Destination document counts (empty-table markers excluded):")
    for table, count in source_counts.items():
        destination_count = collection_count(session, table)
        expected = max(count, 1)
        if destination_count != expected:
            raise RuntimeError(
                f"Verification failed for {table}: expected {expected} Firestore docs, "
                f"received {destination_count}"
            )
        print(f"  {table}: {count} source rows, {destination_count} Firestore docs")
    print("Migration verified. The PostgreSQL source was not modified.")


if __name__ == "__main__":
    main()

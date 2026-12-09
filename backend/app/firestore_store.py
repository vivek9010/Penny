"""Small SQLAlchemy-compatible unit of work backed by Firestore collections.

It keeps Penny's existing business rules and SQLAlchemy expression statements
while moving persistence to Firestore. Queries are filtered in the API process;
Firestore collection reads are cached for the lifetime of a request session.
"""

from __future__ import annotations

import base64
import copy
import os
import re
import statistics
import threading
import time
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any

import firebase_admin
from firebase_admin import credentials, firestore
from google.api_core.exceptions import GoogleAPICallError
from sqlalchemy.sql.elements import (
    BinaryExpression,
    BindParameter,
    BooleanClauseList,
    Grouping,
    Label,
    UnaryExpression,
)


_CLIENT = None
_COLLECTION_CACHE = {}
_COLLECTION_CACHE_LOCK = threading.RLock()
_COLLECTION_CACHE_TTL_SECONDS = 5


def get_firestore_client():
    global _CLIENT
    if _CLIENT is not None:
        return _CLIENT
    if not firebase_admin._apps:
        project_id = os.getenv("FIREBASE_PROJECT_ID", "expense-tracker-dbf30")
        key_path = os.getenv("GOOGLE_APPLICATION_CREDENTIALS")
        credential = credentials.Certificate(key_path) if key_path else credentials.ApplicationDefault()
        firebase_admin.initialize_app(credential, {"projectId": project_id})
    _CLIENT = firestore.client()
    return _CLIENT


def _all_models():
    from .database import Base

    return [mapper.class_ for mapper in Base.registry.mappers]


def _model_for_table(table):
    name = getattr(table, "name", None)
    for model in _all_models():
        if model.__table__.name == name:
            return model
    return None


def _primary_key(model):
    return tuple(column.name for column in model.__table__.primary_key.columns)


def _doc_id(model, obj_or_values):
    keys = _primary_key(model)
    values = [getattr(obj_or_values, key) if not isinstance(obj_or_values, dict) else obj_or_values[key] for key in keys]
    if len(values) == 1:
        return str(values[0])
    raw = "\0".join(str(value) for value in values).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _default_value(column):
    if column.default is not None:
        value = column.default.arg
        if callable(value):
            try:
                return value()
            except TypeError as no_argument_error:
                try:
                    return value(None)
                except TypeError:
                    raise no_argument_error
        return copy.deepcopy(value)
    if column.server_default is not None:
        value = str(column.server_default.arg).strip().lower()
        if "now()" in value or "current_timestamp" in value:
            return datetime.now(timezone.utc)
        if value in ("true", "'true'"):
            return True
        if value in ("false", "'false'"):
            return False
        if value.startswith("'") and value.endswith("'"):
            return value[1:-1]
    return None


def _plain_value(value):
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(key): _plain_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain_value(item) for item in value]
    return value


def _decode_value(column, value, data):
    if value is None:
        return None
    try:
        python_type = column.type.python_type
    except (AttributeError, NotImplementedError):
        python_type = None
    if python_type is uuid.UUID:
        return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))
    if python_type is Decimal:
        minor = data.get("_amount_minor") if column.name == "amount" else None
        if minor is not None:
            return Decimal(int(minor)) / Decimal(100)
        return value if isinstance(value, Decimal) else Decimal(str(value))
    if python_type is date and not isinstance(value, datetime):
        return value if isinstance(value, date) else date.fromisoformat(str(value))
    if python_type is datetime:
        if isinstance(value, datetime):
            return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    if python_type is bool:
        return bool(value)
    if python_type is int:
        return int(value)
    if python_type is float:
        return float(value)
    return value


def _obj_values(obj):
    values = {}
    for column in obj.__table__.columns:
        if column.name not in obj.__dict__:
            default = _default_value(column)
            if default is not None:
                setattr(obj, column.name, default)
        value = getattr(obj, column.name, None)
        values[column.name] = _plain_value(value)
    if isinstance(getattr(obj, "amount", None), Decimal):
        values["_amount_minor"] = int(obj.amount * 100)
    return values


def _snapshot(obj):
    return {column.name: copy.deepcopy(getattr(obj, column.name, None)) for column in obj.__table__.columns}


class ScalarResult:
    def __init__(self, values):
        self._values = list(values)

    def all(self):
        return list(self._values)

    def first(self):
        return self._values[0] if self._values else None

    def __iter__(self):
        return iter(self._values)


class Result:
    def __init__(self, rows=(), rowcount=0):
        self._rows = list(rows)
        self.rowcount = rowcount

    def all(self):
        return list(self._rows)

    def first(self):
        return self._rows[0] if self._rows else None

    def scalars(self):
        return ScalarResult([row[0] if isinstance(row, tuple) else row for row in self._rows])


class LegacyQuery:
    def __init__(self, session, model):
        self.session = session
        self.model = model
        self.criteria = []

    def filter(self, *criteria):
        self.criteria.extend(criteria)
        return self

    def delete(self, synchronize_session=False):
        return self.session._delete_matching(self.model, self.criteria)


class FirestoreSession:
    def __init__(self, client=None):
        self.client = client or get_firestore_client()
        self._cache = {}
        self._snapshots = {}
        self._pending = {}
        self._deleted = {}
        self._loaded_tables = set()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()

    def close(self):
        self._cache.clear()
        self._snapshots.clear()
        self._pending.clear()
        self._deleted.clear()
        self._loaded_tables.clear()

    def _key(self, model, obj):
        return (model, _doc_id(model, obj))

    def _from_data(self, model, doc_id, data):
        data = data or {}
        if data.get("_collection_marker"):
            return None
        values = {}
        for column in model.__table__.columns:
            if column.name in data:
                values[column.name] = _decode_value(column, data[column.name], data)
        obj = model(**values)
        key = (model, doc_id)
        self._cache[key] = obj
        self._snapshots[id(obj)] = _snapshot(obj)
        return obj

    def _from_doc(self, model, doc):
        return self._from_data(model, doc.id, doc.to_dict())

    def _get_by_doc_id(self, model, doc_id):
        key = (model, str(doc_id))
        if key in self._deleted:
            return None
        if key in self._cache:
            return self._cache[key]
        doc = self.client.collection(model.__table__.name).document(str(doc_id)).get()
        return self._from_doc(model, doc) if doc.exists else None

    def get(self, model, primary_key):
        if not isinstance(primary_key, tuple):
            primary_key = (primary_key,)
        keys = _primary_key(model)
        values = {key: value for key, value in zip(keys, primary_key)}
        return self._get_by_doc_id(model, _doc_id(model, values))

    def _all(self, model):
        if model not in self._loaded_tables:
            now = time.monotonic()
            with _COLLECTION_CACHE_LOCK:
                cached = _COLLECTION_CACHE.get(model)
                if cached and now - cached[0] < _COLLECTION_CACHE_TTL_SECONDS:
                    records = copy.deepcopy(cached[1])
                else:
                    records = None
            if records is None:
                records = [(doc.id, doc.to_dict() or {}) for doc in self.client.collection(model.__table__.name).stream()]
                with _COLLECTION_CACHE_LOCK:
                    _COLLECTION_CACHE[model] = (time.monotonic(), copy.deepcopy(records))
            for doc_id, data in records:
                self._from_data(model, doc_id, data)
            self._loaded_tables.add(model)
        found = {key[1]: obj for key, obj in self._cache.items() if key[0] is model}
        for obj in self._pending.values():
            if isinstance(obj, model):
                found[_doc_id(model, obj)] = obj
        for key, obj in list(self._cache.items()):
            if key[0] is model:
                found[key[1]] = obj
        for deleted_key in list(self._deleted):
            if deleted_key[0] is model:
                found.pop(deleted_key[1], None)
        return list(found.values())

    def add(self, obj):
        for column in obj.__table__.columns:
            if column.name not in obj.__dict__:
                default = _default_value(column)
                if default is not None:
                    setattr(obj, column.name, default)
        key = self._key(type(obj), obj)
        self._deleted.pop(key, None)
        self._cache[key] = obj
        self._pending[id(obj)] = obj

    def delete(self, obj):
        key = self._key(type(obj), obj)
        self._pending.pop(id(obj), None)
        self._deleted[key] = obj
        self._cache.pop(key, None)

    def flush(self):
        # Defaults and IDs are assigned by add(); writes remain staged until commit.
        return None

    def rollback(self):
        self.close()

    def _model_for_expr(self, expr):
        table = getattr(expr, "table", None)
        if table is None:
            return None
        return _model_for_table(table)

    def _eval(self, expr, context, group=None):
        if isinstance(expr, Grouping):
            return self._eval(expr.element, context, group)
        if isinstance(expr, Label):
            return self._eval(expr.element, context, group)
        if isinstance(expr, BindParameter):
            return expr.value
        if isinstance(expr, BinaryExpression):
            left = self._eval(expr.left, context, group)
            right = self._eval(expr.right, context, group)
            name = getattr(expr.operator, "__name__", "")
            if name == "eq": return left == right
            if name == "ne": return left != right
            if name == "gt": return left is not None and left > right
            if name == "ge": return left is not None and left >= right
            if name == "lt": return left is not None and left < right
            if name == "le": return left is not None and left <= right
            if name == "is_": return left is right or left == right
            if name == "is_not": return left is not right and left != right
            if name in ("in_op", "not_in_op"):
                result = left in (right or ())
                return not result if name == "not_in_op" else result
            if name in ("like_op", "ilike_op", "not_like_op", "not_ilike_op"):
                if left is None or right is None:
                    matched = False
                else:
                    pattern = re.escape(str(right)).replace(r"%", ".*").replace(r"_", ".")
                    escape = getattr(expr, "modifiers", {}).get("escape")
                    if escape:
                        pattern = pattern.replace(re.escape(escape) + r"%", "%").replace(re.escape(escape) + r"_", "_")
                    flags = re.IGNORECASE if "ilike" in name else 0
                    matched = re.fullmatch(pattern, str(left), flags=flags | re.DOTALL) is not None
                return not matched if name.startswith("not_") else matched
            raise NotImplementedError(f"Unsupported Firestore filter operator: {name}")
        if isinstance(expr, BooleanClauseList):
            values = [bool(self._eval(item, context, group)) for item in expr.clauses]
            name = getattr(expr.operator, "__name__", "and_")
            return any(values) if name == "or_" else all(values)
        if isinstance(expr, UnaryExpression):
            name = getattr(expr.operator, "__name__", "")
            value = self._eval(expr.element, context, group)
            if name == "not_": return not value
            return value
        if isinstance(expr, (tuple, list)):
            return [self._eval(item, context, group) for item in expr]
        if expr.__class__.__name__ == "WithinGroup":
            ordered = list(expr.order_by.clauses)
            if not ordered:
                return None
            values = [self._eval(ordered[0], row, None) for row in (group or [])]
            values = [value for value in values if value is not None]
            return statistics.median(values) if values else None
        if expr.__class__.__name__ in ("count", "sum"):
            name = expr.name.lower()
            if name == "count":
                if not list(expr.clauses):
                    return len(group or [])
                return sum(self._eval(list(expr.clauses)[0], row, None) is not None for row in (group or []))
            if not list(expr.clauses):
                return None
            values = [self._eval(list(expr.clauses)[0], row, None) for row in (group or [])]
            values = [value for value in values if value is not None]
            return sum(values, Decimal(0)) if values else None
        if expr.__class__.__name__ == "Function":
            name = expr.name.lower()
            args = [self._eval(item, context, group) for item in expr.clauses]
            if name == "lower": return str(args[0]).lower() if args and args[0] is not None else None
            if name == "upper": return str(args[0]).upper() if args and args[0] is not None else None
            raise NotImplementedError(f"Unsupported Firestore function: {name}")
        if hasattr(expr, "__clause_element__") and not isinstance(expr, type):
            clause = expr.__clause_element__()
            if clause is not expr:
                return self._eval(clause, context, group)
        if hasattr(expr, "key") and getattr(expr, "table", None) is not None:
            model = self._model_for_expr(expr)
            obj = context.get(model) if model else None
            return getattr(obj, expr.key, None) if obj else None
        if hasattr(expr, "name") and hasattr(expr, "c"):
            model = _model_for_table(expr)
            return context.get(model) if model else None
        return expr

    def _contexts_for_from(self, from_clause):
        if from_clause.__class__.__name__ in ("Join", "_ORMJoin"):
            left = self._contexts_for_from(from_clause.left)
            right = self._contexts_for_from(from_clause.right)
            joined = []
            for left_context in left:
                for right_context in right:
                    context = {**left_context, **right_context}
                    if self._eval(from_clause.onclause, context):
                        joined.append(context)
            return joined
        if from_clause.__class__.__name__ == "Subquery":
            result = self._execute_select(from_clause.element)
            return [{from_clause: row} for row in result.all()]
        model = _model_for_table(from_clause)
        if model is None:
            return []
        return [{model: obj} for obj in self._all(model)]

    @staticmethod
    def _has_aggregate(expr):
        name = expr.__class__.__name__
        if name in ("count", "sum", "WithinGroup"):
            return True
        if isinstance(expr, Label):
            return FirestoreSession._has_aggregate(expr.element)
        return False

    def _execute_select(self, statement):
        from_clauses = list(statement.get_final_froms())
        if len(from_clauses) == 1 and from_clauses[0].__class__.__name__ == "Subquery":
            subquery = from_clauses[0]
            selected = list(statement._raw_columns)
            if selected and self._has_aggregate(selected[0]):
                rows = self._execute_select(subquery.element).all()
                value = len(rows)
                return Result([(value,)])

        contexts = [{}]
        for from_clause in from_clauses:
            if from_clause.__class__.__name__ in ("Join", "_ORMJoin"):
                contexts = self._contexts_for_from(from_clause)
            else:
                base = self._contexts_for_from(from_clause)
                merged_contexts = []
                for left in contexts:
                    for right in base:
                        merged = dict(left)
                        merged.update(right)
                        merged_contexts.append(merged)
                contexts = merged_contexts
        for criterion in statement._where_criteria:
            contexts = [context for context in contexts if self._eval(criterion, context)]

        selected = list(statement._raw_columns)
        groups = []
        group_by = list(statement._group_by_clauses)
        if group_by:
            grouped = {}
            for context in contexts:
                key = tuple(self._eval(expr, context) for expr in group_by)
                grouped.setdefault(key, []).append(context)
            groups = list(grouped.values())
        elif any(self._has_aggregate(expr) for expr in selected):
            groups = [contexts]

        if groups:
            rows = []
            for group_contexts in groups:
                first = group_contexts[0] if group_contexts else {}
                values = tuple(self._eval(expr, first, group_contexts) for expr in selected)
                rows.append(values)
            contexts_for_order = groups
        else:
            rows = [tuple(self._eval(expr, context) for expr in selected) for context in contexts]
            contexts_for_order = contexts

        order_by = list(statement._order_by_clauses)
        for order_expr in reversed(order_by):
            descending = isinstance(order_expr, UnaryExpression) and getattr(order_expr.modifier, "__name__", "") == "desc_op"
            plain_expr = order_expr.element if isinstance(order_expr, UnaryExpression) else order_expr
            indexed = None
            for index, select_expr in enumerate(selected):
                try:
                    if plain_expr.compare(select_expr):
                        indexed = index
                        break
                except Exception:
                    pass
            pairs = list(zip(rows, contexts_for_order))
            if indexed is not None:
                pairs.sort(key=lambda pair: (pair[0][indexed] is None, pair[0][indexed]), reverse=descending)
            else:
                def order_context(pair):
                    row_context = pair[1]
                    if isinstance(row_context, list):
                        return row_context[0] if row_context else {}
                    return row_context or {}
                pairs.sort(key=lambda pair: (self._eval(plain_expr, order_context(pair), pair[1]) is None,
                                             self._eval(plain_expr, order_context(pair), pair[1])),
                           reverse=descending)
            rows = [pair[0] for pair in pairs]
            contexts_for_order = [pair[1] for pair in pairs]

        offset = getattr(getattr(statement, "_offset_clause", None), "value", 0) or 0
        limit = getattr(getattr(statement, "_limit_clause", None), "value", None)
        if offset:
            rows = rows[offset:]
        if limit is not None:
            rows = rows[:limit]
        return Result(rows)

    def execute(self, statement, params=None):
        if statement.__class__.__name__ == "Select":
            return self._execute_select(statement)
        if statement.__class__.__name__ == "Delete":
            model = _model_for_table(statement.table)
            if model is None:
                raise NotImplementedError("Unsupported Firestore delete target")
            return Result(rowcount=self._delete_matching(model, list(statement._where_criteria)))
        raise NotImplementedError(f"Unsupported Firestore statement: {type(statement).__name__}")

    def scalar(self, statement):
        row = self.execute(statement).first()
        if row is None:
            return None
        return row[0] if isinstance(row, tuple) else row

    def scalars(self, statement):
        return self.execute(statement).scalars()

    def query(self, model):
        return LegacyQuery(self, model)

    def _delete_matching(self, model, criteria):
        objects = self._all(model)
        deleted = 0
        for obj in objects:
            context = {model: obj}
            if all(self._eval(criterion, context) for criterion in criteria):
                self.delete(obj)
                deleted += 1
        return deleted

    def commit(self):
        writes = {}
        for obj in self._pending.values():
            key = self._key(type(obj), obj)
            writes[key] = ("set", obj)
        for key, obj in list(self._cache.items()):
            if key in self._deleted or id(obj) in self._pending:
                continue
            before = self._snapshots.get(id(obj))
            if before is not None and before != _snapshot(obj):
                writes[key] = ("set", obj)
        for key, obj in self._deleted.items():
            writes[key] = ("delete", obj)

        entries = list(writes.items())
        for start in range(0, len(entries), 400):
            batch = self.client.batch()
            for (model, doc_id), (action, obj) in entries[start : start + 400]:
                reference = self.client.collection(model.__table__.name).document(doc_id)
                if action == "delete":
                    batch.delete(reference)
                else:
                    batch.set(reference, _obj_values(obj))
            batch.commit()

        if writes:
            with _COLLECTION_CACHE_LOCK:
                for model, _doc_id in writes:
                    _COLLECTION_CACHE.pop(model, None)

        self._pending.clear()
        self._deleted.clear()
        for key, obj in list(self._cache.items()):
            self._snapshots[id(obj)] = _snapshot(obj)


__all__ = ["FirestoreSession", "get_firestore_client", "GoogleAPICallError"]

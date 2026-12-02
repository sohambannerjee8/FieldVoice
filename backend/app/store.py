"""Transactional document store: Firestore in cloud mode, in-memory fake in local/test mode.

Transaction functions read first; writes are buffered and applied at commit, so the
same code satisfies Firestore's reads-before-writes rule. Never call external APIs
inside a transaction function.
"""
from __future__ import annotations

import copy
import threading
from typing import Any, Callable, Protocol, TypeVar

T = TypeVar("T")


class AlreadyExists(Exception):
    pass


class Txn(Protocol):
    def get(self, coll: str, doc_id: str) -> dict | None: ...
    def set(self, coll: str, doc_id: str, data: dict) -> None: ...
    def create(self, coll: str, doc_id: str, data: dict) -> None: ...


class Store(Protocol):
    kind: str
    def run_transaction(self, fn: Callable[[Txn], T]) -> T: ...
    def get(self, coll: str, doc_id: str) -> dict | None: ...
    def query(self, coll: str, field: str, value: Any, limit: int = 100) -> list[dict]: ...
    def list(self, coll: str, limit: int = 100, order_by: str | None = None, descending: bool = True) -> list[dict]: ...


class _MemTxn:
    def __init__(self, data: dict):
        self._data = data
        self._writes: list[tuple[str, str, str, dict]] = []

    def get(self, coll, doc_id):
        for op, c, d, payload in reversed(self._writes):
            if c == coll and d == doc_id:
                return copy.deepcopy(payload)
        v = self._data.get(coll, {}).get(doc_id)
        return copy.deepcopy(v) if v is not None else None

    def set(self, coll, doc_id, data):
        self._writes.append(("set", coll, doc_id, copy.deepcopy(data)))

    def create(self, coll, doc_id, data):
        self._writes.append(("create", coll, doc_id, copy.deepcopy(data)))

    def commit(self):
        for op, c, d, _ in self._writes:
            if op == "create" and d in self._data.get(c, {}):
                raise AlreadyExists(f"{c}/{d}")
        for op, c, d, payload in self._writes:
            self._data.setdefault(c, {})[d] = payload


class MemoryStore:
    kind = "memory"

    def __init__(self):
        self._data: dict[str, dict[str, dict]] = {}
        self._lock = threading.RLock()

    def run_transaction(self, fn):
        with self._lock:
            txn = _MemTxn(self._data)
            result = fn(txn)
            txn.commit()
            return result

    def get(self, coll, doc_id):
        with self._lock:
            v = self._data.get(coll, {}).get(doc_id)
            return copy.deepcopy(v) if v is not None else None

    def query(self, coll, field, value, limit=100):
        with self._lock:
            return [copy.deepcopy(v) for v in self._data.get(coll, {}).values() if v.get(field) == value][:limit]

    def list(self, coll, limit=100, order_by=None, descending=True):
        with self._lock:
            rows = [copy.deepcopy(v) for v in self._data.get(coll, {}).values()]
        if order_by:
            rows.sort(key=lambda r: r.get(order_by) or "", reverse=descending)
        return rows[:limit]

    # test helper
    def dump(self, coll: str) -> dict[str, dict]:
        with self._lock:
            return copy.deepcopy(self._data.get(coll, {}))


class FirestoreStore:
    kind = "firestore"

    def __init__(self, project: str, database: str = "(default)", prefix: str = "", credentials=None):
        from google.cloud import firestore
        self._fs = firestore
        self.client = firestore.Client(project=project, database=database, credentials=credentials)
        self.prefix = prefix

    def _ref(self, coll, doc_id):
        return self.client.collection(self.prefix + coll).document(doc_id)

    def run_transaction(self, fn):
        from google.api_core import exceptions as gexc
        store = self

        class _FsTxn:
            def __init__(self, tx):
                self.tx = tx
                self.writes: list[tuple[str, str, str, dict]] = []

            def get(self, coll, doc_id):
                for op, c, d, payload in reversed(self.writes):
                    if c == coll and d == doc_id:
                        return copy.deepcopy(payload)
                snap = store._ref(coll, doc_id).get(transaction=self.tx)
                return snap.to_dict() if snap.exists else None

            def set(self, coll, doc_id, data):
                self.writes.append(("set", coll, doc_id, copy.deepcopy(data)))

            def create(self, coll, doc_id, data):
                self.writes.append(("create", coll, doc_id, copy.deepcopy(data)))

        @self._fs.transactional
        def _run(tx):
            w = _FsTxn(tx)
            result = fn(w)
            for op, c, d, payload in w.writes:
                if op == "create":
                    tx.create(store._ref(c, d), payload)
                else:
                    tx.set(store._ref(c, d), payload)
            return result

        try:
            return _run(self.client.transaction(max_attempts=5))
        except gexc.AlreadyExists as e:
            raise AlreadyExists(str(e)) from e
        except gexc.Conflict as e:
            raise AlreadyExists(str(e)) from e

    def get(self, coll, doc_id):
        snap = self._ref(coll, doc_id).get()
        return snap.to_dict() if snap.exists else None

    def query(self, coll, field, value, limit=100):
        from google.cloud.firestore_v1.base_query import FieldFilter
        q = self.client.collection(self.prefix + coll).where(filter=FieldFilter(field, "==", value)).limit(limit)
        return [s.to_dict() for s in q.stream()]

    def list(self, coll, limit=100, order_by=None, descending=True):
        q = self.client.collection(self.prefix + coll)
        if order_by:
            q = q.order_by(order_by, direction="DESCENDING" if descending else "ASCENDING")
        return [s.to_dict() for s in q.limit(limit).stream()]

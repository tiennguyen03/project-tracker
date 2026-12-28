"""
PostgreSQL access. One module-level connection reused across Lambda invocations. A host that serves
several requests at once wraps each one in `request_scope()`, which gives it its own connection (D30).

The connection runs in autocommit mode; multi-statement work must happen inside
`with transaction() as conn:` (nested calls become savepoints). The router opens one
transaction per mutating request so services and the audit insert commit together.
"""

import logging
import threading
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from typing import Any

import psycopg
from psycopg.pq import TransactionStatus
from psycopg.rows import dict_row

from app.core.config import get_settings

logger = logging.getLogger(__name__)

_conn: psycopg.Connection | None = None


CONNECT_ATTEMPTS = 2  # a paused Aurora Serverless cluster can refuse the very first attempt while it wakes


MAX_IDLE_CONNECTIONS = 5
IDLE_CHECK_SECONDS = 5  # an instance may have been frozen since: verify the connection before trusting it
IDLE_LIMIT_SECONDS = 240  # Neon suspends after five idle minutes, which drops its connections

_scope = threading.local()  # .active, .conn: the connection owned by the request running on this thread
_idle: list[tuple[psycopg.Connection, float]] = []
_idle_lock = threading.Lock()


def _connect() -> psycopg.Connection:
    """Open a connection (one retry for a database that is still waking up)."""
    settings = get_settings()
    for attempt in range(1, CONNECT_ATTEMPTS + 1):
        try:
            return psycopg.connect(
                settings.pg_dsn,
                autocommit=True,
                row_factory=dict_row,
                prepare_threshold=None if settings.pg_pooled else 5,
            )
        except psycopg.OperationalError:
            if attempt == CONNECT_ATTEMPTS:
                raise
            logger.warning("Database connection attempt %d failed; retrying once", attempt)
            time.sleep(2)
    raise AssertionError("unreachable")  # pragma: no cover - the loop returns or raises


def _close(conn: psycopg.Connection | None) -> None:
    if conn is not None and not conn.closed:
        try:
            conn.close()
        except psycopg.Error:  # pragma: no cover - best effort
            logger.warning("Failed to close connection cleanly")


def _checkout() -> psycopg.Connection:
    """The most recently used idle connection that still works, or a new one."""
    while True:
        with _idle_lock:
            if not _idle:
                break
            conn, since = _idle.pop()
        age = time.monotonic() - since
        if age < IDLE_CHECK_SECONDS and not conn.closed:
            return conn
        if age < IDLE_LIMIT_SECONDS:
            try:
                conn.execute("SELECT 1")
                return conn
            except psycopg.Error:
                logger.info("Discarding a stale database connection")
        _close(conn)
    return _connect()


def _checkin(conn: psycopg.Connection | None) -> None:
    if conn is None or conn.closed:
        return
    if conn.info.transaction_status == TransactionStatus.IDLE:
        with _idle_lock:
            if len(_idle) < MAX_IDLE_CONNECTIONS:
                _idle.append((conn, time.monotonic()))
                return
    _close(conn)


@contextmanager
def request_scope() -> Iterator[None]:
    """Give the current thread its own connection for one request. Opened on first use, pooled afterwards."""
    _scope.active, _scope.conn = True, None
    try:
        yield
    finally:
        conn, _scope.active, _scope.conn = _scope.conn, False, None
        _checkin(conn)


def get_conn() -> psycopg.Connection:
    """Return this request's connection inside `request_scope()`, otherwise the shared one; (re)connect if needed."""
    global _conn
    if getattr(_scope, "active", False):
        if _scope.conn is None or _scope.conn.closed:
            _scope.conn = _checkout()
        return _scope.conn
    if _conn is None or _conn.closed:
        _conn = _connect()
    return _conn


def reset() -> None:
    """Drop the current connection (after an error, or between tests)."""
    global _conn
    if getattr(_scope, "active", False):
        conn, _scope.conn = _scope.conn, None
        _close(conn)
        return
    _close(_conn)
    _conn = None


@contextmanager
def transaction() -> Iterator[psycopg.Connection]:
    """Run the block atomically. Rolls back on any exception and resets a broken connection."""
    conn = get_conn()
    try:
        with conn.transaction():
            yield conn
    except psycopg.OperationalError:
        reset()
        raise


def query(
    sql: str, params: Sequence[Any] | dict[str, Any] = (), conn: psycopg.Connection | None = None
) -> list[dict[str, Any]]:
    """Execute a SELECT and return all rows as dicts."""
    with (conn or get_conn()).cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchall()


def query_one(
    sql: str, params: Sequence[Any] | dict[str, Any] = (), conn: psycopg.Connection | None = None
) -> dict[str, Any] | None:
    """Execute a SELECT expected to return at most one row."""
    with (conn or get_conn()).cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchone()


def execute(sql: str, params: Sequence[Any] | dict[str, Any] = (), conn: psycopg.Connection | None = None) -> int:
    """Execute a statement and return the affected row count."""
    with (conn or get_conn()).cursor() as cur:
        cur.execute(sql, params)
        return cur.rowcount

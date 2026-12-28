"""The public demo (D30): the WSGI adapter, per-request connections, locked accounts and the daily reset."""

import importlib.util
import io
import json
import threading
from datetime import date, timedelta
from pathlib import Path

import pytest

from app.core import db, seed
from app.core.config import get_settings

ENTRY = Path(__file__).resolve().parents[4] / "api" / "index.py"
SECRET = "test-cron-secret"  # nosec B105


@pytest.fixture(scope="module")
def web():
    spec = importlib.util.spec_from_file_location("vercel_entry", ENTRY)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def demo_mode(monkeypatch):
    monkeypatch.setenv("DEMO_MODE", "true")
    monkeypatch.setenv("CRON_SECRET", SECRET)
    get_settings.cache_clear()
    yield
    monkeypatch.undo()
    get_settings.cache_clear()


@pytest.fixture(autouse=True)
def drop_pool():
    yield
    while db._idle:
        db._idle.pop()[0].close()


def http(web, method, path, body=None, token=None):
    raw = json.dumps(body).encode() if body is not None else b""
    path, _, query = path.partition("?")
    environ = {
        "REQUEST_METHOD": method,
        "PATH_INFO": path,
        "QUERY_STRING": query,
        "CONTENT_TYPE": "application/json",
        "CONTENT_LENGTH": str(len(raw)),
        "wsgi.input": io.BytesIO(raw),
    }
    if token:
        environ["HTTP_AUTHORIZATION"] = f"Bearer {token}"
    seen = {}
    out = b"".join(web.app(environ, lambda status, headers: seen.update(status=status, headers=dict(headers))))
    return int(seen["status"].split()[0]), json.loads(out) if out else None


def sign_in(web, username="admin", password="Admin123!"):
    status, body = http(web, "POST", "/api/v1/auth/login", {"username": username, "password": password})
    assert status == 200, body
    return body["token"]


def test_adapter_serves_the_api_with_query_body_and_auth(web):
    assert http(web, "GET", "/api/v1/health") == (200, {"status": "ok", "db": "ok"})
    assert http(web, "GET", "/api/v1/users")[0] == 401
    token = sign_in(web)
    status, body = http(web, "GET", "/api/v1/users?q=nobody-here&limit=5", token=token)
    assert status == 200 and body["items"] == [] and body["limit"] == 5
    assert http(web, "GET", "/api/v1/nope", token=token)[0] == 404


def test_requests_reuse_a_pooled_connection_and_survive_a_dropped_one(web, monkeypatch):
    http(web, "GET", "/api/v1/health")
    (conn, _since) = db._idle[0]
    pid = conn.info.backend_pid
    http(web, "GET", "/api/v1/health")
    assert db._idle[0][0] is conn

    # the database went away while the instance was idle, as Neon does after five minutes
    db.query("SELECT pg_terminate_backend(%s)", (pid,))
    monkeypatch.setattr(db, "IDLE_CHECK_SECONDS", -1)
    assert http(web, "GET", "/api/v1/health")[0] == 200
    assert db._idle[0][0] is not conn


def test_concurrent_requests_do_not_share_a_transaction():
    """One request rolls back while another commits: only the rolled-back write may disappear."""
    inserted, committed = threading.Event(), threading.Event()
    errors = []
    sql = "INSERT INTO audit_log (action, summary, status_code) VALUES (%s, 'x', 200)"

    def rolls_back():
        try:
            with db.request_scope(), db.transaction() as conn:
                db.execute(sql, ("test.rolled_back",), conn=conn)
                inserted.set()
                assert committed.wait(5)
                raise KeyError("abort")
        except KeyError:
            pass
        except BaseException as exc:
            errors.append(exc)

    def commits():
        try:
            assert inserted.wait(5)
            with db.request_scope(), db.transaction() as conn:
                db.execute(sql, ("test.committed",), conn=conn)
        except BaseException as exc:
            errors.append(exc)
        finally:
            committed.set()

    threads = [threading.Thread(target=t) for t in (rolls_back, commits)]
    [t.start() for t in threads]
    [t.join(10) for t in threads]
    assert errors == []
    assert [r["action"] for r in db.query("SELECT action FROM audit_log WHERE action LIKE 'test.%%'")] == [
        "test.committed"
    ]


def test_reset_restores_the_demo_and_needs_the_secret(web, demo_mode):
    seed.load()
    token = sign_in(web)
    db.execute("UPDATE projects SET name = 'Vandalised'")
    assert http(web, "GET", "/api/cron/reset")[0] == 401
    assert http(web, "GET", "/api/cron/reset", token="wrong")[0] == 401
    assert http(web, "GET", "/api/cron/reset", token=token)[0] == 401  # an admin session is not enough
    assert db.query_one("SELECT COUNT(*) AS n FROM projects WHERE name = 'Vandalised'")["n"] == len(seed.PROJECTS)

    assert http(web, "GET", "/api/cron/reset", token=SECRET) == (200, {"status": "reset"})
    assert {r["name"] for r in db.query("SELECT name FROM projects")} == {p[1] for p in seed.PROJECTS}
    sign_in(web)


def test_reset_is_impossible_outside_the_demo(web, monkeypatch):
    seed.load()
    assert http(web, "GET", "/api/cron/reset", token="")[0] == 401
    monkeypatch.setenv("CRON_SECRET", SECRET)
    get_settings.cache_clear()
    try:
        assert http(web, "GET", "/api/cron/reset", token=SECRET)[0] == 404
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()
    assert db.query_one("SELECT COUNT(*) AS n FROM projects")["n"] == len(seed.PROJECTS)


def test_published_accounts_are_locked_only_in_the_demo(web, monkeypatch):
    seed.load()
    change = {"currentPassword": "Password1!", "newPassword": "Changed123!"}
    monkeypatch.setenv("DEMO_MODE", "true")
    get_settings.cache_clear()
    try:
        admin = sign_in(web)
        john = sign_in(web, "john.doe", "Password1!")
        assert http(web, "POST", "/api/v1/auth/change-password", change, john)[0] == 403
        for fields in ({"password": "Changed123!"}, {"isActive": False}, {"role": "manager"}):
            assert http(web, "PATCH", "/api/v1/users/7NW8G4", fields, admin)[0] == 403, fields
        assert http(web, "PATCH", "/api/v1/users/7NW8G4", {"jobTitle": "Engineer"}, admin)[0] == 200
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()
    assert http(web, "POST", "/api/v1/auth/change-password", change, john)[0] in (200, 204)


def test_story_dates_follow_the_calendar():
    assert seed.date_shift(seed.STORY_DATE) == timedelta(0)
    assert seed.date_shift(date(2026, 1, 1)) == timedelta(0)  # never backwards
    seed.load()
    latest = db.query_one("SELECT MAX(entry_date) AS d FROM time_entries")["d"]
    assert latest == max(date.today(), seed.STORY_DATE)
    slipped = db.query_one("SELECT due_date FROM milestones WHERE id = '2ZJ3R6'")["due_date"]
    assert (latest - slipped).days == 4


def test_database_url_needs_an_explicit_jwt_secret(monkeypatch):
    monkeypatch.setenv("IS_LOCAL", "false")
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@db.example/app?sslmode=require")
    monkeypatch.delenv("POSTGRES_PASS", raising=False)
    monkeypatch.delenv("JWT_SECRET", raising=False)
    get_settings.cache_clear()
    try:
        with pytest.raises(RuntimeError):
            get_settings()
        monkeypatch.setenv("JWT_SECRET", "s" * 40)
        settings = get_settings()
        assert settings.pg_pooled and "db.example" in settings.pg_dsn and "connect_timeout=15" in settings.pg_dsn
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()

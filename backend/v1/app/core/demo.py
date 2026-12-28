"""
Public demo rules (decisions.md D30). Everything here is inert unless DEMO_MODE=true: the demo's
credentials are published, so visitors must not be able to lock each other out, and the data is
reloaded every day.
"""

from collections.abc import Iterable

from app.core import db, schema, seed
from app.core.config import get_settings
from app.core.errors import Forbidden, NotFound

LOCKED_FIELDS = frozenset({"password", "role", "is_active"})
DEMO_USERNAMES = frozenset({"admin", *(m[1] for m in seed.MANAGERS), *(e[1] for e in seed.EMPLOYEES)})


def assert_account_editable(username: str, fields: Iterable[str]) -> None:
    """Refuse changes that would stop the next visitor signing in with a published account."""
    if get_settings().demo_mode and username in DEMO_USERNAMES and LOCKED_FIELDS & set(fields):
        raise Forbidden("This is a shared demo account, so its password, role and status are locked")


def reset_data() -> None:
    """Replace everything with a freshly dated copy of the demo data, in one transaction."""
    if not get_settings().demo_mode:
        raise NotFound()
    tables = ", ".join(schema.TABLES_IN_DEPENDENCY_ORDER)  # constants, never user input
    with db.transaction() as conn:
        db.query("SELECT pg_advisory_xact_lock(%s)", (schema.INIT_LOCK_KEY,), conn=conn)
        db.execute(f"TRUNCATE {tables} RESTART IDENTITY CASCADE", conn=conn)
        schema.ensure_bootstrap_admin(conn)
        seed.load(conn)

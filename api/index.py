"""
Vercel entry point (decisions.md D30): a WSGI adapter around the same handler AWS Lambda runs.

Each request becomes the Function-URL event `function.handler` expects, on its own database
connection. The only extra route is the daily demo reset, called by the job in vercel.json.
"""

import base64
import hmac
import json
import logging
import sys
from collections.abc import Callable, Iterable
from http import HTTPStatus
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend" / "v1"))

import function  # noqa: E402
from app.core import db, demo, schema  # noqa: E402
from app.core.config import get_settings  # noqa: E402
from app.core.errors import AppError, Unauthenticated  # noqa: E402

logger = logging.getLogger(__name__)

RESET_PATH = "/api/cron/reset"


def _to_event(environ: dict) -> dict:
    """WSGI environ -> Lambda Function-URL event (payload v2)."""
    headers = {k[5:].replace("_", "-").lower(): v for k, v in environ.items() if k.startswith("HTTP_")}
    if environ.get("CONTENT_TYPE"):
        headers["content-type"] = environ["CONTENT_TYPE"]
    length = int(environ.get("CONTENT_LENGTH") or 0)
    body = environ["wsgi.input"].read(length) if length else b""
    return {
        "rawPath": environ.get("PATH_INFO") or "/",
        "rawQueryString": environ.get("QUERY_STRING", ""),
        "headers": headers,
        "requestContext": {"http": {"method": environ.get("REQUEST_METHOD", "GET")}},
        "body": base64.b64encode(body).decode(),
        "isBase64Encoded": True,
    }


def _json(status: int, body: dict) -> dict:
    return {"statusCode": status, "headers": {"Content-Type": "application/json"}, "body": json.dumps(body)}


def _reset(event: dict) -> dict:
    """Reload the demo data. Vercel sends CRON_SECRET as a bearer token; without one set, nobody gets in."""
    secret = get_settings().cron_secret
    sent = event["headers"].get("authorization", "")
    if not secret or not hmac.compare_digest(sent.encode(), f"Bearer {secret}".encode()):
        raise Unauthenticated("Missing or invalid job credentials")
    schema.ensure()
    demo.reset_data()
    logger.info("Demo data reset")
    return _json(200, {"status": "reset"})


def _handle(event: dict) -> dict:
    try:
        with db.request_scope():
            return _reset(event) if event["rawPath"] == RESET_PATH else function.handler(event)
    except AppError as err:
        return _json(err.status, err.to_body())
    except Exception:
        # The router maps its own errors, so this is the database being unreachable or the payload being unreadable.
        logger.exception("Request failed before reaching the router")
        return _json(503, {"error": {"code": "UNAVAILABLE", "message": "The service is starting up. Try again."}})


def app(environ: dict, start_response: Callable) -> Iterable[bytes]:
    """The WSGI application Vercel serves."""
    result = _handle(_to_event(environ))
    body = result["body"].encode()
    status = HTTPStatus(result["statusCode"])
    headers = {**result["headers"], "Content-Length": str(len(body)), "Cache-Control": "no-store"}
    start_response(f"{status.value} {status.phrase}", list(headers.items()))
    return [body]

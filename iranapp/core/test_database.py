"""Refuse review tests unless they run on SQLite or an isolated loopback database."""
import os
from urllib.parse import urlparse

from django.conf import settings
from django.db import connection

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
FORBIDDEN_MARKERS = ("korook.com", "railway", "rlwy.net", "ballast", "acela")
FORBIDDEN_PORTS = {53034, 26138}


def _marker_hit(value: str) -> str:
    folded = value.casefold()
    for marker in FORBIDDEN_MARKERS:
        if marker in folded:
            return marker
    return ""


def _port(value) -> int | None:
    if value in (None, ""):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def refuse_remote_database(purpose: str) -> None:
    """Allow SQLite and loopback PostgreSQL. Refuse every remote target."""
    database_url = os.environ.get("DATABASE_URL") or ""
    parsed = urlparse(database_url) if database_url.strip() else None
    url_host = (parsed.hostname or "").casefold() if parsed else ""
    url_port = parsed.port if parsed else None
    if _marker_hit(database_url) or url_host not in ({""} | LOCAL_HOSTS) or url_port in FORBIDDEN_PORTS:
        raise RuntimeError(f"Refusing {purpose} because DATABASE_URL is not an isolated local database.")

    database = settings.DATABASES["default"]
    engine = str(database.get("ENGINE", ""))
    name = str(database.get("NAME", ""))
    host = str(database.get("HOST", "")).casefold()
    port = _port(database.get("PORT"))
    if _marker_hit(name) or _marker_hit(host) or port in FORBIDDEN_PORTS:
        raise RuntimeError(f"Refusing {purpose} because the database target is remote.")
    if "sqlite" in engine:
        return
    if "postgres" not in engine or host not in LOCAL_HOSTS:
        raise RuntimeError(f"Refusing {purpose} because the database is not an isolated local database.")


def assert_isolated_database(test_case) -> None:
    refuse_remote_database("database-backed tests")
    test_case.assertIn(connection.vendor, {"sqlite", "postgresql"})
    host = str(connection.settings_dict.get("HOST") or "").casefold()
    test_case.assertNotIn("korook.com", str(connection.settings_dict).casefold())
    if connection.vendor != "sqlite":
        test_case.assertIn(host, LOCAL_HOSTS)
        port = _port(connection.settings_dict.get("PORT"))
        test_case.assertNotIn(port, FORBIDDEN_PORTS)

import os
from unittest.mock import patch

from django.test import SimpleTestCase, override_settings

from core.test_database import refuse_remote_database


class IsolatedDatabaseGuardTests(SimpleTestCase):
    def test_sqlite_without_database_url_is_allowed(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("DATABASE_URL", None)
            refuse_remote_database("guard test")

    def test_production_host_is_refused(self):
        with patch.dict(
            os.environ,
            {"DATABASE_URL": "postgresql://user:redacted@ballast.proxy.rlwy.net:53034/railway"},
        ):
            with self.assertRaises(RuntimeError):
                refuse_remote_database("guard test")

    def test_staging_host_is_refused(self):
        with patch.dict(
            os.environ,
            {"DATABASE_URL": "postgresql://user:redacted@acela.proxy.rlwy.net:26138/railway"},
        ):
            with self.assertRaises(RuntimeError):
                refuse_remote_database("guard test")

    @override_settings(
        DATABASES={
            "default": {
                "ENGINE": "django.db.backends.postgresql",
                "NAME": "korook_rehearsal",
                "HOST": "127.0.0.1",
                "PORT": 54329,
                "USER": "rehearsal",
            }
        }
    )
    def test_loopback_postgres_is_allowed(self):
        with patch.dict(
            os.environ,
            {"DATABASE_URL": "postgresql://rehearsal@127.0.0.1:54329/korook_rehearsal"},
        ):
            refuse_remote_database("guard test")

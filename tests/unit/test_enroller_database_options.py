"""Only the model enroller's database connections give up on a silent server.

Cases EO-01 to EO-04 in enroller-database-options-cases.md. The settings are
read in a fresh process, as each program reads them; nothing connects.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
TIMEOUTS = {
    "keepalives_idle": 10,
    "keepalives_interval": 5,
    "keepalives_count": 3,
    "tcp_user_timeout": 15000,
}
PROBE = (
    "import json\nfrom django.conf import settings\n"
    "print(json.dumps({name: database['OPTIONS'] "
    "for name, database in settings.DATABASES.items()}))"
)


def options(tmp_path, **values):
    password, secret = tmp_path / "password", tmp_path / "secret"
    password.write_text("synthetic-database-value")
    secret.write_text("s" * 48)
    environment = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(("KEEPLANE_", "DJANGO_", "GATEWAY_"))
    }
    environment.update(
        DJANGO_SETTINGS_MODULE="config.settings",
        DJANGO_SECRET_KEY_FILE=str(secret),
        PYTHONPATH=str(ROOT / "components/control-plane"),
        PYTHONDONTWRITEBYTECODE="1",
        **{
            key: str(password) if value == "PASSWORD" else value
            for key, value in values.items()
        },
    )
    result = subprocess.run(
        [sys.executable, "-c", PROBE],
        env=environment,
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    )
    return json.loads(result.stdout)


POSTGRES = {
    "KEEPLANE_DATABASE_HOST": "db.invalid",
    "KEEPLANE_DATABASE_NAME": "keeplane",
    "KEEPLANE_DATABASE_USER": "keeplane",
    "KEEPLANE_DATABASE_PASSWORD_FILE": "PASSWORD",
}
PLAIN = {"connect_timeout": 5, "sslmode": "verify-full"}


@pytest.mark.parametrize("gateway_mode", ["managed", "existing"])
def test_eo01_the_web_app_keeps_its_database_options(tmp_path, gateway_mode):
    # The app and its TLS listener read the same settings.
    found = options(tmp_path, GATEWAY_MODE=gateway_mode, **POSTGRES)
    assert found == {"default": PLAIN}


def test_eo02_both_enroller_connections_get_the_timeouts(tmp_path):
    found = options(
        tmp_path,
        KEEPLANE_DATABASE_READ_ONLY="1",
        KEEPLANE_GUARD_STATUS_DATABASE_USER="status",
        KEEPLANE_GUARD_STATUS_DATABASE_PASSWORD_FILE="PASSWORD",
        **POSTGRES,
    )
    expected = {
        **PLAIN,
        **TIMEOUTS,
        "options": "-c default_transaction_read_only=on",
    }
    assert found == {"default": expected, "guard_status": expected}


def test_eo03_sqlite_gets_none_of_them(tmp_path):
    database = str(tmp_path / "keeplane.sqlite3")
    found = options(tmp_path, KEEPLANE_SQLITE_PATH=database)
    assert found == {"default": {"timeout": 20, "transaction_mode": "IMMEDIATE"}}
    found = options(
        tmp_path, KEEPLANE_SQLITE_PATH=database, KEEPLANE_DATABASE_READ_ONLY="1"
    )
    assert found == {"default": {"timeout": 20, "uri": True}}


def test_eo04_only_the_enroller_is_given_the_setting():
    chart = ROOT / "deploy/helm/keeplane/templates"
    named = [
        path.name
        for path in sorted(chart.rglob("*"))
        if path.is_file() and "KEEPLANE_DATABASE_READ_ONLY" in path.read_text()
    ]
    assert named == ["_enroller.tpl"]

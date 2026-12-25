"""Django configuration for the local preview and shared PostgreSQL deployment."""

import os
from importlib.metadata import version
from importlib.util import find_spec
from pathlib import Path
from urllib.parse import urlsplit

from common.extensions import server_apps
from common.outbound import way
from integrations.gateway.selection import configured_gateway, gateway_product

BASE_DIR = Path(__file__).resolve().parent.parent
PUBLIC_ORIGIN = os.environ.get("PUBLIC_ORIGIN", "http://127.0.0.1:3000")
PUBLIC_ORIGIN_ALIASES = os.environ.get("PUBLIC_ORIGIN_ALIASES", "")
# KEEPLANE_OUTBOUND, only "direct" built. Only checked at start: no call reads it
# yet. Add no second way to WAYS until every call in common/outbound/ uses it.
OUTBOUND = way(os.environ)
RUNTIME_AUTHORIZER_KEY_FILE = os.environ.get("RUNTIME_AUTHORIZER_KEY_FILE", "")
RUNTIME_GUARD_MANIFEST_FILE = os.environ.get("RUNTIME_GUARD_MANIFEST_FILE", "")
# ADR 030: the gateway address developers' CLIs use, set by the installer; None when unset.
GATEWAY_PUBLIC_URL = configured_gateway().developer_address(
    os.environ.get("KEEPLANE_GATEWAY_PUBLIC_URL", "")
)
# Which gateway product the server talks to; another value stops it here.
GATEWAY_PRODUCT = gateway_product(os.environ.get("GATEWAY_PRODUCT"))
# Personal-data detection model: an installed package name or a directory.
# Never downloaded; when it is missing, detected-on requests are all held.
PERSONAL_DATA_MODEL = os.environ.get("KEEPLANE_PERSONAL_DATA_MODEL", "en_core_web_lg")
# The install sends request messages to the gateway checks (Spec 005 ST20).
# Off by default: gateway checks then carry metadata only, exactly as before,
# and the admin switch for detection can't be turned on.
PERSONAL_DATA_DETECTION_INSTALLED = (
    os.environ.get("KEEPLANE_PERSONAL_DATA_DETECTION", "0") == "1"
)
CSRF_TRUSTED_ORIGINS = [
    value.strip()
    for value in (PUBLIC_ORIGIN + "," + PUBLIC_ORIGIN_ALIASES).split(",")
    if value.strip()
]
ALLOWED_HOSTS = list(
    {
        "127.0.0.1",
        "localhost",
        *[
            urlsplit(origin).hostname
            for origin in CSRF_TRUSTED_ORIGINS
            if urlsplit(origin).hostname
        ],
    }
)
DEBUG = False
ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"
INSTALLED_APPS = [
    "django.contrib.contenttypes",
    "django.contrib.auth",
    "django.contrib.sessions",
    "rest_framework",
    "common",
    "accounts",
    "model_registry",
    "gateway_publications",
    "data_classes",
    "projects",
    "audit",
    "usage",
    "web_access",
    "request_records",
    "model_pairs",  # migrations only: they drop the table of a removed feature
]
# Apps that an installed package adds (ADR 034 section 8); none when nothing is installed.
INSTALLED_APPS += [app.label for app in server_apps()]
CLI_OAUTH_ENABLED = os.environ.get("KEEPLANE_CLI_OAUTH_ENABLED", "0") == "1"
if find_spec("oauth2_provider"):
    if version("django-oauth-toolkit") != "3.4.1":
        raise RuntimeError("CLI sign-in requires Django OAuth Toolkit 3.4.1")
    # Retain ORM cascade ownership when acceptance is switched off after migration.
    INSTALLED_APPS.append("oauth2_provider")
elif CLI_OAUTH_ENABLED:
    raise RuntimeError("Install the CLI sign-in packages before enabling it")

OAUTH2_PROVIDER = {
    "SCOPES": {"runtime": "Use Keeplane from the CLI"},
    "DEFAULT_SCOPES": ["runtime"],
    "ACCESS_TOKEN_GENERATOR": "accounts.cli_credentials.access_token",
    "REFRESH_TOKEN_GENERATOR": "accounts.cli_credentials.refresh_token",
    "ALWAYS_RELOAD_OAUTHLIB_CORE": True,
    "COMPLIANT_BCP_RFC9700_AUTHZ_RESPONSE_ISS": True,
    "OIDC_ISS_ENDPOINT": PUBLIC_ORIGIN.rstrip("/"),
    "OAUTH_DEVICE_VERIFICATION_URI": PUBLIC_ORIGIN.rstrip("/") + "/oauth/confirm-device/",
    "OAUTH_DEVICE_VERIFICATION_URI_COMPLETE": PUBLIC_ORIGIN.rstrip("/") + "/oauth/confirm-device/?user_code={user_code}",
    "PKCE_REQUIRED": True,
    "COMPLIANT_BCP_RFC9700_PKCE_METHOD": True,
    "COMPLIANT_BCP_RFC9700_PASSWORD_GRANT": True,
    "COMPLIANT_BCP_RFC9700_IMPLICIT_GRANT": True,
    "COMPLIANT_BCP_RFC9700_ACCESS_TOKEN_TRANSPORT": True,
    "COMPLIANT_BCP_RFC9700_TOKEN_STORAGE": True,
    "REFRESH_TOKEN_REUSE_PROTECTION": True,
    "ROTATE_REFRESH_TOKEN": True,
    "REFRESH_TOKEN_GRACE_PERIOD_SECONDS": 0,
    # Match the existing account session lifetime during the bounded trial.
    "ACCESS_TOKEN_EXPIRE_SECONDS": 8 * 60 * 60,
    "REFRESH_TOKEN_EXPIRE_SECONDS": 8 * 60 * 60,
    "ALLOW_URI_WILDCARDS": False,
    "ALLOW_LOCALHOST_LOOPBACK": False,
}
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.template.context_processors.csrf",
            ]
        },
    }
]
# Toolkit/oauthlib debug messages include raw protocol requests and redirect URLs.
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"oauth_null": {"class": "logging.NullHandler"}},
    "loggers": {
        name: {"handlers": ["oauth_null"], "propagate": False}
        for name in ("oauthlib", "oauth2_provider")
    },
}
# Keeplane sends no mail. Django's default backend is SMTP to EMAIL_HOST; the
# dummy backend makes sure nothing can open that connection (ADR 009, EGR-05).
EMAIL_BACKEND = "django.core.mail.backends.dummy.EmailBackend"
MIDDLEWARE = [
    "common.middleware.StorageFailureMiddleware",
    "common.middleware.RequestLimitMiddleware",
    "common.middleware.PublicSchemeMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "common.middleware.BrowserCsrfMiddleware",
    "common.extension_access.ExtensionAccessMiddleware",
]
AUTH_USER_MODEL = "accounts.User"
SESSION_ENGINE = "django.contrib.sessions.backends.db"
USE_TZ = True
TIME_ZONE = "UTC"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
CSRF_COOKIE_HTTPONLY = True
CSRF_COOKIE_SAMESITE = "Strict"
CSRF_COOKIE_SECURE = PUBLIC_ORIGIN.startswith("https://")
CSRF_FAILURE_VIEW = "common.middleware.csrf_failure"
DATA_UPLOAD_MAX_MEMORY_SIZE = 64 * 1024
REST_FRAMEWORK = {
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "DEFAULT_PARSER_CLASSES": ["rest_framework.parsers.JSONParser"],
    "DEFAULT_AUTHENTICATION_CLASSES": [],
    "DEFAULT_PERMISSION_CLASSES": [],
    "UNAUTHENTICATED_USER": None,
}
PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
]

secret_file = os.environ.get("DJANGO_SECRET_KEY_FILE")
if secret_file:
    SECRET_KEY = Path(secret_file).read_text().strip()
else:
    # The launcher persists this file before any serving process starts.
    secret_path = Path(
        os.environ.get("KEEPLANE_SECRET_KEY_FILE", "/state/django-secret-key")
    )
    SECRET_KEY = secret_path.read_text().strip() if secret_path.is_file() else ""
if SECRET_KEY and len(SECRET_KEY) < 48:
    raise RuntimeError("The shared signing secret must be at least 48 characters")

if os.environ.get("KEEPLANE_DATABASE_HOST"):
    if not SECRET_KEY:
        raise RuntimeError("Configure a persistent Django signing secret")
    DATABASES = {
        "default": {
            # Django's PostgreSQL backend, reading PASSWORD_FILE again for every
            # connection so a rotated Secret is used without a restart.
            "ENGINE": "common.postgresql",
            "HOST": os.environ["KEEPLANE_DATABASE_HOST"],
            "PORT": os.environ.get("KEEPLANE_DATABASE_PORT", "5432"),
            "NAME": os.environ["KEEPLANE_DATABASE_NAME"],
            "USER": os.environ["KEEPLANE_DATABASE_USER"],
            # Read once here too, so a missing file still stops start-up.
            "PASSWORD": Path(os.environ["KEEPLANE_DATABASE_PASSWORD_FILE"])
            .read_text()
            .strip(),
            "PASSWORD_FILE": os.environ["KEEPLANE_DATABASE_PASSWORD_FILE"],
            "CONN_MAX_AGE": 0,
            "OPTIONS": {
                "connect_timeout": 5,
                "sslmode": os.environ.get("KEEPLANE_DATABASE_SSLMODE", "verify-full"),
            },
        }
    }
    if os.environ.get("KEEPLANE_DATABASE_SSLROOTCERT_FILE"):
        DATABASES["default"]["OPTIONS"]["sslrootcert"] = os.environ[
            "KEEPLANE_DATABASE_SSLROOTCERT_FILE"
        ]
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": os.environ.get("KEEPLANE_SQLITE_PATH", "/state/keeplane.sqlite3"),
            # Reserve writes before reading state, including concurrent login budgets.
            "OPTIONS": {"timeout": 20, "transaction_mode": "IMMEDIATE"},
        }
    }

# ADR 027: the model enroller only reads. Its own role must be read-only; this
# also makes every transaction read-only, so a mistaken write fails instead.
if os.environ.get("KEEPLANE_DATABASE_READ_ONLY") == "1":
    database = DATABASES["default"]
    if database["ENGINE"] == "django.db.backends.sqlite3":
        # as_uri() percent-encodes the path, so "?" or "#" in it stay literal.
        database["NAME"] = Path(database["NAME"]).resolve().as_uri() + "?mode=ro"
        database["OPTIONS"] = {"timeout": 20, "uri": True}
    else:
        database["OPTIONS"]["options"] = "-c default_transaction_read_only=on"
        # Only the enroller reaches here. It is one loop with no request
        # timeout, so a connection that stops answering is given up in about
        # 15 to 30 s. The guard status connection below copies these options.
        database["OPTIONS"].update(
            keepalives_idle=10,
            keepalives_interval=5,
            keepalives_count=3,
            tcp_user_timeout=15000,
        )

# ADR 027, Kubernetes: the enroller's one write, its own gateway copy's
# guard-status row, goes through a second connection with a separate role
# (see model_registry.guard_status). Its transactions are read-only by default
# too; the write opens an explicit READ WRITE transaction. In Kubernetes every
# copy shares one Pod template, so the chart names each copy's own status role
# in a file (..._USER_FILE) that the copy's init container writes.
status_user = os.environ.get("KEEPLANE_GUARD_STATUS_DATABASE_USER", "")
status_user_file = os.environ.get("KEEPLANE_GUARD_STATUS_DATABASE_USER_FILE", "")
if status_user and status_user_file:
    raise RuntimeError("Name the guard status role once: as a setting or in a file")
if status_user_file:
    status_user = Path(status_user_file).read_text().strip()
    if not status_user:
        raise RuntimeError("The guard status role file is empty")
if status_user:
    if DATABASES["default"]["ENGINE"] != "common.postgresql":
        raise RuntimeError("The guard status connection needs PostgreSQL")
    status_password = os.environ["KEEPLANE_GUARD_STATUS_DATABASE_PASSWORD_FILE"]
    DATABASES["guard_status"] = {
        **DATABASES["default"],
        "USER": status_user,
        "PASSWORD": Path(status_password).read_text().strip(),
        "PASSWORD_FILE": status_password,
        "OPTIONS": {
            **DATABASES["default"]["OPTIONS"],
            "options": "-c default_transaction_read_only=on",
        },
    }
# ADR 027, Kubernetes: the app admits a protected check only when the copy
# that sent it has a confirmed guard-status row listing that model.
GUARD_STATUS_CHECK = os.environ.get("KEEPLANE_GUARD_STATUS_CHECK", "0") == "1"

ADMIN_UI_DIR = Path(os.environ.get("KEEPLANE_UI_DIR", "/ui"))
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"

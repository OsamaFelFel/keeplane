"""ASGI entry point for deployments using an ASGI server."""

import os
from django.core.asgi import get_asgi_application

from config.app_tls import refuse_asgi

refuse_asgi(os.environ)
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
application = get_asgi_application()

"""WSGI entry point of the TLS server: the installed runtime paths only."""

import os
from django.core.wsgi import get_wsgi_application

from config.app_tls import tls_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
application = tls_application(get_wsgi_application())

"""WSGI entry point of the TLS server: the installed runtime paths only.

With request records turned on, it also has the address a gateway posts them to.
"""

import os
from django.core.wsgi import get_wsgi_application

from config.app_tls import tls_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
django_application = get_wsgi_application()

# Django is set up by now, which request_records needs.
from request_records.tls import records_application  # noqa: E402

application = records_application(tls_application(django_application), os.environ)

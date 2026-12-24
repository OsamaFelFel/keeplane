"""Whether the plain port may be closed: has every gateway copy moved to TLS?

The installer runs this against the running install before it closes the port.
It reads what each copy has loaded and writes nothing.
"""

import os

from django.core.management.base import BaseCommand, CommandError

from model_registry.gateway_link import every_copy_moved, read_copies
from model_registry.use_cases import MODEL_GATEWAY, copies_install

WHY = {
    "plain": "still calls Keeplane over plain HTTP",
    "mixed": "still sends some calls to Keeplane over plain HTTP",
    "unknown": "could not be read",
    "none": (
        "has loaded no check that calls Keeplane: set up a model and wait until "
        "it is ready"
    ),
}


class Command(BaseCommand):
    help = "Refuse unless every gateway copy calls Keeplane over TLS."

    def handle(self, *args, **options):
        if os.environ.get("GATEWAY_MODE", "managed") == "existing":
            raise CommandError(
                "You run the gateway yourself: it calls the plain port, which "
                "stays open."
            )
        rows, _ = read_copies(copies_install(), MODEL_GATEWAY)
        if every_copy_moved(rows):
            return
        held = [
            f"{row['name']} {WHY[row['calls']]}."
            for row in rows
            if row["calls"] != "tls"
        ]
        raise CommandError(" ".join(held) or "No gateway copy was found.")

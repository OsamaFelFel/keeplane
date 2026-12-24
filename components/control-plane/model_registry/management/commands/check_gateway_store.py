"""Before an upgrade: would the gateway's admin limit accept this install?

It reads the install's listed model addresses, as the new gateway will, and
what is stored. Read only. The new limit judges new writes, so a row stored earlier would
survive an upgrade, and a stored setting that the new trusted base also pins
stops the gateway at start. See docs/guide/gateway-recovery.md.
"""

import os
import time

from common import link_check
from common.api import MODEL_GATEWAY
from django.core.management.base import BaseCommand, CommandError

GUIDE = "docs/guide/gateway-recovery.md"
UNREADABLE = (
    "The gateway's store could not be read: do not upgrade yet. If stored rows "
    "cut the gateway off, follow 'A gateway that is cut off' in " + GUIDE + ". "
    "If the gateway is down because of a setting that your upgrade corrects, "
    "follow 'A gateway that is not answering for another reason' there (on "
    "Kubernetes: one upgrade with gateway.storeCheck.enabled=false, then turn "
    "it back on; on the Docker preview: remove only the gateway container, then "
    "run up.py again)."
)


# Added to the sentence that says why a setting cannot be used. Neither names the
# address, which could hold credentials.
CORRECT_SETTING = (
    "Do not upgrade yet: change or remove that setting first. Listed addresses "
    "are app.runnerUrls on Kubernetes, and PREVIEW_RUNNER_URLS and "
    "KEEPLANE_FIXED_MODEL_URLS in deploy/local/gateway-limit.env on the Docker "
    "preview; see 'Model addresses' in " + GUIDE + "."
)


def shown(value):
    """An identifier as stored, made safe for one line of a terminal."""
    text = "".join(char if char.isprintable() else "?" for char in str(value))
    return text[:120]


class Command(BaseCommand):
    help = (
        "Check that the gateway's admin limit accepts the listed model addresses "
        "and every stored row"
    )
    requires_system_checks = []

    def add_arguments(self, parser):
        parser.add_argument(
            "--wait",
            type=int,
            default=0,
            help="Seconds to keep trying a gateway that is only just starting",
        )

    def handle(self, *args, **options):
        if os.environ.get(link_check.CERTIFICATE_FILE):
            try:
                for sentence in link_check.check(os.environ):
                    self.stderr.write("Warning: " + sentence)
            except link_check.LinkRefused as refusal:
                raise CommandError(str(refusal)) from None
            self.stdout.write("The app's certificate passes against the CA.")
        try:
            # The new gateway needs these even when nothing is stored.
            MODEL_GATEWAY.limit_admin_writes({})
        except ValueError as error:
            raise CommandError(f"{error}. {CORRECT_SETTING}") from None
        deadline = time.monotonic() + options["wait"]
        status, body = MODEL_GATEWAY.list_stored_rows()
        while status != 200 and time.monotonic() < deadline:
            time.sleep(1)
            status, body = MODEL_GATEWAY.list_stored_rows()
        rows = body.get("resources") if isinstance(body, dict) else None
        if status != 200 or not isinstance(rows, list):
            raise CommandError(UNREADABLE)
        refused = []
        for row in rows:
            problems = MODEL_GATEWAY.stored_row_problems(row)
            if problems:
                entry = row if isinstance(row, dict) else {}
                refused.append(
                    f"{shown(entry.get('kind'))} {shown(entry.get('id'))}: "
                    + "; ".join(problems)
                )
        if refused:
            for line in refused:
                self.stderr.write(line)
            noun = "row" if len(refused) == 1 else "rows"
            raise CommandError(
                f"{len(refused)} stored {noun} would not be accepted: do not "
                f"upgrade until they are removed, as 'Rows the check lists' in "
                f"{GUIDE} says."
            )
        self.stdout.write("The gateway's store passes the check.")

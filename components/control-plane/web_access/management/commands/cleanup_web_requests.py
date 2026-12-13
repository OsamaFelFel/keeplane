"""Delete web access log rows older than 90 days."""

from django.core.management.base import BaseCommand, CommandError
from django.db import DatabaseError

from web_access.service import delete_old


class Command(BaseCommand):
    help = "Delete web access log rows older than 90 days; print the count only."

    def handle(self, *args, **options):
        try:
            removed = delete_old()
        except DatabaseError:
            raise CommandError(
                "Web access cleanup is unavailable; check the database"
            ) from None
        self.stdout.write(f"Deleted {removed} web access log rows.")

from datetime import date
from pathlib import Path

from django.core.management.base import BaseCommand

from millenniumshield.adapters.storage import import_receipts, seal


class Command(BaseCommand):
    def add_arguments(self, p):
        g = p.add_mutually_exclusive_group(required=True)
        g.add_argument("--day", type=date)
        g.add_argument("--v1", type=Path)

    def handle(self, *a, **kw):
        if kw["v1"]:
            import_receipts(kw["v1"])
        else:
            seal(kw["day"].isoformat())
        self.stdout.write("核验完成")

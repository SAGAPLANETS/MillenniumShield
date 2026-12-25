from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand

from millenniumshield.adapters.importer import run


class Command(BaseCommand):
    def add_arguments(self, p):
        p.add_argument("--folder", type=Path, default=settings.DATA / "source")

    def handle(self, *a, **kw):
        run(kw["folder"])

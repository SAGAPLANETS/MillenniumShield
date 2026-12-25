import json

from django.core.management.base import BaseCommand

from millenniumshield.services.quality import report


class Command(BaseCommand):
    def handle(self, **kwargs):
        rows = report()
        self.stdout.write(
            json.dumps(
                dict(
                    days=rows,
                    ready_ratio=sum(r["ready"] for r in rows) / (144 * len(rows))
                    if rows
                    else None,
                    expected_days=7,
                    official_gate="NOT_CERTIFIED",
                ),
                indent=2,
            )
        )

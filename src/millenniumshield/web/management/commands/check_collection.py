"""Run the collector's local checks without recording intent or fetching data."""

from django.core.management.base import BaseCommand, CommandError

from millenniumshield.workers.collector import preflight


class Command(BaseCommand):
    help = "检查采集许可、磁盘与发布签名。不会启动采集或访问行情接口。"

    def handle(self, *args, **options):
        try:
            preflight()
        except ValueError as exc:
            raise CommandError(str(exc)) from None
        except OSError as exc:
            raise CommandError(f"检查本地文件权限（{type(exc).__name__}）") from None
        self.stdout.write("采集环境预检通过。未改变采集开关，未请求行情。")

import sys
import time

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import close_old_connections
from django.utils.timezone import now

from millenniumshield.web.models import Audit, Control, Job, Notice
from millenniumshield.workers import bark, collector, monitor, research, telegram

ROLES = {
    "monitor": (monitor, 15),
    "collector": (collector, 5),
    "telegram": (telegram, 2),
    "research": (research, 2),
    "bark": (bark, 15),
}


def lock(role):
    f = (settings.DATA / (role + ".lock")).open("a+b")
    try:
        if sys.platform == "win32":
            import msvcrt

            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        raise CommandError("同类服务已在运行")
    return f


class Command(BaseCommand):
    def add_arguments(self, p):
        p.add_argument("role", choices=ROLES)
        p.add_argument("--once", action="store_true")

    def handle(self, *a, **opts):
        role = opts["role"]
        module, period = ROLES[role]
        with lock(role):
            if role == "collector" and not opts["once"]:
                collector.apply_startup_intent()
            if role == "telegram":
                Notice.objects.filter(status="发送中").update(status="结果未知")
            if role == "research":
                Job.objects.filter(status="运行中").update(status="已中断")
            failures = 0
            while True:
                close_old_connections()
                try:
                    module.once()
                    failures = 0
                except Exception as e:
                    failures += 1
                    reason = type(e).__name__
                    if role == "collector" and isinstance(
                        e, collector.CollectionConfigError
                    ):
                        reason = str(e)
                    if (
                        type(e) is ValueError
                        and role == "collector"
                        and str(e)
                        in (
                            "滚动预算耗尽",
                            "磁盘空间不足",
                            "批次或版本变化",
                            "时钟阶跃",
                            "中断请求尚未核查",
                        )
                    ):
                        reason = str(e)
                    if role == "collector":
                        Control.objects.filter(enabled=True).update(
                            state="暂停 · " + reason, heartbeat=now()
                        )
                    if failures in (1, 5, 20):
                        Audit.objects.create(
                            action=role + " 异常", detail={"类型": reason}
                        )
                    if opts["once"]:
                        raise CommandError(reason) from None
                    self.stderr.write(role + " " + reason)
                if opts["once"]:
                    return
                time.sleep(min(period * 2 ** min(failures, 6), 300))

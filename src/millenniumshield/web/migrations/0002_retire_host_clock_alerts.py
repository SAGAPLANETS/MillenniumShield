"""Retire obsolete preflight alerts without claiming a successful collection."""

from django.db import migrations
from django.utils.timezone import now


def retire_clock_alerts(apps, schema_editor):
    db = schema_editor.connection.alias
    states = [
        "暂停 · 主机校时记录不可用",
        "暂停 · 主机校时记录过期或时钟阶跃",
        "暂停 · 主机时钟未同步",
        "暂停 · 时钟偏差超限",
    ]
    events = (
        apps.get_model("web", "Event")
        .objects.using(db)
        .filter(
            asset="VPS",
            code="SYSTEM",
            message__in=[f"VPS · 采集预检异常 · {state}" for state in states],
        )
    )
    apps.get_model("web", "Notice").objects.using(db).filter(
        event__in=events, status="待发送"
    ).update(status="已过期")
    events.filter(ended__isnull=True).update(ended=now())
    controls = (
        apps.get_model("web", "Control")
        .objects.using(db)
        .filter(pk=1, state__in=states)
    )
    controls.filter(enabled=True).update(state="等待预检")
    controls.filter(enabled=False).update(state="已停止")


class Migration(migrations.Migration):
    dependencies = (("web", "0001_initial"),)
    operations = (migrations.RunPython(retire_clock_alerts, migrations.RunPython.noop),)

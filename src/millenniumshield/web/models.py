from django.db import models as m
from django.utils.timezone import now


def money():
    return m.DecimalField(max_digits=36, decimal_places=14)


class Control(m.Model):
    enabled = m.BooleanField(default=False)
    epoch = m.PositiveIntegerField(default=0)
    state = m.CharField(max_length=100, default="已停止")
    heartbeat = m.DateTimeField(null=True)
    options = m.JSONField(default=dict)
    cursor = m.BigIntegerField(default=0)

    @property
    def display_state(self):
        # A still-running collector from an earlier deployment can write this again.
        if self.state in {
            "暂停 · 主机校时记录不可用",
            "暂停 · 主机校时记录过期或时钟阶跃",
            "暂停 · 主机时钟未同步",
            "暂停 · 时钟偏差超限",
        }:
            return "暂停 · 检测到旧版校时检查，请重建 collector 容器"
        return self.state

    @classmethod
    def read(cls):
        return cls.objects.get_or_create(pk=1)[0]


class Audit(m.Model):
    at = m.DateTimeField(default=now)
    action = m.CharField(max_length=100)
    detail = m.JSONField(default=dict)
    key = m.CharField(max_length=100, unique=True, null=True)


class Dataset(m.Model):
    name = m.CharField(max_length=70, primary_key=True)
    digest = m.CharField(max_length=64)
    counts = m.JSONField(default=dict)
    imported = m.DateTimeField(default=now)
    evidence = m.CharField(max_length=60, default="仅数据")


class Bar(m.Model):
    source = m.CharField(max_length=70)
    asset = m.CharField(max_length=45)
    interval = m.CharField(max_length=8)
    basis = m.CharField(max_length=12, default="TRADE")
    ts = m.BigIntegerField()
    rev = m.PositiveIntegerField(default=1)
    received = m.DateTimeField(null=True)
    available = m.DateTimeField(null=True)
    digest = m.CharField(max_length=64, default="")
    o = money()
    h = money()
    l = money()
    c = money()
    volume = money()

    class Meta:
        constraints = [
            m.UniqueConstraint(
                fields=["source", "asset", "interval", "basis", "ts", "rev"],
                name="unique_bar",
            )
        ]
        indexes = [m.Index(fields=["asset", "interval", "basis", "-ts"])]


class Point(m.Model):
    source = m.CharField(max_length=70)
    asset = m.CharField(max_length=45)
    kind = m.CharField(max_length=28)
    ts = m.BigIntegerField()
    received = m.DateTimeField(null=True)
    value = money()
    meta = m.JSONField(default=dict)

    class Meta:
        indexes = [
            m.Index(fields=["asset", "kind", "-ts"]),
            m.Index(fields=["source", "ts"]),
        ]


class Request(m.Model):
    at = m.DateTimeField(default=now, db_index=True)
    day = m.CharField(max_length=10, db_index=True)
    route = m.CharField(max_length=150)
    outcome = m.CharField(max_length=60, default="reserved")
    digest = m.CharField(max_length=64, default="")


class Batch(m.Model):
    day = m.CharField(max_length=10, primary_key=True)
    state = m.CharField(max_length=50, default="采集中")
    digest = m.CharField(max_length=64, default="")
    manifest = m.JSONField(default=dict)


class Event(m.Model):
    asset = m.CharField(max_length=45)
    code = m.CharField(max_length=60)
    level = m.CharField(max_length=15)
    message = m.TextField()
    started = m.DateTimeField(default=now)
    ended = m.DateTimeField(null=True)

    class Meta:
        constraints = [
            m.UniqueConstraint(
                fields=["asset", "code"],
                condition=m.Q(ended__isnull=True),
                name="single_active",
            )
        ]


class Notice(m.Model):
    key = m.CharField(max_length=130, unique=True)
    event = m.ForeignKey(Event, null=True, on_delete=m.PROTECT)
    text = m.TextField()
    status = m.CharField(max_length=20, default="待发送")
    created = m.DateTimeField(default=now)
    retry = m.DateTimeField(default=now)
    attempts = m.PositiveIntegerField(default=0)


class Job(m.Model):
    created = m.DateTimeField(default=now)
    updated = m.DateTimeField(auto_now=True)
    kind = m.CharField(max_length=32)
    args = m.JSONField(default=dict)
    status = m.CharField(max_length=20, default="等待")
    result = m.JSONField(default=dict)
    token = m.CharField(max_length=80, unique=True)


class LoginGuard(m.Model):
    tag = m.CharField(max_length=120, primary_key=True)
    since = m.DateTimeField(default=now)
    count = m.PositiveIntegerField(default=0)

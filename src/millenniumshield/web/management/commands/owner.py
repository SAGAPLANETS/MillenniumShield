import getpass
import secrets

import qrcode
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django_otp.plugins.otp_static.models import StaticDevice
from django_otp.plugins.otp_totp.models import TOTPDevice


class Command(BaseCommand):
    help = "Initialize the single administrator from a private terminal."

    @transaction.atomic
    def handle(self, **kw):
        User = get_user_model()
        if User.objects.exists():
            raise CommandError("已有账户")
        p = getpass.getpass("Password (12+): ")
        if len(p) < 12 or p != getpass.getpass("Repeat: "):
            raise CommandError("密码过短或两次输入不一致")
        u = User(username="owner", is_staff=True, is_superuser=True)
        validate_password(p, u)
        u.set_password(p)
        u.save()
        d = TOTPDevice.objects.create(user=u, name="MillenniumShield")
        qr = qrcode.QRCode(border=1)
        qr.add_data(d.config_url)
        qr.print_ascii(invert=True)
        if not d.verify_token(getpass.getpass("TOTP: ")):
            raise CommandError("验证码错误，初始化已回滚")
        recovery = StaticDevice.objects.create(user=u, name="offline")
        self.stdout.write("owner · 将以下一次性恢复码保存在离线位置")
        for _ in range(8):
            token = secrets.token_hex(8)
            recovery.token_set.create(token=token)
            self.stdout.write(token)

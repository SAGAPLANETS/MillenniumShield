"""Run on the offline build host. No private key is stored in this tree."""

import getpass
import os
import sys
from pathlib import Path

from cryptography.hazmat.primitives import serialization as ser
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1]
    key = Path(sys.argv[1]).expanduser().resolve()
    if key.is_relative_to(root):
        raise SystemExit("请选择工程之外的离线密钥路径")
    pwd = getpass.getpass("Offline key passphrase: ").encode()
    if len(pwd) < 16:
        raise SystemExit("口令至少 16 字符")
    if not key.exists():
        if getpass.getpass("Repeat: ").encode() != pwd:
            raise SystemExit("口令不一致")
        private = Ed25519PrivateKey.generate()
        with open(os.open(key, os.O_WRONLY | os.O_EXCL | os.O_CREAT, 0o600), "wb") as f:
            f.write(
                private.private_bytes(
                    ser.Encoding.PEM,
                    ser.PrivateFormat.PKCS8,
                    ser.BestAvailableEncryption(pwd),
                )
            )
    private = ser.load_pem_private_key(key.read_bytes(), password=pwd)
    sys.path.insert(0, str(root / "src"))
    os.environ["DJANGO_SETTINGS_MODULE"] = "millenniumshield.settings"
    import django

    django.setup()
    from millenniumshield.adapters.storage import bundle

    (root / "release.sig").write_text(private.sign(bundle()).hex(), encoding="ascii")
    print("MS_RELEASE_PUBLIC=" + private.public_key().public_bytes_raw().hex())

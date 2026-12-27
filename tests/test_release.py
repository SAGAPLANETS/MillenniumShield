import tempfile
from pathlib import Path
from unittest.mock import patch

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from django.test import SimpleTestCase

from millenniumshield.adapters.storage import verify_release
from scripts.init_compose import initialize
from scripts.sign_release import sign


class SignedDistributionTests(SimpleTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.env = self.root / ".env"
        for item in ("manage.py", "requirements.lock", "src/demo.py", "static/app.js"):
            path = self.root / item
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(b"test")
        (self.root / ".env.example").write_text(
            "MS_SECRET=\nMS_RELEASE_PUBLIC=\nMS_PUBLIC_OKX=0\n", encoding="utf-8"
        )
        self.private = Ed25519PrivateKey.generate()
        with patch("scripts.sign_release.signing_key", return_value=self.private):
            self.pin = sign(self.root).public_bytes_raw().hex()

    def test_first_install_and_repeated_init(self):
        initialize(self.root)
        first = self.env.read_bytes()
        self.assertIn(f"MS_RELEASE_PUBLIC={self.pin}".encode(), first)
        self.assertIn(b"MS_PUBLIC_OKX=0", first)
        self.assertNotIn(b"MS_SECRET=\n", first)
        initialize(self.root)
        self.assertEqual(first, self.env.read_bytes())
        with (
            self.settings(ROOT=self.root),
            patch.dict("os.environ", MS_RELEASE_PUBLIC=self.pin),
        ):
            verify_release()
            (self.root / "static/app.js").write_bytes(b"changed")
            with self.assertRaises(InvalidSignature):
                verify_release()

    def test_upgrade_pins_empty_key_only(self):
        saved = (
            "MS_SECRET=existing\nMS_PUBLIC_OKX=1\nMS_CSRF_ORIGIN=https://shield.test:18443\n"
            "MS_BOT_TOKEN=existing-test-value\nMS_DB_PASSWORD=existing-db\n"
        )
        for blank in ("", "MS_RELEASE_PUBLIC=\n", 'export MS_RELEASE_PUBLIC=""\n'):
            self.env.write_text(saved + blank, encoding="utf-8")
            initialize(self.root)
            self.assertEqual(
                self.env.read_text(encoding="utf-8"),
                saved + f"MS_RELEASE_PUBLIC={self.pin}\n",
            )

    def test_conflicting_identity_is_never_replaced(self):
        old = b"MS_RELEASE_PUBLIC=" + b"ab" * 32 + b"\n"
        self.env.write_bytes(old)
        with self.assertRaises(SystemExit):
            initialize(self.root)
        self.assertEqual(self.env.read_bytes(), old)
        sig = (self.root / "release.sig").read_bytes()
        with (
            patch(
                "scripts.sign_release.signing_key",
                return_value=Ed25519PrivateKey.generate(),
            ),
            self.assertRaises(SystemExit),
        ):
            sign(self.root)
        self.assertEqual((self.root / "release.sig").read_bytes(), sig)

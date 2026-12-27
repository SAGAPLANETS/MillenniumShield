"""Local Ed25519 release identity. No signing keys in the project or ZIPs."""

import ctypes
import getpass
import os
from pathlib import Path

from cryptography.hazmat.primitives import serialization as ser
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey


def _dpapi(data, *, protect):
    """Protect bytes for the current Windows user, without a desktop prompt."""
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("data", ctypes.c_void_p)]

    crypto = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    operation = crypto.CryptProtectData if protect else crypto.CryptUnprotectData
    operation.argtypes = [
        ctypes.POINTER(Blob),
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(Blob),
    ]
    operation.restype = wintypes.BOOL
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    buf = ctypes.create_string_buffer(data)
    source = Blob(len(data), ctypes.addressof(buf))
    result = Blob()
    try:
        if not operation(
            ctypes.byref(source), None, None, None, None, 1, ctypes.byref(result)
        ):
            raise ctypes.WinError(ctypes.get_last_error())
        return ctypes.string_at(result.data, result.size)
    finally:
        ctypes.memset(ctypes.addressof(buf), 0, len(buf))
        if result.data:
            ctypes.memset(result.data, 0, result.size)
            kernel.LocalFree(result.data)


def _create(path, content):
    with open(
        os.open(
            path,
            os.O_WRONLY | os.O_EXCL | os.O_CREAT | getattr(os, "O_BINARY", 0),
            0o600,
        ),
        "wb",
    ) as out:
        out.write(content)
        out.flush()
        os.fsync(out.fileno())


def signing_key(root, pem=None):
    if pem is None:
        if os.name != "nt":
            raise SystemExit(
                "非 Windows 打包机请指定 --signing-key 和工程外的加密 PEM 路径"
            )
        path = (
            Path(os.environ["LOCALAPPDATA"])
            / "MillenniumShield"
            / "Signing"
            / "release-ed25519.dpapi"
        ).resolve()
    else:
        path = Path(pem).expanduser().resolve()
    if path.is_relative_to(root.resolve()):
        raise SystemExit("签名私钥必须存放在工程外")
    if not path.exists() and (root / "release.pub").exists():
        raise SystemExit(
            "未找到已有发布密钥，已停止打包。请使用原打包账户或指定原密钥。"
        )

    if pem is None:
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            raw = Ed25519PrivateKey.generate().private_bytes_raw()
            sealed = _dpapi(raw, protect=True)
            if _dpapi(sealed, protect=False) != raw:
                raise SystemExit("无法验证本地密钥存储")
            _create(path, sealed)
        raw = _dpapi(path.read_bytes(), protect=False)
        return Ed25519PrivateKey.from_private_bytes(raw)

    password = getpass.getpass("Offline key passphrase: ").encode()
    if len(password) < 16:
        raise SystemExit("口令至少 16 字符")
    if not path.exists():
        if getpass.getpass("Repeat: ").encode() != password:
            raise SystemExit("口令不一致")
        _create(
            path,
            Ed25519PrivateKey.generate().private_bytes(
                ser.Encoding.PEM,
                ser.PrivateFormat.PKCS8,
                ser.BestAvailableEncryption(password),
            ),
        )
    private = ser.load_pem_private_key(path.read_bytes(), password=password)
    if not isinstance(private, Ed25519PrivateKey):
        raise SystemExit("需要 Ed25519 发布密钥")
    return private

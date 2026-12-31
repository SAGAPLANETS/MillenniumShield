"""Sign the release and verify the exact files in each allowlisted distribution."""

import argparse
import hashlib
import os
import zipfile
from pathlib import Path

from sign_release import manifest, sign

root = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser()
parser.add_argument("--signing-key", help="工程外的加密 Ed25519 PEM 路径")
public = sign(root, parser.parse_args().signing_key)
pin = public.public_bytes_raw().hex().encode("ascii")
out = root / "dist"
out.mkdir(exist_ok=True)
paths = [
    "manage.py",
    "requirements.lock",
    "release.sig",
    "release.pub",
    "README.md",
    "Start.cmd",
    "Admin.cmd",
    "Containerfile",
    "compose.yaml",
    ".containerignore",
    ".dockerignore",
    ".env.example",
    "deploy/podman/init.sql",
    "deploy/podman/nginx-stream.conf",
    ".gitignore",
]
for folder in ["deploy", "scripts", "src", "static", "knowledge_base", "docs", "tests"]:
    for f in (root / folder).rglob("*"):
        if not f.is_file() or f.is_symlink() or "__pycache__" in f.parts:
            continue
        if f.suffix not in {
            ".py",
            ".css",
            ".js",
            ".svg",
            ".html",
            ".ps1",
            ".sh",
            ".txt",
            ".md",
            ".json",
            ".service",
            ".example",
        }:
            continue
        paths.append(f.relative_to(root).as_posix())


def package(target, files):
    tmp = target.with_suffix(".tmp")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        for name, source in sorted(files.items()):
            f = root / source
            if f.is_symlink() or not f.resolve().is_relative_to(root):
                raise ValueError(source)
            info = zipfile.ZipInfo(name)
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            payload = f.read_bytes()
            if name in (".env.example", "deploy/shield.env.example"):
                payload = b"".join(
                    b"MS_RELEASE_PUBLIC=" + pin + b"\n"
                    if line.startswith(b"MS_RELEASE_PUBLIC=")
                    else line
                    for line in payload.splitlines(keepends=True)
                )
            z.writestr(info, payload, compress_type=zipfile.ZIP_DEFLATED)
    with zipfile.ZipFile(tmp) as z:
        if z.testzip() or sorted(z.namelist()) != sorted(files):
            raise ValueError("ZIP verification failed")
        if z.read("release.pub").strip() != pin:
            raise ValueError("Published release key mismatch")
        if b"MS_RELEASE_PUBLIC=" + pin not in z.read(".env.example").splitlines():
            raise ValueError("Missing public key in .env.example")
        public.verify(
            bytes.fromhex(z.read("release.sig").decode("ascii")),
            manifest(z.namelist(), z.read),
        )
    os.replace(tmp, target)
    print(target.name, len(files), "files")


target = out / "MillenniumShield-linux.zip"
package(target, {name: name for name in paths})

podman = out / "MillenniumShield-podman.zip"
required = {
    "Containerfile",
    "compose.yaml",
    "manage.py",
    "requirements.lock",
    ".env.example",
    ".containerignore",
    ".dockerignore",
    ".gitignore",
    "deploy/podman/init.sql",
    "deploy/podman/entrypoint.sh",
    "deploy/podman/health.py",
    "deploy/podman/nginx-stream.conf",
    "deploy/podman/README.md",
    "deploy/README.md",
    "scripts/init_compose.py",
    "scripts/upgrade_podman.py",
    "scripts/render_nginx.py",
    "release.sig",
    "release.pub",
    "docs/audits/V1_0_CLOSEOUT_SUMMARY.json",
}
required.update(
    name for name in paths if name.startswith(("src/", "static/", "knowledge_base/"))
)
package(
    podman,
    {**{name: name for name in required}, "README.md": "deploy/podman/QUICKSTART.md"},
)
podman_hash = hashlib.sha256(podman.read_bytes()).hexdigest()
(out / "SHA256SUMS-podman.txt").write_bytes(
    f"{podman_hash}  {podman.name}\n".encode("ascii")
)

checksums = []
for item in (target, out / "market-history.jsonl.gz"):
    if item.is_file() and not item.is_symlink():
        with item.open("rb") as f:
            digest = hashlib.file_digest(f, "sha256").hexdigest()
        checksums.append(f"{digest}  {item.name}\n")
(out / "SHA256SUMS.txt").write_bytes("".join(checksums).encode("ascii"))
print(podman_hash, podman.name)
print("".join(checksums), end="")

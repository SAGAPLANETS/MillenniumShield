"""Build a source-only distribution with a file allowlist."""

import hashlib
import os
import zipfile
from pathlib import Path

root = Path(__file__).resolve().parents[1]
out = root / "dist"
out.mkdir(exist_ok=True)
paths = [
    "manage.py",
    "requirements.lock",
    "README.md",
    "Start.cmd",
    "Admin.cmd",
    ".gitignore",
]
for folder in ["deploy", "scripts", "src", "static", "knowledge_base", "docs", "tests"]:
    for f in (root / folder).rglob("*"):
        if not f.is_file() or f.is_symlink() or "__pycache__" in f.parts:
            continue
        if (
            f.suffix
            not in {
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
            }
            and f.name != "Caddyfile"
        ):
            continue
        paths.append(f.relative_to(root).as_posix())
if (root / "release.sig").is_file():
    paths.append("release.sig")
target = out / "MillenniumShield-linux.zip"
with zipfile.ZipFile(target.with_suffix(".tmp"), "w", zipfile.ZIP_DEFLATED) as z:
    for name in sorted(paths):
        f = root / name
        if f.is_symlink() or not f.resolve().is_relative_to(root):
            raise ValueError(name)
        info = zipfile.ZipInfo(name)
        info.create_system = 3
        info.external_attr = 0o100644 << 16
        z.writestr(info, f.read_bytes(), compress_type=zipfile.ZIP_DEFLATED)
with zipfile.ZipFile(target.with_suffix(".tmp")) as z:
    if z.testzip() or len(z.namelist()) != len(set(paths)):
        raise ValueError("ZIP verification failed")
os.replace(target.with_suffix(".tmp"), target)
checksums = []
for item in (target, out / "market-history.jsonl.gz"):
    if item.is_file() and not item.is_symlink():
        with item.open("rb") as f:
            digest = hashlib.file_digest(f, "sha256").hexdigest()
        checksums.append(f"{digest}  {item.name}\n")
(out / "SHA256SUMS.txt").write_bytes("".join(checksums).encode("ascii"))
print(len(paths), "files", *checksums, sep="\n")

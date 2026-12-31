"""Stage a verified Podman ZIP and update files in the current deployment."""

import argparse
import hashlib
import shutil
import tempfile
import zipfile
from pathlib import Path


def upgrade(root, archive, sha256):
    protected = {".env", ".podman", "compose.yaml"}
    if not ((root / ".env").is_file() and (root / ".podman").is_dir()
            and (root / "compose.yaml").is_file() and (root / "Containerfile").is_file()):
        raise ValueError("请在原 Podman 部署目录执行")
    with tempfile.TemporaryDirectory() as tmp, archive.open("rb") as stream:
        digest = hashlib.sha256()
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
        if digest.hexdigest() != sha256.lower():
            raise ValueError("ZIP SHA-256 不匹配")
        stage = Path(tmp)
        with zipfile.ZipFile(stream) as package:
            package.extractall(stage)
        for name in ("compose.yaml", "Containerfile", "release.pub", "release.sig", "manage.py"):
            if not (stage / name).is_file():
                raise ValueError(f"部署包缺少 {name}")
        (stage / "compose.yaml").unlink()
        files = []
        for path in stage.rglob("*"):
            rel = path.relative_to(stage)
            if rel.parts[0] in protected or not path.is_file():
                continue
            target = root / rel
            # Reject links into private data even when the ZIP uses an ordinary source path.
            if target.resolve() != target or target.is_symlink():
                raise ValueError(f"目标路径含符号链接 {rel}")
            if target.exists() and (not target.is_file() or target.stat().st_nlink > 1):
                raise ValueError(f"目标不是独立普通文件 {rel}")
            files.append((path, target))
        for path, target in files:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, target)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("sha256")
    args = parser.parse_args()
    upgrade(Path.cwd().resolve(), args.archive, args.sha256)
    print("源码已更新，原 .env、.podman/ 和 compose.yaml 已保留。请按手册重建应用服务。")

"""Sign on the build host. Only the public key and signature leave this host."""

import argparse
import hashlib
import json
import os
import tempfile
from pathlib import Path

if __package__:
    from .release_keys import signing_key
else:
    from release_keys import signing_key


def manifest(names, read):
    # Match adapters.storage.bundle() on the deployed files, including sort order.
    items = {
        name: hashlib.sha256(read(name)).hexdigest()
        for name in names
        if name in {"manage.py", "requirements.lock"}
        or name.startswith(("src/", "static/", "knowledge_base/"))
    }
    return json.dumps(items, sort_keys=True).encode()


def publish(root, name, data):
    with tempfile.NamedTemporaryFile(dir=root, delete=False) as output:
        output.write(data)
    temp = Path(output.name)
    temp.chmod(0o644)
    os.replace(temp, root / name)


def sign(root, pem=None):
    key = signing_key(root, pem)
    public = key.public_key()
    pin = public.public_bytes_raw().hex()
    previous = root / "release.pub"
    if previous.exists() and previous.read_text(encoding="ascii").strip() != pin:
        raise SystemExit("本机密钥与已有 release.pub 不匹配，未替换已有发布身份。")

    names = ["manage.py", "requirements.lock"]
    for folder in ("src", "static", "knowledge_base"):
        for path in (root / folder).rglob("*"):
            if path.is_symlink():
                raise ValueError(f"不允许签署符号链接 {path}")
            if (
                path.is_file()
                and "__pycache__" not in path.parts
                and path.suffix != ".pyc"
            ):
                names.append(path.relative_to(root).as_posix())
    content = manifest(names, lambda name: (root / name).read_bytes())
    signature = key.sign(content)
    public.verify(signature, content)
    publish(root, "release.pub", (pin + "\n").encode("ascii"))
    publish(root, "release.sig", (signature.hex() + "\n").encode("ascii"))
    print(f"MS_RELEASE_PUBLIC={pin}")
    return public


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("pem", nargs="?", help="工程外的加密 Ed25519 PEM 路径")
    sign(Path(__file__).resolve().parents[1], parser.parse_args().pem)

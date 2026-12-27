"""Create local Podman configuration without replacing existing credentials."""

import os
import re
import secrets
import tempfile
from pathlib import Path


def pin_public_key(text, public):
    pattern = re.compile(
        r"(?m)^[ \t]*(?:export[ \t]+)?MS_RELEASE_PUBLIC[ \t]*=([^\r\n]*)"
    )
    matches = list(pattern.finditer(text))
    if len(matches) > 1:
        raise SystemExit("MS_RELEASE_PUBLIC 重复定义，请先核对部署配置。")
    if not matches:
        return text.rstrip("\r\n") + f"\nMS_RELEASE_PUBLIC={public}\n"
    value = matches[0][1].split("#", 1)[0].strip().strip("\"'")
    if value:
        if value.lower() != public:
            raise SystemExit(
                "已有 MS_RELEASE_PUBLIC 与新包不匹配，未修改配置。请核实发布来源。"
            )
        return text
    return pattern.sub(f"MS_RELEASE_PUBLIC={public}", text)


def replace_config(env, text):
    with tempfile.NamedTemporaryFile(
        mode="w", dir=env.parent, delete=False, encoding="utf-8", newline="\n"
    ) as staged:
        staged.write(text)
    path = Path(staged.name)
    try:
        path.chmod(0o600)
        os.replace(path, env)
    finally:
        path.unlink(missing_ok=True)


def initialize(root):
    private = root / ".podman"
    private.mkdir(mode=0o700, exist_ok=True)
    mount = private / "import"
    mount.mkdir(exist_ok=True)
    mount.chmod(0o755)

    env = root / ".env"
    template = (root / ".env.example").read_text(encoding="utf-8")
    public = (root / "release.pub").read_text(encoding="ascii").strip()
    signature = (root / "release.sig").read_text(encoding="ascii").strip()
    if not re.fullmatch("[0-9a-f]{64}", public) or not re.fullmatch(
        "[0-9a-f]{128}", signature
    ):
        raise SystemExit("发布文件格式错误，请使用完整签名包。")
    template = pin_public_key(template, public)
    if env.is_symlink():
        raise SystemExit("请直接使用部署目录中的 .env 文件。")
    try:
        fd = os.open(env, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        original = env.read_text(encoding="utf-8-sig")
        updated = pin_public_key(original, public)
        entries = {
            line.split("=", 1)[0].strip().removeprefix("export ")
            for line in updated.splitlines()
            if "=" in line
        }
        missing = [
            line
            for line in template.splitlines()
            if "=" in line
            and not line.startswith("#")
            and line.split("=", 1)[0] not in entries
        ]
        if missing:
            updated += "\n" + "\n".join(missing) + "\n"
        if updated != original:
            replace_config(env, updated)
        print("Existing credentials preserved. Release public key configured.")
        return
    for key in ("MS_SECRET", "MS_DB_ADMIN_PASSWORD", "MS_DB_PASSWORD"):
        template = template.replace(f"{key}=\n", f"{key}={secrets.token_hex(48)}\n")
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as out:
        out.write(template)
    print("Created private .env. External services are disabled.")


if __name__ == "__main__":
    initialize(Path(__file__).resolve().parents[1])

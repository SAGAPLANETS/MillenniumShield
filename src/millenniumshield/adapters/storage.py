import hashlib
import json
import os
import zipfile

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from django.conf import settings
from django.utils.timezone import now

from ..web.models import Batch, Dataset, Request
from .importer import sha


def bundle():
    files = [settings.ROOT / "manage.py", settings.ROOT / "requirements.lock"]
    for folder in ("src", "static", "knowledge_base"):
        files.extend(
            x
            for x in (settings.ROOT / folder).rglob("*")
            if x.is_file() and "__pycache__" not in x.parts and x.suffix != ".pyc"
        )
    return json.dumps(
        {x.relative_to(settings.ROOT).as_posix(): sha(x) for x in sorted(files)},
        sort_keys=True,
    ).encode()


def verify_release():
    pub = Ed25519PublicKey.from_public_bytes(
        bytes.fromhex(os.environ["MS_RELEASE_PUBLIC"])
    )
    message = bundle()
    pub.verify(
        bytes.fromhex((settings.ROOT / "release.sig").read_text().strip()), message
    )
    return hashlib.sha256(message).hexdigest()


def raw(day):
    return settings.DATA / "receipts" / day


def verify_archive(path, expected):
    with zipfile.ZipFile(path) as z:
        if len(z.namelist()) != len(expected) + 1 or set(z.namelist()) != set(
            expected
        ) | {"manifest.json"}:
            raise ValueError("文件清单异常")
        if json.loads(z.read("manifest.json")) != expected:
            raise ValueError("摘要清单不符")
        for key, value in expected.items():
            with z.open(key) as f:
                if hashlib.file_digest(f, "sha256").hexdigest() != value:
                    raise ValueError("内容损坏")


def seal(day):
    if day >= now().date().isoformat():
        raise ValueError("进行中批次不可封存")
    b = Batch.objects.get(pk=day)
    target = settings.DATA / "archives" / f"{day}.zip"
    target.parent.mkdir(exist_ok=True)
    if b.state == "已封存":
        if sha(target) != b.digest:
            raise ValueError("封存包已改变")
        verify_archive(target, b.manifest["files"])
        return
    b.state = "待核验"
    b.save()
    reqs = Request.objects.filter(day=day)
    if reqs.filter(outcome="reserved").exists():
        raise ValueError("中断请求尚未核查")
    items = {f"{r.pk}.json": r.digest for r in reqs.exclude(digest="")}
    folder = raw(day)
    if not items or set(items) != {p.name for p in folder.glob("*.json")}:
        raise ValueError("凭证缺失或多余")
    tmp = target.with_suffix(".tmp")
    with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED) as z:
        for name in items:
            z.write(folder / name, name)
        z.writestr("manifest.json", json.dumps(items, sort_keys=True))
    verify_archive(tmp, items)
    with tmp.open("rb+") as f:
        os.fsync(f.fileno())
    tmp.replace(target)
    b.digest = sha(target)
    b.state = "已封存"
    b.manifest = {
        **b.manifest,
        "files": items,
        "requests": reqs.count(),
        "success": reqs.filter(outcome="ok").count(),
    }
    b.save()
    for name, digest in items.items():
        f = folder / name
        if f.is_file() and sha(f) == digest:
            f.unlink()


def import_receipts(src):
    """Operator supplies an unpacked v1 directory. Persist only verified files."""
    root = src.resolve(strict=True)
    summary = json.loads(
        (settings.ROOT / "docs/audits/V1_0_CLOSEOUT_SUMMARY.json").read_text(
            encoding="utf8"
        )
    )
    record = next(
        (r for r in summary["completed_7_days"] if r["run_id"] == root.name), None
    )
    if not record:
        raise ValueError("未知批次")
    data = Dataset.objects.get(pk=root.name)
    sums = root / "SHA256SUMS.txt"
    if (
        sha(root / "step02.sqlite") != data.digest
        or sha(root / "result.json") != record["result_json_sha256"]
    ):
        raise ValueError("原始记录不匹配")
    if record["sealed_marker"]:
        marker = json.loads((root / "SEALED.json").read_text(encoding="utf8"))
        if marker["run_id"] != root.name or marker["sha256sums_sha256"] != sha(sums):
            raise ValueError("封条不匹配")
    items = {}
    for line in sums.read_text(encoding="utf-8-sig").splitlines():
        digest, key = line.split("  ", 1)
        f = (root / key).resolve(strict=True)
        if (
            not f.is_relative_to(root)
            or f.relative_to(root).as_posix() != key
            or key in items
            or not f.is_file()
            or sha(f) != digest
        ):
            raise ValueError("凭证校验失败")
        items[key] = digest
    if record["sealed_marker"] and len(items) != record["sealed_file_count"]:
        raise ValueError("数量异常")
    if not {"step02.sqlite", "result.json"} <= items.keys():
        raise ValueError("清单缺少关键文件")
    dest = settings.DATA / "archives" / f"{root.name}.zip"
    dest.parent.mkdir(exist_ok=True)
    if not dest.exists():
        tmp = dest.with_suffix(".tmp")
        with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED) as z:
            for name in items:
                z.write(root / name, name)
            z.writestr("manifest.json", json.dumps(items))
        verify_archive(tmp, items)
        tmp.replace(dest)
    else:
        verify_archive(dest, items)
    data.evidence = (
        "封条及清单已核验" if record["sealed_marker"] else "清单已核验 · 无原子封条"
    )
    data.save()

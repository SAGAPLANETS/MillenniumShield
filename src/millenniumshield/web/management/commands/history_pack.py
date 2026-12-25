"""Portable normalized rows only. No raw HTTP bodies, runtime settings or accounts."""

import gzip
import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from millenniumshield.adapters.importer import save_rows, sha
from millenniumshield.web.models import Bar, Dataset, Point

FIELDS = {
    Bar: "source basis rev received available digest asset interval ts o h l c volume",
    Point: "source asset kind ts received value meta",
}


def export(path):
    temp = path.with_suffix(".partial")
    with gzip.open(temp, "xt", encoding="utf-8", compresslevel=5) as f:
        for d in Dataset.objects.order_by("imported"):
            f.write(
                json.dumps(dict(name=d.pk, digest=d.digest, counts=d.counts)) + "\n"
            )
            for model, fields in FIELDS.items():
                qs = (
                    model.objects.filter(source=d.pk)
                    .order_by("pk")
                    .values_list(*fields.split())
                )
                f.write(str(qs.count()) + "\n")
                for row in qs.iterator(chunk_size=4000):
                    f.write(json.dumps(row, default=str, separators=(",", ":")) + "\n")
    temp.replace(path)


@transaction.atomic
def restore(path, digest):
    if sha(path) != digest:
        raise CommandError("归档摘要不符")
    with gzip.open(path, "rt", encoding="utf-8") as f:
        for head in f:
            ds = json.loads(head)
            name = ds["name"]
            if name != "history" and (
                len(name) != 32 or not all(c in "0123456789abcdef" for c in name)
            ):
                raise CommandError("来源异常")
            if Dataset.objects.filter(pk=name).exists():
                raise CommandError("已存在同名研究数据集，取消导入")
            nrows = 0
            for model, fields in FIELDS.items():
                count = int(f.readline())
                if not 0 <= count <= 5000000:
                    raise CommandError("行数异常")

                def rows():
                    for _ in range(count):
                        row = json.loads(f.readline())
                        if row[0] != name:
                            raise CommandError("混入了不同的数据源")
                        if model == Point:
                            row[-1] = json.dumps(row[-1])
                        yield row

                save_rows(model, fields, rows())
                nrows += count
            if nrows != sum(ds["counts"].values()):
                raise CommandError("行数不符")
            Dataset.objects.create(name=name, digest=ds["digest"], counts=ds["counts"])


class Command(BaseCommand):
    def add_arguments(self, p):
        p.add_argument("action", choices=("export", "restore"))
        p.add_argument("path", type=Path)
        p.add_argument("--sha256")

    def handle(self, **opts):
        path = opts["path"]
        if opts["action"] == "export":
            if path.exists():
                raise CommandError("文件已存在")
            export(path)
        else:
            restore(path, opts["sha256"])
        self.stdout.write(sha(path))

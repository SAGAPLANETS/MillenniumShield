"""Render the Nginx stream server block for a private HTTP upstream."""

import argparse
import re
from ipaddress import ip_network
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def render(root, upstream, *, listen_port=18780, allow=()):
    if not 1 <= listen_port <= 65535:
        raise ValueError("监听端口必须在 1 到 65535 之间")
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]*:[0-9]{1,5}", upstream) or not (
        1 <= int(upstream.rsplit(":", 1)[1]) <= 65535
    ):
        raise ValueError("--upstream 请使用 主机名:端口，例如 web:8780")
    stream = (root / "deploy/podman/nginx-stream.conf").read_text(encoding="utf-8")
    stream = stream.replace("listen 18780;", f"listen {listen_port};")
    rules = []
    for address in allow:
        network = ip_network(address, strict=True)
        if not network.prefixlen or "%" in address:
            raise ValueError("请指定实际客户端 IP 或受信的网段")
        rules.append(f"    allow {network};")
    if rules:
        stream = stream.replace("    deny all;", "\n".join([*rules, "    deny all;"]))
    return stream.replace("web:8780", upstream)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--upstream", default="web:8780")
    parser.add_argument("--listen-port", type=int, default=18780)
    parser.add_argument("--allow", action="append", default=[], help="额外允许的可信客户端 IP 或 CIDR，可重复指定")
    args = parser.parse_args()
    try:
        print(render(ROOT, args.upstream, listen_port=args.listen_port, allow=args.allow), end="")
    except (ValueError, OSError) as exc:
        parser.error(str(exc))

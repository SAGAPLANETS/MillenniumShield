"""Read-only 60s OKX public WebSocket smoke. No API keys or order paths."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import json
import platform
import socket
import ssl
import sys
import time
from pathlib import Path

import websockets
from websockets.asyncio.client import connect

URL = "wss://ws.okx.com/ws/v5/public"
SUBS = [{"channel": channel, "instId": inst} for inst in
        ("BTC-USDT-SWAP", "ETH-USDT-SWAP") for channel in ("trades", "mark-price")]
KEYS = {f"{a['instId']}:{a['channel']}" for a in SUBS}


def stamp():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def process(raw, report):
    if raw == "pong":
        report["pongs"] += 1
        return
    try:
        msg = json.loads(raw)
    except (TypeError, ValueError):
        report["bad_frames"] += 1
        return
    if not isinstance(msg, dict):
        report["bad_frames"] += 1
        return
    if msg.get("event") == "error":
        raise RuntimeError("OKX_SUBSCRIPTION_ERROR: " + str(msg)[:400])
    arg = msg.get("arg")
    if not isinstance(arg, dict):
        return
    key = f"{arg.get('instId')}:{arg.get('channel')}"
    if key not in KEYS:
        return
    if msg.get("event") == "subscribe":
        report["ack"][key] = True
        return
    data = msg.get("data")
    if not isinstance(data, list) or not data:
        return
    for item in data:
        if not isinstance(item, dict) or item.get("instId") != arg.get("instId"):
            report["bad_frames"] += 1
            return
        try:
            price = Decimal(str(item.get("px" if arg["channel"] == "trades" else "markPx")))
            ts = str(item["ts"])
            if not price.is_finite() or price <= 0 or not (
                len(ts) == 13 and ts.isascii() and ts.isdecimal()
            ):
                raise ValueError("INVALID_PRICE_OR_TIMESTAMP")
        except (ValueError, KeyError, TypeError, InvalidOperation):
            report["bad_frames"] += 1
            return
    report["counts"][key] += len(data)
    report["first_seen"].setdefault(key, stamp())
    report["last_seen"][key] = stamp()
    if key not in report["samples"]:
        report["samples"][key] = {
            "received_at_utc": stamp(),
            "sha256": hashlib.sha256(raw.encode("utf-8")).hexdigest(),
            "raw": raw[:8192],
        }


async def collect(report):
    report["phase"] = "CONNECT"
    # One connection, exact official endpoint, no proxy/fallback, CA+hostname validation.
    async with connect(URL, ssl=ssl.create_default_context(), proxy=None,
                       open_timeout=12, close_timeout=5, ping_interval=None,
                       max_size=262144) as ws:
        report["connected_at_utc"] = stamp()
        report["phase"] = "SUBSCRIBE"
        await ws.send(json.dumps({"id": "shield-step10b-smoke",
                                  "op": "subscribe", "args": SUBS}))
        report["sent"] = len(SUBS)
        report["phase"] = "CAPTURE"
        started = time.monotonic()
        outstanding_ping = False
        while time.monotonic() - started < 60:
            remaining = 60 - (time.monotonic() - started)
            try:
                raw = await asyncio.wait_for(ws.recv(), timeout=min(20, remaining))
            except asyncio.TimeoutError:
                if time.monotonic() - started >= 60:
                    break
                if outstanding_ping:
                    raise TimeoutError("OKX_APPLICATION_PONG_TIMEOUT")
                await ws.send("ping")  # OKX text heartbeat, NOT WS protocol ping
                report["pings"] += 1
                outstanding_ping = True
                continue
            if not isinstance(raw, str):
                report["bad_frames"] += 1
                continue
            report["frames"] += 1
            process(raw, report)
            if raw == "pong":
                outstanding_ping = False
        report["capture_seconds"] = round(time.monotonic() - started, 3)


def main():
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", default="evidence/step10b_ws_smoke.json")
    args = parser.parse_args()
    report = dict(status="LIVE_SMOKE_FAIL", phase="INIT", endpoint=URL,
                  started_utc=stamp(), python=sys.version, os=platform.platform(),
                  websockets_version=websockets.__version__,
                  sent=0, frames=0, pings=0, pongs=0, bad_frames=0,
                  ack={k: False for k in sorted(KEYS)},
                  counts={k: 0 for k in sorted(KEYS)},
                  first_seen={}, last_seen={}, samples={}, errors=[], capture_seconds=0)
    t0 = time.monotonic()
    try:
        asyncio.run(collect(report))
        if (all(report["ack"].values()) and
                all(n > 0 for n in report["counts"].values()) and
                report["capture_seconds"] >= 59.9 and report["bad_frames"] == 0):
            report["status"] = "LIVE_SMOKE_PASS"
        else:
            report["errors"].append("INCOMPLETE_FOUR_STREAMS_OR_ACKS_OR_DURATION")
    except Exception as exc:
        report["capture_seconds"] = round(time.monotonic() - t0, 3)
        if isinstance(exc, socket.gaierror):
            report["status"] = "BLOCKED_ENVIRONMENT"
            kind = "DNS"
        elif isinstance(exc, (ssl.SSLError, OSError)):
            report["status"] = "BLOCKED_ENVIRONMENT"
            kind = "TLS_OR_NETWORK"
        else:
            kind = type(exc).__name__
        report["errors"].append({"phase": report["phase"], "kind": kind,
                                 "detail": str(exc)[:500]})
    report["finished_utc"] = stamp()
    path = Path(args.output)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", "utf-8")
    print(json.dumps({"status": report["status"], "counts": report["counts"],
                      "errors": report["errors"]}, ensure_ascii=False))
    return 0 if report["status"] == "LIVE_SMOKE_PASS" else 2


if __name__ == "__main__":
    raise SystemExit(main())

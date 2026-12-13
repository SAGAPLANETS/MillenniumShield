"""Repo-controlled bounded public HTTPS GET client with Retry-After and permit gate (Stage 4 FCR-1).

Derived cleanly from out-of-repo historical MS_P0_PUBLIC_REST_20261130/run_public_rest_once.py
(the original external script remains strictly untouched). Refuses unmocked real network I/O
unless an active claimed permit token is supplied.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import http.client
import os
from typing import Callable

if __package__:
    from . import rest_backoff
else:
    import rest_backoff


DEFAULT_HOST = 'www.okx.com'
DEFAULT_CAP_BYTES = 2 * 1024 * 1024
DEFAULT_TIMEOUT_SECONDS = 5


@dataclass(frozen=True)
class HttpAuthorizationToken:
    """Lookup fields for the persisted grant and its single-use worker claim."""

    grant_id: str
    run_id: str
    sequence: int
    target: str
    host: str = DEFAULT_HOST
    slot_claimed: bool = True
    approval_record: str | None = None


@dataclass(frozen=True)
class HttpReadResult:
    """Structured result of one bounded HTTP GET including Retry-After header."""

    status: int | None
    http_date: str | None
    retry_after: str | None
    content_encoding: str
    bytes_received: int
    error: str | None


def parse_retry_after_header(
    header_value: str | None,
    *,
    now_utc: datetime | None = None,
    max_seconds: float = rest_backoff.MAX_WAIT_SECONDS,
) -> dict:
    """Parse HTTP Retry-After header across integer seconds, HTTP-date, absent, invalid, and over-max."""
    clock = now_utc if now_utc is not None else datetime.now(timezone.utc)
    kind, seconds = rest_backoff.parse_retry_after(header_value, clock)
    exceeds_max = kind == 'VALID' and seconds is not None and seconds > max_seconds
    return {
        'kind': kind,
        'raw': None if header_value is None else str(header_value),
        'seconds': seconds,
        'exceeds_max': exceeds_max,
    }


def validate_auth_token(token: HttpAuthorizationToken | None, *, host: str, target: str) -> HttpAuthorizationToken:
    """Fail closed unless an active claimed permit token authorizes this exact host and target."""
    if not isinstance(token, HttpAuthorizationToken):
        raise PermissionError('LIVE_HTTP_AUTHORIZATION_REQUIRED')
    if (
        token.slot_claimed is not True
        or not isinstance(token.grant_id, str)
        or token.run_id != token.grant_id
        or type(token.sequence) is not int
        or token.sequence < 1
        or token.approval_record != f'LIVE:{token.grant_id}:{token.sequence:03d}'
        or token.host != host
        or host != DEFAULT_HOST
        or token.target != target
    ):
        raise PermissionError('LIVE_HTTP_AUTHORIZATION_INVALID')
    return token


def read_http(
    target: str,
    emit: Callable[[bytes], object],
    mark_sent: Callable[[], object],
    *,
    host: str = DEFAULT_HOST,
    cap: int = DEFAULT_CAP_BYTES,
    timeout: int | float = DEFAULT_TIMEOUT_SECONDS,
    auth_token: HttpAuthorizationToken | None = None,
) -> HttpReadResult:
    """Send one HTTPS GET after consuming its persisted worker claim."""
    from development.collectors import rest_live_permit

    token = validate_auth_token(auth_token, host=host, target=target)
    rest_live_permit.ordinary_desktop()
    ledger = rest_live_permit.Ledger(token.grant_id)
    ledger.authorize_send(token.sequence, target, os.getppid())
    connection = http.client.HTTPSConnection(host, 443, timeout=timeout)

    try:
        connection.request(
            'GET',
            target,
            headers={
                'Accept': 'application/json',
                'Accept-Encoding': 'identity',
                'Connection': 'close',
            },
        )
        mark_sent()
        with connection.getresponse() as response:
            date = response.getheader('Date')
            retry_after = response.getheader('Retry-After')
            encoding = response.getheader('Content-Encoding', 'identity')
            error = None
            received = 0
            try:
                while received <= cap:
                    chunk = response.read(min(16_384, cap + 1 - received))
                    if not chunk:
                        break
                    emit(chunk)
                    received += len(chunk)
            except http.client.IncompleteRead as exc:
                if exc.partial:
                    emit(exc.partial)
                    received += len(exc.partial)
                error = 'INCOMPLETE_HTTP_BODY'
            except (OSError, http.client.HTTPException) as exc:
                error = type(exc).__name__
            if received > cap:
                error = 'BODY_LIMIT'
            elif error is None and getattr(response, 'length', None) not in (None, 0):
                error = 'INCOMPLETE_HTTP_BODY'
            elif (encoding or 'identity').lower() != 'identity':
                error = 'UNEXPECTED_CONTENT_ENCODING'
            return HttpReadResult(
                status=response.status,
                http_date=date,
                retry_after=retry_after,
                content_encoding=encoding,
                bytes_received=received,
                error=error,
            )
    finally:
        connection.close()

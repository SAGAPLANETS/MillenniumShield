"""Repo-controlled bounded public HTTPS GET client with Retry-After and permit gate (Stage 4 FCR-1).

Derived cleanly from out-of-repo historical MS_P0_PUBLIC_REST_20261130/run_public_rest_once.py
(the original external script remains strictly untouched). Refuses unmocked real network I/O
unless an active claimed permit token is supplied.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import http.client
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
    """Proof that the caller claimed an active ledger slot before invoking HTTP I/O."""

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
        or not token.grant_id.strip()
        or not isinstance(token.run_id, str)
        or not token.run_id.strip()
        or type(token.sequence) is not int
        or token.sequence < 1
        or token.host != host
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
    gate_verifier: Callable[[HttpAuthorizationToken], object] | None = None,
    connection_factory: Callable[[str, int, int | float], object] | None = None,
) -> HttpReadResult:
    """Execute one explicit HTTPS GET without redirects or implicit retries.

    Real network connections (`connection_factory is None`) require BOTH a verified
    claimed `HttpAuthorizationToken` AND an explicit live `gate_verifier` callback
    (re-checking ledger slot claim, revocation, and clock preflight right before send),
    refusing calls fail-closed otherwise.
    """
    if not isinstance(target, str) or not target.startswith('/'):
        raise ValueError('HTTP_RELATIVE_TARGET_REQUIRED')
    if connection_factory is None:
        tok = validate_auth_token(auth_token, host=host, target=target)
        if not callable(gate_verifier):
            raise PermissionError('LIVE_HTTP_GATE_VERIFIER_REQUIRED')
        gate_verifier(tok)
        connection = http.client.HTTPSConnection(host, 443, timeout=timeout)
    else:
        if auth_token is not None:
            tok = validate_auth_token(auth_token, host=host, target=target)
            if callable(gate_verifier):
                gate_verifier(tok)
        elif callable(gate_verifier):
            raise PermissionError('LIVE_HTTP_AUTHORIZATION_REQUIRED')
        connection = connection_factory(host, 443, timeout)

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

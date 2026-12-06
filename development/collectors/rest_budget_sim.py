"""Offline 24-hour public REST request-budget simulator for sustained BTC/ETH collection (Q-04b)."""

from __future__ import annotations

import math


DEFAULT_DURATION_SECONDS = 86400
DEFAULT_MAX_GETS = 12500
DEFAULT_ASSETS = 2
DEFAULT_FAST_INTERVAL_SECONDS = 75
DEFAULT_SLOW_INTERVAL_SECONDS = 900
DEFAULT_HIGH_PERIOD_INTERVAL_SECONDS = 3600
REQUIRED_HEADROOM_RATIO = 0.25

# Track TTL contracts (seconds) from crypto_collector.py & rest_trial.py
TRACK_TTLS = {
    'TRADE': 120,
    'MARK': 120,
    'BARS_1m': 120,
    'BARS_15m': 1800,
    'BARS_1H': 4500,
    'BARS_4H': 15300,
    'BARS_1D': 87300,
    'OI': 1800,
    'PREDICTED_FUNDING': 1800,
    'SETTLED_FUNDING': 1800,
}


def simulate_24h_budget(
    *,
    duration_seconds: int = DEFAULT_DURATION_SECONDS,
    max_gets: int = DEFAULT_MAX_GETS,
    assets: int = DEFAULT_ASSETS,
    fast_interval_seconds: int = DEFAULT_FAST_INTERVAL_SECONDS,
    slow_interval_seconds: int = DEFAULT_SLOW_INTERVAL_SECONDS,
    high_period_interval_seconds: int = DEFAULT_HIGH_PERIOD_INTERVAL_SECONDS,
    pages_per_steady_bar_scan: int = 1,
    warmup_gets: int = 12,
    retry_overhead_ratio: float = 0.0,
    minute_backfills_per_day: int = 0,
) -> dict:
    """Deterministically simulate 24h GET budget and verify every track's max interval < TTL."""
    if duration_seconds <= 0 or max_gets <= 0 or assets <= 0:
        raise ValueError('INVALID_BUDGET_PARAMETERS')
    if fast_interval_seconds <= 0 or slow_interval_seconds <= 0 or high_period_interval_seconds <= 0:
        raise ValueError('INVALID_INTERVAL_PARAMETERS')
    if pages_per_steady_bar_scan < 1 or warmup_gets < 0 or retry_overhead_ratio < 0.0 or minute_backfills_per_day < 0:
        raise ValueError('INVALID_OVERHEAD_PARAMETERS')

    fast_cycles = math.ceil(duration_seconds / fast_interval_seconds)
    slow_cycles = math.ceil(duration_seconds / slow_interval_seconds)
    high_cycles = math.ceil(duration_seconds / high_period_interval_seconds)

    # Top-of-hour/4H/1D bar-close triggers (1 page per asset per closed period)
    hours = duration_seconds // 3600
    triggers_1h = hours * assets * pages_per_steady_bar_scan
    triggers_4h = (hours // 4) * assets * pages_per_steady_bar_scan
    triggers_1d = (hours // 24) * assets * pages_per_steady_bar_scan

    breakdown = {
        'TRADE': fast_cycles * assets,
        'MARK': fast_cycles * assets,
        'BARS_1m': fast_cycles * assets,
        'BARS_15m': slow_cycles * assets * pages_per_steady_bar_scan,
        'BARS_1H': slow_cycles * assets * pages_per_steady_bar_scan,
        'BARS_4H': high_cycles * assets * pages_per_steady_bar_scan,
        'BARS_1D': high_cycles * assets * pages_per_steady_bar_scan,
        'OI': slow_cycles * assets,
        'PREDICTED_FUNDING': slow_cycles * assets,
        'SETTLED_FUNDING': slow_cycles * assets,
        'top_of_hour_triggers': triggers_1h + triggers_4h + triggers_1d,
        'warmup': warmup_gets,
        'minute_backfills': minute_backfills_per_day * assets,
    }
    subtotal = sum(breakdown.values())
    retry_gets = math.ceil(subtotal * retry_overhead_ratio)
    breakdown['retries'] = retry_gets
    total_gets = subtotal + retry_gets
    headroom_gets = max_gets - total_gets
    headroom_ratio = headroom_gets / max_gets

    poll_intervals = {
        'TRADE': fast_interval_seconds,
        'MARK': fast_interval_seconds,
        'BARS_1m': fast_interval_seconds,
        'BARS_15m': slow_interval_seconds,
        'BARS_1H': slow_interval_seconds,
        'BARS_4H': high_period_interval_seconds,
        'BARS_1D': high_period_interval_seconds,
        'OI': slow_interval_seconds,
        'PREDICTED_FUNDING': slow_interval_seconds,
        'SETTLED_FUNDING': slow_interval_seconds,
    }
    ttl_checks = {
        track: {
            'poll_interval_seconds': poll_intervals[track],
            'ttl_seconds': ttl,
            'margin_seconds': ttl - poll_intervals[track],
            'ok': poll_intervals[track] < ttl,
        }
        for track, ttl in TRACK_TTLS.items()
    }
    all_ttls_ok = all(item['ok'] for item in ttl_checks.values())

    return {
        'duration_seconds': duration_seconds,
        'max_gets': max_gets,
        'assets': assets,
        'fast_interval_seconds': fast_interval_seconds,
        'slow_interval_seconds': slow_interval_seconds,
        'high_period_interval_seconds': high_period_interval_seconds,
        'pages_per_steady_bar_scan': pages_per_steady_bar_scan,
        'breakdown': breakdown,
        'total_gets': total_gets,
        'headroom_gets': headroom_gets,
        'headroom_ratio': round(headroom_ratio, 6),
        'meets_25pct_headroom': headroom_ratio >= REQUIRED_HEADROOM_RATIO,
        'within_cap': total_gets <= max_gets,
        'all_ttls_ok': all_ttls_ok,
        'ttl_checks': ttl_checks,
    }


def default_sustained_budget_report() -> dict:
    """Return baseline and stressed 24h budget simulations for the sustained profile."""
    baseline = simulate_24h_budget()
    stressed = simulate_24h_budget(retry_overhead_ratio=0.05, minute_backfills_per_day=12)
    return {
        'baseline': baseline,
        'stressed': stressed,
        'pass': bool(
            baseline['meets_25pct_headroom']
            and baseline['all_ttls_ok']
            and stressed['within_cap']
            and stressed['all_ttls_ok']
        ),
    }


if __name__ == '__main__':
    import json
    print(json.dumps(default_sustained_budget_report(), indent=2, ensure_ascii=False))

"""Cron prev()/due helpers matching Deno schedule-tick (cron-parser@4.9.0).

Parity locked by golden fixtures generated from the REAL npm cron-parser
(``scripts/gen-schedule-tick-cron-fixtures.mjs`` → ``tests/fixtures/schedule_tick_cron.json``).

Uses ``croniter`` with naive wall-clock + DST gap/fold handling so prev() matches
cron-parser (5- and 6-field, ranges/steps/names, tz including DST).
"""

from __future__ import annotations

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from croniter import croniter

# Reason for dep: Deno schedule-tick uses cron-parser@4.9.0; croniter + DST
# wall-clock rules are validated against that generator's goldens (R1).


def _wall_to_utc(naive: datetime, z: ZoneInfo) -> datetime | None:
    """Localize naive wall time; None if spring-gap imaginary; fold=1 on ambiguity."""
    probe = naive.replace(tzinfo=z, fold=0)
    back = probe.astimezone(timezone.utc).astimezone(z).replace(tzinfo=None)
    if back != naive:
        return None
    t0 = naive.replace(tzinfo=z, fold=0)
    t1 = naive.replace(tzinfo=z, fold=1)
    if t0.utcoffset() != t1.utcoffset():
        # Fall-back ambiguity: cron-parser prev() picks the later UTC instant (fold=1).
        return t1.astimezone(timezone.utc)
    return t0.astimezone(timezone.utc)


def cron_prev(*, cron: str, timezone_name: str | None, now: datetime) -> datetime:
    """Most recent cron occurrence ≤ now — Deno ``it.prev().toDate()`` (L38–41)."""
    expr = (cron or "").strip()
    if not expr:
        raise ValueError("empty_cron")
    tzname = (timezone_name or "UTC").strip() or "UTC"
    now_utc = now.astimezone(timezone.utc) if now.tzinfo else now.replace(tzinfo=timezone.utc)
    nfields = len(expr.split())
    kwargs: dict = {"second_at_beginning": True} if nfields == 6 else {}

    if tzname == "UTC":
        base = now_utc.replace(tzinfo=None)
        it = croniter(expr, base, **kwargs)
        return it.get_prev(datetime).replace(tzinfo=timezone.utc)

    z = ZoneInfo(tzname)
    cursor = now_utc.astimezone(z).replace(tzinfo=None)
    for _ in range(14):
        it = croniter(expr, cursor, **kwargs)
        p_naive = it.get_prev(datetime)
        utc = _wall_to_utc(p_naive, z)
        if utc is not None and utc <= now_utc:
            return utc
        cursor = p_naive
    raise ValueError("cron_prev_exhausted")


def schedule_baseline(*, last_run_at: datetime | None, created_at: datetime) -> datetime:
    """Deno L36: ``last_run_at ? last_run_at : created_at``."""
    return last_run_at if last_run_at is not None else created_at


def is_due(*, prev: datetime, baseline: datetime) -> bool:
    """Deno L69: ``prev > baseline``."""
    p = prev.astimezone(timezone.utc) if prev.tzinfo else prev.replace(tzinfo=timezone.utc)
    b = (
        baseline.astimezone(timezone.utc)
        if baseline.tzinfo
        else baseline.replace(tzinfo=timezone.utc)
    )
    return p > b

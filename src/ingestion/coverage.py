"""Find the first date a data source has values (used to discover Open-Meteo history coverage)."""
from __future__ import annotations

from collections.abc import Callable
from datetime import date, timedelta


def find_first_available(
    has_data: Callable[[date], bool], low: date, high: date
) -> tuple[date | None, int]:
    """Bisect for the earliest date with data, assuming availability is monotonic.

    Returns ``(first_date, probes_used)``. ``first_date`` is ``None`` when ``high`` itself has
    no data. If ``low`` already has data, ``low`` is returned (true start may be earlier).
    """
    probes = 0

    def probe(day: date) -> bool:
        nonlocal probes
        probes += 1
        return has_data(day)

    if not probe(high):
        return None, probes
    if probe(low):
        return low, probes
    # invariant: no data at `low`, data at `high`
    while (high - low).days > 1:
        mid = low + timedelta(days=(high - low).days // 2)
        if probe(mid):
            high = mid
        else:
            low = mid
    return high, probes

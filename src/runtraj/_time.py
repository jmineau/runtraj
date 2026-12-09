"""One rule for times at a boundary: naive UTC."""

from __future__ import annotations

from typing import Any

import pandas as pd


def naive_utc(times: Any) -> Any:
    """
    Return *times* as naive UTC: a ``Timestamp`` for one time, else a ``DatetimeIndex``.

    A time without a zone is already UTC; one with a zone is converted, each on
    its own, so times with different UTC offsets (local times across a daylight
    saving switch) are fine.
    """
    times = pd.to_datetime(times, utc=True)
    if isinstance(times, pd.Series):
        times = pd.DatetimeIndex(times)
    return times.tz_convert(None)

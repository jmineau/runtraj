"""Times with a zone are converted to naive UTC on the way in."""

import numpy as np
import pandas as pd
import pytest
import xarray as xr

from runtraj._time import naive_utc
from runtraj.models import run_window
from runtraj.sampling import sample_field

# One instant, written with two UTC offsets, as local times across a DST switch are.
MIXED = ["2024-03-10 01:00-07:00", "2024-03-10 04:00-04:00"]
UTC = pd.DatetimeIndex(["2024-03-10 08:00", "2024-03-10 08:00"])


def test_naive_utc_converts_a_zone_and_keeps_a_time_without_one():
    assert naive_utc(pd.Timestamp("2024-03-10 01:00", tz="America/Denver")) == (
        pd.Timestamp("2024-03-10 08:00")
    )
    assert naive_utc("2024-03-10 08:00") == pd.Timestamp("2024-03-10 08:00")


@pytest.mark.parametrize("make", [list, pd.Series])
def test_naive_utc_converts_times_with_different_offsets(make):
    pd.testing.assert_index_equal(naive_utc(make(MIXED)), UTC)


def test_run_window_reads_a_time_with_a_zone_in_utc():
    zoned = run_window(pd.Timestamp("2024-03-10 01:00", tz="America/Denver"), 6)
    assert zoned == run_window("2024-03-10 08:00", 6)


def test_sample_field_reads_times_with_different_offsets_in_utc():
    time = pd.date_range("2024-03-10 06:00", periods=4, freq="h")
    field = xr.DataArray(
        np.arange(4.0).reshape(4, 1, 1),
        dims=("time", "lat", "lon"),
        coords={"time": time, "lat": [41.0], "lon": [-111.0]},
    )
    got = sample_field(field, [-111.0, -111.0], [41.0, 41.0], times=MIXED)
    assert list(got) == [2.0, 2.0]

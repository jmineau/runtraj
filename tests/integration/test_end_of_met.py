"""The met steps a HYSPLIT run needs at its end, checked with real runs on the test met cache."""

import pandas as pd

import runtraj
from runtraj.models import met_window
from runtraj.models.hysplit import Met
from runtraj.releases import PointRelease
from runtraj.testing import check_end_of_met

from ..conftest import integration
from .conftest import reference_met

pytestmark = integration


def test_a_run_needs_nothing_past_a_met_step_it_ends_on(met_dir, hysplit_build):
    """
    HYSPLIT finishes a run that ends exactly on a met step with that step as the last one it is given.

    Backward and forward runs that end on a step inside a file, on the first
    or last step of a file, on the first or last step the folder holds, and
    between two steps: each gets only the files that hold the steps around
    its times, every particle reaches the end, and the last output has no
    NaN. The files are the 6-hour HRRR files of 14 and 15 January 2021.
    """
    met = reference_met(met_dir)
    files = Met(met).catalog.table
    files = files[files["start"].between("2021-01-14", "2021-01-16")]
    steps = {
        time: path
        for path, start, end in zip(
            files["path"], files["start"], files["end"], strict=True
        )
        for time in pd.date_range(start, end, freq="h")
    }

    def run(release_time, n_hours):
        release = PointRelease(
            time=release_time, longitude=-112.0, latitude=40.5, altitude=5.0
        )
        return runtraj.run_trajectories(
            release, met, model="hysplit", n_hours=n_hours, numpar=100
        )

    check_end_of_met(
        met,
        steps,
        lambda t, n: Met(met).files_for(met_window(t, n, met.needs_next_step)),
        run,
    )

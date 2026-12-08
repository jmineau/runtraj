"""The met steps a run gets at its end: one rule, checked the same way for every transport model."""

import pandas as pd
import pytest

from runtraj.exceptions import MeteorologyError
from runtraj.models import MetConfig, met_window, run_window
from runtraj.models.flexpart import FlexpartMetConfig
from runtraj.models.flexpart.met import catalog, files_for
from runtraj.models.hysplit import HysplitMetConfig, Met
from runtraj.testing import check_end_of_met

from ..fixtures.factories import write_arl_file
from ..fixtures.grib import write_gfs
from ..fixtures.platform import require

START = pd.Timestamp("2021-01-14 00:00")


def _hysplit(folder, groups):
    """Write one ARL file per group of met steps, and return the met and the search HYSPLIT's run makes."""
    for i, times in enumerate(groups):
        write_arl_file(folder / f"arl_{i:02d}", times=times)
    met = HysplitMetConfig(directory=folder)

    def files(release, n_hours):
        return Met(met).files_for(met_window(release, n_hours, met.needs_next_step))

    return met, files


def _flexpart(folder, groups):
    """Write one GRIB file per met step, as FLEXPART reads them, and return the met and the search its run makes."""
    require("eccodes")
    folder.mkdir()
    for times in groups:
        for time in times:
            write_gfs(folder / f"EA{time:%y%m%d%H}", time, era5=True)
    met = FlexpartMetConfig(directory=folder)

    def files(release, n_hours):
        return files_for(catalog(folder), release, n_hours).values()

    return met, files


@pytest.mark.parametrize("step_hours", [1, 3])
@pytest.mark.parametrize(
    ("model", "per_file"),
    [(_hysplit, 1), (_hysplit, 4), (_hysplit, 12), (_flexpart, 1)],
)
def test_a_run_gets_the_met_steps_around_its_end(model, per_file, step_hours, tmp_path):
    """Hourly and 3-hourly steps; a file per step, several files, and a folder of one file."""
    times = list(pd.date_range(START, periods=12, freq=f"{step_hours}h"))
    groups = [times[i : i + per_file] for i in range(0, 12, per_file)]
    met, files = model(tmp_path / "met", groups)
    if model is _flexpart:
        steps = catalog(met.directory)
    else:
        steps = {
            t: met.directory / f"arl_{i // per_file:02d}" for i, t in enumerate(times)
        }

    check_end_of_met(met, steps, files)


def test_hysplit_needs_nothing_past_a_step_a_run_ends_on_and_flexpart_the_next_one():
    assert MetConfig.needs_next_step is False
    assert HysplitMetConfig.needs_next_step is False
    assert FlexpartMetConfig.needs_next_step is True


def test_met_window_reaches_past_the_end_of_the_run_only_for_a_met_that_needs_the_next_step():
    past = pd.Timedelta(microseconds=1)
    start, end = run_window("2023-06-01 18:00", -6)
    assert met_window("2023-06-01 18:00", -6) == (start, end)
    assert met_window("2023-06-01 18:00", -6, next_step=True) == (start - past, end)
    start, end = run_window("2023-06-01 12:00", 6)
    assert met_window("2023-06-01 12:00", 6, next_step=True) == (start, end + past)


@pytest.mark.parametrize("n_hours", [-6, 6])
def test_flexpart_names_the_file_it_lacks_past_the_end_of_a_run(n_hours, tmp_path):
    """A run that ends on the first or last file would have NaN met values in its last output."""
    times = list(pd.date_range("2023-06-01 06:00", periods=7, freq="h"))
    _flexpart(tmp_path / "met", [times])
    release, end = (times[-1], times[0]) if n_hours < 0 else (times[0], times[-1])
    way = "before" if n_hours < 0 else "after"

    with pytest.raises(MeteorologyError, match=f"no file {way} {end}") as error:
        files_for(catalog(tmp_path / "met"), release, n_hours)

    assert "would be NaN" in str(error.value)
    assert error.value.reason == "MET_COVERAGE"


class _Short(MetConfig):
    """A met whose file search stops at the step a run ends on, although its model needs the next one."""

    needs_next_step = True

    def settings(self):
        return {}


def test_check_end_of_met_fails_a_search_that_stops_at_the_step_a_run_ends_on(tmp_path):
    times = list(pd.date_range(START, periods=12, freq="h"))
    steps = {t: tmp_path / f"{t:%H}" for t in times}

    def files(release, n_hours):
        start, end = run_window(release, n_hours)
        first = max(t for t in times if t <= start)
        last = min(t for t in times if t >= end)
        return [steps[t] for t in times if first <= t <= last]

    with pytest.raises(AssertionError, match="on a step|on the last step"):
        check_end_of_met(_Short(), steps, files)


def test_check_end_of_met_fails_a_run_that_stops_early_or_ends_without_met_values(
    tmp_path,
):
    times = list(pd.date_range(START, periods=12, freq="h"))
    met, files = _hysplit(tmp_path / "met", [times])
    steps = dict.fromkeys(times, tmp_path / "met" / "arl_00")

    def run(release, n_hours):
        return pd.DataFrame(
            {
                "particle": [1, 1],
                "age": [n_hours * 1800, n_hours * 3600],
                "pressure": [850.0, float("nan")],
            }
        )

    with pytest.raises(AssertionError, match=r"NaN in \['pressure'\]"):
        check_end_of_met(met, steps, files, run)
    with pytest.raises(AssertionError, match="stop before its end"):
        check_end_of_met(met, steps, files, lambda *run_: run(*run_).iloc[:1])

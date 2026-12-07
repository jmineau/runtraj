"""Tests for Project.check: what would stop a project's runs, found before any run."""

import datetime as dt
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pandas as pd
import pytest

from runtraj import Project
from runtraj.models.hysplit.build import program_file
from runtraj.releases import (
    MultiPointRelease,
    PointRelease,
)
from runtraj.spatial import Bounds
from tests.fixtures.factories import blocks

from .fixtures.factories import (
    make_hysplit_dir,
    make_met_config,
    make_met_files,
    make_project,
    make_release,
    write_arl_file,
)

NOON = dt.datetime(2023, 1, 1, 12)
BOX = Bounds(xmin=-112.0, xmax=-111.0, ymin=40.0, ymax=41.0)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _release(
    hour: float = 12, longitude: float = -111.85, latitude: float = 40.77
) -> PointRelease:
    time = dt.datetime(2023, 1, 1) + dt.timedelta(hours=hour)
    return make_release(time, longitude, latitude)


def _project(
    tmp_path: Path,
    releases=None,
    *,
    met: dict[str, Any] | None = None,
    files: bool = True,
    n_hours: int = -3,
    **settings,
) -> Project:
    """
    Make a project whose hourly met files cover a run from noon, unless *met* or ``files=False``.

    *met* replaces the local met's settings, and *settings* the project's.
    """
    met_dir = tmp_path / "met"
    config = make_met_config(met_dir)
    if files:
        make_met_files(met_dir, NOON, n_hours)
    if met is not None:
        config = met
    return make_project(
        tmp_path,
        [_release()] if releases is None else releases,
        mets={"hrrr": config},
        n_hours=n_hours,
        **settings,
    )


def _found(table: pd.DataFrame, check: str) -> pd.DataFrame:
    return table[table["check"] == check]


# ---------------------------------------------------------------------------
# The table
# ---------------------------------------------------------------------------


def test_a_project_with_everything_in_place_has_nothing_to_check(tmp_path):
    table = _project(tmp_path).check()

    assert table.empty
    assert list(table.columns) == ["check", "variant", "release", "message"]


def test_an_off_hour_trajectory_release_is_found_before_hyts_std_5_4_0(tmp_path):
    old = make_hysplit_dir(tmp_path / "old", "hysplit.v5.3.4")
    new = make_hysplit_dir(tmp_path / "new", "hysplit.v5.4.2")
    traj = {"mode": "trajectory"}
    off = _release(12.5)
    project = _project(
        tmp_path,
        [off, _release(12)],
        variants={
            "old": {**traj, "directory": str(old)},
            "new": {**traj, "directory": str(new)},
        },
    )

    found = _found(project.check(), "release_refused")

    assert found["variant"].tolist() == ["old"]
    assert found["release"].tolist() == [off.id]
    assert "Release on the hour" in found["message"].iloc[0]


@pytest.mark.parametrize("order", [["p", "t"], ["t", "p"]])
def test_a_missing_hyts_std_is_found_for_the_trajectory_variant_alone(tmp_path, order):
    """A particle variant and a trajectory variant in one folder need different programs."""
    hysplit = make_hysplit_dir(tmp_path / "hysplit")
    program_file(hysplit / "exec", "hyts_std").unlink()  # hyts_std.cmd on Windows
    variants = {"p": {}, "t": {"mode": "trajectory"}}
    project = _project(
        tmp_path,
        directory=str(hysplit),
        variants={name: variants[name] for name in order},
    )

    found = _found(project.check(), "model")

    assert found["variant"].tolist() == ["t"]
    assert "hyts_std" in found["message"].iloc[0]


CONCENTRATION = {
    "mode": "concentration",
    "pollutants": [{"name": "TRCA"}],
    "grids": [{"name": "g", "spacing_lat": 0.05, "spacing_lon": 0.05, "levels": [0]}],
}
WIND = {"siguverr": 1.0, "tluverr": 60.0, "zcoruverr": 500.0, "horcoruverr": 40.0}


def test_the_settings_a_hysplit_build_would_ignore_are_found(tmp_path):
    old = make_hysplit_dir(tmp_path / "old", "hysplit.v5.0.2")
    new = make_hysplit_dir(tmp_path / "new", "hysplit.v5.4.2")
    variants = {
        # krand 10 to 13 are new in 5.1.0; the wind error needs IDSP=2 from 5.3.0.
        "krand-old": {"directory": str(old), "krand": 10},
        "krand-new": {"directory": str(new), "krand": 10},
        "wind-new": {"directory": str(new)} | CONCENTRATION | WIND,
        "wind-old": {"directory": str(old)} | CONCENTRATION | WIND,
        "wind-particles": {"directory": str(new)} | WIND,
    }
    project = _project(tmp_path, [_release(12), _release(13)], variants=variants)

    found = _found(project.check(), "setting_refused")

    assert found["variant"].tolist() == ["krand-old", "wind-new"]  # one row each
    assert found["release"].isna().all()
    assert "krand=10 is new in HYSPLIT 5.1.0" in found["message"].iloc[0]
    assert "hysplit.v5.0.2" in found["message"].iloc[0]
    assert "IDSP=2" in found["message"].iloc[1]
    assert "hysplit.v5.4.2" in found["message"].iloc[1]
    assert len(_found(project.check(), "release_refused")) == 0


def test_a_project_with_no_releases_is_listed_once(tmp_path):
    """An empty project ran nothing, with no warning."""
    project = _project(tmp_path, variants={"hrrr": {}, "hrrr-zi": {"ziscale": 0.8}})
    project.releases_path.write_text("time,longitude,latitude,altitude\n")
    project = Project(project.directory)

    table = project.check()

    assert list(table["check"]) == ["releases"]
    assert list(table["variant"]) == ["hrrr, hrrr-zi"]
    assert table["release"].isna().all()
    assert "no releases" in table["message"].iloc[0]


def test_each_stage_of_a_variant_checks_its_own_inputs(tmp_path):
    """The check asks a stage it does not import, and variants with equal settings share its findings."""
    from .fixtures.stages import COUNT

    south = _release(latitude=-33.9)
    project = Project.init(
        tmp_path / "proj",
        releases=[_release(), south],
        mets={"hrrr": {"download": "hrrr", "directory": str(tmp_path / "met")}},
        models={"hysplit": {"n_hours": -3}},
        stages={"count": {"class": COUNT}},
        variants={
            "hrrr": {},
            "hrrr-zi": {"ziscale": 0.8},
            "tripled": {"stages": {"count": {"scale": 3}}},
            "plain": {"stages": {"count": None}},
        },
    )

    table = _found(project.check(), "count")

    assert list(table["release"]) == [south.id]
    assert list(table["variant"]) == ["hrrr, hrrr-zi, tripled"]
    assert list(table["message"]) == ["is south of the equator"]


# ---------------------------------------------------------------------------
# The met's directory
# ---------------------------------------------------------------------------


def test_a_met_directory_that_does_not_exist_is_found_once_for_the_met(tmp_path):
    releases = [_release(12), _release(13)]
    project = _project(
        tmp_path,
        releases,
        met={"directory": str(tmp_path / "typo")},
        files=False,
    )

    table = project.check()

    assert list(table["check"]) == ["met_directory"]
    assert table["release"].isna().all()
    assert f"{tmp_path / 'typo'} does not exist" in table["message"].iloc[0]


def test_a_met_directory_with_no_arl_file_is_found(tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    (empty / "README").write_text("not an ARL file")
    project = _project(tmp_path, met={"directory": str(empty)}, files=False)

    table = project.check()

    assert list(table["check"]) == ["met_directory"]
    assert "No ARL file" in table["message"].iloc[0]


def test_the_directory_is_only_a_download_destination_with_download(tmp_path):
    """A met with download makes its directory, and its files, when a run needs them."""
    project = _project(
        tmp_path,
        met={"directory": str(tmp_path / "later"), "download": "hrrr"},
        files=False,
    )

    assert project.check().empty


# ---------------------------------------------------------------------------
# The met's files
# ---------------------------------------------------------------------------


def test_a_release_missing_a_met_file_is_listed_with_its_hours(tmp_path):
    whole, short = _release(12), _release(20)
    project = _project(tmp_path, [whole, short])
    # The run of `short` covers 17:00 to 20:00; the files stop after 13:00.

    table = project.check()

    assert list(table["check"]) == ["met_files"]
    assert list(table["release"]) == [short.id]
    message = table["message"].iloc[0]
    assert message == "no met file for 2023-01-01 17:00 to 2023-01-01 20:00"


def _one_period_files(tmp_path: Path) -> list[Path]:
    """Rewrite the project's met files to hold one time period each, their own hour."""
    files = sorted((tmp_path / "met").glob("2023*"))
    for path in files:
        hour = pd.Timestamp(dt.datetime.strptime(path.name, "%Y%m%d_%H"))
        write_arl_file(path, times=[hour])
    return files


@pytest.mark.parametrize("n_hours", [-3, 4])
def test_met_files_that_hold_one_time_period_are_found_once_for_the_met(
    tmp_path, n_hours
):
    """HYSPLIT stops on a file with one time period, so every run of the met would fail."""
    project = _project(tmp_path, [_release(12), _release(13)], n_hours=n_hours)
    _one_period_files(tmp_path)

    table = project.check()

    assert list(table["check"]) == ["met_periods"]
    assert table["release"].isna().all()
    message = table["message"].iloc[0]
    assert "holds one time period" in message
    assert "Only one time period of meteo data" in message


def test_the_file_with_one_time_period_is_named(tmp_path):
    project = _project(tmp_path, [_release(12)])
    _one_period_files(tmp_path)

    table = project.check()

    # a backward run of 3 hours from 12:00 starts in the file of 09:00
    assert str(tmp_path / "met" / "20230101_09") in table["message"].iloc[0]


def test_a_missing_first_file_is_not_also_a_file_with_one_time_period(tmp_path):
    project = _project(tmp_path, [_release(12)])
    _one_period_files(tmp_path)
    (tmp_path / "met" / "20230101_09").unlink()

    assert "met_files" in set(project.check()["check"])


def test_a_file_cut_partway_through_a_time_step_is_named(tmp_path):
    """Its size is no whole number of time steps, which the header and the size show."""
    _block_met(tmp_path, 0, 6)  # block_00 is whole, so the met's source can be read
    project = _project(tmp_path, [_release(9)], files=False)
    block = (tmp_path / "met" / "block_06").resolve()
    block.write_bytes(block.read_bytes()[:-10])  # cut inside a record

    table = project.check()

    # The file is not used, so the release lacks its hours too.
    assert list(table["check"]) == ["met_files", "met_cut"]
    cut = table.iloc[1]
    assert pd.isna(cut["release"])
    assert str(block) in cut["message"]


def test_two_products_holding_one_time_are_found_for_the_releases_they_stop(tmp_path):
    project = _project(tmp_path, [_release(12)])
    write_arl_file(
        tmp_path / "met" / "other_product",
        times=pd.date_range("2023-01-01 09:00", periods=2, freq="h"),
        source="NAM",
    )

    table = project.check()

    assert list(table["check"]) == ["met_files"]
    assert "its own folder" in table["message"].iloc[0]


def test_checking_reads_no_met_file_past_its_header(tmp_path, monkeypatch):
    """A whole read of a file is the run's: the check reads what a header says."""
    import arlmet

    project = _project(tmp_path, [_release(12), _release(13)])
    monkeypatch.setattr(arlmet, "File", MagicMock(side_effect=AssertionError))

    assert project.check().empty


def test_checking_finds_files_added_since_the_catalog_was_kept(tmp_path):
    project = _project(tmp_path, [_release(20)])
    assert list(project.check()["check"]) == ["met_files"]

    make_met_files(tmp_path / "met", _release(20).time, -3)

    assert project.check().empty


def _block_met(tmp_path, *starts):
    """Write a 6-hour file of hourly steps for each hour in *starts*, on 2023-01-01."""
    for start in starts:
        write_arl_file(
            tmp_path / "met" / f"block_{start:02d}",
            times=pd.date_range(f"2023-01-01 {start:02d}:00", periods=6, freq="h"),
        )


def test_a_met_file_the_hour_after_a_backward_run_needs_is_found_missing(tmp_path):
    """A backward run also reads the step after the release, which HYSPLIT interpolates."""
    _block_met(tmp_path, 6)
    project = _project(tmp_path, [_release(11.5)], files=False)

    table = project.check()

    assert list(table["message"]) == ["no met file for 2023-01-01 12:00"]


def test_a_met_file_the_hour_after_a_forward_run_needs_is_found_missing(tmp_path):
    """A forward run reads the step after its end too, so `runtraj check` lists it."""
    _block_met(tmp_path, 6)
    project = _project(tmp_path, [_release(8.5)], n_hours=3, files=False)

    table = project.check()

    assert list(table["message"]) == ["no met file for 2023-01-01 12:00"]


def test_a_variant_with_a_longer_run_is_listed_for_its_own_files(tmp_path):
    project = _project(
        tmp_path,
        [_release(12)],
        variants={"hrrr": {}, "hrrr-long": {"n_hours": -8}},
    )

    table = project.check()

    assert list(table["check"]) == ["met_files"]
    assert list(table["variant"]) == ["hrrr-long"]


def test_variants_that_share_a_met_and_a_run_length_share_their_rows(tmp_path):
    project = _project(
        tmp_path,
        [_release(20)],
        variants={"hrrr": {}, "hrrr-zi": {"ziscale": 0.8}},
    )

    table = project.check()

    assert list(table["check"]) == ["met_files"]
    assert list(table["variant"]) == ["hrrr, hrrr-zi"]


# ---------------------------------------------------------------------------
# Two mets that look alike
# ---------------------------------------------------------------------------


def _two_mets(
    tmp_path: Path,
    mynn: dict[str, Any],
    ysu: dict[str, Any],
    variants: dict[str, Any] | None = None,
) -> Project:
    """A project of two mets in their own folders, whose files carry one source id, and a variant of each unless *variants*."""
    mets = {}
    for name, fields in (("wrf-mynn", mynn), ("wrf-ysu", ysu)):
        make_met_files(tmp_path / name, NOON, -3)
        mets[name] = make_met_config(tmp_path / name, **fields)
    return Project.init(
        tmp_path / "proj",
        releases=[_release()],
        **blocks(
            mets=mets,
            n_hours=-3,
            variants=variants
            or {"mynn": {"met": "wrf-mynn"}, "ysu": {"met": "wrf-ysu"}},
        ),
    )


@pytest.mark.parametrize(
    ("mynn", "ysu"),
    [({}, {}), ({"label": "wrf"}, {"label": "wrf"})],
    ids=["no-labels", "one-label"],
)
def test_two_mets_of_one_source_without_labels_to_tell_them_apart_are_found(
    tmp_path, mynn, ysu
):
    table = _two_mets(tmp_path, mynn, ysu).check()

    found = _found(table, "met_label")
    assert list(found["variant"]) == ["mynn, ysu"]
    assert found["release"].isna().all()
    message = found["message"].iloc[0]
    assert "'wrf-mynn', 'wrf-ysu'" in message
    assert "'source': 'HRRR'" in message
    assert "label: wrf-mynn" in message


def test_two_mets_of_one_source_with_labels_of_their_own_pass(tmp_path):
    project = _two_mets(tmp_path, {"label": "mynn"}, {"label": "ysu"})

    assert project.check().empty


def test_two_mets_of_one_source_cropped_apart_pass(tmp_path):
    """They record different settings, so their variants do not share a run."""
    crop = {"subgrid_enable": True, "subgrid_dir": tmp_path / "crops"}
    project = _two_mets(
        tmp_path,
        {**crop, "subgrid_bounds": BOX},
        {
            **crop,
            "subgrid_bounds": Bounds(xmin=-113.0, xmax=-111.0, ymin=40.0, ymax=41.0),
        },
    )

    assert _found(project.check(), "met_label").empty


def test_two_mets_of_one_source_are_found_once_for_all_their_variants(tmp_path):
    variants = {
        "mynn": {"met": "wrf-mynn"},
        "mynn-zi": {"met": "wrf-mynn", "ziscale": 0.8},
        "ysu": {"met": "wrf-ysu"},
    }
    project = _two_mets(tmp_path, {}, {}, variants)

    found = _found(project.check(), "met_label")

    assert list(found["variant"]) == ["mynn, mynn-zi, ysu"]


# ---------------------------------------------------------------------------
# The met's crop
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# The met's domain
# ---------------------------------------------------------------------------


def test_a_release_on_the_edge_of_the_grid_is_inside_it(tmp_path):
    edge = _release(12, longitude=BOX.xmin, latitude=BOX.ymax)

    assert _project(tmp_path, [edge]).check().empty


# ---------------------------------------------------------------------------
# The averaging-kernel table
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# zsfc among the transport model's columns
# ---------------------------------------------------------------------------

#: What a particle run needs, without ``terrain_height``.
NO_ZSFC = ["time", "indx", "long", "lati", "zagl"]


def _multipoint(altitudes, altitude_ref="msl") -> MultiPointRelease:
    """Two points 70 m apart, at *altitudes*."""
    return MultiPointRelease(
        time=NOON,
        longitudes=[-111.85, -111.8508],
        latitudes=[40.77, 40.77],
        altitudes=altitudes,
        altitude_ref=altitude_ref,
    )


def _zsfc_found(tmp_path, release, varsiwant=NO_ZSFC, **settings) -> pd.DataFrame:
    hysplit = make_hysplit_dir(tmp_path / "hysplit", "hysplit.v5.4.2")
    project = _project(
        tmp_path, [release], directory=str(hysplit), varsiwant=varsiwant, **settings
    )
    return _found(project.check(), "terrain_height")


def test_a_multipoint_release_above_sea_level_matched_by_height_needs_zsfc(tmp_path):
    found = _zsfc_found(tmp_path, _multipoint([5.0, 10.0]))

    assert found["variant"].tolist() == ["hrrr"]
    message = found["message"].iloc[0]
    assert "The transport model hysplit is not asked for terrain_height" in message
    assert "1 multipoint release above sea level" in message
    assert "varsiwant" not in message  # the core names no setting of a model


def test_variants_without_zsfc_share_one_row(tmp_path):
    variants = {"hrrr": {}, "hrrr-zi": {"ziscale": 0.8}}
    found = _zsfc_found(tmp_path, _multipoint([5.0, 10.0]), variants=variants)

    assert found["variant"].tolist() == ["hrrr, hrrr-zi"]


@pytest.mark.parametrize(
    ("release", "varsiwant"),
    [
        (_multipoint([5.0, 10.0], "agl"), NO_ZSFC),  # heights above ground need no zsfc
        (_multipoint([5.0, 5.0]), NO_ZSFC),  # points at one altitude match by position
        (_multipoint([5.0, 10.0]), [*NO_ZSFC, "zsfc"]),  # it is there
    ],
    ids=["above-ground", "one-altitude", "zsfc-in-varsiwant"],
)
def test_no_zsfc_is_asked_for_where_it_is_not_needed(tmp_path, release, varsiwant):
    assert _zsfc_found(tmp_path, release, varsiwant).empty


# ---------------------------------------------------------------------------
# More than one thing, and another transport model
# ---------------------------------------------------------------------------


def test_a_project_whose_files_are_invalid_cannot_be_checked(tmp_path):
    project = _project(tmp_path)
    project.config_path.write_text(project.config_path.read_text() + "nonsense: 1\n")

    with pytest.raises(ValueError, match="nonsense"):
        Project(project.directory).check()

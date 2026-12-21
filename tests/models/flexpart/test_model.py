"""Tests for FLEXPART's config, met, input files, and model, with a stand-in for its executable."""

import datetime as dt
import shutil
import stat
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import xarray as xr
from pydantic import ValidationError

import runtraj
from runtraj.exceptions import MeteorologyError, ProgramNotFoundError, SimulationError
from runtraj.models import get_model, run_model
from runtraj.models.flexpart import FlexpartConfig, FlexpartMetConfig, FlexpartModel
from runtraj.models.flexpart.config import flexpart_version
from runtraj.models.flexpart.inputs import (
    available,
    command,
    outgrid,
    partoptions,
    releases,
)
from runtraj.models.flexpart.met import catalog, files_for, grib_bounds
from runtraj.models.flexpart.model import run_flexpart
from runtraj.models.run import _release_points
from runtraj.releases import ColumnRelease, MultiPointRelease, PointRelease
from runtraj.testing import check_model

pytest.importorskip("eccodes")

from ...fixtures.grib import write_gfs
from ...fixtures.platform import not_on_windows

SAMPLE = Path(__file__).parent / "data" / "partoutput_20230601180000_init.nc"
RELEASE = PointRelease(
    time="2023-06-01 18:00", longitude=-111.848, latitude=40.766, height=25
)
WINDOW = (dt.datetime(2023, 5, 31, 18), dt.datetime(2023, 6, 1, 18))

#: A stand-in for FLEXPART: copies the real sample into output/ and says it worked.
FAKE = """#!/bin/bash
test -f options/COMMAND && test -f options/RELEASES && test -f AVAILABLE || exit 2
ulimit -s > stack_limit
cp {sample} output/partoutput_20230601180000_init.nc
echo " CONGRATULATIONS: YOU HAVE SUCCESSFULLY COMPLETED A FLEXPART MODEL RUN!"
"""


@pytest.fixture
def checkout(tmp_path):
    """A FLEXPART checkout with a stand-in executable and the option files it reads."""
    root = tmp_path / "flexpart"
    (root / "src").mkdir(parents=True)
    (root / "options" / "SPECIES").mkdir(parents=True)
    for name in ("IGBP_int1.dat", "sfcdata.t", "sfcdepo.t"):
        (root / "options" / name).write_text("data\n")
    (root / "options" / "SPECIES" / "SPECIES_AIRTRACER").write_text(
        '&SPECIES_PARAMS\n PSPECIES="AIRTRACER",\n PWEIGHTMOLAR=29.0,\n /\n'
    )
    (root / "version").write_text("11.0-test\n")
    exe = root / "src" / "FLEXPART"
    exe.write_text(FAKE.format(sample=SAMPLE))
    exe.chmod(exe.stat().st_mode | stat.S_IXUSR)
    return root


def _met_dir(directory, era5=True):
    """GRIB files every 12 h around the sample run's window (the stand-in FLEXPART reads none of them)."""
    directory.mkdir()
    name = "era5" if era5 else "gfs"
    for time in (
        "2023-05-31 06:00",
        "2023-05-31 18:00",
        "2023-06-01 06:00",
        "2023-06-01 18:00",
    ):
        write_gfs(directory / f"{name}_{time[:10]}_{time[11:13]}.grb2", time, era5=era5)
    return directory


@pytest.fixture
def era5(tmp_path):
    """ERA5-like GRIB files: centre ``ecmf``, MARS class ``ea``."""
    return _met_dir(tmp_path / "era5")


@pytest.fixture
def gfs(tmp_path):
    """GFS-like GRIB files: centre ``kwbc``."""
    return _met_dir(tmp_path / "gfs", era5=False)


def config(checkout, **kw):
    return FlexpartConfig(directory=checkout, **{"n_hours": -24, **kw})


# -- config --------------------------------------------------------------------


def test_config_refuses_a_seed(checkout):
    with pytest.raises(ValidationError, match="FLEXPART has no seed"):
        config(checkout, seed=1)


def test_realizations_with_one_thread_are_refused_since_they_would_repeat(checkout):
    assert len(config(checkout).realizations(1)) == 1
    assert len(config(checkout, threads=2).realizations(3)) == 3
    with pytest.raises(ValueError, match="would run the same simulation"):
        config(checkout).realizations(3)


def test_config_needs_lsynctime_to_divide_loutstep(checkout):
    with pytest.raises(ValidationError, match="must divide loutstep"):
        config(checkout, loutstep=3600, lsynctime=700)


def test_config_needs_loutstep_of_twice_lsynctime_or_more():
    """FLEXPART stops on ``(loutstep/lsynctime).lt.2`` (readoptions_mod.f90)."""
    with pytest.raises(ValidationError, match="at least twice lsynctime"):
        FlexpartConfig(n_hours=-24, loutstep=900, lsynctime=900)
    assert FlexpartConfig(n_hours=-24, loutstep=1800, lsynctime=900).loutstep == 1800


def test_a_failed_runs_kept_workdir_leaves_out_the_particle_output():
    assert FlexpartModel().result_files(FlexpartConfig(n_hours=-24)) == ("output",)


def test_config_refuses_cblflag_with_time_steps_flexpart_would_change(checkout):
    """FLEXPART raises CTL to 5 and IFINE until CTL * IFINE is 50, and caps LSYNCTIME at 1200 s."""
    for steps in (
        {},
        {"ctl": 5.0, "ifine": 4},
        {"ctl": 5.0, "ifine": 10, "lsynctime": 1800, "loutstep": 3600},
    ):
        with pytest.raises(ValidationError, match="cblflag: 1 needs ctl"):
            config(checkout, cblflag=1, **steps)
    assert config(checkout, cblflag=1, ctl=5.0, ifine=10).cblflag == 1


def _three_points():
    return MultiPointRelease(
        time="2023-06-01 18:00",
        longitudes=[-111.8, -111.9, -112.0],
        latitudes=[40.7, 40.8, 40.9],
        heights=[10, 10, 10],
    )


def test_a_multipoint_release_with_more_points_than_numpar_is_refused():
    release = _three_points()
    table = _release_points([release])
    model = FlexpartModel()
    refused = model.check_releases(table, FlexpartConfig(n_hours=-24, numpar=2))
    assert list(refused["check"]) == ["release_refused"]
    assert "numpar of at least 3, and numpar is 2" in refused["message"].iloc[0]
    assert model.check_releases(table, FlexpartConfig(n_hours=-24, numpar=3)).empty
    # Refused before FLEXPART or the met is looked for.
    with pytest.raises(SimulationError, match="numpar of at least 3") as error:
        run_model("flexpart", release, FlexpartConfig(n_hours=-24, numpar=2), None)
    assert error.value.reason == "RELEASE_REFUSED"


def test_config_records_threads_but_not_where_the_checkout_is(checkout):
    settings = config(checkout).settings()
    assert "directory" not in settings
    assert settings["threads"] == 1


def test_config_without_a_checkout_cannot_run():
    with pytest.raises(
        ProgramNotFoundError, match="Set directory.*directory= in Python"
    ):
        _ = FlexpartConfig(n_hours=-24).executable


def test_a_project_without_a_checkout_still_reports_status_and_check(era5, tmp_path):
    """A machine that only reads results has no FLEXPART: the model is a finding, not a traceback."""
    project = runtraj.Project.init(
        tmp_path / "proj",
        [RELEASE],
        mets={"era5": {"directory": str(era5)}},
        models={"flexpart": {"n_hours": -24}},
        variants={"era5": {}},
    )

    project.status()
    found = project.check()

    assert "directory= in Python" in found[found["check"] == "model"]["message"].iloc[0]


def _met_findings(project):
    """The (check, message) of each finding FLEXPART's met makes."""
    found = project.check()
    found = found[found["check"].isin(["met_directory", "met_source", "met_files"])]
    return list(zip(found["check"], found["message"], strict=True))


def test_check_finds_a_met_it_cannot_read(checkout, tmp_path):
    """A folder with no GRIB file is a finding of FLEXPART's met."""
    empty = tmp_path / "empty"
    empty.mkdir()
    project = runtraj.Project.init(
        tmp_path / "proj",
        [RELEASE],
        mets={"era5": {"directory": str(empty)}},
        models={"flexpart": {"n_hours": -24, "directory": str(checkout)}},
        variants={"era5": {}},
    )

    [(check, message)] = _met_findings(project)

    assert check == "met_directory"
    assert "No GRIB files match" in message


def test_check_finds_a_gfs_met(checkout, gfs, tmp_path):
    project = runtraj.Project.init(
        tmp_path / "proj",
        [RELEASE],
        mets={"gfs": {"directory": str(gfs)}},
        models={"flexpart": {"n_hours": -24, "directory": str(checkout)}},
        variants={"gfs": {}},
    )

    [(check, message)] = _met_findings(project)

    assert check == "met_source"
    assert "GFS" in message


def test_check_finds_nothing_for_a_readable_met(checkout, era5, tmp_path):
    project = runtraj.Project.init(
        tmp_path / "proj",
        [RELEASE],
        mets={"era5": {"directory": str(era5)}},
        models={"flexpart": {"n_hours": -24, "directory": str(checkout)}},
        variants={"era5": {}},
    )

    assert _met_findings(project) == []


def test_check_finds_a_release_whose_run_the_files_do_not_cover(
    checkout, era5, tmp_path
):
    """The run ends at 05-31 06:00, the first file: FLEXPART needs one before it."""
    early = RELEASE.model_copy(update={"time": dt.datetime(2023, 6, 1, 6)})
    project = runtraj.Project.init(
        tmp_path / "proj",
        [RELEASE, early],
        mets={"era5": {"directory": str(era5)}},
        models={"flexpart": {"n_hours": -24, "directory": str(checkout)}},
        variants={"era5": {}},
    )

    found = project.check()
    found = found[found["check"] == "met_files"]

    assert found["release"].tolist() == [str(early.id)]
    assert "no file before 2023-05-31 06:00:00" in found["message"].iloc[0]


def test_check_finds_a_release_outside_the_mets_grid(checkout, era5, tmp_path):
    """The files cover 248 to 250 E and 40 to 42 N; one point of the multipoint release is west of them."""
    west = MultiPointRelease(
        time=RELEASE.time,
        longitudes=[-111.848, -115.5],
        latitudes=[40.766, 40.766],
        heights=[25.0, 25.0],
    )
    project = runtraj.Project.init(
        tmp_path / "proj",
        [RELEASE, west],
        mets={"era5": {"directory": str(era5)}},
        models={"flexpart": {"n_hours": -12, "directory": str(checkout)}},
        variants={"era5": {}},
    )

    found = project.check()
    found = found[found["check"] == "met_domain"]

    assert found["release"].tolist() == [str(west.id)]
    assert "longitude -115.5 and latitude 40.766" in found["message"].iloc[0]


def test_a_grid_that_goes_round_the_earth_holds_every_longitude(tmp_path):
    write_gfs(tmp_path / "global.grb2", "2023-06-01 18:00", global_grid=True)

    box = grib_bounds(tmp_path / "global.grb2")

    assert box.contains([-179.0, 0.0, 300.0], 40.0).all()
    assert not box.contains(0.0, 50.0)


def test_version_from_a_version_file(checkout):
    assert flexpart_version(checkout) == "11.0-test"


def test_version_without_file_or_git(tmp_path):
    with pytest.raises(FileNotFoundError, match="no 'version' file"):
        flexpart_version(tmp_path)


def test_met_config_takes_a_bare_directory_and_records_the_grid(era5):
    met = FlexpartMetConfig.model_validate(str(era5))
    assert met.directory == era5
    assert met.settings() == {
        "source": "era5",
        "grid": "1x1 deg, 3x3, from lat 42 lon 248",
        "levels": {"isobaricInhPa": [800, 900, 1000], "surface": [0]},
        "step": "720 min",
    }


def test_met_config_reads_the_grid_past_a_file_that_is_not_grib(era5):
    (era5 / "a_readme.txt").write_text("not GRIB\n")
    assert (
        FlexpartMetConfig(directory=era5).settings()["grid"].startswith("1x1 deg, 3x3")
    )


def test_met_config_records_where_its_grid_is(tmp_path):
    for name, west in (("a", 248.0), ("b", 238.0)):
        (tmp_path / name).mkdir()
        write_gfs(
            tmp_path / name / "era5.grb2", "2023-06-01 18:00", era5=True, west=west
        )

    a, b = (FlexpartMetConfig(directory=tmp_path / n).settings() for n in "ab")

    assert a != b


def test_met_config_records_its_levels(tmp_path):
    for name, levels in (("a", {900: 1000.0, 800: 2000.0}), ("b", {1000: 100.0})):
        (tmp_path / name).mkdir()
        write_gfs(
            tmp_path / name / "era5.grb2", "2023-06-01 18:00", era5=True, levels=levels
        )

    a, b = (FlexpartMetConfig(directory=tmp_path / n).settings() for n in "ab")

    assert a["grid"] == b["grid"]
    assert a != b


def test_met_config_records_its_time_step(tmp_path):
    """FLEXPART interpolates in time between fields, so hourly and 3-hourly files are other met."""
    for name, hours in (("1h", (0, 1, 2, 3)), ("3h", (0, 3))):
        (tmp_path / name).mkdir()
        for hour in hours:
            write_gfs(
                tmp_path / name / f"era5_{hour:02d}.grb2",
                f"2023-06-01 {hour:02d}:00",
                era5=True,
            )

    hourly, three_hourly = (
        FlexpartMetConfig(directory=tmp_path / n).settings() for n in ("1h", "3h")
    )

    assert hourly["step"] == "60 min"
    assert three_hourly["step"] == "180 min"
    assert {**hourly, "step": None} == {**three_hourly, "step": None}


def test_met_config_of_one_file_records_no_step(tmp_path):
    write_gfs(tmp_path / "era5.grb2", "2023-06-01 18:00", era5=True)

    assert FlexpartMetConfig(directory=tmp_path).settings()["step"] is None


def test_met_config_names_a_directory_without_grib_files(tmp_path):
    (tmp_path / "notes.txt").write_text("not GRIB\n")
    with pytest.raises(FileNotFoundError, match="No GRIB files match"):
        FlexpartMetConfig(directory=tmp_path).settings()


def test_get_model_finds_flexpart():
    assert isinstance(get_model("flexpart"), FlexpartModel)


# -- met files -----------------------------------------------------------------


def test_files_for_a_run_include_one_beyond_each_end(era5):
    files = files_for(catalog(era5), dt.datetime(2023, 6, 1, 5), -9)
    assert list(files) == [dt.datetime(2023, 5, 31, 18), dt.datetime(2023, 6, 1, 6)]


def test_catalog_leaves_out_the_index_cfgrib_writes_beside_a_file(era5):
    """Cfgrib writes ``<file>.<hash>.idx`` beside a GRIB file, and ``pattern`` is ``*`` unless set."""
    (era5 / "era5_2023-05-31_18.grb2.5b78f.idx").write_bytes(
        b"\x80\x04not a GRIB message"
    )
    assert len(catalog(era5)) == 4


def test_available_refuses_a_file_name_with_a_space(tmp_path):
    """FLEXPART reads a name in AVAILABLE up to its first space."""
    with pytest.raises(ValueError, match="first space"):
        available({dt.datetime(2023, 6, 1): tmp_path / "gfs 0p50.grb2"})


def test_files_for_a_run_the_files_do_not_cover(era5):
    with pytest.raises(MeteorologyError, match="do not cover"):
        files_for(catalog(era5), dt.datetime(2023, 6, 2), -12)


def test_files_for_a_run_with_a_missing_file(era5):
    (era5 / "era5_2023-06-01_06.grb2").unlink()
    with pytest.raises(MeteorologyError, match="a file is missing"):
        files_for(catalog(era5), RELEASE.time, -24)


# -- input files ---------------------------------------------------------------


def test_command_runs_backward_over_the_window(checkout, era5):
    text = command(config(checkout), WINDOW)
    for line in (
        "LDIRECT=-1,",
        "IBDATE=20230531,",
        "IBTIME=180000,",
        "IEDATE=20230601,",
        "IETIME=180000,",
        "IPOUT=1,",
        "IOUT=0,",
        "IOUTPUTFOREACHRELEASE=1,",
        "NXSHIFT=0,",
    ):
        assert f" {line}\n" in text
    assert text.startswith("&COMMAND\n") and text.endswith(" /\n")


def test_command_times_before_ten_are_integers(checkout, era5):
    window = (dt.datetime(2023, 6, 1, 6), dt.datetime(2023, 6, 1, 9, 30))
    text = command(config(checkout, n_hours=3), window)
    assert " LDIRECT=1,\n" in text
    assert " IBTIME=60000,\n" in text and " IETIME=93000,\n" in text


def test_releases_of_a_point(checkout):
    text = releases(RELEASE, 1000)
    assert text.count("&RELEASE\n") == 1
    assert " PARTS=1000,\n" in text and " ZKIND=1,\n" in text
    assert " Z1=25.0,\n" in text and " Z2=25.0,\n" in text


def test_outgrid_is_a_cell_at_the_release():
    """FLEXPART stops when the grid is outside the met, so it must be where the release is."""
    release = PointRelease(
        time="2023-06-01 18:00", longitude=-111.85, latitude=40.77, height=5
    )
    text = outgrid(release)
    assert " OUTLON0=-112.35,\n" in text
    assert " OUTLAT0=40.27,\n" in text


def test_releases_of_a_column_stack_one_particle_per_slab():
    column = ColumnRelease(
        time="2023-06-01 18:00", longitude=-111.8, latitude=40.7, bottom=0, top=100
    )
    text = releases(column, 4)
    assert text.count("&RELEASE\n") == 4
    assert text.count(" PARTS=1,\n") == 4
    for z1, z2 in [(0.0, 25.0), (25.0, 50.0), (50.0, 75.0), (75.0, 100.0)]:
        assert f" Z1={z1},\n Z2={z2},\n" in text


def test_releases_of_a_multipoint_split_the_particles():
    release = MultiPointRelease(
        time="2023-06-01 18:00",
        longitudes=[-111.8, -111.9, -112.0],
        latitudes=[40.7, 40.8, 40.9],
        heights=[1000, 2000, 3000],
        height_ref="msl",
    )
    text = releases(release, 10)
    assert [line for line in text.splitlines() if "PARTS" in line] == [
        " PARTS=4,",
        " PARTS=3,",
        " PARTS=3,",
    ]
    assert text.count(" ZKIND=2,\n") == 3


def test_release_rows_of_a_column_put_particle_k_in_slab_k():
    column = ColumnRelease(
        time="2023-06-01 18:00", longitude=-111.8, latitude=40.7, bottom=0, top=100
    )
    particles = pd.DataFrame({"particle": [3, 1, 4, 2], "age": -60})

    rows = FlexpartModel().release_rows(
        particles, column, FlexpartConfig(n_hours=-1, numpar=4)
    )

    assert rows["particle"].tolist() == [1, 2, 3, 4]
    assert rows["height"].tolist() == [12.5, 37.5, 62.5, 87.5]


def test_release_rows_of_a_multipoint_follow_the_releases_split():
    release = MultiPointRelease(
        time="2023-06-01 18:00",
        longitudes=[-111.8, -111.9, -112.0],
        latitudes=[40.7, 40.8, 40.9],
        heights=[1000, 2000, 3000],
        height_ref="msl",
    )
    particles = pd.DataFrame({"particle": range(1, 11), "age": -60})

    rows = FlexpartModel().release_rows(
        particles, release, FlexpartConfig(n_hours=-1, numpar=10)
    )

    # releases() gives the points 4, 3 and 3 particles, released in order.
    assert rows["height"].tolist() == [1000] * 4 + [2000] * 3 + [3000] * 3
    assert rows["lon"].tolist() == [-111.8] * 4 + [-111.9] * 3 + [-112.0] * 3


def test_release_rows_of_a_multipoint_with_the_last_particles_missing():
    """The last point's particles left the domain: the others stay at their points."""
    release = MultiPointRelease(
        time="2023-06-01 18:00",
        longitudes=[-111.8, -111.9, -112.0],
        latitudes=[40.7, 40.8, 40.9],
        heights=[10, 10, 10],
    )
    config = FlexpartConfig(n_hours=-24, numpar=999)  # 333 particles a point
    particles = pd.DataFrame({"particle": np.arange(1, 667), "age": -60})

    rows = FlexpartModel().release_rows(particles, release, config)

    assert rows.groupby("lon").size().to_dict() == {
        -111.8: 333,
        -111.9: 333,
        -112.0: 333,
    }
    assert rows.set_index("particle").loc[[333, 334, 666], "lon"].tolist() == [
        -111.8,
        -111.9,
        -111.9,
    ]


def test_release_rows_of_a_column_with_the_last_particles_missing():
    """A column's particles that stayed keep the slabs of a column split for ``numpar``."""
    column = ColumnRelease(
        time="2023-06-01 18:00", longitude=-111.8, latitude=40.7, bottom=0, top=100
    )
    particles = pd.DataFrame({"particle": [1, 2, 3], "age": -60})

    rows = FlexpartModel().release_rows(
        particles, column, FlexpartConfig(n_hours=-1, numpar=4)
    )

    assert rows.loc[rows["particle"].isin([1, 2, 3]), "height"].tolist() == [
        12.5,
        37.5,
        62.5,
    ]


@not_on_windows("FLEXPART runs on Linux and macOS; the stand-in is a bash script")
def test_run_trajectories_of_a_column_gives_release_heights(checkout, era5, tmp_path):
    column = ColumnRelease(
        time="2023-06-01 18:00", longitude=-111.848, latitude=40.766, bottom=0, top=50
    )
    particles = runtraj.run_trajectories(
        column,
        {"directory": str(era5)},
        model="flexpart",
        directory=str(checkout),
        n_hours=-24,
        numpar=5,  # the stand-in writes the sample's five particles
        workdir=tmp_path / "work",
    )

    first = particles.groupby("particle")["release_height"].first()
    assert first.tolist() == [(k - 0.5) * 50 / 5 for k in first.index]


def test_partoptions_turn_on_the_met_at_each_particle():
    text = partoptions()
    for name in ("LONGITUDE", "HEIGHT", "MIXINGHEIGHT", "DENSITY", "PRESSURE"):
        assert f" {name}=.true.,\n" in text
    assert " PV=.false.,\n" in text


# -- the model -----------------------------------------------------------------


@not_on_windows("FLEXPART runs on Linux and macOS; the stand-in is a bash script")
def test_run_writes_the_inputs_and_reads_the_particles(checkout, era5, tmp_path):
    workdir = tmp_path / "work"
    workdir.mkdir()
    run = FlexpartModel().run(
        RELEASE, config(checkout), FlexpartMetConfig(directory=era5), workdir
    )

    assert len(run.result) == 5 * 24
    assert "CONGRATULATIONS" in (workdir / FlexpartModel.log_file).read_text()
    # The run ends on the 05-31 18:00 file, so it gets the one before it too.
    assert [p.name for p in run.met_files] == [
        "era5_2023-05-31_06.grb2",
        "era5_2023-05-31_18.grb2",
        "era5_2023-06-01_06.grb2",
        "era5_2023-06-01_18.grb2",
    ]
    assert (workdir / "pathnames").read_text() == (
        "./options/\n./output/\n./met/\n./AVAILABLE\n"
    )
    assert sorted(p.name for p in (workdir / "met").iterdir()) == [
        p.name for p in run.met_files
    ]
    assert (workdir / "options" / "SPECIES" / "SPECIES_001").is_file()
    assert (workdir / "options" / "IGBP_int1.dat").is_symlink()


def test_met_config_refuses_gfs_read_from_the_files(gfs):
    met = FlexpartMetConfig(directory=gfs)
    with pytest.raises(ValueError, match="surface heat flux and stress near zero"):
        met.settings()


def test_met_config_refuses_ecmwf_data_that_is_not_era5(tmp_path):
    import eccodes

    directory = _met_dir(tmp_path / "od")
    for path in directory.iterdir():
        # The first message only, with the operational analysis's class.
        with open(path, "rb") as f:
            h = eccodes.codes_grib_new_from_file(f)
        eccodes.codes_set(h, "marsClass", "od")
        with open(path, "wb") as f:
            eccodes.codes_write(h, f)
        eccodes.codes_release(h)
    with pytest.raises(ValueError, match="MARS class 'od'"):
        FlexpartMetConfig(directory=directory).source()


def test_met_config_has_no_source_setting(era5):
    with pytest.raises(ValidationError, match="source"):
        FlexpartMetConfig(directory=era5, source="era5")


@not_on_windows("FLEXPART runs on Linux and macOS; the stand-in is a bash script")
def test_run_trajectories_returns_flexpart_s_particles(checkout, era5, tmp_path):
    particles = runtraj.run_trajectories(
        RELEASE,
        {"directory": str(era5)},
        model="flexpart",
        directory=str(checkout),
        n_hours=-24,
        workdir=tmp_path / "work",
    )

    assert len(particles) == 5 * 24
    # The met at each particle, for a stage to read.
    assert {"mixed_layer_height", "density", "pressure", "terrain_height"} <= set(
        particles.columns
    )


def test_data_files_are_hashed_so_a_changed_table_is_a_new_settings_folder(checkout):
    model = FlexpartModel()
    before = model.data_files(config(checkout))
    (checkout / "options" / "sfcdata.t").write_text("rougher\n")
    after = model.data_files(config(checkout))

    assert set(before) == {
        "IGBP_int1.dat",
        "sfcdata.t",
        "sfcdepo.t",
        "SPECIES_AIRTRACER",
    }
    assert {name for name in before if before[name] != after[name]} == {"sfcdata.t"}


def test_a_checkout_without_a_data_file_is_not_found(checkout):
    (checkout / "options" / "sfcdepo.t").unlink()
    with pytest.raises(ProgramNotFoundError, match="sfcdepo.t"):
        FlexpartModel().data_files(config(checkout))


def test_sha256_is_the_executable_s(checkout):
    import hashlib

    exe = checkout / "src" / "FLEXPART"
    assert (
        FlexpartModel().sha256(config(checkout))
        == hashlib.sha256(exe.read_bytes()).hexdigest()
    )


def test_eta_runs_the_eta_build(checkout):
    assert config(checkout, eta=True).executable == checkout / "src" / "FLEXPART_ETA"
    with pytest.raises(ProgramNotFoundError, match="make eta=yes"):
        FlexpartModel().sha256(config(checkout, eta=True))


@not_on_windows("FLEXPART runs on Linux and macOS; the stand-in is a bash script")
def test_era5_runs_on_the_meter_build(checkout, era5, tmp_path):
    """FLEXPART's meter build reads ECMWF data too (seen on a real ERA5 run)."""
    met = FlexpartMetConfig(directory=era5)
    run = FlexpartModel().run(RELEASE, config(checkout), met, tmp_path)
    assert len(run.result)


@pytest.mark.skipif(
    sys.platform == "darwin", reason="macOS refuses a stack above 64 MB"
)
@not_on_windows("FLEXPART runs on Linux and macOS; the stand-in is a bash script")
def test_run_raises_the_stack_limit_to_the_hard_limit(checkout, era5, tmp_path):
    """FLEXPART's documentation asks for ``ulimit -s unlimited`` with OpenMP."""
    import resource

    soft, hard = resource.getrlimit(resource.RLIMIT_STACK)
    expected = "unlimited" if hard == resource.RLIM_INFINITY else str(hard // 1024)
    # A low soft limit here, as many systems set, which FLEXPART would inherit.
    resource.setrlimit(resource.RLIMIT_STACK, (8 * 1024 * 1024, hard))
    try:
        FlexpartModel().run(
            RELEASE,
            config(checkout),
            FlexpartMetConfig(directory=era5),
            tmp_path,
        )
    finally:
        resource.setrlimit(resource.RLIMIT_STACK, (soft, hard))
    assert (tmp_path / "stack_limit").read_text().strip() == expected


@not_on_windows("FLEXPART runs on Linux and macOS; the stand-in is a bash script")
def test_run_goes_on_where_the_stack_limit_cannot_be_raised(
    checkout, era5, tmp_path, monkeypatch
):
    """MacOS reports no hard limit and refuses the raise; FLEXPART still runs."""
    import resource

    def refuse(*args):
        raise ValueError("current limit exceeds maximum limit")

    monkeypatch.setattr(resource, "setrlimit", refuse)
    run = FlexpartModel().run(
        RELEASE, config(checkout), FlexpartMetConfig(directory=era5), tmp_path
    )
    assert len(run.result)


def test_version_is_none_without_file_or_git(tmp_path):
    assert FlexpartModel().version(config(tmp_path)) is None


@not_on_windows("FLEXPART runs on Linux and macOS; the stand-in is a bash script")
def test_run_fails_with_flexpart_s_output(checkout, era5, tmp_path):
    exe = checkout / "src" / "FLEXPART"
    exe.write_text("#!/bin/bash\necho ' #### FLEXPART MODEL ERROR! bad'\nexit 1\n")
    workdir = tmp_path / "work"
    workdir.mkdir()

    with pytest.raises(SimulationError, match="MODEL ERROR") as caught:
        FlexpartModel().run(
            RELEASE,
            config(checkout),
            FlexpartMetConfig(directory=era5),
            workdir,
        )
    assert caught.value.reason == "EXIT_STATUS"
    assert "MODEL ERROR" in (workdir / FlexpartModel.log_file).read_text()


@not_on_windows("FLEXPART runs on Linux and macOS; the stand-in is a bash script")
def test_run_without_particle_output(checkout, era5, tmp_path):
    exe = checkout / "src" / "FLEXPART"
    exe.write_text("#!/bin/bash\necho ' CONGRATULATIONS'\n")
    workdir = tmp_path / "work"
    workdir.mkdir()

    with pytest.raises(SimulationError, match="no partoutput") as caught:
        FlexpartModel().run(
            RELEASE,
            config(checkout),
            FlexpartMetConfig(directory=era5),
            workdir,
        )
    assert caught.value.reason == "NO_PARTICLE_DATA"


@not_on_windows("FLEXPART runs on Linux and macOS; the stand-in is a bash script")
def test_run_with_a_particle_file_that_cannot_be_read(checkout, era5, tmp_path):
    bad = tmp_path / "no_lon.nc"
    xr.Dataset({"z": ("particle", [1.0])}).to_netcdf(bad)
    exe = checkout / "src" / "FLEXPART"
    exe.write_text(
        f"#!/bin/bash\ncp {bad} output/partoutput_x.nc\necho ' CONGRATULATIONS'\n"
    )
    workdir = tmp_path / "work"
    workdir.mkdir()

    with pytest.raises(SimulationError, match="has no lon, lat") as caught:
        FlexpartModel().run(
            RELEASE,
            config(checkout),
            FlexpartMetConfig(directory=era5),
            workdir,
        )
    assert caught.value.reason == "NO_PARTICLE_DATA"


@not_on_windows("FLEXPART runs on Linux and macOS; the stand-in is a bash script")
def test_run_timeout(checkout, era5, tmp_path):
    exe = checkout / "src" / "FLEXPART"
    exe.write_text("#!/bin/bash\nsleep 30\n")
    workdir = tmp_path / "work"
    workdir.mkdir()

    with pytest.raises(SimulationError, match="timeout") as caught:
        FlexpartModel().run(
            RELEASE,
            config(checkout),
            FlexpartMetConfig(directory=era5),
            workdir,
            timeout=1,
        )
    assert caught.value.reason == "TIMEOUT"


def test_run_refuses_missing_met_before_running(checkout, era5, tmp_path):
    shutil.rmtree(checkout / "src")  # would fail if it ran
    window = (dt.datetime(2023, 6, 2), dt.datetime(2023, 6, 3))
    workdir = tmp_path / "work"
    workdir.mkdir()

    with pytest.raises(MeteorologyError):
        FlexpartModel().run(
            RELEASE.model_copy(update={"time": window[1]}),
            config(checkout),
            FlexpartMetConfig(directory=era5),
            workdir,
        )
    assert not np.any([p.name == "options" for p in workdir.iterdir()])


@not_on_windows("FLEXPART runs on Linux and macOS; the stand-in is a bash script")
def test_a_project_runs_flexpart(checkout, era5, tmp_path):
    from runtraj import Project

    project = Project.init(
        tmp_path / "proj",
        [RELEASE],
        models={"flexpart": {"n_hours": -24, "directory": str(checkout)}},
        mets={"era5": {"directory": str(era5)}},
        variants={"era5": {}},
        output=str(tmp_path / "out"),
    )

    project.run(compute_root=tmp_path / "compute")

    assert project.status()["state"].tolist() == ["complete"]
    # A new Project reads the result back from the output directory.
    particles = Project(tmp_path / "proj").particles()
    assert len(particles) == 5 * 24
    assert "mixed_layer_height" in particles.columns


@not_on_windows("FLEXPART runs on Linux and macOS; the stand-in is a bash script")
def test_a_flexpart_run_writes_the_columns_it_promises(checkout, era5):
    """The stand-in writes a real run's file: every column of columns(), zsfc among them."""
    assert "terrain_height" in FlexpartModel().columns(config(checkout))
    check_model(
        FlexpartModel(), config(checkout), FlexpartMetConfig(directory=era5), RELEASE
    )


def test_check_finds_no_missing_zsfc_for_flexpart(checkout, era5, tmp_path):
    """FLEXPART always writes zsfc, so a multipoint release above sea level needs nothing more."""
    from runtraj import Project

    release = MultiPointRelease(
        time="2023-06-01 18:00",
        longitudes=[-111.848, -111.8488],
        latitudes=[40.766, 40.766],
        heights=[1500.0, 1510.0],
        height_ref="msl",
    )
    project = Project.init(
        tmp_path / "proj",
        [release],
        models={"flexpart": {"n_hours": -24, "directory": str(checkout)}},
        mets={"era5": {"directory": str(era5)}},
        variants={"era5": {}},
        output=str(tmp_path / "out"),
    )

    assert "terrain_height" not in set(project.check()["check"])


@pytest.mark.skipif(sys.platform != "win32", reason="the refusal is Windows' own")
def test_run_on_windows_says_flexpart_does_not_run_there(checkout, era5, tmp_path):
    with pytest.raises(SimulationError, match="Linux and macOS"):
        FlexpartModel().run(
            RELEASE,
            config(checkout),
            FlexpartMetConfig(directory=era5),
            tmp_path,
        )


#: A stand-in FLEXPART that says it started, waits about 2 s, then says it finished.
SLOW = "#!/bin/sh\ntouch started\nsleep 2\ntouch finished\n"


def _run_slow_stand_in(root: str, workdir: str) -> None:
    """Run the slow stand-in through run_flexpart, in a process the test kills."""
    run_flexpart(Path(workdir), config(Path(root)))


@not_on_windows("FLEXPART runs on Linux and macOS only")
def test_a_worker_killed_outright_ends_the_flexpart_it_started(checkout, tmp_path):
    """A worker the out-of-memory killer ends runs no finally block; its FLEXPART used to run on."""
    import multiprocessing
    import time

    (checkout / "src" / "FLEXPART").write_text(SLOW)
    workdir = tmp_path / "work"
    workdir.mkdir()
    process = multiprocessing.get_context("spawn").Process(
        target=_run_slow_stand_in, args=(str(checkout), str(workdir))
    )
    process.start()
    deadline = time.monotonic() + 60
    while not (workdir / "started").exists():
        assert time.monotonic() < deadline, "the stand-in never started"
        time.sleep(0.1)

    process.kill()
    process.join()
    time.sleep(3)  # longer than the stand-in waits

    assert not (workdir / "finished").exists()

"""
The core on a transport model unlike HYSPLIT: the toy in ``tests/fixtures/models.py``.

Each test runs a part of the core (run, status, check, fetch, stages,
transforms) on the toy, which writes no row at ``age = 0``, numbers its
particles its own way, and has no executable, workdir, log or met files.
A test here fails when the core leans on something only HYSPLIT does.
"""

from __future__ import annotations

import datetime as dt

import pandas as pd
import pytest
import xarray as xr
import yaml

import runtraj
from runtraj import ColumnRelease, MultiPointRelease, PointRelease, Project, models
from runtraj.exceptions import SimulationError
from runtraj.models import ModelRun
from runtraj.testing import check_model
from runtraj.transforms import (
    FirstOrderLifetime,
    PressureWeighting,
    apply_transforms,
    dry_deposition_survival,
)

from .fixtures.factories import make_met_config
from .fixtures.models import PARTICLE_STEP, TOY, ToyConfig, ToyMet, ToyModel
from .fixtures.stages import CELLS, COUNT, COUNT_V2

NOON = dt.datetime(2023, 1, 1, 12)


def _release(hour: int = 12) -> PointRelease:
    return PointRelease(
        time=NOON + dt.timedelta(hours=hour - 12),
        longitude=-111.85,
        latitude=40.77,
        height=5.0,
    )


def _project(tmp_path, releases=None, *, toy=None, **settings) -> Project:
    """Make a project whose one model is the toy, and one met that names no files."""
    settings.setdefault("variants", {"toy": {}})
    settings.setdefault("mets", {"toy": {"weather": "hrrr"}})
    settings.setdefault("models", {"toy": {"class": TOY, "n_hours": -3, **(toy or {})}})
    return Project.init(
        tmp_path / "proj",
        releases=releases or [_release(12), _release(13)],
        **settings,
    )


def _run(project: Project) -> pd.DataFrame:
    return project.run(compute_root=project.directory.parent / "compute")


def _first(project: Project) -> runtraj.Simulation:
    row = project.simulations.iloc[0]
    return project.simulation(row["release"], row["variant"])


def test_a_project_runs_on_the_toy_and_is_complete(tmp_path):
    project = _project(tmp_path)

    assert (project.status()["state"] == "pending").all()
    _run(project)

    assert (project.status()["state"] == "complete").all()
    assert project.incomplete().empty
    # The toy needs no workdir, so none is made in the compute root.
    assert not any((project.directory.parent / "compute").rglob("*"))
    particles = project.particles(project.simulations)
    assert set(particles["particle"]) == {PARTICLE_STEP * k for k in (1, 2, 3, 4)}
    assert (particles["age"] < 0).all()  # no row at the release
    assert "flux_sensitivity" not in particles.columns


def test_a_toy_run_records_no_met_files(tmp_path):
    project = _project(tmp_path)
    _run(project)

    meta = runtraj.particles.particles_metadata(_first(project).path("particles"))
    assert meta.met_files == []
    assert meta.settings["model"]["name"] == TOY
    assert meta.settings["model"]["sha256"] is None  # no executable
    assert "label" not in meta.settings  # the toy's unrecorded field


def test_a_changed_toy_setting_is_another_settings_folder(tmp_path):
    project = _project(
        tmp_path,
        [_release(12)],
        variants={"few": {}, "many": {"n_particles": 6}, "noted": {"label": "x"}},
    )
    _run(project)

    folders = {name: v.result_hash for name, v in project.variants.items()}
    assert folders["few"] != folders["many"]
    assert folders["few"] == folders["noted"]  # an unrecorded field changes nothing
    counts = project.particles(project.simulations).groupby("variant")["particle"]
    assert counts.nunique().to_dict() == {"few": 4, "many": 6, "noted": 4}


def test_toy_realizations_run_with_their_own_seeds(tmp_path):
    project = _project(
        tmp_path,
        [_release(12)],
        toy={"seed": 7},
        variants={"ens": {"realizations": 2}},
    )
    _run(project)

    particles = project.particles(project.simulations)
    assert sorted(particles["realization"].unique()) == [0, 1]
    first, second = (
        g.sort_values(["age", "particle"])["lon"].to_numpy()
        for _, g in particles.groupby("realization")
    )
    assert not (first == second).all()
    # Realization k runs with seed + k, so each repeats a run with that seed.
    for k, lon in enumerate((first, second)):
        alone = runtraj.run_trajectories(
            _release(12), {"weather": "hrrr"}, model=TOY, n_hours=-3, seed=7 + k
        )
        assert lon.tolist() == alone.sort_values(["age", "particle"])["lon"].tolist()


def test_check_and_fetch_find_nothing_for_a_model_without_met_files(tmp_path):
    # A met that HYSPLIT would check and fetch: a folder without the release's
    # files, and a download. Only the model may act on these keys.
    (tmp_path / "met").mkdir()
    met = {"weather": "hrrr", "directory": str(tmp_path / "met"), "download": "hrrr"}
    project = _project(tmp_path, mets={"toy": met})

    assert project.check().empty
    assert project.fetch().empty


def test_fetch_asks_a_met_that_needs_the_next_step_for_a_window_past_the_runs_end(
    tmp_path, monkeypatch
):
    """The core widens the window by the met's ``needs_next_step``; a met does not."""
    asked = []

    def fetch(self, windows):
        asked.extend(windows)
        return pd.DataFrame(columns=["file", "message"])

    monkeypatch.setattr(ToyMet, "fetch", fetch)
    project = _project(tmp_path, releases=[_release(12)])  # 12:00, three hours back
    past = pd.Timedelta(microseconds=1)

    project.fetch()
    monkeypatch.setattr(ToyMet, "needs_next_step", True)
    project.fetch()

    nine, noon = pd.Timestamp("2023-01-01 09:00"), pd.Timestamp(NOON)
    assert asked == [(nine, noon), (nine - past, noon)]


def test_a_stage_runs_on_the_toys_particles(tmp_path):
    project = _project(tmp_path, stages={"count": {"class": COUNT}})
    _run(project)

    assert (project.status()["count"]).all()
    sim = _first(project)
    assert sim.path("count").read_text() == str(len(sim.particles))


def test_run_trajectories_runs_the_toy_without_a_workdir(tmp_path):
    particles = runtraj.run_trajectories(
        _release(), {"weather": "hrrr"}, model=TOY, n_hours=2, step=30
    )

    assert sorted(particles["age"].unique()) == [1800, 3600, 5400, 7200]
    assert (particles["time"] > pd.Timestamp(NOON)).all()
    with pytest.raises(ValueError, match="numpar"):
        runtraj.run_trajectories(
            _release(), {"weather": "hrrr"}, model=TOY, n_hours=2, numpar=5
        )


def test_transforms_weigh_the_toys_particles(tmp_path):
    particles = runtraj.run_trajectories(
        _release(), {"weather": "hrrr"}, model=TOY, n_hours=-2, step=30
    )

    weighted = apply_transforms(particles, [FirstOrderLifetime(lifetime_hours=1)])

    # The first row is a whole step after the release, and already loses some.
    first = weighted.loc[weighted["age"] == -30, "weight"]
    assert (first < 1).all()
    assert weighted.groupby("particle")["weight"].is_monotonic_decreasing.all()


def test_a_run_names_its_transport_model_with_the_particles():
    particles = runtraj.run_trajectories(
        _release(), {"weather": "hrrr"}, model=TOY, n_hours=-1, step=1
    )

    assert particles.attrs["transport_model"] == "toy"


def test_dry_deposition_runs_on_toy_rows_a_minute_apart():
    particles = runtraj.run_trajectories(
        _release(), {"weather": "hrrr"}, model=TOY, n_hours=-1, step=1
    )

    survived = dry_deposition_survival(
        particles, velocity=0.01, surface_layer_depth=50.0
    )

    assert ((survived > 0) & (survived <= 1)).all()


# ---------------------------------------------------------------------------
# Release heights from the model's release rows, and HYSPLIT's own release rule
# ---------------------------------------------------------------------------


def test_a_toy_column_releases_heights_are_inside_the_column():
    release = ColumnRelease(
        time=NOON, longitude=-111.85, latitude=40.77, bottom=0, top=100
    )
    particles = runtraj.run_trajectories(release, {}, model=TOY, n_hours=-1, seed=1)

    # The toy's release rows say where each particle started, and are used as they are.
    heights = particles.drop_duplicates("particle")["release_height"]
    assert heights.between(0, 100).all()
    rows = ToyModel().release_rows(particles, release, ToyConfig(n_hours=-1))
    assert heights.tolist() == rows["height"].tolist()


def test_a_toy_multipoint_release_may_repeat_a_location():
    release = MultiPointRelease(
        time=NOON,
        longitudes=[-111.85, -111.85, -111.80],
        latitudes=[40.77, 40.77, 40.80],
        heights=[5.0, 50.0, 20.0],
    )
    particles = runtraj.run_trajectories(
        release, {}, model=TOY, n_hours=-1, n_particles=6
    )

    # The toy deals particles out over the points in turn: 10, 40 at the first.
    heights = particles.groupby("particle")["release_height"].first()
    assert heights.to_dict() == {
        10: 5.0,
        20: 50.0,
        30: 20.0,
        40: 5.0,
        50: 50.0,
        60: 20.0,
    }


class _NoReleaseRows(ToyModel):
    """The toy without ``release_rows``: it writes no row at age = 0 and says nothing of where particles started."""

    release_rows = None


def test_a_model_with_no_release_rows_fails_a_column_release(monkeypatch):
    monkeypatch.setitem(models.MODELS, "bare", _NoReleaseRows)
    release = ColumnRelease(
        time=NOON, longitude=-111.85, latitude=40.77, bottom=0, top=100
    )

    with pytest.raises(SimulationError, match="no row at age = 0") as error:
        runtraj.run_trajectories(release, {}, model="bare", n_hours=-1)
    assert error.value.reason == "NO_RELEASE_ROWS"
    # A point release needs no release rows.
    assert len(runtraj.run_trajectories(_release(), {}, model="bare", n_hours=-1))


def test_check_lists_a_release_only_for_the_model_that_refuses_it(tmp_path):
    release = MultiPointRelease(
        time=NOON,
        longitudes=[-111.85, -111.85, -111.80],
        latitudes=[40.77, 40.77, 40.80],
        heights=[5.0, 50.0, 20.0],
    )
    toy = _project(tmp_path / "toy", [release])
    assert toy.check().empty

    both = _project(
        tmp_path / "both",
        [release],
        mets={"toy": {"weather": "hrrr"}, "hrrr": make_met_config(tmp_path / "met")},
        variants={
            "toy": {"model": "toy", "met": "toy"},
            "hysplit": {"model": "hysplit", "met": "hrrr"},
        },
        models={
            "toy": {"class": TOY, "n_hours": -3},
            "hysplit": {"n_hours": -3},
        },
    )
    found = both.check()
    refused = found[found["check"] == "release_refused"]
    assert list(refused["variant"]) == ["hysplit"]
    assert list(refused["release"]) == [release.id]
    assert "line source" in refused["message"].iloc[0]


def test_check_reads_the_columns_each_transport_model_writes(tmp_path):
    """The toy writes no terrain_height and HYSPLIT's default list has it: the core's check and a stage's see which."""
    release = MultiPointRelease(
        time=NOON,
        longitudes=[-111.85, -111.8508],
        latitudes=[40.77, 40.77],
        heights=[5.0, 10.0],
        height_ref="msl",
    )
    project = _project(
        tmp_path,
        [release],
        mets={"toy": {"weather": "hrrr"}, "hrrr": make_met_config(tmp_path / "met")},
        stages={"count": {"class": COUNT}},
        variants={
            "toy": {"model": "toy", "met": "toy"},
            "hysplit": {"model": "hysplit", "met": "hrrr"},
        },
        models={"toy": {"class": TOY, "n_hours": -3}, "hysplit": {"n_hours": -3}},
    )

    found = project.check()

    assert ToyModel().columns(ToyConfig(n_hours=-3)) == (
        "particle", "age", "lon", "lat", "zagl",
    )  # fmt: skip
    for check in (
        "terrain_height",
        "count_terrain_height",
    ):  # the core's, and the stage's
        assert list(found[found["check"] == check]["variant"]) == ["toy"]
    (message,) = found[found["check"] == "terrain_height"]["message"]
    assert f"The transport model {TOY} is not asked for terrain_height" in message


class _RefusesLate(ToyModel):
    """The toy, refusing any release after noon: a model that cannot run every release."""

    def check_releases(self, releases: pd.DataFrame, config) -> pd.DataFrame:
        """Return the releases after noon, as the protocol's table."""
        late = releases[releases["release"].str.startswith("202301011300")]
        return pd.DataFrame(
            {
                "check": "release_refused",
                "release": late["release"].unique(),
                "message": "The toy runs nothing after noon.",
            },
            columns=["check", "release", "message"],
        )


def test_the_core_refuses_a_release_the_model_lists_before_it_runs(monkeypatch):
    monkeypatch.setitem(models.MODELS, "late", _RefusesLate)

    with pytest.raises(SimulationError, match="after noon") as error:
        runtraj.run_trajectories(_release(13), {}, model="late", n_hours=-1)
    assert error.value.reason == "RELEASE_REFUSED"
    assert len(runtraj.run_trajectories(_release(12), {}, model="late", n_hours=-1))


# ---------------------------------------------------------------------------
# A second type of result: the toy's counts, a concentration result.
# ---------------------------------------------------------------------------


def _two_types(tmp_path, **settings) -> Project:
    """A project with a variant of particles and one of counts on a grid."""
    return _project(
        tmp_path, variants={"toy": {}, "grid": {"counts": True}}, **settings
    )


def test_a_concentration_variant_runs_beside_a_particles_one(tmp_path):
    project = _two_types(tmp_path)
    assert project.variants["grid"].result == "concentration"
    _run(project)

    status = project.status()
    assert (status["state"] == "complete").all()
    by_variant = status.set_index("variant")
    # A column per type, NA where the variant does not make it.
    assert by_variant.loc["toy", "particles"].all()
    assert by_variant.loc["grid", "particles"].isna().all()
    assert by_variant.loc["grid", "concentration"].all()
    assert by_variant.loc["toy", "concentration"].isna().all()
    files = sorted((project.output.directory / "concentration").rglob("*.nc"))
    assert len(files) == 2
    assert project.output.kinds() == ["particles", "concentration"]


def test_a_concentration_result_reads_back_as_the_model_made_it(tmp_path):
    project = _two_types(tmp_path)
    _run(project)

    results = project.concentration()
    assert [key[1] for key in results] == ["grid", "grid"]
    tree = next(iter(results.values()))
    cells = tree["cells"].to_dataset()
    # Every one of the toy's 4 particles is counted once.
    assert float(cells["TOY"].sum()) == 4
    assert tree.attrs["release"] == next(iter(results))[0]
    sim = project.simulation(project.releases["release"].iloc[0], "grid")
    assert sim.has_result and not sim.has("particles")
    assert float(sim.result["cells"].to_dataset()["TOY"].sum()) == 4
    particles = project.simulation(project.releases["release"].iloc[0], "toy")
    # One read, whichever name reads it.
    assert particles.result is particles.particles
    assert sim.result is sim.concentration
    assert sim.result_path.suffix == ".nc"


def test_each_type_is_read_by_its_own_verb(tmp_path):
    project = _two_types(tmp_path)
    _run(project)

    # Unselected, each verb takes the variants of its type.
    assert set(project.particles()["variant"]) == {"toy"}
    with pytest.raises(ValueError, match="make no particles"):
        project.particles(project.simulations)
    with pytest.raises(ValueError, match="make no concentration"):
        project.concentration(project.simulations)
    sim = project.simulation(project.releases["release"].iloc[0], "toy")
    with pytest.raises(FileNotFoundError, match="makes particles"):
        sim.concentration  # noqa: B018


def test_a_stage_on_a_concentration_variant_is_refused(tmp_path):
    with pytest.raises(ValueError, match="count reads particles"):
        _two_types(tmp_path, stages={"count": {"class": COUNT}})
    # Left out of that variant, the stage runs on the other.
    project = _project(
        tmp_path / "null",
        variants={"toy": {}, "grid": {"counts": True, "stages": {"count": None}}},
        stages={"count": {"class": COUNT}},
    )
    _run(project)
    assert (project.status()["state"] == "complete").all()


def test_a_concentration_run_that_made_nothing_fails_with_its_type(
    tmp_path, monkeypatch
):
    project = _two_types(tmp_path)
    monkeypatch.setattr(
        ToyModel,
        "run",
        lambda self, *args, **kwargs: ModelRun(result=xr.DataTree()),
    )
    _run(project)

    failed = project.status().set_index("variant").loc["grid"]
    assert (failed["state"] == "failed").all()
    assert (failed["stage"] == "concentration").all()
    assert (failed["reason"] == "NO_CONCENTRATION_DATA").all()


def test_run_trajectories_returns_the_type_the_settings_make():
    tree = runtraj.run_trajectories(
        _release(), {"weather": "hrrr"}, model=TOY, n_hours=2, counts=True
    )
    assert isinstance(tree, xr.DataTree)
    particles = runtraj.run_trajectories(
        _release(), {"weather": "hrrr"}, model=TOY, n_hours=2
    )
    assert "time" in particles.columns


def test_check_model_holds_a_concentration_model_to_its_type():
    check_model(ToyModel(), ToyConfig(n_hours=-2, counts=True), ToyMet(), _release())


# ---------------------------------------------------------------------------
# What the core once took from HYSPLIT, found by the toy. Each test fails
# if it comes back.
# ---------------------------------------------------------------------------


def test_a_toy_run_has_no_log(tmp_path):
    project = _project(tmp_path)
    _run(project)

    with pytest.raises(FileNotFoundError, match="No log"):
        _first(project).log  # noqa: B018


def test_dry_deposition_on_hourly_toy_rows_names_no_hysplit_setting():
    particles = runtraj.run_trajectories(
        _release(), {"weather": "hrrr"}, model=TOY, n_hours=-2, step=60
    )

    with pytest.raises(ValueError, match="every one-minute time step") as error:
        dry_deposition_survival(particles, velocity=0.01)
    # HYSPLIT's setting may be named only as HYSPLIT's.
    assert "outdt" not in str(error.value).split("HYSPLIT")[0]


def test_pressure_weighting_without_pres_names_no_hysplit_setting():
    release = ColumnRelease(
        time=NOON, longitude=-111.85, latitude=40.77, bottom=0, top=100
    )
    particles = runtraj.run_trajectories(release, {}, model=TOY, n_hours=-1, seed=1)

    with pytest.raises(ValueError, match="'pressure'") as error:
        PressureWeighting().apply(particles)
    assert "varsiwant" not in str(error.value).split("HYSPLIT")[0]


def test_a_stage_that_reads_concentration_runs_on_that_type_alone(tmp_path):
    with pytest.raises(ValueError, match="cells reads concentration"):
        _two_types(tmp_path, stages={"cells": {"class": CELLS}})
    project = _project(
        tmp_path / "cells",
        variants={"toy": {"stages": {"cells": None}}, "grid": {"counts": True}},
        stages={"cells": {"class": CELLS}},
    )
    _run(project)
    assert (project.status()["state"] == "complete").all()
    grid = project.variants["grid"]
    # Its settings folder is keyed by the concentration result it read.
    folder = project.output.path("cells", grid, project.releases["release"].iloc[0])
    assert float(folder.read_text()) == 4
    (settings,) = project.output.directory.joinpath("cells").glob("*/_settings.yaml")
    record = yaml.safe_load(settings.read_text())
    assert set(record["reads"]) == {"concentration"}


def test_a_verb_of_a_type_no_variant_makes_says_so(tmp_path):
    # An empty result would hide a variant that was meant to make the type.
    project = _project(tmp_path)
    with pytest.raises(
        ValueError, match="No variant of this project makes concentration"
    ):
        project.concentration()
    with pytest.raises(ValueError, match="its variants make particles"):
        project.trajectories()


def test_a_stage_version_makes_new_files_in_a_folder_of_its_own(tmp_path):
    from runtraj.identity import stage_hash
    from runtraj.output import Output

    project = _project(tmp_path, stages={"count": {"class": COUNT}})
    _run(project)
    before = project.variants["toy"]
    config = project.directory / "config.yaml"
    config.write_text(config.read_text().replace(COUNT, COUNT_V2))

    again = Project(project.directory)
    variant = again.variants["toy"]
    assert variant.stage_settings == before.stage_settings
    assert variant.stage_hashes["count"] == stage_hash(
        "count",
        variant.stage_settings["count"],
        variant.result_hash,
        {},
        version="2",
    )
    assert variant.stage_hashes["count"] != before.stage_hashes["count"]
    # The particles are shared; the old count files no longer count.
    assert (again.status()["state"] == "pending").all()
    _run(again)
    assert (again.status()["state"] == "complete").all()
    folder = again.output.folder("count", variant)
    record = yaml.safe_load((folder / "_settings.yaml").read_text())
    assert record["stage_version"] == "2"
    # A new Output finds the folder again from what it recorded.
    fresh = Output(again.output.directory)
    name = folder.name.removeprefix("settings=")
    assert fresh._read_hash("count", name) == variant.stage_hashes["count"]
    assert before.stage_hashes["count"] == stage_hash(
        "count", before.stage_settings["count"], before.result_hash, {}
    )


def test_trajectories_of_an_ensemble_tell_their_realizations_apart(tmp_path):
    project = _project(
        tmp_path,
        [_release(12)],
        toy={"seed": 7, "trajectories": True},
        variants={"ens": {"realizations": 2}},
    )
    _run(project)

    found = project.trajectories()
    assert list(found.columns[:3]) == ["release", "variant", "realization"]
    assert sorted(found["realization"].unique()) == [0, 1]
    key = ["release", "variant", "realization", "trajectory"]
    assert not found.duplicated([*key, "age"]).any()
    # An empty table has the same first columns.
    assert list(project.trajectories(project.simulations.iloc[:0]).columns) == key[:3]


def test_particles_of_a_project_with_no_particle_variant_says_so(tmp_path):
    # An empty table would hide a variant that was meant to make particles.
    project = _project(tmp_path, toy={"trajectories": True})
    with pytest.raises(ValueError, match="No variant of this project makes particles"):
        project.particles()

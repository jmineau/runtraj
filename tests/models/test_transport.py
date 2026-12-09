"""Tests for the transport model boundary."""

from __future__ import annotations

import pandas as pd
import pytest

from runtraj.config import ProjectConfig
from runtraj.exceptions import SimulationError
from runtraj.execution.worker import run_result
from runtraj.models import ModelRun, TransportModel, get_model, run_window
from runtraj.models.hysplit import HysplitConfig, HysplitMetConfig, HysplitModel, Met
from runtraj.models.hysplit.particle import PARTICLE_FILE
from runtraj.output import Output
from runtraj.particles import particles_metadata
from runtraj.simulation import Simulation
from tests.fixtures.factories import blocks

from ..fixtures.factories import make_met_config, make_met_files, make_variant


def test_get_model_returns_hysplit_by_name():
    assert isinstance(get_model("hysplit"), HysplitModel)
    assert get_model("hysplit").name == "hysplit"


def test_get_model_imports_a_model_by_its_path():
    model = get_model("runtraj.models.hysplit.HysplitModel")
    assert isinstance(model, HysplitModel)
    with pytest.raises(
        ImportError,
        match="config.yaml names nopkg.models.Missing, but nopkg is not "
        "installed here. Install the package that provides nopkg and run this again.",
    ):
        get_model("nopkg.models.Missing")


def test_get_model_names_the_models_it_knows():
    with pytest.raises(ValueError, match=r"Unknown transport model 'name'.*flexpart"):
        get_model("name")


def test_hysplit_model_build_is_the_hycs_std_on_path_or_in_directory(tmp_path):
    import hashlib

    from runtraj.models.hysplit import find_program

    from ..fixtures.factories import make_hysplit_dir, program_path

    model = HysplitModel()
    on_path = find_program("hycs_std")
    assert model.sha256(HysplitConfig(n_hours=-1)) == (
        hashlib.sha256(on_path.read_bytes()).hexdigest()
    )

    folder = make_hysplit_dir(tmp_path / "hysplit", "hysplit.v9.9.9")
    exe = program_path(folder / "exec")
    config = HysplitConfig(n_hours=-1, directory=folder)
    assert model.version(config) == "hysplit.v9.9.9"
    assert model.sha256(config) == hashlib.sha256(exe.read_bytes()).hexdigest()


def test_the_settings_record_the_model_that_makes_the_particles(tmp_path):
    met = make_met_config(tmp_path)
    variant = (
        ProjectConfig(**blocks(mets={"hrrr": met}, n_hours=-1, variants={"hrrr": {}}))
    ).resolve()["hrrr"]
    model = get_model(variant.model)
    assert variant.build.version == model.version(variant.transport)
    assert variant.run_settings["model"]["sha256"] == model.sha256(variant.transport)


def _fake_hysplit(monkeypatch) -> dict:
    """Stand in for writing the inputs, running hycs_std, and reading its particles; return what they were given."""
    from runtraj.models.hysplit import model as model_module

    seen: dict = {}

    def write_inputs(workdir, release_time, locations, config, met_files, kmsl):
        workdir.mkdir(parents=True)
        seen.update(workdir=workdir, met_files=met_files)

    def run_hycs_std(workdir, timeout):
        seen["timeout"] = timeout
        (workdir / "hysplit.log").write_text("")
        (workdir / PARTICLE_FILE).write_text("")

    monkeypatch.setattr(model_module, "write_inputs", write_inputs)
    monkeypatch.setattr(model_module, "run_hycs_std", run_hycs_std)
    monkeypatch.setattr(
        model_module,
        "read_particle_dat",
        lambda path, columns: pd.DataFrame({"particle": [1]}),
    )
    return seen


def test_hysplit_model_reads_the_met_in_place_and_records_the_source(
    tmp_path, point_release, monkeypatch
):
    seen = _fake_hysplit(monkeypatch)
    params = HysplitConfig(n_hours=-1)
    make_met_files(tmp_path / "archive", point_release.time, params.n_hours)
    met = make_met_config(tmp_path / "archive")
    window = run_window(point_release.time, params.n_hours)
    source = Met(met).files_for(window)
    cropped = [tmp_path / "crops" / path.name for path in source]
    for path, crop in zip(source, cropped, strict=True):
        crop.parent.mkdir(exist_ok=True)
        crop.write_bytes(path.read_bytes())
    # A cropped met hands HYSPLIT its crops in place of the source files.
    monkeypatch.setattr(Met, "readable", lambda self, files: cropped)

    result = HysplitModel().run(
        point_release, params, met, window, tmp_path / "work", timeout=30
    )

    assert isinstance(result, ModelRun)
    assert result.met_files == source  # the record names the source files
    assert seen["met_files"] == cropped  # HYSPLIT reads the crops
    assert seen["workdir"] == tmp_path / "work"
    assert seen["timeout"] == 30


def test_run_particles_goes_through_the_model_the_settings_name(
    tmp_path, point_release, monkeypatch
):
    calls: list[dict] = []

    class _Model(TransportModel):
        name = "hysplit"

        def run(self, release, params, met, window, workdir=None, timeout=None):
            calls.append({"release": release, "timeout": timeout, "workdir": workdir})
            particles = pd.DataFrame(
                {
                    "age": [-60.0],
                    "particle": [1.0],
                    "lon": [-111.9],
                    "lat": [40.7],
                    "zagl": [10.0],
                    "flux_sensitivity": [1e-5],
                }
            )
            return ModelRun(result=particles, met_files=[tmp_path / "met_file"])

    asked: list[str] = []
    monkeypatch.setattr(
        "runtraj.models.run.get_model", lambda name: asked.append(name) or _Model()
    )
    met_config = make_met_config(tmp_path)
    variant = make_variant(met_config=met_config, n_hours=-1, numpar=1)
    sim = Simulation(point_release, variant, Output(tmp_path / "output"))

    traj = run_result(sim, workdir=tmp_path / "work", timeout=45)

    assert asked == ["hysplit"]
    assert calls[0]["release"] == point_release
    assert calls[0]["timeout"] == 45  # the timeout reaches the model
    assert len(traj) == 1
    assert sim.has("particles")
    assert particles_metadata(sim.path("particles")).met_files == [
        tmp_path / "met_file"
    ]


class _Plain(TransportModel):
    """A transport model with every default: it makes particles and gives no release rows."""

    name = "plain"

    def run(self, release, config, met, window, workdir=None, timeout=None):
        raise NotImplementedError


class _EchoModel(TransportModel):
    """A transport model that records what it was given and returns one particle."""

    name = "echo"
    config_class = HysplitConfig
    met_config_class = HysplitMetConfig
    seen: dict = {}

    def sha256(self, config):
        return None

    def version(self, config):
        return "1"

    def data_files(self, config):
        return None

    def run(self, release, config, met, window, workdir=None, timeout=None):
        if workdir is not None:
            (workdir / "CONTROL").write_text("")
        type(self).seen = {
            "config": config,
            "met": met,
            "workdir": workdir,
            "window": window,
            "timeout": timeout,
        }
        particles = pd.DataFrame(
            {
                "particle": [1, 1],
                "age": [-1.0, config.n_hours * 60.0],
                "lon": [-111.9, -112.0],
                "lat": [40.7, 40.6],
                "zagl": [5.0, 20.0],
            }
        )
        return ModelRun(particles, met_files=[])


@pytest.fixture
def echo(monkeypatch):
    from runtraj import models

    monkeypatch.setitem(models.MODELS, "echo", _EchoModel)
    return _EchoModel


def _met(tmp_path) -> dict:
    return make_met_config(tmp_path)


def test_run_trajectories_returns_the_particles_and_removes_its_workdir(
    tmp_path, point_release, echo
):
    from runtraj import run_trajectories

    particles = run_trajectories(
        point_release, _met(tmp_path), model="echo", n_hours=-24, numpar=50, timeout=9
    )

    assert particles["particle"].unique().tolist() == [1]
    # time is the release time plus age, as a table read from a file has.
    expected = pd.Timestamp(point_release.time) + pd.to_timedelta(
        particles["age"], unit="s"
    )
    pd.testing.assert_series_equal(particles["time"], expected, check_names=False)
    assert echo.seen["config"].numpar == 50
    assert echo.seen["timeout"] == 9
    assert echo.seen["met"].directory == tmp_path.resolve()
    # The model ran in a temporary workdir (it wrote CONTROL there), removed after.
    workdir = echo.seen["workdir"]
    assert workdir.name.startswith("runtraj-")
    assert not workdir.exists()
    start, end = echo.seen["window"]
    assert end == point_release.time and (end - start).total_seconds() == 24 * 3600


def test_run_trajectories_keeps_a_workdir_it_was_given(tmp_path, point_release, echo):
    from runtraj import run_trajectories

    run_trajectories(
        point_release,
        _met(tmp_path),
        model="echo",
        n_hours=-24,
        workdir=tmp_path / "w",
    )
    assert (tmp_path / "w" / "CONTROL").exists()
    with pytest.raises(ValueError, match="not empty"):
        run_trajectories(
            point_release,
            _met(tmp_path),
            model="echo",
            n_hours=-24,
            workdir=tmp_path / "w",
        )


class _Logged(_EchoModel):
    """The echo model with a log, which fails when told to."""

    log_file = "model.log"
    fails = False
    given = None

    def run(self, release, config, met, window, workdir=None, timeout=None):
        type(self).given = workdir
        (workdir / self.log_file).write_text("model log\n")
        if self.fails:
            raise SimulationError("it failed")
        return super().run(release, config, met, window, workdir, timeout)


def test_a_model_given_no_workdir_runs_in_a_temporary_one_and_its_log_is_read(
    point_release,
):
    from runtraj.models.run import _run_one

    run = _run_one(_Logged(), point_release, HysplitConfig(n_hours=-24), {}, None, None)

    assert run.log == "model log\n"
    assert not _Logged.given.exists()  # removed after the run


def test_a_failed_run_raises_with_the_log_its_model_names(point_release, tmp_path):
    from runtraj.models.run import _run_one

    model = _Logged()
    model.fails = True
    with pytest.raises(SimulationError) as caught:
        _run_one(model, point_release, HysplitConfig(n_hours=-24), {}, tmp_path, None)

    assert caught.value.log == "model log\n"


def test_run_trajectories_checks_the_models_parameters(tmp_path, point_release, echo):
    from runtraj import run_trajectories

    with pytest.raises(ValueError, match="nparticles"):
        run_trajectories(
            point_release, _met(tmp_path), model="echo", n_hours=-24, nparticles=5
        )
    with pytest.raises(ValueError, match="n_hours"):
        run_trajectories(point_release, _met(tmp_path), model="echo")


def test_run_trajectories_has_no_default_model(tmp_path, point_release):
    from runtraj import run_trajectories

    with pytest.raises(TypeError, match="model"):
        run_trajectories(point_release, _met(tmp_path), n_hours=-24)


def _release():
    from runtraj.releases import PointRelease

    return PointRelease(
        time="2023-01-01 12:00", longitude=-111.9, latitude=40.7, altitude=5.0
    )


# ---------------------------------------------------------------------------
# The particles a run returns: the columns the transport model wrote
# ---------------------------------------------------------------------------


def _positions_only() -> pd.DataFrame:
    """Particles of a transport model that writes only positions."""
    return pd.DataFrame(
        {
            "particle": [1, 1],
            "age": [-1.0, -2.0],
            "lon": [-111.9, -112.0],
            "lat": [40.7, 40.6],
            "zagl": [5.0, 900.0],
        }
    )


def test_a_run_keeps_each_column_the_model_wrote_unchanged():
    """A stage may read a column the model wrote, so a run passes each one through as it is."""
    from runtraj.models import TransportConfig
    from runtraj.models.run import _finish

    particles = _positions_only().assign(
        foot=[1e-5, 2e-5], dens=1.2, samt=1.0, sigw=0.1, tlgr=10.0, mlht=500.0
    )
    run = _finish(
        ModelRun(particles, met_files=[]),
        _release(),
        _Plain(),  # a model with every default: no release_rows, particles
        TransportConfig(n_hours=-24),
    )

    pd.testing.assert_frame_equal(run.result, particles)


def test_a_run_adds_no_column_the_model_did_not_write(tmp_path):
    from runtraj.models import TransportConfig
    from runtraj.models.run import _finish

    run = _finish(
        ModelRun(_positions_only(), log="model log\n", met_files=[tmp_path / "met"]),
        _release(),
        _Plain(),
        TransportConfig(n_hours=-24),
    )

    assert list(run.result.columns) == list(_positions_only().columns)
    assert run.log == "model log\n"

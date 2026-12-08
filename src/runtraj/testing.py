"""
Run a stage of your own end to end through runtraj, in your tests, with no transport model installed.

:func:`run_stage` makes a small project around your stage, whose transport
model (:class:`ReplayModel`) runs nothing and hands back particles you
give it, and runs the project as ``runtraj run`` would: the worker, the
settings folders, the temporary path your stage writes to, completion by
file, and skipping a stage whose file exists. A change in runtraj that
breaks your stage then fails your tests, not a user's run.

.. code-block:: python

   from runtraj import PointRelease
   from runtraj.testing import run_stage


   def test_my_stage_runs_in_a_project(tmp_path):
       release = PointRelease(
           time="2023-01-01 12:00", longitude=-111.85, latitude=40.77, altitude=5.0
       )
       sim = run_stage(
           "mypkg.stages.MyStage",
           my_particles(release),
           release,
           tmp_path,
           settings={"threshold": 3},
       )
       assert sim.path("my_stage").read_text() == "..."

:func:`runtraj.stages.check_stage` checks one config's settings record and
is quicker; :func:`run_stage` checks the stage in a project.

:func:`check_model` is for a transport model of your own: it checks the promises
runtraj relies on. :func:`check_end_of_met` is for its met: it checks which
files a run gets, whatever time the run ends at.
"""

from __future__ import annotations

import bisect
import datetime as dt
import json
import math
import tempfile
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pandas as pd
from pydantic import ConfigDict, Field, ValidationError

from runtraj._plugins import near_miss
from runtraj._time import naive_utc
from runtraj.exceptions import MeteorologyError, SimulationError
from runtraj.models import (
    RESERVED_SETTINGS,
    MetConfig,
    ModelInfo,
    ModelRun,
    TransportConfig,
    TransportModel,
    run_window,
)
from runtraj.models.base import CHECK_COLUMNS
from runtraj.models.run import _refused, _release_points, _run_one
from runtraj.particles import read_particles, write_particles
from runtraj.project import Project
from runtraj.results import model_result, result_type
from runtraj.stages import check_stage, get_stage

if TYPE_CHECKING:
    from runtraj.releases import Release
    from runtraj.simulation import Simulation

#: The import path of :class:`ReplayModel`, the ``class`` of its block under ``models:``.
REPLAY_MODEL = "runtraj.testing.ReplayModel"


class ReplayConfig(TransportConfig):
    """The replay model's config: only the settings every transport model has (``n_hours``, ``seed``)."""


class ReplayMet(MetConfig):
    """
    The replay model's met: a folder of particle tables, one ``<release id>.parquet`` per release.

    Its settings name no file, so the particles' settings folder does not
    depend on where the tables are.
    """

    model_config = ConfigDict(extra="forbid")

    directory: Path = Field(
        ...,
        description="Folder of the particle tables, one <release id>.parquet each.",
    )

    def settings(self) -> dict[str, Any]:
        """Return what a run records of the met: only that it is a replay."""
        return {"replay": True}


class ReplayModel(TransportModel[ReplayConfig]):
    """
    A transport model that runs nothing: each release's particles are the table saved for it.

    For each release it reads ``<release id>.parquet`` from its met's
    ``directory`` and returns it as the run's particles, as a model that
    writes rows at ``age = 0`` would. It needs no workdir, reads no met
    files, and has no executable, so a project of it runs anywhere.
    """

    name = "replay"
    config_class = ReplayConfig
    met_config_class = ReplayMet
    needs_workdir = False

    def run(
        self,
        release: Release,
        config: ReplayConfig,
        met: ReplayMet,
        window: tuple[dt.datetime, dt.datetime],
        workdir: Path | None = None,
        timeout: int | None = None,
    ) -> ModelRun:
        """
        Return the particles saved for *release*.

        Raises
        ------
        FileNotFoundError
            If no table was saved for the release.
        """
        path = Path(met.directory) / f"{release.id}.parquet"
        return ModelRun(result=pd.read_parquet(path))


def run_stage(
    stage: str,
    particles: pd.DataFrame,
    release: Release,
    directory: str | Path,
    settings: Mapping[str, Any] | None = None,
    others: Mapping[str, Mapping[str, Any]] | None = None,
) -> Simulation:
    """
    Run the stage at the import path *stage* in a project of one release, and check what a project relies on.

    The project, in *directory* (an empty folder, such as pytest's
    ``tmp_path``), has one release, one variant, and :class:`ReplayModel`
    as its transport model, which hands back *particles* as the release's
    run. It is run as ``runtraj run`` runs it, in this process. It is for a
    stage that reads particles (:attr:`runtraj.stages.Stage.result`). Then
    this checks that:

    - every simulation is complete: the particles, and the file of each stage;
    - the stage's file is at :meth:`runtraj.Simulation.path`, where
      completion looks for it;
    - a second run makes nothing again;
    - :func:`runtraj.stages.check_stage` holds for the stage's settings as the
      variant resolved them.

    Parameters
    ----------
    stage : str
        The import path of the stage's class, as ``config.yaml`` names it.
    particles : pandas.DataFrame
        The particle table of *release*, with the columns your stage reads
        (:doc:`/reference/particles`). Its most negative or positive
        ``age`` sets ``n_hours``.
    release : Release
        The release the particles started from.
    directory : str or Path
        An empty folder for the project, its output, and the particles.
    settings : mapping, optional
        The stage's block under ``stages:``, without ``class``.
    others : mapping, optional
        The blocks of the stages it reads, by name, each with its ``class``.

    Returns
    -------
    Simulation
        The release's simulation, to read the stage's file with your own
        reader (``sim.path(<stage name>)``).

    Raises
    ------
    AssertionError
        Saying what a project relies on that the stage broke, with the
        reason and message of a simulation that failed.
    """
    directory = Path(directory)
    tables = directory / "particles"
    tables.mkdir(parents=True, exist_ok=True)
    particles.to_parquet(tables / f"{release.id}.parquet")
    name = get_stage(stage).name
    ages = pd.to_numeric(particles["age"])
    longest = ages.loc[ages.abs().idxmax()] / 3600.0
    n_hours = int(math.copysign(max(1, math.ceil(abs(longest))), longest))
    project = Project.init(
        directory / "project",
        releases=[release],
        mets={"replay": {"directory": str(tables)}},
        models={"replay": {"class": REPLAY_MODEL, "n_hours": n_hours}},
        stages={**(others or {}), name: {"class": stage, **(settings or {})}},
        variants={"replay": {}},
    )
    compute = directory / "compute"
    project.run(compute_root=compute)
    status = project.status()
    unfinished = status[status["state"] != "complete"]
    if not unfinished.empty:
        row = unfinished.iloc[0]
        raise AssertionError(
            f"{stage} did not complete in a project: {row['state']}, "
            f"{row.get('reason')}: {row.get('message')}"
        )
    sim = project.simulation(str(release.id), "replay")
    path = sim.path(name)
    assert path is not None and sim.has(name), (
        f"{stage} wrote no file where completion looks for it ({path})"
    )
    stamp = path.stat().st_mtime_ns
    project.run(compute_root=compute)
    assert path.stat().st_mtime_ns == stamp, (
        f"{stage} ran again on a second run, though its file existed"
    )
    variant = project.variants["replay"]
    check_stage(variant.stage(name), variant.stages[name])
    return sim


def _model_hooks() -> set[str]:
    """Return the names of :class:`~runtraj.models.TransportModel`'s members: its hooks and attributes."""
    return {
        name
        for name in (*vars(TransportModel), *TransportModel.__annotations__)
        if not name.startswith("_")
    }


def check_model(
    model: TransportModel,
    config: TransportConfig,
    met: Any = None,
    release: Release | None = None,
) -> None:
    """
    Check that *model* keeps the promises runtraj relies on, for one *config*.

    Call it from the tests of a transport model of your own, as
    :func:`runtraj.stages.check_stage` is for a stage. It checks that:

    - *model* subclasses :class:`~runtraj.models.TransportModel` and sets ``name``, and no
      public name of its class is spelled almost like a member of the base
      class, as ``release_row`` is, which runtraj would never call;
    - ``config_class`` is a :class:`~runtraj.models.TransportConfig` whose fields use none
      of :data:`~runtraj.models.RESERVED_SETTINGS`, and ``met_config_class`` a :class:`~runtraj.models.MetConfig`;
    - the record ``config.settings()`` writes is plain data, and
      ``config_class`` reads it back to a config with the same record: a
      stored settings folder is found that way; and so for each config
      ``config.realizations(3)`` returns, unless it refuses with a
      ``ValueError``;
    - ``sha256``, ``version`` and ``data_files`` make a :class:`~runtraj.models.ModelInfo`
      (``sha256`` may raise ``FileNotFoundError`` when the build is not on
      this machine).

    With a *release* and its *met* (of ``met_config_class``), it also runs
    the model once, through the code a project's run uses (``run``), and checks the result. A result
    of a type other than particles (the model's ``result``) is checked by
    its type and stored and read back. Particles are checked further: the
    columns of the particle table and every column the model's ``columns``
    promises, ages that go the way ``n_hours`` does and
    stay within it, the release heights of a column or multipoint release
    (from a row at ``age = 0`` or the model's ``release_rows``), and a
    particle file that stores every column. A model's ``check_releases``
    must return its table's columns in order; when it refuses *release*, the
    run must fail as ``RELEASE_REFUSED``, and nothing is run. Run it with a
    point, a column and a multipoint release to cover each.

    Raises
    ------
    AssertionError
        Saying which promise is broken.
    SimulationError
        If the run fails, as it would in a project.

    Examples
    --------
    >>> from runtraj.testing import check_model
    >>> from runtraj.models.hysplit import HysplitConfig, HysplitModel
    >>> check_model(HysplitModel(), HysplitConfig(n_hours=-24))
    """
    name = type(model).__name__
    assert isinstance(model, TransportModel), (
        f"{name} must subclass runtraj.models.TransportModel"
    )
    assert isinstance(model.name, str) and model.name, f"{name}.name must be a string"
    miss = near_miss(type(model), _model_hooks())
    assert miss is None, miss
    assert isinstance(model.config_class, type) and issubclass(
        model.config_class, TransportConfig
    ), f"{name}.config_class must subclass runtraj.models.TransportConfig"
    reserved = sorted(RESERVED_SETTINGS & set(model.config_class.model_fields))
    assert not reserved, (
        f"{name}.config_class may not have a field named {reserved}: runtraj "
        "records or reads those keys beside the model's settings"
    )
    assert isinstance(model.met_config_class, type) and issubclass(
        model.met_config_class, MetConfig
    ), f"{name}.met_config_class must subclass runtraj.models.MetConfig"
    assert isinstance(config, model.config_class), (
        f"config must be a {model.config_class.__name__}"
    )
    _check_reads_back(model, config)
    try:
        realizations = config.realizations(3)
    except ValueError:
        realizations = []  # a config may refuse realizations, as without a seed
    else:
        assert len(realizations) == 3, f"{name}'s realizations(3) must return 3 configs"
    for each in realizations:
        assert isinstance(each, model.config_class), (
            f"{name}'s realizations() must return {model.config_class.__name__}s"
        )
        _check_reads_back(model, each)
    _check_build(model, config)
    if release is None:
        return
    assert isinstance(met, model.met_config_class), (
        f"met must be a {model.met_config_class.__name__} to run the model"
    )
    _plain(met.settings(), f"{name}'s met settings()")
    if not _check_refusal(model, config, met, release):
        _check_run(model, config, met, release)


def _plain(record: Any, what: str) -> dict[str, Any]:
    """Return *record* when it is a mapping of plain data, as a settings file stores it."""
    from runtraj.identity import canonical

    assert isinstance(record, Mapping), f"{what} must return a mapping"
    try:
        return json.loads(json.dumps(canonical(record)))
    except TypeError as error:
        raise AssertionError(
            f"{what} must return plain data (mappings, lists, strings, numbers): "
            f"{error}"
        ) from None


def _check_reads_back(model: TransportModel, config: TransportConfig) -> None:
    """Check *config*'s settings record is plain data its class reads back."""
    name = type(model).__name__
    record = _plain(config.settings(), f"{name}'s config settings()")
    fields = model.config_class.model_fields
    try:
        read_back = model.config_class.model_validate(
            {k: v for k, v in record.items() if k in fields}
        )
    except ValidationError as error:
        raise AssertionError(
            f"{name}.config_class cannot read back what settings() wrote: {error}"
        ) from None
    again = _plain(read_back.settings(), f"{name}'s config settings()")
    assert again == record, (
        f"{name}.config_class does not read back what settings() wrote: "
        f"{record} became {again}"
    )


def _check_build(model: TransportModel, config: TransportConfig) -> None:
    """Check the model's build makes a :class:`~runtraj.models.ModelInfo`, as a variant builds it."""
    name = type(model).__name__
    try:
        sha256 = model.sha256(config)
        data_files = model.data_files(config)
    except FileNotFoundError:
        return  # the build is not on this machine, which a project allows
    try:
        ModelInfo(
            name=model.name,
            sha256=sha256,
            data_files=data_files,
            version=model.version(config),
        )
    except ValidationError as error:
        raise AssertionError(
            f"{name}'s sha256, data_files and version must make a ModelInfo: {error}"
        ) from None


def _check_refusal(
    model: TransportModel, config: TransportConfig, met: Any, release: Release
) -> bool:
    """Check the model's ``check_releases`` table, and return whether it refuses *release*."""
    name = type(model).__name__
    table = model.check_releases(_release_points([release]), config)
    assert isinstance(table, pd.DataFrame) and tuple(table.columns) == CHECK_COLUMNS, (
        f"{name}.check_releases must return a table of check, release and message"
    )
    if str(release.id) not in _refused(model, [release], config):
        return False
    try:
        _run_one(model, release, config, met, None, None)
    except SimulationError as error:
        assert error.reason == "RELEASE_REFUSED", (
            f"a release {name}.check_releases lists must fail as RELEASE_REFUSED"
        )
        return True
    raise AssertionError(f"a release {name}.check_releases lists must not run")


def _check_run(
    model: TransportModel, config: TransportConfig, met: Any, release: Release
) -> None:
    """Run *model* once for *release* as a project's run does, and check its particles."""
    name = type(model).__name__
    with tempfile.TemporaryDirectory(prefix="runtraj-check-") as tmp:
        workdir = None
        if model.needs_workdir:
            workdir = Path(tmp) / "work"
            workdir.mkdir()
        run = _promised(name, _run_one, model, release, config, met, workdir)
        made = model_result(model, config)
        if made == "particles":
            unwritten = sorted(set(model.columns(config)) - set(run.result.columns))
            assert not unwritten, (
                f"{name}.columns promises {unwritten}, which its run did not write"
            )
            _check_particles(f"{name}.run", run, config, release, Path(tmp))
        else:
            _check_stored(f"{name}.run", run, made, config, release, Path(tmp))


def _promised(name: str, run: Callable[..., Any], *args: Any) -> Any:
    """Return ``run(*args, None)``, a run as the core makes it, with a broken promise as an :class:`AssertionError`."""
    try:
        return run(*args, None)
    except (TypeError, ValueError) as error:
        raise AssertionError(f"{name}: {error}") from error


def _check_particles(
    what: str, run: ModelRun, config: TransportConfig, release: Release, tmp: Path
) -> None:
    """Check the finished particles of one run, and that a particle file stores them."""
    assert isinstance(run.log, str), f"{what}'s ModelRun.log must be a string"
    finished = run.result
    age = finished["age"].to_numpy(dtype=float)
    backward = config.n_hours < 0
    assert ((age <= 0) if backward else (age >= 0)).all(), (
        f"{what}'s ages must be {'<=' if backward else '>='} 0 for "
        f"n_hours {config.n_hours}: seconds since release"
    )
    assert (abs(age) <= abs(config.n_hours) * 3600).all(), (
        f"{what}'s ages must stay within n_hours ({config.n_hours} h)"
    )
    if "release_height" in finished.columns:
        assert finished["release_height"].notna().all(), (
            f"every particle of {what} needs a release height"
        )
    path = tmp / "particles.parquet"
    try:
        write_particles(path, finished, release, config.settings(), run.met_files)
    except ValueError as error:
        raise AssertionError(f"{what}'s particles cannot be stored: {error}") from error
    missing = set(finished.columns) - set(read_particles(path).columns)
    assert not missing, f"a particle file does not store {what}'s {sorted(missing)}"
    path.unlink()


def _check_stored(
    what: str,
    run: ModelRun,
    made: str,
    config: TransportConfig,
    release: Release,
    tmp: Path,
) -> None:
    """Check that a result of the type *made*, not particles, is stored and read back by its type."""
    assert isinstance(run.log, str), f"{what}'s ModelRun.log must be a string"
    kind = result_type(made)
    path = tmp / f"result{kind.suffix}"
    try:
        kind.write(path, run.result, release, config.settings(), run.met_files)
    except ValueError as error:
        raise AssertionError(f"{what}'s {made} cannot be stored: {error}") from error
    kind.check(kind.read(path))
    path.unlink()


def check_end_of_met(
    met: MetConfig,
    steps: Mapping[Any, str | Path],
    files: Callable[[pd.Timestamp, int], Iterable[str | Path]],
    run: Callable[[pd.Timestamp, int], pd.DataFrame] | None = None,
) -> None:
    """
    Check that *met* gives a run the met steps around every time it computes at, whatever time the run ends at.

    A transport model interpolates its meteorology in time, so a run needs
    every met step from the one at or before its start to the one at or
    after its end, and the one after that when it ends exactly on a step
    and ``met.needs_next_step`` is set
    (:attr:`~runtraj.models.MetConfig.needs_next_step`). A file search that
    gets the end wrong fails a run that has its files, hands the model a
    file it does not need, or leaves the last output without met values.
    Call this from the tests of a met of your own, on files with steps an
    hour apart and on files with steps several hours apart.

    It asks for the files of backward and forward runs two met steps long
    that end between two steps of one file, between two files, on a step
    inside a file, on the last step of a file in the direction of the run,
    and on the last step the folder has in that direction. Each must get
    exactly the files that hold the steps it needs. A run that needs a step
    beyond the last one the folder has must be refused with a
    :class:`~runtraj.exceptions.MeteorologyError` that names the time the
    run ends at.

    Parameters
    ----------
    met : MetConfig
        The met config, read for its ``needs_next_step``.
    steps : mapping of datetime-like to path
        Every met step the folder holds and the file that holds it: one
        stretch of evenly spaced steps, six or more.
    files : callable
        ``files(release_time, n_hours)`` returns the files the transport
        model is given for that run, found as its ``run`` finds them.
    run : callable, optional
        ``run(release_time, n_hours)`` runs the transport model on *met* and
        returns its particles. Each run that gets files is then made, and
        must leave no particle short of the end and no NaN in the last
        output of a column that has values earlier. Release the particles
        where none leaves the met's domain within the run.

    Raises
    ------
    AssertionError
        Naming the run and what it got.
    """
    held = {naive_utc(pd.Timestamp(t)): Path(p) for t, p in steps.items()}
    times = sorted(held)
    step = times[1] - times[0] if len(times) > 1 else pd.Timedelta(0)
    assert len(times) >= 6 and all(
        b - a == step for a, b in zip(times, times[1:], strict=False)
    ), "steps must be one stretch of six or more evenly spaced met steps"
    hours = max(1, math.ceil(2 * step / pd.Timedelta(hours=1)))  # two met steps
    for sign in (-1, 1):
        way = times[::sign]  # the steps in the direction of the run
        pairs = list(zip(way, way[1:], strict=False))
        inside = [a for a, b in pairs if held[a] == held[b]]
        edges = [a for a, b in pairs if held[a] != held[b]]
        ends = {"on the last step the folder has": way[-1]}
        if inside:
            ends["on a step inside a file"] = inside[-1]
            ends["between two steps of a file"] = inside[-1] + sign * step / 2
        if edges:
            ends["on the last step of a file"] = edges[-1]
            ends["between two files"] = edges[-1] + sign * step / 2
        for where, end in ends.items():
            _check_end(met, held, files, run, sign * hours, end, where)


def _check_end(
    met: MetConfig,
    held: dict[pd.Timestamp, Path],
    files: Callable[[pd.Timestamp, int], Iterable[str | Path]],
    run: Callable[[pd.Timestamp, int], pd.DataFrame] | None,
    n_hours: int,
    end: pd.Timestamp,
    where: str,
) -> None:
    """Check the files, and the particles when *run* is given, of one run of *n_hours* that ends at *end*."""
    release = end - pd.Timedelta(hours=n_hours)
    what = (
        f"a {'backward' if n_hours < 0 else 'forward'} run from {release} "
        f"that ends {where}, at {end}"
    )
    times = sorted(held)
    assert times[0] <= release <= times[-1], f"steps do not hold the start of {what}"
    # The rule written out on the steps, apart from met_window, so each checks the other.
    start, stop = run_window(release, n_hours)
    first = bisect.bisect_right(times, start) - 1  # the step at or before the start
    last = bisect.bisect_left(times, stop)  # the step at or after the end
    if end in held and met.needs_next_step:
        first, last = (first - 1, last) if n_hours < 0 else (first, last + 1)
    if first < 0 or last == len(times):
        try:
            got = list(files(release, n_hours))
        except MeteorologyError as error:
            assert f"{end:%Y-%m-%d %H:%M}" in str(error), (
                f"the error for {what} must name that time: {error}"
            )
            return
        raise AssertionError(
            f"{what} needs the met step beyond it, which the folder does not "
            f"have, so it must fail with a MeteorologyError; it got {got}"
        )
    needed = {held[t] for t in times[first : last + 1]}
    got = {Path(p) for p in files(release, n_hours)}
    assert got == needed, (
        f"{what} needs {sorted(p.name for p in needed)} "
        f"and got {sorted(p.name for p in got)}"
    )
    if run is None:
        return
    particles = run(release, n_hours)
    at_end = particles[particles["age"] == n_hours * 3600]
    short = set(particles["particle"]) - set(at_end["particle"])
    assert not short, f"{len(short)} particles of {what} stop before its end"
    values = at_end.select_dtypes("number")
    nan = [c for c in values if values[c].isna().any() and particles[c].notna().any()]
    assert not nan, f"the last output of {what} has NaN in {nan}"


__all__ = ["ReplayModel", "check_end_of_met", "check_model", "run_stage"]

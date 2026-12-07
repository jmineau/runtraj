"""
Worker functions that run one release.

Workers are handed releases. :func:`run_release` runs every variant of
one release. Variants with the same transport settings share one set of
particles, so it groups them: the transport model runs once per group where the
particles are missing (:func:`run_result`), then each variant's stages
make their files from the particles in memory (:func:`run_stages`). A stage
is the class its ``stages`` block of ``config.yaml`` names
(:class:`runtraj.stages.Stage`), so this module imports none.
A failure is recorded with the simulation and the worker goes on, except
a connection or I/O error that a retry may get past, which is not recorded as a
failure: the simulation stays unfinished and the next run does it again.
:func:`runtraj.execution.pool.run_releases` runs a list of releases in this
process or a process pool. A :class:`~runtraj.Simulation` itself runs
nothing; these functions write through its output directory.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import logging
import os
import shutil
import signal
import socket
import threading
import traceback
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pandas as pd

from runtraj._transient import is_transient
from runtraj.exceptions import SimulationError
from runtraj.execution.config import ExecutionConfig
from runtraj.models import get_model, run_model
from runtraj.simulation import Simulation

if TYPE_CHECKING:
    from upath import UPath

    from runtraj.project import Project

logger = logging.getLogger(__name__)


@contextlib.contextmanager
def _stop_once(
    signals: tuple[int, ...] = (signal.SIGINT, signal.SIGTERM),
) -> Iterator[None]:
    """
    Turn the first of *signals* into ``KeyboardInterrupt`` inside the block, and ignore any after it.

    Slurm, PBS and Kubernetes stop a task with SIGTERM, which ends Python at
    once and skips the ``finally`` blocks that stop the transport model runs
    and remove a download's partial file; this makes it raise instead. A
    second signal while that cleanup runs would raise again and could skip
    it, so after the first the rest stay ignored, through the exit.

    A signal that already has a handler of the caller's (a Python function
    other than Python's own Ctrl-C one) keeps it: the outermost block is in
    charge. Handlers can be set only from the main thread; elsewhere this
    does nothing.
    """
    if threading.current_thread() is not threading.main_thread():
        yield
        return

    stopped = False
    previous: dict[int, Any] = {}

    def stop(signum: int, frame: object) -> None:
        nonlocal stopped
        stopped = True
        for sig in previous:
            signal.signal(sig, signal.SIG_IGN)
        raise KeyboardInterrupt

    for sig in signals:
        handler = signal.getsignal(sig)
        if not callable(handler) or handler is signal.default_int_handler:
            previous[sig] = signal.signal(sig, stop)
    try:
        yield
    finally:
        if not stopped:
            for sig, handler in previous.items():
                signal.signal(sig, handler)


# -- failure records ---------------------------------------------------------


def _failed(sim: Simulation, stage: str, error: Exception) -> str:
    """
    Record why *sim* failed at *stage*, and return one line saying so.

    *stage* is the variant's result type (``particles``, for most) for the
    transport model run, or the name of the stage that failed. The record goes in the logs of the folder whose
    result failed (:meth:`runtraj.output.Output.record_failure`): a particles
    failure covers every variant on those particles, a stage's failure
    every variant with that stage's settings on them. ``reason`` is the
    error's short cause, or its class
    for an error without one. An expected failure (a
    :class:`~runtraj.exceptions.SimulationError`) logs one line; any other
    error logs, and records, its traceback.

    A connection or I/O error that a retry may get past
    (:func:`runtraj._transient.is_transient` says so: a bucket that stopped answering
    while the result was written) is not a failure of the simulation, so
    nothing is recorded (:func:`_unfinished`). A ``SimulationError`` always is one.
    """
    if not isinstance(error, SimulationError) and is_transient(error):
        return _unfinished(sim, stage, error)
    expected = isinstance(error, SimulationError)
    reason = getattr(error, "reason", None) or type(error).__name__
    if expected:
        logger.warning(
            "simulation %s failed during %s (%s): %s", sim, stage, reason, error
        )
    else:
        logger.exception("simulation %s failed during %s: %s", sim, stage, error)
    record: dict[str, Any] = {
        "stage": stage,
        "reason": str(reason),
        "message": str(error),
        "time": dt.datetime.now(dt.UTC).replace(microsecond=0).isoformat(),
    }
    if not expected:
        record["traceback"] = traceback.format_exc()
    try:
        sim.output.record_failure(
            stage, sim.variant, sim.release.id, record, sim.realization
        )
    except Exception:
        logger.exception("simulation %s: could not record the failure", sim)
    return f"{sim.variant.name} failed during {stage} ({reason}): {error}"


def _unfinished(sim: Simulation, stage: str, error: Exception) -> str:
    """
    Leave *sim* unfinished after a connection or I/O error at *stage*, and return one line saying so.

    No failure record is written, so the simulation is ``pending``, or
    ``interrupted`` once its particles run started, and ``runtraj run`` exits
    with 3. A failure record from an earlier attempt is removed, so it does
    not stand for this one; when the output cannot be reached to do that,
    the old record stays until a run writes the result.
    """
    name = type(error).__name__
    logger.warning(
        "simulation %s did not finish during %s, a retry may finish it: %s: %s",
        sim,
        stage,
        name,
        error,
    )
    logger.debug("simulation %s: the error", sim, exc_info=error)
    try:
        _succeeded(sim, stage)
    except Exception as cleanup:
        logger.warning(
            "simulation %s: could not remove its earlier failure record: %s: %s",
            sim,
            type(cleanup).__name__,
            cleanup,
        )
    return f"{sim.variant.name} did not finish during {stage} ({name}), a retry may finish it: {error}"


def _succeeded(sim: Simulation, stage: str) -> None:
    """Remove *sim*'s failure record for *stage*, whose run is starting or whose result is now written."""
    sim.output.clear_failure(stage, sim.variant, sim.release.id, sim.realization)


def run_result(
    sim: Simulation,
    *,
    workdir: Path,
    keep_workdir: bool = False,
    timeout: int | None = None,
) -> Any:
    """
    Run the transport model for a simulation and write its result to the output directory.

    The transport model the variant names runs in *workdir*
    (:func:`runtraj.models.run_model`), with the variant's met. Its log is written to the output
    directory whether the run succeeds or fails. The working directory is
    then removed, unless the run failed or *keep_workdir* is set, in which
    case it is copied under the output directory's ``scratch/`` first. A
    failed run's copy leaves out the model's ``result_files``.

    Parameters
    ----------
    sim : Simulation
        What to run.
    workdir : Path
        Directory to run in, made here. Anything in it is removed first,
        so each run needs its own.
    keep_workdir : bool, default False
        Keep the working directory of a successful run too.
    timeout : int, optional
        Time limit for the transport model run, in seconds.

    Returns
    -------
    pandas.DataFrame or xarray.DataTree
        The result, of the variant's type (the particles, for most), also
        written to the output directory.

    Raises
    ------
    SimulationError
        As the transport model raises it (with a ``reason``), or with
        ``reason`` ``NO_PARTICLE_DATA`` when the model wrote no particles
        (``NO_CONCENTRATION_DATA`` for a concentration result).
        :class:`~runtraj.exceptions.MeteorologyError` when the met files are
        missing.
    """
    output, rid = sim.output, sim.release.id
    model = get_model(sim.variant.model)
    needs_workdir = model.needs_workdir
    if needs_workdir:
        # The model runs in an empty directory. The runner gives each run a
        # new one, but a caller can hand over a directory that a stopped run
        # left behind, so clear it.
        shutil.rmtree(workdir, ignore_errors=True)
        workdir.mkdir(parents=True)
    _log_start(sim)
    log = ""
    succeeded = False
    ended = False  # the run finished or failed with a record, not cut off
    try:
        result = run_model(
            sim.variant.model,
            sim.release,
            sim.transport,
            sim.variant.met_config,
            workdir if needs_workdir else None,
            timeout=timeout,
        )
        log = result.log
        output.write_result(
            sim.variant,
            sim.release,
            result.result,
            result.met_files,
            sim.realization,
        )
        succeeded = True
        ended = True
        return result.result
    except SimulationError as error:
        log = error.log
        ended = True
        raise
    finally:
        if ended:
            _log_end(sim, log)
        elif log:
            output.write_log(sim.variant, rid, log, sim.realization)
        if needs_workdir:
            # An empty directory is not kept: a run that failed before
            # writing anything, such as on missing meteorology, has nothing
            # to look at.
            if (keep_workdir or not succeeded) and any(workdir.iterdir()):
                # A failed run's particle files can be large, and the
                # model's inputs and logs say why it failed.
                leave_out = () if keep_workdir else model.result_files(sim.transport)
                output.keep_workdir(
                    sim.variant, rid, workdir, sim.realization, leave_out=leave_out
                )
            shutil.rmtree(workdir, ignore_errors=True)


def _log_start(sim: Simulation) -> None:
    """
    Write a log line saying the run of *sim*'s particles started, which the model's log replaces.

    A run cut off before it ends keeps only this line, so it reads as
    interrupted rather than as never run. The failure record of the run before
    is removed, so it does not stand for this one.
    """
    _succeeded(sim, sim.variant.result)
    started = dt.datetime.now(dt.UTC).isoformat(timespec="seconds")
    sim.output.write_log(
        sim.variant,
        sim.release.id,
        f"runtraj started this run at {started} on {socket.gethostname()}; "
        "the transport model's log replaces this line when the run ends.\n",
        sim.realization,
    )


def _log_end(sim: Simulation, log: str) -> None:
    """
    Write the transport model's *log* over the line :func:`_log_start` wrote.

    A model that wrote no log leaves *sim* with none, rather than with the
    line that promises one.
    """
    if log:
        sim.output.write_log(sim.variant, sim.release.id, log, sim.realization)
    else:
        path = sim.log_path
        if path is not None:
            path.unlink(missing_ok=True)


@contextlib.contextmanager
def _stage_file(path: Path | UPath, suffix: str) -> Iterator[Path | UPath]:
    """
    Yield where a stage writes *path*, and leave a whole file there or none.

    A file already at *path* is removed first: it was made from what has
    since been made again, so it must not outlive a stage that fails. On a
    filesystem the stage writes under a temporary name beside *path*,
    hidden by a leading dot and ending in *suffix* (a writer may choose its
    format by the extension, or append one), which is moved into place when
    the block ends. An object store has no rename, so the stage writes
    *path* itself. Either way, what a block that raises has written is
    removed.
    """
    path.unlink(missing_ok=True)
    if not isinstance(path, Path):
        try:
            yield path
        except BaseException:
            path.unlink(missing_ok=True)
            raise
        return
    stem = path.name[: -len(suffix)]
    tmp = path.with_name(f".{stem}.{uuid.uuid4().hex}{suffix}")
    try:
        yield tmp
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def run_stage(sim: Simulation, name: str) -> None:
    """
    Run one stage of a simulation, which writes its file to the output directory.

    The stage is the one the variant's ``stages`` block names
    (:meth:`runtraj.stages.Stage.run`), run with the variant's settings of
    it. A file the stage made before is removed first, and the stage writes
    under a temporary name beside the file's own, which is moved into place
    when the stage returns. So a stage that fails, or is cut off part-way,
    leaves no file that would count as complete: neither a half-written
    one, nor an old one made from what has since been made again.

    Raises
    ------
    ValueError
        If the variant does not use a stage of that name.
    RuntimeError
        If the stage returned without writing its file.
    """
    variant = sim.variant
    path = sim.output.make_path(name, variant, sim.release.id, sim.realization)
    stage = variant.stage(name)
    path.parent.mkdir(parents=True, exist_ok=True)
    with _stage_file(path, stage.suffix) as target:
        stage.run(variant.stages[name], sim, target)
        if not target.exists():
            raise RuntimeError(
                f"The {name} stage returned without writing its file for {sim}. "
                "A stage writes one file at the path it is given, whatever it "
                "has to say."
            )


def run_stages(
    sims: list[Simulation],
    particles: pd.DataFrame | None = None,
    *,
    remade: bool = False,
    skip_existing: bool = True,
) -> list[str]:
    """
    Run the stages of the simulations of one release that share particles, and return what failed.

    Each variant's stages run in the order :attr:`runtraj.variant.Variant.stage_order`
    gives, a stage after the ones it reads. A stage file that exists is
    kept, unless something it is made from was made again in this call:
    the particles (*remade*), or the file of a stage it reads. Then the old
    file is removed before the stage runs, so one that fails leaves none. Variants
    with equal settings of a stage, and of what it reads, share its file,
    so it is made once. A failure is recorded with the simulation, and the
    stages that read the failed one are left for the next run.

    Parameters
    ----------
    sims : list of Simulation
        One release under each variant that shares its particles, as one
        realization.
    particles : pandas.DataFrame, optional
        The particles, when they are in memory. Without them a stage reads
        the stored ones, once for all the simulations.
    remade : bool, default False
        Whether the particles were just made, so every stage file is made
        again.
    skip_existing : bool, default True
        Keep the stage files that already exist.

    Returns
    -------
    list of str
        One line per failure.
    """
    problems: list[str] = []
    seen: set[tuple[str, str]] = set()  # each (stage, hash) is looked at once
    made: set[tuple[str, str]] = set()  # the files written in this call
    failed: set[tuple[str, str]] = set()  # and those that could not be
    for sim in sims:
        variant = sim.variant
        for name in variant.stage_order:
            key = (name, variant.stage_hashes[name])
            if key in seen:
                continue
            seen.add(key)
            read = [(r, variant.stage_hashes[r]) for r in variant.stage(name).reads]
            if any(r in failed for r in read):
                failed.add(key)  # nothing to read; the failure above is recorded
                continue
            again = remade or any(r in made for r in read)
            if not again and skip_existing and sim.has(name):
                continue
            if particles is not None:
                # Give the simulation the particles in memory, so that the
                # stage's sim.particles reads no file (a cached property).
                sim.__dict__.setdefault("particles", particles)
            try:
                _succeeded(sim, name)  # the record of the run before is not this run's
                run_stage(sim, name)
            except Exception as error:
                problems.append(_failed(sim, name, error))
                failed.add(key)
                continue
            finally:
                # What this stage read from the file serves the next one.
                particles = sim.__dict__.get("particles", particles)
            made.add(key)
    return problems


def run_release(
    project: Project,
    release_id: str,
    *,
    compute_root: Path,
    execution: ExecutionConfig | None = None,
    skip_existing: bool = True,
) -> list[str]:
    """
    Run every simulation of one release, and return what did not complete.

    Each realization of an ensemble variant is a simulation of its own.
    Variants with the same transport settings share one set of particles
    (per realization), so they run as a group: the transport model runs
    once for the group when the
    particles are missing (or always, without ``skip_existing``), and each
    variant's stages make their files from those particles in memory
    (:func:`run_stages`). A stage's file is made
    again whenever what it is made from was, so it always matches it.
    A failure is recorded with the simulation (:attr:`runtraj.Simulation.failure`)
    and does not stop the others; a failed transport model run fails every variant
    of its group. A ``KeyboardInterrupt``, such as a preempted job, stops
    the release and is raised again.

    Parameters
    ----------
    project : Project
        Project the release belongs to.
    release_id : str
        Release to run.
    compute_root : Path
        Directory the workdirs are made in, a new one for each run, as
        :func:`~runtraj.execution.runner.resolve_compute_root` returns it.
    execution : ExecutionConfig, optional
        Execution settings, for ``timeout`` and ``keep_workdir``. Defaults
        to the project's.
    skip_existing : bool, default True
        Keep particles and stage files that already exist.

    Returns
    -------
    list of str
        One line per failure, empty when every simulation is complete. The
        failures are also recorded in the output directory, which is where
        :meth:`runtraj.Project.status` reads them.
    """
    execution = execution if execution is not None else project.config.execution
    problems: list[str] = []
    for (_, k), names in _groups(project).items():
        group = [project.simulation(release_id, n, k) for n in names]
        problems += _run_group(
            project,
            group,
            compute_root=compute_root,
            execution=execution,
            skip_existing=skip_existing,
        )
    return problems


def _groups(project: Project) -> dict[tuple[str, int | None], list[str]]:
    """
    Return the variants that share particles, by particles hash and realization.

    Each group's transport model runs once per release, and each variant in
    it runs its stages on those particles.
    """
    groups: dict[tuple[str, int | None], list[str]] = {}
    for name, variant in project.variants.items():
        for k in variant.realization_numbers:
            groups.setdefault((variant.result_hash, k), []).append(name)
    return groups


def _new_workdir(compute_root: Path, sim: Simulation) -> Path:
    """
    Return a workdir for one run of *sim*'s transport model: a new path in *compute_root*.

    The name is the release id, the variant, and the realization (in an
    ensemble), then a random part, so two runs never share a workdir. Another project can use
    the same compute root with the same release and variant names, and the
    same simulation can run twice at once.
    """
    return compute_root / f"{str(sim).replace('/', '_')}_{uuid.uuid4().hex[:8]}"


def _run_group(
    project: Project,
    sims: list[Simulation],
    *,
    compute_root: Path,
    execution: ExecutionConfig,
    skip_existing: bool,
) -> list[str]:
    """Run the simulations of one release that share particles: the transport model at most once, then each variant's stages."""
    first = sims[0]
    made = first.variant.result
    particles: pd.DataFrame | None = None
    rerun = not (skip_existing and first.has_result)
    if rerun:
        try:
            result = run_result(
                first,
                workdir=_new_workdir(compute_root, first),
                keep_workdir=execution.keep_workdir,
                timeout=execution.timeout,
            )
        except Exception as error:
            return [_failed(first, made, error)]
        if made == "particles":
            particles = result  # the stages read them in memory
    return run_stages(sims, particles, remade=rerun, skip_existing=skip_existing)


__all__ = [
    "run_result",
    "run_release",
    "run_stage",
    "run_stages",
]

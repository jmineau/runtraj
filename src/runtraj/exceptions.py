"""
Exceptions runtraj raises.

Every one is a :class:`RuntrajError`, so ``except runtraj.RuntrajError`` catches
anything runtraj raised on purpose. Each also subclasses the builtin that
describes it, so ``except RuntimeError`` or ``except FileNotFoundError``
keeps working. Plain input checks raise builtins such as ``ValueError``.
"""

from __future__ import annotations

from enum import StrEnum


class RuntrajError(Exception):
    """Base class for every exception runtraj raises."""


class FailureReason(StrEnum):
    """
    Why a simulation failed, for every transport model.

    A transport model or runtraj raises a :class:`SimulationError` with one
    as its ``reason``, and the worker records it, by its string value, with
    the simulation. HYSPLIT's driver reads most from its log and ``WARNING``
    file, or knows them (a timeout, no output, its exit status). What each
    reason means for each model is in the failure reasons table of the
    exceptions reference.
    """

    MET_COVERAGE = "MET_COVERAGE"
    VARYING_MET_INTERVAL = "VARYING_MET_INTERVAL"
    NO_PARTICLE_DATA = "NO_PARTICLE_DATA"
    NO_CONCENTRATION_DATA = "NO_CONCENTRATION_DATA"
    NO_TRAJECTORIES_DATA = "NO_TRAJECTORIES_DATA"
    NO_RELEASE_ROWS = "NO_RELEASE_ROWS"
    FORTRAN_RUNTIME_ERROR = "FORTRAN_RUNTIME_ERROR"
    TIMEOUT = "TIMEOUT"
    PARTICLE_LIMIT = "PARTICLE_LIMIT"
    EXIT_STATUS = "EXIT_STATUS"
    RELEASE_REFUSED = "RELEASE_REFUSED"


class SimulationError(RuntrajError, RuntimeError):
    """
    A simulation failed while it ran.

    The worker catches it, records it with the simulation
    (:attr:`runtraj.Simulation.failure`), and goes on to the next one.

    Parameters
    ----------
    message : str
        What went wrong.
    reason : str, optional
        A short name for the cause, such as ``"MET_COVERAGE"`` or
        ``"TIMEOUT"`` (:class:`FailureReason` lists them).
        ``runtraj status`` counts failures by it.
    log : str, optional
        The transport model's log of the failed run, kept with the
        simulation (:attr:`runtraj.Simulation.log`).

    Attributes
    ----------
    reason : str or None
        The cause as a plain string (an enum member such as a
        ``FailureReason`` is stored by its value), or ``None`` when it has no
        short name.
    log : str
        The model's log, empty when it wrote none.
    """

    reason: str | None = None
    log: str = ""

    def __init__(self, message: str, reason: str | None = None, log: str = ""):
        super().__init__(message)
        if reason is not None:
            self.reason = str(reason)  # a plain string, as the failure record stores it
        self.log = log


class MeteorologyError(SimulationError, FileNotFoundError):
    """
    The meteorology files a simulation needs could not be found or staged.

    Raised when a met's directory does not exist or holds no met file, and
    when the files do not cover a run. It is also a ``FileNotFoundError``,
    so either name catches it.
    """

    reason = "MET_COVERAGE"


class ProgramNotFoundError(RuntrajError, FileNotFoundError):
    """
    A transport model's program is missing, or cannot run.

    HYSPLIT: raised when ``directory`` has no ``exec/hycs_std`` (or
    ``hyts_std``) or it is not executable, and, without ``directory``, when
    the program is not on ``PATH``. runtraj does not include HYSPLIT: get it
    and set ``directory`` (under ``models: hysplit:`` in ``config.yaml``, or
    the ``directory=`` keyword of :func:`runtraj.run_trajectories`) to
    the HYSPLIT folder, or put the folder that holds ``hycs_std`` on ``PATH``.

    FLEXPART: raised when ``directory`` (under ``models: flexpart:`` in
    ``config.yaml``, or ``directory=`` in Python) is not set, and when the
    checkout has not been built, so ``src/FLEXPART`` (``src/FLEXPART_ETA``
    with ``eta``) is not there.
    """


class MissingClassError(RuntrajError, ImportError):
    """
    A class that ``config.yaml`` names cannot be imported here.

    A transport model or a stage in another package is named by its import
    path (``class: mypkg.models.MyModel``), and every machine that opens the
    project needs that package: a settings folder is named from the class's
    own settings, defaults included. The message names the package to
    install. The ``runtraj`` commands end with exit code 2.
    """


class WorkerDiedError(RuntrajError, RuntimeError):
    """
    A worker process died without Python's say, and the run stopped.

    A run on ``cpus`` above 1 raises it when a worker is killed outright
    (``SIGKILL``, as the kernel's out-of-memory killer sends). The pool
    cannot say which release the worker held, so the message names every
    release that was in progress. What finished is kept and nothing is marked
    failed: run again, and only what is missing runs. ``runtraj run`` ends
    with exit code 3.
    """


class SchedulerError(RuntrajError, RuntimeError):
    """
    A scheduler refused a job, could not be reached, or stopped answering.

    Raised when ``sbatch``, ``qsub`` or ``kubectl`` is missing or refuses the
    job (an invalid account, a limit, a quota), when ``sacct`` or
    ``qstat`` stops answering while a run waits, and on Ctrl-C while a run
    waits, since the job runs on. The message is the scheduler's own where
    it gave one. ``runtraj submit`` and ``runtraj run`` end with exit
    code 2 and that message alone, as they do for a setting they refuse.
    """


__all__ = [
    "FailureReason",
    "MeteorologyError",
    "MissingClassError",
    "ProgramNotFoundError",
    "SimulationError",
    "RuntrajError",
    "SchedulerError",
    "WorkerDiedError",
]

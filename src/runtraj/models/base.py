"""
The transport model contract: what a model in another package subclasses.

:class:`TransportModel` is the model, typed by its :class:`TransportConfig`;
:class:`MetConfig` checks one entry under ``mets:`` and owns what is done with
its files; :class:`ModelRun` is what a run returns. Running a model and
finding it by name are in :mod:`runtraj.models.run` and
:mod:`runtraj.models.registry`; :func:`runtraj.testing.check_model` checks a
model against this contract.
"""

from __future__ import annotations

import datetime as dt
import os
from abc import ABC, abstractmethod
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar, Generic, Self, TypeVar

import pandas as pd
import xarray as xr
from pydantic import BaseModel, ConfigDict, Field, field_validator

from runtraj._time import naive_utc
from runtraj.particles import PARTICLE_SCHEMA

if TYPE_CHECKING:
    from runtraj.releases import Release
    from runtraj.spatial import Bounds


def _time(value: Any) -> pd.Timestamp:
    """Return *value* as a naive UTC Timestamp, raising for a missing time."""
    time = pd.Timestamp(value)
    if not isinstance(time, pd.Timestamp):  # NaT
        raise ValueError(f"Not a time: {value!r}")
    return naive_utc(time)


def run_window(r_time: Any, n_hours: int) -> tuple[pd.Timestamp, pd.Timestamp]:
    """
    Return the time a run covers, ``(start, end)`` in time order.

    From the release time *r_time* to *n_hours* later, or earlier for a
    backward run. This is what a transport model's meteorology must cover.
    """
    start = _time(r_time)
    other = _time(start + pd.Timedelta(hours=n_hours))
    return min(start, other), max(start, other)


def met_window(
    r_time: Any, n_hours: int, next_step: bool = False
) -> tuple[pd.Timestamp, pd.Timestamp]:
    """
    Return the time a run's meteorology must cover, ``(start, end)`` in time order.

    A transport model interpolates its meteorology in time, so a run needs
    the met steps around every time it computes at: every step from the one
    at or before the start of this window to the one at or after its end. A
    met finds its files, checks them and downloads them for this window,
    whatever the length of its steps or of its files.

    The window is the time the run covers (:func:`run_window`), with one
    difference between transport models, which each met states as
    :attr:`MetConfig.needs_next_step`: whether a run that ends exactly on a
    met step also needs the next one. For a met that does (*next_step*), the
    window reaches a microsecond past the time the run ends at, which is its
    start for a backward run, so the step at or beyond it is the next one.
    A run that ends between two steps needs the same steps either way.

    Parameters
    ----------
    r_time : datetime-like
        The release time.
    n_hours : int
        The length of the run in hours, negative for a backward run.
    next_step : bool, default False
        The met's :attr:`MetConfig.needs_next_step`.

    Examples
    --------
    A backward run that ends at 12:00, on a met that needs the next step:

    >>> met_window("2023-06-01 18:00", -6, next_step=True)
    (Timestamp('2023-06-01 11:59:59.999999'), Timestamp('2023-06-01 18:00:00'))
    """
    start, end = run_window(r_time, n_hours)
    if not next_step:
        return start, end
    past = pd.Timedelta(microseconds=1)
    return (start - past, end) if n_hours < 0 else (start, end + past)


@dataclass(frozen=True)
class ModelRun:
    """
    What one model run produced.

    Attributes
    ----------
    result : pandas.DataFrame or xarray.DataTree
        What the run made, of the type the model makes with the run's
        config (:mod:`runtraj.results`): the particle table, one row per
        particle per time step (:data:`runtraj.particles.PARTICLE_SCHEMA`),
        or a concentration result (:mod:`runtraj.concentration`).
    log : str
        The model's log of the run, kept with the result
        (:attr:`runtraj.Simulation.log`). Empty for a model that writes none.
    met_files : list of Path
        The meteorology files the run read, recorded in the result's file
        (:func:`runtraj.particles.particles_metadata`). Empty for a model that reads
        no files.
    """

    result: Any
    log: str = ""
    met_files: list[Path] = field(default_factory=list)


class ModelInfo(BaseModel):
    """
    The transport model build a run was made with.

    Its name, the SHA-256 of its executable, and the SHA-256 of each data
    file it reads are part of the run's settings, so two builds
    never share a settings folder. The version the build reports is
    recorded beside the settings (``model_version`` in ``_settings.yaml``),
    not in them: two builds of one release report the same version.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str = Field(
        ...,
        description=(
            "The model as its ``models`` block in ``config.yaml`` names it: "
            "a supported model's name such as ``hysplit``, or the import path of a "
            "model class (the block's ``class``)."
        ),
    )
    sha256: str | None = Field(
        None,
        description=(
            "SHA-256 of the executable the model runs, such as HYSPLIT's "
            "``hycs_std``. ``None`` for a model that runs none."
        ),
    )
    data_files: dict[str, str] | None = Field(
        None,
        description=(
            "SHA-256 of each data file the run read, by file name, such as "
            "HYSPLIT's tables. ``None`` for a model whose build fixes them."
        ),
    )
    version: str | None = Field(
        None,
        exclude=True,
        description=(
            "The version the build reports, such as ``hysplit.v5.1.0``. "
            "Recorded beside the run's settings and left out of them."
        ),
    )


class TransportConfig(BaseModel):
    """
    The base of every transport model's config.

    It holds the parameters runtraj's own code reads, whatever the model:
    the run length and the seed, which set the run window and the
    realizations. Everything else, the particle count included, is the
    model's own. A model's config subclasses it with its own
    parameters and is the model's ``config_class``. In ``config.yaml`` the
    parameters are the keys of the model's block under ``models:``, and a
    variant that runs the model may override any of them. A subclass overrides :meth:`settings` or
    :meth:`realizations` only where its model differs.
    """

    model_config = ConfigDict(extra="forbid")

    #: Fields that change no particle, such as where the build is, left out
    #: of a run's recorded settings.
    UNRECORDED: ClassVar[frozenset[str]] = frozenset()

    n_hours: int = Field(
        description=(
            "Length of each simulation, in hours. Negative runs backward in "
            "time. It has no default: a config must say it."
        ),
    )

    @field_validator("n_hours")
    @classmethod
    def _n_hours_is_not_zero(cls, n_hours: int) -> int:
        """Refuse a run of no hours, which releases particles and follows none."""
        if n_hours == 0:
            raise ValueError(
                "n_hours must not be 0: use a negative number of hours for a "
                "backward run and a positive one for a forward run."
            )
        return n_hours

    seed: int | None = Field(
        None,
        description=(
            "Seed of the model's random numbers, for a reproducible run. "
            "Realization ``k`` of a variant runs with ``seed + k``."
        ),
    )

    def settings(self) -> dict[str, Any]:
        """Return what a run records of this config: every field but the :attr:`~runtraj.models.TransportConfig.UNRECORDED` ones."""
        return self.model_dump(mode="json", exclude=set(self.UNRECORDED))

    def realizations(self, n: int) -> list[Self]:
        """
        Return *n* realizations of this config, realization ``k`` with ``seed + k``.

        Realization 0 uses the configured seed. Without a seed every
        realization is the same config, and the model must draw its own
        random numbers for them to differ.
        """
        seed = self.seed
        return [
            self.model_copy(update={"seed": None if seed is None else seed + k})
            for k in range(n)
        ]


#: The config class a transport model takes, a subclass of :class:`TransportConfig`.
C = TypeVar("C", bound=TransportConfig)

#: The columns of the table ``check_releases`` and :meth:`MetConfig.check` return.
CHECK_COLUMNS = ("check", "release", "message")


class MetConfig(BaseModel):
    """
    The base of every transport model's met config: one entry under ``mets:`` and what is done with its files.

    A model names its subclass as ``met_config_class``; HYSPLIT's is
    :class:`runtraj.models.hysplit.HysplitMetConfig`. The subclass's fields
    are the keys of the entry, and it implements :meth:`settings`. The
    other methods have defaults for a met that names no files, such as a
    model's built-in weather: nothing to check or fetch, nothing
    downloaded. A met of files overrides the ones its files need, and
    :meth:`open` when its files are read at the particles.

    A met of files gives each run the met steps around every time the run
    computes at, found for the window :func:`runtraj.models.met_window`
    returns, and sets :attr:`needs_next_step` when its transport model needs
    the step after one a run ends on. :func:`runtraj.testing.check_end_of_met`
    holds a met's file search to that.

    Every met has ``label``, which a run records beside :meth:`settings`
    when it is set (:attr:`runtraj.variant.Variant.met_settings`).
    """

    #: Whether a run that ends exactly on a met step also needs the next one.
    #:
    #: Every transport model needs the met steps around each time it computes
    #: at. A model that needs nothing past a step the run ends on, as HYSPLIT
    #: does, leaves this False. A model that interpolates to its last time
    #: between that step and the one after it, as FLEXPART does, sets it, and
    #: its runs get that step too (:func:`runtraj.models.met_window`).
    needs_next_step: ClassVar[bool] = False

    label: str | None = Field(
        None,
        description=(
            "A name that tells this met's runs apart from those of another met "
            "of the same weather product, such as ``mynn`` and ``ysu`` for two "
            "WRF runs with different boundary-layer schemes, whose ARL files "
            "carry the same source id. A run records it only when it is set, so "
            "a met without one keeps its settings folders, and setting one "
            "moves its runs to a new folder. ``runtraj check`` and a run refuse "
            "two mets of one transport model that record the same settings and "
            "no label to tell them apart, since their variants would share one "
            "run."
        ),
    )

    @abstractmethod
    def settings(self) -> dict[str, Any]:
        """
        Return what a run records of this met: which weather it is, and anything else that changes the result.

        Never where its files are kept or how they are named, so that moving
        them changes no settings folder. Plain values (mappings, lists,
        strings, numbers). HYSPLIT's are the source id in the ARL headers,
        the grid and time step of its files, and the crop. The run adds ``label`` when it is set, so a
        subclass leaves it out.
        """

    def check(self, releases: pd.DataFrame, n_hours: int) -> pd.DataFrame:
        """
        Return what would stop the runs of *releases* on this met, found before any starts; nothing here.

        ``runtraj check`` calls it. It runs and downloads nothing.

        Parameters
        ----------
        releases : pandas.DataFrame
            One row per release point: ``release``, ``time``, ``longitude``,
            ``latitude``.
        n_hours : int
            The length of the runs, in hours.

        Returns
        -------
        pandas.DataFrame
            ``check`` (a short name, such as ``met_files``), ``release`` (the
            id, or ``NA`` for a problem of the met itself), and ``message``
            columns, one row for each problem.
        """
        return pd.DataFrame(columns=list(CHECK_COLUMNS))

    def fetch(self, windows: Iterable[tuple[dt.datetime, dt.datetime]]) -> pd.DataFrame:
        """
        Get the files runs of *windows* need before any starts, and return what was got; nothing here.

        ``runtraj fetch`` calls it, with the time each run's met must cover
        (:func:`runtraj.models.met_window`). It gets the files a run of
        those windows would ask for, downloading what the met downloads, and
        returns a DataFrame with ``file`` and ``message`` columns: a row for
        each file, then a row for each window whose files could not be had.
        """
        return pd.DataFrame(columns=["file", "message"])

    def downloads(self) -> bool:
        """
        Return whether this met downloads its files, False here.

        Getting the files once before the runs then saves each run from
        downloading its own, so ``runtraj submit`` submits a fetch job before
        the job array when it is true for a met the unfinished simulations
        use. Reads no file.
        """
        return False

    def open(
        self,
        files: Iterable[str | os.PathLike[str]],
        bounds: Bounds | None = None,
    ) -> list[Path] | xr.Dataset:
        """
        Return *files*, the met files a run read, as :mod:`runtraj.sampling` reads them; not implemented here.

        A met whose files are read at the particles overrides it. It returns
        ARL file paths (HYSPLIT's met does), or one
        :class:`xarray.Dataset` in :func:`arlmet.open_dataset`'s layout,
        such as an arlmet converter's output, cropped to *bounds* (a
        :class:`runtraj.Bounds`, or ``None`` for the whole grid). Either can
        be passed to :func:`runtraj.sampling.sample_met` and
        :func:`runtraj.sampling.calc_pbl_height`.

        Parameters
        ----------
        files : iterable of str or path-like
            A run's ``met_files`` (:class:`ModelRun`, or
            :func:`runtraj.particles.particles_metadata`).
        bounds : Bounds, optional
            The area to crop to, for a met that returns a dataset; ``None``
            for the whole grid.

        Returns
        -------
        list of Path or xarray.Dataset

        Raises
        ------
        NotImplementedError
            If the met does not override it.

        Examples
        --------
        >>> meta = runtraj.particles.particles_metadata(
        ...     sim.particles_path
        ... )  # doctest: +SKIP
        >>> met = variant.met_config.open(meta.met_files)  # doctest: +SKIP
        >>> runtraj.sampling.sample_met(sim.particles, met)  # doctest: +SKIP
        """
        raise NotImplementedError(
            f"{type(self).__name__} does not say how to open its met files: "
            "override MetConfig.open."
        )


class TransportModel(ABC, Generic[C]):
    """
    A transport model that follows particles from a release: the class a model subclasses.

    A model sets :attr:`name`, :attr:`config_class` and
    :attr:`met_config_class`, and implements :meth:`run`. Every other
    member has a default here that suits a model which runs one release at
    a time and makes particles, so a model overrides only what it does
    differently: HYSPLIT (:class:`runtraj.models.hysplit.HysplitModel`)
    overrides most, a model in Python that reads no files few. runtraj calls
    each member directly, so a misspelled one (``release_row``) is never
    called; :func:`~runtraj.testing.check_model` reports it.

    It is generic in its config: ``class MyModel(TransportModel[MyConfig])``
    gives :meth:`run` and the other members a ``MyConfig``. It is made with
    no arguments and holds no state.

    Examples
    --------
    >>> from runtraj.models import MetConfig, ModelRun, TransportConfig, TransportModel
    >>> class StillConfig(TransportConfig):
    ...     pass
    >>> class StillMet(MetConfig):
    ...     def settings(self):
    ...         return {}
    >>> class StillModel(TransportModel[StillConfig]):
    ...     name = "still"
    ...     config_class = StillConfig
    ...     met_config_class = StillMet
    ...
    ...     def run(self, release, config, met, workdir=None, timeout=None):
    ...         return ModelRun(result=...)
    >>> StillModel().result(StillConfig(n_hours=-24))
    'particles'
    """

    #: The model's short name, such as ``"hysplit"``.
    name: str
    #: The model's config, a :class:`TransportConfig`, which validates its parameters.
    config_class: type[C]
    #: The model's met config, a :class:`MetConfig`, which validates an entry
    #: under ``mets:`` and checks, gets and opens its files. HYSPLIT's is
    #: :class:`runtraj.models.hysplit.HysplitMetConfig`.
    met_config_class: type[MetConfig]
    #: Whether :meth:`~runtraj.models.TransportModel.run` is handed an empty directory for its files, a
    #: temporary one when the caller gives none. A model that writes no
    #: files sets it False, and gets ``None``.
    needs_workdir: bool = True
    #: The file in the workdir the model writes its log to, such as
    #: HYSPLIT's ``hysplit.log``, or ``None``. runtraj reads it in as the
    #: run's log (``log`` of :class:`~runtraj.models.ModelRun`), or as the log of the
    #: :class:`~runtraj.exceptions.SimulationError` a failed run raised.
    log_file: str | None = None

    @abstractmethod
    def run(
        self,
        release: Release,
        config: C,
        met: Any,
        workdir: Path | None = None,
        timeout: int | None = None,
    ) -> ModelRun:
        """
        Run one release and return what it made.

        The result is the model's own: runtraj checks it afterwards, and
        adds the release heights to particles (:func:`run_model`). The run
        covers ``run_window(release.time, config.n_hours)``
        (:func:`runtraj.models.run_window`), and its met files are found for
        ``met_window(release.time, config.n_hours, met.needs_next_step)``
        (:func:`runtraj.models.met_window`).

        Parameters
        ----------
        release : Release
            Where and when particles are released.
        config : TransportConfig
            The model's config, of its ``config_class``.
        met : BaseModel
            The meteorology, of the model's ``met_config_class``. In a
            project its directories are absolute.
        workdir : Path, optional
            An empty directory for the run's files, kept when the run fails,
            or a temporary one. ``None`` for a model that does not need one
            (:attr:`needs_workdir`).
        timeout : int, optional
            Time limit in seconds, for a model that runs a program.
            ``None`` waits indefinitely.

        Raises
        ------
        SimulationError
            When the run fails, with the model's log in ``log`` (read from
            :attr:`log_file` when the model names one).
        """

    def result(self, config: C) -> str:
        """
        Return the type of result the model makes with *config*: ``particles`` here.

        A name in :data:`runtraj.results.RESULT_TYPES`, such as
        ``"concentration"``. A stage reads one type (``Stage.result``); a
        variant of another type refuses it.
        """
        return "particles"

    def columns(self, config: C) -> tuple[str, ...]:
        """
        Return the particle columns a run with *config* writes, by the particle table's names; the required ones here.

        The columns of :data:`runtraj.particles.PARTICLE_SCHEMA`, and every
        other one the model writes, such as ``terrain_height``. ``runtraj check`` reads
        them before any run and hands them to each stage's
        :meth:`~runtraj.stages.Stage.check`, so a stage can say which column
        it needs that the transport model will not write. Only asked of a
        model whose result is particles.
        """
        return tuple(PARTICLE_SCHEMA.names)

    def result_files(self, config: C) -> tuple[str, ...]:
        """
        Return the names of the files in a workdir that hold a run's result, none here.

        Such as HYSPLIT's particle file or its ``cdump_<grid>`` files. A
        failed run's workdir is kept without them, since they can be large
        and are read into the result anyway; ``keep_workdir: true`` keeps
        them. With none, every file is kept.
        """
        return ()

    def sha256(self, config: C) -> str | None:
        """
        Return the SHA-256 of the executable *config* would run, ``None`` here, for a model that runs none.

        Part of the run's identity: another build gives another settings
        folder. Raises ``FileNotFoundError`` when the executable cannot be
        found here; a project still opens, and its status compares stored
        folders without the build.
        """
        return None

    def version(self, config: C) -> str | None:
        """Return the version the build *config* would run reports, recorded with the run but not part of its identity; ``None`` here."""
        return None

    def data_files(self, config: C) -> dict[str, str] | None:
        """
        Return the checksum of each data file a run with *config* reads, by file name; ``None`` here.

        ``None`` for a model whose build fixes its data. These are part of
        the run's identity, since the data change the particles.
        """
        return None

    def check_releases(self, releases: pd.DataFrame, config: C) -> pd.DataFrame:
        """
        Return the releases the model cannot run with *config*, one row each; none here.

        ``runtraj check`` lists them, and
        :func:`run_model` fails them with the reason ``RELEASE_REFUSED``
        before the model runs, so :meth:`run` never gets such a release. A
        model also lists here a setting its program would ignore or change
        without a word, as one row with no release. HYSPLIT's rules are in
        :ref:`hysplit-versions`.

        Parameters
        ----------
        releases : pandas.DataFrame
            One row per release point: ``release``, ``kind``, ``time``,
            ``longitude``, ``latitude``, ``height``, ``height_ref``.
        config : TransportConfig
            The model's config, of its ``config_class``.

        Returns
        -------
        pandas.DataFrame
            ``check``, ``release`` and ``message`` columns, in that order, one
            row for each release it cannot run; a row whose ``release`` is
            ``NA`` is about the settings, and refuses every release.
        """
        return pd.DataFrame(columns=list(CHECK_COLUMNS))

    def release_rows(
        self, particles: pd.DataFrame, release: Release, config: C
    ) -> pd.DataFrame | None:
        """
        Return where each particle of a column or multipoint release started, ``None`` here.

        For a model that writes no row at ``age = 0``. A model that writes
        release rows needs none; one that writes neither cannot run a column
        or multipoint release.

        Parameters
        ----------
        particles : pandas.DataFrame
            The particles of the run.
        release : Release
            The release the run followed.
        config : TransportConfig
            The config of the run that made them.

        Returns
        -------
        pandas.DataFrame or None
            One row per particle with ``particle``, ``lon``, ``lat``, and
            ``height`` in the release's vertical reference
            (:func:`runtraj.particles.add_release_heights`). For a column
            release the ``height`` is the center of the slab the particle
            stands for, and is the particle's ``release_height`` as it is.
        """
        return None


#: Keys a run's settings record holds beside the transport model's own
#: settings (``run_settings``), or a variant reads as its
#: own (:class:`runtraj.variant.Variant`): a model's config may not use them.
RESERVED_SETTINGS = frozenset(
    {"met", "model", "ensemble", "realization", "realizations", "stages"}
)

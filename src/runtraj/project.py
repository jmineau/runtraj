"""
The :class:`Project`: a directory of releases and settings, and a view of their results.

A project is a directory holding what the user wrote::

    config.yaml       the settings (written once, by Project.init)
    releases.csv     the releases (only appended to)

Results go to the output directory ``config.yaml`` names
(:class:`runtraj.output.Output`), ``./output`` by default. The simulations a
project defines are its releases crossed with the variants in
``config.yaml``. A project reads; the workers in :mod:`runtraj.execution` are
the only code that writes results.

A package that adds a stage can subclass :class:`Project` with the reads of
what its stage makes. Nothing on disk names the subclass, so either class
opens the directory.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator
from functools import cached_property
from pathlib import Path
from typing import TYPE_CHECKING, Any, Self

import numpy as np
import pandas as pd
import pyarrow as pa

from runtraj._paths import (
    TABLE_NAME,
    absolute,
    atomic_path,
    location,
    table_file,
    write_parquet,
)
from runtraj.check import check_project
from runtraj.config import ProjectConfig
from runtraj.execution.config import ExecutionConfig
from runtraj.fetch import fetch_project
from runtraj.output import Output, completed
from runtraj.particles import particles_from_table
from runtraj.releases import Release, read_releases
from runtraj.releases.table import (
    _OLD_NAMES,
    COLUMNS,
    ROW_COLUMNS,
    append_releases_csv,
    check_distinct_ids,
    read_release_frame,
    release_rows,
    releases_from_rows,
    releases_to_csv,
)
from runtraj.results import RESULT_TYPES
from runtraj.simulation import Simulation
from runtraj.stages import COLUMN_NAMES, FAILURE_COLUMNS, SIMULATION_COLUMNS
from runtraj.trajectories import trajectories_from_table
from runtraj.variant import Variant

if TYPE_CHECKING:
    import xarray as xr

    from runtraj.visualization import ProjectPlotAccessor


#: The columns of :attr:`Project.releases` before the label columns.
RELEASE_COLUMNS = ("release", "time", "kind", "location")

#: Where a simulation stands, the ``state`` column of :meth:`Project.status`.
STATES = ("complete", "failed", "interrupted", "pending")


def _labels(rows: pd.DataFrame) -> list[str]:
    """Return the label columns of checked release rows: those that are not the release table's own."""
    return [c for c in rows.columns if c not in COLUMNS and c not in ROW_COLUMNS]


def _as_releases(
    releases: Release | Iterable[Release] | str | Path,
) -> list[Release]:
    """Return releases given as one, several, or the path of a releases CSV."""
    if isinstance(releases, (str, Path)):
        return read_releases(absolute(releases))
    if isinstance(releases, Release):
        return [releases]
    items = list(releases)
    if not all(isinstance(item, Release) for item in items):
        raise TypeError(
            "Releases must be a Release, an iterable of Releases, or the path "
            "of a releases CSV."
        )
    return items


#: A variant and a realization, how the bulk methods group a selection.
_Key = tuple[str, int | None]
#: The releases with each kind of result a variant makes: ``particles`` first, then each stage in the order they run.
_Present = dict[str, frozenset[str]]


def _realization(value: Any) -> int | None:
    """Return a ``realization`` cell as an int, or ``None`` for a single run."""
    return None if pd.isna(value) else int(value)


def _rows(frame: pd.DataFrame) -> list[tuple[str, str, int | None]]:
    """Return each row's ``(release, variant, realization)``."""
    return [
        (str(r), str(v), _realization(k))
        for r, v, k in zip(
            frame["release"], frame["variant"], frame["realization"], strict=True
        )
    ]


def _tagged(part: pd.DataFrame, variant: str, realization: int | None) -> pd.DataFrame:
    """Return *part* with the ``variant`` and ``realization`` columns of the simulations it holds."""
    return part.assign(
        variant=variant,
        realization=pd.array([realization], "Int64").repeat(len(part)),
    )


def _groups(frame: pd.DataFrame) -> Iterator[tuple[str, int | None, pd.DataFrame]]:
    """Yield the rows of each variant and realization in *frame*."""
    for key, rows in frame.groupby(
        ["variant", "realization"], sort=False, dropna=False
    ):
        assert isinstance(key, tuple)  # grouped by two columns
        name, k = key
        yield str(name), _realization(k), rows


def _is_mask(sel: Any) -> bool:
    """Return whether *sel* is a boolean mask (a Series, an array, or a list of booleans)."""
    if isinstance(sel, (pd.Series, np.ndarray)):
        return pd.api.types.is_bool_dtype(sel.dtype)
    return isinstance(sel, list) and bool(sel) and all(isinstance(v, bool) for v in sel)


def _column(table: Any, name: str) -> list[Any]:
    """Return one column of a pandas, polars, or pyarrow table as a list."""
    column = table[name]
    for convert in ("to_pylist", "to_list", "tolist"):  # pyarrow, polars, pandas
        if hasattr(column, convert):
            return getattr(column, convert)()
    return list(column)


class Project:
    """
    A project's particle runs: releases, settings, and the simulations they define.

    ``Project(path)`` opens a project directory and reads it. It is every
    release under every variant, and a view of their results: list the
    simulations, see which have finished, load their particles. The results
    are in the output directory ``config.yaml`` names (``./output`` by
    default), which several projects can share.

    Make a new project with :meth:`init`. After that, ``config.yaml`` is
    yours to edit; runtraj never rewrites it.

    Parameters
    ----------
    path : str or Path
        Project directory.
    output : str or Path, optional
        Read and write results here instead of the output directory
        ``config.yaml`` names: a path, or a URL such as
        ``s3://bucket/output``. For a container whose output is somewhere
        else than the project's.

    Raises
    ------
    FileNotFoundError
        If the directory has no ``config.yaml``, so it is not a project: a
        mistyped path is not read as a project with no releases.

    Attributes
    ----------
    directory : Path
        The project directory, absolute.
    """

    def __init__(self, path: str | Path, *, output: str | Path | None = None) -> None:
        self.directory = absolute(path)
        self._output = output
        #: Checked release rows used in place of releases.csv (:meth:`_take_rows`).
        self._taken_rows: pd.DataFrame | None = None
        if not self.config_path.exists():
            raise FileNotFoundError(
                f"No config.yaml in {self.directory}. Make a project with "
                "runtraj.Project.init(...)."
            )

    @classmethod
    def init(
        cls,
        path: str | Path,
        releases: Release | Iterable[Release] | str | Path | None = None,
        *,
        config: ProjectConfig | None = None,
        **settings: Any,
    ) -> Self:
        """
        Make a new project and return it.

        Writes ``config.yaml``, with the settings given, and
        ``releases.csv`` when releases are given. The settings are written
        as given: a transport model runs with its own defaults for the
        settings they leave out.

        Parameters
        ----------
        path : str or Path
            Project directory. It is created if needed.
        releases : Release, iterable of Release, str or Path, optional
            Releases, or the path of a releases CSV to copy them from.
        config : ProjectConfig, optional
            The settings. Or give them as keywords instead.
        **settings
            The blocks of :class:`~runtraj.ProjectConfig`: ``mets``, ``models``,
            ``stages`` and ``variants``, and ``execution`` and ``output``.

        Raises
        ------
        FileExistsError
            If the directory already has a ``config.yaml``. Open it with
            ``Project(path)`` instead, and edit the file to change settings.
        TypeError
            If both *config* and keyword settings are given.
        ValueError
            If a variant's settings are invalid, or *releases* is given but
            holds none (an empty list, or a CSV file with only its header),
            or a release has a label named like a column of
            :attr:`simulations` or :meth:`status`, a stage's name included.
            Nothing is written.
        """
        if config is not None and settings:
            raise TypeError("Give a ProjectConfig or keyword settings, not both.")
        batch = None if releases is None else _as_releases(releases)
        if batch == []:
            raise ValueError(
                "No releases were given: the list or file is empty. Leave "
                "releases out to make a project without them, and add them "
                "later with project.add_releases."
            )
        if config is None:
            config = ProjectConfig(**settings)
        directory = absolute(path)
        config_path = directory / "config.yaml"
        # The config checks a variant's own transport settings only when it is
        # resolved; do it now, so a bad config is never written.
        config.resolve(directory)
        cls._refuse_reserved_labels(
            (k for r in batch or () for k in r.attrs), config.stages
        )
        if config_path.exists():
            raise FileExistsError(
                f"{directory} already has a config.yaml. Open it with "
                "Project(path), and edit config.yaml to change its settings."
            )
        directory.mkdir(parents=True, exist_ok=True)
        config.to_yaml(config_path)
        project = cls(directory)
        if batch is not None:
            project.add_releases(batch)
        return project

    def __repr__(self) -> str:
        return f"Project({str(self.directory)!r})"

    # -- inputs ----------------------------------------------------------------

    @property
    def name(self) -> str:
        """The project's name, which is the name of its directory."""
        return self.directory.name

    @property
    def config_path(self) -> Path:
        """The project's ``config.yaml``."""
        return self.directory / "config.yaml"

    @property
    def releases_path(self) -> Path:
        """The project's ``releases.csv``."""
        return self.directory / "releases.csv"

    @cached_property
    def config(self) -> ProjectConfig:
        """
        The settings, read from ``config.yaml``.

        Raises
        ------
        ValueError
            If ``config.yaml`` is not valid YAML or holds a wrong setting.
        """
        return ProjectConfig.from_yaml(self.config_path)

    @cached_property
    def output(self) -> Output:
        """
        The output directory.

        The ``output`` the project was opened with, or else ``config.output``
        (``./output`` by default), relative to the project.
        """
        if self._output is not None:
            return Output(location(self._output))
        return Output(location(self.config.output, self.directory))

    @cached_property
    def variants(self) -> dict[str, Variant]:
        """
        Each variant, resolved, by name, in config order.

        An ensemble (``realizations: N``) is one variant; its realizations
        are the ``realization`` column of :attr:`simulations`. A stage reads the files its
        settings name here, on first use (:meth:`runtraj.ProjectConfig.resolve`),
        and a relative file starts from the project directory.
        """
        return self.config.resolve(self.directory)

    @cached_property
    def _rows(self) -> pd.DataFrame:
        """
        The rows of ``releases.csv``, checked, with each row's release id.

        No release is built here; :meth:`release` builds one when asked.
        """
        if self._taken_rows is not None:
            return self._taken_rows
        if not self.releases_path.exists():
            empty = pd.DataFrame(columns=["time", "longitude", "latitude", "height"])
            return release_rows(empty)
        rows = release_rows(read_release_frame(self.releases_path))
        self._refuse_reserved_labels(_labels(rows))
        return rows

    @staticmethod
    def _refuse_reserved_labels(
        labels: Iterable[str], stages: Iterable[str] = ()
    ) -> None:
        """
        Raise if a release label is named like a column of ``releases.csv``, :attr:`simulations` or :meth:`status`.

        Those columns are the file's own (:data:`runtraj.releases.table.COLUMNS`,
        in any case, or under an old name such as ``lat``),
        the core's (:data:`runtraj.stages.COLUMN_NAMES`) and one per stage, so
        a label of that name would be written over a column of the file, or
        replaced by one of the tables'. The stages are named only where the config is
        loaded, which reading the releases does not need.
        """
        reserved = COLUMN_NAMES | set(COLUMNS) | set(stages)
        file_names = {*COLUMNS, *_OLD_NAMES}  # reading refuses these in any case
        clash = sorted(
            {
                label
                for label in labels
                if label in reserved or label.lower() in file_names
            }
        )
        if clash:
            raise ValueError(
                f"A release label may not be named {clash}: runtraj uses "
                f"{sorted(reserved)} for columns of releases.csv, "
                "project.simulations and project.status(). Rename the label."
            )

    @cached_property
    def _positions(self) -> dict[str, np.ndarray]:
        """Where each release's rows are in :attr:`_rows`, by id, so :meth:`release` need not search."""
        groups = self._rows.groupby("release", sort=False).indices
        return {str(rid): np.asarray(positions) for rid, positions in groups.items()}

    @cached_property
    def releases(self) -> pd.DataFrame:
        """
        The releases, one row per release, in file order.

        The columns are ``release`` (the id), ``time``, ``kind``
        (``point``, ``column``, or ``multipoint``), ``location`` (the
        location id), and one column per label from ``releases.csv``.
        :meth:`release` gives the release itself.

        Raises
        ------
        ValueError
            If a row of ``releases.csv`` is wrong, naming the row.
        """
        rows = self._rows
        labels = _labels(rows)
        first = rows.drop_duplicates("release")
        frame = first.loc[:, [*RELEASE_COLUMNS, *labels]].reset_index(drop=True)
        return frame.astype({"time": "datetime64[ns]"})

    def release(self, release_id: str) -> Release:
        """
        Return one release by id, built from its rows.

        Raises
        ------
        KeyError
            If the project has no release with that id.
        """
        return self._releases([release_id])[release_id]

    def _releases(self, release_ids: Iterable[str]) -> dict[str, Release]:
        """
        Return releases by id, built together from their rows.

        Selecting a release's rows from a large table is most of the cost
        of building it, so a selection builds all of its releases in one
        pass: on a project of millions of rows that is about 0.05 ms a
        release, against several ms one at a time.

        Raises
        ------
        KeyError
            If the project has no release with one of the ids.
        """
        ids = list(dict.fromkeys(release_ids))
        if not ids:
            return {}
        # releases_from_rows builds them in the order the ids first appear.
        return dict(zip(ids, releases_from_rows(self._rows_of(ids)), strict=True))

    def _rows_of(self, release_ids: list[str]) -> pd.DataFrame:
        """
        Return the checked rows of *release_ids*, in that order.

        Raises
        ------
        KeyError
            If the project has no release with one of the ids.
        """
        for rid in release_ids:
            if rid not in self._positions:
                raise KeyError(f"No release {rid!r} in {self.directory}.")
        return self._rows.iloc[
            np.concatenate([self._positions[r] for r in release_ids])
        ]

    def _take_rows(self, rows: pd.DataFrame) -> None:
        """
        Use *rows*, checked release rows (:func:`~runtraj.releases.table.release_rows`), in place of ``releases.csv``.

        A Slurm task reads the rows of its submission's releases
        (``releases.parquet``, written by :func:`runtraj.execution.submit`)
        rather than reading and checking the whole file again. The project
        then knows only those releases.
        """
        self._taken_rows = rows.reset_index(drop=True)
        self._forget_rows()

    def _forget_rows(self) -> None:
        """Drop the views built from the rows, which changed."""
        for name in ("_rows", "_positions", "releases", "_simulations"):
            vars(self).pop(name, None)

    def add_releases(
        self, releases: Release | Iterable[Release] | str | Path
    ) -> list[str]:
        """
        Add releases to ``releases.csv`` and return the ids of the new ones.

        The file is created if needed, and otherwise only appended to, in its
        own columns (``append_releases_csv``), with a new column for a label the
        file lacks. Releases it already holds are skipped, whatever their labels. The new file replaces the old one in one
        step, so a program reading it, or a stop part way, never sees half a
        file. A ``releases.csv`` that is a link to another file is left a link,
        and the file it names gets the new releases.

        Parameters
        ----------
        releases : Release, iterable of Release, str or Path
            Releases, or the path of a releases CSV to add them from.

        Raises
        ------
        ValueError
            If a new release has the id of a different release, since an
            id names a release's result files, or has a label named like a
            column of :attr:`simulations` or :meth:`status`, including a
            stage's name.
        """
        batch = _as_releases(releases)
        self._refuse_reserved_labels(
            (k for r in batch for k in r.attrs), self.config.stages
        )
        known = self._releases(r.id for r in batch if r.id in self._positions)
        check_distinct_ids(batch)
        # A release held already is the same release whatever its labels, which
        # a file read back may have typed differently.
        check_distinct_ids([*known.values(), *batch], labels=False)
        new = list({r.id: r for r in batch if r.id not in self._positions}.values())
        if new:
            self.directory.mkdir(parents=True, exist_ok=True)
            if self.releases_path.exists():
                text = self.releases_path.read_text(encoding="utf-8")
                text = append_releases_csv(text, new)
            else:
                text = releases_to_csv(new)
            # In one step, so a stop part way or a reader never sees half a file.
            # Through a link to the file it names, so a releases.csv shared by
            # several projects stays shared (the project is always local).
            with atomic_path(self.releases_path.resolve()) as tmp:
                tmp.write_text(text, encoding="utf-8")
            self._forget_rows()
        return [r.id for r in new]

    def table_path(self, name: str) -> Path:
        """Return where the project's table *name* is kept: ``tables/<name>.parquet``."""
        if not TABLE_NAME.fullmatch(name):
            raise ValueError(
                f"A table name is letters, digits, '_', and '-'; got {name!r}."
            )
        return self.directory / table_file(name)

    def add_table(self, name: str, table: pd.DataFrame) -> Path:
        """
        Add rows to one of the project's input tables, and return its path.

        A table is an input, like ``releases.csv``, that a stage's settings
        name, as in ``table: kernels``. It is kept as ``tables/<name>.parquet``, created if
        needed and otherwise added to. When the table has a ``release``
        column, rows of a release it already holds are left out, so adding
        the same kernels again changes nothing.

        Parameters
        ----------
        name : str
            The table's name: letters, digits, ``_``, and ``-``.
        table : pandas.DataFrame
            Rows to add, in the columns of the table.

        Raises
        ------
        ValueError
            If *table* has other columns than the table it adds to.

        Examples
        --------
        >>> releases, kernels = releases_from_soundings(
        ...     df, "slant", top=3000
        ... )  # doctest: +SKIP
        >>> project.add_releases(releases)  # doctest: +SKIP
        >>> project.add_table("kernels", kernels)  # doctest: +SKIP
        """
        path = self.table_path(name)
        rows = table.reset_index(drop=True)
        if path.exists():
            held = pd.read_parquet(path)
            if list(held.columns) != list(rows.columns):
                raise ValueError(
                    f"Table {name!r} has the columns {list(held.columns)}, "
                    f"not {list(rows.columns)}."
                )
            if "release" in rows.columns:
                rows = rows[~rows["release"].isin(held["release"])]
            rows = pd.concat([held, rows], ignore_index=True)
        write_parquet(pa.Table.from_pandas(rows, preserve_index=False), path)
        return path

    # -- simulations -----------------------------------------------------------

    @cached_property
    def _simulations(self) -> pd.DataFrame:
        """The table :attr:`simulations` copies, built once."""
        variants = pd.DataFrame(
            [
                (name, k, v.model)
                for name, v in self.variants.items()
                for k in v.realization_numbers
            ],
            columns=list(SIMULATION_COLUMNS),
        ).astype({"realization": "Int64"})
        self._refuse_reserved_labels(
            _labels(self.releases),
            {s for v in self.variants.values() for s in v.stages},
        )
        frame = self.releases.merge(variants, how="cross")
        first = ["release", *SIMULATION_COLUMNS]
        return frame.loc[:, first + [c for c in frame.columns if c not in first]]

    @property
    def simulations(self) -> pd.DataFrame:
        """
        Every release under every variant, one row per simulation.

        A pandas DataFrame with the columns ``release``, ``variant``,
        ``realization`` (``0`` to ``N - 1`` for a variant with
        ``realizations: N``, empty for one that runs once), ``model`` (its
        transport model), then the other columns of :attr:`releases`. Rows
        run release by release, with variants in config order. Select rows as in pandas
        and pass the selection to :meth:`status`, :meth:`incomplete`,
        or :meth:`particles`.

        Examples
        --------
        >>> sims = project.simulations  # doctest: +SKIP
        >>> july = sims[
        ...     (sims.variant == "hrrr") & (sims.site == "WBB")
        ... ]  # doctest: +SKIP
        >>> project.status(july)  # doctest: +SKIP
        >>> project.particles(july)  # doctest: +SKIP
        """
        return self._simulations.copy()

    def simulation(
        self, release_id: str, variant: str, realization: int | None = None
    ) -> Simulation:
        """
        Return one simulation: a release under a variant, and a realization of an ensemble.

        A simulation is a value built from its release, its variant, and the
        output directory, so it is cheap. It knows where its results are and
        loads them.

        Parameters
        ----------
        release_id : str
            The release's id, from ``releases.csv``.
        variant : str
            The variant's name, from ``config.yaml``.
        realization : int, optional
            Which realization of an ensemble variant (``realizations: N``),
            from ``0`` to ``N - 1``; ``None`` for a variant that runs once.

        Returns
        -------
        Simulation

        Raises
        ------
        KeyError
            If the project has no such release or variant.
        ValueError
            If *realization* is not one the variant runs as: ``0`` to
            ``N - 1`` for ``realizations: N``, ``None`` otherwise.
        """
        if variant not in self.variants:
            raise KeyError(
                f"No variant {variant!r}; the variants are {list(self.variants)}."
            )
        return Simulation(
            self.release(release_id),
            self.variants[variant],
            self.output,
            self.directory,
            realization,
        )

    def folders(self) -> pd.DataFrame:
        """
        Return every settings folder in the output directory, and which variants use it.

        A settings folder holds the results of one set of settings, named
        after the variant that first made them and a short hash of the
        settings (``settings=hrrr-b2399e``). A folder that no variant of this
        project uses comes from changed settings, a dropped variant, or
        another project sharing the output directory; runtraj never deletes
        one. ``runtraj status`` prints this table.

        Returns
        -------
        pandas.DataFrame
            ``kind`` (``particles``, or a stage's name such as
            ``footprint``), ``folder`` (the
            ``settings=`` value), ``name`` (the variant that made it),
            ``files`` (the result files it holds), ``variant`` (the variants
            here that use it, empty when none does), and ``differs`` (how an
            unused folder's settings differ from the variant of its name).

        Examples
        --------
        >>> folders = project.folders()  # doctest: +SKIP
        >>> folders[
        ...     folders.variant == ""
        ... ]  # results no variant here uses  # doctest: +SKIP
        """
        return self.output.folders(self.variants)

    @cached_property
    def plot(self) -> ProjectPlotAccessor:
        """Plotting methods, such as ``project.plot.availability()``."""
        from runtraj.visualization import ProjectPlotAccessor

        return ProjectPlotAccessor(self)

    # -- the simulations' results ----------------------------------------------

    def _selected(self, sel: Any = None) -> pd.DataFrame:
        """
        Return the rows of :attr:`simulations` that *sel* selects.

        *sel* is ``None`` (every simulation), a pandas table with
        ``release`` and ``variant`` columns (returned as it is, extra
        columns and all), a boolean mask over :attr:`simulations` (a Series is
        matched to it by its index, as pandas does, and a missing value or
        simulation it lacks selects nothing), or a polars or pyarrow table with those two columns, and ``realization``
        if it has it. A table without a ``realization`` column selects every
        realization of an ensemble, and a row listed twice counts once.

        Raises
        ------
        ValueError
            If the table lacks the ``release`` or ``variant`` column, or
            names a release the project does not have.
        KeyError
            If it names a variant the project does not have.
        """
        if sel is None:
            return self.simulations
        if isinstance(sel, pd.DataFrame):
            frame = sel
        elif _is_mask(sel):
            # A missing value selects nothing: the nullable and pyarrow masks have them.
            if isinstance(sel, pd.Series):
                sel = sel.reindex(self.simulations.index, fill_value=False)
            mask = pd.Series(sel).fillna(False).to_numpy(dtype=bool)
            frame = self.simulations.loc[mask]
        else:
            try:
                frame = pd.DataFrame(
                    {
                        name: [str(v) for v in _column(sel, name)]
                        for name in ("release", "variant")
                    }
                )
                names = getattr(sel, "column_names", None) or getattr(
                    sel, "columns", sel
                )
                if "realization" in names:
                    frame["realization"] = pd.array(
                        _column(sel, "realization"), dtype="Int64"
                    )
            except (KeyError, TypeError, ValueError, IndexError):
                frame = pd.DataFrame()
        missing = [c for c in ("release", "variant") if c not in frame.columns]
        if missing:
            raise ValueError(
                "A selection of simulations is a table with 'release' and "
                f"'variant' columns, or a mask over project.simulations; this "
                f"one has no {missing}."
            )
        unknown = sorted(set(frame["variant"]) - set(self.variants))
        if unknown:
            raise KeyError(
                f"No variant {unknown}; the variants are {list(self.variants)}."
            )
        unknown = frame.loc[~frame["release"].isin(self._positions), "release"]
        if not unknown.empty:
            raise ValueError(
                f"{unknown.nunique()} release ids are not in this project, such "
                f"as {unknown.drop_duplicates().tolist()[:3]}."
            )
        if "realization" not in frame.columns:
            # Every realization of an ensemble, and the rest of each row.
            sims = self.simulations
            keep = [c for c in sims.columns if c not in frame.columns]
            frame = frame.drop_duplicates().merge(
                sims[["release", "variant", *keep]],
                on=["release", "variant"],
                how="left",
            )
        return frame

    def _present(self, frame: pd.DataFrame) -> dict[_Key, _Present]:
        """
        Return, per variant and realization, the selected releases with the model's result and with each stage's file.

        Read from a listing of the date folders the selection falls in
        (:meth:`runtraj.output.Output.present`), in place of a file check per
        simulation: on a large project the checks are the slow part. A
        variant has a set for its result type (``particles``, for most) and
        one for each stage it uses.
        """
        present: dict[_Key, _Present] = {}
        with self.output._listed_once():
            for name, k, rows in _groups(frame):
                variant = self.variants[name]
                among = set(rows["release"])
                present[(name, k)] = {
                    kind: self.output.present(kind, variant, among, k)
                    for kind in (variant.result, *variant.stage_order)
                }
        return present

    @staticmethod
    def _complete(frame: pd.DataFrame, present: dict[_Key, _Present]) -> np.ndarray:
        """Return whether each row is complete (:func:`runtraj.output.completed`), from :meth:`_present`."""
        done = {key: completed(*sets.values()) for key, sets in present.items()}
        return np.array([r in done[(v, k)] for r, v, k in _rows(frame)], dtype=bool)

    def status(self, sel: Any = None) -> pd.DataFrame:
        """
        Return the selected simulations with what each has, and where it stands.

        Whether a result exists comes from a listing of the date folders, so
        no result file is opened; only the failure records of failed
        simulations are read.

        Parameters
        ----------
        sel : DataFrame or mask, optional
            The simulations: rows of :attr:`simulations`, any table with
            ``release`` and ``variant`` columns (pandas, polars, pyarrow),
            or a boolean mask over :attr:`simulations`. All of them by
            default. A release id or variant the project does not have is an
            error, so a typo is not read as a simulation that has not run.

        Returns
        -------
        pandas.DataFrame
            The selection with more columns. ``particles`` (and a column
            for each other result type a variant makes, such as
            ``concentration``), and one column named for each stage the
            project has,
            are ``True`` when the result exists, ``False`` when it is
            missing, and ``NA`` when the variant does not make it. ``state``
            is ``complete`` when every expected result exists
            (:attr:`runtraj.Simulation.is_complete`), ``failed`` when the last
            run failed, ``interrupted`` when a run of its particles started
            and stopped before it finished (a time limit, preemption, or a
            killed process), and ``pending`` when nothing has run.
            ``stage`` (``particles``, the other result type, or the stage
            that failed), ``reason``,
            and ``message`` say why a failed simulation failed
            (:attr:`runtraj.Simulation.failure`), and are ``NA`` for the
            others.

        Examples
        --------
        >>> st = project.status()  # doctest: +SKIP
        >>> st.state.value_counts()  # doctest: +SKIP
        >>> st[st.state == "failed"][["release", "variant", "reason"]]  # doctest: +SKIP
        """
        frame = self._selected(sel)
        with self.output._listed_once():
            present = self._present(frame)
            found = self._failure_records(frame, present)
            started = self._started(frame, present, found)
        rows = _rows(frame)
        # One column for each kind of result any variant of the project makes.
        made = {v.result for v in self.variants.values()}
        kinds = dict.fromkeys(
            [
                *(t for t in RESULT_TYPES if t == "particles" or t in made),
                *(s for v in self.variants.values() for s in v.stage_order),
            ]
        )
        has = {
            kind: pd.array(
                [
                    None if (have := present[(v, k)].get(kind)) is None else r in have
                    for r, v, k in rows
                ],
                dtype="boolean",
            )
            for kind in kinds
        }
        complete = self._complete(frame, present)
        records = [found.get(row, {}) for row in rows]
        state = [
            "complete"
            if done
            else "failed"
            if record
            else "interrupted"
            if row in started
            else "pending"
            for done, record, row in zip(complete, records, rows, strict=True)
        ]
        return frame.assign(
            **has,
            state=pd.Categorical(state, categories=STATES),
            **{
                column: pd.array([r.get(column) for r in records], dtype="string")
                for column in FAILURE_COLUMNS
            },
        )

    def _failure_records(
        self, frame: pd.DataFrame, present: dict[_Key, _Present]
    ) -> dict[tuple[str, str, int | None], dict[str, Any]]:
        """
        Return the failure record of each selected simulation missing a result, by ``(release, variant, realization)``.

        A simulation without the model's result is explained by that
        result's record. One with it is explained by the record of the first
        stage, in the order they run, that has no file where what it reads
        exists and that has a record (:attr:`runtraj.Simulation.failure`).
        Only those releases' date folders are listed, and only the records
        found are read.
        """
        found: dict[tuple[str, str, int | None], dict[str, Any]] = {}
        for name, k, rows in _groups(frame):
            variant = self.variants[name]
            have = present[(name, k)]
            releases = set(rows["release"])
            for kind in have:
                # Where a stage could have run: its inputs are there.
                inputs = (
                    ()
                    if kind in RESULT_TYPES
                    else (variant.result, *variant.stage(kind).reads)
                )
                ready = releases.intersection(*(have[i] for i in inputs))
                missing = ready - have[kind]
                if missing:
                    failures = self.output.failures(kind, variant, missing, k)
                    for rid, record in failures.items():
                        found.setdefault((rid, name, k), record)
        return found

    def _started(
        self,
        frame: pd.DataFrame,
        present: dict[_Key, _Present],
        failed: dict[tuple[str, str, int | None], dict[str, Any]],
    ) -> set[tuple[str, str, int | None]]:
        """
        Return the selected simulations whose transport model run started and did not finish.

        That is a log with no result and no failure record. Only the
        date folders of releases without a result are listed.
        """
        started: set[tuple[str, str, int | None]] = set()
        for name, k, rows in _groups(frame):
            made = self.variants[name].result
            missing = set(rows["release"]) - present[(name, k)][made]
            if not missing:
                continue
            logged = self.output.logged(self.variants[name], missing, k)
            started |= {
                (rid, name, k) for rid in logged if (rid, name, k) not in failed
            }
        return started

    def incomplete(self, sel: Any = None) -> pd.DataFrame:
        """
        Return the selected simulations that are missing an expected result.

        The rows :meth:`status` does not mark ``complete``. It reads no
        failure record, so it is the quickest way to see what is left.
        *sel* is as for :meth:`status`.
        """
        frame = self._selected(sel)
        return frame.loc[~self._complete(frame, self._present(frame))]

    def particles(
        self, sel: Any = None, columns: list[str] | None = None
    ) -> pd.DataFrame:
        """
        Load the particles of every selected simulation that has them, as one table.

        Parameters
        ----------
        sel : DataFrame or mask, optional
            The simulations, as for :meth:`status`. Every simulation of a
            variant that makes particles by default.
        columns : list of str, optional
            Only these particle columns, such as ``["particle", "age",
            "lon", "lat", "flux_sensitivity"]``, after ``release``, ``variant``, and
            ``realization``. ``time`` (UTC) is built from ``age``. Every
            column by default. Fewer columns read faster and take less
            memory.

        Returns
        -------
        pandas.DataFrame
            One row per particle per output step per simulation, with
            ``release``, ``variant``, and ``realization`` columns first. Simulations without
            particles are left out. Variants that share a run each get their
            own copy of its rows. The simulations come in the order of *sel*, one
            variant (and realization) after another in the order they first appear
            in it.

        Notes
        -----
        A run of 1,000 particles over 24 hours is about 1.4 million rows,
        some 250 MB in memory, so this suits a selection of tens. For a
        whole large project, read the ``particles/`` tree of the output
        directory with pyarrow, DuckDB, or polars instead.

        Raises
        ------
        ValueError
            If a selected variant makes another type of result, such as
            concentration (:meth:`concentration`) or trajectories
            (:meth:`trajectories`), or no variant of the project makes
            particles.
        """
        first = ["release", "variant", "realization"]
        self._require_type("particles", "particle")
        with_time = columns is None or "time" in columns
        stored = None
        if columns is not None:
            stored = [c for c in columns if c not in (*first, "time")]
            if with_time and "age" not in stored:
                stored.append("age")
        frame = self._of_type("particles", sel)
        particles = self._read_results(
            "particles", frame, lambda t: particles_from_table(t, with_time), stored
        )
        if particles.empty:
            return particles
        rest = particles.columns if columns is None else columns
        return particles.loc[:, first + [c for c in rest if c not in first]]

    def _read_results(
        self,
        kind: str,
        frame: pd.DataFrame,
        read: Callable[[pa.Table], pd.DataFrame],
        columns: list[str] | None = None,
    ) -> pd.DataFrame:
        """
        Return the results of type *kind* of the simulations in *frame*, one table.

        Each variant (and realization) that has files is read in one pass with
        *read*, tagged with its name, and the tables are concatenated in the
        order of *frame*. Empty, with the ``release``, ``variant`` and
        ``realization`` columns, when no simulation has a file.
        """
        parts = []
        for name, k, rows in _groups(frame):
            variant = self.variants[name]
            present = self.output.present(kind, variant, rows["release"], k)
            # In selection order: a set would follow each process's string hashing.
            releases = [r for r in dict.fromkeys(rows["release"]) if r in present]
            table = self.output.table(kind, variant, releases, k, columns)
            if table.num_rows:
                parts.append(_tagged(read(table), name, k))
        if not parts:
            return pd.DataFrame(columns=pd.Index(["release", "variant", "realization"]))
        return pd.concat(parts, ignore_index=True)

    def _of_type(self, kind: str, sel: Any) -> pd.DataFrame:
        """
        Return the simulations *sel* selects, which must make results of type *kind*.

        Unselected, the variants that make *kind*.

        Raises
        ------
        ValueError
            If *sel* names a variant that makes another type.
        """
        frame = self._selected(sel)
        if sel is None:
            return frame.loc[
                [self.variants[v].result == kind for v in frame["variant"]]
            ]
        others = sorted(
            {n for n in frame["variant"].unique() if self.variants[n].result != kind}
        )
        if others:
            made = ", ".join(f"{n} ({self.variants[n].result})" for n in others)
            verbs = " or ".join(
                f"project.{t}"
                for t in sorted({self.variants[n].result for n in others})
            )
            raise ValueError(
                f"Variants {made} make no {kind}. Leave them out of the "
                f"selection, and read their results with {verbs}."
            )
        return frame

    def concentration(
        self, sel: Any = None
    ) -> dict[tuple[str, str, int | None], xr.DataTree]:
        """
        Load the concentration result of every selected simulation that has one.

        A result is a tree with a child per grid
        (:mod:`runtraj.concentration`). The grids of two releases are
        centered on different places, and so not joined into one: each
        simulation keeps its own.

        Parameters
        ----------
        sel : DataFrame or mask, optional
            The simulations, as for :meth:`status`. Every simulation of a
            variant that makes concentration by default.

        Returns
        -------
        dict
            ``{(release, variant, realization): xarray.DataTree}``, in the
            order of *sel*. Simulations without a result are left out.

        Raises
        ------
        ValueError
            If *sel* names a variant that makes another type of result, or no
            variant of the project makes concentration.

        Examples
        --------
        >>> results = project.concentration()  # doctest: +SKIP
        >>> tree = results[
        ...     ("202107150130_-111.848_40.766_10", "conc", None)
        ... ]  # doctest: +SKIP
        >>> tree["local"]["TEST"].sum("time")  # doctest: +SKIP
        """
        self._require_type("concentration", "concentration")
        frame = self._of_type("concentration", sel)
        found: dict[tuple[str, str, int | None], xr.DataTree] = {}
        present = self._present(frame)
        read = RESULT_TYPES["concentration"].read
        for rid, name, k in _rows(frame):
            if rid in present[(name, k)]["concentration"]:
                path = self.output.path("concentration", self.variants[name], rid, k)
                if path is not None:
                    found[(rid, name, k)] = read(path)
        return found

    def _require_type(self, kind: str, mode: str) -> None:
        """Raise unless a variant of the project makes results of the type *kind*, which HYSPLIT's *mode* does."""
        made = sorted({v.result for v in self.variants.values()})
        if kind not in made:
            raise ValueError(
                f"No variant of this project makes {kind}: its variants make "
                f"{' and '.join(made)}. A variant makes {kind} when its "
                f"transport model does, as HYSPLIT does with mode: {mode}."
            )

    def trajectories(self, sel: Any = None) -> pd.DataFrame:
        """
        Load the trajectories of every selected simulation that has them, as one table.

        Parameters
        ----------
        sel : DataFrame or mask, optional
            The simulations, as for :meth:`status`. Every simulation of a
            variant that makes trajectories by default.

        Returns
        -------
        pandas.DataFrame
            The trajectory table (:mod:`runtraj.trajectories`) with
            ``release``, ``variant`` and ``realization`` first. A trajectory
            is told from another by ``release``, ``variant``, ``realization``
            and ``trajectory`` together. Simulations without a result are
            left out, and the table is empty when none has one yet.

        Raises
        ------
        ValueError
            If *sel* names a variant that makes another type of result, or no
            variant of the project makes trajectories.

        Examples
        --------
        >>> trajectories = project.trajectories()  # doctest: +SKIP
        >>> trajectories.groupby(["release", "trajectory"])[
        ...     "zagl"
        ... ].max()  # doctest: +SKIP
        """
        first = ["release", "variant", "realization"]
        self._require_type("trajectories", "trajectory")
        frame = self._of_type("trajectories", sel)
        found = self._read_results("trajectories", frame, trajectories_from_table)
        if found.empty:
            return found
        return found.loc[:, first + [c for c in found.columns if c not in first]]

    # -- running ---------------------------------------------------------------

    def check(self) -> pd.DataFrame:
        """
        Return what would stop the project's simulations, found before any run.

        Looks only at the inputs, and runs and downloads nothing. Each
        finding has the name in parentheses below in its ``check`` column.
        For each variant it checks that:

        - the project has releases (``releases``);
        - the transport model's executable is there, such as HYSPLIT's
          ``hycs_std`` (``model``);
        - the transport model can run each release, such as a HYSPLIT
          multipoint release whose points share a location
          (``release_refused``), and its settings, such as the settings a
          HYSPLIT build older than the one that added them ignores
          (``setting_refused``);
        - the met's ``directory`` exists and holds a met file (``met_directory``);
        - a FLEXPART met's files are ERA5, the one product it runs on here
          (``met_source``);
        - every met file each release's run needs is there, naming the
          hours (``met_files``), and a run needs at most the 128 files
          HYSPLIT reads (``met_count``);
        - each met file they need holds at least two time periods, which
          HYSPLIT needs (``met_periods``), and ends on a whole time step
          (``met_cut``);
        - each release is inside the grid of the met files its run starts
          in, when the crop is off (``met_domain``), or inside the met's
          crop box, ``subgrid_bounds``, when it is set (``met_crop``);
        - no two mets of one transport model record the same settings,
          which a run refuses too: give each a ``label`` (``met_label``);
        - the transport model writes ``terrain_height``
          (:meth:`runtraj.models.TransportModel.columns`) when a multipoint
          release is above sea level (``height_ref="msl"``) and its points
          are less than 1 km apart at different heights, since the run
          reads it to match their release heights (``terrain_height``);
        - what each stage of the project finds in its own settings, the
          releases and the particle columns the transport model writes,
          under names the stage chooses (:meth:`runtraj.stages.Stage.check`).

        A met with ``download`` has no files to look for: they are fetched
        when a run needs them, so only its crop is checked.

        Returns
        -------
        pandas.DataFrame
            One row for each thing found, with ``check`` (the name in
            parentheses above), ``variant`` (the variants it is found for,
            separated by commas, when they share a met, a run length, a
            grid, or a table), ``release`` (``NA`` when it is not about
            one release), and ``message`` columns. Empty when nothing is
            found. ``runtraj check`` prints it.

        Raises
        ------
        ValueError
            If ``config.yaml`` or ``releases.csv`` is invalid.

        Notes
        -----
        The check looks for files, not inside them (except to count the time
        periods of the first file a run needs, to read the spacing of the
        met steps from the file of a run's end, and to read a grid from a
        file's header). A run that passes it can still fail as
        ``MET_COVERAGE``: a met file that is damaged or cut short is found
        when the run opens it.

        Examples
        --------
        >>> problems = project.check()  # doctest: +SKIP
        >>> problems.empty  # True when nothing would stop a run  # doctest: +SKIP
        >>> problems[problems.check == "met_files"][
        ...     ["release", "message"]
        ... ]  # doctest: +SKIP
        """
        return check_project(self)

    def fetch(self, sel: Any = None, *, skip_existing: bool = True) -> pd.DataFrame:
        """
        Get the met files the unfinished simulations need, and return them.

        For each met, gets the files that cover the time of every
        simulation in *sel* whose transport model has yet to run (every
        one, with ``skip_existing=False``), as a run would ask for them (the met step at or after a run's end too). With
        ``download``, it downloads what is missing and crops it as it
        goes, so the runs that follow find every file and download nothing.
        A met without ``download`` is only checked: its missing files are
        reported, as ``check`` does. Several fetches, or a fetch beside runs,
        can share a met directory: arlmet writes each file under a
        temporary name and renames it into place when whole.

        Parameters
        ----------
        sel : optional
            The simulations to fetch for, as for :meth:`status`. Defaults to
            all of them.
        skip_existing : bool, default True
            Leave out simulations whose particles exist. ``False`` gets the
            met files of every simulation in *sel*, for a run with
            ``skip_existing=False``, which runs them all again.

        Returns
        -------
        pandas.DataFrame
            ``met`` (its name under ``mets:``), ``file``, and ``message``
            columns: a row for each file, with ``message`` empty, then a row
            for each window whose files could not be had, with ``file``
            empty. No row has a ``message`` when every file is there. Empty
            when no simulation is left to run. ``runtraj fetch`` prints it.

        Raises
        ------
        ValueError
            If ``config.yaml`` or ``releases.csv`` is invalid.
        FileNotFoundError
            If the directory of a met without ``download`` holds no met
            file, which names the output folder of its runs.
        ImportError
            If a met downloads and the ``download`` extra is not installed.
        OSError
            If a download fails for any reason but a missing file, such as
            a busy archive or a full disk, and so does a connection error
            of the download library. ``runtraj fetch`` exits with 3 or 4.

        Examples
        --------
        >>> files = project.fetch()  # doctest: +SKIP
        >>> files.message.isna().all()  # True when every file is there  # doctest: +SKIP
        >>> project.run()  # downloads nothing  # doctest: +SKIP
        """
        return fetch_project(self, self._unrun(sel, skip_existing=skip_existing))

    def _unrun(self, sel: Any = None, *, skip_existing: bool = True) -> pd.DataFrame:
        """Return the rows of the simulations in *sel* whose model result is missing (all of them unless *skip_existing*): the ones a fetch gets met for."""
        frame = self._selected(sel)
        if not skip_existing:
            return frame
        present = self._present(frame)
        has = np.array(
            [r in present[(v, k)][self.variants[v].result] for r, v, k in _rows(frame)],
            dtype=bool,
        )
        return frame.loc[~has]

    def run(
        self,
        *,
        skip_existing: bool = True,
        compute_root: str | Path | None = None,
        execution: ExecutionConfig | None = None,
        releases: Iterable[str] | None = None,
        task: tuple[int, int] | None = None,
    ) -> pd.DataFrame:
        """
        Run every simulation that has not finished, and wait for it.

        Shorthand for :func:`runtraj.execution.run`. Use :meth:`submit` to
        submit to a scheduler and return at once.

        Parameters
        ----------
        skip_existing, compute_root, execution, releases, task
            As for :func:`runtraj.execution.run`.

        Returns
        -------
        pandas.DataFrame
            The status table of the simulations that ran.
        """
        from runtraj.execution import run

        return run(
            self,
            releases=releases,
            task=task,
            execution=execution,
            skip_existing=skip_existing,
            compute_root=compute_root,
        )

    def submit(
        self,
        *,
        skip_existing: bool = True,
        compute_root: str | Path | None = None,
        execution: ExecutionConfig | None = None,
        releases: Iterable[str] | None = None,
    ) -> str | None:
        """
        Submit every simulation that has not finished to the scheduler ``execution.backend`` names, and return at once.

        Shorthand for :func:`runtraj.execution.submit`.

        Parameters
        ----------
        skip_existing, compute_root, execution, releases
            As for :func:`runtraj.execution.submit`.

        Returns
        -------
        str or None
            The scheduler's job id (the Kubernetes Job's name), or ``None``
            when nothing needs to run.
        """
        from runtraj.execution import submit

        return submit(
            self,
            releases=releases,
            execution=execution,
            skip_existing=skip_existing,
            compute_root=compute_root,
        )


__all__ = ["Project"]

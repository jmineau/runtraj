"""
FLEXPART's met: its config, and the GRIB files' valid times, the ones a run needs, and the fields in them.
"""

from __future__ import annotations

import datetime as dt
import functools
import os
from collections.abc import Iterable
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pandas as pd
import xarray as xr
from pydantic import ConfigDict, Field, PrivateAttr, model_validator

from runtraj.exceptions import MeteorologyError
from runtraj.models import MetConfig

if TYPE_CHECKING:
    from runtraj.spatial import Bounds


def _eccodes():
    """Return the eccodes module, or say which extra installs it."""
    try:
        import eccodes
    except ImportError as err:
        raise ImportError(
            'FLEXPART runs read GRIB met with eccodes: pip install "runtraj[flexpart]"'
        ) from err
    return eccodes


def _first_message_keys(path: str | Path, keys: tuple[str, ...]) -> list:
    """Return *keys* of the first GRIB message in *path*, read with eccodes."""
    eccodes = _eccodes()
    with open(path, "rb") as f:
        handle = eccodes.codes_grib_new_from_file(f)
        if handle is None:
            raise ValueError(f"{path} holds no GRIB message.")
        try:
            return [eccodes.codes_get(handle, key) for key in keys]
        finally:
            eccodes.codes_release(handle)


def holds_grib(path: str | Path) -> bool:
    """
    Return whether *path* holds a GRIB message.

    A met directory often holds other files: cfgrib writes an index
    (``.idx``) beside each GRIB file it opens, and ``pattern`` is ``*``
    unless set.
    """
    eccodes = _eccodes()
    try:
        _first_message_keys(path, ())
    except (ValueError, eccodes.CodesInternalError):
        # No message at all, or bytes eccodes cannot read as one.
        return False
    return True


def grib_valid_time(path: str | Path) -> dt.datetime:
    """Return the valid time of the first GRIB message in *path*."""
    date, time = _first_message_keys(path, ("validityDate", "validityTime"))
    return dt.datetime.strptime(f"{date:08d}{time:04d}", "%Y%m%d%H%M")


def grib_source(path: str | Path) -> str:
    """
    Return the weather model a GRIB file comes from, ``era5`` or ``gfs``, read from its first message.

    ERA5 is ECMWF's (``centre`` ``ecmf``) with MARS class ``ea``, as
    flex_extract writes it; GFS is NCEP's (``centre`` ``kwbc``).

    Raises
    ------
    ValueError
        If the file is from another centre, or is ECMWF data other than
        ERA5, such as the operational analysis (class ``od``).
    """
    eccodes = _eccodes()
    (centre,) = _first_message_keys(path, ("centre",))
    if centre == "kwbc":
        return "gfs"
    if centre == "ecmf":
        try:
            (mars_class,) = _first_message_keys(path, ("marsClass",))
        except eccodes.KeyValueNotFoundError:
            mars_class = None
        if mars_class == "ea":
            return "era5"
        raise ValueError(
            f"{Path(path).name} is ECMWF data of MARS class {mars_class!r}; "
            "FLEXPART runs here on ERA5 only (class 'ea'), as flex_extract writes it."
        )
    raise ValueError(
        f"{Path(path).name} is from GRIB centre {centre!r}; FLEXPART runs here "
        "on ERA5 only (centre 'ecmf', class 'ea'), as flex_extract writes it."
    )


def grib_grid(path: str | Path) -> str:
    """Return the grid of the first GRIB message in *path*, such as ``0.5x0.5 deg, 720x361``."""
    di, dj, ni, nj = _first_message_keys(
        path,
        (
            "iDirectionIncrementInDegrees",
            "jDirectionIncrementInDegrees",
            "Ni",
            "Nj",
        ),
    )
    return f"{di:g}x{dj:g} deg, {ni}x{nj}"


def nxshift(source: str, path: str | Path) -> int:
    """
    Return FLEXPART's ``NXSHIFT`` for the files of *source*, from the first one at *path*.

    FLEXPART stops unless it is 0 on a grid that does not go round the
    earth. On a global grid it is 359 for ECMWF data, FLEXPART's own
    default, and 0 for GFS, which starts at 0° E.
    """
    if source != "era5":
        return 0
    di, ni = _first_message_keys(path, ("iDirectionIncrementInDegrees", "Ni"))
    return 359 if abs(di * ni - 360.0) < 1e-6 else 0


@functools.lru_cache(maxsize=16)
def _catalog(files: tuple[tuple[str, int, int], ...]) -> dict[dt.datetime, Path]:
    """Return the files by valid time; *files* are (path, size, mtime) so a changed file is read again."""
    by_time: dict[dt.datetime, Path] = {}
    for name, _, _ in files:
        if not holds_grib(name):
            continue
        valid = grib_valid_time(name)
        if valid in by_time:
            raise MeteorologyError(
                f"{by_time[valid].name} and {Path(name).name} are both for {valid}."
            )
        by_time[valid] = Path(name)
    return dict(sorted(by_time.items()))


def catalog(directory: str | Path, pattern: str = "*") -> dict[dt.datetime, Path]:
    """
    Return the GRIB files in *directory* that match *pattern*, by valid time.

    A file that holds no GRIB message, such as an index cfgrib wrote, is
    left out. Each file is read once per process, and again only if it
    changes.

    Raises
    ------
    MeteorologyError
        If two files have the same valid time.
    """
    paths = sorted(p for p in Path(directory).glob(pattern) if p.is_file())
    key = tuple((str(p), p.stat().st_size, p.stat().st_mtime_ns) for p in paths)
    return _catalog(key)


def files_for(
    available: dict[dt.datetime, Path], window: tuple[dt.datetime, dt.datetime]
) -> dict[dt.datetime, Path]:
    """
    Return the files a run over *window* reads: from the last at or before its start to the first at or after its end.

    FLEXPART interpolates in time between files, so it needs one at or
    beyond each end.

    Raises
    ------
    MeteorologyError
        If no file is at or before the start or at or after the end, or two
        files in between are further apart than the closest two files in
        the directory (a missing file).
    """
    start, end = window
    times = list(available)
    before = [t for t in times if t <= start]
    after = [t for t in times if t >= end]
    if not before or not after:
        span = f"{times[0]} to {times[-1]}" if times else "no files"
        raise MeteorologyError(
            f"The GRIB files ({span}) do not cover the run from {start} to {end}."
        )
    chosen = [t for t in times if before[-1] <= t <= after[0]]
    step = min((b - a for a, b in zip(times, times[1:], strict=False)), default=None)
    gaps = [b - a for a, b in zip(chosen, chosen[1:], strict=False)]
    if step is not None and gaps and max(gaps) > step:
        raise MeteorologyError(
            f"The GRIB files for the run from {start} to {end} have a gap of "
            f"{max(gaps)}, where the closest are {step} apart: a file is missing."
        )
    return {t: available[t] for t in chosen}


def open_era5(files: Iterable[str | os.PathLike[str]]) -> xr.Dataset:
    """
    Return flex_extract's ERA5 *files* as one Dataset in :func:`arlmet.open_dataset`'s layout.

    Each file is opened with cfgrib and the lot converted by
    :func:`arlmet.converters.from_flex_extract`, which puts the fields that
    flex_extract writes on two longitude conventions on one, reads its
    fluxes as the rates they are, and finds the friction velocity from the
    surface stress as FLEXPART does. The files hold no boundary layer
    height, so the Dataset has no ``PBLH``.

    Notes
    -----
    The whole grid is kept: flex_extract's files are already cropped to the
    domain they were retrieved for, and the converter reads every field into
    memory.

    Raises
    ------
    ImportError
        If cfgrib is not installed (the ``flexpart`` extra).
    ValueError
        If there are no files, or the converter refuses them (no model
        levels, no surface pressure, grids that differ).
    """
    try:
        import cfgrib
        from arlmet.converters import from_flex_extract
    except ImportError as err:
        raise ImportError(
            "Opening GRIB met for the particles needs cfgrib: "
            'pip install "runtraj[flexpart]"'
        ) from err
    datasets = [ds for path in files for ds in cfgrib.open_datasets(str(path))]
    if not datasets:
        raise ValueError("No GRIB files to open.")
    return from_flex_extract(datasets)


#: Why a ``flexpart`` block refuses GFS. FLEXPART 11 works out GFS's surface
#: heat flux and stress from the 2 m and 10 m values against its lowest
#: level, which GFS diagnoses from that same layer, so they come out near
#: zero: at a mountain site at midday, 0 W m-2 and 0.0001 N m-2 against
#: ERA5's -228 W m-2 and 0.40 N m-2. With no turbulence the particles
#: stayed at a median 8 m in a 1000 m mixed layer.
GFS_REFUSED = (
    "On current GFS pgrb2 files FLEXPART 11 derives the surface heat flux and "
    "stress near zero (the files hold no surface fluxes, so it derives them from "
    "the 2 m and 10 m values), so particles released near the ground stay near "
    "it. Use ERA5, as flex_extract writes it."
)


class FlexpartMetConfig(MetConfig):
    """
    The meteorology FLEXPART reads: a directory of GRIB files.

    FLEXPART reads each file as ``AVAILABLE`` lists it, by valid time; runtraj
    reads the valid time from each file's first message, so the names do
    not matter. Which weather model the files come from is read from the
    first file too (:meth:`source`): ERA5 as flex_extract writes it (``EA*``
    files on model levels) runs, and GFS is refused, because on current GFS
    ``pgrb2`` files FLEXPART 11 derives the surface heat flux and stress near
    zero, so particles released near the ground stay near it
    (:doc:`/guides/flexpart`).

    A string in ``config.yaml`` is the ``directory``: ``era5: /path/to/era5``.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    directory: Path = Field(
        ...,
        description=(
            "Directory of the GRIB files. A relative path starts from the "
            "project directory."
        ),
    )
    pattern: str = Field(
        "*",
        description=(
            "Glob that picks the GRIB files in ``directory``. A file that "
            "holds no GRIB message, such as an index cfgrib wrote, is left out."
        ),
    )

    _source: str | None = PrivateAttr(None)

    @model_validator(mode="before")
    @classmethod
    def _folder(cls, data: Any) -> Any:
        """Take a bare string or path as the directory."""
        if isinstance(data, str | Path):
            return {"directory": data}
        return data

    def _first_file(self) -> Path:
        """
        Return the first GRIB file that matches ``pattern`` in ``directory``.

        Raises
        ------
        FileNotFoundError
            If ``directory`` holds no GRIB file that matches ``pattern``.
        """
        files = sorted(
            p for p in Path(self.directory).glob(self.pattern) if p.is_file()
        )
        first = next((p for p in files if holds_grib(p)), None)
        if first is None:
            raise FileNotFoundError(
                f"No GRIB files match {self.pattern!r} in {self.directory}."
            )
        return first

    def source(self) -> str:
        """
        Return the weather model the files come from, ``era5``, read from the first file once, and kept.

        Raises
        ------
        FileNotFoundError
            If ``directory`` holds no GRIB file that matches ``pattern``.
        ValueError
            If the files are GFS (FLEXPART 11 derives its surface fluxes
            near zero), or are not ERA5.
        """
        if self._source is None:
            source = grib_source(self._first_file())
            if source == "gfs":
                raise ValueError(f"{self.directory} holds GFS. {GFS_REFUSED}")
            self._source = source
        return self._source

    def settings(self) -> dict[str, Any]:
        """
        Return what a run records of this met: its source and its grid.

        Both are read from the first GRIB file: the source by :meth:`source`,
        and the grid, such as ``0.5x0.5 deg, 720x361``, so ERA5 on two grids
        runs in different settings folders. Where the files are kept is not
        recorded.

        Raises
        ------
        FileNotFoundError
            If ``directory`` holds no GRIB file that matches ``pattern``.
        ValueError
            If the files are not ERA5 (:meth:`source`).
        """
        return {"source": self.source(), "grid": grib_grid(self._first_file())}

    def check(self, releases: pd.DataFrame, n_hours: int) -> pd.DataFrame:
        """
        Return what would stop FLEXPART from running on this met, found before any run.

        The read a run makes before it starts (:meth:`settings`), so only
        the first GRIB file is opened and nothing is run: ``directory``
        holds a GRIB file that matches ``pattern``, and the files are ERA5.
        Whether the files cover each release's run is not checked.

        Parameters
        ----------
        releases : pandas.DataFrame
            One row per release point. Not read: both findings are about the
            met itself.
        n_hours : int
            The length of the runs. Not read.

        Returns
        -------
        pandas.DataFrame
            ``check`` (``met_directory`` for a folder with no GRIB file,
            ``met_source`` for files FLEXPART does not run on here, such as
            GFS), ``release`` (always ``NA``), and ``message`` columns.
            Empty when the met can be read.
        """
        found = []
        try:
            self.settings()
        except FileNotFoundError as error:
            found.append(("met_directory", None, str(error)))
        except ValueError as error:
            found.append(("met_source", None, str(error)))
        return pd.DataFrame(found, columns=["check", "release", "message"])

    def open(
        self,
        files: Iterable[str | os.PathLike[str]],
        bounds: Bounds | None = None,
    ) -> xr.Dataset:
        """
        Return the GRIB *files* a run read as one Dataset in :func:`arlmet.open_dataset`'s layout.

        The met is read at the particles this way (:mod:`runtraj.sampling`).
        The files are ERA5, since this config refuses any other. ERA5 files,
        as flex_extract writes them, are converted with
        :func:`arlmet.converters.from_flex_extract`
        (:func:`~runtraj.models.flexpart.met.open_era5`); they are already
        cropped to their domain, so *bounds* is not used, and they hold no
        boundary layer height.
        """
        return open_era5(files)


__all__ = [
    "FlexpartMetConfig",
    "catalog",
    "files_for",
    "grib_grid",
    "grib_valid_time",
    "holds_grib",
    "nxshift",
    "open_era5",
]

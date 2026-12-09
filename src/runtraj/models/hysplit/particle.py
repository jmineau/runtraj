"""
Read the particle file ``hycs_std`` writes, and the checks of a run after it ends.

:func:`read_particle_dat` reads the particle file as a particle table, as
:func:`runtraj.models.hysplit.read_cdump` reads the concentration file and
:func:`runtraj.models.hysplit.read_tdump` the trajectory file.
:func:`check_release` and :func:`check_met_stop` fail a run that HYSPLIT
reported complete but that stopped short.
"""

import re
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np
import pandas as pd

from runtraj.exceptions import FailureReason, SimulationError
from runtraj.models.hysplit.config import PARTICLE_COLUMNS, HysplitConfig
from runtraj.models.hysplit.failures import PARTICLE_LIMIT_PHRASE
from runtraj.models.hysplit.releases import maxpar_for
from runtraj.releases.table import _EXACT_FLOATS

if TYPE_CHECKING:
    from arlmet import Grid


#: The name HYSPLIT gives the particle file it writes with ``ICHEM=8``.
PARTICLE_FILE = "PARTICLE_STILT.DAT"

#: HYSPLIT's own file of warnings, such as the met running out.
WARNING_FILE = "WARNING"

#: HYSPLIT's own file of progress and error messages.
MESSAGE_FILE = "MESSAGE"

#: The line ``MESSAGE`` holds for the run's internal levels, in the same form
#: from HYSPLIT 5.0.2 to 5.4.2: ``nlvl, aa, bb, cc``.
_INTERNAL_GRID_LINE = re.compile(
    r"Internal grid parameters \(nlvl,aa,bb,cc\):\s+(\d+)\s+(\S+)\s+(\S+)\s+(\S+)"
)


def read_internal_grid(workdir: str | Path) -> tuple[int, float, float, float] | None:
    r"""
    Return ``(nlvl, aa, bb, cc)``, the internal grid a run in *workdir* printed in ``MESSAGE``, or ``None``.

    Level ``k`` of ``nlvl`` is ``aa k**2 + bb k + cc`` meters above the
    ground. The grid depends on the HYSPLIT version for a model top below
    about 1.1 km, so the run's own is the one to sample the met on. ``None``
    when there is no ``MESSAGE`` or it has no such line.

    Examples
    --------
    >>> import tempfile
    >>> with tempfile.TemporaryDirectory() as tmp:
    ...     _ = (Path(tmp) / "MESSAGE").write_text(
    ...         " Internal grid parameters (nlvl,aa,bb,cc):  11  2.5  2.5  0.0\n"
    ...     )
    ...     read_internal_grid(tmp)
    (11, 2.5, 2.5, 0.0)
    """
    path = Path(workdir) / MESSAGE_FILE
    if not path.exists():
        return None
    found = _INTERNAL_GRID_LINE.search(
        path.read_text(encoding="utf-8", errors="replace")
    )
    if found is None:
        return None
    nlvl, aa, bb, cc = found.groups()
    return int(nlvl), float(aa), float(bb), float(cc)


#: The particle table's columns that HYSPLIT writes in minutes and
#: :func:`read_particle_dat` reads as seconds: ``age`` (HYSPLIT's ``time``)
#: and ``surface_layer_time`` (HYSPLIT's ``samt``).
MINUTE_COLUMNS = ("age", "surface_layer_time")

#: The number HYSPLIT writes in a column where the met files have no value,
#: which :func:`read_particle_dat` reads as ``NaN``, as FLEXPART's reader does.
NO_DATA = {
    "total_cloud_cover": -99.0,
    "low_cloud_cover": -99.0,
    "convection_limit_height": -999.0,
}


def read_particle_dat(path: str | Path, columns: Sequence[str]) -> pd.DataFrame:
    """
    Read HYSPLIT's particle file as a particle table.

    Each ``varsiwant`` code becomes its readable name, ``indx`` the
    particle table's ``particle`` and ``pres`` its ``pressure``
    (:data:`~runtraj.models.hysplit.config.PARTICLE_COLUMNS`). HYSPLIT writes ``time`` and ``samt`` in
    minutes; they are read as seconds (``MINUTE_COLUMNS``), the particle
    table's one time unit. The no-data value HYSPLIT writes where the met
    files have none (``NO_DATA``) is read as ``NaN``.

    Parameters
    ----------
    path : str or Path
        The file HYSPLIT wrote.
    columns : sequence of str
        Its columns, the ``varsiwant`` of the run, in order.

    Returns
    -------
    pandas.DataFrame
        One row per particle per output step, as HYSPLIT wrote them. The
        release heights are added after the run
        (:func:`runtraj.models.run_model`).

    Raises
    ------
    ValueError
        If the file has a different number of columns.
    """
    path = Path(path)
    names = [PARTICLE_COLUMNS[name] for name in columns]
    # pandas' C reader splits HYSPLIT's variable-width spacing and reads a
    # day's file three times faster than numpy.loadtxt, with the same values.
    # The first line is the release location, not a header.
    try:
        particles = pd.read_csv(
            path,
            sep=r"\s+",
            skiprows=1,
            header=None,
            dtype=np.float64,
            **_EXACT_FLOATS,
        )
    except pd.errors.EmptyDataError:
        return pd.DataFrame(columns=pd.Index(names))

    if particles.shape[1] != len(names):
        raise ValueError(
            f"{path.name} has {particles.shape[1]} columns, expected {len(names)} "
            f"from varsiwant={list(columns)!r}."
        )
    particles.columns = pd.Index(names)
    for name, value in NO_DATA.items():
        if name in particles.columns:
            particles[name] = particles[name].mask(particles[name] == value)
    for name in MINUTE_COLUMNS:
        if name in particles.columns:
            particles[name] *= 60.0
    return particles


def release_locations(locations: Sequence[tuple[float, float, float]]) -> int:
    """
    Return the number of horizontal locations among the release *locations*.

    HYSPLIT divides ``numpar`` among them. Two release locations at one
    latitude and longitude are one: HYSPLIT joins their heights into one
    line source.
    """
    return len({(lon, lat) for lon, lat, _ in locations})


def check_release(
    workdir: Path,
    locations: Sequence[tuple[float, float, float]],
    config: HysplitConfig,
) -> None:
    """
    Raise when HYSPLIT stopped releasing before every one of *locations* got its particles.

    HYSPLIT fills the locations in order and stops at ``MAXPAR``, writing
    ``exceeding puff limit`` to its ``WARNING`` file, so the last
    locations get fewer particles or none. From one location that is
    harmless (:data:`~runtraj.models.hysplit.failures.PARTICLE_LIMIT_PHRASE`).

    Raises
    ------
    SimulationError
        With ``reason`` ``PARTICLE_LIMIT``, when *locations* hold several
        horizontal locations and the ``WARNING`` file in *workdir* says
        HYSPLIT reached ``MAXPAR``.
    """
    count = release_locations(locations)
    warning = workdir / WARNING_FILE
    if count < 2 or not warning.exists():
        return
    if PARTICLE_LIMIT_PHRASE in warning.read_text(encoding="utf-8", errors="replace"):
        fix = (
            "Raise maxpar or leave it unset." if config.maxpar else "Set maxpar higher."
        )
        raise SimulationError(
            f"HYSPLIT stopped releasing at maxpar = {maxpar_for(config, count)} "
            f"before each of the {count} release locations got its share of "
            f"numpar = {config.numpar}. {fix}",
            reason=FailureReason.PARTICLE_LIMIT,
        )


#: How far inside the met's domain, in grid cells, a particle at the last time
#: step of a run that stopped early must be for :func:`check_met_stop` to fail
#: the run. Measured on HRRR (3 km), NAM (12 km) and NARR (32 km) grids and
#: crops of them: particles that left the domain ended 1 to 2 cells from its
#: edge, and in runs the met stopped on a domain a hundred cells across or
#: more, the particle furthest inside was 34 cells in or more.
MET_STOP_CELLS = 5


def cells_from_edge(lon: Any, lat: Any, grid: "Grid") -> np.ndarray:
    """
    Return how far each position is from the nearest side of the met grid, in grid cells.

    A global grid's columns wrap around in longitude, so it has no east or
    west side. A position outside the grid has a negative distance. The
    domain top is not an edge: HYSPLIT keeps particles from rising above it.

    Parameters
    ----------
    lon, lat : array-like
        Positions, in degrees.
    grid : arlmet.Grid
        The met's horizontal grid.

    Returns
    -------
    numpy.ndarray
        The distance of each position, in grid cells.
    """
    x, y = grid.fractional_indices(np.asarray(lon), np.asarray(lat))
    edges = [y, grid.ny - 1 - y]
    if not grid.wraps_lon:
        edges += [x, grid.nx - 1 - x]
    return np.minimum.reduce(edges)


def check_met_stop(particles: pd.DataFrame, n_hours: int, grid: "Grid") -> None:
    """
    Raise when a run stopped before ``n_hours`` with particles well inside the met's domain.

    Particles that leave the met's domain end at its edge, and a run whose
    particles all left early is complete. When the met runs out, HYSPLIT
    can stop every particle where it is, write no warning, and report a
    complete run. So a run that stopped before ``n_hours`` fails when any
    particle at its last time step is more than :data:`MET_STOP_CELLS`
    grid cells from every side of the met grid (:func:`cells_from_edge`).

    On a domain only a few dozen cells across, a met stop late in a run,
    when nearly every particle has already left, can pass as a domain exit.
    Little of such a run is lost.

    The particle table must hold a row for every time step (``outdt: 0``).
    With fewer rows, the last row of a particle that left can be far
    inside the domain. A table without the ``particle``, ``age``, ``lon``,
    and ``lat`` columns is not checked.

    Parameters
    ----------
    particles : pandas.DataFrame
        The particles of one run.
    n_hours : int
        The length of the run asked for, negative for a backward run.
    grid : arlmet.Grid
        The horizontal grid of the met the run read.

    Raises
    ------
    SimulationError
        With ``reason`` ``MET_COVERAGE``, when the particles stopped
        before ``n_hours`` and one at the last time step is more than
        :data:`MET_STOP_CELLS` grid cells inside the met grid.
    """
    if particles.empty or not {"particle", "age", "lon", "lat"} <= set(
        particles.columns
    ):
        return
    reach = particles["age"].abs()
    stop = reach.max()
    if stop >= abs(n_hours) * 3600:
        return
    last = particles[reach == stop]
    inside = cells_from_edge(last["lon"], last["lat"], grid).max()
    if inside > MET_STOP_CELLS:
        share = len(last) / particles["particle"].nunique()
        raise SimulationError(
            f"The particles stopped {stop / 3600:.1f} h into the {abs(n_hours)} h "
            f"run, up to {inside:.1f} grid cells inside the met's domain, not "
            f"at its edge: the met ran out ({share:.0%} of the particles were "
            "still in the air).",
            reason=FailureReason.MET_COVERAGE,
        )

"""
Met read at particle positions as HYSPLIT does: :func:`sample_met`.
"""

from __future__ import annotations

import os
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Literal

import numpy as np
import pandas as pd
import xarray as xr

from runtraj.sampling.field import _utc


def _check_z_top(particles: pd.DataFrame, z_top: float | None) -> None:
    """Refuse a *z_top* that is not positive, or below a particle, as one given in km would be."""
    if z_top is None:
        return
    if not z_top > 0:
        raise ValueError(f"z_top must be a positive height in meters; got {z_top:g}.")
    if "zagl" in particles.columns and len(particles):
        highest = float(np.nanmax(particles["zagl"].to_numpy(dtype=float)))
        if highest > z_top:
            raise ValueError(
                f"z_top is {z_top:g} m, below particles at up to {highest:g} m "
                "above ground. z_top is the top of the run's domain in meters."
            )


def _recorded_model(particles: pd.DataFrame, setting: str, old: str) -> str:
    """Return the transport model *particles* record (``attrs["transport_model"]``), which *setting*'s default follows; raise naming *old*, the way to the former default, when they record none."""
    name = particles.attrs.get("transport_model")
    if name is None:
        raise ValueError(
            "The particles do not record the transport model that made them "
            f"(particles.attrs['transport_model']), so {setting} has no default. "
            f"Give it: {old}."
        )
    return str(name)


def _default_z_top(particles: pd.DataFrame) -> float | None:
    """Return the *z_top* :func:`sample_met` takes by default: HYSPLIT's levels for HYSPLIT's particles, else the met's."""
    model = _recorded_model(
        particles,
        "z_top",
        "z_top=25000, the default before, or the run's z_top, for HYSPLIT's "
        "internal levels, or z_top=None for the met's own levels",
    )
    return _DEFAULT_Z_TOP if model == "hysplit" else None


def _recorded_internal_grid(
    particles: pd.DataFrame, z_top: float | None
) -> tuple[int, float, float, float] | None:
    """Return the internal grid the run of *particles* printed (``attrs["internal_grid"]``), or None when it has none or *z_top* is None (the met's own levels)."""
    return None if z_top is None else particles.attrs.get("internal_grid")


#: The ARL variables each particle column is computed from, by :func:`sample_met`.
#: ``PRES`` stands for the pressure: the met's ``PRES`` field where it has
#: one (:func:`_pressure_variable`).
_MET_VARIABLES: dict[str, tuple[str, ...]] = {
    "mixed_layer_height": ("PBLH",),
    "density": ("PRES", "TEMP", "SPHU"),
    "pressure": ("PRES",),
    "terrain_height": ("SHGT",),
}

#: The top of the domain of a HYSPLIT run that does not set one, in meters
#: (``HysplitConfig.z_top``, which a test keeps this equal to: this module does
#: not import HYSPLIT's package).
_DEFAULT_Z_TOP = 25000.0

#: Met to sample: the paths of ARL files (or one path), or one Dataset in
#: :func:`arlmet.open_dataset`'s layout, such as a converter's output.
Met = str | os.PathLike[str] | Iterable[str | os.PathLike[str]] | xr.Dataset


@contextmanager
def _opened(met: Met) -> Iterator[list[Any]]:
    """Yield *met* as :func:`arlmet.sample_points` reads it: the files opened (and closed afterwards), or the Dataset."""
    import arlmet

    if isinstance(met, xr.Dataset):
        yield [met]
        return
    if isinstance(met, (str, os.PathLike)):
        if Path(met).is_dir():
            raise ValueError(
                f"met is a folder, {met}. Give the met files a run read, such "
                "as particles_metadata(path).met_files."
            )
        met = [met]
    handles = [arlmet.File(path) for path in met]
    if not handles:
        raise ValueError("No met files were given.")
    try:
        yield handles
    finally:
        for handle in handles:
            handle.close()


def _met_times(sources: list[Any]) -> pd.DatetimeIndex:
    """Return the met times of the opened met, in order, in UTC without a time zone."""
    times: set[pd.Timestamp] = set()
    for source in sources:
        if isinstance(source, xr.Dataset):
            index = pd.DatetimeIndex(source.indexes["time"])
        else:
            index = pd.DatetimeIndex(source.times)
        times.update(_utc(index))
    return pd.DatetimeIndex(sorted(times))


def _header(source: Any) -> Any:
    """Return what holds the grid, source and vertical axis of opened met: the file, or a Dataset's ``arl`` accessor."""
    return source.arl if isinstance(source, xr.Dataset) else source


def _met_variables(sources: list[Any]) -> set[str]:
    """
    Return the names of the variables every source of the opened met holds.

    A variable that only some of the files hold cannot be sampled at every
    met time, so it counts as missing.
    """
    held: list[set[str]] = []
    for source in sources:
        if isinstance(source, xr.Dataset):
            held.append({str(name) for name in source.data_vars})
        else:
            held.append({record.variable for record in source.records})
    return set.intersection(*held)


def _pressure_variable(sources: list[Any], names: set[str]) -> str | None:
    """
    Return what to sample for the pressure: the met's ``PRES`` field, arlmet's ``"pressure"``, or ``None``.

    A file with ``PRES`` on its levels, such as HRRR's, gives the pressure
    HYSPLIT reads. A file on pressure levels (GFS) or hybrid levels (ERA5)
    has none: its pressure comes from its vertical axis, which arlmet's
    virtual ``"pressure"`` reads. Terrain-following levels and WRF's hybrid
    levels give no pressure without ``PRES``, so met with such a file and
    no ``PRES`` in every file has none (``None``).
    """
    import arlmet

    if "PRES" in names:
        return "PRES"
    for source in sources:
        axis = _header(source).vertical_axis
        if isinstance(axis, arlmet.TerrainAxis | arlmet.WrfAxis):
            return None
    return "pressure"


def sample_met(
    particles: pd.DataFrame,
    met: Met,
    columns: Iterable[str] = (
        "mixed_layer_height",
        "density",
        "pressure",
        "terrain_height",
    ),
    *,
    z_top: float | Literal["auto"] | None = "auto",
) -> pd.DataFrame:
    """
    Return the particles with met columns sampled at each particle's position.

    A transport model that writes only positions can get the columns
    HYSPLIT writes from the met this way. Each row is sampled at its
    ``lon``, ``lat``, ``zagl``, and ``time``: bilinear across the met's
    grid and linear in height between the internal levels of a HYSPLIT run
    with the top *z_top* (:func:`arlmet.sample_points`), then linear in time
    between the two met times around the particle's, as HYSPLIT does. The
    internal levels are the ones the run printed in its ``MESSAGE`` file when
    *particles* record them (``particles.attrs["internal_grid"]``, as the
    particles of a HYSPLIT run do, whatever its version); without them they
    are the ones HYSPLIT 5.4.0 and later pick for *z_top*, and earlier
    versions pick a different grid for a *z_top* below about 1.1 km. Each
    column comes from these ARL variables:

    - ``mixed_layer_height`` is ``PBLH``, the met model's boundary-layer height, in m
      above ground.
    - ``density`` is 100 ``PRES`` / (R ``TEMP`` (1 + 0.61 ``SPHU``)), the
      density of moist air in kg m⁻³, with R = 287.04 J kg⁻¹ K⁻¹. Met
      without ``SPHU`` gives the density of dry air, up to about 1 %
      higher, as :func:`calc_pbl_height` uses.
    - ``pressure`` is ``PRES``, the pressure, in hPa. Met without a ``PRES``
      field, such as GFS on pressure levels or ERA5 on model levels, gives
      the pressure of its vertical axis instead.
    - ``terrain_height`` is ``SHGT``, the terrain height, in m above sea level.

    ``pressure`` and ``density`` follow what HYSPLIT reads, to the differences
    under Notes. The moist ``density`` is what HYSPLIT 5.3.0 and later write as
    ``density``; before, HYSPLIT writes the density of the dry air. ``mixed_layer_height`` is the met's. HYSPLIT's own ``mixed_layer_height`` is the met's
    ``PBLH`` (at least ``kmix0``) only when HYSPLIT runs with ``kmixd: 0``;
    with HYSPLIT's default, ``kmixd: 3``, it finds the mixed layer from the
    profile, as :func:`calc_pbl_height` does.

    Parameters
    ----------
    particles : pandas.DataFrame
        A particle table with ``lon``, ``lat``, ``zagl``, and ``time``
        (UTC; a time with a time zone is converted to UTC).
        ``sim.particles`` has ``time``. For a table a transport model
        returned, add it: the release time plus ``age`` seconds.
    met : path-like, iterable of path-like, or xarray.Dataset
        ARL met files that cover the particles' times, such as the files the
        run read (``met_files`` of :class:`runtraj.models.ModelRun` or of
        :func:`runtraj.particles.particles_metadata`), or met in another
        format as one Dataset in :func:`arlmet.open_dataset`'s layout
        (:meth:`runtraj.models.MetConfig.open`, or an arlmet converter's output).
    columns : iterable of str, default ("mixed_layer_height", "density", "pressure", "terrain_height")
        The columns to add.
    z_top : float, None or "auto", default "auto"
        The top of the run's domain in meters (``z_top`` of
        :class:`runtraj.models.hysplit.HysplitConfig`), since HYSPLIT's
        internal levels depend on it. A stored run records it:
        ``particles_metadata(path).settings["z_top"]``. ``None`` reads the
        met's own levels, for a transport model that is not HYSPLIT (a recorded
        internal grid is then not used); a row below their lowest or above
        their top is then NaN. ``"auto"`` follows the transport model the
        particles record (``particles.attrs["transport_model"]``, as a run's
        and a particle file's do): HYSPLIT's internal levels, for 25000 m when
        they record no internal grid, for HYSPLIT's particles, and the met's
        own levels for another model's. Particles that record no model need
        *z_top* given.

    Returns
    -------
    pandas.DataFrame
        A copy of *particles* with the columns added. A row off the met's
        grid is NaN.

    Raises
    ------
    ValueError
        If a column is not one of the four or is in *particles* already
        (drop it first), *particles* has no ``time`` column, a row is outside
        the files' times, *z_top* is not positive or is below a particle, or
        *z_top* is ``"auto"`` and the particles record no transport model.
    KeyError
        If the met lacks a variable a column needs.

    Notes
    -----
    On two 6-hour HRRR runs from Salt Lake City, one in winter and one in
    summer, the sampled columns differ from the ones HYSPLIT wrote by:

    - ``terrain_height``: a few meters, since HYSPLIT reads the terrain where the
      particle was before its turbulent step.
    - ``mixed_layer_height``: a median of 16 to 30 m, against a HYSPLIT run with ``kmixd: 0``
      floored at ``kmix0``. HYSPLIT reads the nearest grid point's ``PBLH``;
      this function interpolates it.
    - ``pressure``: a median of 0.02 hPa, 0.23 to 0.30 hPa at the 95th
      percentile, and 1.4 to 4.6 hPa at worst.
    - ``density``: 0.17 to 0.57 % higher, more in moister air.

    Examples
    --------
    >>> meta = runtraj.particles.particles_metadata(
    ...     sim.path("particles")
    ... )  # doctest: +SKIP
    >>> hysplit = sim.particles  # doctest: +SKIP
    >>> sampled = runtraj.sampling.sample_met(  # doctest: +SKIP
    ...     hysplit.drop(columns="pressure"),
    ...     meta.met_files,
    ...     columns=["pressure"],
    ...     z_top=meta.settings["z_top"],
    ... )
    >>> (sampled["pressure"] - hysplit["pressure"]).describe()  # doctest: +SKIP
    """
    import arlmet
    from arlmet.vertical import R_D

    columns = list(dict.fromkeys(columns))
    unknown = [c for c in columns if c not in _MET_VARIABLES]
    if unknown:
        raise ValueError(
            f"sample_met cannot sample {unknown}; it samples {list(_MET_VARIABLES)}."
        )
    if z_top == "auto":
        z_top = _default_z_top(particles)
    _check_z_top(particles, z_top)
    internal_grid = _recorded_internal_grid(particles, z_top)
    present = [c for c in columns if c in particles.columns]
    if present:
        raise ValueError(
            f"The particles already have {present}. Drop them first to sample them."
        )
    if "time" not in particles.columns:
        raise ValueError(
            "sample_met needs a 'time' column: the release time plus 'age' seconds."
        )
    variables = list(dict.fromkeys(v for c in columns for v in _MET_VARIABLES[c]))

    with _opened(met) as sources:
        available = _met_variables(sources)
        if "SPHU" not in available:
            variables = [v for v in variables if v != "SPHU"]
        pressure = _pressure_variable(sources, available)
        missing = set(variables) - available - {"PRES"}
        if "PRES" in variables and pressure is None:
            missing.add("PRES")
        if missing:
            raise KeyError(
                f"sample_met needs the met variables {sorted(missing)}, which the "
                "met lacks."
            )
        # PRES is sampled as the pressure the met has (checked just above).
        names = [(pressure or v) if v == "PRES" else v for v in variables]
        met_times = _met_times(sources)
        times = _utc(pd.DatetimeIndex(particles["time"]))
        before, after, weight = _bracket(met_times, times)
        # Each row is sampled at the met time before it and, unless it is on
        # a met time, at the one after. One call samples both.
        later = weight > 0
        position = particles[["lon", "lat", "zagl"]].to_numpy(dtype=float)
        points = pd.DataFrame(
            np.concatenate([position, position[later]]), columns=["lon", "lat", "z"]
        )
        points["time"] = np.concatenate([before, after[later]])
        sampled = arlmet.sample_points(
            sources,
            points,
            names,
            z_kind="agl",
            model_top=z_top,
            file_levels=z_top is None,
            internal_grid=internal_grid,
        )

    n = len(particles)
    w = weight[later]
    values_at: dict[str, np.ndarray] = {}
    for variable, name in zip(variables, names, strict=True):
        values = sampled[name].to_numpy(dtype=float)
        at_rows = values[:n].copy()
        at_rows[later] = (1.0 - w) * at_rows[later] + w * values[n:]
        values_at[variable] = at_rows

    out = particles.copy()
    for column in columns:
        if column == "density":
            sphu = values_at.get("SPHU", 0.0)
            virtual_temperature = values_at["TEMP"] * (1.0 + 0.61 * sphu)
            out[column] = 100.0 * values_at["PRES"] / (R_D * virtual_temperature)
        else:
            out[column] = values_at[_MET_VARIABLES[column][0]]
    return out


def _bracket(
    met_times: pd.DatetimeIndex, times: pd.DatetimeIndex
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """
    Return the met times before and after each time, and the weight of the one after.

    A time on a met time has that time for both, and weight 0.
    """
    if len(met_times) == 0:
        raise ValueError("The met files hold no time steps.")
    # In nanoseconds both: a particle's time need not be a whole microsecond.
    met_times = met_times.as_unit("ns")
    times = pd.DatetimeIndex(times).as_unit("ns")
    after = met_times.searchsorted(times, side="left")
    outside = (after == len(met_times)) | np.asarray(times < met_times[0])
    if outside.any():
        raise ValueError(
            f"{int(outside.sum())} particle rows are outside the met files' times "
            f"({met_times[0]} to {met_times[-1]}): {times[outside].min()} "
            f"to {times[outside].max()}."
        )
    t1 = met_times[after]
    exact = np.asarray(t1 == times)
    t0 = met_times[np.where(exact, after, after - 1)]
    elapsed = (times - t0).to_numpy()
    span = np.where(exact, np.timedelta64(1, "s"), (t1 - t0).to_numpy())
    weight = np.where(exact, 0.0, elapsed / span)
    return t0.to_numpy(), t1.to_numpy(), weight.astype(float)

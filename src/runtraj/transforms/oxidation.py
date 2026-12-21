"""
The oxidation transform: weigh each row by the tracer that survives a reaction with an oxidant such as OH.
"""

from __future__ import annotations

import functools
import os
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

import numpy as np
import pandas as pd
import xarray as xr
from pydantic import BaseModel, ConfigDict, Field, field_validator

from runtraj._time import naive_utc
from runtraj.sampling import sample_field, vertical_dim
from runtraj.transforms._common import weigh
from runtraj.transforms.lifetime import survival

if TYPE_CHECKING:
    from runtraj.releases import Release


# Units a CF file gives a vertical coordinate, by the particle column it can
# be matched to: that column's unit, and each CF unit as a multiple of it.
_LEVEL_UNITS: dict[str, tuple[str, dict[str, float]]] = {
    "pressure": (
        "hPa",
        {
            **dict.fromkeys(("pa", "pascal", "pascals"), 0.01),
            **dict.fromkeys(("hpa", "hectopascal", "hectopascals"), 1.0),
            **dict.fromkeys(("mb", "mbar", "mbars", "millibar", "millibars"), 1.0),
            **dict.fromkeys(("kpa", "kilopascal", "kilopascals"), 10.0),
            "bar": 1000.0,
        },
    ),
    "zagl": (
        "m",
        {
            **dict.fromkeys(("m", "meter", "meters", "metre", "metres"), 1.0),
            **dict.fromkeys(
                ("km", "kilometer", "kilometers", "kilometre", "kilometres"), 1000.0
            ),
        },
    ),
}


def _level_scale(field: xr.DataArray, dim: str, coordinate: str) -> float:
    """
    Return what multiplies a particle's *coordinate* to give it in the units of the field's levels.

    ``pressure`` is in hPa and ``zagl`` in m. A level coordinate without a
    ``units`` attribute, or a *coordinate* of another column, is taken to
    be in the particles' units already (1). Units that cannot be matched
    to the particles' raise ``ValueError``.
    """
    if coordinate not in _LEVEL_UNITS or "units" not in field[dim].attrs:
        return 1.0
    unit, factors = _LEVEL_UNITS[coordinate]
    units = str(field[dim].attrs["units"])
    in_unit = factors.get(units.strip().lower())
    if in_unit is None:
        raise ValueError(
            f"The oxidant field's {dim!r} levels are in {units!r}, which cannot "
            f"be matched to the particles' {coordinate!r} column ({unit}). Give "
            f"the levels in {unit} or an equivalent unit, as the units "
            "attribute of the coordinate."
        )
    return 1.0 / in_unit


def _time_index(field: xr.DataArray) -> pd.DatetimeIndex:
    """Return the field's times, refusing a calendar that is not the standard one."""
    index = field.indexes["time"]
    if not isinstance(index, pd.DatetimeIndex):
        raise ValueError(
            f"The oxidant field's times are {type(index).__name__} values (a "
            "calendar such as noleap or 360_day), which cannot be compared with "
            "the particles' times. Convert the field first: "
            'field.convert_calendar("standard", align_on="date").'
        )
    return index


def _check_times(field: xr.DataArray, times: np.ndarray) -> None:
    """
    Refuse particle times more than a step outside the field's times.

    The field is matched to the nearest time, so a time outside its span
    would take the first or last step: December for every row of a monthly
    climatology labeled with another year.
    """
    index = _time_index(field)
    if len(index) < 2:
        return
    stamps = naive_utc(times)
    ordered = index.sort_values()
    first, last = ordered[0], ordered[-1]
    outside = (stamps < first - (ordered[1] - first)) | (
        stamps > last + (last - ordered[-2])
    )
    if outside.any():
        raise ValueError(
            f"The oxidant field's times run from {first} to {last}, but "
            f"{int(outside.sum())} of the particles' times, from {stamps.min()} "
            f"to {stamps.max()}, are more than a step outside them, and would "
            "take the field's first or last step. Give the field the dates of "
            "the run: relabel a climatology's times with them."
        )


def _temperature(particles: pd.DataFrame) -> np.ndarray:
    """Return the air temperature at each row, in K: ``temperature``, else from ``pressure`` and ``density``."""
    if "temperature" in particles.columns:
        return particles["temperature"].to_numpy(dtype=float)
    if {"pressure", "density"} <= set(particles.columns):
        from arlmet.vertical import R_D

        pres = particles["pressure"].to_numpy(dtype=float) * 100.0
        return pres / (particles["density"].to_numpy(dtype=float) * R_D)
    raise ValueError(
        "Particle DataFrame has neither 'temperature' nor 'pressure' and 'density', one of "
        "which oxidation needs for the temperature."
    )


@functools.lru_cache(maxsize=4)
def _read_field(path: str, variable: str | None, mtime: float) -> xr.DataArray:
    """Read an oxidant field into memory; *mtime* makes a changed file read again."""
    with xr.open_dataset(path) as dataset:
        if variable is None:
            names = list(dataset.data_vars)
            if len(names) != 1:
                raise ValueError(
                    f"oxidant file {path!r} has {len(names)} variables "
                    f"({names}); name one as variable."
                )
            variable = str(names[0])
        if variable not in dataset.data_vars:
            raise ValueError(
                f"oxidant file {path!r} has no variable {variable!r}; it has "
                f"{list(dataset.data_vars)}."
            )
        return dataset[variable].load()


class Oxidation(BaseModel):
    r"""
    Transform that weighs each row by the tracer that survives a reaction with an oxidant.

    Use it for a species lost mainly to one reaction whose rate you know,
    such as CO, ethane, or methane with OH. The rate at each row is
    ``k(T) [X]``, with the rate constant ``k = a exp(-e_over_r / T)`` and
    the oxidant's number density ``[X]``, and each row's ``weight`` is
    multiplied by :func:`survival` of it. Give ``[X]`` as a constant or as a
    gridded field in a netCDF file, sampled at each row's longitude,
    latitude, time and ``coordinate``.

    The loss must not depend on the tracer itself. Methane's lifetime
    against OH is about nine years, so over a few days of trajectory it
    changes a weight by less than 0.1 %; the transform matters for shorter
    lived species and long trajectories.

    Notes
    -----
    The temperature is the particles' ``temperature`` column when they have it.
    Otherwise it is :math:`p / (\rho R_d)` from ``pressure`` and ``density``, which
    are in HYSPLIT's default ``varsiwant``, so particles already run need no
    rerun. From HYSPLIT 5.3.0 ``density`` is the density of the moist air, so
    this is the virtual temperature, above the air temperature by about
    :math:`0.6 \, q T`, and the same as ``temz`` (the ``temperature``
    column): adding ``temz`` to HYSPLIT's ``varsiwant`` changes nothing.
    Before 5.3.0 ``density`` is the density of the dry air alone,
    :math:`(p - e) / (R_d T)`, so this is :math:`T p / (p - e)`, above the air
    temperature by about :math:`1.6 \, q T`, and ``temz`` is the air
    temperature: on a HYSPLIT run from Salt Lake City in January (HRRR,
    72,000 rows) it was 0.5 to 0.9 K above ``temz`` (5th to 95th
    percentile), about 2 % in a rate with ``e_over_r`` of 1775 K. Add
    ``temz`` to such a run's HYSPLIT ``varsiwant`` when that matters.

    A field with a ``time`` dimension is matched to each row's nearest
    time, so a climatology must carry the dates of the run: a row more than
    one step before the field's first time or after its last is an error,
    not a match to the end step.

    The field's levels are read in their own units. A vertical coordinate
    whose ``units`` attribute is Pa, hPa, mb or the like is converted to the
    particles' ``pressure`` (hPa), and one in m or km to ``zagl`` (m). Levels in
    other units are an error, since they cannot be matched to the particles'
    column. Levels with no ``units`` attribute are taken to be in the
    particles' units already, hPa for ``pressure``.

    Examples
    --------
    Methane and OH at a constant number density, with JPL's rate constant:

    >>> import pandas as pd
    >>> from runtraj.transforms import Oxidation
    >>> p = pd.DataFrame(
    ...     {
    ...         "particle": [1, 1],
    ...         "age": [-86400.0, -172800.0],
    ...         "lon": [-112.0, -113.0],
    ...         "lat": [40.0, 40.0],
    ...         "temperature": [280.0, 280.0],
    ...     }
    ... )
    >>> ch4 = Oxidation(a=2.45e-12, e_over_r=1775, oxidant=1e6)
    >>> ch4.apply(p)["weight"].round(5).tolist()
    [0.99963, 0.99925]
    """

    model_config = ConfigDict(frozen=True)

    kind: Literal["oxidation"] = "oxidation"
    a: float = Field(
        gt=0,
        description=(
            "Pre-exponential factor of the rate constant, in cm³ molecule⁻¹ "
            "s⁻¹ (the A of the JPL and IUPAC tables)."
        ),
    )
    e_over_r: float = Field(
        0.0,
        description=(
            "Activation temperature of the rate constant, in K (the E/R of "
            "the JPL and IUPAC tables). 0 for a rate that does not depend on "
            "temperature."
        ),
    )
    oxidant: float | str = Field(
        description=(
            "The oxidant's number density, in molecules cm⁻³: a constant, or "
            "a netCDF file of a field on a regular ``lat``/``lon`` grid with "
            "an optional vertical dimension and ``time`` (on the standard "
            "calendar, not ``noleap`` or ``360_day``). A relative path is "
            "relative to the project root."
        ),
    )
    variable: str | None = Field(
        None,
        description=(
            "Variable of the oxidant file to read. Unset reads the file's "
            "only variable."
        ),
    )
    coordinate: str = Field(
        "pressure",
        description=(
            "Particle column matched to the field's vertical dimension: "
            "``pressure`` (hPa) by default, or ``zagl`` (m above ground). The "
            "field's levels may be in any equivalent unit, named by their "
            "``units`` attribute; without one they must be in the column's."
        ),
    )

    @field_validator("oxidant", mode="before")
    @classmethod
    def _number_or_file(cls, value: Any) -> Any:
        """Read a number written as text, such as YAML's ``1e6``, as a number."""
        if isinstance(value, str):
            try:
                value = float(value)
            except ValueError:
                if not value.strip():
                    raise ValueError(
                        "oxidant must be a number or a file name."
                    ) from None
                return value
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            if value < 0:
                raise ValueError("oxidant must be zero or positive.")
            return float(value)
        return value

    def _path(self, directory: str | Path | None) -> str:
        """Return the oxidant file's path; a relative one starts from *directory*."""
        assert isinstance(self.oxidant, str)
        path = Path(self.oxidant)
        if directory is not None and not path.is_absolute():
            path = Path(directory) / path
        return str(path)

    def field(self, directory: str | Path | None = None) -> xr.DataArray:
        """
        Return the oxidant field, read from its file.

        The file is read into memory once per process and again only when it
        changes. A relative ``oxidant`` path starts from *directory*.

        Raises
        ------
        ValueError
            If ``oxidant`` is a constant, or the file has no such variable.
        FileNotFoundError
            If the file does not exist.
        """
        if not isinstance(self.oxidant, str):
            raise ValueError("oxidation's oxidant is a constant, not a file.")
        path = self._path(directory)
        return _read_field(path, self.variable, os.stat(path).st_mtime)

    def rate(
        self, particles: pd.DataFrame, directory: str | Path | None = None
    ) -> np.ndarray:
        """
        Return the loss rate at each row, in s⁻¹.

        A row outside the oxidant field, or in a missing cell, has no loss.
        A relative ``oxidant`` path starts from *directory*.

        Raises
        ------
        ValueError
            If the field's levels are in units that cannot be matched to
            ``coordinate``, the field's times are not on the standard calendar
            (``noleap``, ``360_day``), or a row's time is more than a step
            outside the field's times.
        """
        temperature = _temperature(particles)
        k = self.a * np.exp(-self.e_over_r / temperature)
        if not isinstance(self.oxidant, str):
            return k * self.oxidant
        field = self.field(directory)
        z = None
        if (zdim := vertical_dim(field)) is not None:
            if self.coordinate not in particles.columns:
                raise ValueError(
                    f"Particle DataFrame has no {self.coordinate!r} column, "
                    "which oxidation matches to the field's vertical dimension."
                )
            scale = _level_scale(field, zdim, self.coordinate)
            z = particles[self.coordinate].to_numpy(dtype=float) * scale
        times = None
        if "time" in field.dims:
            if "time" not in particles.columns:
                raise ValueError(
                    "The oxidant field varies in time but the particles have "
                    "no 'time' column."
                )
            times = particles["time"].to_numpy()
            if times.dtype.kind not in "biufc":  # sample_field refuses numbers
                _check_times(field, times)
        number_density = sample_field(
            field,
            particles["lon"].to_numpy(dtype=float),
            particles["lat"].to_numpy(dtype=float),
            z=z,
            times=times,
            fill_value=0.0,
        )
        return k * number_density

    def check(
        self, releases: Sequence[str], directory: str | Path | None = None
    ) -> list[tuple[str, str | None, str]]:
        """
        Return what is wrong with the oxidant file, for a stage's check to report.

        Each finding is ``(check, None, message)``: the file does not exist,
        cannot be read, has no such variable, has times that are not on the
        standard calendar, or has levels in units that cannot be matched to
        ``coordinate`` (``oxidant_file``). A
        constant oxidant has nothing to check. A relative ``oxidant`` path
        starts from *directory*.
        """
        if not isinstance(self.oxidant, str):
            return []
        try:
            field = self.field(directory)
            if (zdim := vertical_dim(field)) is not None:
                _level_scale(field, zdim, self.coordinate)
            if "time" in field.dims:
                _time_index(field)
        except FileNotFoundError as error:
            return [
                (
                    "oxidant_file",
                    None,
                    f"oxidant {self.oxidant!r} does not exist: {error.filename}",
                )
            ]
        except (OSError, ValueError) as error:
            return [("oxidant_file", None, str(error))]
        return []

    def apply(
        self,
        particles: pd.DataFrame,
        release: Release | None = None,
        directory: str | Path | None = None,
    ) -> pd.DataFrame:
        """Return the particles with ``weight`` scaled by the surviving fraction."""
        fraction = survival(particles, self.rate(particles, directory))
        return weigh(particles, fraction.to_numpy())

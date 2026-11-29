"""
Boxes and axes: a longitude/latitude box, axis names and attributes, distances.

:class:`Bounds` is a longitude/latitude box, such as the crop box of a met
or the domain whose edge :meth:`~runtraj.particles.ParticlesAccessor.grid_exits`
finds. This module does not need shapely, so any part of runtraj can use it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Self

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, model_validator

if TYPE_CHECKING:
    from collections.abc import Sequence

    import xarray as xr
    from numpy.typing import ArrayLike

# ---------------------------------------------------------------------------
# CF attributes
# ---------------------------------------------------------------------------


def cf_axis_attrs(dim: str) -> dict[str, str]:
    """
    Return the CF attributes for one coordinate axis: ``lon``, ``lat``, ``x`` or ``y``.

    Arrays on a raster use this, so their axes carry the same attributes
    wherever they are made.
    """
    return {
        "lon": {
            "standard_name": "longitude",
            "long_name": "longitude",
            "units": "degrees_east",
            "axis": "X",
        },
        "lat": {
            "standard_name": "latitude",
            "long_name": "latitude",
            "units": "degrees_north",
            "axis": "Y",
        },
        "x": {
            "standard_name": "projection_x_coordinate",
            "long_name": "x coordinate of projection",
            "units": "m",
            "axis": "X",
        },
        "y": {
            "standard_name": "projection_y_coordinate",
            "long_name": "y coordinate of projection",
            "units": "m",
            "axis": "Y",
        },
    }[dim]


_HORIZONTAL_DIMS = (("lat", "lon"), ("y", "x"))


def horizontal_dims(data: xr.DataArray) -> tuple[str, str]:
    """
    Return the names of the horizontal dimensions, ``(y_dim, x_dim)``.

    Raises
    ------
    ValueError
        If *data* has neither ``lat``/``lon`` nor ``y``/``x`` dimensions.
    """
    for y_dim, x_dim in _HORIZONTAL_DIMS:
        if y_dim in data.dims and x_dim in data.dims:
            return y_dim, x_dim
    raise ValueError(
        f"Expected 'lat'/'lon' or 'y'/'x' dimensions; got {tuple(data.dims)}."
    )


# ---------------------------------------------------------------------------
# Bounds
# ---------------------------------------------------------------------------


class Bounds(BaseModel):
    """
    Longitude/latitude bounding box, in degrees.

    The edges are finite numbers, and ``-90 <= ymin < ymax <= 90``.
    Longitudes count modulo 360 (:meth:`contains`), so ``xmin`` east of
    ``xmax`` is a box across the dateline. Such a box is refused when it
    would be more than 180 degrees wide, as when the edges were swapped
    (``xmin=-109, xmax=-114``); write a wider one with ``xmax`` past 180.

    A ``bbox`` is the same box as a tuple, ``(west, south, east, north)``,
    the order the other packages use for any crop (:meth:`from_bbox`). It is
    not the order of a map's ``extent``, ``(west, east, south, north)``.
    A ``bbox`` is also accepted wherever a ``Bounds`` is taken as an
    argument or a config field (``subgrid_bounds``).

    Examples
    --------
    >>> import runtraj
    >>> runtraj.Bounds.from_bbox((-114, 37, -109, 42))
    Bounds(xmin=-114.0, xmax=-109.0, ymin=37.0, ymax=42.0)
    """

    model_config = ConfigDict(frozen=True)

    xmin: float = Field(..., description="Western edge, in degrees longitude.")
    xmax: float = Field(..., description="Eastern edge, in degrees longitude.")
    ymin: float = Field(..., description="Southern edge, in degrees latitude.")
    ymax: float = Field(..., description="Northern edge, in degrees latitude.")

    @model_validator(mode="before")
    @classmethod
    def _read_bbox(cls, value: object) -> object:
        """Read a four-item tuple or list as a ``bbox``: ``(west, south, east, north)``."""
        if not isinstance(value, tuple | list):
            return value
        if len(value) != 4:
            raise ValueError(
                "A bbox is four numbers, (west, south, east, north); "
                f"got {len(value)}: {tuple(value)}."
            )
        west, south, east, north = value
        return {"xmin": west, "xmax": east, "ymin": south, "ymax": north}

    @classmethod
    def from_bbox(cls, bbox: Sequence[float]) -> Self:
        """
        Return the box of a ``bbox``, ``(west, south, east, north)`` in degrees.

        This is the order of shapely's ``bounds``, and of the ``bbox`` argument
        of the other packages. It is not the order of a map's ``extent``,
        ``(west, east, south, north)``. The box is checked as ``Bounds(...)``
        checks its edges.

        Parameters
        ----------
        bbox : sequence of float
            ``(west, south, east, north)``: ``(xmin, ymin, xmax, ymax)``.

        Examples
        --------
        >>> import runtraj
        >>> utah = runtraj.Bounds.from_bbox((-114, 37, -109, 42))
        >>> utah == runtraj.Bounds(xmin=-114, xmax=-109, ymin=37, ymax=42)
        True
        """
        return cls.model_validate(tuple(bbox))

    @model_validator(mode="after")
    def _on_the_globe(self) -> Self:
        """Refuse an edge that is not a finite number, and latitudes off the globe or out of order, which no point is inside."""
        edges = {
            "xmin": self.xmin,
            "xmax": self.xmax,
            "ymin": self.ymin,
            "ymax": self.ymax,
        }
        if not np.isfinite(list(edges.values())).all():
            got = ", ".join(f"{name}={value:g}" for name, value in edges.items())
            raise ValueError(f"Bounds need four finite numbers; got {got}.")
        if not -90.0 <= self.ymin < self.ymax <= 90.0:
            raise ValueError(
                f"Bounds need -90 <= ymin < ymax <= 90 degrees latitude; got "
                f"ymin={self.ymin:g}, ymax={self.ymax:g}."
            )
        width = (self.xmax - self.xmin) % 360.0
        if self.xmin > self.xmax and width > 180.0:
            raise ValueError(
                f"Bounds xmin={self.xmin:g} is east of xmax={self.xmax:g}, which "
                f"makes a box across the dateline {width:g} degrees wide. Were "
                "the edges swapped? For a box that wide, write xmax past 180 "
                f"(xmax={self.xmax + 360:g})."
            )
        return self

    def contains(self, longitude: ArrayLike, latitude: ArrayLike) -> np.ndarray:
        """
        Return whether each point is in the box, counting longitudes modulo 360.

        A longitude is in the box when, counted east from ``xmin``, it is
        within the box's width, so a box may cross the dateline (``xmin=170``,
        ``xmax=-170``) or reach past 180 (``xmax=190``), and ``-175`` and
        ``185`` are the same meridian. A box 360 degrees wide or more holds
        every longitude. Points on an edge are inside; the longitude edges
        allow ``1e-9`` degree for rounding, since a sum such as
        ``184.7 + 175.3`` need not give exactly 360. A point with a
        missing coordinate is not in the box.

        Parameters
        ----------
        longitude, latitude : array_like of float
            Degrees. Scalars or arrays, broadcast against each other.

        Returns
        -------
        numpy.ndarray of bool
            One value per point (a 0-d array for scalars).

        Examples
        --------
        >>> import runtraj
        >>> utah = runtraj.Bounds(xmin=-114, xmax=-109, ymin=37, ymax=42)
        >>> bool(utah.contains(-111.9, 40.8))
        True
        >>> bool(utah.contains(-111.9, 45.0))
        False

        A box may cross the dateline, and ``-175`` and ``185`` are one meridian:

        >>> pacific = runtraj.Bounds(xmin=170, xmax=-170, ymin=-10, ymax=10)
        >>> pacific.contains([175, -175, 185, 0], 0).tolist()
        [True, True, True, False]
        """
        lon = np.asarray(longitude, dtype=float)
        lat = np.asarray(latitude, dtype=float)
        in_latitude = (lat >= self.ymin) & (lat <= self.ymax)
        if self.xmax - self.xmin >= 360.0:
            in_longitude = ~np.isnan(lon)
        else:
            tolerance = 1e-9
            width = (self.xmax - self.xmin) % 360.0
            from_west = (lon - self.xmin) % 360.0
            in_longitude = (from_west <= width + tolerance) | (
                from_west >= 360.0 - tolerance
            )
        return np.asarray(in_longitude & in_latitude)


def haversine_km(
    lon1: np.ndarray | float,
    lat1: np.ndarray | float,
    lon2: np.ndarray | float,
    lat2: np.ndarray | float,
) -> np.ndarray:
    """Return the great-circle distance in km, broadcasting over the inputs."""
    d_lat = np.radians(lat2 - lat1)
    d_lon = np.radians(lon2 - lon1)
    a = (
        np.sin(d_lat / 2) ** 2
        + np.cos(np.radians(lat1)) * np.cos(np.radians(lat2)) * np.sin(d_lon / 2) ** 2
    )
    return 6371.0 * 2 * np.arcsin(np.sqrt(a))


__all__ = [
    "Bounds",
    "cf_axis_attrs",
    "haversine_km",
    "horizontal_dims",
]

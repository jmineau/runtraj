"""
The records of a HYSPLIT concentration run: its pollutants, the conversions between them, and its grids.

:class:`~runtraj.models.hysplit.HysplitConfig` holds them in its
``pollutants``, ``conversions`` and ``grids`` (``mode: concentration``).
"""

from __future__ import annotations

from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

#: What one sample of a concentration grid is.
Sampling = Literal["average", "snapshot", "maximum"]

#: HYSPLIT's sampling types, line 25 of each grid in ``CONTROL``.
SAMPLING_TYPES: dict[Sampling, int] = {"average": 0, "snapshot": 1, "maximum": 2}


#: Names a pollutant cannot have: a grid's coordinates, which its variables share a Dataset with.
#: (``time_end`` is a coordinate too, but longer than a pollutant's four characters.)
RESERVED_POLLUTANT_NAMES = frozenset({"lat", "lon", "z", "time"})


class Pollutant(BaseModel):
    """
    One pollutant of a HYSPLIT concentration run: what is released, and how it is removed.

    Every pollutant is released at every release location, and counted on
    every grid. The removal settings are HYSPLIT's deposition lines of
    ``CONTROL``, in HYSPLIT's units; all zero, the default, is a gas that
    is not removed. See the HYSPLIT user guide for each.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str = Field(
        ...,
        pattern=r"^[A-Za-z0-9_]{1,4}$",
        description=(
            "Up to four letters or digits: HYSPLIT's identifier, and the name "
            "of the pollutant's variable in each grid. Not ``lat``, ``lon``, "
            "``z`` or ``time``, which name the grid's coordinates."
        ),
    )
    rate: float = Field(
        1.0,
        ge=0,
        description=(
            "Emission rate, per hour, at each release location. Its mass unit "
            "is the concentration's: 1 per hour for an hour gives a mass of 1."
        ),
    )
    hours: float = Field(
        1.0,
        gt=0,
        description="How long the pollutant is released, in hours, from the release time.",
    )
    particle_diameter: float = Field(
        0.0, ge=0, description="Particle diameter, in micrometers. 0 for a gas."
    )
    particle_density: float = Field(
        0.0, ge=0, description="Particle density, in g/cm3. 0 for a gas."
    )
    particle_shape: float = Field(
        0.0, ge=0, description="Particle shape factor. 0 for a gas."
    )
    deposition_velocity: float = Field(
        0.0,
        ge=0,
        description="Dry deposition velocity, in m/s. 0 for none, or to compute it from the settings below.",
    )
    molecular_weight: float = Field(
        0.0, ge=0, description="Molecular weight, in g/mol, for the resistance method."
    )
    surface_reactivity: float = Field(
        0.0, ge=0, description="Surface reactivity ratio, for the resistance method."
    )
    diffusivity_ratio: float = Field(
        0.0, ge=0, description="Diffusivity ratio, for the resistance method."
    )
    henry_effective: float = Field(
        0.0,
        ge=0,
        description="Effective Henry's constant, in M/atm, for the resistance method.",
    )
    henry: float = Field(
        0.0, ge=0, description="Henry's constant for wet removal of a gas, in M/atm."
    )
    in_cloud: float = Field(
        0.0, ge=0, description="In-cloud wet removal, in L/L (particles)."
    )
    below_cloud: float = Field(
        0.0, ge=0, description="Below-cloud wet removal, in 1/s (particles)."
    )
    half_life: float = Field(
        0.0, ge=0, description="Radioactive decay half-life, in days. 0 for none."
    )
    resuspension: float = Field(
        0.0, ge=0, description="Resuspension factor of deposited mass, in 1/m."
    )

    @field_validator("name")
    @classmethod
    def _not_a_coordinate(cls, value: str) -> str:
        """Refuse a name a grid's coordinates use, which its variable cannot have."""
        if value in RESERVED_POLLUTANT_NAMES:
            raise ValueError(
                f"{value!r} is the name of a coordinate of every grid, and a "
                "grid's pollutant is a variable of the same Dataset. Use "
                f"another name, not one of {sorted(RESERVED_POLLUTANT_NAMES)}."
            )
        return value


class Conversion(BaseModel):
    """
    One conversion of a HYSPLIT concentration run with ``ichem: 2``: a pollutant that turns into another.

    Every time step HYSPLIT moves a fraction of the mass of ``source`` on
    each particle to ``product``. The conversions are a line each of the
    ``CHEMRATE.TXT`` file HYSPLIT reads, in order.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    source: str = Field(..., description="The name of the pollutant that is converted.")
    product: str = Field(..., description="The name of the pollutant it becomes.")
    rate: float = Field(
        ...,
        gt=0,
        le=1,
        description="The fraction of ``source`` converted per hour, such as 0.1.",
    )
    weight_ratio: float = Field(
        1.0,
        gt=0,
        description=(
            "Mass of ``product`` made per mass of ``source`` converted: the "
            "ratio of their molecular weights, such as 1.5 for SO2 to SO4."
        ),
    )

    @model_validator(mode="after")
    def _two_pollutants(self) -> Self:
        """Refuse a pollutant that converts into itself."""
        if self.source == self.product:
            raise ValueError(
                f"A conversion needs two pollutants, not {self.source!r} twice."
            )
        return self


class ConcentrationGrid(BaseModel):
    """
    One grid of a HYSPLIT concentration run: where and how often the particles are counted.

    A grid is regular in latitude and longitude, with levels of heights
    above ground. HYSPLIT averages, snapshots, or takes the maximum of the
    concentration over each sampling interval, from the start of the run to
    its end.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str = Field(
        ...,
        pattern=r"^[A-Za-z0-9_-]{1,32}$",
        description="The grid's name: its group in the result's file, and its child in the tree.",
    )
    center_lon: float | None = Field(
        None,
        ge=-180,
        le=360,
        description=(
            "Longitude of the grid's center, in degrees. Unset with "
            "``center_lat``, the grid is centered on each release."
        ),
    )
    center_lat: float | None = Field(
        None,
        ge=-90,
        le=90,
        description="Latitude of the grid's center, in degrees. Set with ``center_lon``.",
    )
    spacing_lat: float = Field(
        0.05,
        gt=0,
        description="Distance between rows of cells, in degrees of latitude.",
    )
    spacing_lon: float = Field(
        0.05,
        gt=0,
        description="Distance between columns of cells, in degrees of longitude.",
    )
    span_lat: float = Field(
        1.0, gt=0, description="How far the grid reaches in latitude, in degrees."
    )
    span_lon: float = Field(
        1.0, gt=0, description="How far the grid reaches in longitude, in degrees."
    )
    levels: list[int] = Field(
        default_factory=lambda: [100],
        min_length=1,
        description=(
            "Top of each level, in whole meters above ground, from the "
            "bottom. A level of 0 counts deposition on the ground."
        ),
    )
    sampling: Sampling = Field(
        "average",
        description="What each sample is: the average over its interval, the value at its end, or the maximum.",
    )
    sampling_interval: int = Field(
        60,
        gt=0,
        description=(
            "Length of each sample, in minutes: under an hour, any number; "
            "an hour or more, a whole number of hours (60, 120, ...), which "
            "is how HYSPLIT reads it."
        ),
    )

    @field_validator("sampling_interval")
    @classmethod
    def _whole_hours(cls, value: int) -> int:
        """Refuse an interval of an hour or more that HYSPLIT would shorten to whole hours."""
        if value >= 60 and value % 60:
            below = value // 60 * 60
            raise ValueError(
                "HYSPLIT reads a sampling interval of an hour or more in whole "
                f"hours and drops the minutes, so {value} minutes would be "
                f"{below}. Use {below} or {below + 60}."
            )
        return value

    @model_validator(mode="after")
    def _check(self) -> Self:
        """Refuse a center with one coordinate, a center HYSPLIT would read as the release, and levels out of order."""
        if (self.center_lon is None) != (self.center_lat is None):
            raise ValueError(
                f"Grid {self.name!r}: set center_lon and center_lat together, "
                "or neither to center the grid on each release."
            )
        if self.center_lon == 0 and self.center_lat == 0:
            raise ValueError(
                f"Grid {self.name!r}: HYSPLIT reads a center of 0, 0 as the "
                "release location. Leave center_lon and center_lat unset for that."
            )
        levels = self.levels
        if any(z < 0 for z in levels) or levels != sorted(set(levels)):
            raise ValueError(
                f"Grid {self.name!r}: levels must be heights of 0 m or more, "
                f"each above the one before, not {levels}."
            )
        return self


__all__ = ["SAMPLING_TYPES", "ConcentrationGrid", "Conversion", "Pollutant"]

"""
The pressure-weighting transform: weight each particle by its share of the column's air.

:func:`particle_pwf` derives the weights from the particles' own
pressures; it is public so your own transforms can use it.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, ClassVar, Literal

import numpy as np
import pandas as pd
from pydantic import BaseModel, ConfigDict, Field

if TYPE_CHECKING:
    from runtraj.releases import Release

from runtraj.transforms._common import per_simulation, release_coordinate, weigh


def particle_pwf(
    particles: pd.DataFrame,
    surface_pressure: float | None = None,
    altitude_ref: Literal["agl", "msl"] = "agl",
) -> tuple[pd.Series, pd.Series]:
    """
    Return each particle's release pressure and pressure weight.

    Following Wu et al. (2018, *Geosci. Model Dev.* 11, 4843), a hypsometric curve
    ``ln p = b + a·z`` is fit to the particles' first-step heights and
    pressures. The fit smooths out the one time step of turbulence between
    release and the first output, and gives a surface pressure when none is
    supplied. It is evaluated at each release height, and the spacing
    between neighboring release pressures gives the air mass each release
    height represents.

    HYSPLIT spreads column particles evenly over height, each placed at
    random within its own slab, one slab per particle. Each release height therefore
    stands for the slab centered on it. Slab edges sit midway between
    neighboring release pressures, the surface pressure closes the bottom
    slab, and the top slab extends above its release height as far as it
    does below. Each slab's weight is its pressure depth over the surface
    pressure.

    A multipoint release releases several particles from each point. Those
    particles share one release height, so the point's slab is split evenly
    among them.

    Parameters
    ----------
    particles : pandas.DataFrame
        One simulation's particle table, with ``particle``, ``pressure`` (hPa), and ``zagl`` (m), and
        optionally ``release_height``, the release height (m). Without ``release_height`` the
        first-step height is used. An MSL release also needs ``terrain_height``, the
        terrain height (m above sea level).
    surface_pressure : float, optional
        Surface pressure in hPa, such as a satellite retrieval's. It closes
        the bottom slab and divides every slab's depth, so a higher value
        gives the bottom slab more weight and the others less. Defaults to
        the fitted curve at the ground. It must not be below the pressure at
        the lowest release height.
    altitude_ref : {"agl", "msl"}, default "agl"
        Vertical reference of the release heights, ``release.altitude_ref``.
        With ``"msl"`` the fit is made against ``zagl + terrain_height`` so that it can
        be evaluated at the release heights, and the ground closing the
        bottom slab is the terrain under the lowest release height.

    Returns
    -------
    release_pressure : pandas.Series
        Release pressure of each particle in hPa, from the fitted curve,
        indexed by ``particle``.
    pressure_weight : pandas.Series
        Pressure weight of each particle, indexed by ``particle``. The weights
        sum to the fraction of the atmosphere's mass inside the column,
        ``(p_sfc - p_top) / p_sfc``. The rest lies above the column top,
        where surface fluxes do not reach the release.
    """
    for col in ("pressure", "zagl"):
        if col not in particles.columns:
            raise ValueError(
                f"Pressure weighting requires the {col!r} particle variable; "
                "run the transport model with it (HYSPLIT: add it to varsiwant)."
            )
    pres = release_coordinate(particles, "pressure")
    zagl = release_coordinate(particles, "zagl")
    missing = int((pres.isna() | zagl.isna()).sum())
    if missing:
        raise ValueError(
            f"Pressure weighting reads each particle's first pressure and zagl, and "
            f"{missing} of {len(pres)} particles have none there."
        )

    # Particle heights in the release's own vertical reference, so the fit
    # can be evaluated at the release heights.
    if altitude_ref == "msl":
        if "terrain_height" not in particles.columns:
            raise ValueError(
                "Pressure weighting for a release with altitude_ref='msl' "
                "requires the 'terrain_height' particle variable; run the transport model "
                "with it (HYSPLIT: add zsfc to varsiwant)."
            )
        zsfc = release_coordinate(particles, "terrain_height")
        z_fit = zagl + zsfc
    else:
        zsfc = None
        z_fit = zagl
    z_release = (
        release_coordinate(particles, "release_height")
        if "release_height" in particles.columns
        else z_fit
    )

    heights = np.unique(z_release.to_numpy())  # distinct release heights, ascending
    if len(heights) < 2 or z_fit.nunique() < 2:
        raise ValueError(
            "Pressure weighting needs particles released over a range of heights "
            "(a ColumnRelease); all particles share one release height."
        )
    a, b = np.polyfit(z_fit.to_numpy(), np.log(pres.to_numpy()), 1)
    if a >= 0:
        raise ValueError(
            "Could not fit a pressure profile to the particles (pressure does "
            "not decrease with height)."
        )

    # The ground closes the bottom slab: z = 0 above ground, or the terrain
    # under the lowest release height above sea level.
    z_ground = 0.0
    if zsfc is not None:
        at_bottom = z_release.to_numpy() == heights[0]
        z_ground = float(np.median(zsfc.to_numpy()[at_bottom]))
    release_pressure = pd.Series(
        np.exp(b + a * z_release.to_numpy()), index=z_release.index
    )

    # One slab per distinct release height, surface upward, shared evenly by
    # the particles released at that height.
    levels = np.exp(b + a * heights)
    p_sfc = (
        float(surface_pressure)
        if surface_pressure is not None
        else float(np.exp(b + a * z_ground))
    )
    if (
        surface_pressure is not None
        and p_sfc < levels[0]
        and not np.isclose(p_sfc, levels[0])
    ):
        raise ValueError(
            f"surface_pressure {p_sfc:g} hPa is below the pressure at the "
            f"lowest release height, {levels[0]:.1f} hPa. Give it in hPa."
        )
    mids = (levels[:-1] + levels[1:]) / 2.0
    lower_edges = np.concatenate(([p_sfc], mids))
    upper_edges = np.concatenate((mids, [2 * levels[-1] - mids[-1]]))
    slab = (lower_edges - upper_edges) / p_sfc
    level = np.searchsorted(heights, z_release.to_numpy())
    count = np.bincount(level, minlength=len(heights))
    pressure_weight = pd.Series(slab[level] / count[level], index=z_release.index)
    return release_pressure, pressure_weight


class PressureWeighting(BaseModel):
    """
    Transform that weights each particle by its share of the column's air mass.

    The weights come from the particles' own first-step heights and
    pressures (see :func:`particle_pwf`). They are multiplied by the
    number of particles, so a mean over the particles, as a stage takes,
    does not change with the number of particles. The particles of a multipoint release share their point's
    weight evenly. Adds ``release_pressure`` (release pressure, hPa) and ``pressure_weight``
    columns. Requires ``pressure`` and ``zagl`` among the particle variables (both
    in HYSPLIT's default ``varsiwant``), and ``terrain_height`` for a release with
    ``altitude_ref="msl"``.
    """

    model_config = ConfigDict(frozen=True)

    #: It reads ``terrain_height`` for a release above sea level, so a stage's check
    #: can say when the transport model does not write it.
    reads_zsfc: ClassVar[bool] = True

    kind: Literal["pressure_weighting"] = "pressure_weighting"
    surface_pressure: float | None = Field(
        default=None,
        gt=0,
        le=1100,
        description=(
            "Surface pressure at the bottom of the column, in hPa, such as a "
            "satellite retrieval's. It closes the bottom slab and divides "
            "each slab's depth. Unset estimates it from the particles."
        ),
    )

    def apply(
        self,
        particles: pd.DataFrame,
        release: Release | None = None,
        directory: str | Path | None = None,
    ) -> pd.DataFrame:
        """
        Return the particles with ``weight`` multiplied by the pressure weight.

        The release heights are in the release's ``altitude_ref``, and
        taken to be above ground without a release. A table of several
        simulations is weighted one simulation at a time.
        """
        altitude_ref = release.altitude_ref if release is not None else "agl"

        def one(rows: pd.DataFrame) -> pd.DataFrame:
            release_pressure, pressure_weight = particle_pwf(
                rows, self.surface_pressure, altitude_ref
            )
            out = rows.copy()
            ids = out["particle"].to_numpy()
            out["release_pressure"] = release_pressure.reindex(ids).to_numpy()
            out["pressure_weight"] = pressure_weight.reindex(ids).to_numpy()
            return weigh(out, out["pressure_weight"].to_numpy() * len(pressure_weight))

        return per_simulation(particles, one)

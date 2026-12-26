"""Tests for runtraj.transforms: built-in particle transforms, loading and dumping."""

import math

import numpy as np
import pandas as pd
import pytest
import xarray as xr
from pydantic import BaseModel, ConfigDict, ValidationError

from runtraj.exceptions import MissingClassError
from runtraj.transforms import (
    AveragingKernel,
    DryDeposition,
    FirstOrderLifetime,
    Oxidation,
    PressureWeighting,
    ak_weights,
    apply_transforms,
    averaging_kernel_table,
    dry_deposition_survival,
    dump_transform,
    load_transform,
    particle_pwf,
    survival,
    transform_kind,
    weigh,
)

# ---------------------------------------------------------------------------
# User-defined transforms (module level so their dotted path is importable)
# ---------------------------------------------------------------------------


class ScaleWeight(BaseModel):
    """A pydantic user transform: multiply the weight by a constant."""

    model_config = ConfigDict(frozen=True)

    factor: float = 1.0

    def apply(self, particles, release=None, directory=None):
        return weigh(particles, self.factor)


class HasKind(BaseModel):
    """A pydantic user transform with a setting called ``kind``."""

    kind: str = ""

    def apply(self, particles, release=None, directory=None):
        return particles


class PlainScale:
    """A plain (non-pydantic) user transform built from keyword arguments."""

    def __init__(self, factor=1.0):
        self.factor = factor

    def apply(self, particles, release=None, directory=None):
        return weigh(particles, self.factor)


class NotATransform:
    """Importable, but has no apply()."""


SCALE_WEIGHT_KIND = f"{__name__}.ScaleWeight"
PLAIN_SCALE_KIND = f"{__name__}.PlainScale"
NOT_A_TRANSFORM_KIND = f"{__name__}.NotATransform"
KIND_SETTING = f"{__name__}.HasKind"
MISSING_KIND = "no_such_pkg_for_runtraj_tests.transforms.MyKernel"


# ---------------------------------------------------------------------------
# Particle fixtures
# ---------------------------------------------------------------------------


def _make_particles(n: int = 10, heights: list[float] | None = None) -> pd.DataFrame:
    """Minimal particle DataFrame with release_height and indx columns."""
    if heights is None:
        heights = [float(i * 200) for i in range(1, n + 1)]
    return pd.DataFrame(
        {
            "particle": list(range(1, n + 1)),
            "release_height": heights,
            "lon": [-111.9] * n,
            "lat": [40.7] * n,
            "time": [pd.Timestamp("2023-01-01")] * n,
        }
    )


def _aged_particles() -> pd.DataFrame:
    """Three particles at 0, 1 and 2 hours of transport age (seconds)."""
    return pd.DataFrame(
        {
            "particle": [1, 2, 3],
            "age": [0.0, -3600.0, -7200.0],
        }
    )


# ---------------------------------------------------------------------------
# AveragingKernel
# ---------------------------------------------------------------------------


def test_ak_interpolates_and_weights_each_row():
    # Simple kernel: AK = 0 at z=0, 1 at z=1000 m.
    p = _make_particles(n=2, heights=[0.0, 1000.0])
    result = AveragingKernel(levels=[0.0, 1000.0], values=[0.0, 1.0]).apply(p)

    assert result["ak_weight"].tolist() == pytest.approx([0.0, 1.0])
    assert result["weight"].tolist() == pytest.approx([0.0, 1.0])


def test_ak_interpolates_between_levels():
    p = _make_particles(n=3, heights=[0.0, 500.0, 1000.0])
    result = AveragingKernel(levels=[0.0, 1000.0], values=[0.2, 0.8]).apply(p)
    assert result["weight"].tolist() == pytest.approx([0.2, 0.5, 0.8])


def test_ak_pressure_coordinate_sorts_ascending():
    # Profiles stored in top-to-bottom order (decreasing pressure).
    # Particles near 1000 hPa (surface) should get weight=1.0,
    # particles near 200 hPa (upper) should get weight=0.0.
    p = _make_particles(n=2, heights=[0.0, 0.0])  # heights unused
    p["pressure"] = [1000.0, 200.0]
    kernel = AveragingKernel(
        levels=[900.0, 300.0],  # stored high-to-low pressure
        values=[1.0, 0.0],
        coordinate="pressure",
    )
    result = kernel.apply(p)

    # After sorting ascending: levels=[300,900], values=[0,1].
    # Particle at 1000 hPa clamps to right edge value -> 1.0.
    # Particle at 200 hPa clamps to left edge value -> 0.0.
    assert result["weight"].tolist() == pytest.approx([1.0, 0.0])


def test_ak_pressure_coordinate_uses_release_row_for_whole_trajectory():
    # ``pressure`` changes along each trajectory; the weight must come from the
    # release row (smallest |time|) and be constant per particle.
    p = pd.DataFrame(
        {
            "particle": [1, 1, 1, 2, 2, 2],
            "age": [-1.0, -2.0, -3.0, -3.0, -1.0, -2.0],
            "pressure": [900.0, 850.0, 800.0, 600.0, 700.0, 650.0],
        }
    )
    kernel = AveragingKernel(
        levels=[600.0, 900.0], values=[0.0, 1.0], coordinate="pressure"
    )
    result = kernel.apply(p)
    assert result["weight"].tolist() == pytest.approx([1.0] * 3 + [1.0 / 3.0] * 3)


def test_ak_missing_coordinate_column_raises():
    p = _make_particles().drop(columns=["release_height"])
    kernel = AveragingKernel(levels=[0.0, 1000.0], values=[0.5, 0.5])
    with pytest.raises(ValueError, match="release_height"):
        kernel.apply(p)


def test_ak_mismatched_levels_values_raises_at_construction():
    with pytest.raises(ValidationError, match="same length"):
        AveragingKernel(levels=[0.0, 1000.0], values=[0.5])


@pytest.mark.parametrize("bad", [np.nan, np.inf, -np.inf])
def test_ak_requires_finite_samples(bad):
    with pytest.raises(ValidationError, match="levels.*finite"):
        AveragingKernel(levels=[0.0, bad], values=[1.0, 0.5])
    with pytest.raises(ValidationError, match="values.*finite"):
        AveragingKernel(levels=[0.0, 1000.0], values=[1.0, bad])


def test_ak_helpers_reject_missing_samples():
    with pytest.raises(ValueError, match="values.*finite"):
        ak_weights(_make_particles(2), [0.0, 1000.0], [1.0, np.nan])
    with pytest.raises(ValueError, match="levels.*second.*finite"):
        averaging_kernel_table(["first", "second"], [[0.0], [np.nan]], [[1.0], [0.5]])


def test_ak_requires_inline_kernel_or_table():
    with pytest.raises(ValidationError, match="levels and values, or a table"):
        AveragingKernel()
    with pytest.raises(ValidationError, match="not both"):
        AveragingKernel(levels=[0.0], values=[1.0], table="kernels.parquet")
    with pytest.raises(ValidationError, match="file name"):
        AveragingKernel(table="  ")


def test_ak_empty_levels_raises_at_construction():
    with pytest.raises(ValidationError, match="non-empty"):
        AveragingKernel(levels=[], values=[])


# ---------------------------------------------------------------------------
# PressureWeighting: particle-derived pressure weighting
#
# Reference atmosphere for these tests: isothermal, so pressure falls off
# exactly as p(z) = P_SFC * exp(-z / SCALE_HEIGHT).  That makes every expected
# weight computable in closed form.
# ---------------------------------------------------------------------------

P_SFC = 1000.0
SCALE_HEIGHT = 8000.0


def _column_particles(
    n: int,
    z_top: float = 3000.0,
    z_bottom: float = 0.0,
    rows_per_particle: int = 1,
) -> pd.DataFrame:
    """
    Particles released evenly in height through an isothermal atmosphere.

    ``rows_per_particle`` > 1 adds later trajectory steps that drift in height
    and pressure, so tests can check that only the release row is used.
    """
    z = np.linspace(z_bottom, z_top, n)
    pres = P_SFC * np.exp(-z / SCALE_HEIGHT)
    frames = [
        pd.DataFrame(
            {
                "particle": np.arange(1, n + 1),
                "age": -(step + 1.0),
                "release_height": z,
                "zagl": z + 10.0 * step,
                "pressure": pres * (1.0 - 0.001 * step),
            }
        )
        for step in range(rows_per_particle)
    ]
    return pd.concat(frames, ignore_index=True)


def _expected_pwf(n: int, z_top: float = 3000.0, z_bottom: float = 0.0) -> np.ndarray:
    """
    Closed-form weights for :func:`_column_particles`.

    Each particle owns the slab centred on it: edges midway between adjacent
    release pressures, the surface closing the bottom, and the top slab
    mirroring its lower half-width.
    """
    levels = P_SFC * np.exp(-np.linspace(z_bottom, z_top, n) / SCALE_HEIGHT)
    mids = (levels[:-1] + levels[1:]) / 2.0
    lower = np.concatenate(([P_SFC], mids))
    upper = np.concatenate((mids, [2 * levels[-1] - mids[-1]]))
    return (lower - upper) / P_SFC


def test_pwf_weights_match_cell_edges():
    n = 5
    result = PressureWeighting().apply(_column_particles(n))

    expected = _expected_pwf(n)
    assert result["pressure_weight"].to_numpy() == pytest.approx(expected, rel=1e-6)
    # Every particle carries real weight, including the one at the surface.
    assert (result["pressure_weight"].to_numpy() > 0).all()
    # weight = pressure_weight x n_particles, cancelling a stage's mean over particles.
    assert result["weight"].to_numpy() == pytest.approx(expected * n, rel=1e-6)


def test_pwf_release_pressure_follows_hypsometric_fit():
    n = 6
    result = PressureWeighting().apply(_column_particles(n))
    expected = P_SFC * np.exp(-np.linspace(0.0, 3000.0, n) / SCALE_HEIGHT)
    assert result["release_pressure"].to_numpy() == pytest.approx(expected, rel=1e-6)


def test_pwf_sums_to_fraction_of_column_covered():
    # A 0-3 km column holds 1 - exp(-3000/8000) ~ 31% of the atmosphere's mass.
    result = PressureWeighting().apply(_column_particles(200))
    assert result["pressure_weight"].sum() == pytest.approx(
        1.0 - np.exp(-3000.0 / SCALE_HEIGHT), rel=1e-2
    )
    assert result["pressure_weight"].sum() < 1.0


def test_pwf_taller_column_covers_more_mass():
    shallow = PressureWeighting().apply(_column_particles(100, z_top=1000.0))
    deep = PressureWeighting().apply(_column_particles(100, z_top=6000.0))
    assert deep["pressure_weight"].sum() > shallow["pressure_weight"].sum()


def test_pwf_weights_decrease_with_height():
    # Equal height steps span less air mass higher up.
    result = PressureWeighting().apply(_column_particles(20))
    pressure_weight = result.sort_values("release_height")["pressure_weight"].to_numpy()
    assert (np.diff(pressure_weight[1:]) < 0).all()


def test_pwf_magnitude_independent_of_numpar():
    # A bug a user hit: the weighted result scaled with numpar.
    small = PressureWeighting().apply(_column_particles(100))
    large = PressureWeighting().apply(_column_particles(1000))
    # A stage averages over the particles, so compare sum / N.
    # A 10x change in numpar moves the result by well under a percent; the
    # residual is the top cell's half-width, not a scaling with numpar.
    assert small["weight"].sum() / 100 == pytest.approx(
        large["weight"].sum() / 1000, rel=1e-2
    )


def test_pwf_magnitude_comparable_to_unweighted():
    # A weighted column should stay the same order of magnitude as
    # an unweighted one, not be inflated or crushed by numpar.
    p = _column_particles(500)
    weighted = PressureWeighting().apply(p)
    ratio = weighted["weight"].sum() / len(p)
    assert 0.1 < ratio < 10.0


def test_pwf_uses_release_row_not_drifted_rows():
    p = _column_particles(5, rows_per_particle=3)
    result = PressureWeighting().apply(p)

    # One weight per particle, broadcast along its whole trajectory.
    assert (result.groupby("particle")["weight"].nunique() == 1).all()
    release = p.loc[p["age"] == -1.0].set_index("particle")["pressure"]
    got = result.drop_duplicates("particle").set_index("particle")["release_pressure"]
    assert got.to_numpy() == pytest.approx(release.to_numpy(), rel=1e-6)


def test_pwf_surface_pressure_closes_the_bottom_slab():
    n = 5
    p_given = P_SFC + 20.0
    result = PressureWeighting(surface_pressure=p_given).apply(_column_particles(n))

    levels = P_SFC * np.exp(-np.linspace(0.0, 3000.0, n) / SCALE_HEIGHT)
    mids = (levels[:-1] + levels[1:]) / 2.0
    lower = np.concatenate(([p_given], mids))
    upper = np.concatenate((mids, [2 * levels[-1] - mids[-1]]))
    expected = (lower - upper) / p_given
    assert result["pressure_weight"].to_numpy() == pytest.approx(expected, rel=1e-6)


def test_pwf_surface_pressure_moves_weight_to_the_bottom_slab():
    p = _column_particles(5)
    fitted = PressureWeighting().apply(p)
    pinned = PressureWeighting(surface_pressure=P_SFC + 20.0).apply(p)
    # The release pressures stay on the fitted curve.
    assert pinned["release_pressure"].to_numpy() == pytest.approx(
        fitted["release_pressure"].to_numpy(), rel=1e-9
    )
    # The bottom slab gains weight, every other slab loses some.
    gain = pinned["pressure_weight"].to_numpy() - fitted["pressure_weight"].to_numpy()
    assert gain[0] > 0
    assert (gain[1:] < 0).all()


def test_pwf_surface_pressure_equal_to_fitted_changes_nothing():
    p = _column_particles(5)
    fitted = PressureWeighting().apply(p)
    pinned = PressureWeighting(surface_pressure=P_SFC).apply(p)
    assert pinned["pressure_weight"].to_numpy() == pytest.approx(
        fitted["pressure_weight"].to_numpy(), rel=1e-9
    )


def test_pwf_rejects_surface_pressure_below_the_lowest_release():
    with pytest.raises(ValueError, match="below the pressure at the lowest"):
        PressureWeighting(surface_pressure=500.0).apply(_column_particles(5))


def test_pwf_rejects_surface_pressure_in_pa():
    with pytest.raises(ValidationError):
        PressureWeighting(surface_pressure=85000.0)


def test_pwf_elevated_column_bottom_assigns_air_below_to_lowest_particle():
    # A column starting at 500 m still measures the air beneath it; the lowest
    # particle carries that sub-column.
    result = PressureWeighting().apply(_column_particles(20, z_bottom=500.0))
    lowest = result.sort_values("release_height")["pressure_weight"].iloc[0]
    second = result.sort_values("release_height")["pressure_weight"].iloc[1]
    assert lowest > second


def test_pwf_requires_pressure_variable():
    p = _column_particles(5).drop(columns=["pressure"])
    with pytest.raises(ValueError, match="'pressure'"):
        PressureWeighting().apply(p)


def test_pwf_requires_zagl_variable():
    p = _column_particles(5).drop(columns=["zagl"])
    with pytest.raises(ValueError, match="'zagl'"):
        PressureWeighting().apply(p)


def test_pwf_rejects_single_release_height():
    p = _column_particles(5)
    p["zagl"] = 100.0
    with pytest.raises(ValueError, match="range of heights"):
        PressureWeighting().apply(p)


def test_pwf_rejects_single_release_height_with_release_height():
    p = _column_particles(5)
    p["release_height"] = 100.0
    with pytest.raises(ValueError, match="range of heights"):
        PressureWeighting().apply(p)


# -- shared release heights (multipoint releases) -------------------------------


def _multipoint_particles(
    heights: list[float], per_point: int, zsfc: list[float] | None = None
) -> pd.DataFrame:
    """
    Particles released from a few points, ``per_point`` at each height.

    With ``terrain_height`` the heights are above sea level, each point over its own
    terrain, and pressure follows the isothermal atmosphere in MSL height.
    """
    release_height = np.repeat(heights, per_point)
    terrain = (
        np.zeros_like(release_height) if zsfc is None else np.repeat(zsfc, per_point)
    )
    zagl = release_height - terrain
    frame = pd.DataFrame(
        {
            "particle": np.arange(1, len(release_height) + 1),
            "age": -1.0,
            "release_height": release_height,
            "zagl": zagl,
            "pressure": P_SFC * np.exp(-release_height / SCALE_HEIGHT),
        }
    )
    if zsfc is not None:
        frame["terrain_height"] = terrain
    return frame


def _expected_level_pwf(heights: list[float], z_ground: float = 0.0) -> np.ndarray:
    """Closed-form slab weight of each distinct release height."""
    z = np.asarray(heights, dtype=float)
    p_sfc = P_SFC * np.exp(-z_ground / SCALE_HEIGHT)
    levels = P_SFC * np.exp(-z / SCALE_HEIGHT)
    mids = (levels[:-1] + levels[1:]) / 2.0
    lower = np.concatenate(([p_sfc], mids))
    upper = np.concatenate((mids, [2 * levels[-1] - mids[-1]]))
    return (lower - upper) / p_sfc


def test_pwf_multipoint_shares_each_point_among_its_particles():
    heights = [500.0, 1500.0, 2500.0]
    p = _multipoint_particles(heights, per_point=5)
    result = PressureWeighting().apply(p)

    assert (result["pressure_weight"] > 0).all()
    per_point = result.groupby("release_height")["pressure_weight"]
    # Every particle of a point carries the same weight ...
    assert (per_point.nunique() == 1).all()
    # ... and together they carry the point's slab.
    assert per_point.sum().to_numpy() == pytest.approx(
        _expected_level_pwf(heights), rel=1e-9
    )


def test_pwf_multipoint_matches_column_with_one_particle_per_point():
    heights = [500.0, 1500.0, 2500.0]
    many = PressureWeighting().apply(_multipoint_particles(heights, per_point=5))
    one = PressureWeighting().apply(_multipoint_particles(heights, per_point=1))
    assert many["pressure_weight"].sum() == pytest.approx(
        one["pressure_weight"].sum(), rel=1e-9
    )
    # A stage averages over particles, so the weighted result
    # must not depend on how many particles each point released.
    assert many["weight"].sum() / len(many) == pytest.approx(
        one["weight"].sum() / len(one), rel=1e-9
    )


# -- release heights above sea level -----------------------------------------


def _msl_column_particles(n: int, station: float, z_top: float = 3000.0):
    """A column above a station, with release heights above sea level."""
    agl = _column_particles(n, z_top=z_top)
    msl = agl.copy()
    msl["release_height"] = agl["release_height"] + station
    msl["terrain_height"] = station
    # Pressure follows MSL height; the station's surface pressure is lower.
    for frame in (agl, msl):
        frame["pressure"] = P_SFC * np.exp(-(frame["zagl"] + station) / SCALE_HEIGHT)
    return agl, msl


def test_pwf_msl_column_matches_the_same_column_above_ground():
    agl, msl = _msl_column_particles(10, station=1300.0)
    xpres_agl, pwf_agl = particle_pwf(agl)
    xpres_msl, pwf_msl = particle_pwf(msl, height_ref="msl")
    assert xpres_msl.to_numpy() == pytest.approx(xpres_agl.to_numpy(), rel=1e-9)
    assert pwf_msl.to_numpy() == pytest.approx(pwf_agl.to_numpy(), rel=1e-9)
    # The fitted surface pressure is the station's, not sea level's.
    assert xpres_msl.max() < P_SFC * np.exp(-1000.0 / SCALE_HEIGHT)


def test_pwf_msl_column_evaluated_above_ground_would_be_wrong():
    # The bug this guards: evaluating an above-ground fit at MSL release
    # heights puts every particle 1300 m too high.
    _, msl = _msl_column_particles(10, station=1300.0)
    _, wrong = particle_pwf(msl)  # height_ref left at "agl"
    _, right = particle_pwf(msl, height_ref="msl")
    assert wrong.sum() != pytest.approx(right.sum(), rel=0.05)


def test_pwf_msl_slant_across_terrain_closes_at_ground_under_lowest_point():
    heights = [1800.0, 2300.0, 2800.0]
    terrain = [1300.0, 1600.0, 2000.0]
    p = _multipoint_particles(heights, per_point=4, zsfc=terrain)
    release_pressure, pressure_weight = particle_pwf(p, height_ref="msl")

    assert release_pressure.to_numpy() == pytest.approx(
        P_SFC * np.exp(-p["release_height"].to_numpy() / SCALE_HEIGHT), rel=1e-9
    )
    per_point = (
        pd.Series(pressure_weight.to_numpy(), index=p["release_height"].to_numpy())
        .groupby(level=0)
        .sum()
    )
    assert per_point.to_numpy() == pytest.approx(
        _expected_level_pwf(heights, z_ground=terrain[0]), rel=1e-9
    )


def test_pwf_reads_height_ref_from_the_release():
    from runtraj.releases import ColumnRelease

    _, msl = _msl_column_particles(10, station=1300.0)
    release = ColumnRelease(
        time="2023-07-15 18:00",
        longitude=-111.85,
        latitude=40.77,
        bottom=1300.0,
        top=4300.0,
        height_ref="msl",
    )
    _, expected = particle_pwf(msl, height_ref="msl")
    result = PressureWeighting().apply(msl, release)
    assert result["pressure_weight"].to_numpy() == pytest.approx(
        expected.to_numpy(), rel=1e-9
    )


def test_pwf_msl_requires_zsfc_variable():
    _, msl = _msl_column_particles(5, station=1300.0)
    with pytest.raises(ValueError, match="'terrain_height'"):
        particle_pwf(msl.drop(columns=["terrain_height"]), height_ref="msl")


def test_pwf_rejects_pressure_increasing_with_height():
    p = _column_particles(10)
    p["pressure"] = 900.0 + p["zagl"] / 100.0
    with pytest.raises(ValueError, match="does not decrease with height"):
        PressureWeighting().apply(p)


def test_pwf_rejects_nonpositive_surface_pressure():
    with pytest.raises(ValidationError):
        PressureWeighting(surface_pressure=0.0)


# ---------------------------------------------------------------------------
# AveragingKernel + PressureWeighting in sequence
# ---------------------------------------------------------------------------


def test_ak_then_pwf_is_product_of_the_two_weights():
    p = _column_particles(50)
    kernel = AveragingKernel(levels=[0.0, 3000.0], values=[0.5, 0.5])
    pwf_only = PressureWeighting().apply(p)
    both = PressureWeighting().apply(kernel.apply(p))

    assert both["weight"].to_numpy() == pytest.approx(
        pwf_only["weight"].to_numpy() * 0.5
    )
    assert both["weight"].to_numpy() == pytest.approx(
        both["ak_weight"].to_numpy() * both["pressure_weight"].to_numpy() * 50
    )


def test_ak_then_pwf_kernel_on_height_varies_with_release_height():
    p = _column_particles(50)
    kernel = AveragingKernel(levels=[0.0, 3000.0], values=[1.0, 0.0])
    result = PressureWeighting().apply(kernel.apply(p))
    ratio = (
        result["weight"].to_numpy() / PressureWeighting().apply(p)["weight"].to_numpy()
    )
    # Kernel falls linearly from 1 at the surface to 0 at the column top.
    assert ratio[0] == pytest.approx(1.0, abs=1e-6)
    assert ratio[-1] == pytest.approx(0.0, abs=1e-6)
    assert ratio == pytest.approx(result["ak_weight"].to_numpy(), abs=1e-6)


def test_pwf_then_ak_kernel_on_pressure_coordinate():
    p = _column_particles(50)
    # Kernel defined on pressure: 1 at 1000 hPa (surface), 0 at 500 hPa.
    kernel = AveragingKernel(
        levels=[500.0, 1000.0], values=[0.0, 1.0], coordinate="pressure"
    )
    pwf_only = PressureWeighting().apply(p)
    result = kernel.apply(pwf_only)
    ratio = result["weight"].to_numpy() / pwf_only["weight"].to_numpy()
    release_pressure = result["release_pressure"].to_numpy()
    assert ratio == pytest.approx(
        np.clip((release_pressure - 500.0) / 500.0, 0.0, 1.0), rel=1e-6
    )


def test_order_does_not_matter_for_multiplicative_weights():
    p = _column_particles(30)
    kernel = AveragingKernel(levels=[0.0, 3000.0], values=[1.0, 0.2])
    ak_first = PressureWeighting().apply(kernel.apply(p))
    pwf_first = kernel.apply(PressureWeighting().apply(p))
    assert ak_first["weight"].to_numpy() == pytest.approx(
        pwf_first["weight"].to_numpy()
    )


# ---------------------------------------------------------------------------
# Transforms apply once; re-applying compounds; inputs are never mutated
# ---------------------------------------------------------------------------


def test_reapplying_pwf_compounds():
    p = _column_particles(10)
    once = PressureWeighting().apply(p)
    twice = PressureWeighting().apply(once)
    expected = once["weight"].to_numpy() * once["pressure_weight"].to_numpy() * 10
    assert twice["weight"].to_numpy() == pytest.approx(expected)
    assert twice["pressure_weight"].to_numpy() == pytest.approx(
        once["pressure_weight"].to_numpy()
    )


def test_reapplying_ak_compounds():
    p = _make_particles(n=2, heights=[0.0, 1000.0])
    kernel = AveragingKernel(levels=[0.0, 1000.0], values=[0.5, 0.5])
    once = kernel.apply(p)
    twice = kernel.apply(once)
    assert once["weight"].tolist() == pytest.approx([0.5, 0.5])
    assert twice["weight"].tolist() == pytest.approx([0.25, 0.25])


@pytest.mark.parametrize(
    "transform",
    [
        AveragingKernel(levels=[0.0, 3000.0], values=[0.2, 0.8]),
        PressureWeighting(),
        FirstOrderLifetime(lifetime_hours=1.0),
    ],
    ids=["ak", "pressure_weight", "lifetime"],
)
def test_apply_does_not_mutate_input(transform):
    p = _column_particles(10)
    before = p.copy(deep=True)
    result = transform.apply(p)
    assert result is not p
    pd.testing.assert_frame_equal(p, before)
    assert (result["weight"].to_numpy() != 1.0).any()


# ---------------------------------------------------------------------------
# FirstOrderLifetime
# ---------------------------------------------------------------------------


def test_first_order_lifetime_decays_by_transport_age():
    result = FirstOrderLifetime(lifetime_hours=1.0).apply(_aged_particles())
    assert result["weight"].tolist() == pytest.approx(
        [1.0, math.exp(-1.0), math.exp(-2.0)]
    )


def test_first_order_lifetime_requires_transport_time_column():
    p = _aged_particles().drop(columns=["age"])
    with pytest.raises(ValueError, match="age"):
        FirstOrderLifetime(lifetime_hours=1.0).apply(p)


def test_first_order_lifetime_rejects_nonpositive_lifetime():
    with pytest.raises(ValidationError):
        FirstOrderLifetime(lifetime_hours=0.0)


# ---------------------------------------------------------------------------
# DryDeposition
# ---------------------------------------------------------------------------


def _deposition_particles() -> pd.DataFrame:
    """Two particles over three one-minute steps, rows out of order."""
    return pd.DataFrame(
        {
            "particle": [2, 1, 1, 2, 1, 2],
            "age": [-180.0, -60.0, -180.0, -60.0, -120.0, -120.0],
            "zagl": [10.0, 10.0, 10.0, 200.0, 100.0, 20.0],
        }
    )


def test_dry_deposition_survival_loses_tracer_only_below_the_surface_layer():
    p = _deposition_particles()
    s = dry_deposition_survival(p, velocity=0.01, surface_layer_depth=50.0)
    step = math.exp(-0.01 * 60.0 / 50.0)
    # particle 1: 10 m, 100 m, 10 m; particle 2: 200 m, 20 m, 10 m
    assert s.tolist() == pytest.approx([step**2, step, step**2, 1.0, step, step])
    assert s.index.equals(p.index)


def test_dry_deposition_survival_counts_the_step_from_release():
    p = pd.DataFrame({"particle": [1, 1], "age": [0.0, -60.0], "zagl": [10.0, 10.0]})
    s = dry_deposition_survival(p, velocity=0.01, surface_layer_depth=50.0)
    assert s.tolist() == pytest.approx([1.0, math.exp(-0.012)])


def test_dry_deposition_survival_refuses_hourly_rows():
    p = pd.DataFrame(
        {"particle": [1, 1], "age": [-3600.0, -7200.0], "zagl": [10.0, 10.0]}
    )
    with pytest.raises(
        ValueError, match=r"write a row every minute \(HYSPLIT: outdt: 0\)"
    ):
        dry_deposition_survival(p, velocity=0.01)


def test_dry_deposition_survival_requires_zagl():
    p = _deposition_particles().drop(columns=["zagl"])
    with pytest.raises(ValueError, match="zagl"):
        dry_deposition_survival(p, velocity=0.01)


def test_dry_deposition_scales_the_weight_and_leaves_input_unchanged():
    p = _deposition_particles()
    before = p.copy(deep=True)
    result = DryDeposition(velocity=0.01, surface_layer_depth=50.0).apply(p)
    pd.testing.assert_frame_equal(p, before)
    expected = dry_deposition_survival(
        p, velocity=0.01, surface_layer_depth=50.0
    ).to_numpy()
    assert result["weight"].to_numpy() == pytest.approx(expected)


def test_dry_deposition_takes_hysplit_surface_layer_from_the_internal_grid():
    """HRRR's grid gives HYSPLIT's 50 m layer: the highest level at or below 75 m."""
    p = _deposition_particles()
    p.attrs["internal_grid"] = (41, 15.0, -5.0, 0.0)
    expected = dry_deposition_survival(p, velocity=0.01, surface_layer_depth=50.0)
    pd.testing.assert_series_equal(dry_deposition_survival(p, velocity=0.01), expected)
    result = DryDeposition(velocity=0.01).apply(p)
    assert result["weight"].to_numpy() == pytest.approx(expected.to_numpy())


def test_dry_deposition_without_an_internal_grid_needs_the_depth():
    with pytest.raises(ValueError, match="Give surface_layer_depth.*was 50 by default"):
        DryDeposition(velocity=0.01).apply(_deposition_particles())


def test_dry_deposition_rejects_nonpositive_velocity():
    with pytest.raises(ValidationError):
        DryDeposition(velocity=0.0)


# ---------------------------------------------------------------------------
# survival
# ---------------------------------------------------------------------------


def test_survival_with_a_constant_rate_is_the_first_order_lifetime():
    p = _deposition_particles()
    lifetime_hours = 0.5
    s = survival(p, np.full(len(p), 1.0 / (lifetime_hours * 3600.0)))
    expected = FirstOrderLifetime(lifetime_hours=lifetime_hours).apply(p)["weight"]
    assert s.to_numpy() == pytest.approx(expected.to_numpy())
    assert s.index.equals(p.index)


def test_survival_adds_each_rows_loss_over_the_step_that_ends_at_it():
    # particle 1 rows at 1, 2, 3 min; particle 2 at 1, 2, 3 min (out of order)
    p = _deposition_particles()
    rate = np.array([0.0, 1e-3, 2e-3, 3e-3, 4e-3, 0.0])
    s = survival(p, rate)
    # particle 1: ages -60 (1e-3), -120 (4e-3), -180 (2e-3)
    # particle 2: ages -60 (3e-3), -120 (0), -180 (0)
    one = np.exp(-60.0 * np.cumsum([1e-3, 4e-3, 2e-3]))
    two = np.exp(-60.0 * np.cumsum([3e-3, 0.0, 0.0]))
    assert s.tolist() == pytest.approx([two[2], one[0], one[2], two[0], one[1], two[1]])


def test_survival_takes_any_step():
    p = pd.DataFrame({"particle": [1, 1], "age": [-1800.0, -5400.0]})
    s = survival(p, [1e-4, 2e-4])
    assert s.tolist() == pytest.approx(
        [math.exp(-1e-4 * 1800.0), math.exp(-1e-4 * 1800.0 - 2e-4 * 3600.0)]
    )


@pytest.mark.parametrize(
    "rate, match",
    [
        ([1e-3, 1e-3], "values"),
        ([-1e-3] * 6, "positive"),
        ([np.nan] * 6, "finite"),
        ([np.inf] * 6, "finite"),
    ],
)
def test_survival_refuses_a_bad_rate(rate, match):
    with pytest.raises(ValueError, match=match):
        survival(_deposition_particles(), rate)


def test_survival_requires_age():
    p = _deposition_particles().drop(columns=["age"])
    with pytest.raises(ValueError, match="age"):
        survival(p, np.zeros(len(p)))


# ---------------------------------------------------------------------------
# Oxidation
# ---------------------------------------------------------------------------


def _oxidized_particles() -> pd.DataFrame:
    """Two particles at 1 and 2 hours, with temperature, pressure and density."""
    return pd.DataFrame(
        {
            "particle": [1, 1, 2, 2],
            "age": [-3600.0, -7200.0, -3600.0, -7200.0],
            "lon": [-111.0, -112.0, -111.0, -110.0],
            "lat": [40.0, 40.0, 40.0, 41.0],
            "pressure": [900.0, 850.0, 900.0, 700.0],
            "density": [1.1, 1.05, 1.1, 0.9],
            "temperature": [285.0, 280.0, 285.0, 270.0],
            "time": pd.to_datetime(["2023-01-01 11:00", "2023-01-01 10:00"] * 2),
        }
    )


def _oh_field() -> xr.DataArray:
    """OH on 1000, 800, 600 hPa: 1e6 times (level index + 1), the same in every cell."""
    values = np.stack([np.full((2, 3), 1e6 * (i + 1)) for i in range(3)])
    return xr.DataArray(
        values,
        dims=["pressure", "lat", "lon"],
        coords={
            "pressure": [1000.0, 800.0, 600.0],
            "lat": [40.0, 41.0],
            "lon": [-112.0, -111.0, -110.0],
        },
        name="OH",
    )


def test_oxidation_rate_is_the_rate_constant_times_the_oxidant():
    # OH + CH4 (JPL: A = 2.45e-12, E/R = 1775 K) has k(298 K) = 6.34e-15 cm3/s.
    p = _oxidized_particles().assign(temperature=298.0)
    t = Oxidation(a=2.45e-12, e_over_r=1775.0, oxidant=1e6)
    rate = t.rate(p)
    assert rate == pytest.approx(6.34e-9, rel=1e-3)
    result = t.apply(p)
    assert result["weight"].to_numpy() == pytest.approx(survival(p, rate).to_numpy())


def test_oxidation_takes_the_temperature_from_pres_and_dens_without_temz():
    # The standard atmosphere at sea level: 1013.25 hPa and 1.225 kg/m3 is 288.15 K.
    p = (
        _oxidized_particles()
        .drop(columns=["temperature"])
        .assign(pressure=1013.25, density=1.225)
    )
    t = Oxidation(a=1e-12, e_over_r=1000.0, oxidant=1e6)
    assert t.rate(p) == pytest.approx(1e-6 * 0.031104128, rel=2e-3)


def test_oxidation_needs_a_temperature():
    p = _oxidized_particles().drop(columns=["temperature", "density"])
    with pytest.raises(ValueError, match="temperature"):
        Oxidation(a=1e-12, oxidant=1e6).rate(p)


def test_oxidation_samples_the_oxidant_field_at_each_row(tmp_path):
    _oh_field().to_dataset().to_netcdf(tmp_path / "oh.nc")
    p = _oxidized_particles()
    p.loc[3, "lon"] = -100.0  # off the field: no loss there
    t = Oxidation(a=1e-12, oxidant="oh.nc")
    # 900 -> 1000 hPa (nearest of 1000/800), 850 -> 800, 700 -> 800 or 600
    rate = t.rate(p, directory=tmp_path)
    assert rate[:3] == pytest.approx(1e-12 * np.array([1e6, 2e6, 1e6]))
    assert rate[3] == 0.0


def test_oxidation_matches_the_field_time(tmp_path):
    field = xr.concat([_oh_field(), 3.0 * _oh_field()], dim="time")
    field = field.assign_coords(
        time=pd.to_datetime(["2023-01-01 10:00", "2023-01-01 11:00"])
    )
    field.to_dataset().to_netcdf(tmp_path / "oh.nc")
    p = _oxidized_particles().iloc[:2]
    rate = Oxidation(a=1e-12, oxidant=str(tmp_path / "oh.nc")).rate(p)
    # 11:00 at 900 hPa -> 3e6; 10:00 at 850 hPa -> 2e6
    assert rate == pytest.approx(1e-12 * np.array([3e6, 2e6]))


def _noleap_field(path) -> None:
    """Write a monthly OH field on the noleap calendar, as CESM does."""
    times = xr.date_range(
        "2023-01-01", periods=12, freq="MS", calendar="noleap", use_cftime=True
    )
    xr.DataArray(
        np.full((12, 2, 3), 1e6),
        dims=["time", "lat", "lon"],
        coords={"time": times, "lat": [40.0, 41.0], "lon": [-112.0, -111.0, -110.0]},
        name="OH",
    ).to_netcdf(path)


def test_oxidation_refuses_a_noleap_field_in_check_and_apply(tmp_path):
    _noleap_field(tmp_path / "oh.nc")
    t = Oxidation(a=1e-12, oxidant="oh.nc")
    [(name, _, message)] = t.check(["r1"], tmp_path)
    assert name == "oxidant_file"
    assert "convert_calendar" in message
    with pytest.raises(ValueError, match="convert_calendar"):
        t.apply(_oxidized_particles(), directory=tmp_path)


def _levels_in(units: str | None, values: list[float]) -> xr.DataArray:
    """OH on levels in *units*: 1e6 at the first level, then 1e5, 1e4, ..., everywhere."""
    attrs = {} if units is None else {"units": units}
    return xr.DataArray(
        np.stack([np.full((2, 3), 1e6 / 10**i) for i in range(len(values))]),
        dims=["lev", "lat", "lon"],
        coords={
            "lev": ("lev", values, attrs),
            "lat": [40.0, 41.0],
            "lon": [-112.0, -111.0, -110.0],
        },
        name="OH",
    )


def _issue_221_particles() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "particle": [1, 1],
            "age": [-1440.0, -2880.0],
            "lon": [-112.0, -112.0],
            "lat": [40.0, 40.0],
            "temperature": [280.0, 280.0],
            "pressure": [850.0, 850.0],
            "zagl": [1500.0, 1500.0],
            "time": pd.to_datetime(["2024-07-15 12:00", "2024-07-15 10:00"]),
        }
    )


@pytest.mark.parametrize(
    ("units", "levels"),
    [
        ("Pa", [100000.0, 85000.0, 50000.0, 10000.0, 1000.0]),
        ("hPa", [1000.0, 850.0, 500.0, 100.0, 10.0]),
        ("millibars", [1000.0, 850.0, 500.0, 100.0, 10.0]),
        ("kPa", [100.0, 85.0, 50.0, 10.0, 1.0]),
        (None, [1000.0, 850.0, 500.0, 100.0, 10.0]),  # no units: taken as hPa
    ],
)
def test_oxidation_matches_pres_to_the_levels_in_the_fields_own_units(
    tmp_path, units, levels
):
    _levels_in(units, levels).to_dataset().to_netcdf(tmp_path / "oh.nc")
    k = 2.45e-12 * np.exp(-1775.0 / 280.0)
    rate = Oxidation(
        a=2.45e-12, e_over_r=1775.0, oxidant="oh.nc", coordinate="pressure"
    )
    # 850 hPa is the second level, 1e5 (not the 10 hPa level, 1e2)
    assert rate.rate(_issue_221_particles(), tmp_path) == pytest.approx([k * 1e5] * 2)


def test_oxidation_matches_zagl_to_levels_in_km(tmp_path):
    _levels_in("km", [0.0, 1.5, 3.0]).to_dataset().to_netcdf(tmp_path / "oh.nc")
    t = Oxidation(a=1e-12, oxidant="oh.nc", coordinate="zagl")
    assert t.rate(_issue_221_particles(), tmp_path) == pytest.approx([1e-12 * 1e5] * 2)


def test_oxidation_leaves_the_levels_of_another_column_alone(tmp_path):
    # no unit to compare with: the particle column's value is matched as it is
    _levels_in("Pa", [0.0, 850.0, 3000.0]).to_dataset().to_netcdf(tmp_path / "oh.nc")
    p = _issue_221_particles().rename(columns={"pressure": "level"})
    t = Oxidation(a=1e-12, oxidant="oh.nc", coordinate="level")
    assert t.rate(p, tmp_path) == pytest.approx([1e-12 * 1e5] * 2)


@pytest.mark.parametrize("units", ["1", "sigma_level", "m"])
def test_oxidation_refuses_levels_in_units_it_cannot_match_to_pres(tmp_path, units):
    _levels_in(units, [1.0, 0.85, 0.5]).to_dataset().to_netcdf(tmp_path / "oh.nc")
    t = Oxidation(a=1e-12, oxidant="oh.nc")
    with pytest.raises(ValueError, match=rf"'{units}'.*'pressure' column \(hPa\)"):
        t.rate(_issue_221_particles(), tmp_path)
    [(name, rid, message)] = t.check(["r1"], tmp_path)
    assert (name, rid) == ("oxidant_file", None)
    assert units in message


def _monthly_field(year: int) -> xr.DataArray:
    """A monthly climatology: January is 1 everywhere, December 12."""
    months = pd.date_range(f"{year}-01-01", periods=12, freq="MS")
    return xr.DataArray(
        np.arange(1.0, 13.0)[:, None, None] * np.ones((12, 2, 3)),
        dims=("time", "lat", "lon"),
        coords={"time": months, "lat": [40.0, 41.0], "lon": [-112.0, -111.0, -110.0]},
        name="OH",
    )


def test_oxidation_refuses_a_climatology_labeled_with_another_year(tmp_path):
    _monthly_field(2000).to_dataset().to_netcdf(tmp_path / "oh.nc")
    t = Oxidation(a=1e-12, oxidant="oh.nc")
    with pytest.raises(ValueError, match="relabel a climatology"):
        t.rate(_issue_221_particles(), tmp_path)
    assert t.check(["r1"], tmp_path) == []


def test_oxidation_reads_the_month_of_a_climatology_labeled_with_the_runs_year(
    tmp_path,
):
    _monthly_field(2024).to_dataset().to_netcdf(tmp_path / "oh.nc")
    t = Oxidation(a=1e-12, oxidant="oh.nc")
    p = _issue_221_particles()
    # July 15 is nearest July 1
    assert t.rate(p, tmp_path) == pytest.approx([1e-12 * 7.0] * 2)
    # a step beyond the last label is still inside; more is not
    p["time"] = pd.to_datetime(["2024-12-30 23:00", "2024-12-31 00:00"])
    assert t.rate(p, tmp_path) == pytest.approx([1e-12 * 12.0] * 2)
    p["time"] = pd.to_datetime(["2024-12-30 23:00", "2025-02-15 00:00"])
    with pytest.raises(ValueError, match="1 of the particles' times"):
        t.rate(p, tmp_path)
    p["time"] = pd.to_datetime(["2023-12-02 00:00", "2024-06-01 00:00"])
    assert t.rate(p, tmp_path)[0] == pytest.approx(1e-12 * 1.0)
    p["time"] = pd.to_datetime(["2023-11-15 00:00", "2024-06-01 00:00"])
    with pytest.raises(ValueError, match="1 of the particles' times"):
        t.rate(p, tmp_path)


def test_oxidation_reads_particle_times_in_utc(tmp_path):
    _monthly_field(2024).to_dataset().to_netcdf(tmp_path / "oh.nc")
    p = _issue_221_particles()
    p["time"] = pd.to_datetime(["2024-07-15 12:00", "2024-07-15 10:00"]).tz_localize(
        "America/Denver"
    )
    rate = Oxidation(a=1e-12, oxidant="oh.nc").rate(p, tmp_path)
    assert rate == pytest.approx([1e-12 * 7.0] * 2)


def test_oxidation_names_the_variable_of_a_file_with_several(tmp_path):
    ds = _oh_field().to_dataset()
    ds["O3"] = _oh_field() * 0.0
    ds.to_netcdf(tmp_path / "ox.nc")
    with pytest.raises(ValueError, match="name one as variable"):
        Oxidation(a=1e-12, oxidant="ox.nc").rate(_oxidized_particles(), tmp_path)
    rate = Oxidation(a=1e-12, oxidant="ox.nc", variable="OH").rate(
        _oxidized_particles(), tmp_path
    )
    assert rate[0] == pytest.approx(1e-6)


def test_oxidation_check_reports_the_oxidant_file(tmp_path):
    _oh_field().to_dataset().to_netcdf(tmp_path / "oh.nc")
    assert Oxidation(a=1e-12, oxidant="oh.nc").check(["r1"], tmp_path) == []
    assert Oxidation(a=1e-12, oxidant=1e6).check(["r1"], tmp_path) == []
    [(name, rid, message)] = Oxidation(a=1e-12, oxidant="nope.nc").check(
        ["r1"], tmp_path
    )
    assert (name, rid) == ("oxidant_file", None)
    assert "does not exist" in message
    [(name, _, message)] = Oxidation(a=1e-12, oxidant="oh.nc", variable="NO3").check(
        ["r1"], tmp_path
    )
    assert name == "oxidant_file"
    assert "NO3" in message


def test_oxidation_reads_a_number_written_as_text():
    assert Oxidation(a=1e-12, oxidant="1e6").oxidant == 1e6
    assert Oxidation(a=1e-12, oxidant=1000000).oxidant == 1e6


@pytest.mark.parametrize(
    "fields",
    [
        {"a": 0.0, "oxidant": 1e6},
        {"a": 1e-12, "oxidant": -1.0},
        {"a": 1e-12, "oxidant": "-1"},
        {"a": 1e-12, "oxidant": " "},
    ],
)
def test_oxidation_rejects_bad_fields(fields):
    with pytest.raises(ValidationError):
        Oxidation(**fields)


# ---------------------------------------------------------------------------
# apply_transforms
# ---------------------------------------------------------------------------


def test_apply_transforms_with_no_transforms_returns_same_object(point_release):
    p = _make_particles()
    assert apply_transforms(p, [], point_release) is p


def test_apply_transforms_runs_in_order(point_release):
    p = _column_particles(20)
    kernel = AveragingKernel(levels=[0.0, 3000.0], values=[1.0, 0.0])
    result = apply_transforms(
        p, [kernel, PressureWeighting(), ScaleWeight(factor=2.0)], point_release
    )
    expected = PressureWeighting().apply(kernel.apply(p))["weight"].to_numpy() * 2.0
    assert result["weight"].to_numpy() == pytest.approx(expected)
    assert "ak_weight" in result.columns
    assert "pressure_weight" in result.columns


def test_apply_transforms_passes_the_release_and_directory(point_release, tmp_path):
    seen = []

    class Recorder:
        def apply(self, particles, release=None, directory=None):
            seen.append((release, directory))
            return particles

    apply_transforms(_make_particles(), [Recorder()], point_release, tmp_path)
    assert seen == [(point_release, tmp_path)]


# ---------------------------------------------------------------------------
# load_transform
# ---------------------------------------------------------------------------


def test_load_transform_averaging_kernel():
    t = load_transform(
        {"kind": "averaging_kernel", "levels": [0.0, 1000.0], "values": [0.2, 0.8]}
    )
    assert isinstance(t, AveragingKernel)
    assert t.levels == [0.0, 1000.0]
    assert t.values == [0.2, 0.8]
    assert t.coordinate == "release_height"


def test_load_transform_pressure_weighting():
    assert load_transform({"kind": "pressure_weighting"}) == PressureWeighting()
    t = load_transform({"kind": "pressure_weighting", "surface_pressure": 850.0})
    assert isinstance(t, PressureWeighting)
    assert t.surface_pressure == pytest.approx(850.0)


def test_load_transform_dry_deposition():
    t = load_transform(
        {"kind": "dry_deposition", "velocity": 0.01, "surface_layer_depth": 30.0}
    )
    assert t == DryDeposition(velocity=0.01, surface_layer_depth=30.0)


def test_load_transform_oxidation_and_dump_it_back():
    spec = {"kind": "oxidation", "a": 2.45e-12, "e_over_r": 1775.0, "oxidant": "oh.nc"}
    t = load_transform(spec)
    assert t == Oxidation(a=2.45e-12, e_over_r=1775.0, oxidant="oh.nc")
    assert load_transform(dump_transform(t)) == t


def test_load_transform_first_order_lifetime():
    t = load_transform({"kind": "first_order_lifetime", "lifetime_hours": 4.0})
    assert isinstance(t, FirstOrderLifetime)
    assert t.lifetime_hours == pytest.approx(4.0)


def test_load_transform_passes_through_object_with_apply():
    for obj in (PressureWeighting(), ScaleWeight(factor=3.0), PlainScale(factor=3.0)):
        assert load_transform(obj) is obj


def test_load_transform_class_pydantic_class():
    t = load_transform({"class": SCALE_WEIGHT_KIND, "factor": 2.5})
    assert isinstance(t, ScaleWeight)
    assert t.factor == pytest.approx(2.5)
    result = t.apply(_make_particles(n=3))
    assert result["weight"].tolist() == pytest.approx([2.5] * 3)


def test_load_transform_class_must_be_a_pydantic_model():
    """A plain class could be loaded but never written back to config.yaml."""
    with pytest.raises(TypeError, match="pydantic"):
        load_transform({"class": PLAIN_SCALE_KIND, "factor": 4.0})


def test_load_transform_nonexistent_module_raises():
    with pytest.raises(MissingClassError, match="no_such_pkg_for_runtraj_tests is not"):
        load_transform({"class": MISSING_KIND, "levels": [0.0, 1.0]})


def test_load_transform_nonexistent_attribute_raises():
    with pytest.raises(ImportError, match="NoSuchClass"):
        load_transform({"class": f"{__name__}.NoSuchClass"})


def test_load_transform_class_without_apply_raises():
    with pytest.raises(TypeError, match="apply"):
        load_transform({"class": NOT_A_TRANSFORM_KIND})


def test_load_transform_rejects_non_mapping_entry():
    with pytest.raises(TypeError, match="apply"):
        load_transform(42)
    with pytest.raises(TypeError):
        load_transform("averaging_kernel")


def test_load_transform_requires_kind_or_class():
    with pytest.raises(ValueError, match="kind"):
        load_transform({"levels": [0.0], "values": [1.0]})
    with pytest.raises(ValueError, match="kind"):
        load_transform({"kind": 3})


def test_a_class_may_have_a_kind_setting_of_its_own():
    """``kind`` names only a built-in, so a class's field of that name is its own."""
    t = load_transform({"class": KIND_SETTING, "kind": "mine"})
    assert t.kind == "mine"
    assert dump_transform(t) == {"class": KIND_SETTING, "kind": "mine"}
    assert transform_kind(t) == KIND_SETTING


def test_a_dotted_kind_is_not_a_built_in():
    with pytest.raises(ValidationError):
        load_transform({"kind": SCALE_WEIGHT_KIND, "factor": 2.5})


def test_load_transform_unknown_builtin_kind_raises():
    with pytest.raises(ValidationError):
        load_transform({"kind": "nonsense"})


def test_load_transform_builtin_validates_fields():
    with pytest.raises(ValidationError, match="same length"):
        load_transform(
            {"kind": "averaging_kernel", "levels": [0.0, 1.0], "values": [1.0]}
        )


# ---------------------------------------------------------------------------
# dump_transform / transform_kind
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("transform", "key", "name"),
    [
        (
            AveragingKernel(
                levels=[0.0, 1000.0], values=[0.2, 0.8], coordinate="pressure"
            ),
            "kind",
            "averaging_kernel",
        ),
        (PressureWeighting(surface_pressure=900.0), "kind", "pressure_weighting"),
        (
            FirstOrderLifetime(lifetime_hours=2.0),
            "kind",
            "first_order_lifetime",
        ),
        (DryDeposition(velocity=0.01), "kind", "dry_deposition"),
        (ScaleWeight(factor=1.5), "class", SCALE_WEIGHT_KIND),
    ],
    ids=["ak", "pressure_weight", "lifetime", "dry_deposition", "user_pydantic"],
)
def test_dump_transform_round_trips(transform, key, name):
    dumped = dump_transform(transform)
    assert dumped[key] == name
    assert next(iter(dumped)) == key
    assert load_transform(dumped) == transform


def test_dump_transform_builtin_contents():
    dumped = dump_transform(AveragingKernel(levels=[0.0, 1000.0], values=[0.2, 0.8]))
    assert dumped == {
        "kind": "averaging_kernel",
        "levels": [0.0, 1000.0],
        "values": [0.2, 0.8],
        "coordinate": "release_height",
    }
    assert dump_transform(PressureWeighting()) == {"kind": "pressure_weighting"}
    assert dump_transform(AveragingKernel(table="kernels.parquet")) == {
        "kind": "averaging_kernel",
        "table": "kernels.parquet",
        "coordinate": "release_height",
    }


def test_dump_transform_user_pydantic_is_named_by_class():
    assert dump_transform(ScaleWeight(factor=1.5)) == {
        "class": SCALE_WEIGHT_KIND,
        "factor": 1.5,
    }


def test_dump_transform_returns_a_mapping_unchanged():
    spec = {"class": MISSING_KIND, "levels": [0.0]}
    assert dump_transform(spec) == spec


def test_dump_transform_rejects_plain_object():
    with pytest.raises(TypeError, match="pydantic"):
        dump_transform(PlainScale())


def test_transform_kind():
    assert transform_kind(AveragingKernel(levels=[0.0], values=[1.0])) == (
        "averaging_kernel"
    )
    assert transform_kind(PressureWeighting()) == "pressure_weighting"
    assert transform_kind(FirstOrderLifetime(lifetime_hours=1.0)) == (
        "first_order_lifetime"
    )
    assert transform_kind(ScaleWeight()) == SCALE_WEIGHT_KIND
    assert transform_kind(PlainScale()) == PLAIN_SCALE_KIND


# ---------------------------------------------------------------------------
# Per-release averaging-kernel tables
# ---------------------------------------------------------------------------


def _two_releases():
    from runtraj.releases import ColumnRelease

    a = ColumnRelease(
        time="2023-01-01 12:00",
        longitude=-111.85,
        latitude=40.77,
        bottom=0.0,
        top=3000.0,
    )
    b = ColumnRelease(
        time="2023-01-01 12:00",
        longitude=-111.80,
        latitude=40.70,
        bottom=0.0,
        top=3000.0,
    )
    return a, b


def test_averaging_kernel_table_one_kernel_per_release():
    a, b = _two_releases()

    table = averaging_kernel_table(
        [a, b],
        levels=[[0.0, 1000.0, 2000.0], [0.0, 1500.0]],
        values=[[1.0, 0.8, 0.6], [1.0, 0.5]],
    )

    assert list(table.columns) == ["release", "level", "value"]
    assert table["release"].tolist() == [str(a.id)] * 3 + [str(b.id)] * 2
    assert table["level"].tolist() == [0.0, 1000.0, 2000.0, 0.0, 1500.0]
    assert table["value"].tolist() == [1.0, 0.8, 0.6, 1.0, 0.5]


def test_averaging_kernel_table_shared_levels_and_ids():
    a, b = _two_releases()

    table = averaging_kernel_table(
        [str(a.id), b], levels=np.array([0.0, 3000.0]), values=[[1.0, 0.0], [0.5, 0.5]]
    )

    assert table["level"].tolist() == [0.0, 3000.0, 0.0, 3000.0]
    assert table["release"].tolist() == [str(a.id), str(a.id), str(b.id), str(b.id)]


def test_averaging_kernel_table_rejects_mismatches():
    a, b = _two_releases()
    with pytest.raises(ValueError, match="2 releases but 1 kernels"):
        averaging_kernel_table([a, b], levels=[0.0, 1.0], values=[[1.0, 1.0]])
    with pytest.raises(ValueError, match="2 releases but 1 level arrays"):
        averaging_kernel_table(
            [a, b], levels=[[0.0, 1.0]], values=[[1.0, 1.0], [1.0, 1.0]]
        )
    with pytest.raises(ValueError, match="2 levels and 3 values"):
        averaging_kernel_table([a], levels=[[0.0, 1.0]], values=[[1.0, 1.0, 1.0]])


def _write_table(path, a, b):
    table = averaging_kernel_table(
        [a, b],
        levels=[[0.0, 3000.0], [0.0, 3000.0]],
        values=[[1.0, 1.0], [0.5, 0.5]],  # b's kernel halves everything
    )
    if path.suffix == ".csv":
        table.to_csv(path, index=False)
    else:
        table.to_parquet(path)
    return table


@pytest.mark.parametrize("filename", ["kernels.parquet", "kernels.csv"])
def test_ak_table_picks_the_release_kernel_relative_to_the_directory(
    tmp_path, filename
):
    a, b = _two_releases()
    _write_table(tmp_path / filename, a, b)
    kernel = AveragingKernel(table=filename)
    p = _make_particles(4)

    out_a = kernel.apply(p, a, tmp_path)
    out_b = kernel.apply(p, b, tmp_path)

    assert out_a["weight"].tolist() == [1.0] * 4
    assert out_b["weight"].tolist() == [0.5] * 4
    assert out_b["ak_weight"].tolist() == [0.5] * 4
    assert kernel.kernel(b, tmp_path) == (
        [0.0, 3000.0],
        [0.5, 0.5],
    )


@pytest.mark.parametrize("column", ["level", "value"])
@pytest.mark.parametrize("suffix", ["csv", "parquet"])
def test_ak_table_names_the_release_with_a_missing_sample(tmp_path, column, suffix):
    table = averaging_kernel_table(["first", "second"], [0.0], [[1.0], [0.5]])
    table.loc[1, column] = np.nan
    path = tmp_path / f"kernels.{suffix}"
    if suffix == "csv":
        table.to_csv(path, index=False)
    else:
        table.to_parquet(path)
    kernel = AveragingKernel(table=str(path))
    with pytest.raises(ValueError, match=rf"{column}.*second.*finite"):
        kernel.table_releases()


def test_ak_table_absolute_path_needs_no_directory(tmp_path):
    a, b = _two_releases()
    path = tmp_path / "kernels.parquet"
    _write_table(path, a, b)

    out = AveragingKernel(table=str(path)).apply(_make_particles(2), b)

    assert out["weight"].tolist() == [0.5, 0.5]


def test_ak_table_relative_path_without_store_is_relative_to_cwd(tmp_path, monkeypatch):
    a, b = _two_releases()
    _write_table(tmp_path / "kernels.csv", a, b)
    monkeypatch.chdir(tmp_path)

    out = AveragingKernel(table="kernels.csv").apply(_make_particles(2), b)

    assert out["weight"].tolist() == [0.5, 0.5]


def test_ak_table_missing_release_raises(tmp_path):
    from runtraj.releases import PointRelease

    a, b = _two_releases()
    path = tmp_path / "kernels.parquet"
    _write_table(path, a, b)
    other = PointRelease(
        time="2023-01-01 12:00", longitude=-111.0, latitude=40.0, height=10.0
    )

    with pytest.raises(KeyError, match="no kernel for release"):
        AveragingKernel(table=str(path)).apply(_make_particles(2), other)


def test_ak_table_requires_the_release_and_known_columns(tmp_path):
    with pytest.raises(ValueError, match="needs the release"):
        AveragingKernel(table="kernels.parquet").apply(_make_particles(2))

    bad = tmp_path / "bad.csv"
    pd.DataFrame({"release": ["x"], "z": [0.0], "ak": [1.0]}).to_csv(bad, index=False)
    a, _ = _two_releases()
    with pytest.raises(ValueError, match="lacks columns"):
        AveragingKernel(table=str(bad)).apply(_make_particles(2), a)

    (tmp_path / "kernels.json").write_text("{}")
    with pytest.raises(ValueError, match=".parquet or .csv"):
        AveragingKernel(table=str(tmp_path / "kernels.json")).apply(
            _make_particles(2), a
        )


def test_ak_table_rereads_when_the_file_changes(tmp_path):
    import os

    a, b = _two_releases()
    path = tmp_path / "kernels.csv"
    _write_table(path, a, b)
    kernel = AveragingKernel(table=str(path))
    assert kernel.apply(_make_particles(1), b)["weight"].tolist() == [0.5]

    averaging_kernel_table(
        [a, b], levels=[0.0, 3000.0], values=[[1.0, 1.0], [0.25, 0.25]]
    ).to_csv(path, index=False)
    os.utime(path, (path.stat().st_atime, path.stat().st_mtime + 10))

    assert kernel.apply(_make_particles(1), b)["weight"].tolist() == [0.25]


def test_ak_table_names_the_releases_it_has_kernels_for(tmp_path):
    a, b = _two_releases()
    _write_table(tmp_path / "kernels.parquet", a, b)

    held = AveragingKernel(table="kernels.parquet").table_releases(tmp_path)

    assert held == {str(a.id), str(b.id)}


def test_ak_table_releases_needs_a_table_that_exists_with_its_columns(tmp_path):
    with pytest.raises(ValueError, match="not a table"):
        AveragingKernel(levels=[0.0, 1.0], values=[1.0, 1.0]).table_releases()
    with pytest.raises(FileNotFoundError):
        AveragingKernel(table="kernels.parquet").table_releases(tmp_path)
    pd.DataFrame({"release": ["x"]}).to_csv(tmp_path / "bad.csv", index=False)
    with pytest.raises(ValueError, match="lacks columns"):
        AveragingKernel(table="bad.csv").table_releases(tmp_path)


def test_ak_check_finds_a_missing_table_a_missing_kernel_and_an_unused_one(tmp_path):
    a, b = _two_releases()
    _write_table(tmp_path / "kernels.parquet", a, b)
    mine = AveragingKernel(table="kernels.parquet")
    ids = [str(a.id), "202301011300_x"]

    found = mine.check(ids, tmp_path)

    assert [(c, r) for c, r, _ in found] == [
        ("kernel_missing", "202301011300_x"),
        ("kernel_unused", str(b.id)),
    ]
    assert mine.check([str(a.id), str(b.id)], tmp_path) == []
    (missing,) = AveragingKernel(table="gone.parquet").check(ids, tmp_path)
    assert missing[:2] == ("kernel_table", None)
    assert "gone.parquet" in missing[2]
    pd.DataFrame({"release": ["x"]}).to_csv(tmp_path / "bad.csv", index=False)
    (bad,) = AveragingKernel(table="bad.csv").check(ids, tmp_path)
    assert bad[0] == "kernel_table"
    assert "lacks columns" in bad[2]
    assert AveragingKernel(levels=[0.0, 1.0], values=[1.0, 1.0]).check(ids) == []


def test_ak_table_round_trips_through_config():
    kernel = load_transform(
        {
            "kind": "averaging_kernel",
            "table": "kernels.parquet",
            "coordinate": "pressure",
        }
    )

    assert isinstance(kernel, AveragingKernel)
    assert kernel.table == "kernels.parquet"
    assert kernel.levels is None
    assert load_transform(dump_transform(kernel)) == kernel


def test_ak_table_by_name_is_the_projects_table(tmp_path):
    a, b = _two_releases()
    (tmp_path / "tables").mkdir()
    _write_table(tmp_path / "tables" / "kernels.parquet", a, b)
    kernel = AveragingKernel(table="kernels")
    assert kernel.kernel(b, tmp_path) == ([0.0, 3000.0], [0.5, 0.5])


# ---------------------------------------------------------------------------
# A table of several simulations, as Project.particles returns
# ---------------------------------------------------------------------------


def _releases_a_and_b(a: pd.DataFrame, b: pd.DataFrame) -> pd.DataFrame:
    """Return releases ``A`` and ``B`` in one table, particle numbers repeating."""
    return pd.concat([a.assign(release="A"), b.assign(release="B")], ignore_index=True)


def _trajectory(n: int = 6) -> pd.DataFrame:
    """Return three particles of ``n`` ten-minute rows each."""
    ages = -600.0 * np.arange(1, n + 1)
    return pd.DataFrame({"particle": np.repeat([1, 2, 3], n), "age": np.tile(ages, 3)})


def test_survival_adds_each_release_up_on_its_own():
    one = _trajectory()
    both = _releases_a_and_b(one, one)
    rate = np.r_[np.full(len(one), 1e-4), np.full(len(one), 3e-4)]
    got = survival(both, rate)
    np.testing.assert_allclose(
        got[both.release == "A"], survival(one, np.full(len(one), 1e-4))
    )
    np.testing.assert_allclose(
        got[both.release == "B"], survival(one, np.full(len(one), 3e-4))
    )


def test_survival_does_not_depend_on_the_order_of_the_rows():
    both = _releases_a_and_b(_trajectory(), _trajectory())
    rate = pd.Series(np.where(both.release == "A", 1e-4, 3e-4), index=both.index)
    shuffled = both.sample(frac=1.0, random_state=0)
    got = survival(shuffled, rate.loc[shuffled.index])
    np.testing.assert_allclose(got.sort_index(), survival(both, rate))


def test_pressure_weighting_weighs_each_release_on_its_own():
    a = _column_particles(5, z_top=3000.0)
    b = _column_particles(5, z_top=9000.0)
    both = PressureWeighting().apply(_releases_a_and_b(a, b))
    alone = PressureWeighting().apply(b)
    np.testing.assert_allclose(
        both.loc[both.release == "B", "pressure_weight"].to_numpy(),
        alone["pressure_weight"].to_numpy(),
    )
    assert both.index.equals(_releases_a_and_b(a, b).index)


def test_averaging_kernel_reads_each_releases_own_heights():
    a = _column_particles(3, z_top=1000.0)
    b = _column_particles(3, z_top=3000.0)
    kernel = AveragingKernel(levels=[0.0, 3000.0], values=[0.0, 1.0])
    both = kernel.apply(_releases_a_and_b(a, b))
    np.testing.assert_allclose(
        both.loc[both.release == "B", "ak_weight"].to_numpy(),
        kernel.apply(b)["ak_weight"].to_numpy(),
    )


# ---------------------------------------------------------------------------
# Inputs that would give a plausible wrong weight are refused
# ---------------------------------------------------------------------------


def test_an_age_given_as_a_timedelta_is_refused():
    p = _trajectory().assign(age=lambda d: pd.to_timedelta(d["age"], unit="s"))
    with pytest.raises(TypeError, match="seconds"):
        FirstOrderLifetime(lifetime_hours=24).apply(p)
    with pytest.raises(TypeError, match="seconds"):
        survival(p, np.full(len(p), 1e-4))


def test_a_missing_age_is_refused():
    p = _trajectory()
    p.loc[0, "age"] = np.nan
    with pytest.raises(ValueError, match="missing in 1 row"):
        FirstOrderLifetime(lifetime_hours=24).apply(p)


def test_pressure_weighting_refuses_a_column_without_pressure_at_release():
    p = _column_particles(5, rows_per_particle=2)
    p.loc[p["age"] == -1.0, "pressure"] = np.nan
    with pytest.raises(ValueError, match="5 of 5 particles"):
        PressureWeighting().apply(p)

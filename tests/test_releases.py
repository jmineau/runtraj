"""Tests for runtraj.releases."""

import datetime as dt
import hashlib
import io
import json
import sys

import numpy as np
import pandas as pd
import pytest

from runtraj.releases import (
    ColumnRelease,
    MultiPointRelease,
    PointRelease,
    Release,
    parse_release_id,
    read_releases,
    write_releases,
)
from runtraj.releases.models import _format_coord
from runtraj.releases.table import append_releases_csv, releases_to_csv

# ---------------------------------------------------------------------------
# _format_coord
# ---------------------------------------------------------------------------


def test_format_coord_integer_float():
    assert _format_coord(5.0) == "5"


def test_format_coord_negative_integer_float():
    assert _format_coord(-114.0) == "-114"


def test_format_coord_zero():
    assert _format_coord(0.0) == "0"


def test_format_coord_fractional():
    assert _format_coord(-111.85) == "-111.85"


def test_format_coord_small_positive():
    assert _format_coord(0.5) == "0.5"


# ---------------------------------------------------------------------------
# location_id - PointRelease
# ---------------------------------------------------------------------------


def test_location_id_point_basic():
    r = PointRelease(time="202301011200", longitude=-111.85, latitude=40.77, height=5.0)
    assert r.location_id == "-111.85_40.77_5"


def test_location_id_point_integer_coords():
    r = PointRelease(time="202301011200", longitude=-112.0, latitude=40.0, height=10.0)
    assert r.location_id == "-112_40_10"


def test_location_id_point_fractional_height():
    r = PointRelease(time="202301011200", longitude=-111.85, latitude=40.77, height=2.5)
    assert r.location_id == "-111.85_40.77_2.5"


# ---------------------------------------------------------------------------
# location_id - ColumnRelease
# ---------------------------------------------------------------------------


def test_location_id_column_spells_out_bottom_and_top():
    r = ColumnRelease(
        time="202301011200", longitude=-111.85, latitude=40.77, bottom=5.0, top=50.0
    )
    assert r.location_id == "-111.85_40.77_X5-50"


def test_location_id_column_integer_coords():
    r = ColumnRelease(
        time="202301011200", longitude=-112.0, latitude=40.0, bottom=0.0, top=3000.0
    )
    assert r.location_id == "-112_40_X0-3000"


def test_columns_that_differ_only_in_top_get_different_ids():
    """Two columns at one place and time once shared an id and result files."""
    low, high = (
        ColumnRelease(
            time="202101150600", longitude=-112, latitude=40.5, bottom=0, top=top
        )
        for top in (3000, 5000)
    )
    assert low.id == "202101150600_-112_40.5_X0-3000"
    assert high.id != low.id


# ---------------------------------------------------------------------------
# location_id - height reference
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("make", "agl_id"),
    [
        (
            lambda ref: PointRelease(
                time="202101150600",
                longitude=-112,
                latitude=40.5,
                height=100,
                height_ref=ref,
            ),
            "202101150600_-112_40.5_100",
        ),
        (
            lambda ref: ColumnRelease(
                time="202101150600",
                longitude=-112,
                latitude=40.5,
                bottom=0,
                top=3000,
                height_ref=ref,
            ),
            "202101150600_-112_40.5_X0-3000",
        ),
        (
            lambda ref: MultiPointRelease(
                time="202101150600",
                longitudes=[-112, -112.1],
                latitudes=[40.5, 40.6],
                heights=[100, 200],
                height_ref=ref,
            ),
            None,
        ),
    ],
    ids=["point", "column", "multipoint"],
)
def test_msl_and_agl_releases_get_different_ids(make, agl_id):
    """Releases that differ only in height reference once shared an id."""
    agl, msl = make("agl"), make("msl")
    assert msl.id == agl.id + "msl"
    assert not agl.id.endswith("msl")
    if agl_id is not None:
        assert agl.id == agl_id


# ---------------------------------------------------------------------------
# location_id - MultiPointRelease (SHA-256 hash, order-independent)
# ---------------------------------------------------------------------------


def test_location_id_multipoint_stable():
    lons = [-111.85, -111.86, -111.84]
    lats = [40.77, 40.78, 40.76]
    alts = [5, 5, 5]
    r1 = MultiPointRelease(
        time="202301011200", longitudes=lons, latitudes=lats, heights=alts
    )
    r2 = MultiPointRelease(
        time="202301011200", longitudes=lons, latitudes=lats, heights=alts
    )
    assert r1.location_id == r2.location_id


def test_location_id_multipoint_order_independent():
    r_a = MultiPointRelease(
        time="202301011200",
        longitudes=[-111.85, -111.86],
        latitudes=[40.77, 40.78],
        heights=[5, 5],
    )
    r_b = MultiPointRelease(
        time="202301011200",
        longitudes=[-111.86, -111.85],
        latitudes=[40.78, 40.77],
        heights=[5, 5],
    )
    assert r_a.location_id == r_b.location_id


def test_location_id_multipoint_starts_with_multi():
    r = MultiPointRelease(
        time="202301011200",
        longitudes=[-111.85, -111.86],
        latitudes=[40.77, 40.78],
        heights=[5, 5],
    )
    assert r.location_id.startswith("multi_")


def test_location_id_multipoint_hash_length():
    r = MultiPointRelease(
        time="202301011200",
        longitudes=[-111.85, -111.86],
        latitudes=[40.77, 40.78],
        heights=[5, 5],
    )
    hash_part = r.location_id.replace("multi_", "")
    assert len(hash_part) == 10
    assert all(c in "0123456789abcdef" for c in hash_part)


def test_location_id_multipoint_matches_spec():
    pts = [(-111.85, 40.77, 5), (-111.86, 40.78, 5)]
    pts_sorted = sorted(pts)
    canonical = json.dumps(
        [[round(lon, 5), round(lat, 5), int(zagl)] for lon, lat, zagl in pts_sorted],
        separators=(",", ":"),
    )
    expected_hash = hashlib.sha256(canonical.encode()).hexdigest()[:10]
    r = MultiPointRelease(
        time="202301011200",
        longitudes=[-111.85, -111.86],
        latitudes=[40.77, 40.78],
        heights=[5, 5],
    )
    assert r.location_id == f"multi_{expected_hash}"


def test_location_id_multipoint_differs_for_different_points():
    r_a = MultiPointRelease(
        time="202301011200",
        longitudes=[-111.85, -111.86],
        latitudes=[40.77, 40.78],
        heights=[5, 5],
    )
    r_b = MultiPointRelease(
        time="202301011200",
        longitudes=[-111.85, -111.87],
        latitudes=[40.77, 40.79],
        heights=[5, 5],
    )
    assert r_a.location_id != r_b.location_id


# ---------------------------------------------------------------------------
# PointRelease
# ---------------------------------------------------------------------------


def test_release_id_format(point_release):
    assert point_release.id == "202301011200_-111.85_40.77_5"


def test_release_points_point(point_release):
    assert len(point_release.coords()) == 1


def test_release_points_column(column_release):
    assert len(column_release.coords()) == 2


def test_release_points_multipoint(multipoint_release):
    assert len(multipoint_release.coords()) == 3


def test_release_coordinates(point_release):
    assert point_release.longitude == -111.85
    assert point_release.latitude == 40.77
    assert point_release.height == 5.0
    assert point_release.height_ref == "agl"


def test_release_column_top_bottom(column_release):
    assert column_release.bottom == 5.0
    assert column_release.top == 50.0


def test_point_has_no_bottom():
    r = PointRelease(time="202301011200", longitude=-111.85, latitude=40.77, height=5.0)
    with pytest.raises(AttributeError):
        _ = r.bottom
    with pytest.raises(AttributeError):
        _ = r.top


def test_column_has_no_height():
    r = ColumnRelease(
        time="202301011200", longitude=-111.85, latitude=40.77, bottom=5.0, top=50.0
    )
    with pytest.raises(AttributeError):
        _ = r.height


def test_release_time_iso_string():
    r = PointRelease(
        time="2023-01-01T12:00:00",
        longitude=-111.85,
        latitude=40.77,
        height=5.0,
    )
    assert r.time == dt.datetime(2023, 1, 1, 12, 0)


def test_release_time_compact_string():
    r = PointRelease(
        time="202301011200",
        longitude=-111.85,
        latitude=40.77,
        height=5.0,
    )
    assert r.time == dt.datetime(2023, 1, 1, 12, 0)


def test_release_time_aware_input_normalizes_to_naive_utc():
    r = PointRelease(
        time="2023-01-01T05:00:00-07:00",
        longitude=-111.85,
        latitude=40.77,
        height=5.0,
    )
    assert r.time == dt.datetime(2023, 1, 1, 12, 0)
    assert r.time.tzinfo is None


@pytest.mark.parametrize("text", ["05/07/2023 18:00", "07/15/2023 18:00", "now"])
def test_release_time_text_that_is_not_iso_or_compact_is_refused(text):
    """05/07/2023 was read as 7 May, and refused only when the day was above 12."""
    with pytest.raises(ValueError, match="is not ISO 8601"):
        PointRelease(time=text, longitude=-111.85, latitude=40.77, height=5.0)


def test_read_releases_refuses_a_day_first_time_and_names_the_row():
    text = "time,longitude,latitude,height\n2023-07-15 18:00,-111.8,40.7,10\n05/07/2023 18:00,-111.8,40.7,10\n"
    with pytest.raises(ValueError, match="row 1: time is '05/07/2023 18:00'"):
        read_releases(io.StringIO(text))


def test_read_releases_reads_iso_and_compact_times_with_or_without_an_offset():
    text = (
        "time,longitude,latitude,height\n"
        "2023-07-15 18:00,-111.8,40.7,10\n"
        "202307151900,-111.8,40.7,10\n"
        "2023-07-15T14:00:00-06:00,-111.8,40.7,10\n"
        "2023-07-15T21:00Z,-111.8,40.7,10\n"
    )
    times = [r.time for r in read_releases(io.StringIO(text))]
    assert times == [dt.datetime(2023, 7, 15, h) for h in (18, 19, 20, 21)]


def test_read_releases_refuses_an_empty_time():
    with pytest.raises(ValueError, match="row 0: time is empty"):
        read_releases(io.StringIO("time,longitude,latitude,height\n,-111.8,40.7,10\n"))


def test_release_time_keeps_its_seconds_and_drops_anything_finer():
    # satellite readers give nanosecond times (OCO-2: float seconds since 1970)
    r = PointRelease(
        time=pd.Timestamp("2026-02-08T19:37:37.282009602"),
        longitude=-94.91,
        latitude=29.22,
        height=5.0,
    )
    assert r.time == dt.datetime(2026, 2, 8, 19, 37, 37)


def test_a_release_id_has_seconds_only_when_its_time_does():
    """An id on the minute is the one it always was; seconds add two digits."""
    on_minute = PointRelease(
        time="2024-07-18 12:00", longitude=-111.8, latitude=40.7, height=5
    )
    later = PointRelease(
        time="2024-07-18 12:00:40", longitude=-111.8, latitude=40.7, height=5
    )

    assert on_minute.id == "202407181200_-111.8_40.7_5"
    assert later.id == "20240718120040_-111.8_40.7_5"
    # The id dates the particles, so it must give back the release's own time.
    assert parse_release_id(later.id) == (later.time, "-111.8_40.7_5")
    assert (
        PointRelease(time="20240718120040", longitude=0, latitude=0, height=1).time
        == later.time
    )


def test_two_releases_seconds_apart_at_one_place_are_two_releases():
    table = io.StringIO(
        "time,longitude,latitude,height\n"
        "2024-07-18 12:00:00,-111.8,40.7,5\n"
        "2024-07-18 12:00:40,-111.8,40.7,5\n"
    )
    assert len({r.id for r in read_releases(table)}) == 2


def test_a_release_with_seconds_reads_back_from_csv_as_it_was_made():
    """The CSV holds whole seconds, so a time with a fraction of a second came back unequal."""
    r = PointRelease(
        time="2023-07-15T18:00:30.5", longitude=-111.85, latitude=40.77, height=5
    )
    assert r.time == dt.datetime(2023, 7, 15, 18, 0, 30)
    assert read_releases(io.StringIO(releases_to_csv([r]))) == [r]
    table = io.StringIO(
        "time,longitude,latitude,height\n2023-07-15T18:00:30.5,-111.85,40.77,5\n"
    )
    assert read_releases(table) == [r]


def test_release_equality():
    r1 = PointRelease(
        time="202301011200", longitude=-111.85, latitude=40.77, height=5.0
    )
    r2 = PointRelease(
        time="202301011200", longitude=-111.85, latitude=40.77, height=5.0
    )
    assert r1 == r2


def test_release_inequality_time():
    r1 = PointRelease(
        time="202301011200", longitude=-111.85, latitude=40.77, height=5.0
    )
    r2 = PointRelease(
        time="202301011300", longitude=-111.85, latitude=40.77, height=5.0
    )
    assert r1 != r2


def test_release_inequality_across_types():
    r1 = PointRelease(
        time="202301011200", longitude=-111.85, latitude=40.77, height=5.0
    )
    r2 = ColumnRelease(
        time="202301011200", longitude=-111.85, latitude=40.77, bottom=5.0, top=50.0
    )
    assert r1 != r2


def test_release_init_rejects_missing_time():
    with pytest.raises(ValueError, match="'time' must be provided"):
        PointRelease(time=None, longitude=-111.85, latitude=40.77, height=5.0)


def test_release_init_parses_iso_and_compact_strings():
    r_iso = PointRelease(
        time="2023-01-01T12:00:00", longitude=-111.85, latitude=40.77, height=5.0
    )
    r_compact = PointRelease(
        time="202301011200", longitude=-111.85, latitude=40.77, height=5.0
    )
    expected = dt.datetime(2023, 1, 1, 12, 0)
    assert r_iso.time == expected
    assert r_compact.time == expected


def test_release_eq_non_release_is_false(point_release):
    assert (point_release == object()) is False


def test_release_points_property_yields_points(point_release):
    items = list(point_release.points)
    assert len(items) == 1
    assert hasattr(items[0], "x") and items[0].x == pytest.approx(-111.85)
    assert items[0].y == pytest.approx(40.77)
    assert items[0].z == pytest.approx(5.0)


def test_release_lazy_geometry_point(point_release):
    from shapely import Point

    assert isinstance(point_release.geometry, Point)


def test_release_lazy_geometry_column(column_release):
    from shapely import LineString

    assert isinstance(column_release.geometry, LineString)


def test_release_lazy_geometry_multipoint(multipoint_release):
    from shapely import MultiPoint

    assert isinstance(multipoint_release.geometry, MultiPoint)


def test_release_geometry_without_shapely_names_the_extra(monkeypatch, point_release):
    """A missing shapely says to install the geometry extra."""
    monkeypatch.setitem(sys.modules, "shapely", None)
    with pytest.raises(ImportError, match=r"runtraj\[geometry\]"):
        _ = point_release.geometry


# ---------------------------------------------------------------------------
# Input validation
# ---------------------------------------------------------------------------


def test_longitude_out_of_range_raises():
    with pytest.raises(ValueError, match="longitude"):
        PointRelease(time="202301011200", longitude=200.0, latitude=40.77, height=5.0)


def test_latitude_out_of_range_raises():
    with pytest.raises(ValueError, match="latitude"):
        PointRelease(time="202301011200", longitude=-111.85, latitude=-95.0, height=5.0)


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("longitude", np.nan, "longitude must be a number"),
        ("latitude", np.nan, "latitude must be a number"),
        ("longitude", np.inf, "longitude must be a number"),
        ("height", np.nan, "height must be a finite number"),
        ("height", np.inf, "height must be a finite number"),
    ],
)
def test_a_point_with_a_nan_or_infinite_coordinate_is_refused(field, value, message):
    """A NaN passed the range checks and failed later at ``.id``, naming no field."""
    point = {"longitude": -111.85, "latitude": 40.77, "height": 5.0}
    with pytest.raises(ValueError, match=message):
        PointRelease(time="202301011200", **{**point, field: value})


@pytest.mark.parametrize(("bottom", "top"), [(np.nan, 100.0), (0.0, np.inf)])
def test_a_column_with_a_nan_or_infinite_height_is_refused(bottom, top):
    with pytest.raises(ValueError, match="height must be a finite number"):
        ColumnRelease(
            time="202301011200",
            longitude=-111.85,
            latitude=40.77,
            bottom=bottom,
            top=top,
        )


def test_a_multipoint_release_with_a_nan_point_is_refused():
    with pytest.raises(ValueError, match="longitude must be a number"):
        MultiPointRelease(
            time="202301011200",
            longitudes=[-111.0, np.nan],
            latitudes=[40.0, 40.5],
            heights=[10.0, 20.0],
        )


def test_a_releases_file_with_an_empty_longitude_names_the_row():
    text = "time,longitude,latitude,height\n2023-07-15 18:00,-111.8,40.7,10\n2023-07-15 18:00,,40.7,10\n"
    with pytest.raises(ValueError, match="row 1: longitude must be a number"):
        read_releases(io.StringIO(text))


def test_negative_agl_height_raises():
    with pytest.raises(ValueError, match="AGL heights"):
        PointRelease(
            time="202301011200", longitude=-111.85, latitude=40.77, height=-1.0
        )


def test_negative_msl_height_is_allowed():
    r = PointRelease(
        time="202301011200",
        longitude=-111.85,
        latitude=40.77,
        height=-50.0,
        height_ref="msl",
    )
    assert r.height == -50.0
    assert r.height_ref == "msl"


def test_column_bottom_ge_top_raises():
    with pytest.raises(ValueError, match="bottom"):
        ColumnRelease(
            time="202301011200", longitude=-111.85, latitude=40.77, bottom=50.0, top=5.0
        )


def test_column_bottom_eq_top_raises():
    with pytest.raises(ValueError, match="bottom"):
        ColumnRelease(
            time="202301011200", longitude=-111.85, latitude=40.77, bottom=5.0, top=5.0
        )


def test_multipoint_length_mismatch_raises():
    with pytest.raises(ValueError, match="same length"):
        MultiPointRelease(
            time="202301011200",
            longitudes=[-111.85, -111.86],
            latitudes=[40.77],
            heights=[5.0, 5.0],
        )


# ---------------------------------------------------------------------------
# isinstance type checks
# ---------------------------------------------------------------------------


def test_isinstance_point(point_release):
    assert isinstance(point_release, PointRelease)


def test_isinstance_column(column_release):
    assert isinstance(column_release, ColumnRelease)


def test_isinstance_multipoint(multipoint_release):
    assert isinstance(multipoint_release, MultiPointRelease)


# ---------------------------------------------------------------------------
# Release.from_points
# ---------------------------------------------------------------------------


def test_release_from_points_single_makes_point():
    r = Release.from_points("202301011200", [(-111.85, 40.77, 5)])
    assert isinstance(r, PointRelease)
    assert r.location_id == "-111.85_40.77_5"


def test_release_from_points_two_same_xy_makes_column():
    r = Release.from_points("202301011200", [(-111.85, 40.77, 5), (-111.85, 40.77, 50)])
    assert isinstance(r, ColumnRelease)
    assert r.location_id.endswith("_X5-50")


def test_release_from_points_two_different_xy_makes_multipoint():
    r = Release.from_points("202301011200", [(-111.85, 40.77, 5), (-111.86, 40.78, 5)])
    assert isinstance(r, MultiPointRelease)


@pytest.mark.parametrize(
    "release",
    [
        PointRelease(time="2021-01-15 12:00", longitude=10.0, latitude=50.0, height=10),
        PointRelease(
            time="2021-01-15 12:00", longitude=-111.85, latitude=40.77, height=5
        ),
        ColumnRelease(
            time="2021-01-15 12:00", longitude=-111.85, latitude=40.77, bottom=0, top=50
        ),
        MultiPointRelease(
            time="2021-01-15 12:00",
            longitudes=[-111.85, -111.86],
            latitudes=[40.77, 40.78],
            heights=[5, 5],
        ),
    ],
)
def test_release_from_points_takes_back_coords(release):
    """``coords()`` is (lon, lat, alt), so ``from_points`` rebuilds the same release."""
    assert release.coords()[0][:2] == (release.points[0].x, release.points[0].y)
    assert Release.from_points(release.time, release.coords()) == release


def test_release_from_points_empty_raises():
    with pytest.raises(ValueError, match="least one"):
        Release.from_points("202301011200", [])


def test_release_from_points_column_sorts_bottom_top():
    r = Release.from_points("202301011200", [(-111.85, 40.77, 50), (-111.85, 40.77, 5)])
    assert isinstance(r, ColumnRelease)
    assert r.bottom == 5.0
    assert r.top == 50.0


# ---------------------------------------------------------------------------
# Release.from_dict round-trips
# ---------------------------------------------------------------------------


def test_release_from_dict_point_round_trip():
    r = PointRelease(time="202301011200", longitude=-111.85, latitude=40.77, height=5.0)
    r2 = Release.from_dict(r.to_dict())
    assert isinstance(r2, PointRelease)
    assert r2 == r


def test_release_from_dict_column_round_trip():
    r = ColumnRelease(
        time="202301011200", longitude=-111.85, latitude=40.77, bottom=5.0, top=50.0
    )
    r2 = Release.from_dict(r.to_dict())
    assert isinstance(r2, ColumnRelease)
    assert r2 == r


def test_release_from_dict_multipoint_round_trip():
    r = MultiPointRelease(
        time="202301011200",
        longitudes=[-111.85, -111.86],
        latitudes=[40.77, 40.78],
        heights=[5.0, 5.0],
    )
    r2 = Release.from_dict(r.to_dict())
    assert isinstance(r2, MultiPointRelease)
    assert r2 == r


# ---------------------------------------------------------------------------
# read_releases
# ---------------------------------------------------------------------------


def test_read_releases_basic(tmp_path):
    csv = tmp_path / "releases.csv"
    csv.write_text(
        "time,latitude,longitude,height\n2023-01-01 12:00:00,40.77,-111.85,5.0\n"
    )
    releases = read_releases(csv)
    assert len(releases) == 1
    assert isinstance(releases[0], PointRelease)
    assert releases[0].latitude == 40.77
    assert releases[0].longitude == -111.85
    assert releases[0].height == 5.0
    assert releases[0].height_ref == "agl"


def test_read_releases_multiple_rows(tmp_path):
    csv = tmp_path / "releases.csv"
    csv.write_text(
        "time,latitude,longitude,height\n"
        "2023-01-01 12:00:00,40.77,-111.85,5.0\n"
        "2023-01-01 13:00:00,40.78,-111.86,5.0\n"
    )
    releases = read_releases(csv)
    assert len(releases) == 2


def test_read_releases_multipoint_via_group(tmp_path):
    csv = tmp_path / "releases.csv"
    csv.write_text(
        "time,latitude,longitude,height,group\n"
        "2023-01-01 12:00:00,40.77,-111.85,5.0,0\n"
        "2023-01-01 12:00:00,40.78,-111.86,5.0,0\n"
        "2023-01-01 13:00:00,40.79,-111.87,5.0,1\n"
    )
    releases = read_releases(csv)
    assert len(releases) == 2
    assert isinstance(releases[0], MultiPointRelease)
    assert len(releases[0].coords()) == 2


def test_blank_group_cell_is_a_release_of_its_own():
    csv = """time,longitude,latitude,height,group
2024-01-15 18:00,-111.85,40.77,10,
2024-01-15 18:00,-112.00,40.50,10,
2024-01-15 18:00,-111.90,40.70,0,col
2024-01-15 18:00,-111.90,40.70,3000,col
"""
    releases = read_releases(io.StringIO(csv))
    assert [type(r) for r in releases] == [PointRelease, PointRelease, ColumnRelease]


def test_blank_group_rows_at_different_times_are_separate_releases():
    csv = """time,longitude,latitude,height,group
2024-01-15 18:00,-111.85,40.77,10,
2024-01-15 19:00,-112.00,40.50,10,
"""
    assert len(read_releases(io.StringIO(csv))) == 2


def test_read_releases_group_with_mixed_times_raises(tmp_path):
    csv = tmp_path / "releases.csv"
    csv.write_text(
        "time,latitude,longitude,height,group\n"
        "2023-01-01 12:00:00,40.77,-111.85,5.0,0\n"
        "2023-01-01 13:00:00,40.78,-111.86,5.0,0\n"
    )
    with pytest.raises(ValueError, match="same release time"):
        read_releases(csv)


def test_read_releases_alt_column_names(tmp_path):
    csv = tmp_path / "releases.csv"
    csv.write_text(
        "time,latitude,longitude,height\n2023-01-01 12:00:00,40.77,-111.85,5.0\n"
    )
    releases = read_releases(csv)
    assert len(releases) == 1
    assert releases[0].latitude == 40.77


def test_a_zmsl_column_names_height_and_height_ref(tmp_path):
    """A zmsl column was read as heights above sea level; read as height now, it would be above ground."""
    csv = tmp_path / "releases.csv"
    csv.write_text(
        "time,latitude,longitude,zmsl\n2023-01-01 12:00:00,40.77,-111.85,1500.0\n"
    )
    with pytest.raises(
        ValueError, match="'zmsl'.*Rename it to 'height', and add a height_ref"
    ):
        read_releases(csv)


# ---------------------------------------------------------------------------
# MultiPointRelease - points at one location
# ---------------------------------------------------------------------------


def test_multipoint_may_stack_heights_at_one_location(tmp_path):
    """Another transport model may run it; HYSPLIT refuses it (tests/models/hysplit)."""
    release = MultiPointRelease(
        time="202508110440",
        longitudes=[-76.68869] * 5,
        latitudes=[37.76396] * 5,
        heights=[100.0, 200.0, 300.0, 400.0, 500.0],
    )
    path = tmp_path / "releases.csv"
    write_releases([release], path)

    assert read_releases(path) == [release]


def test_multipoint_of_two_points_at_one_location_is_a_column():
    """releases.csv reads two rows at one location as a column, so the class refuses them."""
    with pytest.raises(ValueError, match="is a ColumnRelease in releases.csv"):
        MultiPointRelease(
            time="202301011200",
            longitudes=[-111.85, -111.85],
            latitudes=[40.77, 40.77],
            heights=[100.0, 200.0],
        )


def test_two_points_apart_by_less_than_5_decimals_are_a_multipoint(tmp_path):
    """The class and releases.csv compare the two locations exactly."""
    release = MultiPointRelease(
        time="202301011200",
        longitudes=[-111.850001, -111.85],
        latitudes=[40.77, 40.77],
        heights=[100.0, 200.0],
    )
    path = tmp_path / "releases.csv"
    write_releases([release], path)

    assert read_releases(path) == [release]


# ---------------------------------------------------------------------------
# releases_to_csv / write_releases round trips
# ---------------------------------------------------------------------------


def test_releases_to_csv_header_and_rows(point_release, column_release):
    text = releases_to_csv([point_release, column_release])
    lines = text.splitlines()

    assert lines[0] == "group,time,longitude,latitude,height,height_ref"
    # One row per constituent point: 1 (point) + 2 (column).
    assert len(lines) == 1 + 1 + 2
    assert [line.split(",")[0] for line in lines[1:]] == ["0", "1", "1"]
    assert all(line.endswith(",agl") for line in lines[1:])


def test_releases_to_csv_empty_has_only_header():
    assert releases_to_csv([]).splitlines() == [
        "group,time,longitude,latitude,height,height_ref"
    ]


def test_write_releases_round_trip_point(tmp_path, point_release):
    path = write_releases([point_release], tmp_path / "releases.csv")
    assert path == tmp_path / "releases.csv"
    assert read_releases(path) == [point_release]


def test_write_releases_round_trip_keeps_every_digit_of_a_coordinate(tmp_path):
    """On pandas 2 the default float parser read this longitude one unit off in the last place."""
    release = PointRelease(
        time="2023-07-15 18:00",
        longitude=-112.77728611209807,
        latitude=40.77,
        height=5,
    )
    loaded = read_releases(write_releases([release], tmp_path / "r.csv"))
    assert loaded[0].id == release.id


def test_write_releases_round_trip_column(tmp_path, column_release):
    loaded = read_releases(write_releases([column_release], tmp_path / "r.csv"))
    assert loaded == [column_release]
    assert isinstance(loaded[0], ColumnRelease)


def test_write_releases_round_trip_multipoint(tmp_path, multipoint_release):
    loaded = read_releases(write_releases([multipoint_release], tmp_path / "r.csv"))
    assert loaded == [multipoint_release]
    assert isinstance(loaded[0], MultiPointRelease)


def test_write_releases_round_trip_mixed_preserves_order_and_types(
    tmp_path, point_release, column_release, multipoint_release
):
    original = [multipoint_release, point_release, column_release]
    loaded = read_releases(write_releases(original, tmp_path / "r.csv"))

    assert loaded == original
    assert [type(r) for r in loaded] == [
        MultiPointRelease,
        PointRelease,
        ColumnRelease,
    ]


def test_write_releases_round_trip_preserves_msl_reference(tmp_path):
    original = [
        PointRelease(
            time="202301011200",
            longitude=-111.85,
            latitude=40.77,
            height=1500.0,
            height_ref="msl",
        ),
        ColumnRelease(
            time="202301011200",
            longitude=-111.85,
            latitude=40.77,
            bottom=1300.0,
            top=1800.0,
            height_ref="msl",
        ),
    ]
    loaded = read_releases(write_releases(original, tmp_path / "r.csv"))
    assert loaded == original
    assert all(r.height_ref == "msl" for r in loaded)


def test_write_releases_creates_parent_directories(tmp_path, point_release):
    path = write_releases([point_release], tmp_path / "nested" / "dir" / "r.csv")
    assert path.is_file()
    assert read_releases(path) == [point_release]


def test_read_releases_keeps_extra_columns_as_attrs(tmp_path):
    csv = tmp_path / "releases.csv"
    csv.write_text(
        "time,latitude,longitude,height,group,Scene,note\n"
        "2023-01-01 12:00:00,40.77,-111.85,5.0,0,A,\n"
        "2023-01-01 12:00:00,40.78,-111.86,5.0,0,A,\n"
        "2023-01-01 13:00:00,40.79,-111.87,5.0,1,B,hello\n"
    )
    multi, point = read_releases(csv)
    assert isinstance(multi, MultiPointRelease)
    assert multi.attrs == {"Scene": "A", "note": None}
    assert point.attrs == {"Scene": "B", "note": "hello"}


def test_release_attrs_round_trip_through_csv(tmp_path, point_release, column_release):
    from runtraj.releases.table import append_releases_csv, releases_to_csv

    labelled = point_release.model_copy(update={"attrs": {"scene": "A"}})
    text = releases_to_csv([labelled, column_release])
    assert text.splitlines()[0].endswith(",height_ref,scene")
    back = read_releases(io.StringIO(text))
    assert back[0].attrs == {"scene": "A"}
    assert back[1].attrs == {"scene": None}

    extra = PointRelease(
        time="2023-02-01 00:00",
        longitude=-111.0,
        latitude=40.0,
        height=1.0,
        attrs={"scene": "C", "ignored": 1},
    )
    grown = read_releases(io.StringIO(append_releases_csv(text, [extra])))
    assert grown[-1].attrs == {"scene": "C", "ignored": 1}
    assert grown[0].attrs == {"scene": "A", "ignored": None}


def test_a_label_column_of_plain_numbers_is_read_as_numbers():
    csv = "time,longitude,latitude,height,elev,n\n2023-07-01 12:00,-111.9,40.7,10,1.50,-3\n"
    attrs = read_releases(io.StringIO(csv))[0].attrs
    assert attrs == {"elev": 1.5, "n": -3}
    assert isinstance(attrs["n"], int)


def test_a_label_column_of_floats_as_python_writes_them_is_read_as_numbers():
    csv = (
        "time,longitude,latitude,height,weight,mixed\n"
        "2023-07-01 12:00,-111.9,40.7,10,0.3333333333333333,5\n"
        "2023-07-02 12:00,-111.9,40.7,10,1e-05,1e-05\n"
    )
    first, second = (r.attrs for r in read_releases(io.StringIO(csv)))
    assert (first["weight"], second["weight"]) == (1 / 3, 1e-05)
    assert (first["mixed"], second["mixed"]) == (5, 1e-05)


def test_floats_and_booleans_survive_a_csv_round_trip():
    attrs = [
        {"weight": 1 / 3, "tower": True, "small": 1e-05},
        {"weight": 0.5, "tower": False, "small": 2.5},
    ]
    releases = [
        PointRelease(
            time=dt.datetime(2023, 7, 1, h),
            longitude=-111.9,
            latitude=40.7,
            height=10.0,
            attrs=a,
        )
        for h, a in enumerate(attrs)
    ]
    read = read_releases(io.StringIO(releases_to_csv(releases)))
    assert [r.attrs for r in read] == attrs
    assert all(type(r.attrs["tower"]) is bool for r in read)


def test_a_float_label_column_with_an_empty_value_keeps_it_empty():
    csv = (
        "time,longitude,latitude,height,weight\n"
        "2023-07-01 12:00,-111.9,40.7,10,0.3333333333333333\n"
        "2023-07-02 12:00,-111.9,40.7,10,\n"
    )
    assert [r.attrs for r in read_releases(io.StringIO(csv))] == [
        {"weight": 1 / 3},
        {"weight": None},
    ]


def test_appended_float_and_boolean_labels_read_back_with_their_type():
    first = PointRelease(
        time=dt.datetime(2023, 7, 1, 12),
        longitude=-111.9,
        latitude=40.7,
        height=10.0,
        attrs={"weight": 0.5, "tower": False},
    )
    second = first.model_copy(
        update={
            "time": dt.datetime(2023, 7, 2, 12),
            "attrs": {"weight": 1 / 3, "tower": True},
        }
    )
    text = append_releases_csv(releases_to_csv([first]), [second])
    assert [r.attrs for r in read_releases(io.StringIO(text))] == [
        first.attrs,
        second.attrs,
    ]


def test_a_boolean_label_column_with_an_empty_value_keeps_it_empty():
    csv = (
        "time,longitude,latitude,height,tower\n"
        "2023-07-01 12:00,-111.9,40.7,10,True\n"
        "2023-07-02 12:00,-111.9,40.7,10,\n"
    )
    assert [r.attrs for r in read_releases(io.StringIO(csv))] == [
        {"tower": True},
        {"tower": None},
    ]


@pytest.mark.parametrize(
    "text",
    [
        "001",
        "1e5",
        "+5",
        "inf",
        ".5",
        "12345678901234567890",
        "true",
        "TRUE",
        "1E-05",
        "1e-5",
        "1e+05",
        "1.0e-05",
        "1e400",
    ],
)
def test_a_label_that_is_not_a_plain_number_is_read_as_the_text_written(text):
    """One such value makes the whole column text, as written."""
    csv = (
        "time,longitude,latitude,height,site\n"
        f"2023-07-01 12:00,-111.9,40.7,10,{text}\n"
        "2023-07-02 12:00,-111.9,40.7,10,12\n"
    )
    assert [r.attrs for r in read_releases(io.StringIO(csv))] == [
        {"site": text},
        {"site": "12"},
    ]


# ---------------------------------------------------------------------------
# Releases as frozen models
# ---------------------------------------------------------------------------


def test_releases_are_frozen_values(point_release):
    from pydantic import ValidationError

    with pytest.raises(ValidationError, match="frozen"):
        point_release.height = 20.0
    twin = PointRelease(
        time=point_release.time,
        longitude=point_release.longitude,
        latitude=point_release.latitude,
        height=point_release.height,
    )
    assert twin == point_release and hash(twin) == hash(point_release)
    assert len({twin, point_release}) == 1


def test_attrs_do_not_count_for_equality_or_the_dict(point_release):
    labelled = point_release.model_copy(update={"attrs": {"site": "WBB"}})
    assert labelled == point_release
    assert hash(labelled) == hash(point_release)
    assert "attrs" not in labelled.to_dict()
    assert labelled.id == point_release.id


def test_unknown_field_is_rejected():
    from pydantic import ValidationError

    with pytest.raises(ValidationError, match="altitude"):
        Release.from_dict(
            {
                "kind": "point",
                "time": "2023-01-01T12:00:00",
                "longitude": -111.85,
                "latitude": 40.77,
                "height": 5,
                "altitude": 5,
            }
        )


def test_from_dict_needs_the_kind_key():
    """A dict without ``kind``, such as the ``type`` form older versions wrote, is refused."""
    old = {
        "type": "ColumnRelease",
        "time": "2023-01-01T12:00:00",
        "longitude": -111.85,
        "latitude": 40.77,
        "bottom": 0.0,
        "top": 3000.0,
        "height_ref": "agl",
    }
    with pytest.raises(ValueError, match="'kind'"):
        Release.from_dict(old)
    r = Release.from_dict(
        {**{k: v for k, v in old.items() if k != "type"}, "kind": "column"}
    )
    assert isinstance(r, ColumnRelease) and r.top == 3000.0
    assert Release.from_dict(r.to_dict()) == r


def test_parse_release_id_splits_time_and_location(
    point_release, column_release, multipoint_release
):
    from runtraj.releases import parse_release_id

    for r in (point_release, column_release, multipoint_release):
        assert parse_release_id(r.id) == (r.time, r.location_id)
    for bad in ("nope", "202301011200", "202301011200_", "202313011200_-111_40_5"):
        with pytest.raises(ValueError):
            parse_release_id(bad)


# ---------------------------------------------------------------------------
# Multipoint ids and height
# ---------------------------------------------------------------------------


def _multi(alts, **kwargs):
    return MultiPointRelease(
        time="2023-01-01 12:00",
        longitudes=[-111.85, -111.86],
        latitudes=[40.77, 40.78],
        heights=alts,
        **kwargs,
    )


def test_multipoint_ids_tell_sub_metre_heights_apart():
    """Heights under a metre apart used to hash the same and share result files."""
    low, high = _multi([10.2, 500.0]), _multi([10.9, 500.0])
    assert low != high
    assert low.id != high.id
    assert _multi([10.2, 500.0]).id == low.id


def test_multipoint_id_of_whole_metre_heights_is_unchanged():
    """Whole-metre heights keep the id earlier versions gave them."""
    import hashlib
    import json

    r = _multi([4.0, 4.0])
    legacy = json.dumps(
        sorted([[-111.85, 40.77, 4], [-111.86, 40.78, 4]]), separators=(",", ":")
    )
    assert r.location_id == "multi_" + hashlib.sha256(legacy.encode()).hexdigest()[:10]


def test_releases_that_share_an_id_are_refused():
    """Two releases closer than the id resolves would overwrite each other."""
    from runtraj.releases.table import check_distinct_ids

    a, b = _multi([10.001, 500.0]), _multi([10.004, 500.0])
    assert a != b and a.id == b.id
    with pytest.raises(ValueError, match="share the id"):
        check_distinct_ids([a, b])
    check_distinct_ids([a, _multi([10.001, 500.0])])  # the same release twice is fine

    text = releases_to_csv([a, b])
    with pytest.raises(ValueError, match="share the id"):
        read_releases(io.StringIO(text))


# ---------------------------------------------------------------------------
# The release table
# ---------------------------------------------------------------------------


def test_frame_has_a_row_per_release_point(
    point_release, column_release, multipoint_release
):
    from runtraj.releases import releases_from_frame, releases_to_frame

    releases = [
        point_release.model_copy(update={"attrs": {"site": "WBB"}}),
        column_release,
        multipoint_release,
    ]
    frame = releases_to_frame(releases)
    assert list(frame.columns) == [
        "group",
        "time",
        "longitude",
        "latitude",
        "height",
        "height_ref",
        "site",
    ]
    assert len(frame) == 1 + 2 + len(multipoint_release.coords())
    assert frame["group"].tolist()[:3] == [0, 1, 1]
    assert str(frame["time"].dtype).startswith("datetime64")

    back = releases_from_frame(frame)
    assert back == releases
    assert back[0].attrs == {"site": "WBB"}
    assert releases_to_frame([]).empty


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("long", "longitude"),
        ("lon", "longitude"),
        ("LON", "longitude"),
        ("lati", "latitude"),
        ("lat", "latitude"),
        ("zagl", "height"),
        ("z", "height"),
        ("Time", "time"),
        ("altitude", "height"),
        ("altitude_ref", "height_ref"),
    ],
)
def test_a_release_column_under_another_name_is_refused(old, new):
    from runtraj.releases import releases_from_frame

    frame = pd.DataFrame(
        {
            "time": ["2023-01-01 12:00"],
            "longitude": [-111.85],
            "latitude": [40.77],
            "height": [10.0],
            "height_ref": ["agl"],
        }
    ).rename(columns={new: old})
    with pytest.raises(ValueError, match=f"'{old}'.*Rename it to '{new}'"):
        releases_from_frame(frame)


# ---------------------------------------------------------------------------
# Appending keeps the height reference
# ---------------------------------------------------------------------------


def test_append_msl_release_to_plain_height_file_keeps_its_reference():
    """An MSL release appended to a file with no reference column read back as AGL."""
    from runtraj.releases.table import append_releases_csv

    text = "time,longitude,latitude,height\n2023-01-01 12:00:00,-111.85,40.77,5\n"
    msl = PointRelease(
        time="2023-01-02 12:00",
        longitude=-111.9,
        latitude=40.7,
        height=1500.0,
        height_ref="msl",
    )

    grown = append_releases_csv(text, [msl])

    assert grown.splitlines()[0] == "time,longitude,latitude,height,height_ref"
    assert grown.splitlines()[1] == "2023-01-01 12:00:00,-111.85,40.77,5,agl"
    first, second = read_releases(io.StringIO(grown))
    assert first.height_ref == "agl"
    assert second == msl and second.height_ref == "msl"


def test_append_agl_release_leaves_a_plain_file_without_the_column():
    from runtraj.releases.table import append_releases_csv

    text = (
        "time,longitude,latitude,height,site\n2023-01-01 12:00:00,-111.85,40.77,5,WBB\n"
    )
    agl = PointRelease(
        time="2023-01-02 12:00",
        longitude=-111.9,
        latitude=40.7,
        height=10.0,
        attrs={"site": "UOU"},
    )

    grown = append_releases_csv(text, [agl])

    assert grown.splitlines()[0] == "time,longitude,latitude,height,site"
    assert grown.splitlines()[1] == "2023-01-01 12:00:00,-111.85,40.77,5,WBB"
    assert grown.splitlines()[2] == "2023-01-02 12:00:00,-111.9,40.7,10.0,UOU"


def test_append_to_a_file_with_an_old_column_name_is_refused():
    from runtraj.releases.table import append_releases_csv

    text = "time,longitude,latitude,zagl\n2023-01-01 12:00:00,-111.85,40.77,5\n"
    release = PointRelease(
        time="2023-01-02 12:00", longitude=-111.9, latitude=40.7, height=10.0
    )
    with pytest.raises(ValueError, match="'zagl'.*Rename it to 'height'"):
        append_releases_csv(text, [release])


# ---------------------------------------------------------------------------
# Reading a table without building releases
# ---------------------------------------------------------------------------


def test_release_rows_ids_match_the_releases(
    point_release, column_release, multipoint_release
):
    """The table's ids come from the same rules as release.id, for every kind."""
    from runtraj.releases.table import (
        release_rows,
        releases_from_rows,
        releases_to_frame,
    )

    sub_metre = MultiPointRelease(
        time="2023-01-01 13:00",
        longitudes=[-111.85, -111.86],
        latitudes=[40.77, 40.78],
        heights=[10.25, 500.0],
        height_ref="msl",
    )
    msl_point = point_release.model_copy(update={"height_ref": "msl"})
    msl_column = column_release.model_copy(update={"height_ref": "msl"})
    releases = [
        point_release,
        column_release,
        multipoint_release,
        sub_metre,
        msl_point,
        msl_column,
    ]

    rows = release_rows(releases_to_frame(releases))

    first = rows.drop_duplicates("release")
    assert first["release"].tolist() == [r.id for r in releases]
    assert first["kind"].tolist() == [
        "point",
        "column",
        "multipoint",
        "multipoint",
        "point",
        "column",
    ]
    assert first["location"].tolist() == [r.location_id for r in releases]
    assert releases_from_rows(rows) == releases


def test_release_rows_column_id_does_not_depend_on_row_order():
    """A column listed top row first gets the id its release has."""
    from runtraj.releases.table import release_rows

    frame = pd.DataFrame(
        {
            "group": [1, 1],
            "time": ["2021-01-15 06:00", "2021-01-15 06:00"],
            "longitude": [-112.0, -112.0],
            "latitude": [40.5, 40.5],
            "height": [3000.0, 0.0],
        }
    )
    rows = release_rows(frame)
    assert set(rows["release"]) == {"202101150600_-112_40.5_X0-3000"}


def test_release_rows_checks_every_row_without_building(tmp_path):
    from runtraj.releases.table import release_rows

    def table(**columns):
        base = {
            "time": ["2023-01-01 12:00"],
            "longitude": [-111.85],
            "latitude": [40.77],
            "height": [5.0],
        }
        return pd.DataFrame({**base, **columns})

    with pytest.raises(ValueError, match="row 0: latitude must be a number within"):
        release_rows(table(latitude=[95.0]))
    with pytest.raises(ValueError, match="AGL heights must be >= 0"):
        release_rows(table(height=[-1.0]))
    with pytest.raises(ValueError, match="column named \\['kind'\\]"):
        release_rows(table(kind=["tower"]))
    column = pd.DataFrame(
        {
            "group": [7, 7],
            "time": ["2023-01-01 12:00"] * 2,
            "longitude": [-111.85] * 2,
            "latitude": [40.77] * 2,
            "height": [5.0, 5.0],
        }
    )
    with pytest.raises(ValueError, match="group=7: 'bottom' must be less than 'top'"):
        release_rows(column)


def test_a_release_listed_twice_is_kept_once(point_release):
    from runtraj.releases.table import release_rows, releases_to_frame

    rows = release_rows(releases_to_frame([point_release, point_release]))

    assert rows["release"].tolist() == [point_release.id]


def test_many_releases_listed_twice_are_checked_quickly():
    """Each repeated id was built through a mask over the whole table: 31 s here."""
    import time

    from runtraj.releases.table import release_rows

    once = pd.DataFrame(
        {
            "time": pd.date_range("2024-01-01", periods=10_000, freq="h"),
            "longitude": -111.85,
            "latitude": 40.77,
            "height": 5.0,
        }
    )
    start = time.perf_counter()
    rows = release_rows(pd.concat([once, once], ignore_index=True))
    assert time.perf_counter() - start < 10
    assert rows["release"].is_unique and len(rows) == 10_000


def test_a_repeated_id_among_many_still_names_two_different_releases():
    from runtraj.releases.table import release_rows, releases_to_frame

    a, b = _multi([10.001, 500.0]), _multi([10.004, 500.0])
    points = [
        PointRelease(
            time=dt.datetime(2024, 1, 1, h),
            longitude=-111.85,
            latitude=40.77,
            height=5,
        )
        for h in range(3)
    ]
    frame = releases_to_frame([*points, a, *points, b])

    with pytest.raises(ValueError, match="share the id"):
        release_rows(frame)


def test_releases_from_checked_rows_are_not_checked_again(
    monkeypatch, point_release, column_release, multipoint_release
):
    """The table runs a release's checks once; building from its rows skips them."""
    import runtraj.releases.models as models
    from runtraj.releases.table import (
        release_rows,
        releases_from_rows,
        releases_to_frame,
    )

    releases = [point_release, column_release, multipoint_release]
    rows = release_rows(releases_to_frame(releases))

    def refuse(*args, **kwargs):
        raise AssertionError("a checked row was checked again")

    monkeypatch.setattr(models, "point_errors", refuse)
    built = releases_from_rows(rows)

    assert built == releases
    assert [r.id for r in built] == [r.id for r in releases]
    assert [r.geometry.geom_type for r in built] == [
        "Point",
        "LineString",
        "MultiPoint",
    ]


def _multipoint_location_as_first_written(lons, lats, alts, height_ref):
    """The multipoint id as it was first written, kept to check the faster one."""

    def hash_height(alt):
        rounded = round(alt, 2)
        return int(rounded) if rounded == int(rounded) else rounded

    points = sorted(zip(lons, lats, alts, strict=True))
    canonical = json.dumps(
        [
            [round(float(lon), 5), round(float(lat), 5), hash_height(float(alt))]
            for lon, lat, alt in points
        ],
        separators=(",", ":"),
    )
    digest = hashlib.sha256(canonical.encode()).hexdigest()[:10]
    return f"multi_{digest}{'msl' if height_ref == 'msl' else ''}"


def test_multipoint_ids_are_the_same_as_first_written():
    """Ids name result files, so the faster id must give the same bytes."""
    from runtraj.releases.models import _multipoint_location, _multipoint_locations

    rng = np.random.default_rng(148)
    groups, lons, lats, alts, refs = [], [], [], [], []
    for g in range(300):
        n = int(rng.integers(2, 40))
        lon = -112 + rng.uniform(-1, 1, n)
        lat = 40.7 + rng.uniform(-1, 1, n)
        alt = rng.choice([rng.uniform(0, 3000, n), np.round(rng.uniform(0, 3000, n))])
        if g % 3 == 0:
            # Values on and next to the rounding halves, and repeated points.
            lon = np.round(lon, 5) + 0.000005 * rng.choice([-1, 1], n)
            alt = np.round(alt, 2) + 0.005
            lon[1:] = np.where(rng.random(n - 1) < 0.2, lon[0], lon[1:])
        groups += [g] * n
        lons += lon.tolist()
        lats += lat.tolist()
        alts += alt.tolist()
        refs.append("msl" if g % 2 else "agl")

    found = _multipoint_locations(np.array(groups), lons, lats, alts, refs)
    g = np.array(groups)
    for group, location in found.items():
        mine = g == group
        args = (
            np.array(lons)[mine].tolist(),
            np.array(lats)[mine].tolist(),
            np.array(alts)[mine].tolist(),
            refs[group],
        )
        assert location == _multipoint_location_as_first_written(*args)
        assert location == _multipoint_location(*args)


@pytest.mark.parametrize("name", ["alt_ref", "height_reference", "ref"])
def test_a_misnamed_height_ref_column_is_refused(name):
    """Kept as a label, it left 1500 m above sea level as 1500 m above ground."""
    text = f"time,longitude,latitude,height,{name}\n2023-07-15 18:00,-111.8,40.7,1500,MSL\n"
    with pytest.raises(ValueError, match=f"'{name}'.*Did you mean 'height_ref'"):
        read_releases(io.StringIO(text))


def test_a_label_column_that_is_not_a_reference_is_kept():
    text = "time,longitude,latitude,height,site,height_ref,note\n2023-07-15 18:00,-111.8,40.7,1500,WBB,msl,agl\n"
    (release,) = read_releases(io.StringIO(text))
    assert release.height_ref == "msl"
    assert release.attrs == {"site": "WBB", "note": "agl"}


def test_a_table_of_numeric_times_is_refused():
    from runtraj.releases.table import release_rows

    frame = pd.DataFrame(
        {
            "time": [202307151800],
            "longitude": [-111.8],
            "latitude": [40.7],
            "height": [10.0],
        }
    )
    with pytest.raises(ValueError, match="row 0: time must be ISO 8601.*the number"):
        release_rows(frame)


def test_a_table_of_datetimes_with_a_missing_one_names_the_row():
    from runtraj.releases.table import release_rows

    frame = pd.DataFrame(
        {
            "time": pd.to_datetime(["2023-07-15 18:00", None]),
            "longitude": [-111.8, -111.7],
            "latitude": [40.7, 40.7],
            "height": [10.0, 10.0],
        }
    )
    with pytest.raises(ValueError, match="row 1: time is empty"):
        release_rows(frame)


def test_read_releases_takes_a_release_listed_twice_with_the_same_labels(tmp_path):
    path = tmp_path / "releases.csv"
    row = "2023-07-15 18:00,-111.848,40.766,10,WBB\n"
    path.write_text("time,longitude,latitude,height,site\n" + row + row)
    assert len(read_releases(path)) == 1


@pytest.mark.parametrize(
    ("points", "message"),
    [
        (dict(longitudes=[], latitudes=[], heights=[]), "at least one point"),
        (
            dict(
                longitudes=[[-111.80, -111.81], [-111.82, -111.83]],
                latitudes=[[40.70, 40.71], [40.72, 40.73]],
                heights=[0, 0, 0, 0],
            ),
            "1-D",
        ),
        (dict(longitudes="-111.8", latitudes=[40.7], heights=[10]), "text"),
    ],
    ids=["empty", "2-D", "text"],
)
def test_multipoint_release_refuses_points_that_are_not_a_list(points, message):
    with pytest.raises(ValueError, match=message):
        MultiPointRelease(time="2023-07-15 18:00", **points)


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("", "releases.csv is empty"),
        (
            "time,longitude,latitude,elevation\n2023-07-15 18:00,-111.8,40.7,10\n",
            "no height column; its columns are.*'elevation'",
        ),
        (
            "time,longitude,latitude,altitude\n2023-07-15 18:00,-111.8,40.7,1500\n",
            "'altitude'.*Rename it to 'height', and set height_ref to msl if the "
            "values are above sea level.*GPS altitude",
        ),
        (
            "time,longitude,latitude,height,altitude_ref\n"
            "2023-07-15 18:00,-111.8,40.7,1500,msl\n",
            "'altitude_ref'.*Rename it to 'height_ref'",
        ),
        (
            "time,longitude,latitude,height,zagl\n"
            "2023-07-15 18:00,-111.8,40.7,10,500\n",
            "'zagl'.*Rename it to 'height'",
        ),
        (
            "time,longitude,latitude,height\n"
            "2023-07-15 18:00,-111.8,40.7,10\n"
            "2023-07-15 18:00,-111.8,40.7,ten\n",
            "row 1: height must be a number; got 'ten'",
        ),
        (
            "time,longitude,latitude,height,site\n"
            "2023-07-15 18:00,-111.848,40.766,10,WBB\n"
            "2023-07-15 18:00,-111.848,40.766,10,UOU\n",
            "different labels",
        ),
    ],
    ids=[
        "empty-file",
        "missing-column",
        "altitude-column",
        "altitude-ref-column",
        "old-zagl-column",
        "height-not-a-number",
        "other-labels",
    ],
)
def test_read_releases_refuses_a_file_and_says_why(tmp_path, text, message):
    path = tmp_path / "releases.csv"
    path.write_text(text)
    with pytest.raises(ValueError, match=message):
        read_releases(path)


# The group column is read as text: typed by pandas, it is typed per chunk of a
# large file, and "007" and "7" would be one number.


def test_groups_that_read_as_the_same_number_stay_two_releases(tmp_path):
    path = tmp_path / "releases.csv"
    path.write_text(
        "group,time,longitude,latitude,height\n"
        "007,2024-06-01 21:00:00,-111.9,40.7,4\n"
        "007,2024-06-01 21:00:00,-111.8,40.7,4\n"
        "7,2024-06-01 21:00:00,-111.7,40.6,4\n"
        "7,2024-06-01 21:00:00,-111.6,40.6,4\n"
    )

    recs = read_releases(path)

    assert [len(r.coords()) for r in recs] == [2, 2]


@pytest.mark.parametrize(
    ("release", "release_id"),
    [
        (
            PointRelease(
                time="2023-07-15 18:00:30", longitude=-111.85, latitude=40.77, height=5
            ),
            "20230715180030_-111.85_40.77_5",
        ),
        (
            PointRelease(
                time="2023-07-15 18:00:30",
                longitude=-111.85,
                latitude=40.77,
                height=5,
                height_ref="msl",
            ),
            "20230715180030_-111.85_40.77_5msl",
        ),
        (
            ColumnRelease(
                time="2023-07-15 18:00:30",
                longitude=-111.85,
                latitude=40.77,
                bottom=1400,
                top=3000,
                height_ref="msl",
            ),
            "20230715180030_-111.85_40.77_X1400-3000msl",
        ),
        (
            MultiPointRelease(
                time="2023-07-15 18:00:30",
                longitudes=[-111.85, -111.9],
                latitudes=[40.77, 40.8],
                heights=[5, 10.25],
            ),
            "20230715180030_multi_6657b301e1",
        ),
        (
            MultiPointRelease(
                time="2023-07-15 18:00:30",
                longitudes=[-111.85, -111.9],
                latitudes=[40.77, 40.8],
                heights=[1500, 1600],
                height_ref="msl",
            ),
            "20230715180030_multi_2f56d6c1eemsl",
        ),
    ],
)
def test_release_ids_are_those_made_when_heights_were_called_altitudes(
    release, release_id
):
    """The rename leaves every id as it was, so results already on disk keep their names."""
    assert release.id == release_id


def test_a_keyword_altitude_is_not_a_field():
    with pytest.raises(
        ValueError,
        match="(?s)Extra inputs are not permitted.*altitude|altitude.*Extra inputs are not permitted",
    ):
        PointRelease(
            time="2023-07-15 18:00", longitude=-111.85, latitude=40.77, altitude=5
        )

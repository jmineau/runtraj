"""
The release table: one row per release point, as ``releases.csv`` holds it.

``release_rows`` checks a table quickly, without building releases,
and the functions here convert between tables, CSV files, and releases.
"""

from __future__ import annotations

import datetime as dt
import math
from collections.abc import Callable, Container, Iterable
from io import StringIO
from pathlib import Path
from typing import IO, Any

import numpy as np
import pandas as pd

from runtraj._time import naive_utc

from .models import (
    _TIME_FORMS,
    ID_TIME,
    ColumnRelease,
    MultiPointRelease,
    PointRelease,
    Release,
    VerticalReference,
    _column_location,
    _multipoint_locations,
    _parse_time_text,
    _point_location,
)
from .validation import column_errors, point_errors

# Before pandas 3 the C reader's default float parser can differ from Python's
# in the last digit, and ``round_trip`` reads every value exactly; pandas 3
# parses exactly by default and deprecates the argument.
_EXACT_FLOATS: dict[str, Any] = (
    {"float_precision": "round_trip"} if int(pd.__version__.split(".")[0]) < 3 else {}
)

# A number written as plain digits: no exponent, no leading zero, no plus sign,
# at most 15 digits before and after the point.
_PLAIN_NUMBER = r"-?(?:0|[1-9]\d{0,14})(?:\.\d{1,15})?"

_BOOLEANS = {"True": True, "False": False}


def _is_written_float(text: str) -> bool:
    """Return whether *text* is exactly what Python writes for a finite float, such as ``0.3333333333333333`` or ``1e-05``."""
    try:
        value = float(text)
    except ValueError:
        return False
    return math.isfinite(value) and repr(value) == text


def _typed_label(column: pd.Series) -> pd.Series:
    """
    Return a label column read as text with the type it was written from.

    A column of ``True`` and ``False`` is booleans. A column is numbers when
    each value is a plain number or exactly what Python writes for a float
    (``1e-05``, 17 digits), which is what ``releases_to_csv`` writes. A value
    left empty stays missing. Any other column is returned as text.
    """
    values = column.dropna()
    if not len(values):
        return column
    if values.isin(list(_BOOLEANS)).all():
        return column.map(_BOOLEANS)
    plain = values.str.fullmatch(_PLAIN_NUMBER)
    if plain.all():
        return pd.to_numeric(column)
    if values[~plain].map(_is_written_float).all():
        # float() parses every digit; before pandas 3, pandas' own parser may
        # differ in the last.
        return column.map(float, na_action="ignore")
    return column


#: The columns of a release table, one row per release point.
COLUMNS = ("group", "time", "longitude", "latitude", "height", "height_ref")

#: Column names a release table once took, and the name each is now.
_OLD_NAMES = {
    "long": "longitude",
    "lon": "longitude",
    "lati": "latitude",
    "lat": "latitude",
    "zagl": "height",
    "zmsl": "height",
    "z": "height",
    "altitude": "height",
    "altitude_ref": "height_ref",
}


# ---------------------------------------------------------------------------
# The release table
# ---------------------------------------------------------------------------


def releases_to_frame(releases: Iterable[Release]) -> pd.DataFrame:
    """
    Return releases as one table with a row per release point.

    The columns are ``group`` (the release's position, shared by the rows
    of a column or multipoint release), ``time``, ``longitude``,
    ``latitude``, ``height``, ``height_ref``, and one column per label
    in any release's ``attrs``.
    """
    releases = list(releases)
    labels = list(dict.fromkeys(k for r in releases for k in r.attrs))
    rows = [
        {
            "group": idx,
            "time": r.time,
            "longitude": lon,
            "latitude": lat,
            "height": alt,
            "height_ref": r.height_ref,
            **{k: r.attrs.get(k) for k in labels},
        }
        for idx, r in enumerate(releases)
        for lon, lat, alt in r.coords()
    ]
    frame = pd.DataFrame(rows, columns=[*COLUMNS, *labels])
    return frame.astype({"time": "datetime64[ns]"})


def _check_column_names(columns: Iterable[Any]) -> None:
    """
    Raise if a column is a release column under another name, such as ``lat`` or ``Time``.

    Each release column has one name, in lower case (:data:`COLUMNS`).
    Under another, it would be kept as a label, so it is refused, naming
    the one to use.
    """
    for col in map(str, columns):
        name = col.lower()
        new = _OLD_NAMES.get(name, name if name in COLUMNS else None)
        if new is None or col == new:
            continue
        extra = (
            ", and add a height_ref column of msl (a zmsl column was read as "
            "heights above sea level)"
            if name == "zmsl"
            else ", and set height_ref to msl if the values are above sea level "
            "(a GPS altitude is); without height_ref they are read as above ground"
            if name == "altitude"
            else ""
        )
        raise ValueError(
            f"The release table has a column {col!r}; the column is now named "
            f"{new!r}. Rename it to {new!r}{extra}."
        )


def _with_height_ref(frame: pd.DataFrame) -> pd.DataFrame:
    """Return *frame* with an ``height_ref`` column, ``agl`` on every row when it has none."""
    if "height_ref" in frame.columns:
        return frame
    _refuse_misnamed_height_ref(frame)
    return frame.assign(height_ref="agl")


def _refuse_misnamed_height_ref(frame: pd.DataFrame) -> None:
    """
    Raise if a label column holds only ``agl`` and ``msl``, as an ``height_ref`` column would.

    Under another name, such as ``alt_ref``, the column would be kept as a
    label and every height read as above ground: 1500 m above sea level as
    1500 m above ground.
    """
    for col in frame.columns:
        if col in COLUMNS or not pd.api.types.is_string_dtype(frame[col]):
            continue
        values = pd.unique(frame[col].dropna())
        refs = {str(v).strip().lower() for v in values}
        if refs and refs <= {"agl", "msl"}:
            raise ValueError(
                f"The column {col!r} holds height references "
                f"({', '.join(sorted(refs))}), but only a column named "
                "'height_ref' is read as one, so every height would be taken "
                "as agl. Did you mean 'height_ref'? Rename the column."
            )


#: Columns ``release_rows`` adds; a releases file may not use these names.
ROW_COLUMNS = ("release", "kind", "location")


def release_rows(frame: pd.DataFrame) -> pd.DataFrame:
    """
    Check a release table and return it with each row's release id, kind, and location.

    The table has a row per release point, as ``releases.csv`` does, with
    ``time``, ``longitude``, ``latitude``, and ``height`` columns (see
    :func:`~runtraj.releases.releases_from_frame`). The result has ``height_ref`` and three
    more columns:
    ``release`` (the id), ``kind`` (``point``, ``column``, or
    ``multipoint``), and ``location`` (the location id). A release listed
    twice keeps its first rows. No release object is built, so this is quick
    on a large file; :func:`releases_from_rows` builds the releases.

    Raises
    ------
    ValueError
        For anything a release would refuse: a missing column, a longitude
        or latitude out of range or empty, a height that is empty or not
        finite, a negative height above ground, rows of one group that
        differ in time or height reference, a column whose two heights are
        equal, or two different releases with one id. Also for a release
        column under another name, such as ``lat``, and a misnamed
        ``height_ref`` column (:func:`~runtraj.releases.releases_from_frame`).
    """
    _check_column_names(frame.columns)
    required = ("time", "longitude", "latitude", "height")
    missing = [c for c in required if c not in frame.columns]
    if missing:
        raise ValueError(
            f"The release table has no {' or '.join(missing)} column; its "
            f"columns are {[str(c) for c in frame.columns]}."
        )
    frame = _with_height_ref(frame)
    clash = [c for c in frame.columns if c in ROW_COLUMNS]
    if clash:
        raise ValueError(
            f"A releases file may not have a column named {clash}; runtraj uses "
            "those names. Rename the column."
        )
    n = len(frame)
    ref = frame["height_ref"].astype(str).str.lower().to_numpy()
    # Group keys as text: a file that mixes numeric and string ids must not
    # split one release into two. A row with no group (no column, or a blank
    # cell) is a release of its own: its key starts with NUL, so no group
    # label can equal it.
    nogroup = (
        frame["group"].isna().to_numpy()
        if "group" in frame.columns
        else np.ones(n, bool)
    )
    keys = np.char.add("\0", np.arange(n).astype(str)).astype(object)
    if not nogroup.all():
        keys[~nogroup] = frame["group"].astype(str).to_numpy()[~nogroup]
    codes, uniques = pd.factorize(keys)

    def fail(mask: np.ndarray, message: str) -> None:
        """Raise *message* for the first row or group where *mask* is set."""
        if mask.any():
            where = int(np.flatnonzero(mask)[0])
            label = (
                f"row {where}" if nogroup[where] else f"group={uniques[codes[where]]}"
            )
            raise ValueError(f"{label}: {message}")

    def numbers(column: str) -> np.ndarray:
        """Return *column* as floats, calling *fail* on a row that is not a number."""
        values = pd.to_numeric(frame[column], errors="coerce").to_numpy(dtype=float)
        text = frame[column].notna().to_numpy() & np.isnan(values)
        if text.any():
            got = frame[column].to_numpy()[np.flatnonzero(text)[0]]
            fail(text, f"{column} must be a number; got {got!r}.")
        return values

    lon = numbers("longitude")
    lat = numbers("latitude")
    alt = numbers("height")
    time = _times(frame["time"], fail)
    fail(~np.isin(ref, ("agl", "msl")), "height_ref must be 'agl' or 'msl'.")
    for bad, message in point_errors(lon, lat, alt, ref):
        fail(bad, message)

    g = pd.DataFrame(
        {
            "code": codes,
            "time": time.to_numpy(),
            "ref": ref,
            "lon": lon,
            "lat": lat,
            "alt": alt,
        }
    ).groupby("code", sort=False)
    size = g["code"].transform("size").to_numpy()
    fail(
        g["ref"].transform("nunique").to_numpy() > 1,
        "All rows in one release group must share the same height_ref.",
    )
    fail(
        g["time"].transform("nunique").to_numpy() > 1,
        "All rows in one release group must share the same release time.",
    )
    same_xy = (g["lon"].transform("nunique").to_numpy() == 1) & (
        g["lat"].transform("nunique").to_numpy() == 1
    )
    kind = np.where(
        size == 1, "point", np.where((size == 2) & same_xy, "column", "multipoint")
    )
    # A column's two rows may come in either order.
    bottom = g["alt"].transform("min").to_numpy()
    top = g["alt"].transform("max").to_numpy()
    for bad, message in column_errors(bottom, top):
        fail((kind == "column") & bad, message)

    # Ids are made once per release, from its first row (or all its rows for
    # a multipoint), then spread to its rows. Python floats round much faster
    # than numpy scalars, and give the same result.
    _, first_rows = np.unique(codes, return_index=True)  # groups are 0, 1, ... in order
    lon_f, lat_f, alt_f = lon.tolist(), lat.tolist(), alt.tolist()
    group_kind = kind[first_rows]
    group_ref = ref[first_rows].tolist()
    bottom_f, top_f = bottom.tolist(), top.tolist()
    group_location = np.empty(len(first_rows), dtype=object)
    for code, row in enumerate(first_rows):
        if group_kind[code] == "point":
            group_location[code] = _point_location(
                lon_f[row], lat_f[row], alt_f[row], group_ref[code]
            )
        elif group_kind[code] == "column":
            group_location[code] = _column_location(
                lon_f[row], lat_f[row], bottom_f[row], top_f[row], group_ref[code]
            )
    multi = np.flatnonzero(kind == "multipoint")
    if len(multi):
        found = _multipoint_locations(
            codes[multi], lon[multi], lat[multi], alt[multi], group_ref
        )
        for code, location in found.items():
            group_location[code] = location
    first = time.iloc[first_rows]
    stamps = first.dt.strftime(ID_TIME[12]).to_numpy(dtype=object)
    timed = (first.dt.second != 0).to_numpy()
    stamps[timed] = first[timed].dt.strftime(ID_TIME[14]).to_numpy(dtype=object)
    group_ids = stamps + "_" + group_location
    location = group_location[codes]
    ids = group_ids[codes]
    out = frame.assign(
        time=time, height_ref=ref, release=ids, kind=kind, location=location
    )

    # A release id names its result files: one id, one release.
    repeated = np.flatnonzero(pd.Index(group_ids).duplicated(keep=False))
    if len(repeated):
        # Build every repeated group's release in one call, each group on
        # its own (keyed by its code, not its id), in code order.
        rows = np.isin(codes, repeated)
        built = releases_from_rows(out.loc[rows].assign(release=codes[rows]))
        release_of = dict(zip(repeated.tolist(), built, strict=True))
        by_id: dict[str, list[int]] = {}
        for code in repeated.tolist():
            by_id.setdefault(str(group_ids[code]), []).append(code)
        drop: list[int] = []
        for group in by_id.values():
            check_distinct_ids([release_of[code] for code in group])
            drop.extend(group[1:])  # the same release listed again
        out = out.loc[~np.isin(codes, drop)]
    return out


def _times(column: pd.Series, fail: Callable[[np.ndarray, str], None]) -> pd.Series:
    """
    Return a release table's times as naive UTC times, calling *fail* on a row that has none.

    Text must be ISO 8601 or ``YYYYMMDDHHMM[SS]`` (:func:`_parse_time_text`);
    datetimes are taken as they are, an aware one converted to UTC. Anything
    finer than a second is dropped, as
    :func:`~runtraj.releases.models.parse_time` drops it.
    """
    if pd.api.types.is_numeric_dtype(column):
        fail(
            np.ones(len(column), dtype=bool),
            f"time must be {_TIME_FORMS}; got the number {column.iloc[0]!r}.",
        )
    if pd.api.types.is_string_dtype(column):
        time = _parse_time_text(column)
        bad = time.isna().to_numpy()
        if bad.any():
            value = column.iloc[int(np.flatnonzero(bad)[0])]
            what = (
                "empty" if pd.isna(value) else f"{value!r}, which is not {_TIME_FORMS}"
            )
            fail(bad, f"time is {what}.")
    else:
        time = pd.to_datetime(column, utc=True)
        fail(time.isna().to_numpy(), "time is empty.")
    return pd.Series(naive_utc(time), index=column.index).dt.floor("s")


def _build(
    kind: str,
    time: dt.datetime,
    height_ref: VerticalReference,
    attrs: dict[str, Any],
    lon: np.ndarray,
    lat: np.ndarray,
    alt: np.ndarray,
) -> Release:
    """
    Return the release of one group of checked rows, given as plain values.

    The rows passed ``release_rows``, which runs every check a release
    runs, so the release is built without running them again.
    """
    if kind == "point":
        return PointRelease.model_construct(
            longitude=float(lon[0]),
            latitude=float(lat[0]),
            height=float(alt[0]),
            time=time,
            height_ref=height_ref,
            attrs=attrs,
        )
    if kind == "column":
        return ColumnRelease.model_construct(
            longitude=float(lon[0]),
            latitude=float(lat[0]),
            bottom=float(alt.min()),
            top=float(alt.max()),
            time=time,
            height_ref=height_ref,
            attrs=attrs,
        )
    return MultiPointRelease.model_construct(
        longitudes=tuple(lon.tolist()),
        latitudes=tuple(lat.tolist()),
        heights=tuple(alt.tolist()),
        time=time,
        height_ref=height_ref,
        attrs=attrs,
    )


def releases_from_rows(rows: pd.DataFrame) -> list[Release]:
    """
    Build the releases of a table that ``release_rows`` checked.

    The rows are not checked again. Each release's labels (``attrs``) are
    the other columns of its first row.

    Returns
    -------
    list of Release
        In table order, one per release id.
    """
    names = [str(c) for c in rows.columns if c not in COLUMNS and c not in ROW_COLUMNS]
    labels = rows[names].astype(object).to_numpy()
    times = pd.DatetimeIndex(rows["time"]).to_pydatetime()
    lon = rows["longitude"].to_numpy(dtype=float)
    lat = rows["latitude"].to_numpy(dtype=float)
    alt = rows["height"].to_numpy(dtype=float)
    kind = rows["kind"].to_numpy()
    ref = rows["height_ref"].to_numpy()
    releases = []
    for idx in rows.groupby("release", sort=False).indices.values():
        i = idx[0]
        attrs = {
            k: (None if pd.isna(v) else v)
            for k, v in zip(names, labels[i], strict=True)
        }
        releases.append(
            _build(
                str(kind[i]),
                times[i],
                "msl" if ref[i] == "msl" else "agl",  # the rows are checked: agl or msl
                attrs,
                lon[idx],
                lat[idx],
                alt[idx],
            )
        )
    return releases


def releases_from_frame(frame: pd.DataFrame) -> list[Release]:
    """
    Check a table with a row per release point and build its releases.

    The table needs ``time``, ``longitude``, ``latitude``, and ``height``
    columns. Each row is one :class:`~runtraj.PointRelease`, unless a ``group``
    column groups rows into one release: a group of two rows at one
    location is a :class:`~runtraj.ColumnRelease`, any other group a
    :class:`~runtraj.MultiPointRelease`.

    The columns are ``time``, ``longitude``, ``latitude``, ``height`` (m),
    ``group``, and ``height_ref`` (``agl`` or ``msl``), each by that name
    in lower case. Without an ``height_ref`` column, heights are above
    ground level. Any other column becomes a label in each release's
    ``attrs``; for a group, labels come from its first row. A release column
    under another name, such as ``lat``, ``zagl``, ``altitude`` or ``Time``, is refused,
    naming the one to use, and so is a label column that holds only ``agl``
    and ``msl``, such as ``alt_ref``, when there is no ``height_ref``
    column, since its heights would be read with the wrong reference.

    Returns
    -------
    list of Release
        In table order. A release listed twice appears once.

    Raises
    ------
    ValueError
        As ``release_rows`` raises.
    """
    return releases_from_rows(release_rows(frame))


def check_known_ids(release_ids: Iterable[str], known: Container[str]) -> None:
    """
    Raise ``ValueError`` when a release id is not in *known*, counting each unknown id once.

    The one refusal for an id the project does not have, whichever call is given it.
    """
    unknown = [r for r in dict.fromkeys(release_ids) if r not in known]
    if unknown:
        raise ValueError(
            f"{len(unknown)} release ids are not in this project, such as "
            f"{unknown[:3]}."
        )


def check_distinct_ids(releases: Iterable[Release], *, labels: bool = True) -> None:
    """
    Raise if two different releases share an id.

    An id names a release's result files, so two releases with one id
    would overwrite each other. Equal releases listed twice are fine, but
    not with different labels (``attrs``): only one set could be kept,
    unless *labels* is false.
    """
    seen: dict[str, Release] = {}
    for r in releases:
        other = seen.setdefault(r.id, r)
        if other is r:
            continue
        if other != r:
            raise ValueError(
                f"Two different releases share the id {r.id!r}: {other!r} at "
                f"{other.time} and {r!r} at {r.time}."
            )
        if labels and other.attrs != r.attrs:
            raise ValueError(
                f"The release {r.id!r} is listed twice with different labels, "
                f"{other.attrs} and {r.attrs}. Only one set can be kept: list it "
                "once."
            )


# ---------------------------------------------------------------------------
# CSV files
# ---------------------------------------------------------------------------


def read_release_frame(path: str | Path | IO[str]) -> pd.DataFrame:
    """
    Read a releases CSV as a table, without building releases.

    The coordinates and ``height`` are numbers; ``group``, ``time`` and
    ``height_ref`` are text. A label column is booleans when every value in it
    is ``True`` or ``False``. It is numbers when every value is a plain number
    (digits, with a minus sign or a fraction, no leading zero, plus sign or
    exponent) or exactly what Python writes for a float, such as
    ``0.3333333333333333`` or ``1e-05``. Otherwise it is text, so ``001`` and
    ``1e5`` stay as written.
    """
    try:
        header = pd.read_csv(path, nrows=0).columns
    except pd.errors.EmptyDataError:
        name = path if isinstance(path, (str, Path)) else "The releases file"
        raise ValueError(
            f"{name} is empty. A releases file needs a header row, such as "
            "time,longitude,latitude,height, and a row per release."
        ) from None
    if hasattr(path, "seek"):
        path.seek(0)
    # With type inference, pandas types each chunk of a large file on its
    # own, so a group or label column that mixes numbers and text would come
    # back part int and part str, and a label "001" would come back as 1. Label
    # columns are read as text, then made numbers only when every value is plain.
    # Times are read as text, and parsed by release_rows in the forms the
    # docs give, never guessed: pandas would read 05/07/2023 month-first.
    dtype: dict[Any, Any] = {
        c: str
        for c in header
        if str(c).lower() not in ("longitude", "latitude", "height")
    }
    # A coordinate read one digit off would change the release's id.
    frame = pd.read_csv(path, dtype=dtype, **_EXACT_FLOATS)
    for c in frame.columns:
        if c not in COLUMNS and c in dtype:
            frame[c] = _typed_label(frame[c])
    return frame


def read_releases(path: str | Path | IO[str]) -> list[Release]:
    """
    Read releases from a CSV file.

    The file needs columns for time, longitude, latitude, and height, and
    may group rows into one release with ``group``. See
    :func:`~runtraj.releases.releases_from_frame` for the rules and the column names.

    Parameters
    ----------
    path : str, Path or file-like
        CSV file path or open text stream.

    Returns
    -------
    list of Release
        In file order.
    """
    return releases_from_frame(read_release_frame(path))


def _csv_frame(releases: Iterable[Release]) -> pd.DataFrame:
    """Return the release table with times as the text written to CSV."""
    frame = releases_to_frame(releases)
    return frame.assign(
        time=pd.DatetimeIndex(frame["time"]).strftime("%Y-%m-%d %H:%M:%S")
    )


def releases_to_csv(releases: Iterable[Release]) -> str:
    """Return releases as CSV text that :func:`~runtraj.read_releases` reads back."""
    return _csv_frame(releases).to_csv(index=False, lineterminator="\n")


def write_releases(releases: Iterable[Release], path: str | Path) -> Path:
    """Write releases to a CSV file that :func:`~runtraj.read_releases` reads, and return its path."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(releases_to_csv(releases), encoding="utf-8")
    return path


def append_releases_csv(text: str, releases: Iterable[Release]) -> str:
    """
    Return the text of a releases CSV with rows for more releases appended.

    The existing header sets the columns and their order, so a hand-written
    file keeps its column order and ``group`` values, and its rows are kept
    as written. Label columns are filled from each release's ``attrs`` or
    left empty. New releases are numbered after the largest ``group`` in
    the file. When a new release's heights are above sea level and the file
    has no ``height_ref`` column, the column is added, with ``agl`` on the
    existing rows; a label the file has no column for is added too, empty
    on the existing rows.

    Raises
    ------
    ValueError
        If the file lacks a time, longitude, latitude, or height column,
        names one of the release columns another way (``lat``), or has no
        ``group`` column for a column or multipoint release.
    """
    releases = list(releases)
    if not text.strip():
        return releases_to_csv(releases)
    columns = list(pd.read_csv(StringIO(text), nrows=0).columns)
    _check_column_names(columns)
    missing = [
        f for f in ("time", "longitude", "latitude", "height") if f not in columns
    ]
    if missing:
        raise ValueError(f"releases.csv lacks a column for {missing}; cannot append.")
    if "group" not in columns and any(len(r.coords()) > 1 for r in releases):
        raise ValueError(
            "releases.csv has no group column, so a column or multipoint release "
            "cannot be appended; add a group column to the file."
        )
    new = _csv_frame(releases)
    # The one case that rewrites the existing rows: they gain the columns.
    fill = {c: "" for c in new.columns if c not in columns and c not in COLUMNS}
    if "height_ref" not in columns and any(r.height_ref != "agl" for r in releases):
        fill["height_ref"] = "agl"
    if fill:
        existing = pd.read_csv(StringIO(text), dtype=str, keep_default_na=False)
        text = existing.assign(**fill).to_csv(index=False, lineterminator="\n")
        columns += list(fill)
    if "group" in columns:
        ids = pd.read_csv(
            StringIO(text),
            usecols=["group"],
            dtype=str,
            keep_default_na=False,
        ).iloc[:, 0]
        numbers = [int(v) for v in ids if v.strip().lstrip("-").isdigit()]
        new["group"] += max(numbers, default=-1) + 1
    new = new.reindex(columns=columns)
    rows = new.astype(object).where(new.notna(), "")
    body = text if text.endswith("\n") else text + "\n"
    return body + rows.to_csv(index=False, header=False, lineterminator="\n")

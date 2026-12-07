"""
What each HYSPLIT version does differently, and the settings a version would ignore or change without a word.

:func:`version_at_least` compares a version a program prints
(:func:`~runtraj.models.hysplit.build.hysplit_version`) with the first version
of a rule, and :func:`setting_refusals` says which settings a version would
ignore. :ref:`hysplit-versions` lists the rules.
"""

import re
from collections.abc import Callable

import pandas as pd

from runtraj.models.hysplit.config import WIND_ERROR_SETTINGS, HysplitConfig
from runtraj.models.hysplit.releases import off_the_hour

#: The first HYSPLIT version whose ``hycs_std`` adds 2 to ``WINDERRTF`` once
#: it has read ``ZICONTROL`` (:func:`~runtraj.models.hysplit.driver.winderrtf`).
ZICONTROL_ADDS_TWO = (5, 3, 0)

#: The first HYSPLIT version whose ``hyts_std`` makes every hour of a run a full
#: hour and writes every ``TOUT`` minutes from the start. Before it, a run that
#: starts off the hour ends its first hour at the next clock hour (5.4.0 changed
#: ``hymodelt.F``).
TRAJECTORY_FULL_HOURS = (5, 4, 0)

#: The first HYSPLIT version whose ``hycs_std`` checks ``WINDERRTF`` against
#: ``IDSP`` before the run, and sets ``WINDERRTF`` to 0 (the wind errors off)
#: unless ``IDSP`` is 2 (:func:`wind_error_refusal`).
WINDERR_NEEDS_IDSP = (5, 3, 0)

#: The first HYSPLIT version with ``KRAND`` 10 to 13 (``hymodelc.F:979-980`` in
#: 5.1.0). Before it ``hycs_std`` draws them as ``KRAND=4`` without saying so
#: (:func:`krand_refusal`).
KRAND_10_TO_13 = (5, 1, 0)

#: The first HYSPLIT version whose ``hycs_std`` fills ``dswf``. Before it the
#: flux is computed only for resistance deposition, so the column is 0 in
#: every row (:func:`dswf_refusal`).
DSWF_FILLED = (5, 2, 0)


#: The release number in a version ``hycs_std`` prints, such as ``5.1.0`` in ``hysplit.v5.1.0``.
_VERSION_NUMBER = re.compile(r"(\d+)\.(\d+)\.(\d+)")


def version_at_least(version: str | None, minimum: tuple[int, int, int]) -> bool:
    """
    Return whether *version*, as ``hycs_std`` prints it, is *minimum* or later.

    A *version* without a number, or ``None``, is taken to be the oldest.

    Examples
    --------
    >>> version_at_least("hysplit.v5.4.2", (5, 3, 0))
    True
    >>> version_at_least("hysplit.v5.2.3", (5, 3, 0)), version_at_least(None, (5, 3, 0))
    (False, False)
    """
    found = _VERSION_NUMBER.search(version or "")
    return found is not None and tuple(map(int, found.groups())) >= minimum


def off_the_hour_refusals(
    releases: pd.DataFrame, version: Callable[[], str | None]
) -> pd.DataFrame:
    """
    Return the trajectory releases a ``hyts_std`` that prints *version* cannot run, one row each, or no rows.

    Before HYSPLIT 5.4.0 (:data:`TRAJECTORY_FULL_HOURS`) a trajectory that
    starts off the hour ends its first hour at the next clock hour, so the
    releases whose time is not on the hour are refused
    (:func:`~runtraj.models.hysplit.releases.off_the_hour`). A version
    runtraj cannot read, or none, is taken to be older. *version* is called
    only when a release is off the hour.

    Examples
    --------
    >>> releases = pd.DataFrame(
    ...     {"release": ["a"], "time": pd.to_datetime(["2021-01-01 00:30"])}
    ... )
    >>> off_the_hour_refusals(releases, lambda: "hysplit.v5.4.2").empty
    True
    >>> off_the_hour_refusals(releases, lambda: "hysplit.v5.3.4")["release"].tolist()
    ['a']
    """
    off = off_the_hour(releases)
    if off.empty or version_at_least(version(), TRAJECTORY_FULL_HOURS):
        return off.iloc[:0]
    return off


def setting_refusals(
    params: HysplitConfig, version: Callable[[], str | None]
) -> list[str]:
    """
    Return why a ``hycs_std`` cannot run *params*, one message for each setting it would ignore or change without a word.

    The settings are those of :func:`krand_refusal`, :func:`dswf_refusal` and
    :func:`wind_error_refusal`, listed in :ref:`hysplit-versions`. *version* returns
    the version the program prints; it is called only when a setting depends
    on it, and at most once for each of them (the program is asked once per
    file). The trajectory mode has neither setting.

    Examples
    --------
    >>> config = HysplitConfig(n_hours=-24, krand=10)
    >>> setting_refusals(config, lambda: "hysplit.v5.1.0")
    []
    >>> setting_refusals(config, lambda: "hysplit.v5.0.2")
    ['krand=10 is new in HYSPLIT 5.1.0: ...']
    """
    if params.mode == "trajectory":
        return []
    found = (
        krand_refusal(params, version),
        dswf_refusal(params, version),
        wind_error_refusal(params, version),
    )
    return [message for message in found if message]


def krand_refusal(
    params: HysplitConfig, version: Callable[[], str | None]
) -> str | None:
    """
    Return why a ``hycs_std`` that prints *version* cannot run ``krand`` 10 to 13, or ``None``.

    They are new in HYSPLIT 5.1.0 (:data:`KRAND_10_TO_13`). Before it,
    ``hycs_std`` takes them for ``KRAND=4`` without a word, so a run asked
    for one of the random-seeded modes 0 to 3 would get the clock-seeded
    draw of 4. A version runtraj cannot read, or none, is taken to be older.
    *version* is called only when ``krand`` is 10 to 13.

    Examples
    --------
    >>> config = HysplitConfig(n_hours=-24, krand=10)
    >>> krand_refusal(config, lambda: "hysplit.v5.1.0") is None
    True
    >>> krand_refusal(config, lambda: "hysplit.v5.0.2")
    'krand=10 is new in HYSPLIT 5.1.0: ... hysplit.v5.0.2 ...'
    """
    if params.krand not in (10, 11, 12, 13):
        return None
    found = version()
    if version_at_least(found, KRAND_10_TO_13):
        return None
    return (
        f"krand={params.krand} is new in HYSPLIT 5.1.0: the hycs_std here "
        f"prints {found or 'no version'} and would run it as krand=4, "
        "with a seed drawn from the clock. Use krand 0 to 4, or HYSPLIT "
        "5.1.0 or later."
    )


def dswf_refusal(
    params: HysplitConfig, version: Callable[[], str | None]
) -> str | None:
    """
    Return why a ``hycs_std`` that prints *version* cannot fill a ``varsiwant`` that asks for ``dswf``, or ``None``.

    Before HYSPLIT 5.2.0 (:data:`DSWF_FILLED`) ``hycs_std`` computes the
    shortwave flux only for resistance deposition, so the column would be 0
    in every row, which looks like a night-time flux. Only a ``varsiwant``
    the config sets is refused: the default's ``dswf`` is left out of the
    run on such a version (:func:`without_unfilled_dswf`). A version runtraj
    cannot read, or none, is taken to be older. *version* is called only
    when the particle mode's ``varsiwant`` is set and holds ``dswf``.

    Examples
    --------
    >>> config = HysplitConfig(
    ...     n_hours=-24, varsiwant=["time", "indx", "long", "lati", "zagl", "dswf"]
    ... )
    >>> dswf_refusal(config, lambda: "hysplit.v5.2.3") is None
    True
    >>> dswf_refusal(config, lambda: "hysplit.v5.0.2")
    'dswf is not filled before HYSPLIT 5.2.0: ... hysplit.v5.0.2 ...'
    """
    if (
        params.mode != "particle"
        or "varsiwant" not in params.model_fields_set
        or "dswf" not in params.varsiwant
    ):
        return None
    found = version()
    if version_at_least(found, DSWF_FILLED):
        return None
    return (
        "dswf is not filled before HYSPLIT 5.2.0: the hycs_std here "
        f"prints {found or 'no version'} and would write 0 in every row. "
        "Leave dswf out of varsiwant, or use HYSPLIT 5.2.0 or later."
    )


def without_unfilled_dswf(
    params: HysplitConfig, version: Callable[[], str | None]
) -> HysplitConfig:
    """
    Return *params* with ``dswf`` out of the default ``varsiwant`` when the ``hycs_std`` that prints *version* would not fill it.

    Only the particle mode's default list, which a config that sets no
    ``varsiwant`` has, is changed: a default run on HYSPLIT before 5.2.0
    (:data:`DSWF_FILLED`) gets no ``dswf`` column, not a column of zeros
    (:func:`dswf_refusal` refuses one asked for). A version runtraj cannot
    read, or none, leaves the default as it is. *version* is called only
    when the default applies.

    Examples
    --------
    >>> config = HysplitConfig(n_hours=-24)
    >>> "dswf" in without_unfilled_dswf(config, lambda: "hysplit.v5.0.2").varsiwant
    False
    >>> without_unfilled_dswf(config, lambda: "hysplit.v5.2.3") is config
    True
    """
    if (
        params.mode != "particle"
        or "varsiwant" in params.model_fields_set
        or "dswf" not in params.varsiwant
    ):
        return params
    found = version()
    if _VERSION_NUMBER.search(found or "") is None or version_at_least(
        found, DSWF_FILLED
    ):
        return params
    kept = [name for name in params.varsiwant if name != "dswf"]
    return params.model_copy(update={"varsiwant": kept})


def wind_error_refusal(
    params: HysplitConfig, version: Callable[[], str | None]
) -> str | None:
    """
    Return why a ``hycs_std`` that prints *version* cannot run the wind error settings in the concentration mode, or ``None``.

    From HYSPLIT 5.3.0 (:data:`WINDERR_NEEDS_IDSP`), ``hycs_std`` applies the
    wind error only with ``IDSP=2``, which the concentration mode does not
    set, and otherwise prints ``IDSP must be set to 2 to use WINDERRTF=1``
    and runs without it, so the settings would do nothing. Earlier versions
    apply it, and the particle mode sets ``IDSP=2``. A version runtraj
    cannot read, or none, is taken to be older. *version* is called only
    when *params* set the wind error in the concentration mode.

    Examples
    --------
    >>> grid = {"name": "g", "spacing_lat": 0.05, "spacing_lon": 0.05, "levels": [0]}
    >>> config = HysplitConfig(
    ...     n_hours=-24,
    ...     mode="concentration",
    ...     pollutants=[{"name": "TRCA"}],
    ...     grids=[grid],
    ...     siguverr=1.5,
    ...     tluverr=60.0,
    ...     zcoruverr=500.0,
    ...     horcoruverr=40.0,
    ... )
    >>> wind_error_refusal(config, lambda: "hysplit.v5.2.3") is None
    True
    >>> wind_error_refusal(config, lambda: "hysplit.v5.4.2")
    'The wind error settings (siguverr, ... on hysplit.v5.4.2: ...'
    """
    # The wind error settings are set all together or not at all.
    if params.mode != "concentration" or params.siguverr is None:
        return None
    found = version()
    if not version_at_least(found, WINDERR_NEEDS_IDSP):
        return None
    return (
        f"The wind error settings ({', '.join(WIND_ERROR_SETTINGS)}) do "
        f"nothing in the concentration mode on {found}: HYSPLIT 5.3.0 "
        "and later apply the wind error only with IDSP=2, which this "
        "mode does not set, so the run would go on without it. Remove "
        "them, use the particle mode, or run HYSPLIT 5.2.3 or earlier."
    )

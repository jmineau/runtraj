"""
The fetch before a run: the met files a project's unfinished simulations need, got once.

``fetch_project`` asks each variant's transport model for the files its
runs would ask for, so the runs that follow find them and download nothing.
``Project.fetch`` and ``runtraj fetch`` call it.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING, Any

import pandas as pd

from runtraj.models import met_window

if TYPE_CHECKING:
    from runtraj.project import Project

#: The columns of the table ``fetch_project`` returns.
FETCH_COLUMNS = ("met", "file", "message")


def fetch_project(project: Project, unrun: pd.DataFrame) -> pd.DataFrame:
    """
    Return the met files the simulations in *unrun* need, after getting them.

    *unrun* is the simulations whose transport model has yet to run (rows of
    ``project.simulations`` with ``release`` and ``variant`` columns). For
    each met they use, the met gets the files for the time each run's met must cover,
    as a run would (:meth:`runtraj.models.MetConfig.fetch`). A met that
    names no files has none to get and adds no row.

    Returns
    -------
    pandas.DataFrame
        ``met`` (its name under ``mets:``), ``file``, and ``message`` columns:
        a row for each file, with ``message`` empty, then a row for each
        window whose files could not be had, with ``file`` empty.
    """
    start = project._rows.drop_duplicates("release").set_index("release")["time"]
    needed: dict[tuple[str, str], tuple[Any, set[tuple[Any, Any]]]] = {}
    for name, group in unrun.groupby("variant", sort=False):
        variant = project.variants[str(name)]
        times = start.loc[group["release"].astype(str).unique()].drop_duplicates()
        config = variant.met_config
        windows = {
            met_window(t, variant.transport.n_hours, config.needs_next_step)
            for t in times
        }
        key = (variant.met, variant.model)
        needed.setdefault(key, (config, set()))[1].update(windows)
    tables = []
    for (met, _model), (config, windows) in needed.items():
        found = config.fetch(windows)
        if not found.empty:
            tables.append(found.assign(met=met))
    if not tables:
        return pd.DataFrame(columns=list(FETCH_COLUMNS)).astype("string")
    table = pd.concat(tables, ignore_index=True)
    return table.loc[:, list(FETCH_COLUMNS)].astype("string")


def downloads(project: Project, variants: Iterable[str]) -> bool:
    """
    Whether the met of one of *variants* downloads its files.

    Each variant's met says, with its ``downloads`` (see
    :meth:`runtraj.models.MetConfig.downloads`). Reads no file, so it is
    cheap to ask before a listing.
    """
    for name in variants:
        variant = project.variants[str(name)]
        if variant.met_config.downloads():
            return True
    return False

"""Tests for what ``Project`` keeps once read (its views), and for ``add_releases`` writing releases.csv in the file's own columns."""

import datetime as dt

import pytest

from runtraj import Project

from .fixtures.factories import make_met_config, make_release


def _project(tmp_path, releases=None) -> Project:
    """Make a project of particles only; one release at noon unless *releases* are given."""
    return Project.init(
        tmp_path / "proj",
        [make_release(dt.datetime(2023, 1, 1, 12))] if releases is None else releases,
        mets={"hrrr": make_met_config(tmp_path / "met")},
        models={"hysplit": {"n_hours": -24}},
        variants={"hrrr": {}},
    )


def test_views_are_cached(tmp_path):
    project = _project(tmp_path)

    assert project.config is project.config
    assert project.releases is project.releases
    assert project._simulations is project._simulations
    assert project.variants is project.variants
    assert project.plot is project.plot


def test_add_releases_appends_in_the_files_own_columns(tmp_path, column_release):
    """A hand-written file keeps its columns, its group values, and extra columns."""
    project = _project(tmp_path)
    text = (
        "group,time,latitude,longitude,altitude,scene\n"
        "1155,2023-01-01 12:00:00,40.77,-111.85,5.0,A\n"
    )
    project.releases_path.write_text(text)

    added = project.add_releases([column_release])

    assert added == [column_release.id]
    stored = project.releases_path.read_text()
    assert stored.startswith(text)  # the original bytes are untouched
    lines = stored.splitlines()
    assert lines[2].split(",")[0] == "1156" and lines[2].endswith(",")


def test_add_releases_refuses_a_group_without_a_group_column(tmp_path, column_release):
    project = _project(tmp_path)
    project.releases_path.write_text("time,latitude,longitude,altitude\n")
    with pytest.raises(ValueError, match="group"):
        project.add_releases([column_release])

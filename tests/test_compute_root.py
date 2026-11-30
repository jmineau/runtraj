"""Tests for the compute root a project's workdirs are made in: its default and ``RUNTRAJ_COMPUTE_ROOT``."""

import datetime as dt

from runtraj import Project
from runtraj.execution.runner import resolve_compute_root

from .fixtures.factories import make_met_config, make_release
from .fixtures.platform import not_on_windows


def _project(tmp_path) -> Project:
    """Make a project named ``proj`` of one release."""
    return Project.init(
        tmp_path / "proj",
        [make_release(dt.datetime(2023, 1, 1, 12))],
        mets={"hrrr": make_met_config(tmp_path / "met")},
        models={"hysplit": {"n_hours": -24}},
        variants={"hrrr": {}},
    )


def test_compute_root_defaults_under_tmpdir(tmp_path, monkeypatch):
    monkeypatch.setenv("TMPDIR", str(tmp_path / "tmp"))
    monkeypatch.delenv("RUNTRAJ_COMPUTE_ROOT", raising=False)

    expected = (tmp_path / "tmp" / "runtraj" / "proj").resolve()
    assert resolve_compute_root(_project(tmp_path)) == expected


@not_on_windows("a symbolic link needs extra rights on Windows")
def test_default_compute_root_is_resolved_like_an_explicit_one(tmp_path, monkeypatch):
    """A TMPDIR behind a symlink (as on macOS) gives the path a pool worker gets."""
    real = tmp_path / "real"
    real.mkdir()
    (tmp_path / "link").symlink_to(real)
    monkeypatch.setenv("TMPDIR", str(tmp_path / "link"))
    monkeypatch.delenv("RUNTRAJ_COMPUTE_ROOT", raising=False)
    project = _project(tmp_path)

    default = resolve_compute_root(project)
    assert default == real.resolve() / "runtraj" / "proj"
    assert resolve_compute_root(project, str(default)) == default


def test_compute_root_from_the_environment_and_explicit_wins(tmp_path, monkeypatch):
    monkeypatch.setenv("RUNTRAJ_COMPUTE_ROOT", str(tmp_path / "scratch"))
    project = _project(tmp_path)

    assert resolve_compute_root(project) == (tmp_path / "scratch").resolve()
    explicit = resolve_compute_root(project, tmp_path / "explicit")
    assert explicit == (tmp_path / "explicit").resolve()


def test_an_empty_compute_root_variable_is_unset(tmp_path, monkeypatch):
    """RUNTRAJ_COMPUTE_ROOT= means the default, not the current directory."""
    monkeypatch.setenv("TMPDIR", str(tmp_path / "tmp"))
    monkeypatch.setenv("RUNTRAJ_COMPUTE_ROOT", "")

    expected = (tmp_path / "tmp" / "runtraj" / "proj").resolve()
    assert resolve_compute_root(_project(tmp_path)) == expected

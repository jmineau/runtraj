"""Tests for what ``runtraj run``, ``submit`` and ``status`` say, in one line, when there is no ``hycs_std`` or the met is not there."""

import json
from dataclasses import replace

import pytest
import yaml

from runtraj import Project

from .fixtures.factories import make_hysplit_dir
from .test_cli import _invoke, _project


def _point_met_at(project: Project, directory):
    """Point the project's met at *directory*, as an unedited project's placeholder does."""
    settings = yaml.safe_load(project.config_path.read_text())
    settings["mets"]["hrrr"]["directory"] = str(directory)
    project.config_path.write_text(yaml.safe_dump(settings))


def _make_results_folder(project: Project, name="hrrr", **transport):
    """Make a particles folder, as a run of variant *name* with *transport* settings changed, under the project's output."""
    variant = project.variants["hrrr"]
    if transport:
        variant = replace(
            variant, transport=variant.transport.model_copy(update=transport)
        )
    project.output.write_log(
        replace(variant, name=name), project.releases["release"].iloc[0], ""
    )


@pytest.mark.parametrize("command", ["run", "submit"])
def test_without_hycs_std_run_and_submit_exit_2_in_one_line(
    tmp_path, transport_runs, monkeypatch, command
):
    """The package ships no HYSPLIT: say where to put hycs_std, and run nothing."""
    project = _project(tmp_path)
    monkeypatch.setenv("PATH", str(tmp_path / "no-hysplit"))

    result = _invoke(command, "--backend", "slurm", project=project)

    assert result.exit_code == 2, result.output
    assert result.output.startswith("Error: No hycs_std on PATH.")
    assert len(result.output.splitlines()) == 1
    assert transport_runs.ran == []


@pytest.mark.parametrize("command", ["run", "submit"])
def test_a_met_directory_that_does_not_exist_exits_2_in_one_line(
    tmp_path, transport_runs, command
):
    """The line ``runtraj check`` lists, not a traceback, and 2: nothing ran."""
    project = _project(tmp_path)
    missing = tmp_path / "no-such-met"
    _point_met_at(project, missing)

    result = _invoke(command, "--backend", "slurm", project=project)

    assert result.exit_code == 2, result.output
    assert result.output == f"Error: Met 'hrrr': {missing} does not exist.\n"
    assert transport_runs.ran == []
    checked = _invoke("check", project=project)
    assert checked.exit_code == 1
    assert f"{missing} does not exist." in checked.output


def test_a_met_directory_with_no_arl_file_exits_2_in_one_line(tmp_path, transport_runs):
    project = _project(tmp_path)
    empty = tmp_path / "empty-met"
    empty.mkdir()
    (empty / "README").write_text("not a met file")
    _point_met_at(project, empty)

    result = _invoke("run", project=project)

    assert result.exit_code == 2, result.output
    assert result.output.startswith(f"Error: Met 'hrrr': No ARL file under {empty}.")
    assert len(result.output.splitlines()) == 1
    assert transport_runs.ran == []


def test_status_without_hycs_std_exits_2_when_the_variant_ran_two_builds(
    tmp_path, monkeypatch
):
    """Two folders of hrrr that differ only in hycs_std: which is this machine's is unknown."""
    project = _project(tmp_path)
    build = make_hysplit_dir(tmp_path / "rebuilt", body="# rebuilt\nexit 2\n")
    _make_results_folder(project)
    _make_results_folder(project, directory=build)
    monkeypatch.setenv("PATH", str(tmp_path / "no-hysplit"))

    result = _invoke("status", project=project)

    assert result.exit_code == 2, result.output
    assert result.output.startswith("Error: No hycs_std on PATH.")


@pytest.mark.parametrize("flags", [[], ["--json"]])
def test_status_with_an_unreadable_met_and_an_empty_output_is_all_pending(
    tmp_path, flags
):
    """A bare project, as pystiltctl asks about it: nothing can be there."""
    project = _project(tmp_path)
    _point_met_at(project, tmp_path / "no-such-met")

    result = _invoke("status", *flags, project=project)

    assert result.exit_code == 0, result.output
    if flags:
        data = json.loads(result.output)
        assert data["simulations"]["pending"] == data["simulations"]["total"] == 2
        assert data["folders"] == []
    else:
        assert "total=2  complete=0  failed=0  interrupted=0  pending=2" in (
            result.output
        )
        assert "this directory does not exist" in result.output


def test_status_with_an_unreadable_met_lists_folders_of_other_settings(tmp_path):
    """A folder of the variant's name that differs in a setting other than the met."""
    project = _project(tmp_path)
    _make_results_folder(project, numpar=7)
    _point_met_at(project, tmp_path / "no-such-met")

    result = _invoke("status", project=project)

    assert result.exit_code == 0, result.output
    assert "pending=2" in result.output
    assert "Used by this project: none yet" in result.output
    assert "settings=hrrr-" in result.output
    assert "numpar" in result.output


@pytest.mark.parametrize("flags", [[], ["--json"]])
@pytest.mark.parametrize("name", ["hrrr", "renamed"])
def test_status_with_an_unreadable_met_and_a_folder_that_may_hold_results_exits_2(
    tmp_path, flags, name
):
    """
    Same settings but the met's: pending could be false, so the met is needed.

    The folder's name is the variant that first made it, so a renamed
    variant, or another project's, owns it under another name.
    """
    project = _project(tmp_path)
    _make_results_folder(project, name=name)
    missing = tmp_path / "no-such-met"
    _point_met_at(project, missing)

    result = _invoke("status", *flags, project=project)

    assert result.exit_code == 2, result.output
    assert result.output == f"Error: Met 'hrrr': {missing} does not exist.\n"

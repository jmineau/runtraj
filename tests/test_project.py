"""Tests for runtraj.project: the project directory, its tables, its results, and running it."""

import datetime as dt
from dataclasses import replace
from pathlib import Path

import matplotlib
import pandas as pd
import pytest
import yaml

import runtraj.output
from runtraj import Project
from runtraj.config import ProjectConfig
from runtraj.execution.config import ExecutionConfig
from runtraj.execution.runner import resolve_compute_root
from runtraj.models.hysplit import HysplitMetConfig
from runtraj.output import Output
from runtraj.releases import PointRelease

from .fixtures.factories import (
    make_hysplit_dir,
    make_met_config,
    make_project,
    make_release,
)
from .fixtures.output import fake_particles
from .fixtures.platform import not_on_windows
from .fixtures.stages import chain

matplotlib.use("Agg")

_XYERR = {
    "siguverr": 1.0,
    "tluverr": 60.0,
    "zcoruverr": 100.0,
    "horcoruverr": 10.0,
}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _met(tmp_path) -> HysplitMetConfig:
    return make_met_config(tmp_path / "met")


def _release(hour: int, longitude: float = -111.85, **attrs) -> PointRelease:
    return make_release(dt.datetime(2023, 1, 1, hour), longitude, **attrs)


def _project(tmp_path, releases=None, **settings) -> Project:
    """Make a project of particles only, whose met is one ARL file and whose output is ``tmp_path / "out"``."""
    return make_project(
        tmp_path,
        [_release(12), _release(13)] if releases is None else releases,
        output=str(tmp_path / "out"),
        **settings,
    )


def _settings(tmp_path) -> dict:
    """Return the settings of a project of particles only, as ``Project.init`` takes them."""
    return {
        "mets": {"hrrr": _met(tmp_path)},
        "models": {"hysplit": {"n_hours": -24}},
        "variants": {"hrrr": {}},
    }


def _run(project: Project, **kwargs) -> pd.DataFrame:
    return project.run(compute_root=project.directory.parent / "compute", **kwargs)


def _write_particles(
    project: Project, release, variant="hrrr", realization=None
) -> Path:
    """Write one simulation's particles into the output directory, as its run does."""
    sim = project.simulation(release.id, variant, realization)
    return project.output.write_result(
        sim.variant, sim.release, fake_particles(sim.release), [], realization
    )


def _pairs(frame: pd.DataFrame) -> list[tuple[str, str]]:
    return list(zip(frame["release"], frame["variant"], strict=True))


def _particles() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "age": [-60.0, -120.0],
            "particle": [1.0, 1.0],
            "lon": [-113.9, -113.5],
            "lat": [39.7, 39.6],
            "zagl": [10.0, 20.0],
            "flux_sensitivity": [1e-5, 2e-5],
            "density": [1.2, 1.2],
            "surface_layer_time": [1.0, 1.0],
            "vertical_wind_std": [0.1, 0.1],
            "lagrangian_timescale": [10.0, 10.0],
            "mixed_layer_height": [500.0, 500.0],
        }
    )


# ---------------------------------------------------------------------------
# Making and opening a project
# ---------------------------------------------------------------------------


def test_init_takes_the_releases_second(tmp_path, point_release):
    # The quickstart's order: a project directory, then its releases.
    project = Project.init(
        tmp_path / "proj",
        [point_release],
        mets={"hrrr": _met(tmp_path)},
        models={"hysplit": {"n_hours": -24}},
        variants={"hrrr": {}},
    )

    assert list(project.releases["release"]) == [point_release.id]


def test_init_writes_no_hysplit_values_for_another_model(tmp_path):
    config = ProjectConfig(
        mets={"hrrr": _met(tmp_path)},
        models={"mine": {"class": "tests.models.test_models.ToyModel"}},
        variants={"hrrr": {"n_hours": -24}},
    )

    project = Project.init(tmp_path / "proj", config=config)

    assert "hysplit" not in project.config.models


def test_opening_reads_nothing_but_looks_for_config_yaml(tmp_path):
    (tmp_path / "proj").mkdir()
    (tmp_path / "proj" / "config.yaml").write_text(
        "n_hours: [\n"
    )  # read only when asked
    project = Project(tmp_path / "proj")

    assert project.directory == (tmp_path / "proj").resolve()
    assert project.name == "proj"
    assert repr(project) == f"Project({str(project.directory)!r})"
    with pytest.raises(ValueError, match="not valid YAML"):
        _ = project.config


def test_a_path_that_is_not_a_project_is_refused_when_opened(tmp_path):
    """A mistyped path read as a project with no releases, with no warning."""
    with pytest.raises(FileNotFoundError, match=r"No config.yaml.*Project\.init"):
        Project(tmp_path / "my_projcet")
    assert not (tmp_path / "my_projcet").exists()
    (tmp_path / "loose").mkdir()
    (tmp_path / "loose" / "releases.csv").write_text(
        "time,longitude,latitude,height\n2023-01-01 12:00,-111.85,40.77,5\n"
    )
    with pytest.raises(FileNotFoundError, match="No config.yaml"):
        Project(tmp_path / "loose")


def test_a_relative_path_is_taken_from_the_current_directory(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PROJECTS", str(tmp_path / "env"))
    for folder in (tmp_path / "rel", tmp_path / "env" / "p"):
        folder.mkdir(parents=True)
        (folder / "config.yaml").write_text("")
    assert Project("rel").directory == (tmp_path / "rel").resolve()
    assert Project("$PROJECTS/p").directory == (tmp_path / "env" / "p").resolve()


def test_init_takes_one_release_or_the_path_of_a_releases_csv(tmp_path, point_release):
    one = Project.init(tmp_path / "one", point_release, **_settings(tmp_path))
    from_csv = Project.init(tmp_path / "copy", one.releases_path, **_settings(tmp_path))

    assert list(one.releases["release"]) == [point_release.id]
    assert list(from_csv.releases["release"]) == [point_release.id]


def test_init_refuses_releases_that_are_not_releases(tmp_path):
    with pytest.raises(TypeError, match="Releases must be a Release"):
        Project.init(tmp_path / "proj", ["not a release"], **_settings(tmp_path))
    assert not (tmp_path / "proj").exists()


def test_init_refuses_an_empty_list_of_releases_and_writes_nothing(tmp_path):
    with pytest.raises(ValueError, match="No releases were given"):
        Project.init(tmp_path / "proj", [], **_settings(tmp_path))
    assert not (tmp_path / "proj").exists()


def test_init_takes_a_config_or_settings_not_both(tmp_path):
    config = ProjectConfig(**_settings(tmp_path))
    with pytest.raises(TypeError, match="not both"):
        Project.init(tmp_path / "proj", config=config, output="elsewhere")


def test_init_takes_output_as_a_path_like_as_a_string(tmp_path):
    from_str = Project.init(
        tmp_path / "a", **_settings(tmp_path), output=str(tmp_path / "out")
    )
    from_path = Project.init(
        tmp_path / "b", **_settings(tmp_path), output=tmp_path / "out"
    )

    assert from_path.config.output == from_str.config.output == str(tmp_path / "out")
    assert from_path.output.directory == from_str.output.directory


def test_init_still_takes_output_as_a_url(tmp_path):
    project = Project.init(
        tmp_path / "proj", **_settings(tmp_path), output="s3://bucket/output"
    )

    assert project.config.output == "s3://bucket/output"


def test_init_refuses_a_directory_that_is_already_a_project(tmp_path):
    project = _project(tmp_path)
    before = project.config_path.read_text()

    with pytest.raises(FileExistsError, match="already has a config.yaml"):
        Project.init(project.directory, **_settings(tmp_path))
    assert project.config_path.read_text() == before


def test_a_project_without_releases_has_no_simulations(tmp_path):
    project = Project.init(tmp_path / "proj", **_settings(tmp_path))

    assert not project.releases_path.exists()
    assert project.releases.empty
    assert project.simulations.empty
    assert list(project.simulations.columns[:4]) == [
        "release",
        "variant",
        "realization",
        "model",
    ]


# ---------------------------------------------------------------------------
# Output directory and scratch
# ---------------------------------------------------------------------------


def test_output_defaults_to_the_projects_output_directory(tmp_path):
    project = Project.init(tmp_path / "proj", **_settings(tmp_path))

    assert isinstance(project.output, Output)
    assert project.output.directory == tmp_path / "proj" / "output"
    assert not project.output.directory.exists()  # nothing is made by looking


def test_output_is_relative_to_the_project_unless_absolute(tmp_path):
    relative = Project.init(tmp_path / "a", output="../results", **_settings(tmp_path))
    absolute = Project.init(
        tmp_path / "b", output=str(tmp_path / "abs"), **_settings(tmp_path)
    )

    assert relative.output.directory == (tmp_path / "results").resolve()
    assert absolute.output.directory == tmp_path / "abs"


def test_output_can_be_shared_between_projects(tmp_path, point_release):
    shared = str(tmp_path / "shared")
    a = Project.init(
        tmp_path / "a", point_release, output=shared, **_settings(tmp_path)
    )
    b = Project.init(
        tmp_path / "b", point_release, output=shared, **_settings(tmp_path)
    )

    _write_particles(a, point_release)

    rid = point_release.id
    assert a.output.directory == b.output.directory
    assert b.simulation(rid, "hrrr").has("particles")
    assert a.simulation(rid, "hrrr").path("particles") == b.simulation(
        rid, "hrrr"
    ).path("particles")


# ---------------------------------------------------------------------------
# Releases
# ---------------------------------------------------------------------------


def test_releases_are_a_table_with_the_files_labels(tmp_path):
    a, b = _release(12, site="WBB"), _release(13, longitude=-112.0, site="UOU")
    project = _project(tmp_path, [a, b])

    frame = project.releases

    assert list(frame.columns) == ["release", "time", "kind", "location", "site"]
    assert frame["release"].tolist() == [a.id, b.id]
    assert frame["kind"].tolist() == ["point", "point"]
    assert frame["location"].tolist() == [a.location_id, b.location_id]
    assert str(frame["time"].dtype).startswith("datetime64")
    assert frame["site"].tolist() == ["WBB", "UOU"]
    assert project.release(b.id) == b


def test_add_releases_takes_releases_or_a_csv(tmp_path):
    project = _project(tmp_path)
    with pytest.raises(TypeError, match="Release"):
        project.add_releases([1, 2])


def test_releases_are_built_only_when_asked_for(tmp_path, monkeypatch):
    import runtraj.project

    a, b = _release(12, site="WBB"), _release(13, site="UOU")
    project = Project(_project(tmp_path, [a, b]).directory)
    built = []
    build = runtraj.project.releases_from_rows

    def counting(rows):
        releases = build(rows)
        built.extend(r.id for r in releases)
        return releases

    monkeypatch.setattr(runtraj.project, "releases_from_rows", counting)

    assert len(project.releases) == 2
    project.status()
    assert built == []  # listing, selecting, and status build nothing

    assert project.release(b.id) == b
    assert built == [b.id]


def test_a_bad_releases_file_fails_when_the_project_is_read(tmp_path):
    project = _project(tmp_path)
    project.releases_path.write_text(
        "time,longitude,latitude,height\n2023-01-01 12:00:00,-111.85,95.0,5\n"
    )

    with pytest.raises(ValueError, match="latitude must be a number within"):
        _ = Project(project.directory).releases


def test_add_releases_appends_the_new_ones_and_returns_their_ids(tmp_path):
    project = _project(tmp_path, [_release(12)])
    assert len(project.simulations) == 1

    added = project.add_releases([_release(12), _release(14), _release(14)])

    assert added == [_release(14).id]
    assert list(project.releases["release"]) == [_release(12).id, _release(14).id]
    assert len(project.simulations) == 2  # read again from the file
    assert Project(project.directory).releases.equals(project.releases)
    assert project.add_releases(_release(14)) == []


def test_add_releases_keeps_labels_through_the_file(tmp_path):
    """A label read back from releases.csv was re-typed, so adding the release again was refused."""
    project = _project(tmp_path, [_release(12, site="001")])
    assert project.add_releases(_release(12, site="001")) == []
    assert Project(project.directory).release(_release(12).id).attrs == {"site": "001"}

    with pytest.raises(ValueError, match="different labels"):
        project.add_releases([_release(14, site="a"), _release(14, site="b")])


def test_a_label_column_of_numbers_filters_as_numbers_and_one_of_text_stays_text(
    tmp_path,
):
    project = _project(
        tmp_path,
        [
            _release(12, elev=500, site="001", mixed="7"),
            _release(13, elev=1500.5, site="002", mixed="a"),
        ],
    )
    for read in (project, Project(project.directory)):
        sims = read.simulations
        assert list(sims[sims.elev > 1000].release) == [_release(13).id]
        assert list(read.releases.site) == ["001", "002"]
        assert list(read.releases.mixed) == ["7", "a"]
    assert project.add_releases(_release(13, elev=1500.5, site="002", mixed="a")) == []


def test_add_releases_adds_a_label_the_file_has_no_column_for(tmp_path):
    project = _project(tmp_path, [_release(12)])
    project.add_releases(_release(14, site="WBB"))

    again = Project(project.directory)
    assert again.release(_release(14).id).attrs == {"site": "WBB"}
    assert again.release(_release(12).id).attrs == {"site": None}


def test_add_releases_of_a_release_with_seconds_again_adds_nothing(tmp_path):
    """The same release came back from releases.csv unequal and was refused as a second one (#142)."""
    project = _project(tmp_path)
    timed = make_release(dt.datetime(2023, 1, 1, 14, 0, 30))

    assert project.add_releases(timed) == [timed.id]
    assert Project(project.directory).add_releases(timed) == []


def test_add_releases_that_stops_part_way_leaves_releases_csv_as_it_was(
    tmp_path, monkeypatch
):
    project = _project(tmp_path, [_release(12)])
    before = project.releases_path.read_text(encoding="utf-8")
    write_text = Path.write_text

    def stops_part_way(path, text, *args, **kwargs):
        write_text(path, text[: len(text) // 2], *args, **kwargs)
        raise OSError("No space left on device")

    monkeypatch.setattr(Path, "write_text", stops_part_way)
    with pytest.raises(OSError, match="No space"):
        project.add_releases([_release(14)])
    monkeypatch.undo()

    assert project.releases_path.read_text(encoding="utf-8") == before
    assert [p.name for p in tmp_path.rglob("*.tmp")] == []


@not_on_windows("a symbolic link needs extra rights on Windows")
def test_add_releases_writes_through_a_linked_releases_csv(tmp_path):
    project = _project(tmp_path, [_release(12)])
    shared = tmp_path / "shared.csv"
    project.releases_path.rename(shared)
    project.releases_path.symlink_to(shared)

    project.add_releases([_release(14)])

    assert project.releases_path.is_symlink()
    assert len(Project(project.directory).releases) == 2
    assert shared.read_text(encoding="utf-8").count("\n") == 3


def test_an_unknown_release_or_variant_is_a_value_error_whichever_call_names_it(
    tmp_path,
):
    project = _project(tmp_path)
    known = _release(12).id

    assert project.release(known) == _release(12)
    with pytest.raises(ValueError, match=r"1 release ids are not in this project"):
        project.release("nope")
    with pytest.raises(ValueError, match=r"1 release ids are not in this project"):
        project.simulation("nope", "hrrr")
    with pytest.raises(ValueError, match=r"No variant \['nope'\]"):
        project.simulation(known, "nope")
    twice = pd.DataFrame({"release": ["nope", "nope"], "variant": ["hrrr", "hrrr"]})
    with pytest.raises(ValueError, match=r"1 release ids are not in this project"):
        project.status(twice)


# ---------------------------------------------------------------------------
# Variants and simulations
# ---------------------------------------------------------------------------


def test_simulations_are_every_release_under_every_variant(tmp_path):
    project = _project(tmp_path, variants={"hrrr": {}, "long": {"n_hours": -48}})

    sims = project.simulations

    assert list(sims.columns[:4]) == ["release", "variant", "realization", "model"]
    assert list(sims["variant"]) == ["hrrr", "long", "hrrr", "long"]
    assert list(sims["release"]) == [_release(12).id] * 2 + [_release(13).id] * 2
    assert sims["realization"].isna().all()
    assert set(sims["model"]) == {"hysplit"}


def test_simulations_is_a_copy(tmp_path):
    project = _project(tmp_path)

    sims = project.simulations
    sims.loc[0, "variant"] = "changed"

    assert list(project.simulations["variant"]) == ["hrrr", "hrrr"]


def test_an_ensemble_has_a_row_for_each_realization(tmp_path):
    project = _project(
        tmp_path, [_release(12)], variants={"ens": {"realizations": 3, "krand": 4}}
    )

    sims = project.simulations

    assert list(sims["realization"]) == [0, 1, 2]
    assert str(sims["realization"].dtype) == "Int64"


def test_a_simulation_of_a_variant_the_project_does_not_have_names_the_variants(
    tmp_path,
):
    project = _project(tmp_path)

    with pytest.raises(ValueError, match=r"the variants are \['hrrr'\]"):
        project.simulation(_release(12).id, "nope")


# ---------------------------------------------------------------------------
# Completion and status
# ---------------------------------------------------------------------------


def test_a_simulation_is_pending_until_its_particles_are_written(
    tmp_path, transport_runs
):
    project = _project(tmp_path)
    assert list(project.status()["state"]) == ["pending", "pending"]
    assert len(project.incomplete()) == 2

    _run(project)

    status = project.status()
    assert list(status.columns[-5:]) == [
        "particles",
        "state",
        "stage",
        "reason",
        "message",
    ]
    assert list(status["state"]) == ["complete", "complete"]
    assert status["particles"].tolist() == [True, True]
    assert status[["stage", "reason", "message"]].isna().all().all()
    assert project.incomplete().empty


def test_a_failed_run_says_why(tmp_path, transport_runs):
    project = _project(tmp_path)
    transport_runs.fail[_release(13).id] = "MET_COVERAGE"

    _run(project)

    status = project.status().set_index("release")
    failed = status.loc[_release(13).id]
    assert failed["state"] == "failed"
    assert not failed["particles"]
    assert failed["stage"] == "particles"
    assert failed["reason"] == "MET_COVERAGE"
    assert "the run stopped" in failed["message"]
    assert status.loc[_release(12).id, "state"] == "complete"
    assert list(project.incomplete()["release"]) == [_release(13).id]


def test_a_run_that_left_a_log_and_no_particles_was_interrupted(tmp_path):
    project = _project(tmp_path)
    sim = project.simulation(_release(12).id, "hrrr")
    project.output.write_log(sim.variant, sim.release.id, "started\n")

    status = project.status().set_index("release")

    assert status.loc[_release(12).id, "state"] == "interrupted"
    assert status.loc[_release(13).id, "state"] == "pending"


def test_a_failure_is_cleared_when_a_run_succeeds(tmp_path, transport_runs):
    project = _project(tmp_path, [_release(12)])
    transport_runs.fail[_release(12).id] = "MET_COVERAGE"
    _run(project)
    assert list(project.status()["state"]) == ["failed"]

    transport_runs.fail.clear()
    _run(project)

    status = project.status()
    assert list(status["state"]) == ["complete"]
    assert status["reason"].isna().all()


def test_variants_with_equal_run_settings_share_one_run(tmp_path, transport_runs):
    project = _project(tmp_path, [_release(12)], variants={"a": {}, "b": {}})

    _run(project)

    assert transport_runs.ran == [_release(12).id]
    assert list(project.status()["state"]) == ["complete", "complete"]


def test_a_run_skips_what_is_complete_unless_told_not_to(tmp_path, transport_runs):
    project = _project(tmp_path)
    _run(project)
    assert len(transport_runs.ran) == 2

    again = _run(project)
    assert len(transport_runs.ran) == 2
    assert again.empty

    _run(project, skip_existing=False)
    assert len(transport_runs.ran) == 4


def test_folders_lists_the_settings_folder_of_each_kind(tmp_path, transport_runs):
    project = _project(tmp_path)
    assert project.folders().empty

    _run(project)

    folders = project.folders()
    assert list(folders["kind"]) == ["particles"]
    assert folders["folder"].iloc[0].startswith("hrrr-")
    assert folders["name"].iloc[0] == "hrrr"
    assert folders["files"].iloc[0] == 2
    assert folders["variant"].iloc[0] == "hrrr"


def test_a_folder_no_variant_uses_says_how_it_differs(tmp_path, transport_runs):
    project = _project(tmp_path, [_release(12)])
    _run(project)
    text = project.config_path.read_text().replace("n_hours: -24", "n_hours: -12")
    project.config_path.write_text(text)

    folders = Project(project.directory).folders()

    assert len(folders) == 1
    assert folders["variant"].iloc[0] == ""
    assert "n_hours" in folders["differs"].iloc[0]


def _with_met_at(project: Project, directory, **variant) -> Project:
    """Open *project* again with its met at *directory* and the settings *variant* in its variant."""
    settings = yaml.safe_load(project.config_path.read_text())
    settings["mets"]["hrrr"]["directory"] = str(directory)
    settings["variants"]["hrrr"] = variant
    project.config_path.write_text(yaml.safe_dump(settings))
    return Project(project.directory)


def test_status_without_a_readable_met_is_pending_when_no_folder_can_hold_results(
    tmp_path, point_release
):
    """The weather product is the only part of the hash that needs the met."""
    project = _project(tmp_path, [point_release])
    _write_particles(project, point_release)

    # The settings differ from the folder's in more than the met: nothing is there.
    unread = _with_met_at(project, tmp_path / "no-such-met", ziscale=0.8)
    status = unread.status()
    assert list(status["state"]) == ["pending"]
    assert list(status["particles"]) == [False]
    assert unread.incomplete().shape[0] == 1
    assert list(unread.folders()["variant"]) == [""]
    assert "ziscale" in unread.folders().loc[0, "differs"]


def test_status_without_a_readable_met_raises_when_a_folder_may_hold_results(
    tmp_path, point_release
):
    """Same settings but the met's: the folder, whatever it is named, may be this variant's."""
    project = _project(tmp_path, [point_release])
    sim = project.simulation(point_release.id, "hrrr")
    renamed = replace(sim.variant, name="renamed")
    project.output.write_result(renamed, sim.release, fake_particles(sim.release), [])

    unread = _with_met_at(project, tmp_path / "no-such-met")

    with pytest.raises(FileNotFoundError, match="Met 'hrrr'"):
        unread.status()
    with pytest.raises(FileNotFoundError, match="Met 'hrrr'"):
        unread.folders()


def test_status_without_a_readable_met_and_an_empty_output_is_pending(
    tmp_path, point_release
):
    project = _project(tmp_path, [point_release])

    unread = _with_met_at(project, tmp_path / "no-such-met")

    assert list(unread.status()["state"]) == ["pending"]
    assert unread.folders().empty


def _without_hycs_std(project: Project, monkeypatch, tmp_path) -> Project:
    """Open *project* again on a machine with no hycs_std, as one that only reports status."""
    monkeypatch.setenv("PATH", str(tmp_path / "no-hysplit"))
    return Project(project.directory)


def test_status_without_hycs_std_finds_the_folder_the_variant_made(
    tmp_path, point_release, monkeypatch
):
    """The build is the only part of the hash that needs hycs_std; the variant's name settles the rest."""
    project = _project(tmp_path, [point_release])
    _write_particles(project, point_release)

    status = _without_hycs_std(project, monkeypatch, tmp_path)
    with pytest.raises(FileNotFoundError, match="hycs_std"):
        _ = status.variants["hrrr"].result_hash
    assert list(status.status()["state"]) == ["complete"]
    assert list(status.folders()["variant"]) == ["hrrr"]


def test_status_without_hycs_std_leaves_a_folder_another_variant_made(
    tmp_path, point_release, monkeypatch
):
    project = _project(tmp_path, [point_release])
    sim = project.simulation(point_release.id, "hrrr")
    other = replace(sim.variant, name="other")
    project.output.write_result(other, sim.release, fake_particles(sim.release), [])

    status = _without_hycs_std(project, monkeypatch, tmp_path)
    assert list(status.status()["state"]) == ["pending"]
    assert list(status.folders()["variant"]) == [""]


def test_status_opens_no_result_file_and_builds_no_release(tmp_path, monkeypatch):
    """On a large project, opening a file or building a release per row took minutes."""
    import pyarrow.parquet as pq

    import runtraj.project

    a, b = _release(12), _release(13)
    project = _project(tmp_path, [a, b])
    _write_particles(project, a)
    sims = project.simulations

    def refuse(*args, **kwargs):
        raise AssertionError("status() read what it should only list")

    for name in ("read_schema", "read_metadata", "read_table", "ParquetFile"):
        monkeypatch.setattr(pq, name, refuse)
    monkeypatch.setattr(runtraj.project, "releases_from_rows", refuse)

    assert project.status(sims)["state"].tolist() == ["complete", "pending"]


def _write_stage_files(project: Project, release, variant, *stages, text="1") -> None:
    """Write *stages*' files of one simulation, as the stages do."""
    sim = project.simulation(release.id, variant)
    for stage in stages:
        path = project.output.make_path(stage, sim.variant, release.id)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)


def test_status_and_incomplete_in_every_state(tmp_path):
    """Each simulation's results and state, from the folder listings, for variants that share particles and variants that make none of a stage."""
    a, b, c, d, e = releases = [_release(hour) for hour in range(10, 15)]
    project = _project(
        tmp_path,
        releases,
        stages=chain(),
        variants={
            "hrrr": {},
            "tripled": {"stages": {"count": {"scale": 3}}},  # shares hrrr's particles
            "bare": {"ziscale": 0.8, "stages": {"count": None, "double": None}},
        },
    )
    _write_particles(project, a)  # particles, no stage files
    _write_particles(project, b)
    _write_stage_files(project, b, "hrrr", "count", "double")
    _write_particles(project, c)
    _write_stage_files(project, c, "hrrr", "count", "double", text="")  # empty counts
    _write_stage_files(project, c, "tripled", "count", "double")
    _write_particles(project, c, "bare")
    _write_particles(project, e, "bare")

    status = project.status()

    mark = {True: "T", False: "F"}
    got = {
        (t.hour, v): (state, "".join(mark.get(x, "-") for x in (p, n, m)))
        for t, v, state, p, n, m in zip(
            status["time"],
            status["variant"],
            status["state"],
            status["particles"],
            status["count"],
            status["double"],
            strict=True,
        )
    }
    pending, complete = "pending", "complete"
    # By release hour: 10 is a, 11 b, ..., 14 e.
    assert got == {
        (10, "hrrr"): (pending, "TFF"),
        (10, "tripled"): (pending, "TFF"),
        (10, "bare"): (pending, "F--"),
        (11, "hrrr"): (complete, "TTT"),
        (11, "tripled"): (pending, "TFF"),
        (11, "bare"): (pending, "F--"),
        (12, "hrrr"): (complete, "TTT"),
        (12, "tripled"): (complete, "TTT"),
        (12, "bare"): (complete, "T--"),
        (13, "hrrr"): (pending, "FFF"),
        (13, "tripled"): (pending, "FFF"),
        (13, "bare"): (pending, "F--"),
        (14, "hrrr"): (pending, "FFF"),
        (14, "tripled"): (pending, "FFF"),
        (14, "bare"): (complete, "T--"),
    }
    assert len(project.incomplete()) == int((status["state"] != "complete").sum())
    sims = project.simulations
    tripled = project.incomplete(sims[sims["variant"] == "tripled"])
    assert [t.hour for t in tripled["time"]] == [10, 11, 13, 14]


# ---------------------------------------------------------------------------
# Loading results
# ---------------------------------------------------------------------------


def test_particles_are_one_table_with_the_simulation_first(tmp_path, transport_runs):
    project = _project(tmp_path)
    _run(project)

    particles = project.particles()

    assert list(particles.columns[:3]) == ["release", "variant", "realization"]
    assert list(dict.fromkeys(particles["release"])) == [
        _release(12).id,
        _release(13).id,
    ]
    assert set(particles["variant"]) == {"hrrr"}
    assert particles["realization"].isna().all()
    assert len(particles) == 2 * 5 * 10  # 5 particles, 10 steps each
    assert pd.api.types.is_datetime64_any_dtype(particles["time"])


def test_particles_can_be_limited_to_some_columns(tmp_path, transport_runs):
    project = _project(tmp_path)
    _run(project)

    some = project.particles(columns=["particle", "lon"])
    timed = project.particles(columns=["time", "lat"])

    assert list(some.columns) == [
        "release",
        "variant",
        "realization",
        "particle",
        "lon",
    ]
    # time is built from age, which is read for it and not returned.
    assert list(timed.columns) == ["release", "variant", "realization", "time", "lat"]


def test_particles_leave_out_simulations_without_them(tmp_path, transport_runs):
    project = _project(tmp_path)
    assert list(project.particles().columns) == ["release", "variant", "realization"]
    transport_runs.fail[_release(13).id] = "MET_COVERAGE"
    _run(project)

    particles = project.particles()

    assert set(particles["release"]) == {_release(12).id}


def test_particles_come_in_the_order_of_the_selection(tmp_path):
    """Python hashes strings differently in each process; the rows must not follow it."""
    releases = [_release(hour) for hour in range(8, 20)]
    project = _project(tmp_path, releases)
    for release in releases:
        _write_particles(project, release)
    sims = project.simulations

    for selected in (sims, sims.iloc[::-1], sims.iloc[[5, 2, 9, 0, 11, 7]]):
        got = project.particles(selected, ["particle"])
        assert list(dict.fromkeys(got["release"])) == list(selected["release"])


def test_particles_name_their_variant_and_realization(tmp_path):
    release = _release(12)
    project = _project(
        tmp_path,
        [release],
        variants={"single": {}, "ens": {"realizations": 2, "krand": 4}},
    )
    _write_particles(project, release, "single")
    for k in (1, 0):  # written out of order
        _write_particles(project, release, "ens", k)

    got = project.particles(columns=["particle"])

    n = len(project.simulation(release.id, "single").particles)
    assert got["realization"].dtype == "Int64"
    assert got["variant"].tolist() == ["single"] * n + ["ens"] * 2 * n
    assert got["realization"].isna().tolist() == [True] * n + [False] * 2 * n
    assert got["realization"].tolist()[n:] == [0] * n + [1] * n


def test_particles_read_only_the_columns_asked_for_and_refuse_another(tmp_path):
    release = _release(12)
    project = _project(tmp_path, [release])
    _write_particles(project, release)
    every = project.particles()

    some = project.particles(columns=["lon", "lat", "flux_sensitivity"])

    assert list(some.columns) == [
        "release",
        "variant",
        "realization",
        "lon",
        "lat",
        "flux_sensitivity",
    ]
    pd.testing.assert_frame_equal(some, every[list(some.columns)])
    with pytest.raises(ValueError, match="No column 'height'"):
        project.particles(columns=["height"])


def test_variants_that_share_a_run_each_get_its_particles(tmp_path, transport_runs):
    project = _project(tmp_path, [_release(12)], variants={"a": {}, "b": {}})
    _run(project)

    particles = project.particles()

    assert list(dict.fromkeys(particles["variant"])) == ["a", "b"]
    a, b = (particles[particles["variant"] == v].drop(columns="variant") for v in "ab")
    pd.testing.assert_frame_equal(a.reset_index(drop=True), b.reset_index(drop=True))


def test_an_ensembles_particles_are_one_set_per_realization(tmp_path, transport_runs):
    project = _project(
        tmp_path, [_release(12)], variants={"ens": {"realizations": 2, "krand": 4}}
    )
    _run(project)

    particles = project.particles()

    assert list(project.status()["state"]) == ["complete", "complete"]
    assert particles["realization"].value_counts().to_dict() == {0: 50, 1: 50}


def test_status_lists_the_results_tree_once_however_many_realizations(
    tmp_path, transport_runs, monkeypatch
):
    """Each listing is a request on an object store, and a lookup that finds no folder did one per realization."""
    project = _project(
        tmp_path, [_release(12)], variants={"ens": {"realizations": 4, "krand": 4}}
    )
    listings = []
    original = runtraj.output._settings_folders
    monkeypatch.setattr(
        runtraj.output,
        "_settings_folders",
        lambda tree: listings.append(tree) or original(tree),
    )

    before = project.status()
    assert len(listings) == 1
    assert list(before["state"]) == ["pending"] * 4

    project.incomplete()
    assert len(listings) == 2

    _run(project)  # a folder made after a miss is found by the next call
    assert list(project.status()["state"]) == ["complete"] * 4


# ---------------------------------------------------------------------------
# run() and submit()
# ---------------------------------------------------------------------------


@pytest.fixture
def ran(monkeypatch):
    """Record what a local run hands to the workers, and run nothing."""
    calls: list[dict] = []

    def run_releases(project, release_ids, **kwargs):
        calls.append({"project": project, "ids": list(release_ids), **kwargs})

    monkeypatch.setattr("runtraj.execution.pool.run_releases", run_releases)
    return calls


def test_run_hands_the_incomplete_releases_to_the_workers(tmp_path, ran):
    done, todo = _release(12), _release(13)
    project = _project(tmp_path, [done, todo], execution={"local": {"cpus": 3}})
    _write_particles(project, done)

    status = project.run()

    assert list(status["release"]) == [todo.id]  # what ran, and where it stands
    assert list(status["state"]) == ["pending"]  # the fake ran nothing
    [call] = ran
    assert call["ids"] == [todo.id]
    assert call["project"] is project
    assert call["execution"] == project.config.execution
    assert call["execution"].cpus == 3
    # The runner works out the compute root before handing it over.
    assert call["compute_root"] == resolve_compute_root(project)
    assert call["skip_existing"] is True


def test_run_takes_execution_settings_in_place_of_the_configs(tmp_path, ran):
    project = _project(tmp_path, [_release(12)], execution={"local": {"cpus": 3}})

    override = ExecutionConfig(local={"cpus": 8}, timeout=600, keep_workdir=True)
    _run(project, execution=override)

    # The whole override reaches the workers, not only its cpus.
    assert ran[0]["execution"] == override


def test_run_after_adding_a_variant_runs_the_release_again(
    tmp_path, ran, point_release
):
    """A finished project grows a variant: only that variant is incomplete."""
    project = _project(tmp_path, [point_release])
    _write_particles(project, point_release)
    assert _run(project).empty
    assert ran == []  # nothing to do starts nothing

    # The user adds a variant to config.yaml.
    settings = yaml.safe_load(project.config_path.read_text())
    settings["variants"]["zi08"] = {"ziscale": 0.8}
    project.config_path.write_text(yaml.safe_dump(settings))
    grown = Project(project.directory)
    assert _pairs(grown.incomplete()) == [(point_release.id, "zi08")]

    _run(grown)

    assert ran[0]["ids"] == [point_release.id]


def test_run_finds_a_missing_realization(tmp_path, ran, point_release):
    project = _project(
        tmp_path,
        [point_release],
        variants={"hrrr": {}, "err": {**_XYERR, "realizations": 2, "krand": 4}},
    )
    _write_particles(project, point_release)
    _write_particles(project, point_release, "err", 0)

    _run(project)

    assert ran[0]["ids"] == [point_release.id]
    missing = project.incomplete()
    assert _pairs(missing) == [(point_release.id, "err")]
    assert missing["realization"].tolist() == [1]


def test_run_runs_the_releases_it_is_given_in_this_process(tmp_path, ran):
    project = _project(tmp_path)

    table = _run(project, releases=[_release(13).id])

    assert [call["ids"] for call in ran] == [[_release(13).id]]
    assert list(table["release"]) == [_release(13).id]
    assert list(table["state"]) == ["pending"]  # the fake ran nothing


@pytest.mark.parametrize("method", ["run", "submit"])
def test_run_and_submit_take_their_options_by_keyword_only(tmp_path, ran, method):
    """Release ids passed first are not read as ``skip_existing`` (which ran the whole project)."""
    project = _project(tmp_path)

    with pytest.raises(TypeError, match="positional"):
        getattr(project, method)([_release(12).id])
    assert ran == []


def test_run_refuses_a_release_the_project_does_not_have(tmp_path, ran):
    project = _project(tmp_path)

    with pytest.raises(ValueError, match="nope"):
        _run(project, releases=["nope"])
    assert ran == []


def test_submit_needs_the_slurm_backend(tmp_path):
    project = _project(tmp_path)

    with pytest.raises(ValueError, match="submit sends work to a scheduler"):
        project.submit()


def test_run_on_slurm_submits_and_waits(tmp_path, monkeypatch):
    project = _project(
        tmp_path,
        [_release(12)],
        execution={"backend": "slurm", "slurm": {"n_workers": 1, "time": "01:00:00"}},
    )
    submitted, waited, slept = [], [], []

    def submit(project, pending, execution, skip_existing, compute_root):
        submitted.append(
            {"pending": pending, "execution": execution, "compute_root": compute_root}
        )
        return "777", "kingspeak"

    def wait(job_id, *, cluster=None):
        waited.append((job_id, cluster))

    monkeypatch.setattr("runtraj.execution.slurm.submit_array", submit)
    monkeypatch.setattr("runtraj.execution.slurm.wait", wait)
    monkeypatch.setattr("runtraj.execution.arrays.time.sleep", slept.append)

    status = project.run(compute_root="/s")

    assert waited == [("777", "kingspeak")]
    assert slept == [60]  # nothing ran, so it listed once more before saying so
    assert submitted[0]["pending"] == [_release(12).id]
    assert submitted[0]["compute_root"] == "/s"
    assert submitted[0]["execution"].backend == "slurm"
    # The status of what was submitted; nothing ran here.
    assert list(status["release"]) == [_release(12).id]
    assert list(status["state"]) == ["pending"]


# ---------------------------------------------------------------------------
# A selection of simulations
# ---------------------------------------------------------------------------


@pytest.fixture
def selecting(tmp_path):
    """A project of two releases under two variants, with nothing run."""
    return _project(tmp_path, variants={"hrrr": {}, "long": {"n_hours": -48}})


def test_a_selection_is_rows_of_simulations(selecting):
    sims = selecting.simulations

    status = selecting.status(sims[sims["variant"] == "long"])

    assert list(status["variant"]) == ["long", "long"]
    assert list(status["release"]) == [_release(12).id, _release(13).id]


def test_a_selection_is_a_mask_over_simulations(selecting):
    sims = selecting.simulations
    mask = sims["release"] == _release(13).id

    by_series = selecting.status(mask)
    by_array = selecting.incomplete(mask.to_numpy())
    by_list = selecting.status(mask.tolist())

    for table in (by_series, by_array, by_list):
        assert set(table["release"]) == {_release(13).id}
        assert list(table["variant"]) == ["hrrr", "long"]


def test_a_series_mask_is_read_by_its_index_not_its_position(selecting):
    sims = selecting.simulations.sort_values("time", ascending=False)
    mask = sims["release"] == _release(13).id

    status = selecting.status(mask)

    assert set(status["release"]) == {_release(13).id}
    assert list(status["variant"]) == ["hrrr", "long"]


@pytest.mark.parametrize("dtype", ["boolean", "bool[pyarrow]"])
def test_a_mask_with_missing_values_selects_nothing_there(selecting, dtype):
    sims = selecting.simulations
    mask = pd.Series(
        [pd.NA, True, False, pd.NA][: len(sims)], dtype=dtype, index=sims.index
    )

    status = selecting.status(mask)

    assert len(status) == 1
    assert status["release"].iloc[0] == sims["release"].iloc[1]
    assert status["variant"].iloc[0] == sims["variant"].iloc[1]


def test_a_complete_pyarrow_mask_is_a_mask(selecting):
    sims = selecting.simulations
    mask = (sims["release"] == _release(13).id).astype("bool[pyarrow]")

    assert set(selecting.status(mask)["release"]) == {_release(13).id}


def test_a_selection_is_any_table_with_release_and_variant_columns(selecting):
    import pyarrow as pa

    table = pa.table({"release": [_release(12).id], "variant": ["long"]})
    extra = pd.DataFrame(
        {"release": [_release(12).id], "variant": ["long"], "note": ["x"]}
    )

    status = selecting.status(table)
    kept = selecting.status(extra)

    assert list(status["variant"]) == ["long"]
    assert "model" in status.columns  # the rest of the row, from simulations
    assert list(kept["note"]) == ["x"]


def test_a_table_without_realization_selects_every_realization(tmp_path):
    project = _project(
        tmp_path, [_release(12)], variants={"ens": {"realizations": 2, "krand": 4}}
    )

    status = project.status(
        pd.DataFrame({"release": [_release(12).id], "variant": ["ens"]})
    )

    assert list(status["realization"]) == [0, 1]


def test_a_table_selects_the_realizations_it_names_once(tmp_path):
    import pyarrow as pa

    project = _project(
        tmp_path, [_release(12)], variants={"ens": {"realizations": 3, "krand": 4}}
    )
    sims = project.simulations
    one = sims[sims["realization"] == 0]

    assert list(project.status(pa.Table.from_pandas(one))["realization"]) == [0]
    assert len(project.status(pa.Table.from_pandas(sims))) == 3
    # Rows listed twice do not multiply the simulations.
    assert len(project.status(sims[["release", "variant"]])) == 3


def _as_table(kind, frame):
    import pyarrow as pa

    return (
        frame if kind == "pandas" else pa.Table.from_pandas(frame, preserve_index=False)
    )


@pytest.mark.parametrize("kind", ["pandas", "pyarrow"])
def test_a_mask_made_from_a_returned_table_selects_the_same_simulations(
    selecting, kind
):
    sims = selecting.simulations
    last = _release(13).id
    status = selecting.status(
        _as_table(kind, sims[sims["release"] == last][["release", "variant"]])
    )

    again = selecting.status(status["variant"] == "long")

    assert list(status.index) == list(sims.index[sims["release"] == last])
    assert list(zip(again["release"], again["variant"], strict=True)) == [
        (last, "long")
    ]


def test_a_table_with_an_empty_realization_column_keeps_the_simulations_index(
    selecting,
):
    import pyarrow as pa

    sims = selecting.simulations
    status = selecting.status(pa.Table.from_pandas(sims.iloc[1:], preserve_index=False))

    assert list(status.index) == list(sims.index[1:])


@pytest.mark.parametrize("kind", ["pandas", "pyarrow"])
def test_a_mask_made_from_a_returned_ensemble_table_selects_the_same_simulations(
    tmp_path, kind
):
    project = _project(
        tmp_path,
        [_release(12), _release(13)],
        variants={"ens": {"realizations": 2, "krand": 4}},
    )
    sims = project.simulations
    one = sims[sims["release"] == _release(13).id][
        ["release", "variant", "realization"]
    ]
    status = project.status(_as_table(kind, one))

    again = project.status(status["realization"] == 1)

    assert list(status.index) == list(sims.index[sims["release"] == _release(13).id])
    assert list(zip(again["release"], again["realization"], strict=True)) == [
        (_release(13).id, 1)
    ]


@pytest.mark.parametrize(
    ("sel", "error", "match"),
    [
        (pd.DataFrame({"release": ["r"]}), ValueError, r"has no \['variant'\]"),
        ("hrrr", ValueError, "a mask over project.simulations"),
        (
            pd.DataFrame({"release": ["r"], "variant": ["nope"]}),
            ValueError,
            r"No variant \['nope'\]",
        ),
    ],
)
def test_a_selection_that_is_not_one_is_refused(selecting, sel, error, match):
    with pytest.raises(error, match=match):
        selecting.status(sel)


@pytest.mark.parametrize("method", ["status", "incomplete", "particles"])
def test_a_selection_with_a_release_id_the_project_lacks_is_refused(selecting, method):
    typo = pd.DataFrame(
        {"release": [_release(12).id + "0"], "variant": ["hrrr"]}
    )  # a typo in the id
    with pytest.raises(ValueError, match=r"1 release ids are not in this project"):
        getattr(selecting, method)(typo)


def test_a_selection_of_an_ensemble_with_a_mistyped_id_names_the_id(tmp_path):
    project = _project(
        tmp_path, [_release(12)], variants={"ens": {"realizations": 2, "krand": 4}}
    )
    typo = pd.DataFrame({"release": ["nope"], "variant": ["ens"]})
    with pytest.raises(ValueError, match=r"release ids are not in this project"):
        project.status(typo)


def test_relative_paths_start_from_the_project_not_the_working_directory(
    tmp_path, monkeypatch, point_release
):
    monkeypatch.setenv("MET_ROOT", str(tmp_path / "archive"))
    (tmp_path / "real_output").mkdir()
    (tmp_path / "output_link").symlink_to(tmp_path / "real_output")
    Project.init(
        tmp_path / "proj",
        releases=[point_release],
        mets={
            "local": "met",
            "shared": {"directory": "$MET_ROOT/hrrr"},
        },
        models={"hysplit": {"n_hours": -24}},
        output=str(tmp_path / "output_link"),
        variants={"local": {}, "shared": {}},
    )
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)

    project = Project(tmp_path / "proj")
    variants = project.variants
    assert variants["local"].met_config.directory == project.directory / "met"
    assert variants["shared"].met_config.directory == (
        (tmp_path / "archive/hrrr").resolve()
    )
    # Reached through a link, the output is the directory it points to.
    assert project.output == Output((tmp_path / "real_output").resolve())
    # A simulation finds relative file names in its settings from the project.
    assert project.simulation(point_release.id, "local").directory == project.directory


def test_a_model_directory_starts_from_the_project_like_a_met_directory(
    tmp_path, monkeypatch, point_release
):
    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))  # Windows reads this one
    make_hysplit_dir(tmp_path / "proj" / "hysplit")
    make_hysplit_dir(home / "hysplit")
    Project.init(
        tmp_path / "proj",
        releases=[point_release],
        mets={"hrrr": "met"},
        models={"hysplit": {"directory": "hysplit", "n_hours": -24}},
        variants={"here": {}, "home": {"directory": "~/hysplit"}},
    )
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)

    project = Project(tmp_path / "proj")

    here, away = project.variants["here"], project.variants["home"]
    assert here.transport.directory == project.directory / "hysplit"
    assert away.transport.directory == (home / "hysplit").resolve()


def test_init_refuses_a_variant_with_bad_settings_and_writes_nothing(tmp_path):
    """A variant's transport settings are checked before config.yaml is written."""
    met = make_met_config(str(tmp_path / "met"))
    with pytest.raises(ValueError, match="numpr"):
        Project.init(
            tmp_path / "proj", mets={"hrrr": met}, variants={"hrrr": {"numpr": 10}}
        )
    assert not (tmp_path / "proj" / "config.yaml").exists()


# ---------------------------------------------------------------------------
# Input tables
# ---------------------------------------------------------------------------


def test_a_table_is_kept_as_parquet_and_added_to(tmp_path):
    project = _project(tmp_path)
    first = pd.DataFrame({"release": ["a", "b"], "weight": [1.0, 2.0]})

    path = project.add_table("kernels", first)
    project.add_table(
        "kernels", pd.DataFrame({"release": ["b", "c"], "weight": [9.0, 3.0]})
    )

    assert path == project.directory / "tables" / "kernels.parquet"
    assert path == project.table_path("kernels")
    held = pd.read_parquet(path)
    # Rows of a release the table holds are left out.
    assert list(held["release"]) == ["a", "b", "c"]
    assert list(held["weight"]) == [1.0, 2.0, 3.0]


def test_a_table_without_a_release_column_keeps_every_row(tmp_path):
    project = _project(tmp_path)
    rows = pd.DataFrame({"level": [1, 2]})

    project.add_table("levels", rows)
    project.add_table("levels", rows)

    assert list(pd.read_parquet(project.table_path("levels"))["level"]) == [1, 2, 1, 2]


def test_a_table_refuses_other_columns_and_a_bad_name(tmp_path):
    project = _project(tmp_path)
    project.add_table("kernels", pd.DataFrame({"release": ["a"], "weight": [1.0]}))

    with pytest.raises(ValueError, match="has the columns"):
        project.add_table("kernels", pd.DataFrame({"release": ["b"], "w": [1.0]}))
    with pytest.raises(ValueError, match="A table name is letters"):
        project.table_path("../kernels")


@pytest.mark.parametrize("keep_workdir", [False, True])
def test_a_failed_runs_kept_workdir_leaves_out_its_particle_file(
    tmp_path, monkeypatch, keep_workdir
):
    from runtraj.exceptions import SimulationError
    from runtraj.execution import ExecutionConfig
    from runtraj.models.hysplit.particle import PARTICLE_FILE

    def fail(model, release, transport, met, workdir, **kwargs):
        (workdir / "CONTROL").write_text("inputs")
        (workdir / PARTICLE_FILE).write_text("a partial particle file")
        raise SimulationError("the run stopped", reason="MET_COVERAGE")

    monkeypatch.setattr("runtraj.execution.worker.run_model", fail)
    project = _project(tmp_path, [_release(12)])
    _run(project, execution=ExecutionConfig(keep_workdir=keep_workdir))

    kept = project.simulation(_release(12).id, "hrrr").kept_workdir
    assert (kept / "CONTROL").read_text() == "inputs"
    assert (kept / PARTICLE_FILE).exists() == keep_workdir


# ---------------------------------------------------------------------------
# Release labels
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("label", ["state", "model", "variant", "particles"])
def test_a_label_named_like_a_column_the_project_adds_is_refused_when_read(
    tmp_path, label
):
    project = _project(tmp_path, [_release(12)])
    project.releases_path.write_text(
        f"time,longitude,latitude,height,{label}\n2023-01-01 12:00,-111.85,40.77,5,x\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match=rf"label may not be named \['{label}'\]"):
        _ = Project(project.directory).releases


@pytest.mark.parametrize("label", ["state", "model"])
def test_a_label_named_like_a_column_the_project_adds_is_refused_when_added(
    tmp_path, label
):
    project = _project(tmp_path, [_release(12)])
    before = project.releases_path.read_text(encoding="utf-8")
    with pytest.raises(ValueError, match=rf"label may not be named \['{label}'\]"):
        project.add_releases([_release(14, **{label: "x"})])
    assert project.releases_path.read_text(encoding="utf-8") == before


@pytest.mark.parametrize("label", ["group", "height_ref", "lat", "altitude", "Group"])
def test_a_label_named_like_a_releases_csv_column_is_refused(tmp_path, label):
    with pytest.raises(ValueError, match=rf"label may not be named \['{label}'\]"):
        _project(tmp_path, [_release(12, **{label: "x"})])
    assert not (tmp_path / "proj").exists()
    project = _project(tmp_path, [_release(12)])
    before = project.releases_path.read_text(encoding="utf-8")
    with pytest.raises(ValueError, match=rf"label may not be named \['{label}'\]"):
        project.add_releases([_release(14, **{label: "x"})])
    assert project.releases_path.read_text(encoding="utf-8") == before


def test_a_label_named_like_a_stage_is_refused_when_added(tmp_path):
    project = _project(
        tmp_path,
        [_release(12)],
        stages={"count": {"class": "tests.fixtures.stages.CountStage"}},
    )
    before = project.releases_path.read_text(encoding="utf-8")
    with pytest.raises(ValueError, match=r"label may not be named \['count'\]"):
        project.add_releases([_release(14, count="x")])
    assert project.releases_path.read_text(encoding="utf-8") == before


def test_a_label_named_like_a_stage_is_refused_when_the_project_is_made(tmp_path):
    with pytest.raises(ValueError, match=r"label may not be named \['count'\]"):
        _project(
            tmp_path,
            [_release(12, count="x")],
            stages={"count": {"class": "tests.fixtures.stages.CountStage"}},
        )
    assert not (tmp_path / "proj").exists()


def test_a_label_named_like_a_stage_is_refused_in_the_simulations(tmp_path):
    project = _project(
        tmp_path,
        [_release(12)],
        stages={"count": {"class": "tests.fixtures.stages.CountStage"}},
    )
    project.releases_path.write_text(
        "time,longitude,latitude,height,count\n2023-01-01 12:00,-111.85,40.77,5,x\n",
        encoding="utf-8",
    )
    project = Project(project.directory)
    assert list(project.releases["count"]) == ["x"]  # reading needs no stage
    with pytest.raises(ValueError, match=r"label may not be named \['count'\]"):
        _ = project.simulations


def test_views_are_cached(tmp_path):
    project = make_project(tmp_path)

    assert project.config is project.config
    assert project.releases is project.releases
    assert project._simulations is project._simulations
    assert project.variants is project.variants
    assert project.plot is project.plot


def test_add_releases_appends_in_the_files_own_columns(tmp_path, column_release):
    """A hand-written file keeps its columns, its group values, and extra columns."""
    project = make_project(tmp_path)
    text = (
        "group,time,latitude,longitude,height,scene\n"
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
    project = make_project(tmp_path)
    project.releases_path.write_text("time,latitude,longitude,height\n")
    with pytest.raises(ValueError, match="group"):
        project.add_releases([column_release])

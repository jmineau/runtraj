"""Tests for Project.fetch and runtraj fetch: the met files the unfinished simulations need, got once."""

import datetime as dt
import signal
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import arlmet.archives
import pandas as pd
import pytest
from arlmet.archives import HRRRArchive
from typer.testing import CliRunner

from runtraj import models
from runtraj.cli import app
from runtraj.models.hysplit import HysplitMetConfig, Met
from runtraj.project import Project
from tests.fixtures.factories import blocks, write_arl_file
from tests.fixtures.output import fake_particles
from tests.fixtures.platform import not_on_windows

from .fixtures.factories import (
    make_met_config,
    make_met_files,
    make_project,
    make_release,
)

runner = CliRunner()

BOUNDS = {"xmin": -113.0, "xmax": -110.0, "ymin": 39.0, "ymax": 42.0}


class FakeHRRR(HRRRArchive):
    """
    HRRR's file names and 6 h blocks, with no network.

    ``_download`` and ``_fetch_and_crop`` write a few bytes and note the
    file, so a test can say what was downloaded, in how many requests, and
    that a second ask downloads nothing. A file whose URL holds a string in
    ``missing`` is not on the server. When ``error`` is set, every download
    raises it.
    """

    def __init__(self) -> None:
        super().__init__()
        self.downloaded: list[str] = []
        self.requests: list[tuple[pd.Timestamp, pd.Timestamp]] = []
        self.missing: set[str] = set()
        self.error: Exception | None = None

    def fetch(self, start, end, **kwargs):
        self.requests.append((pd.Timestamp(start), pd.Timestamp(end)))
        return super().fetch(start, end, **kwargs)

    def _download(self, url, dest, opts, **kwargs):
        if self.error is not None:
            raise self.error
        if any(text in url for text in self.missing):
            raise FileNotFoundError(f"{url} is not in the archive")
        self.downloaded.append(dest.name)
        dest.write_bytes(b"arl")

    def _fetch_and_crop(self, url, dest, opts, *, bbox, levels):
        self._download(url, dest, opts)


@pytest.fixture
def archive(monkeypatch) -> FakeHRRR:
    """The archive every met that downloads ``hrrr`` gets."""
    fake = FakeHRRR()
    monkeypatch.setattr(arlmet.archives, "get_archive", lambda name, **options: fake)
    return fake


def _release(day: int, hour: int):
    return make_release(dt.datetime(2024, 7, day, hour), -111.85, 40.77)


def _project(tmp_path: Path, releases, *, n_hours: int = -3, **met) -> Project:
    """A project that downloads HRRR into ``tmp_path / "met"``, cropped, and makes particles only."""
    fields = {
        "directory": tmp_path / "met",
        "download": "hrrr",
        "subgrid_bounds": BOUNDS,
        "subgrid_levels": 4,
        **met,
    }
    return make_project(tmp_path, releases, mets={"hrrr": fields}, n_hours=n_hours)


class _Stop(Exception):
    """Raised where HYSPLIT would start."""


def _files_a_run_gets(project: Project, release_ids, monkeypatch, tmp_path):
    """
    Return the met files that runs of *release_ids* ask for.

    Each is run through the transport model (:func:`runtraj.models.run_model`) up to
    the point where HYSPLIT would start, and the files :meth:`Met.files_for`
    returns are noted.
    """
    got: list[Path] = []
    files_for = Met.files_for

    def note(self, window):
        files = files_for(self, window)
        got.extend(files)
        return files

    def stop(*args, **kwargs):
        raise _Stop

    monkeypatch.setattr(Met, "files_for", note)
    monkeypatch.setattr(Met, "check_files", lambda self, files, window: None)
    monkeypatch.setattr("runtraj.models.hysplit.model.write_inputs", stop)
    for rid in release_ids:
        sim = project.simulation(rid, "hrrr")
        with pytest.raises(_Stop):
            models.run_model(
                sim.variant.model,
                sim.release,
                sim.transport,
                sim.variant.met_config,
                tmp_path / "workdir",
            )
    monkeypatch.undo()
    return got


# ---------------------------------------------------------------------------
# The files a run would ask for
# ---------------------------------------------------------------------------

#: Hours that reach across a block, fill one block, and are a week apart.
RELEASES = [
    _release(2, 3),
    _release(2, 7),
    _release(2, 8),
    _release(2, 20),
    _release(9, 1),
]


def test_fetch_gets_exactly_the_files_the_runs_ask_for(tmp_path, archive, monkeypatch):
    fetched = _project(tmp_path / "fetch", RELEASES, n_hours=-6)
    files = fetched.fetch()
    other = _project(tmp_path / "run", RELEASES, n_hours=-6)
    ran = _files_a_run_gets(
        other, other.releases["release"], monkeypatch, tmp_path / "wd"
    )

    assert files["message"].isna().all()
    assert len(files) == 7
    # Same names, in two met directories: the crop is in the name.
    assert sorted(Path(f).name for f in files["file"]) == sorted({p.name for p in ran})
    assert all(Path(f).is_file() for f in files["file"])
    assert set(files["met"]) == {"hrrr"}


def test_runs_after_a_fetch_download_nothing(tmp_path, archive, monkeypatch):
    project = _project(tmp_path, RELEASES, n_hours=-6)
    project.fetch()
    downloaded = list(archive.downloaded)

    ran = _files_a_run_gets(
        project, project.releases["release"], monkeypatch, tmp_path / "wd"
    )

    assert len(downloaded) == 7
    assert archive.downloaded == downloaded
    assert len(ran) > 0


def test_a_fetch_asks_the_archive_once_for_windows_that_overlap(tmp_path, archive):
    project = _project(tmp_path, RELEASES, n_hours=-6)

    project.fetch()

    # 2 July 03:00, 07:00 and 08:00 (-6 h) overlap; 20:00 and 9 July do not.
    assert len(archive.requests) == 3


# ---------------------------------------------------------------------------
# What is left to run
# ---------------------------------------------------------------------------


def test_a_selection_limits_the_fetch(tmp_path, archive):
    project = _project(tmp_path, RELEASES, n_hours=-6)
    sims = project.simulations

    files = project.fetch(sims[sims["release"] == RELEASES[-1].id])

    assert len(files) == 2  # 8 July 18-23 and 9 July 00-05
    assert all("202407" in f for f in files["file"])
    assert not any("20240702" in f for f in files["file"])


# ---------------------------------------------------------------------------
# Files that cannot be had
# ---------------------------------------------------------------------------


def test_a_file_the_archive_lacks_is_reported_for_its_times_alone(tmp_path, archive):
    # 2 July 06:00 and 12:00 (-12 h) overlap, so they are asked for together;
    # only the second needs the 12-17 block.
    releases = [_release(2, 6), _release(2, 12)]
    project = _project(tmp_path, releases, n_hours=-12)
    archive.missing = {"20240702_12-17"}

    files = project.fetch()

    failed = files[files["message"].notna()]
    assert len(failed) == 1
    assert "2024-07-02 00:00 to 2024-07-02 12:00" in failed["message"].iloc[0]
    assert "not in the archive" in failed["message"].iloc[0]
    assert failed["file"].isna().all()
    have = files[files["file"].notna()]
    assert len(have) == 3  # 1 July 18-23, 2 July 00-05 and 06-11
    assert all(Path(f).is_file() for f in have["file"])


def test_a_date_before_the_archive_begins_is_reported(tmp_path, archive):
    project = _project(
        tmp_path, [make_release(dt.datetime(2015, 1, 1, 12), -111.8, 40.7)]
    )

    files = project.fetch()

    assert files["file"].isna().all()
    assert "archive begins" in files["message"].iloc[0]


def test_a_met_without_download_is_only_checked(tmp_path):
    met_dir = tmp_path / "met"
    release = make_release(dt.datetime(2023, 1, 1, 12), -111.85, 40.77)
    make_met_files(met_dir, release.time, -1)  # a run of -3 h needs more
    project = Project.init(
        tmp_path / "proj",
        releases=[release],
        **blocks(
            mets={"hrrr": make_met_config(met_dir)}, n_hours=-3, variants={"hrrr": {}}
        ),
    )
    before = sorted(met_dir.iterdir())

    files = project.fetch()
    found = project.check()

    problems = files[files["message"].notna()]
    assert len(problems) == 1
    assert "2023-01-01 09:00" in problems["message"].iloc[0]
    assert list(found["check"]) == ["met_files"]
    assert "2023-01-01 09:00" in found["message"].iloc[0]
    # Only arlmet's catalog table is new: the folder is writable, so it sits beside the files.
    new = sorted(set(met_dir.iterdir()) - set(before))
    assert [p.name for p in new] == [".arlmet-catalog-recursive.csv"]
    assert files["file"].isna().all()  # a run with a file missing has none to read


def test_a_met_without_download_that_is_complete_is_ready(tmp_path):
    met_dir = tmp_path / "met"
    release = make_release(dt.datetime(2023, 1, 1, 12), -111.85, 40.77)
    make_met_files(met_dir, release.time, -3)
    project = Project.init(
        tmp_path / "proj",
        releases=[release],
        **blocks(
            mets={"hrrr": make_met_config(met_dir)}, n_hours=-3, variants={"hrrr": {}}
        ),
    )

    files = project.fetch()

    assert files["message"].isna().all()
    assert len(files) == 4  # 09:00 to 12:00, the run's hours


# ---------------------------------------------------------------------------
# Met.fetch
# ---------------------------------------------------------------------------


def _window(start: str, end: str):
    return pd.Timestamp(start), pd.Timestamp(end)


def test_met_fetch_asks_once_for_overlapping_windows_and_apart_for_the_rest(
    tmp_path, archive
):
    met = Met(HysplitMetConfig(directory=tmp_path, download="hrrr"))

    files = met.fetch(
        [
            _window("2024-07-02 00:00", "2024-07-02 06:00"),
            _window("2024-07-02 04:00", "2024-07-02 10:00"),
            _window("2024-07-02 10:00", "2024-07-02 11:00"),  # only touches
            _window("2024-07-02 00:00", "2024-07-02 06:00"),  # a repeat
        ]
    )

    assert len(archive.requests) == 2
    assert files["message"].isna().all()


def test_met_fetch_errors_other_than_a_missing_file_are_not_swallowed(
    tmp_path, archive, monkeypatch
):
    met = Met(HysplitMetConfig(directory=tmp_path, download="hrrr"))

    def no_extra(*args, **kwargs):
        raise ImportError("fsspec is required")

    monkeypatch.setattr(archive, "fetch", no_extra)

    with pytest.raises(ImportError, match="fsspec"):
        met.fetch([_window("2024-07-02 00:00", "2024-07-02 06:00")])


# ---------------------------------------------------------------------------
# runtraj fetch
# ---------------------------------------------------------------------------


def _finish(project: Project, release) -> None:
    """Write particles for *release*, which completes its simulation."""
    sim = project.simulation(release.id, "hrrr")
    project.output.write_result(sim.variant, release, fake_particles(release), [])


def test_a_finished_simulation_needs_no_met(tmp_path, archive):
    project = _project(tmp_path, RELEASES, n_hours=-6)
    _finish(project, RELEASES[-1])  # the only release of 9 July

    files = project.fetch()

    assert len(files) == 5
    assert not any("20240709" in name for name in archive.downloaded)


def test_a_project_with_nothing_left_to_run_fetches_nothing(tmp_path, archive):
    project = _project(tmp_path, RELEASES[:1])
    _finish(project, RELEASES[0])

    files = project.fetch()

    assert files.empty
    assert list(files.columns) == ["met", "file", "message"]
    assert archive.requests == []


def _fetch(project: Project, *args):
    """Run ``runtraj fetch`` on *project*."""
    return runner.invoke(app, ["fetch", str(project.directory), *map(str, args)])


def test_fetch_prints_the_files_and_exits_with_0(tmp_path, archive):
    project = _project(tmp_path, RELEASES, n_hours=-6)

    result = _fetch(project)

    assert result.exit_code == 0, result.output
    assert "Met hrrr: 7 files ready" in result.output
    assert len(archive.downloaded) == 7


def test_fetch_exits_with_1_when_a_file_could_not_be_had(tmp_path, archive):
    project = _project(tmp_path, RELEASES, n_hours=-6)
    archive.missing = {"20240709"}

    result = _fetch(project)

    assert result.exit_code == 1
    assert "Met hrrr: 5 files ready" in result.output
    assert "could not get the files for these times" in result.output
    assert "2024-07-08 19:00 to 2024-07-09 01:00" in result.output


def _s3_answer(status, code):
    """Return what s3fs raises for S3's answer with this status and error code."""
    translate = pytest.importorskip("s3fs.errors").translate_boto_error
    botocore = pytest.importorskip("botocore.exceptions")
    answer = {"ResponseMetadata": {"HTTPStatusCode": status}, "Error": {"Code": code}}
    return translate(botocore.ClientError(answer, "GetObject"))


def _botocore(name):
    """Return botocore's error of this name, as a failed connection raises it."""
    return getattr(pytest.importorskip("botocore.exceptions"), name)(endpoint_url="u")


def _http_failed(status):
    """Return what fsspec's HTTP filesystem raises for any failure: ``FileNotFoundError``, from the error."""
    answered = RuntimeError("the server answered")
    answered.status = status
    error = FileNotFoundError("http://archive/file")
    error.__cause__ = answered
    return error


@pytest.mark.parametrize(
    ("make_error", "code"),
    [
        # The archive does not have the file: a retry would not help.
        pytest.param(lambda: _s3_answer(404, "NoSuchKey"), 1, id="NoSuchKey 404"),
        pytest.param(lambda: _http_failed(404), 1, id="http 404"),
        pytest.param(lambda: FileNotFoundError("gone"), 1, id="file not found"),
        # The archive is busy or the connection failed: run it again.
        pytest.param(lambda: _s3_answer(503, "SlowDown"), 3, id="SlowDown 503"),
        pytest.param(
            lambda: _s3_answer(500, "InternalError"), 3, id="InternalError 500"
        ),
        pytest.param(lambda: _http_failed(503), 3, id="http 503"),
        pytest.param(lambda: _http_failed(429), 3, id="http 429"),
        pytest.param(lambda: ConnectionResetError("reset"), 3, id="reset"),
        pytest.param(lambda: _botocore("ReadTimeoutError"), 3, id="read timeout"),
        pytest.param(lambda: _botocore("ConnectTimeoutError"), 3, id="connect timeout"),
        pytest.param(lambda: _botocore("EndpointConnectionError"), 3, id="refused"),
        # Anything else is not "the file is missing": the command group sorts it.
        pytest.param(lambda: PermissionError("denied"), 4, id="denied"),
        pytest.param(lambda: _s3_answer(403, "AccessDenied"), 4, id="AccessDenied 403"),
    ],
)
def test_fetch_exits_with_1_only_for_a_file_the_archive_lacks(
    tmp_path, archive, make_error, code
):
    project = _project(tmp_path, RELEASES[:1])
    archive.error = make_error()

    result = _fetch(project)

    assert result.exit_code == code, result.output
    if code == 1:
        assert "could not get the files for these times" in result.output


def test_a_busy_archive_stops_a_fetch_at_the_first_window(tmp_path, archive):
    """A throttled archive is asked once, not once for each window."""
    project = _project(tmp_path, RELEASES, n_hours=-6)
    archive.error = _s3_answer(503, "SlowDown")

    result = _fetch(project)

    assert result.exit_code == 3
    assert len(archive.requests) == 1


def test_fetch_exits_with_2_for_a_met_it_cannot_read(tmp_path):
    project = Project.init(
        tmp_path / "proj",
        releases=[_release(2, 3)],
        **blocks(
            mets={"hrrr": make_met_config(tmp_path / "met")},
            n_hours=-3,
            variants={"hrrr": {}},
        ),
    )
    (tmp_path / "met" / "header.arl").unlink()

    assert _fetch(project).exit_code == 2


def test_fetch_exits_with_2_for_a_directory_that_is_not_a_project(tmp_path):
    assert runner.invoke(app, ["fetch", str(tmp_path)]).exit_code == 2


def test_fetch_exits_with_3_when_interrupted(tmp_path, monkeypatch):
    project = _project(tmp_path, RELEASES[:1])

    def interrupt(self, sel=None, **_):
        raise KeyboardInterrupt

    monkeypatch.setattr(Project, "fetch", interrupt)

    result = _fetch(project)

    assert result.exit_code == 3
    assert "Interrupted" in result.output


def test_fetch_uses_the_output_directory_it_is_given(tmp_path, archive):
    project = _project(tmp_path, RELEASES[:1])
    other = tmp_path / "other_output"
    _finish(project, RELEASES[0])  # finished in the project's own output

    assert "No unfinished simulation" in _fetch(project).output
    result = _fetch(project, "--output", other)

    assert result.exit_code == 0, result.output
    assert "ready" in result.output  # nothing is finished in the other one


def test_fetch_gets_only_the_releases_it_is_given(tmp_path, archive):
    project = _project(tmp_path, RELEASES, n_hours=-6)
    ids = tmp_path / "ids.txt"
    ids.write_text(RELEASES[-1].id + "\n")

    result = _fetch(project, "--releases", ids)

    assert result.exit_code == 0, result.output
    assert "releases=1" in result.output
    assert len(archive.downloaded) == 2  # 8 July 18-23 and 9 July 00-05
    assert not any("20240702" in name for name in archive.downloaded)


def test_fetch_reads_a_submissions_releases_parquet(tmp_path, archive):
    """The fetch job of ``runtraj submit`` reads the rows the array reads."""
    project = _project(tmp_path, RELEASES, n_hours=-6)
    parquet = tmp_path / "releases.parquet"
    project._rows_of([RELEASES[-1].id]).to_parquet(parquet, index=False)

    result = _fetch(project, "--releases", parquet)

    assert result.exit_code == 0, result.output
    assert len(archive.downloaded) == 2


def test_fetch_no_skip_fetches_for_runs_whose_particles_exist(tmp_path, archive):
    project = _project(tmp_path, RELEASES, n_hours=-6)
    for release in RELEASES:
        _finish(project, release)

    assert _fetch(project).exit_code == 0
    assert archive.downloaded == []
    result = _fetch(project, "--no-skip")
    assert result.exit_code == 0, result.output
    assert archive.downloaded


# ---------------------------------------------------------------------------
# runtraj fetch in a process of its own, stopped by a signal: SIGTERM as a pod or Slurm stops it, and Ctrl-C
# ---------------------------------------------------------------------------

#: Runs ``runtraj fetch`` in a process of its own, against an HRRR archive that
#: "downloads" a local file (arlmet's own download code runs, with its partial
#: file) and, unless told ``fast``, takes about ten seconds to copy it.
DRIVER = textwrap.dedent(
    """
    import shutil, sys, time
    from pathlib import Path

    import arlmet.archives as archives

    project, source, speed = sys.argv[1], Path(sys.argv[2]), sys.argv[3]


    class Local(archives.HRRRArchive):
        def _url(self, path, mirror):
            return str(source)

        def _storage_options(self, mirror):
            return {}


    def copy(src, dst, length=0):
        while chunk := src.read(1024):
            dst.write(chunk)
            if speed == "slow":
                time.sleep(0.01)


    shutil.copyfileobj = copy
    archives.get_archive = lambda name, **options: Local()
    sys.argv = ["runtraj", "fetch", project]
    from runtraj.cli import app

    app()
    """
)


def _fetch_process(tmp_path: Path, speed: str) -> subprocess.Popen:
    """Start ``runtraj fetch`` for the project in *tmp_path*, and return its process."""
    source = tmp_path / "remote"
    if not source.exists():
        write_arl_file(source)
        source.write_bytes(source.read_bytes() * 100)  # about 1 MB; copied whole
    driver = tmp_path / "driver.py"
    driver.write_text(DRIVER)
    return subprocess.Popen(
        [sys.executable, str(driver), str(tmp_path / "proj"), str(source), speed],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )


def _wait_for_partial(met: Path, process: subprocess.Popen) -> None:
    """Return once the download has begun, which is when its partial file exists."""
    for _ in range(600):
        if met.is_dir() and any(p.name.endswith(".partial") for p in met.iterdir()):
            return
        assert process.poll() is None, process.communicate()[0]
        time.sleep(0.05)
    raise AssertionError("the download never started")


@pytest.mark.parametrize(
    "signals",
    [
        [signal.SIGTERM],
        [signal.SIGINT],
        [signal.SIGTERM, signal.SIGTERM],
        [signal.SIGINT, signal.SIGINT],
        [signal.SIGTERM, signal.SIGINT],
    ],
    ids=["term", "int", "term-twice", "int-twice", "term-then-int"],
)
@not_on_windows("the test sends POSIX signals to a process")
def test_a_stopped_fetch_exits_with_3_and_leaves_no_partial_file(tmp_path, signals):
    _project(tmp_path, [_release(2, 3)], subgrid_bounds=None)
    met = tmp_path / "met"
    process = _fetch_process(tmp_path, "slow")
    _wait_for_partial(met, process)

    for sig in signals:
        process.send_signal(sig)
        time.sleep(0.02)
    output = process.communicate(timeout=60)[0]

    assert process.returncode == 3, output
    assert "Interrupted" in output
    assert sorted(p.name for p in met.iterdir()) == []


@not_on_windows("the test sends POSIX signals to a process")
def test_fetching_again_after_a_stop_gets_the_files_and_exits_with_0(tmp_path):
    _project(tmp_path, [_release(2, 3)], subgrid_bounds=None)
    met = tmp_path / "met"
    process = _fetch_process(tmp_path, "slow")
    _wait_for_partial(met, process)
    process.send_signal(signal.SIGTERM)
    process.communicate(timeout=60)

    again = _fetch_process(tmp_path, "fast")
    output = again.communicate(timeout=120)[0]

    assert again.returncode == 0, output
    assert "Met hrrr: 1 file ready" in output
    assert [p.name for p in met.iterdir()] == ["20240702_00-05_hrrr"]

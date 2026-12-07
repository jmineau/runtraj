"""Tests for the worker's SIGTERM handling."""

import contextlib
import os
import signal
import subprocess
import sys
import threading
import time

import pytest

from runtraj.execution.worker import _stop_once
from tests.fixtures.platform import not_on_windows


@pytest.fixture
def handlers():
    """Put SIGINT and SIGTERM back as they were: ``_stop_once`` leaves them ignored after a stop."""
    before = {s: signal.getsignal(s) for s in (signal.SIGINT, signal.SIGTERM)}
    yield before
    for sig, handler in before.items():
        signal.signal(sig, handler)


def test_a_sigterm_only_block_leaves_ctrl_c_alone(handlers):
    """``run_releases`` takes SIGTERM only: Ctrl-C keeps Python's own handler."""
    before = signal.getsignal(signal.SIGINT)
    with _stop_once((signal.SIGTERM,)):
        assert signal.getsignal(signal.SIGTERM) is not handlers[signal.SIGTERM]
        assert signal.getsignal(signal.SIGINT) is before
    assert signal.getsignal(signal.SIGTERM) is handlers[signal.SIGTERM]


@not_on_windows("the test sends POSIX signals to its own process")
def test_a_stopped_sigterm_only_block_ignores_the_next_sigterm(handlers):
    ctrl_c = signal.getsignal(signal.SIGINT)
    with pytest.raises(KeyboardInterrupt), _stop_once((signal.SIGTERM,)):
        signal.raise_signal(signal.SIGTERM)

    signal.raise_signal(signal.SIGTERM)  # ignored: this would end the test
    assert signal.getsignal(signal.SIGTERM) is signal.SIG_IGN
    assert signal.getsignal(signal.SIGINT) is ctrl_c


def test_stop_once_leaves_an_existing_handler_alone():
    """A SIGTERM handler the caller set stays in charge."""
    seen: list[int] = []
    previous = signal.signal(signal.SIGTERM, lambda signum, frame: seen.append(signum))
    try:
        handler = signal.getsignal(signal.SIGTERM)
        with _stop_once():
            assert signal.getsignal(signal.SIGTERM) is handler
            signal.raise_signal(signal.SIGTERM)  # no KeyboardInterrupt
        assert seen == [signal.SIGTERM]
    finally:
        signal.signal(signal.SIGTERM, previous)


@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGINT])
@not_on_windows("the test sends POSIX signals to its own process")
def test_the_first_stop_raises_and_the_next_are_ignored(handlers, sig):
    with pytest.raises(KeyboardInterrupt), _stop_once():
        os.kill(os.getpid(), sig)
        time.sleep(1)  # the signal is handled here

    os.kill(os.getpid(), signal.SIGINT)  # ignored: this would raise or end the test
    os.kill(os.getpid(), signal.SIGTERM)
    time.sleep(0.1)
    assert signal.getsignal(signal.SIGINT) is signal.SIG_IGN


def test_a_block_that_is_not_stopped_gives_the_handlers_back(handlers):
    with _stop_once():
        assert signal.getsignal(signal.SIGTERM) is not handlers[signal.SIGTERM]

    assert signal.getsignal(signal.SIGTERM) is handlers[signal.SIGTERM]
    assert signal.getsignal(signal.SIGINT) is handlers[signal.SIGINT]


def test_stop_once_does_nothing_outside_the_main_thread(handlers):
    seen = []

    def work():
        with _stop_once():
            seen.append(signal.getsignal(signal.SIGTERM))

    thread = threading.Thread(target=work)
    thread.start()
    thread.join()

    assert seen == [handlers[signal.SIGTERM]]


# ---------------------------------------------------------------------------
# runtraj run --cpus N, stopped by SIGTERM
# ---------------------------------------------------------------------------

#: A transport model whose run is a fake ``hycs_std`` that sleeps while ``slow`` exists.
_SLOW_PACKAGE = """
import os
from pathlib import Path

import pandas as pd
from pydantic import BaseModel
from runtraj.models import MetConfig, ModelRun, TransportConfig, TransportModel
from runtraj.models.hysplit.driver import run_hycs_std

class SlowConfig(TransportConfig):
    pass

class SlowMet(MetConfig):
    weather: str

    def settings(self):
        return {"weather": self.weather}

class SlowModel(TransportModel):
    name = "slow"
    config_class = SlowConfig
    met_config_class = SlowMet

    def sha256(self, config):
        return None

    def version(self, config):
        return "1.0"

    def data_files(self, config):
        return None

    def run(self, release, config, met, window, workdir=None, timeout=None):
        here = Path(os.environ["SLOW_DIR"])
        exe = workdir / "hycs_std"
        exe.write_text(
            "#!/bin/sh\\n"
            f"if [ -e {here}/slow ]; then echo $$ >> {here}/pids; exec sleep 60; fi\\n"
        )
        exe.chmod(0o755)
        run_hycs_std(workdir)
        return ModelRun(result=pd.DataFrame({
            "particle": [1, 2, 1, 2],
            "age": [0, 0, -60, -60],
            "lon": release.longitude,
            "lat": release.latitude,
            "zagl": release.altitude,
            "flux_sensitivity": [0.0, 0.0, 0.01, 0.01],
        }))
"""

#: Starts ``runtraj run`` with one multiprocessing start method.
_LAUNCH = """
import multiprocessing, sys
if __name__ == "__main__":
    multiprocessing.set_start_method(sys.argv[1])
    sys.argv = ["runtraj", *sys.argv[2:]]
    from runtraj.cli import app
    app()
"""

START_METHODS = [
    pytest.param(
        "fork",
        marks=pytest.mark.skipif(
            sys.platform == "darwin", reason="fork is unsafe on macOS"
        ),
    ),
    "spawn",
    "forkserver",
]


@pytest.mark.skipif(sys.platform == "win32", reason="needs POSIX signals and sh")
@pytest.mark.parametrize("method", START_METHODS)
def test_sigterm_stops_a_run_on_two_cpus_with_exit_3(tmp_path, method):
    """SIGTERM ends the HYSPLIT runs and the workers, and ``runtraj run`` exits 3."""
    (tmp_path / "slowpool").mkdir()
    (tmp_path / "slowpool" / "__init__.py").write_text(_SLOW_PACKAGE)
    (tmp_path / "launch.py").write_text(_LAUNCH)
    (tmp_path / "slow").touch()
    project = tmp_path / "project"
    project.mkdir()
    (project / "config.yaml").write_text(
        "models:\n  slow:\n    class: slowpool.SlowModel\n    n_hours: -1\n"
        "mets:\n  slow:\n    weather: hrrr\n"
        "variants:\n  slow: {}\n"
    )
    (project / "releases.csv").write_text(
        "time,longitude,latitude,altitude\n"
        + "".join(f"2023-01-01 {h:02d}:00:00,-111.85,40.77,5.0\n" for h in range(2))
    )
    command = [
        sys.executable,
        str(tmp_path / "launch.py"),
        method,
        "run",
        str(project),
        "--cpus",
        "2",
        "--compute-root",
        str(tmp_path / "work"),
    ]
    env = {
        **os.environ,
        "PYTHONPATH": os.pathsep.join(
            [str(tmp_path), os.environ.get("PYTHONPATH", "")]
        ),
        "SLOW_DIR": str(tmp_path),
    }
    pids = tmp_path / "pids"
    # Its own process group, so a failure leaves nothing running.
    proc = subprocess.Popen(
        command,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        start_new_session=True,
    )
    try:
        deadline = time.monotonic() + 60
        while not (pids.exists() and len(pids.read_text().split()) == 2):
            assert proc.poll() is None, proc.communicate()[0]
            assert time.monotonic() < deadline, "the fake hycs_std never ran twice"
            time.sleep(0.1)

        proc.send_signal(signal.SIGTERM)
        started = time.monotonic()
        try:
            output, _ = proc.communicate(timeout=20)
        except subprocess.TimeoutExpired:
            pytest.fail("runtraj run did not stop within 20 s of SIGTERM")
        assert time.monotonic() - started < 20
    finally:
        # macOS refuses to signal a group whose last processes are exiting
        # (PermissionError); such a group needs no cleanup either.
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(proc.pid, signal.SIGKILL)
        # The fake hycs_std runs have sessions of their own.
        for pid in pids.read_text().split() if pids.exists() else []:
            with contextlib.suppress(ProcessLookupError):
                os.kill(int(pid), signal.SIGKILL)

    assert proc.returncode == 3, output
    assert "stopped after 0 of 2 releases; the rest did not run" in output
    assert "interrupted=2" in output
    # The fake hycs_std runs were stopped, not left behind.
    for pid in map(int, pids.read_text().split()):
        with pytest.raises(ProcessLookupError):
            os.kill(pid, 0)
    # Nothing was written that a rerun would take for finished.
    assert not list((project / "output").glob("particles/*/date=*/*.parquet"))

    (tmp_path / "slow").unlink()
    done = subprocess.run(
        command, env=env, capture_output=True, text=True, timeout=60, check=False
    )
    assert done.returncode == 0, done.stdout + done.stderr
    assert len(list((project / "output").glob("particles/*/date=*/*.parquet"))) == 2

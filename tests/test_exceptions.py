"""Tests for runtraj.exceptions: one RuntrajError base, each under its builtin."""

import inspect

import pytest

import runtraj
from runtraj import exceptions
from runtraj.exceptions import (
    FailureReason,
    HYSPLITNotFoundError,
    MeteorologyError,
    MissingClassError,
    RuntrajError,
    SchedulerError,
    SimulationError,
    WorkerDiedError,
)

#: Each class and the parents it must have.
PARENTS = {
    RuntrajError: (Exception,),
    SimulationError: (RuntrajError, RuntimeError),
    MeteorologyError: (SimulationError, FileNotFoundError),
    HYSPLITNotFoundError: (RuntrajError, FileNotFoundError),
    MissingClassError: (RuntrajError, ImportError),
    WorkerDiedError: (RuntrajError, RuntimeError),
    SchedulerError: (RuntrajError, RuntimeError),
}


def test_every_exception_class_is_in_the_table():
    classes = {
        obj
        for _, obj in inspect.getmembers(exceptions, inspect.isclass)
        if issubclass(obj, BaseException) and obj.__module__ == exceptions.__name__
    }
    assert classes == set(PARENTS)
    assert set(exceptions.__all__) == {cls.__name__ for cls in PARENTS} | {
        "FailureReason"
    }


@pytest.mark.parametrize("cls", list(PARENTS), ids=lambda cls: cls.__name__)
def test_parents(cls):
    assert cls.__bases__ == PARENTS[cls]
    assert issubclass(cls, RuntrajError)


def test_runtraj_error_is_exported():
    assert runtraj.RuntrajError is RuntrajError


def test_simulation_error_keeps_its_reason_and_log():
    error = SimulationError("no particles", reason="NO_PARTICLE_DATA", log="the log")
    assert (str(error), error.reason, error.log) == (
        "no particles",
        "NO_PARTICLE_DATA",
        "the log",
    )
    assert MeteorologyError("no met").reason == "MET_COVERAGE"


def test_hysplit_not_found_is_not_a_failed_run():
    """A missing executable is a setup problem, so a worker reports it as an error."""
    assert not issubclass(HYSPLITNotFoundError, SimulationError)


#: The reason strings failure records hold; a record written before is read as is.
REASONS = {
    "MET_COVERAGE",
    "VARYING_MET_INTERVAL",
    "NO_PARTICLE_DATA",
    "NO_CONCENTRATION_DATA",
    "NO_TRAJECTORIES_DATA",
    "NO_RELEASE_ROWS",
    "FORTRAN_RUNTIME_ERROR",
    "TIMEOUT",
    "PARTICLE_LIMIT",
    "EXIT_STATUS",
    "RELEASE_REFUSED",
}


def test_every_failure_reason_is_a_string_that_is_its_name():
    assert {r.value for r in FailureReason} == REASONS
    assert all(r.name == r.value and isinstance(r, str) for r in FailureReason)


def test_a_failure_record_written_before_still_reads(tmp_path):
    from runtraj.output import FAILURE_SUFFIX, Output

    from .fixtures.output import VARIANT, release_at

    out = Output(tmp_path / "output")
    release = release_at()
    out.record_failure("particles", VARIANT, release.id, {"reason": "X"})
    (file,) = (tmp_path / "output").rglob(f"*{FAILURE_SUFFIX}")
    old = "stage: particles\nreason: TIMEOUT\nmessage: ran too long\ntime: '2026-11-01T00:00:00+00:00'\n"
    file.write_text(old)
    record = out.failure("particles", VARIANT, release.id)
    assert record is not None
    assert record["reason"] == FailureReason.TIMEOUT
    assert type(record["reason"]) is str


def test_a_simulation_error_carries_its_reason():
    err = SimulationError(
        "HYSPLIT failed (MET_COVERAGE).", reason=FailureReason.MET_COVERAGE
    )
    assert err.reason == "MET_COVERAGE"
    assert type(err.reason) is str  # the failure record's YAML writes only plain types
    assert SimulationError("no short name").reason is None


def test_a_missing_class_and_a_dead_worker_keep_their_builtins():
    assert issubclass(MissingClassError, ImportError)
    assert issubclass(WorkerDiedError, RuntimeError)

"""Tests for runtraj.simulation: a simulation is a value, and where its results are."""

import dataclasses

import pytest

from runtraj import Simulation
from runtraj.output import Output

from .fixtures.output import fake_particles, output_variant, release_at


def _sim(tmp_path, variant="hrrr") -> Simulation:
    return Simulation(
        release_at(), output_variant(variant), Output(tmp_path / "output")
    )


def test_a_simulation_is_a_frozen_value_that_creates_nothing(tmp_path):
    a, b = _sim(tmp_path), _sim(tmp_path)

    assert a == b and hash(a) == hash(b)
    assert a != _sim(tmp_path, "other")
    with pytest.raises(dataclasses.FrozenInstanceError):
        a.release = release_at(13)  # type: ignore[misc]
    assert a.id == (a.release.id, "hrrr", None)
    assert str(a) == f"{a.release.id}/hrrr"
    assert not (tmp_path / "output").exists()


def test_paths_are_none_until_the_run_exists(tmp_path):
    sim = _sim(tmp_path)
    rid = sim.release.id
    assert sim.path("particles") is None and sim.result_path is None
    assert sim.log_path is None and sim.kept_workdir is None
    assert not sim.has("particles") and not sim.has_result and not sim.is_complete
    assert sim.failure is None
    with pytest.raises(FileNotFoundError):
        _ = sim.particles

    sim.output.write_log(sim.variant, rid, "")  # makes the particles folder
    assert sim.result_path == sim.output.path("particles", sim.variant, rid)
    assert sim.result_path is not None and not sim.result_path.exists()
    assert sim.log_path == sim.output.log_path(sim.variant, rid)

    sim.output.write_result(sim.variant, sim.release, fake_particles(sim.release), [])
    assert sim.result_path.exists() and sim.has("particles") and sim.is_complete


def test_log_raises_when_there_is_none(tmp_path):
    with pytest.raises(FileNotFoundError, match="No log"):
        _ = _sim(tmp_path).log

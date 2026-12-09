"""
Every name ``varsiwant`` accepts is one ``hycs_std`` 5.1.0 reads.

``hycs_std`` stops at the first ``varsiwant`` name it does not know, before it
writes a particle, so a name the config allowed but HYSPLIT did not read gave a
run with no particles.
"""

from __future__ import annotations

import datetime as dt

from runtraj.models import run_model
from runtraj.models.hysplit import HysplitConfig, HysplitModel
from runtraj.models.hysplit.config import PARTICLE_COLUMNS
from runtraj.models.hysplit.versions import DSWF_FILLED, version_at_least
from runtraj.releases import PointRelease

from ..conftest import integration
from .conftest import reference_met

# time first, as the config has always listed them: the recorded runs
# were made with this order.
NAMES = ["time", *(n for n in PARTICLE_COLUMNS if n != "time")]


@integration
def test_hycs_std_writes_a_column_for_every_name_varsiwant_accepts(tmp_path, met_dir):
    release = PointRelease(
        time=dt.datetime(2021, 1, 15, 3, 0),
        longitude=-111.85,
        latitude=40.77,
        altitude=30.0,
    )
    # Before 5.2.0 dswf is 0 in every row, and runtraj refuses it.
    version = HysplitModel().version(HysplitConfig(n_hours=-2))
    names = (
        NAMES
        if version_at_least(version, DSWF_FILLED)
        else [n for n in NAMES if n != "dswf"]
    )
    config = HysplitConfig(n_hours=-2, numpar=20, varsiwant=names)

    run = run_model("hysplit", release, config, reference_met(met_dir), tmp_path, 600)

    assert not run.result.empty
    assert list(run.result.columns) == [PARTICLE_COLUMNS.get(n, n) for n in names]
    assert "convective_displacement" in run.result.columns

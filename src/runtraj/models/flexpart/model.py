"""FLEXPART 11 as a transport model."""

from __future__ import annotations

import contextlib
import datetime as dt
import hashlib
import os
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np
import pandas as pd

from runtraj._process import read_log, run_program
from runtraj.exceptions import FailureReason, ProgramNotFoundError, SimulationError
from runtraj.models import ModelRun, TransportModel
from runtraj.models.base import CHECK_COLUMNS
from runtraj.particles.table import column_release_rows
from runtraj.releases import ColumnRelease, MultiPointRelease

from .config import FlexpartConfig, flexpart_version
from .inputs import DATA_FILES, SPECIES_FILE, split, write_inputs
from .met import FlexpartMetConfig, catalog, files_for
from .output import PARTICLE_COLUMNS, read_partoutput

if TYPE_CHECKING:
    from runtraj.releases import Release

#: FLEXPART's output, kept in the workdir as the run's log.
LOG_FILE = "flexpart.log"

#: The line FLEXPART ends a run that worked with.
SUCCESS = "CONGRATULATIONS"

#: The lines of FLEXPART's output kept in a failure's message.
TAIL_LINES = 20


class FlexpartModel(TransportModel[FlexpartConfig]):
    """
    FLEXPART 11 as a transport model, the object ``get_model("flexpart")`` returns.

    :meth:`run` picks the GRIB files a release needs, writes FLEXPART's
    input files into the workdir (:func:`~runtraj.models.flexpart.inputs.write_inputs`),
    runs the checkout's executable there, and reads its particle output
    (:func:`~runtraj.models.flexpart.read_partoutput`). The particles
    carry FLEXPART's mixed-layer height and density at each particle, for a stage to
    read. Its met config's :meth:`~runtraj.models.flexpart.FlexpartMetConfig.open`
    opens a run's ERA5 files for :mod:`runtraj.sampling`, to read other met
    at the particles.
    """

    name = "flexpart"
    config_class = FlexpartConfig
    #: FLEXPART reads GRIB files, by valid time.
    met_config_class = FlexpartMetConfig
    log_file = LOG_FILE

    def columns(self, config: FlexpartConfig) -> tuple[str, ...]:
        """
        Return the particle columns every run writes, whatever *config*: position and the met at each particle.

        The fields runtraj turns on in ``PARTOPTIONS``, by the particle
        table's names (:data:`~runtraj.models.flexpart.PARTICLE_COLUMNS`),
        ``terrain_height`` among them.

        Examples
        --------
        >>> from runtraj.models.flexpart import FlexpartConfig
        >>> FlexpartModel().columns(
        ...     FlexpartConfig(n_hours=-24)
        ... )  # doctest: +NORMALIZE_WHITESPACE
        ('particle', 'age', 'lon', 'lat', 'zagl', 'mixed_layer_height', 'density',
         'pressure', 'temperature', 'specific_humidity', 'terrain_height')
        """
        return ("particle", "age", *PARTICLE_COLUMNS.values())

    def sha256(self, config: FlexpartConfig) -> str:
        """
        Return the SHA-256 of the FLEXPART executable *config* runs, which tells its build from any other.

        Raises
        ------
        ProgramNotFoundError
            If ``config.directory`` is not set, or the checkout has no such
            executable.
        """
        path = config.executable
        if not path.is_file():
            raise ProgramNotFoundError(
                f"No FLEXPART executable at {path}: build it in the checkout's "
                f"src/ with make eta={'yes' if config.eta else 'no'}."
            )
        return hashlib.sha256(path.read_bytes()).hexdigest()

    def data_files(self, config: FlexpartConfig) -> dict[str, str]:
        """
        Return the SHA-256 of each data file a run reads from the checkout's ``options/``, by name.

        The land-use and surface tables, and the species file: the particles
        change with them, so a changed file makes a new settings folder.

        Raises
        ------
        ProgramNotFoundError
            If the checkout lacks one of them, or ``config.directory`` is not set.
        """
        options = config.checkout / "options"
        paths = {name: options / name for name in DATA_FILES}
        paths[SPECIES_FILE] = options / "SPECIES" / SPECIES_FILE
        for path in paths.values():
            if not path.is_file():
                raise ProgramNotFoundError(f"The FLEXPART checkout has no {path}.")
        return {
            name: hashlib.sha256(path.read_bytes()).hexdigest()
            for name, path in paths.items()
        }

    def version(self, config: FlexpartConfig) -> str | None:
        """Return the version of the checkout in ``config.directory``, recorded but not hashed; ``None`` when it has none."""
        try:
            return flexpart_version(config.checkout)
        except FileNotFoundError:
            return None

    def result_files(self, config: FlexpartConfig) -> tuple[str, ...]:
        """
        Return the folder of a run's particle output, left out of a failed run's kept workdir.

        Examples
        --------
        >>> FlexpartModel().result_files(FlexpartConfig(n_hours=-24))
        ('output',)
        """
        return ("output",)

    def check_releases(
        self, releases: pd.DataFrame, config: FlexpartConfig
    ) -> pd.DataFrame:
        """
        Return the multipoint releases with more points than ``config.numpar``, which FLEXPART stops on.

        ``RELEASES`` gives each point at least one particle
        (``split``), so a point past
        ``numpar`` is written with ``PARTS=0``, and FLEXPART stops with
        "RELEASES file is corrupt" (``readoptions_mod.f90``).
        """
        points = releases.loc[
            releases["kind"] == "multipoint", "release"
        ].value_counts()
        bad = points[points > config.numpar]
        return pd.DataFrame(
            {
                "check": "release_refused",
                "release": bad.index,
                "message": [
                    f"A multipoint release of {n} points needs numpar of at least "
                    f"{n}, and numpar is {config.numpar}: FLEXPART stops on a "
                    "release with no particles."
                    for n in bad
                ],
            },
            columns=list(CHECK_COLUMNS),
        )

    def release_rows(
        self, particles: pd.DataFrame, release: Release, config: FlexpartConfig
    ) -> pd.DataFrame:
        """
        Return where each particle of a column or multipoint release started, which FLEXPART writes no row for.

        FLEXPART numbers particles from 1 in the order they are released,
        and ``RELEASES`` (:func:`~runtraj.models.flexpart.inputs.releases`)
        releases a column's particle *k* in slab *k* of ``numpar``, and a
        multipoint release's particles point by point, so the number says
        where each started. The number of particles released is
        ``config.numpar``, whichever of them *particles* holds: those that
        left the met's domain before the first output step are missing, and
        the others keep their slabs or points.

        Raises
        ------
        ValueError
            If *release* is not a column or multipoint release.
        """
        numpar = config.numpar
        if isinstance(release, ColumnRelease):
            return column_release_rows(release, numpar, numpar)
        if isinstance(release, MultiPointRelease):
            point = np.repeat(
                np.arange(len(release.longitudes)),
                split(numpar, len(release.longitudes)),
            )
            return pd.DataFrame(
                {
                    "particle": np.arange(1, numpar + 1),
                    "lon": np.asarray(release.longitudes, dtype=float)[point],
                    "lat": np.asarray(release.latitudes, dtype=float)[point],
                    "height": np.asarray(release.altitudes, dtype=float)[point],
                }
            )
        raise ValueError(f"A {release.kind} release needs no release rows.")

    def run(
        self,
        release: Release,
        config: FlexpartConfig,
        met: FlexpartMetConfig,
        window: tuple[dt.datetime, dt.datetime],
        workdir: Path | None = None,
        timeout: int | None = None,
    ) -> ModelRun:
        """
        Run FLEXPART for one release in *workdir* and return its particles.

        Raises
        ------
        MeteorologyError
            Before FLEXPART runs, when the met files do not cover *window*,
            the run ends on the first or last of them, or one between is
            missing (:func:`~runtraj.models.flexpart.met.files_for`).
        SimulationError
            With FLEXPART's output in ``log`` (:attr:`log_file`): ``reason`` ``TIMEOUT`` when
            the run exceeded *timeout* seconds, ``EXIT_STATUS`` when
            FLEXPART stopped without finishing, and ``NO_PARTICLE_DATA``
            when it finished but wrote no particle file or one that
            :func:`~runtraj.models.flexpart.read_partoutput` refuses.
        """
        assert workdir is not None, "runtraj gives FLEXPART a workdir (needs_workdir)"
        available = catalog(met.directory, met.pattern)
        met_files = files_for(available, release.time, config.n_hours)
        write_inputs(workdir, release, config, met, window, met_files)
        run_flexpart(workdir, config, timeout)
        outputs = sorted((workdir / "output").glob("partoutput_*.nc"))
        if not outputs:
            raise SimulationError(
                "FLEXPART wrote no partoutput file.",
                reason=FailureReason.NO_PARTICLE_DATA,
            )
        try:
            particles = read_partoutput(outputs, release.time)
        except (FileNotFoundError, ValueError) as error:
            raise SimulationError(
                str(error), reason=FailureReason.NO_PARTICLE_DATA
            ) from error
        return ModelRun(result=particles, met_files=list(met_files.values()))


def run_flexpart(
    workdir: Path, config: FlexpartConfig, timeout: int | None = None
) -> None:
    """
    Run the checkout's FLEXPART build (``config.executable``) in *workdir*, writing its output to ``flexpart.log``.

    It runs with ``config.threads`` OpenMP threads and its stack limit
    raised as far as the system allows (FLEXPART's documentation asks for
    ``ulimit -s unlimited``: with OpenMP, a small stack ends the run in a
    segmentation fault). ``OMP_PLACES`` and ``OMP_PROC_BIND``, which the
    documentation also suggests, are left as they are: several FLEXPART
    processes on one node would each bind to the same cores. If this process is interrupted while it waits,
    FLEXPART is stopped too, and if it is killed outright, as by the
    out-of-memory killer, a watchdog ends FLEXPART
    (``ended_if_this_process_dies``).

    Raises
    ------
    SimulationError
        ``TIMEOUT`` when it ran longer than *timeout* seconds, or
        ``EXIT_STATUS`` when it ended without its closing line, with the
        last lines of its output.
    """
    if sys.platform == "win32":
        raise SimulationError(
            "FLEXPART runs on Linux and macOS: runtraj does not run it on Windows."
        )
    log_path = workdir / LOG_FILE
    try:
        status = run_program(
            [str(config.executable), "pathnames"],
            cwd=workdir,
            log_path=log_path,
            timeout=timeout,
            env={**os.environ, "OMP_NUM_THREADS": str(config.threads)},
            preexec_fn=_raise_stack_limit,
        )
    except subprocess.TimeoutExpired as e:
        raise SimulationError(
            f"FLEXPART ran longer than the {timeout} s timeout.",
            reason=FailureReason.TIMEOUT,
        ) from e
    output = read_log(log_path)
    if status != 0 or SUCCESS not in output:
        tail = "\n".join(output.strip().splitlines()[-TAIL_LINES:])
        raise SimulationError(
            f"FLEXPART stopped with exit status {status}:\n{tail}",
            reason=FailureReason.EXIT_STATUS,
        )


def _raise_stack_limit() -> None:
    """
    Raise this process's stack limit to its hard limit, as ``ulimit -s unlimited`` does where that is allowed.

    Where the system refuses, FLEXPART runs with the limit it has: macOS
    reports no hard limit and still refuses a stack above 64 MB.
    """
    import resource  # POSIX only; FLEXPART does not run on Windows

    _, hard = resource.getrlimit(resource.RLIMIT_STACK)
    with contextlib.suppress(ValueError, OSError):
        resource.setrlimit(resource.RLIMIT_STACK, (hard, hard))


__all__ = ["FlexpartModel", "run_flexpart"]

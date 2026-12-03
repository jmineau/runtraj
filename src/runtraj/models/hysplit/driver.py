"""
Write HYSPLIT's input files, and run ``hycs_std`` or ``hyts_std``.

:func:`write_inputs` fills a working directory with everything the program
reads, and :func:`run_hycs_std` runs it there.
:func:`~runtraj.models.hysplit.read_particle_dat` reads the particle file it
writes (:mod:`runtraj.models.hysplit.particle`), and
:mod:`runtraj.models.hysplit.build` finds the program.
:class:`~runtraj.models.hysplit.HysplitModel` does all three in one
directory; call them yourself to look at the input files of a run.
"""

import datetime as dt
import logging
import os
import shutil
import signal
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from runtraj._process import read_log, run_program
from runtraj.exceptions import FailureReason, SimulationError
from runtraj.models.hysplit.build import (
    HYCS_STD_FILE,
    HYTS_STD_FILE,
    ZICONTROL_ADDS_TWO,
    _printed_version,
    _stamp,
    data_tables,
    find_program,
    hysplit_environment,
    program_file,
    program_name,
    version_at_least,
)
from runtraj.models.hysplit.config import (
    CONCENTRATION_ONLY_SETTINGS,
    FIXED_SETUP,
    FIXED_TRAJECTORY_SETUP,
    PARTICLE_SETTINGS,
    TRAJECTORY_ONLY_SETTINGS,
    TRAJECTORY_SETUP_SETTINGS,
    WIND_ERROR_SETTINGS,
    ZI_ERROR_SETTINGS,
    HysplitConfig,
)
from runtraj.models.hysplit.control import ControlFile
from runtraj.models.hysplit.failures import failure_in
from runtraj.models.hysplit.namelist import NameList
from runtraj.models.hysplit.particle import (
    MESSAGE_FILE,
    WARNING_FILE,
    release_locations,
)
from runtraj.models.hysplit.releases import maxpar_for

logger = logging.getLogger(__name__)

CONTROL_FILE = "CONTROL"
SETUP_FILE = "SETUP.CFG"
WINDERR_FILE = "WINDERR"
ZIERR_FILE = "ZIERR"
ZICONTROL_FILE = "ZICONTROL"
#: The file ``hycs_std`` reads the conversions of ``ICHEM=2`` from.
CHEMRATE_FILE = "CHEMRATE.TXT"
LOG_FILE = "hysplit.log"
#: How many lines of ``MESSAGE`` a run that ended badly adds to its log.
MESSAGE_TAIL_LINES = 20

#: The settings ``CONTROL`` takes; :class:`ControlFile` writes them.
CONTROL_SETTINGS = ("n_hours", "emisshrs", "w_option", "z_top")

#: Settings runtraj uses itself, in no HYSPLIT input file.
RUNTRAJ_SETTINGS = ("directory", "mode")

#: Every setting that is not a ``SETUP.CFG`` entry. All other settings are.
NOT_IN_SETUP = frozenset(
    {
        *CONTROL_SETTINGS,
        "ziscale",  # ZICONTROL
        *WIND_ERROR_SETTINGS,
        *ZI_ERROR_SETTINGS,
        *RUNTRAJ_SETTINGS,
        *CONCENTRATION_ONLY_SETTINGS,  # CONTROL and CHEMRATE.TXT
        *TRAJECTORY_ONLY_SETTINGS,  # hyts_std's
    }
)


# -- what each input file holds -----------------------------------------------


def setup_entries(params: HysplitConfig) -> dict[str, Any]:
    """
    Return the ``SETUP.CFG`` namelist entries of *params*, leaving out unset ones.

    In the particle mode the entries of :data:`FIXED_SETUP` come first.
    Then every setting not in :data:`NOT_IN_SETUP`, in declaration order,
    under their own names (``DSWF`` in ``VARSIWANT`` in upper case, which
    ``hycs_std`` 5.2 and later needs to fill it); the concentration mode leaves out the particle
    file's settings (:data:`PARTICLE_SETTINGS`), and its ``ICHEM`` is the
    config's ``ichem``, 0 unless set. The driver adds
    ``KMSL``, ``IVMAX`` (in the particle mode), and ``WINDERRTF``, and ``MAXPAR`` when ``maxpar``
    is unset, which depend on the release locations or follow from other
    settings.

    A trajectory run gets :data:`FIXED_TRAJECTORY_SETUP` and the settings
    of :data:`TRAJECTORY_SETUP_SETTINGS` only: ``hyts_std`` reads the
    dispersion model's entries too (``ICHEM`` and ``IDSP`` change its
    trajectories), so none of them is written. The driver adds ``KMSL``.
    """
    if params.mode == "trajectory":
        entries = dict(FIXED_TRAJECTORY_SETUP)
        entries.update(
            (name, getattr(params, name))
            for name in TRAJECTORY_SETUP_SETTINGS
            if getattr(params, name) is not None
        )
        return entries
    particles = params.mode == "particle"
    entries = dict(FIXED_SETUP) if particles else {}
    skip = NOT_IN_SETUP if particles else NOT_IN_SETUP | set(PARTICLE_SETTINGS)
    entries.update(
        (name, getattr(params, name))
        for name in HysplitConfig.model_fields
        if name not in skip and getattr(params, name) is not None
    )
    entries["zicontroltf"] = zicontroltf(params)
    if "varsiwant" in entries:
        # From 5.2.0 hycs_std turns the shortwave flux on by a case-sensitive
        # comparison to 'DSWF': in lower case the column is written as 0. Every
        # other name stays lower case, which 'zcfx' needs ('ZCFX' is unknown).
        entries["varsiwant"] = [
            "DSWF" if name == "dswf" else name for name in params.varsiwant
        ]
    if params.seed is not None:
        entries["seed"] = setup_seed(params.seed)
    return entries


def setup_seed(seed: int) -> int:
    """
    Return the ``SEED`` value written to ``SETUP.CFG`` for a *seed* of 0 or more.

    HYSPLIT sets its generator state to ``-1 + SEED``. Under ``krand=2`` it
    reinitializes only from a negative state, and every state of -1 or more
    gives the same stream. Writing ``-(seed + 1)`` puts the state at
    ``-(seed + 2)``. That is negative, different for each seed, and never
    the unseeded default (``SEED = 0``).
    :class:`~runtraj.models.hysplit.HysplitConfig` refuses a negative seed,
    which this mapping would give the same ``SEED`` as its positive.

    This mapping is for HYSPLIT before 5.5, which ignores a positive
    ``SEED``. It goes when 5.5 is the minimum version.

    Examples
    --------
    >>> setup_seed(0)
    -1
    >>> setup_seed(42)
    -43
    """
    return -(seed + 1)


def ziscale_factors(params: HysplitConfig) -> list[float] | None:
    """
    Return the hourly mixed-layer factors for ``ZICONTROL``, or ``None`` when unscaled.

    A single ``ziscale`` value is repeated for every hour of the run and a
    list is used as given. Factors that are all 1.0 give ``None``.
    """
    values = params.hourly_ziscale()
    if all(v == 1.0 for v in values):
        return None
    return values


def zicontroltf(params: HysplitConfig) -> int:
    """Return HYSPLIT's ``ZICONTROLTF`` flag: 1 when ``ziscale`` scales the mixed layer."""
    return int(ziscale_factors(params) is not None)


def chemrate(params: HysplitConfig) -> list[str] | None:
    """
    Return the lines of ``CHEMRATE.TXT`` for *params*, or ``None`` when it has no conversions.

    One line per conversion, as ``CHEM02`` reads them: the number of the
    pollutant converted and of the one it becomes, counted from 1 in the
    order of ``pollutants``, the fraction converted per hour, and the
    weight ratio. A run with ``ichem: 2`` always gets the file: without
    one HYSPLIT converts pollutant 1 to 2 at 0.10 per hour.
    """
    if not params.conversions:
        return None
    number = {p.name: k for k, p in enumerate(params.pollutants, start=1)}
    return [
        f"{number[c.source]} {number[c.product]} {c.rate!r} {c.weight_ratio!r}"
        for c in params.conversions
    ]


def winderr(params: HysplitConfig) -> list[float] | None:
    """Return the ``WINDERR`` values, in the file's order, or ``None`` when unset."""
    values = [getattr(params, name) for name in WIND_ERROR_SETTINGS]
    return None if values[0] is None else values


def zierr(params: HysplitConfig) -> list[float] | None:
    """Return the ``ZIERR`` values, in the file's order, or ``None`` when unset."""
    values = [getattr(params, name) for name in ZI_ERROR_SETTINGS]
    return None if values[0] is None else values


def winderrtf(params: HysplitConfig, version: str | None = None) -> int:
    """
    Return the ``WINDERRTF`` to write for *params* to a ``hycs_std`` that prints *version*.

    HYSPLIT applies wind errors at 1, mixed-layer errors at 2, and both at
    3. From HYSPLIT 5.3.0 (:data:`~runtraj.models.hysplit.build.ZICONTROL_ADDS_TWO`), ``hycs_std`` adds 2
    to the value it read once it has read ``ZICONTROL``, so with
    ``ziscale`` set the value written is 2 less, and the run gets the
    errors its settings ask for: -2 for none, -1 for wind errors alone. A
    *version* runtraj cannot read, or none, is taken to be older.

    Examples
    --------
    >>> zi = {"ziscale": 0.8, "sigzierr": 20.0, "tlzierr": 60.0, "horcorzierr": 40.0}
    >>> config = HysplitConfig(n_hours=-24, **zi)
    >>> winderrtf(config, "hysplit.v5.2.3"), winderrtf(config, "hysplit.v5.4.2")
    (2, 0)
    """
    flag = (winderr(params) is not None) + 2 * (zierr(params) is not None)
    if zicontroltf(params) and version_at_least(version, ZICONTROL_ADDS_TWO):
        flag -= 2
    return flag


def _write_values(path: Path, values: list[float] | None) -> None:
    """Write one value per line to ``path``; nothing is written when ``values`` is ``None``."""
    if values is not None:
        path.write_text(
            "\n".join(str(v) for v in values) + "\n", encoding="utf-8", newline="\n"
        )


def write_inputs(
    workdir: str | Path,
    release_time: dt.datetime,
    locations: Sequence[tuple[float, float, float]],
    config: HysplitConfig,
    met_files: Sequence[Path],
    kmsl: int = 0,
) -> None:
    """
    Write everything ``hycs_std`` reads for one run into *workdir*, or ``hyts_std`` in the trajectory mode.

    Links the program (from ``config.directory``, or else ``PATH``:
    :func:`~runtraj.models.hysplit.build.find_program`) and HYSPLIT's data tables
    (:func:`~runtraj.models.hysplit.build.data_tables`), and writes ``CONTROL`` and ``SETUP.CFG``, plus
    ``ZICONTROL``, ``WINDERR``, and ``ZIERR`` when the settings call for
    them. *workdir* is created if needed, and should be empty. With
    ``ziscale`` set, ``WINDERRTF`` depends on the version the program
    prints (:func:`winderrtf`), which is read once per program. It does
    not check the settings a version refuses (:func:`~runtraj.models.hysplit.build.setting_refusals`):
    :meth:`HysplitModel.check_releases
    <runtraj.models.hysplit.HysplitModel.check_releases>` does, before a
    run gets here.

    Parameters
    ----------
    workdir : str or Path
        Directory to write into.
    release_time : datetime
        The release time, in UTC.
    locations : sequence of tuple of float
        The release locations, each ``(longitude, latitude, height)`` in
        degrees and meters, in the order ``CONTROL`` lists them.
    config : HysplitConfig
        Transport and error settings.
    met_files : sequence of Path
        Meteorology files, in the order HYSPLIT should read them.
    kmsl : {0, 1}, default 0
        HYSPLIT's ``KMSL``: 0 when the release heights are above ground, 1
        when they are above sea level.

    Raises
    ------
    ProgramNotFoundError
        If there is no program to link (:func:`~runtraj.models.hysplit.build.find_program`).
    """
    workdir = Path(workdir)
    workdir.mkdir(parents=True, exist_ok=True)

    # Link the binary and the data tables; only hycs_std is
    # taken from exec/, which holds dozens of other programs.
    program = program_name(config)
    trajectory = config.mode == "trajectory"
    found = find_program(program, config.directory)
    # Read only where a setting depends on it: the program is run for it.
    needs_version = not trajectory and ziscale_factors(config) is not None
    version = _printed_version(*_stamp(found)) if needs_version else None
    # On Windows the link keeps the program's extension, which finds it again.
    linked = program + found.suffix.lower() if sys.platform == "win32" else program
    links = {linked: found}
    for name, table in data_tables(config.directory, program).items():
        if isinstance(table, bytes):
            (workdir / name).write_bytes(table)
        else:
            links[name] = table
    for name, target in links.items():
        _link(workdir / name, target.resolve())

    ControlFile(
        release_time=release_time,
        locations=list(locations),
        n_hours=config.n_hours,
        emisshrs=config.emisshrs,
        w_option=config.w_option,
        z_top=config.z_top,
        met_files=list(met_files),
        pollutants=config.pollutants,
        grids=config.grids,
        trajectory=trajectory,
    ).write(workdir / CONTROL_FILE)

    entries = setup_entries(config)
    entries["kmsl"] = kmsl
    if trajectory:  # none of the dispersion model's entries or files
        setup = NameList("SETUP")
        setup.update(entries)
        setup.write(workdir / SETUP_FILE)
        return
    entries["maxpar"] = maxpar_for(config, release_locations(locations))
    if config.mode == "particle":
        entries["ivmax"] = len(config.varsiwant)  # number of output variables
    entries["winderrtf"] = winderrtf(config, version)
    setup = NameList("SETUP")
    setup.update(entries)
    setup.write(workdir / SETUP_FILE)

    factors = ziscale_factors(config)
    if factors is not None:
        (workdir / ZICONTROL_FILE).write_text(
            "\n".join([str(len(factors)), *(str(v) for v in factors)]) + "\n",
            encoding="utf-8",
            newline="\n",
        )
    rates = chemrate(config)
    if rates is not None:
        (workdir / CHEMRATE_FILE).write_text(
            "\n".join(rates) + "\n", newline="\n", encoding="utf-8"
        )
    _write_values(workdir / WINDERR_FILE, winderr(config))
    _write_values(workdir / ZIERR_FILE, zierr(config))


def _link(path: Path, target: Path) -> None:
    """
    Make *path* a symbolic link to *target*; on Windows, a hard link or a copy where it may not.

    Windows lets only an administrator, or a user in developer mode, create a
    symbolic link. A hard link needs neither and takes no space, but only to
    a file on the same drive (NTFS); a copy works anywhere. Each does what
    the link does.
    """
    try:
        path.symlink_to(target)
        return
    except OSError:
        if sys.platform != "win32":
            raise
    try:
        os.link(target, path)
    except OSError:
        shutil.copy2(target, path)


def run_hycs_std(workdir: Path, timeout: int | None = None) -> None:
    """
    Run the ``hycs_std`` in *workdir*, writing its output to ``hysplit.log``.

    *workdir* holds the inputs :func:`write_inputs` wrote. With *timeout*
    seconds the run is stopped when it takes longer; without it, it may run
    as long as HYSPLIT does. If this process is interrupted while it waits
    (``KeyboardInterrupt`` or ``SystemExit``), the run is stopped too.

    Raises
    ------
    SimulationError
        With ``reason`` ``TIMEOUT`` when the run exceeded *timeout*
        seconds, the :class:`FailureReason` of a known
        failure message in the log or HYSPLIT's ``WARNING`` file, such as
        ``no more meteorology`` (``MET_COVERAGE``), or ``EXIT_STATUS`` when
        ``hycs_std`` ended with a non-zero exit status or was killed by a
        signal, such as the kernel's out-of-memory killer, and the log has
        no known message. Its log then ends with the last lines of
        HYSPLIT's ``MESSAGE`` file. Particles that all left the met's
        domain are not a failure.
    """
    _run_program(workdir, timeout, HYCS_STD_FILE)


def run_hyts_std(workdir: Path, timeout: int | None = None) -> None:
    """
    Run the ``hyts_std`` in *workdir*, writing its output to ``hysplit.log``.

    As :func:`run_hycs_std`, for the trajectory program: *workdir* holds the
    inputs :func:`write_inputs` wrote for ``mode: trajectory``.

    Raises
    ------
    SimulationError
        As :func:`run_hycs_std` does.
    """
    _run_program(workdir, timeout, HYTS_STD_FILE)


def _run_program(workdir: Path, timeout: int | None, program: str) -> None:
    """Run the HYSPLIT *program* linked in *workdir*, and raise what :func:`run_hycs_std` raises."""
    log_path = workdir / LOG_FILE
    try:
        status = run_program(
            [str(program_file(workdir, program))],
            cwd=workdir,
            log_path=log_path,
            timeout=timeout,
            env=hysplit_environment(),
        )
    except subprocess.TimeoutExpired as e:
        raise SimulationError(
            f"HYSPLIT ran longer than the {timeout} s timeout.",
            reason=FailureReason.TIMEOUT,
        ) from e
    messages = read_log(log_path)
    warnings = workdir / WARNING_FILE
    if warnings.exists():
        messages += warnings.read_text(encoding="utf-8", errors="replace")
    found = failure_in(messages)
    if found is not None:
        reason, line = found
        raise SimulationError(f"HYSPLIT: {line}", reason=reason)
    if status != 0:
        raise _exit_status_error(workdir, status)


def _exit_status_error(workdir: Path, status: int) -> SimulationError:
    """
    Return the error for a ``hycs_std`` that ended with *status* but no known message.

    *status* is ``subprocess``'s: negative for the signal that killed the
    process. The tail of HYSPLIT's ``MESSAGE`` file is added to the log,
    where it says how far the run got.
    """
    if status < 0:
        try:
            name = signal.Signals(-status).name
        except ValueError:  # a real-time signal has no name
            name = f"signal {-status}"
        how = f"was killed by {name}"
    else:
        how = f"exited with status {status}"
    message = f"HYSPLIT {how} before it finished."
    path = workdir / MESSAGE_FILE
    if path.exists():
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        tail = "\n".join(lines[-MESSAGE_TAIL_LINES:])
        with (workdir / LOG_FILE).open("a", encoding="utf-8") as log:
            log.write(f"\nruntraj: HYSPLIT {how}. The end of {MESSAGE_FILE}:\n{tail}\n")
    return SimulationError(message, reason=FailureReason.EXIT_STATUS)

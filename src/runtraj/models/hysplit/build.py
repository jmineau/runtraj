"""
Find HYSPLIT's programs and data tables, read the version a program prints, and refuse the settings a version would ignore.

runtraj does not include HYSPLIT: :func:`find_program` finds the build a run
uses, :func:`data_tables` its data tables, and :func:`hysplit_version` the
version its ``hycs_std`` prints. :func:`setting_refusals` says which settings
that version would ignore or change without a word.
"""

import functools
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path

from runtraj.exceptions import ProgramNotFoundError
from runtraj.models.hysplit.config import WIND_ERROR_SETTINGS, HysplitConfig

HYCS_STD_FILE = "hycs_std"

#: HYSPLIT's trajectory program, which the trajectory mode runs.
HYTS_STD_FILE = "hyts_std"

#: HYSPLIT's folders, as its download unpacks: the programs and the data tables.
EXEC_DIR = "exec"

BDYFILES_DIR = "bdyfiles"

#: HYSPLIT's data tables, which a run links into its workdir.
DATA_TABLES = ("ASCDATA.CFG", "LANDUSE.ASC", "ROUGLEN.ASC", "TERRAIN.ASC")

#: The first HYSPLIT version whose ``hycs_std`` adds 2 to ``WINDERRTF`` once
#: it has read ``ZICONTROL`` (:func:`~runtraj.models.hysplit.driver.winderrtf`).
ZICONTROL_ADDS_TWO = (5, 3, 0)

#: The first HYSPLIT version whose ``hyts_std`` makes every hour of a run a full
#: hour and writes every ``TOUT`` minutes from the start. Before it, a run that
#: starts off the hour ends its first hour at the next clock hour (5.4.0 changed
#: ``hymodelt.F``).
TRAJECTORY_FULL_HOURS = (5, 4, 0)

#: The first HYSPLIT version whose ``hycs_std`` checks ``WINDERRTF`` against
#: ``IDSP`` before the run, and sets ``WINDERRTF`` to 0 (the wind errors off)
#: unless ``IDSP`` is 2 (:func:`wind_error_refusal`).
WINDERR_NEEDS_IDSP = (5, 3, 0)

#: The first HYSPLIT version with ``KRAND`` 10 to 13 (``hymodelc.F:979-980`` in
#: 5.1.0). Before it ``hycs_std`` draws them as ``KRAND=4`` without saying so
#: (:func:`krand_refusal`).
KRAND_10_TO_13 = (5, 1, 0)

#: The first HYSPLIT version whose ``hycs_std`` fills ``dswf``. Before it the
#: flux is computed only for resistance deposition, so the column is 0 in
#: every row (:func:`dswf_refusal`).
DSWF_FILLED = (5, 2, 0)


def program_name(config: HysplitConfig) -> str:
    """
    Return the HYSPLIT program a run with *config* is: ``hyts_std`` in the trajectory mode, else ``hycs_std``.

    Examples
    --------
    >>> program_name(HysplitConfig(n_hours=-24, mode="trajectory"))
    'hyts_std'
    """
    return HYTS_STD_FILE if config.mode == "trajectory" else HYCS_STD_FILE


def program_file(folder: Path, name: str) -> Path:
    """
    Return the file in *folder* that is the HYSPLIT program *name*: ``folder/name``, or on Windows the first of ``PATHEXT`` that exists.

    HYSPLIT's Windows download names its programs ``hycs_std.exe``. Without
    one in *folder*, the path of ``folder/name`` is returned, so a message
    can name it.

    Examples
    --------
    >>> program_file(Path("exec"), "hycs_std").stem
    'hycs_std'
    """
    path = folder / name
    if sys.platform == "win32":
        extensions = os.environ.get("PATHEXT", ".COM;.EXE;.BAT;.CMD").split(";")
        for extension in extensions:
            if extension and (found := folder / f"{name}{extension.lower()}").is_file():
                return found
    return path


def find_program(name: str, directory: str | Path | None = None) -> Path:
    """
    Return the HYSPLIT program called *name* that a run uses: ``exec/<name>`` under *directory*, else the first on ``PATH``.

    runtraj does not include HYSPLIT, so the build is yours. *directory* is
    the HYSPLIT folder as unpacked (``directory`` under ``models: hysplit:``
    in ``config.yaml``), which holds ``exec/`` and ``bdyfiles/``.

    Parameters
    ----------
    name : str
        The program: ``hycs_std``, or ``hyts_std`` for a trajectory run.
    directory : str or Path, optional
        The HYSPLIT folder.

    Raises
    ------
    ProgramNotFoundError
        If *directory* has no ``exec/<name>``, or it is not executable;
        without *directory*, if no such program is on ``PATH``.
    """
    if directory is not None:
        exe = program_file(Path(directory) / EXEC_DIR, name)
        if not exe.is_file():
            raise ProgramNotFoundError(
                f"No {EXEC_DIR}/{exe.name} in {directory}. Set directory "
                "(under models: hysplit: in config.yaml, or directory= in Python) to the HYSPLIT folder "
                f"as unpacked, the one that holds {EXEC_DIR}/ and {BDYFILES_DIR}/."
            )
        if not os.access(exe, os.X_OK):
            raise ProgramNotFoundError(
                f"{exe} is not executable, so it cannot run. A HYSPLIT folder "
                "unpacked on Windows, or copied from there, loses that permission; "
                f"make it executable with: chmod +x {exe}"
            )
        return exe
    found = shutil.which(name)
    if found is None:
        raise ProgramNotFoundError(
            f"No {name} on PATH. runtraj does not include HYSPLIT: get "
            "it from NOAA ARL (https://www.ready.noaa.gov/HYSPLIT.php), then set directory (under "
            "models: hysplit: in config.yaml, or directory= in Python) to the HYSPLIT folder, or put the "
            f"folder that holds an executable {name} on PATH."
        )
    return Path(found)


#: What ``hycs_std`` prints on its first lines: ``HYSPLIT version: hysplit.v5.1.0``.
_VERSION_LINE = re.compile(r"HYSPLIT version:\s*(\S+)")

#: Seconds ``hycs_std`` gets to print its version; it stops at once without ``CONTROL``.
_VERSION_TIMEOUT = 30

#: The release number in a version ``hycs_std`` prints, such as ``5.1.0`` in ``hysplit.v5.1.0``.
_VERSION_NUMBER = re.compile(r"(\d+)\.(\d+)\.(\d+)")


def hysplit_version(
    directory: str | Path | None = None, program: str = "hycs_std"
) -> str | None:
    """
    Return the version the ``hycs_std`` of *directory*, or else on ``PATH``, prints when it starts.

    *program* names another HYSPLIT program to ask, such as ``hyts_std``,
    which prints the same line.

    ``hycs_std`` prints a line such as ``HYSPLIT version: hysplit.v5.1.0``
    before it reads its input; this returns ``hysplit.v5.1.0``. It runs the
    binary for a moment in an empty temporary directory, where it stops for
    want of a ``CONTROL`` file. The version is recorded with a run's
    settings, but it is not what tells two builds apart: the SHA-256 of
    ``hycs_std`` is (:meth:`~runtraj.models.hysplit.HysplitModel.sha256`). Two builds of one
    release print the same version, and CHPC's ``hysplit/5.2.3`` module
    prints ``hysplit.v5.2.2``.

    Returns
    -------
    str or None
        The version, or ``None`` when ``hycs_std`` printed none or could
        not be run here.

    Raises
    ------
    ProgramNotFoundError
        If there is no such program (:func:`~runtraj.models.hysplit.find_program`).
    """
    return _printed_version(*_stamp(find_program(program, directory)))


def _stamp(path: Path) -> tuple[str, int, int]:
    """Return *path*, resolved, with its modification time and size, the key of the caches that read a program once."""
    path = path.resolve()
    stat = path.stat()
    return str(path), stat.st_mtime_ns, stat.st_size


@functools.lru_cache(maxsize=16)
def _printed_version(path: str, mtime_ns: int, size: int) -> str | None:
    """Return the version the ``hycs_std`` at *path* prints, read once per file."""
    with tempfile.TemporaryDirectory(prefix="runtraj-version-") as tmp:
        try:
            proc = subprocess.Popen(
                [path],
                cwd=tmp,
                env=hysplit_environment(),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
            )
        except OSError:  # not executable here, such as another platform's build
            return None
        try:
            out, _ = proc.communicate(timeout=_VERSION_TIMEOUT)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate()
            return None
    found = _VERSION_LINE.search(out.decode(errors="replace"))
    return found.group(1) if found else None


def find_hycs_std(directory: str | Path | None = None) -> Path:
    """
    Return the ``hycs_std`` a run uses: ``exec/hycs_std`` under *directory*, else the first on ``PATH``.

    runtraj does not include HYSPLIT, so the build is yours. *directory* is
    the HYSPLIT folder as unpacked (``directory`` under ``models: hysplit:``
    in ``config.yaml``), which holds ``exec/`` and ``bdyfiles/``.

    Raises
    ------
    ProgramNotFoundError
        If *directory* has no ``exec/hycs_std``, or its ``hycs_std`` is not
        executable; without *directory*, if no ``hycs_std`` is on ``PATH``.
    """
    return find_program(HYCS_STD_FILE, directory)


def data_tables(
    directory: str | Path | None = None, program: str = HYCS_STD_FILE
) -> dict[str, Path | bytes]:
    """
    Return HYSPLIT's data tables a run uses, by name: a file to link, or the text to write.

    They come from ``bdyfiles/`` under *directory*, or, without
    *directory*, from a ``bdyfiles/`` folder beside the folder of the
    ``hycs_std`` on ``PATH`` (or of *program*, such as ``hyts_std`` for a
    trajectory run), as HYSPLIT's download lays them out. runtraj
    includes none. HYSPLIT's own ``ASCDATA.CFG`` says the tables are in
    ``../bdyfiles/``; a run links them into its workdir, so its
    ``ASCDATA.CFG`` is returned as text with that line, the sixth, set to
    ``'./'`` and the rest kept.

    Raises
    ------
    ProgramNotFoundError
        If the folder is missing or lacks one of the four tables, or,
        without *directory*, no *program* is on ``PATH``.
    """
    if directory is not None:
        folder = Path(directory) / BDYFILES_DIR
    else:
        folder = find_program(program).resolve().parent.parent / BDYFILES_DIR
    missing = [name for name in DATA_TABLES if not (folder / name).is_file()]
    if missing:
        raise ProgramNotFoundError(
            f"No {', '.join(missing)} in {folder}. runtraj includes no HYSPLIT "
            f"data tables: they are in the {BDYFILES_DIR}/ folder of HYSPLIT's "
            f"download, beside its {EXEC_DIR}/. Set directory (under models: "
            "hysplit: in config.yaml, or directory= in Python) to a HYSPLIT folder that has both."
        )
    tables: dict[str, Path | bytes] = {name: folder / name for name in DATA_TABLES}
    tables["ASCDATA.CFG"] = _tables_here(folder / "ASCDATA.CFG")
    return tables


#: The sixth line of ``ASCDATA.CFG``, where HYSPLIT reads the tables: the
#: workdir, where a run links them.
_TABLES_HERE = b"'./'           directory location of data files\n"


def _tables_here(path: Path) -> bytes:
    """Return the ``ASCDATA.CFG`` at *path* with its sixth line, where the tables are, as ``'./'``."""
    lines = path.read_bytes().splitlines(keepends=True)
    if len(lines) >= 6:
        lines[5] = _TABLES_HERE
    return b"".join(lines)


def version_at_least(version: str | None, minimum: tuple[int, int, int]) -> bool:
    """
    Return whether *version*, as ``hycs_std`` prints it, is *minimum* or later.

    A *version* without a number, or ``None``, is taken to be the oldest.

    Examples
    --------
    >>> version_at_least("hysplit.v5.4.2", (5, 3, 0))
    True
    >>> version_at_least("hysplit.v5.2.3", (5, 3, 0)), version_at_least(None, (5, 3, 0))
    (False, False)
    """
    found = _VERSION_NUMBER.search(version or "")
    return found is not None and tuple(map(int, found.groups())) >= minimum


def setting_refusals(
    params: HysplitConfig, version: Callable[[], str | None]
) -> list[str]:
    """
    Return why a ``hycs_std`` cannot run *params*, one message for each setting it would ignore or change without a word.

    The settings are ``krand`` 10 to 13, ``dswf`` in ``varsiwant``, and the
    wind error in the concentration mode (:func:`krand_refusal`,
    :func:`dswf_refusal`, :func:`wind_error_refusal`). *version* returns
    the version the program prints; it is called only when a setting depends
    on it, and at most once for each of them (the program is asked once per
    file). The trajectory mode has neither setting.

    Examples
    --------
    >>> config = HysplitConfig(n_hours=-24, krand=10)
    >>> setting_refusals(config, lambda: "hysplit.v5.1.0")
    []
    >>> setting_refusals(config, lambda: "hysplit.v5.0.2")
    ['krand=10 is new in HYSPLIT 5.1.0: ...']
    """
    if params.mode == "trajectory":
        return []
    found = (
        krand_refusal(params, version),
        dswf_refusal(params, version),
        wind_error_refusal(params, version),
    )
    return [message for message in found if message]


def krand_refusal(
    params: HysplitConfig, version: Callable[[], str | None]
) -> str | None:
    """
    Return why a ``hycs_std`` that prints *version* cannot run ``krand`` 10 to 13, or ``None``.

    They are new in HYSPLIT 5.1.0 (:data:`KRAND_10_TO_13`). Before it,
    ``hycs_std`` takes them for ``KRAND=4`` without a word, so a run asked
    for one of the random-seeded modes 0 to 3 would get the clock-seeded
    draw of 4. A version runtraj cannot read, or none, is taken to be older.
    *version* is called only when ``krand`` is 10 to 13.

    Examples
    --------
    >>> config = HysplitConfig(n_hours=-24, krand=10)
    >>> krand_refusal(config, lambda: "hysplit.v5.1.0") is None
    True
    >>> krand_refusal(config, lambda: "hysplit.v5.0.2")
    'krand=10 is new in HYSPLIT 5.1.0: ... hysplit.v5.0.2 ...'
    """
    if params.krand not in (10, 11, 12, 13):
        return None
    found = version()
    if version_at_least(found, KRAND_10_TO_13):
        return None
    return (
        f"krand={params.krand} is new in HYSPLIT 5.1.0: the hycs_std here "
        f"prints {found or 'no version'} and would run it as krand=4, "
        "with a seed drawn from the clock. Use krand 0 to 4, or HYSPLIT "
        "5.1.0 or later."
    )


def dswf_refusal(
    params: HysplitConfig, version: Callable[[], str | None]
) -> str | None:
    """
    Return why a ``hycs_std`` that prints *version* cannot fill a ``varsiwant`` that asks for ``dswf``, or ``None``.

    Before HYSPLIT 5.2.0 (:data:`DSWF_FILLED`) ``hycs_std`` computes the
    shortwave flux only for resistance deposition, so the column would be 0
    in every row, which looks like a night-time flux. Only a ``varsiwant``
    the config sets is refused: the default's ``dswf`` is left out of the
    run on such a version (:func:`without_unfilled_dswf`). A version runtraj
    cannot read, or none, is taken to be older. *version* is called only
    when the particle mode's ``varsiwant`` is set and holds ``dswf``.

    Examples
    --------
    >>> config = HysplitConfig(
    ...     n_hours=-24, varsiwant=["time", "indx", "long", "lati", "zagl", "dswf"]
    ... )
    >>> dswf_refusal(config, lambda: "hysplit.v5.2.3") is None
    True
    >>> dswf_refusal(config, lambda: "hysplit.v5.0.2")
    'dswf is not filled before HYSPLIT 5.2.0: ... hysplit.v5.0.2 ...'
    """
    if (
        params.mode != "particle"
        or "varsiwant" not in params.model_fields_set
        or "dswf" not in params.varsiwant
    ):
        return None
    found = version()
    if version_at_least(found, DSWF_FILLED):
        return None
    return (
        "dswf is not filled before HYSPLIT 5.2.0: the hycs_std here "
        f"prints {found or 'no version'} and would write 0 in every row. "
        "Leave dswf out of varsiwant, or use HYSPLIT 5.2.0 or later."
    )


def without_unfilled_dswf(
    params: HysplitConfig, version: Callable[[], str | None]
) -> HysplitConfig:
    """
    Return *params* with ``dswf`` out of the default ``varsiwant`` when the ``hycs_std`` that prints *version* would not fill it.

    Only the particle mode's default list, which a config that sets no
    ``varsiwant`` has, is changed: a default run on HYSPLIT before 5.2.0
    (:data:`DSWF_FILLED`) gets no ``dswf`` column, not a column of zeros
    (:func:`dswf_refusal` refuses one asked for). A version runtraj cannot
    read, or none, leaves the default as it is. *version* is called only
    when the default applies.

    Examples
    --------
    >>> config = HysplitConfig(n_hours=-24)
    >>> "dswf" in without_unfilled_dswf(config, lambda: "hysplit.v5.0.2").varsiwant
    False
    >>> without_unfilled_dswf(config, lambda: "hysplit.v5.2.3") is config
    True
    """
    if (
        params.mode != "particle"
        or "varsiwant" in params.model_fields_set
        or "dswf" not in params.varsiwant
    ):
        return params
    found = version()
    if _VERSION_NUMBER.search(found or "") is None or version_at_least(
        found, DSWF_FILLED
    ):
        return params
    kept = [name for name in params.varsiwant if name != "dswf"]
    return params.model_copy(update={"varsiwant": kept})


def wind_error_refusal(
    params: HysplitConfig, version: Callable[[], str | None]
) -> str | None:
    """
    Return why a ``hycs_std`` that prints *version* cannot run the wind error settings in the concentration mode, or ``None``.

    From HYSPLIT 5.3.0 (:data:`WINDERR_NEEDS_IDSP`), ``hycs_std`` applies the
    wind error only with ``IDSP=2``, which the concentration mode does not
    set, and otherwise prints ``IDSP must be set to 2 to use WINDERRTF=1``
    and runs without it, so the settings would do nothing. Earlier versions
    apply it, and the particle mode sets ``IDSP=2``. A version runtraj
    cannot read, or none, is taken to be older. *version* is called only
    when *params* set the wind error in the concentration mode.

    Examples
    --------
    >>> grid = {"name": "g", "spacing_lat": 0.05, "spacing_lon": 0.05, "levels": [0]}
    >>> config = HysplitConfig(
    ...     n_hours=-24,
    ...     mode="concentration",
    ...     pollutants=[{"name": "TRCA"}],
    ...     grids=[grid],
    ...     siguverr=1.5,
    ...     tluverr=60.0,
    ...     zcoruverr=500.0,
    ...     horcoruverr=40.0,
    ... )
    >>> wind_error_refusal(config, lambda: "hysplit.v5.2.3") is None
    True
    >>> wind_error_refusal(config, lambda: "hysplit.v5.4.2")
    'The wind error settings (siguverr, ... on hysplit.v5.4.2: ...'
    """
    # The wind error settings are set all together or not at all.
    if params.mode != "concentration" or params.siguverr is None:
        return None
    found = version()
    if not version_at_least(found, WINDERR_NEEDS_IDSP):
        return None
    return (
        f"The wind error settings ({', '.join(WIND_ERROR_SETTINGS)}) do "
        f"nothing in the concentration mode on {found}: HYSPLIT 5.3.0 "
        "and later apply the wind error only with IDSP=2, which this "
        "mode does not set, so the run would go on without it. Remove "
        "them, use the particle mode, or run HYSPLIT 5.2.3 or earlier."
    )


def hysplit_environment() -> dict[str, str]:
    """
    Return this process's environment without the ``HYSF_*`` variables.

    HYSPLIT 5.4 reads ``HYSF_CONTROL``, ``HYSF_PARTICLE_STILT`` and others to
    rename its input and output files, which would move them out of the
    working directory runtraj reads them from. The programs get this
    environment.
    """
    return {k: v for k, v in os.environ.items() if not k.startswith("HYSF_")}

"""
Find HYSPLIT's programs and data tables, and read the version a program prints.

runtraj does not include HYSPLIT: :func:`find_program` finds the build a run
uses, :func:`data_tables` its data tables, and :func:`hysplit_version` the
version its ``hycs_std`` prints. What a version does differently is in
:mod:`runtraj.models.hysplit.versions`.
"""

import functools
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from runtraj.exceptions import ProgramNotFoundError
from runtraj.models.hysplit.config import HysplitConfig

HYCS_STD_FILE = "hycs_std"

#: HYSPLIT's trajectory program, which the trajectory mode runs.
HYTS_STD_FILE = "hyts_std"

#: HYSPLIT's folders, as its download unpacks: the programs and the data tables.
EXEC_DIR = "exec"

BDYFILES_DIR = "bdyfiles"

#: HYSPLIT's data tables, which a run links into its workdir.
DATA_TABLES = ("ASCDATA.CFG", "LANDUSE.ASC", "ROUGLEN.ASC", "TERRAIN.ASC")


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


def program_sha256(
    directory: str | Path | None = None, program: str = HYCS_STD_FILE
) -> str:
    """
    Return the SHA-256 of the HYSPLIT program *program* of *directory*, or else on ``PATH``, read once per file.

    It tells two builds apart where :func:`hysplit_version` cannot: two builds of one
    release print the same version.

    Raises
    ------
    ProgramNotFoundError
        If there is no such program (:func:`find_program`).
    """
    return _file_sha256(*_stamp(find_program(program, directory)))


@functools.lru_cache(maxsize=16)
def _file_sha256(path: str, mtime_ns: int, size: int) -> str:
    """Return the SHA-256 of the file at *path*, read once per file."""
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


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


def hysplit_environment() -> dict[str, str]:
    """
    Return this process's environment without the ``HYSF_*`` variables.

    HYSPLIT 5.4 reads ``HYSF_CONTROL``, ``HYSF_PARTICLE_STILT`` and others to
    rename its input and output files, which would move them out of the
    working directory runtraj reads them from. The programs get this
    environment.
    """
    return {k: v for k, v in os.environ.items() if not k.startswith("HYSF_")}

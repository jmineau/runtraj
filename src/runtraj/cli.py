"""
The ``runtraj`` command-line interface.

Each command opens a :class:`runtraj.Project`, calls it, and prints a short
summary.
Examples::

    runtraj check                       # list what would stop a run, before any run
    runtraj fetch                       # get the met files the runs need, once
    runtraj run                         # run, and wait until done
    runtraj run ./my_project --no-skip  # run every simulation again
    runtraj run --backend slurm         # run as a Slurm job array, and wait
    runtraj run --task 3/10             # run task 3 of 10 here (a job array's task)
    runtraj run --releases ids.txt     # run only the releases listed in ids.txt
    runtraj submit --backend slurm      # submit a Slurm job array and return
    runtraj submit --backend kubernetes # make a Kubernetes indexed Job and return
    runtraj schedule                    # run every hour on Kubernetes, for the sites in sites.csv
    runtraj tick                        # add the hours now due for the sites, and run them
    runtraj status                      # count finished simulations; list the settings folders

``runtraj run`` exits with 0 when every simulation it ran is complete, 1 when
some failed, and 3 when some did not finish because the run was
interrupted (Ctrl-C, or SIGTERM from a scheduler), a worker process was killed
(often for memory), or a connection or I/O error
stopped them (an output bucket that stopped answering while a simulation wrote). ``runtraj check`` exits
with 0 when it finds nothing and 1 when it lists anything. ``runtraj fetch``
exits with 0 when every met file the runs need is there, 1 when the archive
lacks some, and 3 when it was stopped (Ctrl-C or SIGTERM) or the archive was
busy or unreachable. Every command
exits with 2 when its command line is wrong (an unknown option, a bad value,
or a directory that is not a project) or the project's files are invalid
(``config.yaml`` that is not valid YAML or has a misspelled setting, a bad
row in ``releases.csv``). ``runtraj run`` and ``runtraj submit`` also
exit with 2 when a met directory does not exist or holds no met file, which
``runtraj check`` lists, and when the scheduler refuses the job or is not
installed (the message is the scheduler's own). ``runtraj status`` does too, unless the output holds no
result the project could own: then it counts every simulation as pending.

An error the command did not expect ends it too, after its traceback: with
3 when the error is a connection or an I/O error (a bucket that cannot be
reached or is busy, a stale disk), which a retry may get past, and with 4 for
any other (a bug in runtraj or the project, a bucket in the wrong region, a
403 or a 404, which a retry will repeat).
``is_transient`` sorts them.
"""

from __future__ import annotations

import atexit
import contextlib
import json
import logging
import re
import shutil
import signal
import tempfile
import threading
import traceback
from collections import Counter
from collections.abc import Iterable, Iterator
from datetime import datetime
from pathlib import Path
from typing import Any, NoReturn

import pandas as pd
import typer
import yaml
from pydantic import ValidationError
from typer.core import TyperGroup

from runtraj._paths import is_url
from runtraj._transient import is_transient
from runtraj.config import _UniqueKeyLoader
from runtraj.exceptions import MissingClassError, SchedulerError, WorkerDiedError
from runtraj.execution import schedule as schedules
from runtraj.execution.backends import Backend, get_backend
from runtraj.execution.config import ExecutionConfig, check_url
from runtraj.execution.inputs import hash_inputs, pull
from runtraj.execution.kubernetes import schedule_job
from runtraj.execution.runner import fetch_shared, pending, resolve_compute_root
from runtraj.project import STATES, Project

#: Exit codes. 2 is also Click's own for an unknown option or command, so a
#: driver never takes a typo for a run to retry. 3 says "run it again": the
#: run was stopped, or hit a connection or I/O error; what finished is on
#: disk. 4 says "do not": an unexpected error that a retry would repeat. 1 is
#: the code of a run whose simulations failed, and no other.
EXIT_COMPLETE, EXIT_FAILED, EXIT_USAGE, EXIT_INTERRUPTED, EXIT_BUG = 0, 1, 2, 3, 4


class ExitCodeGroup(TyperGroup):
    """
    The class of a command group (a Typer app with commands under it), which ends a command that raised in an exit code.

    ``runtraj`` is built from it (``typer.Typer(cls=ExitCodeGroup)``), and so
    can another package's command that adds to runtraj's, such as ``stilt``.

    Python's own exit code for an uncaught error is 1, which is also the
    code of a run whose simulations failed. A driver that decides on a
    retry from the code cannot tell the two apart. So an error the command
    did not handle prints its traceback and ends with
    3 if a retry may get past it (``is_transient``)
    and 4 if not, and a ``KeyboardInterrupt`` that no
    worker caught (Ctrl-C while waiting for a Slurm job, say) with 3, as one
    a worker caught does. Typer's and Click's own exceptions (an exit,
    a wrong command line) pass, matched by module so that it holds whether
    Typer vendors Click or not. So does a ``BrokenPipeError``, which is
    stdout closed by ``head``: Click ends quietly, with 1, as it did before.
    """

    def invoke(self, *args: Any, **kwargs: Any) -> Any:
        """Run the command, and turn an error it did not handle into an exit code."""
        try:
            return super().invoke(*args, **kwargs)
        except KeyboardInterrupt:
            typer.echo("Interrupted.", err=True)
            raise typer.Exit(code=EXIT_INTERRUPTED) from None
        except BrokenPipeError:
            raise  # stdout was closed (`runtraj status | head`): Click ends quietly, with 1
        except Exception as error:
            if type(error).__module__.partition(".")[0] in ("typer", "click"):
                raise  # an exit, or a wrong command line: Click's own, and 2
            code = EXIT_INTERRUPTED if is_transient(error) else EXIT_BUG
            traceback.print_exception(error)
            what = "a connection or I/O error, which a retry may get past"
            if code == EXIT_BUG:
                what = "an unexpected error, which a retry would repeat"
            typer.echo(f"runtraj exits with {code}: {what}.", err=True)
            raise typer.Exit(code=code) from None


app = typer.Typer(
    name="runtraj",
    help="Run simulations and check on a project.",
    no_args_is_help=True,
    cls=ExitCodeGroup,
)

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Shared options / arguments
# ---------------------------------------------------------------------------

_PROJECT_ARG = typer.Argument(
    None,
    help="Path of the project. Defaults to the current directory.",
)
_NO_SKIP = typer.Option(
    False, "--no-skip", help="Run simulations again even if their outputs exist."
)
_COMPUTE_ROOT = typer.Option(
    None,
    "--compute-root",
    help="Directory the transport model runs under, a new workdir for each run. Defaults to RUNTRAJ_COMPUTE_ROOT, then $TMPDIR/runtraj/<project>.",
)


def _fail(message: str) -> NoReturn:
    """Print an error about the command line or the project, and exit with 2."""
    typer.echo(f"Error: {message}", err=True)
    raise typer.Exit(code=EXIT_USAGE)


def _settings_problems(error: ValidationError) -> str:
    """Return what was wrong with some execution settings, one problem per clause."""
    problems = []
    for e in error.errors():
        message = e["msg"].removeprefix("Value error, ")
        where = ".".join(str(part) for part in e["loc"])
        problems.append(f"execution.{where}: {message}" if where else message)
    return "; ".join(problems)


def _resolve_project(path: str | Path | None) -> str:
    """Return the absolute project path, exiting if it has no config.yaml."""
    raw = str(path or Path.cwd())
    resolved = Path(raw).resolve()
    if not (resolved / "config.yaml").exists():
        typer.echo(
            f"Error: '{resolved}' does not look like a project directory "
            "(no config.yaml found).",
            err=True,
        )
        raise typer.Exit(code=EXIT_USAGE)
    return str(resolved)


def _open(
    project: str | Path | None,
    output: str | None = None,
    rows: pd.DataFrame | None = None,
) -> Project:
    """
    Open the project, exiting with 2 when its files are invalid or the met of a variant cannot be read.

    With *rows* (from ``--releases releases.parquet``) the project takes
    its releases from them, so ``releases.csv`` is not read.

    A variant's settings folder is named by its met's weather product, read
    from the header of the met's first file. Without the file every command
    that counts or runs simulations would stop with a traceback;
    ``runtraj check`` lists the same problem as a finding.
    """
    opened = Project(_resolve_project(project), output=output)
    if rows is not None:
        opened._take_rows(rows)
    _require_inputs(opened)
    _require_met(opened)
    return opened


def _require_inputs(project: Project) -> None:
    """
    Exit with 2 and the problem when ``config.yaml`` or ``releases.csv`` is invalid.

    That includes a class the config names that is not installed here, and
    a stage whose settings do not fit its variant's transport model.
    """
    try:
        _ = project.config
        _ = project.releases
        _ = project.variants
    except (MissingClassError, ValueError) as error:
        _fail(str(error))


def _require_build(project: Project) -> None:
    """Exit with 2 and the line ``runtraj check`` lists when a variant's transport model cannot be found, such as no ``hycs_std``."""
    try:
        for variant in project.variants.values():
            _ = variant.build
    except FileNotFoundError as error:
        _fail(str(error))


def _require_met(project: Project) -> None:
    """Exit with 2 and the line ``runtraj check`` lists when a variant's met cannot be read."""
    try:
        for variant in project.variants.values():
            _ = variant.met_settings
    except (FileNotFoundError, ValueError) as error:
        _fail(str(error))


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------


#: Rows of each check ``runtraj check`` prints; ``project.check()`` has them all.
_CHECK_ROWS = 10


@app.command()
def check(project: str | None = _PROJECT_ARG) -> None:
    """
    List what would stop a project's runs, before any run.

    For each variant, checks that the transport model can run each release
    (HYSPLIT refuses a multipoint release whose points share a location),
    that the met's directory exists and holds met files, that every met file each release's run needs is there (naming
    the hours), that the first of them holds more than one time period,
    which HYSPLIT needs, and that each ends on a whole time step, that each
    release is inside the grid of the met files its run starts in (or inside
    the crop box, when the met is cropped), that HYSPLIT's ``varsiwant`` holds ``zsfc``
    when releases above sea level need it, that no two mets of one
    transport model record the same settings (give each a label), and what
    each stage finds in its own settings.
    Nothing is run or downloaded. It opens only a met file or two, for
    their time periods and grid: a run that passes can still fail as
    MET_COVERAGE, when a met file is damaged.
    Exits with 0 when it finds nothing, 1 when it lists anything, and 2 when
    the command line is wrong or the project's files are invalid.
    """
    opened = Project(_resolve_project(project))
    try:
        problems = opened.check()
    except (MissingClassError, ValueError) as error:
        _fail(str(error))
    _print_check(opened, problems)
    raise typer.Exit(code=EXIT_FAILED if len(problems) else EXIT_COMPLETE)


_BACKEND = typer.Option(
    None,
    "--backend",
    help=(
        "Where to run: local, slurm, pbs, kubernetes, or the import path of a "
        "backend's class. Overrides execution.backend in config.yaml."
    ),
)
_N_WORKERS = typer.Option(
    None,
    "--n-workers",
    help=(
        "Most array tasks running at once, on Slurm or PBS. Overrides "
        "n_workers in the backend's block of execution in config.yaml."
    ),
)
_CPUS = typer.Option(
    None,
    "--cpus",
    help=(
        "Releases each task runs at once (local processes, or CPUs per "
        "array task). Overrides cpus in the backend's block of execution "
        "in config.yaml."
    ),
)
_RELEASES = typer.Option(
    None,
    "--releases",
    help=(
        "File of release ids, one per line, or the releases.parquet a Slurm "
        "submission writes. Only those releases run."
    ),
)
_OUTPUT = typer.Option(
    None,
    "--output",
    help="Output directory to use instead of config.yaml's: a path, or a URL such as s3://bucket/output.",
)
_EXECUTION = typer.Option(
    None,
    "--execution",
    help=(
        "YAML file of execution settings, used in place of the execution "
        "section of config.yaml. Each Slurm task reads its submission's."
    ),
)
_TASK = typer.Option(
    None,
    "--task",
    help=(
        "Run task I of N here, as one task of a job array: every Nth "
        "release, starting at I (0 to N-1), of the list --releases gives, "
        "or else of all the project's releases in the order of a hash of "
        "their ids. Runs in this process whatever the backend."
    ),
)


_FETCH = typer.Option(
    False,
    "--fetch",
    help=(
        "Before this task's share runs, get the met files of every "
        "unfinished simulation, one task at a time (a lock where the inputs "
        "are), as runtraj submit asks each pod of a Kubernetes Job to with "
        "execution.kubernetes.fetch: tasks that share a met directory then "
        "download each file once."
    ),
)


_INPUTS_HASH = typer.Option(
    None,
    "--inputs-hash",
    help=(
        "Exit with 2 unless config.yaml and releases.csv hash to this, as "
        "runtraj submit gives each pod of a Kubernetes Job: inputs changed "
        "after submit would split the releases differently."
    ),
)


def _local_inputs(project: str | None) -> str | None:
    """
    Return the project folder to open: *project*, or a copy of its inputs when it is a URL.

    A URL's inputs (``config.yaml``, ``releases.csv``, ``tables/``,
    ``sites.csv``) are copied to ``$TMPDIR/runtraj-inputs/<random>/<name>``,
    a folder of this process's own, removed when it exits: two tasks on one
    machine, or two projects of one name, never read each other's copy, and
    a file the URL no longer has is never read. Exits with 2 when there is
    no project there, and with 3 when the URL cannot be read, which a retry
    may get past.
    """
    if project is None or not is_url(project):
        return project
    try:
        check_url(project)
    except ValueError as error:
        _fail(str(error))
    name = project.rstrip("/").rsplit("/", 1)[-1]  # the project's name, as its folder's
    inputs = Path(tempfile.gettempdir()) / "runtraj-inputs"
    inputs.mkdir(parents=True, exist_ok=True)
    own = tempfile.mkdtemp(dir=inputs)
    atexit.register(shutil.rmtree, own, ignore_errors=True)
    directory = Path(own) / name
    try:
        return str(pull(project, directory))
    except FileNotFoundError as error:
        _fail(str(error))
    except OSError as error:
        typer.echo(f"runtraj exits with 3: cannot copy the inputs: {error}", err=True)
        raise typer.Exit(code=EXIT_INTERRUPTED) from None


def _parse_task(task: str) -> tuple[int, int]:
    """Return ``(i, n)`` from ``--task I/N``, or exit."""
    match = re.fullmatch(r"\s*(\d+)\s*/\s*(\d+)\s*", task)
    if match is None:
        _fail(f"--task takes I/N, such as 3/10; got {task!r}.")
    i, n = int(match.group(1)), int(match.group(2))
    if not 0 <= i < n:
        _fail(f"--task I/N needs 0 <= I < N; got {task!r}.")
    return i, n


def _read_releases(path: Path) -> tuple[list[str], pd.DataFrame | None]:
    """
    Return the release ids in a file, and their checked rows when the file holds them.

    A text file lists ids, one per line; blank lines and # comments are
    skipped. A Parquet file is the ``releases.parquet`` a Slurm submission
    writes: the checked rows of its releases, in the order they run.
    """
    try:
        if path.suffix == ".parquet":
            rows = pd.read_parquet(path)
            return list(dict.fromkeys(rows["release"].astype(str))), rows
        # utf-8-sig drops the byte-order mark Excel's "CSV UTF-8" starts a file with.
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, ValueError, KeyError) as error:
        _fail(f"cannot read {path}: {error}")
    lines = (line.strip() for line in text.splitlines())
    return [line for line in lines if line and not line.startswith("#")], None


def _exit_code(table: pd.DataFrame) -> int:
    """Return the exit code for the status table of the simulations a run ran."""
    if bool(table["state"].isin(["pending", "interrupted"]).any()):
        return EXIT_INTERRUPTED
    if (table["state"] == "failed").any():
        return EXIT_FAILED
    return EXIT_COMPLETE


def _require_outside_copy(project: Project) -> None:
    """
    Exit with 2 when a run of a URL's project would write its results into the copy of its inputs.

    The copy (:func:`_local_inputs`) is removed when this process exits. A
    relative ``output`` starts from the project folder, which is that copy,
    so the results would go with it. A met's relative ``subgrid_dir`` is
    allowed: it holds crops and tables that are made again when missing.
    """
    output = project.output.directory
    if isinstance(output, Path) and output.is_relative_to(project.directory.parent):
        _fail(
            f"The output directory {output} is inside the copy of the project's "
            "inputs, which is removed when runtraj exits. For a project on a "
            "URL, set output in config.yaml to a bucket or an absolute path, "
            "or give --output s3://..."
        )


def _start(
    project: str | None,
    *,
    backend: str | None,
    n_workers: int | None,
    cpus: int | None,
    no_skip: bool,
    compute_root: str | None,
    waits: bool,
    release_ids: list[str] | None = None,
    release_rows: pd.DataFrame | None = None,
    task: tuple[int, int] | None = None,
    execution_file: Path | None = None,
    output: str | None = None,
    copied: bool = False,
) -> tuple[Project, dict[str, Any]]:
    """
    Open the project, print what is about to run, and return the run's options.

    With *release_rows* (from ``--releases releases.parquet``) the
    project takes its releases from them, not from ``releases.csv``.
    *copied* says the project is a copy of a URL's inputs
    (:func:`_local_inputs`), which is removed when this process exits.
    """
    opened = _open(project, output=output, rows=release_rows)
    if copied:
        _require_outside_copy(opened)
    _require_build(opened)
    if execution_file is None:
        settings = opened.config.execution.model_dump(exclude_unset=True)
    else:
        try:
            settings = (
                yaml.load(
                    execution_file.read_text(encoding="utf-8"), Loader=_UniqueKeyLoader
                )
                or {}
            )
        except (OSError, yaml.YAMLError) as error:
            _fail(f"cannot read {execution_file}: {error}")
    if task is not None:
        if backend not in (None, "local"):
            _fail(
                f"--task runs here, as one task of a job array; drop --backend {backend}."
            )
        backend = "local"
    # Progress is the worker's one line per finished release.
    logging.basicConfig(level=logging.WARNING, format="%(message)s")
    logging.getLogger("runtraj.execution").setLevel(logging.INFO)

    # Each option replaces its setting in the block of the backend it is for.
    if backend is not None:
        settings["backend"] = backend
    if n_workers is not None:
        found = _backend(settings.get("backend", "local"))
        if "n_workers" not in found.config_class.model_fields:
            _fail(
                f"--n-workers is for a backend with workers, slurm or pbs; "
                f"the backend is {found.name!r}."
            )
        block = found.name
        settings[block] = {**(settings.get(block) or {}), "n_workers": n_workers}
    if cpus is not None:
        block = _backend(settings.get("backend", "local")).name
        settings[block] = {**(settings.get(block) or {}), "cpus": cpus}
    try:
        execution = ExecutionConfig.model_validate(settings)
    except ValidationError as error:
        _fail(_settings_problems(error))
    if _backend(execution.backend).here:
        # Resolved once, here, so the banner shows the directory the run uses.
        # A Slurm task resolves its own, on its node.
        compute_root = str(resolve_compute_root(opened, compute_root))
    _print_run_start(
        opened,
        execution,
        compute_root=compute_root,
        skip_existing=not no_skip,
        waits=waits,
        release_ids=release_ids,
        task=task,
    )
    options = {
        "skip_existing": not no_skip,
        "compute_root": compute_root,
        "execution": execution,
    }
    return opened, options


@contextlib.contextmanager
def _stop_once() -> Iterator[None]:
    """
    Turn the first SIGINT or SIGTERM into ``KeyboardInterrupt`` inside the block, and ignore any after it.

    A pod or a Slurm job is stopped with SIGTERM, which ends Python at once
    and skips the ``finally`` blocks that remove a download's partial file
    (as for ``runtraj run``, :func:`runtraj.execution.worker._sigterm_as_interrupt`
    makes it raise instead). A second signal while that cleanup runs would
    raise again and could skip it, so after the first the rest stay ignored,
    through the exit. Handlers can be set only from the main thread;
    elsewhere this does nothing.
    """
    if threading.current_thread() is not threading.main_thread():
        yield
        return

    stopped = False

    def stop(signum: int, frame: object) -> None:
        nonlocal stopped
        stopped = True
        for sig in (signal.SIGINT, signal.SIGTERM):
            signal.signal(sig, signal.SIG_IGN)
        raise KeyboardInterrupt

    previous = {
        sig: signal.signal(sig, stop) for sig in (signal.SIGINT, signal.SIGTERM)
    }
    try:
        yield
    finally:
        if not stopped:
            for sig, handler in previous.items():
                signal.signal(sig, handler)


@app.command()
def fetch(
    project: str | None = _PROJECT_ARG,
    releases: Path | None = _RELEASES,
    no_skip: bool = typer.Option(
        False,
        "--no-skip",
        help="Get the met of every simulation, also those whose particles exist.",
    ),
    output: str | None = _OUTPUT,
) -> None:
    """
    Get the met files a project's unfinished simulations need, then exit.

    For each met, gets the files that cover the time of every simulation
    that has yet to run, as a run would ask for them. A met with download
    set downloads what is missing, cropped to its subgrid, so the runs that
    follow find every file and download nothing: run this once where the
    files are shared, before many workers start. A met without download is
    only checked for missing files, as runtraj check does. --releases limits
    it to the releases listed in a file, as for runtraj run; the fetch job
    runtraj submit sends before a job array reads its releases.parquet.
    --no-skip gets the met of every simulation, for a runtraj run --no-skip.
    Exits with 0 when
    every file is there, 1 when the archive lacks some, 2 when the command
    line is wrong, the project's files are invalid or a met cannot be read, and 3 when stopped by Ctrl-C or
    SIGTERM, after removing the file it was downloading, or when the archive
    was busy or the connection failed (4 for any other unexpected error).
    """
    release_ids, rows = (None, None) if releases is None else _read_releases(releases)
    opened = _open(project, output=output, rows=rows)
    sel = None
    if release_ids is not None:
        try:
            # Checks the ids as a run does; lists no output without skip_existing.
            release_ids = pending(opened, releases=release_ids, skip_existing=False)
        except ValueError as error:
            _fail(f"{releases}: {error}")
        sel = opened.simulations["release"].isin(release_ids)
    # arlmet logs each file it downloads, which is the progress to show.
    logging.basicConfig(level=logging.WARNING, format="%(message)s")
    logging.getLogger("arlmet.archives").setLevel(logging.INFO)
    count = len(opened.releases) if release_ids is None else len(release_ids)
    typer.echo(f"Project: {opened.directory}  releases={count}")
    try:
        with _stop_once():
            files = opened.fetch(sel, skip_existing=not no_skip)
    except (ImportError, ValueError) as error:
        _fail(str(error))
    except KeyboardInterrupt:
        typer.echo(
            "Interrupted. The partial download was removed; fetch again to go on."
        )
        raise typer.Exit(code=EXIT_INTERRUPTED) from None
    problems = _print_fetch(files)
    raise typer.Exit(code=EXIT_FAILED if problems else EXIT_COMPLETE)


@app.command()
def run(
    project: str | None = _PROJECT_ARG,
    no_skip: bool = _NO_SKIP,
    backend: str | None = _BACKEND,
    n_workers: int | None = _N_WORKERS,
    cpus: int | None = _CPUS,
    compute_root: str | None = _COMPUTE_ROOT,
    releases: Path | None = _RELEASES,
    task: str | None = _TASK,
    execution: Path | None = _EXECUTION,
    output: str | None = _OUTPUT,
    inputs_hash: str | None = _INPUTS_HASH,
    fetch: bool = _FETCH,
) -> None:
    """
    Run every unfinished simulation in a project, and wait until they are done.

    Runs the transport model for each release and variant, then the variant's
    stages. Simulations whose outputs exist are skipped unless
    --no-skip is given. With the Slurm backend this submits a job array and
    waits for it; use runtraj submit to return as soon as it is submitted.

    --releases limits the run to the releases listed in a file. --task
    I/N runs one share of them here, for each task of a job array or a
    Kubernetes indexed Job. The project can be a URL its inputs were
    copied to, such as s3://bucket/projects/my_project: they are copied to
    this machine first, and a URL that cannot be read exits with 3. The
    copy is removed when the run ends, so the output must then be on a
    bucket or an absolute path (--output), not inside the project.

    Exits with 0 when every simulation that ran is complete, 1 when some
    failed, 3 when some did not finish (the run was stopped, a worker process
    was killed, often for memory, or a connection
    or I/O error stopped them while they wrote), and 2 when
    the command line is wrong, the project's files are invalid, a met
    cannot be read or the scheduler refuses the job (nothing ran). An
    error the run did not expect prints its traceback and exits with 3 when
    it is a connection or I/O error, such as an output bucket that cannot
    be reached, which a retry may get past, and with 4 when it is any
    other, which a retry would repeat.
    """
    # From the start: a task stopped while it opens the project exits 3, and is requeued.
    with _stop_once():
        release_ids, rows = (
            (None, None) if releases is None else _read_releases(releases)
        )
        share = None if task is None else _parse_task(task)
        given = project
        project = _local_inputs(project)
        if inputs_hash is not None:
            directory = _resolve_project(project)
            if hash_inputs(directory) != inputs_hash:
                _fail(
                    "config.yaml or releases.csv changed after the Job was "
                    "submitted, so this task's share of the releases may not "
                    "match the other tasks'. Submit again."
                )
        opened, options = _start(
            project,
            backend=backend,
            n_workers=n_workers,
            cpus=cpus,
            no_skip=no_skip,
            compute_root=compute_root,
            waits=True,
            release_ids=release_ids,
            release_rows=rows,
            task=share,
            execution_file=execution,
            output=output,
            copied=given is not None and is_url(given),
        )
        if fetch:
            # Locked where every task reads the inputs: the bucket, or this folder.
            fetch_shared(
                opened, given if given and is_url(given) else str(opened.directory)
            )
        _run_and_exit(opened, options, release_ids, share)


def _run_and_exit(
    opened: Project,
    options: dict[str, Any],
    release_ids: list[str] | None,
    share: tuple[int, int] | None,
) -> NoReturn:
    """Run the project's unfinished simulations, print what ran, and exit with the run's code."""
    try:
        table = opened.run(releases=release_ids, task=share, **options)
    except (SchedulerError, ValueError) as error:
        _fail(str(error))
    except WorkerDiedError as error:
        # A worker was killed, most likely for memory; the message says what to do.
        typer.echo(f"runtraj run stopped: {error}", err=True)
        raise typer.Exit(code=EXIT_INTERRUPTED) from None
    if release_ids is None and share is None:
        _print_status(opened)
    else:
        _print_status(opened, table)
    raise typer.Exit(code=_exit_code(table))


def _backend(name: str) -> Backend:
    """Return the backend *name* names, or exit with 2 saying why it cannot be found."""
    try:
        return get_backend(name)
    except (MissingClassError, ValueError) as error:
        _fail(str(error))


def _configured_backend(project: str | None) -> str | None:
    """Return ``execution.backend`` as ``config.yaml`` writes it, or ``None``; the file is checked when the project opens."""
    path = Path(_resolve_project(project)) / "config.yaml"
    try:
        settings = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        return settings.get("execution", {}).get("backend")
    except (OSError, yaml.YAMLError, AttributeError):
        return None


_SUBMIT_BACKEND = typer.Option(
    None,
    "--backend",
    help=(
        "Where to submit: slurm, pbs, kubernetes, or a backend's import path. "
        "Defaults to execution.backend in config.yaml; with neither, "
        "submit is an error."
    ),
)


@app.command()
def submit(
    project: str | None = _PROJECT_ARG,
    no_skip: bool = _NO_SKIP,
    backend: str | None = _SUBMIT_BACKEND,
    n_workers: int | None = _N_WORKERS,
    cpus: int | None = _CPUS,
    compute_root: str | None = _COMPUTE_ROOT,
    releases: Path | None = _RELEASES,
    output: str | None = _OUTPUT,
) -> None:
    """
    Submit every unfinished simulation in a project to Slurm, PBS or Kubernetes, and return.

    The releases are split among a Slurm or PBS job array's tasks, or a
    Kubernetes indexed Job's pods, with the resources under execution in
    config.yaml.
    --releases limits a job array to the releases listed in a file.
    Check on them with runtraj status.
    """
    if backend is None:
        backend = _configured_backend(project)
        if backend in (None, "local"):
            _fail(
                "submit needs a scheduler: give --backend (slurm, pbs or "
                "kubernetes) or set execution.backend in config.yaml."
            )
    if _backend(backend).here:
        _fail(
            f"--backend for submit is a scheduler, such as slurm or kubernetes, "
            f"not {backend!r}."
        )
    release_ids, rows = (None, None) if releases is None else _read_releases(releases)
    opened, options = _start(
        project,
        backend=backend,
        n_workers=n_workers,
        cpus=cpus,
        no_skip=no_skip,
        compute_root=compute_root,
        waits=False,
        release_ids=release_ids,
        release_rows=rows,
        output=output,
    )
    try:
        job_id = opened.submit(releases=release_ids, **options)
    except (SchedulerError, ValueError) as error:
        _fail(str(error))
    if job_id is not None:
        typer.echo(f"Submitted job: {job_id}")
    else:
        _print_status(opened)


_DELAY = typer.Option(
    schedules.DELAY_HOURS,
    "--delay",
    min=0,
    max=schedules.MAX_DELAY_HOURS,
    help=(
        "Hours before an hour gets its releases: how long its met takes to "
        f"appear (at most {schedules.MAX_DELAY_HOURS}, a week)."
    ),
)


_NOW = typer.Option(
    None,
    "--now",
    formats=["%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M"],
    help="Act as if it were this time, in UTC, to fill in a past day. Defaults to now.",
)


@app.command()
def schedule(
    project: str | None = _PROJECT_ARG,
    delay: int = _DELAY,
    output: str | None = _OUTPUT,
) -> None:
    """
    Run a project every hour on Kubernetes, for the sites in its sites.csv.

    Makes a CronJob, with the settings of execution's kubernetes block in
    config.yaml, whose one pod an hour runs runtraj tick: it adds a release
    at each site for each hour of the last day that is at least --delay
    hours old, then runs what is not finished. With inputs set,
    config.yaml, sites.csv and tables/ are copied there, and releases.csv
    while the bucket has none. Scheduling a project again replaces its
    CronJob.
    """
    opened = Project(_resolve_project(project), output=output)
    _require_inputs(opened)
    try:
        execution = ExecutionConfig.model_validate(
            {
                **opened.config.execution.model_dump(exclude_unset=True),
                "backend": "kubernetes",
            }
        )
    except ValidationError as error:
        _fail(_settings_problems(error))
    try:
        name = schedule_job(opened, execution, delay=delay)
    except (FileNotFoundError, ValueError, RuntimeError) as error:
        _fail(str(error))
    typer.echo(f"Scheduled: {name}  (every hour at :15 UTC, {delay} h behind)")


@app.command()
def tick(
    project: str | None = _PROJECT_ARG,
    delay: int = _DELAY,
    now: datetime | None = _NOW,
    cpus: int | None = _CPUS,
    compute_root: str | None = _COMPUTE_ROOT,
    output: str | None = _OUTPUT,
) -> None:
    """
    Add the hours now due for the sites in sites.csv, then run them here.

    What each hour's pod of runtraj schedule runs. It adds a release at each
    site for each hour of the last day that is at least --delay hours old,
    and reaches back further, up to a week more, to close a gap after the
    newest hour releases.csv holds. releases.csv is locked while it is
    added to and, for a project on a bucket, copied back there. Then those
    releases run in this process, as runtraj run --releases would, and the
    exit codes are runtraj run's. A bucket that cannot be read exits with 3.
    """
    # From the start: a task stopped while it opens the project exits 3, and is requeued.
    with _stop_once():
        try:
            moment = schedules.check_now(now)
        except ValueError as error:
            _fail(str(error))
        directory = _resolve_project(_local_inputs(project))
        copied = project is not None and is_url(project)
        if copied:
            # Before releases.csv is added to, so a refused run adds no hours.
            _require_outside_copy(_open(directory, output=output))
        # releases.csv is locked, and added to, where the inputs are: the bucket or this folder.
        location = project if copied else directory
        try:
            release_ids = schedules.add_due_releases(
                location, directory, now=moment, delay=delay
            )
        except (FileNotFoundError, ValueError) as error:
            _fail(str(error))
        except OSError as error:
            typer.echo(f"runtraj exits with 3: {error}", err=True)
            raise typer.Exit(code=EXIT_INTERRUPTED) from None
        opened, options = _start(
            directory,
            backend="local",
            n_workers=None,
            cpus=cpus,
            no_skip=False,
            compute_root=compute_root,
            waits=True,
            release_ids=release_ids,
            output=output,
        )
        _run_and_exit(opened, options, release_ids, None)


@app.command()
def status(
    project: str | None = _PROJECT_ARG,
    as_json: bool = typer.Option(
        False, "--json", help="Print the same as JSON, for a program to read."
    ),
    output: str | None = _OUTPUT,
) -> None:
    """
    Count finished and unfinished simulations, and list the output's settings folders.

    The counts are per variant when there are several. Each settings folder
    holds the results of one set of settings; the list says how many result
    files it holds, which variants use it, and, for a folder this project
    does not use, how its settings differ from the variant of its name.

    A settings folder's name comes from its settings, which include the
    met's weather product, read from the met's files. When a met cannot
    be read, status still counts every simulation as pending if no folder in
    the output has the variant's other settings, since then no result can
    exist. Otherwise it needs the met, and exits with 2, as it does when the
    command line is wrong or the project's files are invalid.

    The hash also includes the checksum of hycs_std. On a machine without
    hycs_std, a variant's folder is the one it made (by its name) with its
    other settings; status exits with 2 when the variant made two, with two
    builds of hycs_std.

    With backend: kubernetes in config.yaml, it also lists the project's
    Jobs on the cluster kubectl points at (from runtraj submit and runtraj
    schedule), with how many of their tasks are done, running and failed.
    When kubectl cannot list them, it says why, and the counts still print.
    """
    opened = Project(_resolve_project(project), output=output)
    _require_inputs(opened)
    try:
        table = opened.status()
        folders = opened.folders()
    except FileNotFoundError:
        _require_met(opened)
        _require_build(opened)
        raise
    jobs = _jobs(opened)
    if as_json:
        data = _status_data(opened, table, folders)
        if jobs is not None:
            data["jobs"] = jobs
        typer.echo(json.dumps(data, indent=2))
        return
    _print_status(opened, status=table)
    if jobs is not None:
        _print_jobs(jobs)
    _print_folders(opened, folders)


def _jobs(project: Project) -> list[dict[str, Any]] | str | None:
    """
    Return the project's jobs, why they could not be listed, or ``None`` on a backend that lists none.

    Not reaching the cluster is not an error of ``runtraj status``: the
    counts come from the output directory, so they print either way.
    """
    execution = project.config.execution
    try:
        return get_backend(execution.backend).jobs(project, execution)
    except (FileNotFoundError, RuntimeError) as error:
        return str(error)


def _print_jobs(jobs: list[dict[str, Any]] | str) -> None:
    """Print the project's jobs, one line each, or why they could not be listed."""
    if isinstance(jobs, str):
        typer.echo(f"Jobs: not listed. {jobs}")
        return
    if not jobs:
        typer.echo("Jobs: none on the cluster")
        return
    typer.echo("Jobs:")
    for job in jobs:
        state = job["state"] + (f" ({job['reason']})" if job["reason"] else "")
        tasks = f"{job['done']} of {job['tasks']} tasks done, {job['running']} running"
        if job["failed"]:
            tasks += f", {job['failed']} failed (tasks {job['failed_tasks']})"
        typer.echo(f"  {job['name']}  {state}  {tasks}  started {job['created']}")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _counts(states: Iterable[str]) -> str:
    """Return a ``total=  complete=  failed=  interrupted=  pending=`` line."""
    return "  ".join(f"{name}={n}" for name, n in _state_counts(states).items())


def _print_status(
    project: Project,
    ran: pd.DataFrame | None = None,
    status: pd.DataFrame | None = None,
) -> None:
    """
    Print a project status summary, per variant when there are several.

    With *ran*, the status table of a run, it sums up those simulations
    only. *status* is the project's status table, when the caller has it.
    """
    shown = status if ran is None else ran
    table = project.status() if shown is None else shown
    label = f"Project: {project.directory}" if ran is None else "This run:"
    typer.echo(f"{label}  {_counts(table['state'])}")
    if len(project.variants) > 1:
        for variant in project.variants:
            states = table.loc[table["variant"] == variant, "state"]
            typer.echo(f"  {variant}: {_counts(states)}")
    causes = Counter(table.loc[table.state == "failed", "reason"])
    if causes:
        listed = ", ".join(f"{cause} {n}" for cause, n in causes.most_common())
        typer.echo(
            f"failed: {listed}  (why: each one's .failure.yaml, "
            f"under {project.output.directory / 'logs'})"
        )


def _state_counts(states: Iterable[str]) -> dict[str, int]:
    """Return how many simulations are in each state, and the total."""
    counts = Counter(states)
    return {"total": counts.total(), **{s: counts[s] for s in STATES}}


def _status_data(
    project: Project, table: pd.DataFrame, folders: pd.DataFrame
) -> dict[str, Any]:
    """
    Return what ``runtraj status`` prints, as plain data.

    *table* is the project's status table and *folders* its settings folders.

    ``simulations`` and ``variants`` count the simulations in each state,
    ``failed`` counts the failed ones by reason, and ``folders`` lists the
    settings folders as :meth:`runtraj.Project.folders` does.
    """
    failed = table.loc[table.state == "failed", "reason"]
    return {
        "project": str(project.directory),
        "output": str(project.output.directory),
        "output_exists": project.output.directory.exists(),
        "simulations": _state_counts(table["state"]),
        "variants": {
            name: _state_counts(table.loc[table.variant == name, "state"])
            for name in project.variants
        },
        "failed": dict(Counter(failed.fillna("unknown")).most_common()),
        "folders": [
            {
                "kind": row["kind"],
                "folder": row["folder"],
                "name": row["name"],
                "files": int(row["files"]),
                "variants": [v for v in row["variant"].split(", ") if v],
                "differs": row["differs"],
            }
            for row in folders.to_dict("records")
        ],
    }


def _print_check(project: Project, problems: pd.DataFrame) -> None:
    """
    Print the releases and variants checked, then the problems found as a table.

    The first :data:`_CHECK_ROWS` rows of each check are shown, with a count
    of the rest.
    """
    typer.echo(f"Project: {project.directory}  releases={len(project.releases)}")
    variants = ", ".join(
        f"{name} (met {v.met}, {', '.join(v.stages) or 'particles only'})"
        for name, v in project.variants.items()
    )
    typer.echo(f"Variants: {variants}")
    if problems.empty:
        typer.echo("No problems found.")
        return
    lines: list[tuple[str, str, str, str]] = []
    for name, rows in problems.groupby("check", sort=False):
        for row in rows.head(_CHECK_ROWS).itertuples():
            release = "" if pd.isna(row.release) else str(row.release)
            lines.append((str(name), str(row.variant), release, str(row.message)))
        if len(rows) > _CHECK_ROWS:
            more = (
                f"... {len(rows) - _CHECK_ROWS} more (project.check() lists them all)"
            )
            lines.append((str(name), "", "", more))
    header = ("check", "variant", "release", "message")
    widths = [max(len(line[i]) for line in [header, *lines]) for i in range(3)]
    typer.echo()
    for line in [header, *lines]:
        cells = [f"{t:<{w}}" for t, w in zip(line[:3], widths, strict=True)]
        typer.echo("  ".join([*cells, line[3]]).rstrip())
    counts = problems.groupby("check", sort=False).size()
    listed = ", ".join(f"{name} {n}" for name, n in counts.items())
    noun = "problem" if len(problems) == 1 else "problems"
    typer.echo(f"\nFound {len(problems)} {noun}: {listed}")


def _print_fetch(files: pd.DataFrame) -> int:
    """
    Print how many met files each met has, then the times whose files could not be had.

    Returns the number of those times. The first :data:`_CHECK_ROWS` of them
    are shown, with a count of the rest.
    """
    if files.empty:
        typer.echo("No unfinished simulation needs met files.")
        return 0
    have = files[files["file"].notna()]
    failed = files[files["message"].notna()]
    for name, rows in have.groupby("met", sort=False):
        noun = "file" if len(rows) == 1 else "files"
        typer.echo(f"Met {name}: {len(rows)} {noun} ready")
    for name, rows in failed.groupby("met", sort=False):
        typer.echo(f"\nMet {name}: could not get the files for these times:")
        for message in rows["message"].head(_CHECK_ROWS):
            typer.echo(f"  {message}")
        if len(rows) > _CHECK_ROWS:
            typer.echo(f"  ... {len(rows) - _CHECK_ROWS} more")
    return len(failed)


def _print_folders(project: Project, table: pd.DataFrame) -> None:
    """
    Print the output directory's settings folders, this project's first.

    The folders no variant of this project uses (changed settings, a
    dropped variant, or another project sharing the output directory) follow
    under their own heading, with how their settings differ. *table* is
    :meth:`runtraj.Project.folders`.
    """
    typer.echo(f"Output: {project.output.directory}")
    if table.empty:
        if not project.output.directory.exists():
            typer.echo(
                "  this directory does not exist, so every simulation counts as "
                "pending (a typo in --output, or nothing has run yet)"
            )
        else:
            typer.echo("  no settings folders yet")
        return
    kind_width = max(len(k) for k in table["kind"])
    name_width = max(len(f) for f in table["folder"]) + len("settings=")
    counts = [f"{n:,} file" + ("" if n == 1 else "s") for n in table["files"]]
    count_width = max(len(c) for c in counts)

    def lines(rows: pd.DataFrame, indent: str) -> None:
        for row in rows.to_dict("records"):
            count = counts[row["_i"]]
            line = (
                f"{indent}{row['kind']:<{kind_width}}  "
                f"{'settings=' + row['folder']:<{name_width}}  {count:>{count_width}}"
            )
            line = f"{line}  {row['variant']}" if row["variant"] else line
            typer.echo(f"{line}  {row['differs']}" if row["differs"] else line)

    table = table.assign(_i=range(len(table)))
    used = table[table["variant"] != ""]
    others = table[table["variant"] == ""]
    if others.empty:
        lines(used, "  ")
        return
    typer.echo(
        "  Used by this project:"
        if not used.empty
        else "  Used by this project: none yet"
    )
    lines(used, "    ")
    typer.echo(
        "  Not used by this project (changed settings, a dropped variant, or "
        "another project sharing this output; runtraj never deletes one):"
    )
    lines(others, "    ")


def _print_run_start(
    project: Project,
    execution: ExecutionConfig,
    *,
    compute_root: str | None,
    skip_existing: bool,
    waits: bool,
    release_ids: list[str] | None = None,
    task: tuple[int, int] | None = None,
) -> None:
    """Print the settings ``runtraj run`` is about to use."""
    backend = get_backend("local" if task is not None else execution.backend)
    mode = "existing" if skip_existing else "no-skip"
    if task is not None:
        # A task of a job array runs here; "backend=local" would read as if
        # the array had not been used.
        where = f"task {task[0]} of {task[1]}"
    else:
        where = f"backend={execution.backend}  tasks={execution.block.tasks}"
    typer.echo(
        f"Starting run: project={project.directory}  {where}  "
        f"cpus={execution.cpus}  skip={mode}"
    )
    typer.echo(f"Output: {project.output.directory}")
    if compute_root is not None:
        typer.echo(f"Compute root: {compute_root}")
    else:
        typer.echo("Compute root: each task's own $TMPDIR (or RUNTRAJ_COMPUTE_ROOT)")
    typer.echo(f"Releases loaded: {len(project.releases)}")
    if release_ids is not None:
        typer.echo(f"Releases listed: {len(release_ids)}")
    if task is not None:
        i, n = task
        # Without --releases a task shares the project's in a hash order (pending).
        order = (
            "" if release_ids is not None else ", in the order of a hash of their ids"
        )
        typer.echo(f"Releases of this task: share {i} of {n}{order}")
    typer.echo(f"Variants: {', '.join(project.variants)}")
    typer.echo(backend.describe(waits))

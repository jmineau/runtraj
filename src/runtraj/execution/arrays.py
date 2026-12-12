"""
The job arrays Slurm and PBS share: the submission folder, the task's command, the array's size, and the listing after it ends.

:mod:`runtraj.execution.slurm` and :mod:`runtraj.execution.pbs` build their
job scripts and wait for their arrays with these; a Kubernetes Job takes a
submission folder too.
"""

from __future__ import annotations

import logging
import math
import re
import shlex
import sys
import time
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import uuid4

from runtraj.exceptions import SchedulerError
from runtraj.execution.config import ExecutionConfig, PbsConfig
from runtraj.execution.runner import _status, resolve_compute_root

if TYPE_CHECKING:
    import pandas as pd

    from runtraj.execution.config import SlurmConfig
    from runtraj.project import Project

logger = logging.getLogger(__name__)


#: How long a backend's ``wait`` goes on when the scheduler gives no answer
#: about the job (``sacct`` or ``qstat`` failing, or not knowing it), before
#: it stops with an error: long enough for an accounting database that is
#: slow to hear of a new job, short of waiting for ever where it never will.
SILENT_SCHEDULER_SECONDS = 1800


def check_scheduler_answered(
    answered: float, job_id: str, asked: str, see: str
) -> None:
    """
    Raise :class:`~runtraj.exceptions.SchedulerError` once the scheduler has been silent too long about *job_id*.

    *answered* is when it last said something (``time.monotonic()``),
    *asked* names who was asked, with its verb (``"qstat has"``), and *see*
    is the command to look at the job with.
    """
    if time.monotonic() - answered >= SILENT_SCHEDULER_SECONDS:
        raise SchedulerError(
            f"{asked} said nothing about job {job_id} for "
            f"{SILENT_SCHEDULER_SECONDS // 60} minutes, so runtraj stopped "
            f"waiting for it. The job may still be running: see {see}, and "
            "runtraj status once it ends."
        )


def stopped_waiting(job_id: str, stop: str) -> str:
    """
    Return the message for Ctrl-C while a run waits for job array *job_id*, which runs on; *stop* is the command that stops it.

    A run stopped this way raises :class:`~runtraj.exceptions.SchedulerError`
    with it, so ``runtraj run`` exits with 2, not 3: running it again would
    submit the releases the job has not finished a second time.
    """
    return (
        f"Stopped waiting for job {job_id}, which runs on: {stop} stops it, "
        "and runtraj status shows what finished once it ends. Do not run "
        "again before then, or its unfinished releases are submitted twice."
    )


#: Seconds :func:`~runtraj.execution.run` waits to list the results once more when some look
#: unfinished after a job array ends. On a network filesystem the
#: submitting node can see a compute node's new files up to a minute late.
RELIST_SECONDS = 60


def slug(name: str) -> str:
    """Return *name* in lowercase letters, digits and single hyphens, as a job name or label needs it (``project`` when none are left)."""
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "project"


def submission_folder(project: Project, scheduler: str) -> Path:
    """Make ``_<scheduler>/<date_time>_<id>/`` in the project, new for each submission, and return it."""
    stamp = f"{datetime.now():%Y%m%d_%H%M%S}_{uuid4().hex[:6]}"
    folder = Path(project.directory) / f"_{scheduler}" / stamp
    folder.mkdir(parents=True)
    return folder


def write_submission(
    project: Project, pending: list[str], execution: ExecutionConfig, scheduler: str
) -> Path:
    """
    Make a submission folder, ``_<scheduler>/<date_time>_<id>/`` in the project, and return it.

    It holds ``releases.txt``, the ids of *pending*; ``releases.parquet``,
    their checked rows in the order the tasks split them
    (:func:`~runtraj.execution.task_share`), which each task reads in place of
    ``releases.csv``; and ``execution.yaml``, the execution settings. One
    folder per submission, so a later one never overwrites these.
    """
    import pyarrow as pa
    import yaml

    from runtraj._paths import write_parquet

    folder = submission_folder(project, scheduler)
    (folder / "releases.txt").write_text("\n".join(pending) + "\n", encoding="utf-8")
    rows = project._rows_of(pending)
    write_parquet(
        pa.Table.from_pandas(rows, preserve_index=False), folder / "releases.parquet"
    )
    (folder / "execution.yaml").write_text(
        yaml.safe_dump(execution.model_dump(exclude_unset=True), sort_keys=False),
        encoding="utf-8",
    )
    return folder


def task_command(
    project: Project,
    folder: Path,
    n_tasks: int,
    *,
    index: str,
    cpus: int,
    compute_root: str | Path | None,
    skip_existing: bool,
    restarted: str,
    on_first_start: Iterable[str] = (),
) -> tuple[list[str], str]:
    """
    Return the lines and the command of a job script's task, for ``runtraj run --task``.

    The command is ``runtraj run <project> --releases <folder>/releases.parquet
    --task <index>/<n_tasks> --execution <folder>/execution.yaml --cpus <cpus>
    --output <output>`` with the Python that called this, and
    ``--compute-root`` when given. *index* is a shell variable of the scheduler
    (``$SLURM_ARRAY_TASK_ID``), left to expand when the script runs.

    With ``skip_existing=False`` the task's first start runs again what
    exists and a start after that skips it: the lines, which go before the
    command, set ``skip`` to ``--no-skip`` unless the shell command
    *restarted* succeeds, then run *on_first_start*; the command ends with
    ``$skip``. With ``skip_existing=True`` there are no lines.
    """
    words = [
        sys.executable,
        "-m",
        "runtraj",
        "run",
        str(project.directory),
        "--releases",
        str(folder / "releases.parquet"),
        "--task",
        f"{index}/{n_tasks}",
        "--execution",
        str(folder / "execution.yaml"),
        # A task runs its share here, so it is told the array's cpus.
        "--cpus",
        str(cpus),
        # The output the submitting process uses, which may not be config.yaml's.
        "--output",
        str(project.output.directory),
    ]
    if compute_root is not None:
        words += ["--compute-root", str(resolve_compute_root(project, compute_root))]
    # The index must expand, so that word is quoted with "".
    quoted = [f'"{w}"' if w.startswith("$") else shlex.quote(w) for w in words]
    lines: list[str] = []
    if not skip_existing:
        lines = ['skip="--no-skip"', f'{restarted} && skip=""', *on_first_start]
        quoted.append("$skip")
    return lines, " ".join(quoted)


def array_size(block: SlurmConfig | PbsConfig, n_releases: int, limit: int) -> int:
    """
    Return the number of tasks of a job array for *n_releases*: ``n_tasks``, or ten per worker.

    *block* is the ``slurm`` or ``pbs`` block. Never more than one task
    per release, nor more than *limit*, the most tasks the cluster allows
    in one array (Slurm's ``MaxArraySize``, PBS's ``max_array_size``). A
    task runs ``cpus`` releases at once, so with ``n_tasks`` unset a task's
    share is whole rounds of ``cpus`` releases: a share of 10 on 8 CPUs
    would leave 6 of them idle for its last 2 releases.

    Examples
    --------
    >>> from runtraj.execution import SlurmConfig
    >>> array_size(SlurmConfig(n_workers=50), 10_000, limit=1000)
    500
    >>> array_size(SlurmConfig(n_workers=50, cpus=8), 10_000, limit=1000)
    417
    >>> array_size(SlurmConfig(n_workers=200), 10_000, limit=1000)
    1000
    >>> array_size(SlurmConfig(n_workers=50), 120, limit=1000)
    120

    Raises
    ------
    ValueError
        If ``n_tasks`` is more than *limit*.
    """
    if block.n_tasks is not None and block.n_tasks > limit:
        name = "pbs" if isinstance(block, PbsConfig) else "slurm"
        raise ValueError(
            f"execution.{name}.n_tasks is {block.n_tasks}, and this cluster's job "
            f"arrays have at most {limit} tasks. Set n_tasks to {limit} or "
            "fewer, or leave it unset."
        )
    tasks = max(1, min(block.tasks, n_releases, limit))
    if block.n_tasks is None and block.cpus > 1:
        share = math.ceil(n_releases / tasks / block.cpus) * block.cpus
        tasks = max(1, math.ceil(n_releases / share))
    return tasks


def status_after_job(project: Project, release_ids: list[str]) -> pd.DataFrame:
    """
    Return the status table of *release_ids* after a job array ended.

    When some simulations look unfinished, their results are listed once
    more ``RELIST_SECONDS`` later, since a network filesystem can show
    the submitting node a compute node's new files late.
    """
    table = _status(project, release_ids)
    if _unfinished(table):
        logger.info(
            "Some simulations look unfinished; listing again in %d s, in "
            "case this node sees the compute nodes' files late.",
            RELIST_SECONDS,
        )
        time.sleep(RELIST_SECONDS)
        table = _status(project, release_ids)
    return table


def _unfinished(table: pd.DataFrame) -> bool:
    """Whether a status table has simulations that did not finish (pending or interrupted)."""
    return bool(table["state"].isin(["pending", "interrupted"]).any())


__all__ = [
    "array_size",
    "write_submission",
]

"""
The process pool that runs a list of releases: :func:`run_releases`.

With ``cpus`` above 1, each release runs in a worker process
(:func:`runtraj.execution.worker.run_release`); this module starts the
workers, checks that they can start, stops them, and ends a run when one
dies.
"""

from __future__ import annotations

import logging
import multiprocessing
import os
import signal
import subprocess
import sys
from concurrent.futures import FIRST_COMPLETED, Future, ProcessPoolExecutor, wait
from concurrent.futures.process import BrokenProcessPool
from pathlib import Path
from typing import TYPE_CHECKING

import pandas as pd

from runtraj._process import stop_once
from runtraj.exceptions import WorkerDiedError
from runtraj.execution.config import ExecutionConfig
from runtraj.execution.worker import run_release

if TYPE_CHECKING:
    from runtraj.project import Project

logger = logging.getLogger(__name__)


def _exit_worker(signum: int, frame: object) -> None:
    """Stop a pool worker: its ``finally`` blocks run, then the process exits."""
    raise SystemExit(1)


def _log_progress(release_id: str, problems: list[str], done: int, total: int) -> None:
    """Log one progress line for a finished release: complete, or its first problem."""
    if problems:
        logger.info("[%d/%d] %s: %s", done, total, release_id, problems[0])
    else:
        logger.info("[%d/%d] %s complete", done, total, release_id)


_POOL_PROJECT: Project | None = None
_POOL_COMPUTE_ROOT: Path | None = None
_POOL_EXECUTION: ExecutionConfig | None = None
_POOL_SKIP: bool = True


def _available_cpus() -> int:
    """Return the CPUs this process may run on, which a scheduler may have limited."""
    if hasattr(os, "sched_getaffinity"):
        return len(os.sched_getaffinity(0))
    return os.cpu_count() or 1


def _share_threads(workers: int) -> None:
    """
    Set ``OMP_NUM_THREADS`` in this pool worker to its share of the CPUs, unless the run set it.

    The transport model and the programs it starts read it, so *workers*
    processes on as many CPUs do not each start a thread per CPU. A Slurm
    task's script sets it (:func:`~runtraj.execution.slurm.job_script`), and
    a value set before the run is kept.
    """
    if "OMP_NUM_THREADS" not in os.environ:
        os.environ["OMP_NUM_THREADS"] = str(max(1, _available_cpus() // workers))


def _init_pool_worker(
    project: str,
    output: str,
    compute_root: str,
    execution: ExecutionConfig,
    skip_existing: bool,
    rows: pd.DataFrame | None = None,
) -> None:
    """
    Open the worker process's Project, on the parent's output, and set how it stops.

    The parent stops its workers with SIGTERM (:func:`run_releases`). A
    worker that gets it ends the transport model run it is in the middle
    of and exits (:func:`_pool_run`). It ignores
    Ctrl-C, which the terminal also sends to it: the parent answers that.
    It gets its share of the CPUs as ``OMP_NUM_THREADS`` (:func:`_share_threads`).

    *rows* are the release rows the parent took in place of
    ``releases.csv`` (a Slurm task's), if any.
    """
    from runtraj.project import Project

    global _POOL_PROJECT, _POOL_COMPUTE_ROOT, _POOL_EXECUTION, _POOL_SKIP
    signal.signal(signal.SIGTERM, _exit_worker)
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    _share_threads(execution.cpus)
    _POOL_PROJECT = Project(project, output=output)
    if rows is not None:
        _POOL_PROJECT._take_rows(rows)
    _POOL_COMPUTE_ROOT = Path(compute_root)
    _POOL_EXECUTION = execution
    _POOL_SKIP = skip_existing


def _pool_run(item: tuple[int, str]) -> tuple[int, list[str]]:
    """Run one release in a pool worker, returning its index and problems."""
    idx, release_id = item
    assert _POOL_PROJECT is not None and _POOL_COMPUTE_ROOT is not None
    try:
        return idx, run_release(
            _POOL_PROJECT,
            release_id,
            compute_root=_POOL_COMPUTE_ROOT,
            execution=_POOL_EXECUTION,
            skip_existing=_POOL_SKIP,
        )
    except SystemExit:
        # SIGTERM (:func:`_exit_worker`), after the run's `finally` blocks
        # have cleaned up. The executor's worker loop catches every
        # BaseException and waits for more work, so the process would
        # outlive the stop; end it here.
        os._exit(1)


def _check_workers_can_start(cpus: int) -> None:
    """
    Start one worker that does nothing, and stop with a clear message when it cannot.

    Python 3.14 on Linux, and macOS and Windows, start a worker by running
    the calling script again, as ``__mp_main__``. A script that runs the
    project at the top level, without ``if __name__ == "__main__":``, fails
    in every worker. The pool would then stop with
    :class:`~runtraj.exceptions.WorkerDiedError`, which blames memory, or with a
    bare connection error (``forkserver``). Starting one worker first turns
    that into an error that shows the fix. ``fork`` runs no script again,
    so it skips the check.
    """
    method = multiprocessing.get_start_method()
    if method == "fork":
        return
    probe = multiprocessing.Process(target=int, daemon=True)  # int() does nothing
    failure: Exception | None = None
    try:
        probe.start()
        probe.join()
    except Exception as error:
        # forkserver: its server process died importing the script, and
        # start() raises a different error in each Python version.
        failure = error
    if failure is None and probe.exitcode == 0:
        return
    raise RuntimeError(
        f"A worker process could not start (cpus={cpus}). With the {method!r} "
        "start method, each worker starts by running your script again, and "
        "that failed; the traceback above shows where. A script that runs a "
        "project needs its code under a guard:\n\n"
        '    if __name__ == "__main__":\n'
        "        project = runtraj.Project(...)\n"
        "        project.run()\n\n"
        "`runtraj run --cpus N` and a `cpus` of 1 need no guard."
    ) from failure


def _stop_workers(executor: ProcessPoolExecutor) -> None:
    """
    End the pool's workers now: cancel what has not started, SIGTERM the rest.

    A worker that gets SIGTERM ends its transport model run and exits
    (:func:`_init_pool_worker`). The executor has no call for this before
    Python 3.14, so the workers are read from ``_processes``.
    """
    workers = list(executor._processes.values())
    executor.shutdown(wait=False, cancel_futures=True)
    for process in workers:
        _end_worker(process)
    for process in workers:
        process.join()


def _end_worker(process: multiprocessing.Process) -> None:
    """
    Send a pool worker SIGTERM; on Windows, end it and every process it started.

    Windows has no SIGTERM to send: ``terminate`` ends the worker at once,
    so its ``finally`` blocks do not run and the transport model it started
    runs on (Windows does not end a process's children with it).
    ``taskkill /T`` ends the worker and its transport model together. The
    workdir of the run it held is left in the compute root.
    """
    if sys.platform == "win32" and process.pid is not None:
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(process.pid)],
            capture_output=True,
            check=False,  # the worker may have ended already
        )
    process.terminate()  # on Windows, a worker taskkill could not end


#: Seconds the pool loop waits for a release to finish before it looks at the workers.
_WORKER_CHECK_SECONDS = 2.0


def _a_worker_died(executor: ProcessPoolExecutor) -> bool:
    """
    Say whether a pool worker has exited, which it does only if it was killed.

    The pool reports a worker killed outright (SIGKILL, as the out-of-memory
    killer sends) by itself, but not always at once. On Python 3.14 it starts
    the second worker after waking the thread that watches the workers, which
    may already have made its list. If that worker is the one killed, the pool
    learns of it only when another release finishes, which can be hours later
    . Workers stay alive until the loop in :func:`_run_in_pool` ends, so
    one that is not alive has died.
    """
    return any(not process.is_alive() for process in list(executor._processes.values()))


def _run_in_pool(
    project: Project,
    release_ids: list[str],
    *,
    compute_root: Path,
    execution: ExecutionConfig,
    skip_existing: bool,
) -> bool:
    """
    Run *release_ids* in ``execution.cpus`` worker processes, one release in each at a time, and return whether the run was stopped.

    Only as many releases are given to the pool as there are workers, so a
    release given to it is a release in progress. If a worker dies without
    Python's say (SIGKILL, as the out-of-memory killer sends), the pool cannot say which
    release it held, and it cannot be used again: the run stops with
    :class:`~runtraj.exceptions.WorkerDiedError`, naming every release in progress.
    """
    total = len(release_ids)
    _check_workers_can_start(execution.cpus)
    executor = ProcessPoolExecutor(
        execution.cpus,
        initializer=_init_pool_worker,
        initargs=(
            str(project.directory),
            str(project.output.directory),
            str(compute_root),
            execution,
            skip_existing,
            project._taken_rows,
        ),
    )
    waiting = enumerate(release_ids)
    running: dict[Future[tuple[int, list[str]]], int] = {}  # each one's index
    done = 0
    with stop_once((signal.SIGTERM,)):
        try:
            while True:
                while len(running) < execution.cpus:
                    item = next(waiting, None)
                    if item is None:
                        break
                    running[executor.submit(_pool_run, item)] = item[0]
                if not running:
                    break
                finished, _ = wait(
                    running, timeout=_WORKER_CHECK_SECONDS, return_when=FIRST_COMPLETED
                )
                if not finished:
                    if _a_worker_died(executor):
                        raise BrokenProcessPool("a worker process died")
                    continue
                for future in finished:
                    idx, problems = future.result()
                    del running[future]
                    done += 1
                    rid = release_ids[idx]
                    _log_progress(rid, problems, done, total)
            # Normal completion: let the workers exit on their own.
            executor.shutdown()
            return False
        except KeyboardInterrupt:
            # Preempted or Ctrl-C: SIGTERM the workers, which end their runs
            # and exit; what finished is written.
            logger.info(
                "stopped after %d of %d releases; the rest did not run", done, total
            )
            _stop_workers(executor)
            return True
        except BrokenProcessPool as error:
            # A release that finished in the same moment is not lost.
            lost = [
                release_ids[idx]
                for future, idx in running.items()
                if not future.done() or future.exception() is not None
            ]
            _stop_workers(executor)
            raise WorkerDiedError(
                f"A worker process died after {done} of {total} releases finished, "
                f"most likely killed for using too much memory. These were in progress, "
                f"and the pool cannot say which one it held: {', '.join(lost)}. "
                "The run stopped. What finished is kept; run it again to continue "
                "with what is missing, with fewer cpus or more memory per task if "
                "workers keep dying."
            ) from error
        except BaseException:
            # A requeued Slurm task exits here (SystemExit), or a worker's
            # own error re-raised by result(): the workers must not outlive
            # the run, and the error reaches the caller.
            _stop_workers(executor)
            raise


def run_releases(
    project: Project,
    release_ids: list[str],
    *,
    compute_root: Path,
    execution: ExecutionConfig | None = None,
    skip_existing: bool = True,
) -> bool:
    """
    Run a list of releases, in this process or in a process pool, and return whether the run was stopped.

    Pool workers open the project again from its
    directory, with the same output directory. Ctrl-C, or a SIGTERM such as Slurm preemption or a stopped
    pod, stops the batch: the transport model runs in progress are ended, the workers exit, and this logs
    how many releases had finished and returns True. What finished is in the output directory, with a failure
    record for each simulation that failed; a run that was cut off leaves only its log line, so it is
    ``interrupted`` in :meth:`runtraj.Project.status`.

    An error that escapes a release's own handling (:func:`~runtraj.execution.worker.run_release` records a failure
    for one and goes on; this is anything outside that, such as a shared resource that stops
    answering) stops the batch too: the pool is terminated and the error raised to the caller.

    Parameters
    ----------
    project : Project
        Project the releases belong to.
    release_ids : list of str
        Releases to run.
    compute_root : Path
        Directory the workdirs are made in, a new one for each run, as
        :func:`~runtraj.execution.runner.resolve_compute_root` returns it.
    execution : ExecutionConfig, optional
        Execution settings: ``cpus`` is the number of worker processes (1
        runs in this process), and ``timeout`` and ``keep_workdir`` apply
        to each run. Defaults to the project's.
    skip_existing : bool, default True
        Keep particles and stage files that already exist.

    Returns
    -------
    bool
        Whether the run was stopped before every release was run. Without
        ``skip_existing`` the results the stopped run did not reach are
        still the old ones, which the status counts as complete.
    """
    if not release_ids:
        return False
    execution = execution if execution is not None else project.config.execution
    total = len(release_ids)

    if execution.cpus <= 1:
        with stop_once((signal.SIGTERM,)):
            for i, release_id in enumerate(release_ids, 1):
                try:
                    problems = run_release(
                        project,
                        release_id,
                        compute_root=compute_root,
                        execution=execution,
                        skip_existing=skip_existing,
                    )
                except KeyboardInterrupt:
                    logger.info("stopped at %s; the rest did not run", release_id)
                    return True
                _log_progress(release_id, problems, i, total)
        return False

    return _run_in_pool(
        project,
        release_ids,
        compute_root=compute_root,
        execution=execution,
        skip_existing=skip_existing,
    )


__all__ = ["run_releases"]

"""
Starting a transport model's program so that it never outlives the process that started it.

A model runs in a session of its own (:func:`own_group`), so that a Ctrl-C
meant for runtraj does not reach it half way; runtraj then stops it itself
(:func:`terminate`), and a watchdog ends it when the process that started it
dies outright (:func:`ended_if_this_process_dies`). :func:`run_program`
does all three for a program that writes its output to a log; HYSPLIT and
FLEXPART both start theirs with it.
"""

from __future__ import annotations

import logging
import os
import signal
import subprocess
import sys
import threading
from collections.abc import Callable, Generator, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


def own_group() -> dict[str, Any]:
    """Return the ``Popen`` arguments that start a transport model in a session of its own (a new process group on Windows)."""
    if sys.platform == "win32":
        return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
    return {"start_new_session": True}


#: The watchdog of a transport model's run on POSIX: it reads the process group to
#: kill, then waits for its standard input to close, which happens when the
#: process that started it ends however it ends, and kills the group. ``kill
#: -9 -PGID`` is the form both bash and dash read as a group.
_WATCHDOG = 'read group && read line; kill -9 -"$group" 2>/dev/null'


def run_program(
    args: list[str],
    *,
    cwd: Path,
    log_path: Path,
    timeout: int | None = None,
    env: dict[str, str] | None = None,
    **popen_kwargs: Any,
) -> int:
    """
    Run a transport model's program in *cwd*, writing its output to *log_path*, and return its exit status.

    The program runs in a session of its own (:func:`own_group`) with the
    watchdog of :func:`ended_if_this_process_dies`, and *popen_kwargs* go
    to ``subprocess.Popen``. If it runs longer than *timeout* seconds, or this
    process is interrupted while it waits (``KeyboardInterrupt`` or
    ``SystemExit``), it is stopped (:func:`terminate`) and the exception is
    raised: ``subprocess.TimeoutExpired`` for the timeout. No signal reached
    a program in a session of its own, so it would otherwise run on, unseen.
    A Ctrl-C or SIGTERM that comes while the program starts waits until it
    has (:func:`_stops_held`).
    """
    with (
        log_path.open("w", encoding="utf-8") as handle,
        ended_if_this_process_dies() as watch,
        _stops_held() as release,
        subprocess.Popen(
            args,
            cwd=cwd,
            stdout=handle,
            stderr=subprocess.STDOUT,
            env=env,
            **own_group(),
            **popen_kwargs,
        ) as proc,
    ):
        watch(proc)
        try:
            release()
            return proc.wait(timeout=timeout)
        except BaseException:
            terminate(proc)
            raise


@contextmanager
def stop_once(
    signals: tuple[int, ...] = (signal.SIGINT, signal.SIGTERM),
) -> Iterator[None]:
    """
    Turn the first of *signals* into ``KeyboardInterrupt`` inside the block, and ignore any after it.

    Slurm, PBS and Kubernetes stop a task with SIGTERM, which ends Python at
    once and skips the ``finally`` blocks that stop the transport model runs
    and remove a download's partial file; this makes it raise instead. A
    second signal while that cleanup runs would raise again and could skip
    it, so after the first the rest stay ignored, through the exit.

    A signal that already has a handler of the caller's (a Python function
    other than Python's own Ctrl-C one) keeps it: the outermost block is in
    charge. Handlers can be set only from the main thread; elsewhere this
    does nothing.
    """
    if threading.current_thread() is not threading.main_thread():
        yield
        return

    stopped = False
    previous: dict[int, Any] = {}

    def stop(signum: int, frame: object) -> None:
        nonlocal stopped
        stopped = True
        for sig in previous:
            signal.signal(sig, signal.SIG_IGN)
        raise KeyboardInterrupt

    for sig in signals:
        handler = signal.getsignal(sig)
        if not callable(handler) or handler is signal.default_int_handler:
            previous[sig] = signal.signal(sig, stop)
    try:
        yield
    finally:
        if not stopped:
            for sig, handler in previous.items():
                signal.signal(sig, handler)


@contextmanager
def _stops_held() -> Generator[Callable[[], None]]:
    """
    Hold SIGINT and SIGTERM until the yielded call, which raises them where it is made.

    A stop that lands between a model's start and the ``try`` that stops it
    would end this process and leave the model running on in its own
    session, so :func:`run_program` holds them while it starts the model and
    releases them inside that ``try``. Handlers can only be set from the
    main thread, so in any other thread this holds nothing.
    """
    held: list[int] = []
    previous = {}
    if threading.current_thread() is threading.main_thread():
        # A handler set outside Python (getsignal gives None) cannot be put back.
        previous = {
            sig: signal.signal(sig, lambda signum, frame: held.append(signum))
            for sig in (signal.SIGINT, signal.SIGTERM)
            if signal.getsignal(sig) is not None
        }

    def release() -> None:
        while previous:
            signal.signal(*previous.popitem())
        while held:
            signal.raise_signal(held.pop(0))  # its handler runs here

    try:
        yield release
    finally:
        release()


def read_log(path: Path) -> str:
    """Return the log at *path*, or an empty string when the program wrote none."""
    return path.read_text(encoding="utf-8", errors="replace") if path.exists() else ""


@contextmanager
def ended_if_this_process_dies() -> Iterator[Callable[[subprocess.Popen[Any]], None]]:
    """
    Yield a call that makes a transport model end if this process dies while the block runs, even when it is killed outright.

    A worker the out-of-memory killer or ``kill -9`` ends runs no
    ``finally`` block, and the model, in a session of its own
    (:func:`own_group`), would run on. Call the yielded function with the
    model's process as soon as it starts. On POSIX a watchdog shell,
    started before the model and in a session of its own, is sent the
    model's process group, then reads a pipe from this process, which the
    system closes when this process dies; it then kills the group. On
    Windows the model is put in a job object that ends it when the job's
    one handle, held here, closes. A process killed between the model's
    start and the call still leaves it running. Where neither can be set
    up, the model runs without it, with a warning.
    """
    if sys.platform == "win32":
        jobs: list[int] = []

        def join_job(proc: subprocess.Popen[Any]) -> None:
            job = _job_that_ends(proc.pid)
            if job is not None:
                jobs.append(job)

        try:
            yield join_job
        finally:
            for job in jobs:
                _close_handle(job)  # the model has ended, or is ended now
        return
    try:
        watchdog = subprocess.Popen(
            ["/bin/sh", "-c", _WATCHDOG],
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,  # so Ctrl-C to this process leaves it
        )
    except OSError as e:
        logger.warning("The transport model runs without a watchdog: %s", e)
        yield lambda proc: None
        return
    pipe = watchdog.stdin
    assert pipe is not None

    def tell_watchdog(proc: subprocess.Popen[Any]) -> None:
        try:
            pipe.write(f"{proc.pid}\n".encode())
            pipe.flush()
        except OSError as e:  # the watchdog has ended
            logger.warning("The transport model runs without a watchdog: %s", e)

    try:
        yield tell_watchdog
    finally:
        watchdog.kill()  # before its pipe closes, so it kills nothing
        watchdog.wait()
        pipe.close()


if sys.platform == "win32":  # Windows' job objects, through ctypes
    #: The limit that ends a job's processes when its last handle closes (``JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE``).
    _KILL_ON_JOB_CLOSE = 0x2000
    #: The class of ``SetInformationJobObject`` the limit is in (``JobObjectExtendedLimitInformation``).
    _EXTENDED_LIMITS = 9
    #: The access to a process that putting it in a job needs (``PROCESS_SET_QUOTA | PROCESS_TERMINATE``).
    _JOIN_ACCESS = 0x0101

    def _job_that_ends(pid: int) -> int | None:
        """
        Put the Windows process *pid* in a new job object that ends it when the job closes; return the job's handle.

        The job closes when its last handle does, and its one handle is held by
        this process, so the system ends *pid* when this process ends, however
        it ends. Returns ``None`` where the job cannot be made.
        """
        import ctypes
        from ctypes import wintypes

        class BasicLimits(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", ctypes.c_int64),
                ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", wintypes.DWORD),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", wintypes.DWORD),
                ("SchedulingClass", wintypes.DWORD),
            ]

        class ExtendedLimits(ctypes.Structure):
            _fields_ = [
                ("BasicLimitInformation", BasicLimits),
                ("IoInfo", ctypes.c_uint64 * 6),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateJobObjectW.restype = wintypes.HANDLE
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.SetInformationJobObject.argtypes = [
            wintypes.HANDLE,
            ctypes.c_int,
            ctypes.c_void_p,
            wintypes.DWORD,
        ]
        kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        job = kernel32.CreateJobObjectW(None, None)
        if not job:
            logger.warning(
                "The transport model runs outside a job object: %s",
                ctypes.WinError(ctypes.get_last_error()),
            )
            return None
        limits = ExtendedLimits()
        limits.BasicLimitInformation.LimitFlags = _KILL_ON_JOB_CLOSE
        process = kernel32.OpenProcess(_JOIN_ACCESS, False, pid)
        joined = (
            process
            and kernel32.SetInformationJobObject(
                job, _EXTENDED_LIMITS, ctypes.byref(limits), ctypes.sizeof(limits)
            )
            and kernel32.AssignProcessToJobObject(job, process)
        )
        error = ctypes.get_last_error()
        if process:
            kernel32.CloseHandle(process)
        if not joined:
            kernel32.CloseHandle(job)
            logger.warning(
                "The transport model runs outside a job object: %s",
                ctypes.WinError(error),
            )
            return None
        return job

    def _close_handle(handle: int) -> None:
        """Close a Windows handle."""
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle(handle)


def terminate(proc: subprocess.Popen[Any]) -> None:
    """Stop a transport model's process (its group, on POSIX) with SIGTERM, then SIGKILL if it does not exit."""
    try:
        _signal_group(proc, hard=False)
    except ProcessLookupError:
        return
    try:
        proc.wait(timeout=3)
        return
    except subprocess.TimeoutExpired:
        pass
    try:
        _signal_group(proc, hard=True)
    except ProcessLookupError:
        return
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.wait()


def _signal_group(proc: subprocess.Popen[Any], *, hard: bool) -> None:
    """
    Send SIGKILL (*hard*) or SIGTERM to *proc*'s process group.

    Windows has no process group to signal: ``terminate`` and ``kill`` end
    the process alone, which is all HYSPLIT is: it starts no other.
    """
    if sys.platform == "win32":
        try:
            if hard:
                proc.kill()
            else:
                proc.terminate()
        except OSError as e:  # the process has already ended
            raise ProcessLookupError from e
        return
    os.killpg(proc.pid, signal.SIGKILL if hard else signal.SIGTERM)

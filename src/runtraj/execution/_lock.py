"""
A lock on a file of a project's inputs, on a folder or in a bucket.

:func:`lock` (importable from :mod:`runtraj.execution.inputs`) is held by a
program that changes an input file where it is, as each hour's pod of a
schedule does to ``releases.csv``, and by the tasks of a Kubernetes Job
while one gets the met files.
"""

from __future__ import annotations

import contextlib
import logging
import os
import socket
import threading
import time
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime

import fsspec

logger = logging.getLogger(__name__)

#: Seconds a lock may stay the same before a program waiting for it takes it over.
LOCK_STALE_SECONDS = 300
#: Seconds between a waiting program's looks at a lock.
LOCK_POLL_SECONDS = 2
#: Seconds between a holder's rewrites of its lock, which keep it from
#: looking stale while the holder works for longer than :data:`LOCK_STALE_SECONDS`.
LOCK_REFRESH_SECONDS = 60
#: Times in a row a program tries again when the system refuses it the lock file,
#: and the seconds between tries. Windows refuses to remove a file another program
#: has open, and to open one that is being removed; both pass within moments.
LOCK_BUSY_TRIES = 10
LOCK_BUSY_WAIT_SECONDS = 0.05


@contextlib.contextmanager
def lock(url: str, name: str) -> Iterator[None]:
    """
    Hold a lock on the file *name* at *url* while the ``with`` block runs.

    Hold it around reading a file, changing it and writing it back, so a
    second program doing the same waits for the first instead of writing
    over its change. Each hour's pod of a schedule holds it on
    ``releases.csv`` while it copies the file
    (:func:`~runtraj.execution.inputs.get`), adds its hours, and copies it
    back (:func:`~runtraj.execution.inputs.put`).

    The lock is a small file ``.<name>.lock`` next to *name*, made only if
    it is not there (``open(..., "x")``: ``If-None-Match`` on S3,
    ``ifGenerationMatch=0`` on Google Cloud Storage, ``O_EXCL`` on a
    folder), and deleted at the end of the block. It says which host and
    process holds it. While the block runs, the holder rewrites it every
    :data:`LOCK_REFRESH_SECONDS`, so a long hold (a pod downloading the met)
    still looks alive. A program that finds it waits, and takes it over if
    it has not changed for :data:`LOCK_STALE_SECONDS` by its own clock, so
    a holder that crashed does not stop every later one.

    Parameters
    ----------
    url : str
        Where the project's inputs are: a URL, or a folder.
    name : str
        The file to lock, relative to the project folder.

    Raises
    ------
    OSError
        If the lock cannot be made or read, such as a refused connection or
        expired credentials.

    Notes
    -----
    A store that ignores ``If-None-Match`` (some older S3-compatible ones)
    lets two programs make the lock at once, so it does not protect there.
    A holder that stops rewriting its lock for :data:`LOCK_STALE_SECONDS`
    (a process paused that long) can be taken over; it then logs a warning
    when it finishes.

    Examples
    --------
    >>> import fsspec
    >>> fs = fsspec.filesystem("memory")
    >>> with lock("memory://lock-example/project", "releases.csv"):
    ...     fs.exists("/lock-example/project/.releases.csv.lock")
    True
    >>> fs.exists("/lock-example/project/.releases.csv.lock")
    False
    """
    fs, root = fsspec.core.url_to_fs(url)
    path = f"{root.rstrip('/')}/.{name}.lock"
    stamp = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    token = f"{socket.gethostname()} pid {os.getpid()} since {stamp} {uuid.uuid4().hex}"
    try:
        _acquire(fs, path, token)
    except Exception as error:
        raise OSError(f"cannot lock {name} at {url}: {error}") from error
    held = _KeepAlive(fs, path, token)
    held.start()
    try:
        yield
    finally:
        held.stop()
        try:
            if not _release(fs, path, held.token):
                logger.warning(
                    "%s was taken over while this program held it, so another "
                    "may have written %s at the same time.",
                    path,
                    name,
                )
        except Exception:
            # What the block wrote is written; a lock left behind is taken over later.
            logger.warning(
                "Could not remove %s; it is taken over after %d s.",
                path,
                LOCK_STALE_SECONDS,
                exc_info=True,
            )


class _KeepAlive(threading.Thread):
    """
    Rewrite a held lock every :data:`LOCK_REFRESH_SECONDS`, so waiters see it change.

    Each rewrite holds a new token (the first with a count after it);
    :attr:`token` is the latest, which the holder removes at the end. It
    stops when the lock no longer holds its token, which means another
    program took it over.
    """

    def __init__(self, fs: fsspec.AbstractFileSystem, path: str, token: str) -> None:
        super().__init__(name=f"keep {path}", daemon=True)
        self.fs, self.path, self.base, self.token = fs, path, token, token
        self._done = threading.Event()
        self._turn = threading.Lock()

    def run(self) -> None:
        """Rewrite the lock until :meth:`stop`, or until it was taken over."""
        count = 0
        while not self._done.wait(LOCK_REFRESH_SECONDS):
            count += 1
            with self._turn:
                if self._done.is_set():
                    return
                try:
                    if self.fs.read_text(self.path, encoding="utf-8") != self.token:
                        return  # taken over; the holder warns when it finishes
                    token = f"{self.base} refresh {count}"
                    self.fs.pipe_file(self.path, token.encode())
                    self.token = token
                except Exception:
                    # A missed rewrite is retried at the next; waiters take
                    # over only after LOCK_STALE_SECONDS without one.
                    logger.debug("Could not rewrite %s", self.path, exc_info=True)

    def stop(self) -> None:
        """Stop rewriting, and wait for a rewrite under way to end."""
        self._done.set()
        with self._turn:
            pass


def _acquire(fs: fsspec.AbstractFileSystem, path: str, token: str) -> None:
    """
    Make the lock file *path* holding *token*, waiting while another holds it.

    A lock is stale when it reads the same for :data:`LOCK_STALE_SECONDS` on
    this program's own clock (``time.monotonic``), so no two clocks have to
    agree; a stale lock is removed and made again. A ``PermissionError`` is
    tried again up to :data:`LOCK_BUSY_TRIES` times in a row, because Windows
    raises it for a lock file that is being removed.
    """
    fs.makedirs(path.rpartition("/")[0], exist_ok=True)
    seen, since, refused = None, 0.0, 0
    while True:
        try:
            try:
                with fs.open(path, "x") as file:
                    file.write(token)
                return
            except FileExistsError:
                pass
            try:
                held = fs.read_text(path, encoding="utf-8")
            except FileNotFoundError:
                continue  # released while we looked: try again
        except PermissionError:
            # Windows refuses a file that is being removed; a few tries in a
            # row pass, and a refusal that lasts is a real one.
            refused += 1
            if refused >= LOCK_BUSY_TRIES:
                raise
            time.sleep(LOCK_BUSY_WAIT_SECONDS)
            continue
        refused = 0
        if held != seen:
            logger.info("Waiting for %s, held by %s", path, held)
            seen, since = held, time.monotonic()
        elif time.monotonic() - since >= LOCK_STALE_SECONDS:
            logger.warning(
                "Taking over %s, the same for %d s: %s", path, LOCK_STALE_SECONDS, held
            )
            _release(fs, path, held)
            seen = None
            continue
        time.sleep(LOCK_POLL_SECONDS)


def _release(fs: fsspec.AbstractFileSystem, path: str, token: str | bytes) -> bool:
    """
    Remove the lock file *path* if it still holds *token*; return whether it did.

    Reading first keeps a program from removing a lock another has taken
    over since. Windows refuses to remove a file while a waiting program has
    it open to read, so a refusal is tried again a few times
    (:data:`LOCK_BUSY_TRIES`) before it is raised.
    """
    try:
        if fs.read_text(path, encoding="utf-8") != token:
            return False
        for attempt in range(LOCK_BUSY_TRIES):
            try:
                fs.rm_file(path)
                break
            except PermissionError:
                if attempt == LOCK_BUSY_TRIES - 1:
                    raise
                time.sleep(LOCK_BUSY_WAIT_SECONDS)
    except FileNotFoundError:
        return False
    return True

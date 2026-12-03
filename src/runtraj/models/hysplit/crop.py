"""
Crop HYSPLIT met files to a box and the lowest levels, once, where every run finds them.

:class:`~runtraj.models.hysplit.Met` crops a local met's files with
:func:`crop_files` before a run reads them, into its
:attr:`~runtraj.models.hysplit.Met.crop_dir`. Crops are made once, written
whole or not at all, and found again by the time steps their header holds.
"""

from __future__ import annotations

import contextlib
import hashlib
import logging
from pathlib import Path

from runtraj._paths import atomic_path

logger = logging.getLogger(__name__)


def crop_files(
    files: list[Path],
    crop_dir: Path,
    *,
    bbox: tuple[float, float, float, float],
    levels: list[int] | None,
    directory: Path,
) -> list[Path]:
    """
    Crop local *files* into *crop_dir*, reusing crops that already exist, and return the crops.

    *bbox* is ``(west, south, east, north)`` and *levels* the indices of the
    levels kept, ``None`` for all; *directory* is the met folder the files
    are in. A file already in *crop_dir* is a crop and is kept as it is.
    A crop of another file is named as its source (:func:`_crop_name`),
    and is reused only
    when its header says it holds the source's time steps
    (:func:`_holds_as`): a crop with that name that holds fewer, or
    cannot be read, is made again. Each crop is written to a temporary
    name and then renamed, so a worker never reads a half-written file.
    Two workers cropping the same file at once both finish, and the
    first crop is kept: the second worker reads it, since on Windows a
    rename onto a crop that a run has open fails. A crop that holds
    fewer time steps is replaced. When the replace is refused, as on
    Windows while a run reads the short crop, the new crop is kept
    beside it under a hidden name (:func:`_spare`) that catalogs skip,
    and is read in its place by every run that needs the hours it
    lacks.
    """
    from arlmet import extract_subset

    crop_dir.mkdir(parents=True, exist_ok=True)
    inside = crop_dir.resolve()

    def crop(src: Path, path: Path, replace: bool) -> None:
        with atomic_path(path, replace=replace) as tmp:
            extract_subset(src, tmp, bbox=bbox, levels=levels)

    subsetted: list[Path] = []
    for src in files:
        if src.resolve().is_relative_to(inside):
            subsetted.append(src)
            continue
        cache_path = crop_dir / _crop_name(src, directory)
        if not _holds_as(cache_path, src):
            spare = _spare(cache_path, src) if cache_path.exists() else None
            if spare is not None and _holds_as(spare, src):
                subsetted.append(spare)  # made when the short crop was open
                continue
            logger.info("Subsetting %s → %s", src.name, cache_path)
            try:
                try:
                    # A crop no worker has made yet is written once.
                    crop(src, cache_path, replace=cache_path.exists())
                except FileExistsError:
                    # Another worker's crop landed first; it is used
                    # unless it holds fewer time steps than the source.
                    if not _holds_as(cache_path, src):
                        crop(src, cache_path, replace=True)
            except PermissionError:
                # Windows refuses a rename onto a crop a run has open.
                cache_path = _spare(cache_path, src)
                # A spare another worker made holds the same time steps.
                with contextlib.suppress(FileExistsError):
                    crop(src, cache_path, replace=False)
        subsetted.append(cache_path)
    return subsetted


def _crop_name(src: Path, directory: Path) -> str:
    """
    Return the name of *src*'s crop: its own name, with a short hash of its folder when that is not *directory*.

    Files in different folders can share a name (one ``wrfout_d02.arl``
    per day), and their crops must not. A crop is found by the times its
    header holds, not by its name.
    """
    if src.parent == directory:
        return src.name
    folder = hashlib.sha256(str(src.parent).encode("utf-8")).hexdigest()
    return f"{src.name}.{folder[:8]}"


def _holds_as(crop: Path, source: Path) -> bool:
    """
    Whether the ARL file *crop* holds the time steps *source* holds, whole.

    Each is known by its first two index records (:func:`arlmet.probe`). A
    missing or unreadable *crop* holds nothing.
    """
    from arlmet import ARLFormatError, probe

    try:
        made, wanted = probe(crop), probe(source)
    except (ARLFormatError, EOFError, OSError, ValueError):
        return False
    return made.whole and (made.first, made.step, made.n_steps) == (
        wanted.first,
        wanted.step,
        wanted.n_steps,
    )


def _spare(crop: Path, source: Path) -> Path:
    """
    Return where a crop of *source* goes when its short *crop* cannot be replaced.

    It is beside *crop*, hidden by a leading dot so that catalogs skip it,
    and named by the number of time steps *source* holds, so one name always
    holds the same time steps.
    """
    from arlmet import probe

    return crop.with_name(f".{crop.name}.{probe(source).n_steps}")

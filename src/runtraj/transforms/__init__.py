"""
Particle transforms: how much each particle row counts, written to its ``weight`` column.

A column measurement counts each particle by its averaging kernel and its
share of the column's air, and a species lost on the way counts each row
by the fraction that survives to the release. A transform multiplies the
particles' ``weight`` column by that factor; a table without the column
starts from 1. A stage multiplies what it makes from a row by the row's
weight (PYSTILT's footprint stage multiplies ``flux_sensitivity``).

The built-ins are pydantic models whose fields are their keys, listed in
a stage's settings in ``config.yaml`` (here PYSTILT's footprint stage)::

    transforms:
      - kind: averaging_kernel
        levels: [0, 500, 1000]
        values: [1.0, 0.9, 0.7]
      - kind: pressure_weighting

An averaging kernel that differs per release (every satellite sounding has
its own) comes from a table in the project instead::

      - kind: averaging_kernel
        table: kernels

Transforms run in list order. Each returns a new table and leaves its
input unchanged, so you can also apply them to particles you have read::

    particles = apply_transforms(particles, [FirstOrderLifetime(lifetime_hours=24)])

Each built-in transform is a module: :mod:`~runtraj.transforms.averaging_kernel`,
:mod:`~runtraj.transforms.pressure_weighting`,
:mod:`~runtraj.transforms.lifetime`, :mod:`~runtraj.transforms.deposition`, and
:mod:`~runtraj.transforms.oxidation`. The functions they are built on are
public so your own transforms can use them: :func:`particle_pwf` and
:func:`ak_weights`, the column weighting of Wu et al. (2018, *Geosci.
Model Dev.* 11, 4843); :func:`survival`, the fraction of a tracer that
reaches the release for any loss rate; :func:`dry_deposition_survival`,
that fraction for a depositing tracer; and :func:`weigh`, which multiplies
the weight. This module also loads transforms from a config and applies
them.

A transform of your own is any object with
``apply(particles, release=None, directory=None) -> DataFrame``: the
particle table, the release the particles were released from, and the
directory a relative file name in its settings starts from (the
project's). It changes how much a row counts through ``weight``
(:func:`weigh`), and may add columns. A config names it by ``class``, its
import path (``- class: mypkg.transforms.MyTransform``, where a built-in
has a ``kind``), and the class must be a pydantic model so its settings
can be written back.

Two optional parts let a stage check a project before it runs: a
``check(releases, directory)`` method that returns what is wrong with the
transform's inputs for those release ids, as ``(check, release id or
None, message)`` tuples, and ``reads_zsfc = True`` for a transform that
reads ``terrain_height`` for a release above sea level.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any, get_args

import pandas as pd
from pydantic import Field, TypeAdapter

from runtraj._plugins import import_class
from runtraj.transforms._common import WEIGHT, release_coordinate, weigh
from runtraj.transforms.averaging_kernel import (
    AveragingKernel,
    ak_weights,
    averaging_kernel_table,
)
from runtraj.transforms.deposition import DryDeposition, dry_deposition_survival
from runtraj.transforms.lifetime import FirstOrderLifetime, survival
from runtraj.transforms.oxidation import Oxidation
from runtraj.transforms.pressure_weighting import PressureWeighting, particle_pwf

if TYPE_CHECKING:
    from runtraj.releases import Release

BuiltinTransform = Annotated[
    AveragingKernel
    | PressureWeighting
    | FirstOrderLifetime
    | DryDeposition
    | Oxidation,
    Field(discriminator="kind"),
]
_BUILTIN_ADAPTER: TypeAdapter[Any] = TypeAdapter(BuiltinTransform)
_BUILTINS = get_args(get_args(BuiltinTransform)[0])


# -- loading and dumping ------------------------------------------------------------


def transform_kind(transform: Any) -> str:
    """Return the name that declares a transform in a config: a built-in's ``kind``, else its import path (``class``)."""
    if isinstance(transform, _BUILTINS):
        return transform.kind
    cls = type(transform)
    return f"{cls.__module__}.{cls.__qualname__}"


def load_transform(spec: Any) -> Any:
    """
    Return the transform for one config entry.

    ``spec`` is either a transform already (any object with ``apply``) or a
    mapping with a ``kind`` (a built-in's name) or a ``class`` (the import
    path of a pydantic model class, validated from the remaining keys).
    Only a pydantic model can be written back to ``config.yaml``.

    Raises
    ------
    MissingClassError
        If ``class`` names a class that cannot be imported on this machine
        (an ``ImportError``).
    """
    if hasattr(spec, "apply"):
        return spec
    if not isinstance(spec, dict):
        raise TypeError(
            f"Transform entries must be mappings with a 'kind' or a 'class', or "
            f"objects with apply(); got {type(spec).__name__}."
        )
    path = spec.get("class")
    if path is None:
        if not isinstance(spec.get("kind"), str):
            raise ValueError(
                "Transform entries require a string 'kind' (a built-in) or "
                "'class' (the import path of your own)."
            )
        return _BUILTIN_ADAPTER.validate_python(spec)

    cls = import_class(path)
    if not callable(getattr(cls, "apply", None)):
        raise TypeError(f"{path} does not define an apply() method.")
    if not hasattr(cls, "model_validate"):
        raise TypeError(
            f"{path} is not a pydantic model. A transform named in a config "
            "must be one so its settings can be written back."
        )
    return cls.model_validate({k: v for k, v in spec.items() if k != "class"})


def dump_transform(transform: Any) -> dict[str, Any]:
    """
    Return the config mapping for one transform, the inverse of :func:`load_transform`.

    A built-in is written with its ``kind``, any other transform with its
    import path as ``class``. A mapping is returned as it is: a result read
    from a file keeps a transform it cannot import that way.
    """
    if isinstance(transform, dict):
        return dict(transform)
    if hasattr(transform, "model_dump"):
        data = dict(transform.model_dump(mode="json", exclude_none=True))
    else:
        raise TypeError(
            f"{type(transform).__qualname__} cannot be written to config: transforms "
            "declared in config.yaml must be pydantic models."
        )
    if isinstance(transform, _BUILTINS):
        data.pop("kind", None)
        return {"kind": transform.kind, **data}
    return {"class": transform_kind(transform), **data}


def apply_transforms(
    particles: pd.DataFrame,
    transforms: Sequence[Any],
    release: Release | None = None,
    directory: str | Path | None = None,
) -> pd.DataFrame:
    """
    Apply *transforms* in order, each with the release and the directory.

    Returns ``particles`` itself when there are none.
    """
    for transform in transforms:
        particles = transform.apply(particles, release, directory)
    return particles


__all__ = [
    "WEIGHT",
    "AveragingKernel",
    "DryDeposition",
    "FirstOrderLifetime",
    "Oxidation",
    "PressureWeighting",
    "ak_weights",
    "apply_transforms",
    "averaging_kernel_table",
    "dry_deposition_survival",
    "dump_transform",
    "load_transform",
    "particle_pwf",
    "release_coordinate",
    "survival",
    "transform_kind",
    "weigh",
]

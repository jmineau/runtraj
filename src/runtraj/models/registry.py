"""The transport models runtraj supports, and how a model is found by name."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from runtraj._plugins import import_class
from runtraj.models.base import (
    RESERVED_SETTINGS,
    MetConfig,
    TransportConfig,
    TransportModel,
)


def _hysplit() -> TransportModel:
    """Return HYSPLIT, importing its package only when it is asked for."""
    from runtraj.models.hysplit import HysplitModel

    return HysplitModel()


def _flexpart() -> TransportModel:
    """Return FLEXPART, importing its package only when it is asked for."""
    from runtraj.models.flexpart import FlexpartModel

    return FlexpartModel()


#: The transport models runtraj supports, by the name of their block under
#: ``models:`` in ``config.yaml``: ``hysplit``, and ``flexpart``, which runs
#: a FLEXPART 11 checkout you built. Any other model is named
#: by its import path instead, the ``class`` of its block.
MODELS: dict[str, Callable[[], TransportModel]] = {
    "hysplit": _hysplit,
    "flexpart": _flexpart,
}


def class_problem(cls: object) -> str | None:
    """Return why *cls* is not a transport model class, or None: the one place its rules are written, for :func:`get_model` and ``check_model``."""
    if not (isinstance(cls, type) and issubclass(cls, TransportModel)):
        return "its class must subclass runtraj.models.TransportModel"
    missing = [
        member
        for member in ("name", "config_class", "met_config_class")
        if not hasattr(cls, member)
    ] + sorted(cls.__abstractmethods__)
    if missing:
        return f"it has no {', '.join(missing)}"
    model: Any = cls  # its class attributes are generic, which the type checker hides on the class
    config_class, met_class = model.config_class, model.met_config_class
    if not (
        isinstance(config_class, type) and issubclass(config_class, TransportConfig)
    ):
        return "its config_class must subclass runtraj.models.TransportConfig"
    if not (isinstance(met_class, type) and issubclass(met_class, MetConfig)):
        return "its met_config_class must subclass runtraj.models.MetConfig"
    reserved = sorted(RESERVED_SETTINGS & set(config_class.model_fields))
    if reserved:
        return (
            f"its config_class may not have a field named {reserved}: runtraj "
            "records or reads those keys beside the model's settings"
        )
    return None


def get_model(name: str) -> TransportModel:
    """
    Return the transport model *name* names.

    *name* is a model runtraj supports (:data:`MODELS`, such as ``hysplit``) or the
    import path of a model class, such as ``emulator.runtraj.EmulatorModel``,
    which is imported and made with no arguments. A model in a package of
    its own needs no registration, so every process that opens the project
    finds it.

    Raises
    ------
    ValueError
        If *name* is not a model runtraj supports and not an import path, or the
        class at the import path does not subclass :class:`TransportModel`
        or lacks one of its required members, or its ``config_class`` or
        ``met_config_class`` has the wrong base, or its config has a field
        named in :data:`~runtraj.models.RESERVED_SETTINGS`.
    MissingClassError
        If *name* is an import path that cannot be imported on this machine
        (an :class:`ImportError`).
    """
    if "." in name:
        cls = import_class(name)
        problem = class_problem(cls)
        if problem:
            raise ValueError(f"{name} is not a transport model: {problem}.")
        return cls()
    factory = MODELS.get(name)
    if factory is None:
        raise ValueError(
            f"Unknown transport model {name!r}. The models runtraj supports are "
            f"{sorted(MODELS)}; another is named by its import path, such as "
            "mypkg.models.MyModel."
        )
    return factory()

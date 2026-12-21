"""
A variant, resolved: what its simulations run with, and the hashes that find its results.

:meth:`runtraj.config.ProjectConfig.resolve` makes one :class:`Variant` per
variant ``config.yaml`` declares. Which weather its met is, and the build of
its transport model, are read when first needed, so a project opens on a
machine without the met or the model's executable.
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass, field
from functools import cached_property
from typing import Any

from runtraj.exceptions import MeteorologyError
from runtraj.identity import canonical, run_settings, settings_hash, stage_hash
from runtraj.models import ModelInfo, TransportConfig, get_model
from runtraj.results import model_result
from runtraj.stages import Stage, get_stage, ordered


@dataclass(frozen=True)
class Variant:
    """
    One variant, resolved: its configs, its met, its transport model, and its hashes.

    Get one from ``project.variants`` or ``sim.variant``. A variant with
    ``realizations: N`` is an ensemble: its simulations run N times,
    realization ``k`` with ``seed + k`` (:meth:`transport_for`), and its
    results share one folder, a ``realization=k`` partition each.

    Variants with equal :attr:`result_hash` share one run of the
    transport model per release (and realization) and differ only in what
    their stages make of it. The hashes are
    computed once. Change a variant with :func:`dataclasses.replace`, which
    computes them again.

    Attributes
    ----------
    name : str
        Name as declared in ``config.yaml``.
    met : str
        Name of the met it runs with.
    met_config : BaseModel
        That met's config, of the transport model's ``met_config_class``,
        with absolute directories when resolved for a project.
    transport : TransportConfig
        The transport model's config, such as a
        :class:`~runtraj.models.hysplit.HysplitConfig`, with the base seed.
    model : str
        The transport model that runs it, as ``config.yaml`` names it: a
        supported model's name such as ``hysplit``, or a model class's import path.
        Its build is :attr:`build`.
    realizations : int or None
        Number of realizations of an ensemble, or ``None`` for a single run.
    stages : dict
        The settings of each stage the variant uses, by the stage's name, as
        the stage resolved them. Empty for a
        variant that makes particles only.
    stage_classes : dict of str to str
        The import path of each stage's class, by the stage's name.
    """

    name: str
    met: str
    met_config: Any
    transport: TransportConfig
    model: str
    realizations: int | None = None
    stages: dict[str, Any] = field(default_factory=dict)
    stage_classes: dict[str, str] = field(default_factory=dict)

    @property
    def realization_numbers(self) -> list[int | None]:
        """The realizations its simulations run as, from ``0`` to ``N - 1``, or ``[None]`` for a single run."""
        if self.realizations is None:
            return [None]
        return list(range(self.realizations))

    def check_realization(self, realization: int | None) -> None:
        """
        Raise unless *realization* is one the variant runs as.

        Raises
        ------
        ValueError
            If *realization* is not one of :attr:`realization_numbers`.
        """
        if realization not in self.realization_numbers:
            raise ValueError(
                f"Variant {self.name!r} runs as realizations "
                f"{self.realization_numbers}, not {realization!r}."
            )

    def transport_for(self, realization: int | None) -> TransportConfig:
        """
        Return the transport config realization *realization* runs with.

        Realization ``k`` of an ensemble has ``seed + k``; a single run
        (``None``) has the variant's own.

        Raises
        ------
        ValueError
            If *realization* is not one of :attr:`realization_numbers`.
        """
        self.check_realization(realization)
        if realization is None:
            return self.transport
        return self.transport.realizations(realization + 1)[realization]

    @cached_property
    def met_settings(self) -> dict[str, Any]:
        """
        What a run records of the met, its config's ``settings()`` and its ``label`` when it has one.

        For HYSPLIT, the weather product, the grid and time step of its
        files, and the crop. Read on first use, once for all the variants of
        a met: they come from the headers of the met's files. A met without a label records no
        ``label`` key, so its settings folders are the ones it had before
        labels existed.

        Raises
        ------
        runtraj.exceptions.MeteorologyError
            If the met's directory does not exist or holds no file to read
            its product from.
        """
        try:
            settings = self.met_config.settings()
        except FileNotFoundError as error:
            raise MeteorologyError(f"Met {self.met!r}: {error}") from None
        label = self.met_config.label
        return settings if label is None else {**settings, "label": label}

    @cached_property
    def build(self) -> ModelInfo:
        """
        The transport model build that runs it.

        For HYSPLIT, the SHA-256 of the ``hycs_std`` it runs and the version
        that ``hycs_std`` prints. Read on first use, as :attr:`met_settings`
        is, so a project opens on a machine without the model's executable.

        Raises
        ------
        FileNotFoundError
            If the model's executable cannot be found here, such as a
            machine without ``hycs_std`` that only reports status.
        """
        model = get_model(self.model)
        return ModelInfo(
            name=self.model,
            sha256=model.sha256(self.transport),
            data_files=model.data_files(self.transport),
            version=model.version(self.transport),
        )

    @cached_property
    def run_settings(self) -> dict[str, Any]:
        """The settings that identify this variant's particles, as ``_settings.yaml`` records them."""
        return run_settings(
            self.transport,
            self.met_settings,
            self.build,
            ensemble=self.realizations is not None,
        )

    @cached_property
    def readable_run_settings(self) -> dict[str, Any]:
        """
        The settings that identify this variant's particles, without what cannot be read here.

        ``met`` is left out when the met's files cannot be read, and
        ``model`` keeps only its ``name`` when the model's executable cannot
        be found. What can be compared with a stored folder when
        :attr:`~runtraj.variant.Variant.run_settings` cannot be made; equal to it when it can.
        """
        try:
            met: dict[str, Any] | None = self.met_settings
        except FileNotFoundError:
            met = None
        try:
            build: ModelInfo | None = self.build
        except FileNotFoundError:
            build = None
        settings = run_settings(
            self.transport,
            met or {},
            build or ModelInfo(name=self.model),
            ensemble=self.realizations is not None,
        )
        if met is None:
            del settings["met"]
        if build is None:
            settings["model"] = {"name": self.model}
        return settings

    @cached_property
    def result_hash(self) -> str:
        """
        Hash of :attr:`~runtraj.variant.Variant.run_settings`, which finds the folder of the transport model's result.

        The particles folder, or the folder of the variant's other type of
        result (:attr:`result`).
        """
        return settings_hash(self.run_settings)

    @cached_property
    def result(self) -> str:
        """
        The type of result the variant's transport model makes, such as ``particles`` or ``concentration``.

        The model's ``result`` with the variant's config
        (:mod:`runtraj.results`), and the name of the tree of the output
        directory that holds its files.
        """
        return model_result(get_model(self.model), self.transport)

    def stage(self, name: str) -> Stage:
        """
        Return the stage called *name*, one of ``stages``.

        Raises
        ------
        KeyError
            If the variant does not use a stage of that name.
        """
        return get_stage(self.stage_classes[name])

    @cached_property
    def stage_order(self) -> list[str]:
        """The names of the variant's stages in the order they run, each after the stages it reads."""
        return ordered({name: self.stage(name) for name in self.stages})

    def could_have_failed(self, present: Collection[str]) -> list[str]:
        """
        Return the kinds of result that may have a failure record, given the kinds *present* for a release.

        Those missing where what they need exists: the model's result, or a
        stage whose result and the stages it reads are there. In the order
        they run.
        """
        return [
            kind
            for kind in (self.result, *self.stage_order)
            if kind not in present
            and (
                kind == self.result
                or {self.result, *self.stage(kind).reads}.issubset(present)
            )
        ]

    @cached_property
    def stage_settings(self) -> dict[str, dict[str, Any]]:
        """The settings that identify each stage's results, by the stage's name, as its ``_settings.yaml`` records them."""
        return {
            name: canonical(self.stage(name).settings(self.stages[name]))
            for name in self.stage_order
        }

    @cached_property
    def stage_hashes(self) -> dict[str, str]:
        """
        The hash that finds each stage's settings folder, by the stage's name.

        A stage's hash is of the particles' hash, the hash of each stage it
        reads, and its own settings (:func:`runtraj.identity.stage_hash`).
        """
        if not self.stages:
            return {}  # without the particles' hash, which reads the met and the build
        return self.stage_hashes_on(self.result_hash)

    def stage_hashes_on(self, result_hash: str) -> dict[str, str]:
        """
        Return the hash of each stage's settings folder for a result hashed *result_hash*.

        :attr:`stage_hashes` for the variant's own particles. Given the hash
        of a stored particles folder, it finds the stage folders made from
        it where :attr:`result_hash` cannot be computed, as on a machine
        without the model's executable.
        """
        hashes: dict[str, str] = {}
        for name in self.stage_order:
            stage = self.stage(name)
            read = {r: hashes[r] for r in stage.reads}
            hashes[name] = stage_hash(
                name,
                self.stage_settings[name],
                result_hash,
                read,
                self.result,
                version=stage.version,
            )
        return hashes


__all__ = [
    "Variant",
]

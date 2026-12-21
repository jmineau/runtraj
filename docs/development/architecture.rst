Architecture
============

This page says how runtraj is put together: what a project is, how a run
goes from a project to result files, and how runtraj knows which work is
finished. ``AGENTS.md`` at the repository root has the same in brief, with
the rules a change must keep.

The design in brief
-------------------

**There is no index, manifest, or registry.** A project is a directory of
inputs (:class:`runtraj.Project`: ``config.yaml`` and ``releases.csv``) and
an output directory (:class:`runtraj.output.Output`) that ``config.yaml``
names and several projects can share. Its simulations are its releases
crossed with its variants. Each :class:`~runtraj.variant.Variant` has run
settings, whose hash names its particles folder, and the settings of each
stage it uses, hashed with what the stage reads (:mod:`runtraj.identity`).
Variants with equal run settings share one run per release, and a changed
setting hashes to a new folder (:doc:`../reference/layout`).

**A project reads; the workers write results.** A project writes only its
inputs and knows no scheduler: :func:`runtraj.execution.run` and
:func:`runtraj.execution.submit` start the workers. The tables a project
gives (``project.releases``, ``project.simulations``) are plain pandas
DataFrames, and a selection of rows goes back to the project's methods
(``status``, ``incomplete``, ``particles``).

**A transport model and a stage are classes named by import path.**
``config.yaml`` names a model in another package, and each stage, by the
import path of its class, so the config, the settings records, the output
directory and the worker reach them without importing them by name. A
model subclasses :class:`runtraj.models.TransportModel`; a stage, which
makes one file per release after the model runs, subclasses
:class:`runtraj.stages.Stage`. Each base class implements every optional
member with its default, so runtraj calls them directly and a plug-in
overrides only what it does differently. HYSPLIT and FLEXPART are the
models runtraj supports, and each one's package (:mod:`runtraj.models.hysplit`,
:mod:`runtraj.models.flexpart`) is the only code that knows that model's
files.

Module map
----------

The module map is in the repository's `AGENTS.md
<https://github.com/jmineau/runtraj/blob/main/AGENTS.md>`_, so that there is
one to keep current.

The import contracts in ``pyproject.toml`` (``just imports``) hold this
shape: the modules are in layers, only :mod:`runtraj.models` imports a
transport model's package (such as HYSPLIT's, ``runtraj.models.hysplit``),
no model's package imports another's, and the project config reads no
results and runs nothing.

How a run goes
--------------

A run (``runtraj run``, :meth:`runtraj.Project.run`,
:meth:`runtraj.Project.submit`) happens in this process or as a job array
(Slurm, PBS or a Kubernetes indexed Job) whose tasks each run ``runtraj run --task i/N``. The unit of work is a
release: the worker runs the model once per run-settings hash, then each
missing stage file of the variants that share the particles, a stage after
the ones it reads. A Slurm task rebuilds the project in another process, so
anything a worker needs must be in the project or the output directory.

What a job array's folder holds, and the fetch job that goes before it, are
in :func:`runtraj.execution.submit`; how a task is put back in the queue is
in :doc:`../guides/slurm`. A task's share
(:func:`runtraj.execution.task_share`) is taken of a list fixed before any
task starts, the submitted releases or every release of the project, and
the complete ones are dropped after, so tasks that start at different times
never run the same release. :func:`runtraj.execution.worker.run_stages` says when a
stage file is made again, and why one that fails leaves none.

**Each run gets a new workdir.** A model that needs a folder to run in, as
HYSPLIT does, gets a new one in the compute root for every run
(``_new_workdir`` in the worker): the release id, the variant, the
realization in an ensemble, and a random part. So projects can share a
compute root, and a simulation that runs twice at once keeps its own files
in each. The compute root is ``--compute-root``, else the
``RUNTRAJ_COMPUTE_ROOT`` environment variable, else
``$TMPDIR/runtraj/<project>``
(``resolve_compute_root``; a project does not
read it). It changes where a model runs and never what it makes, so it is
not in ``config.yaml``. After a run the workdir is removed; a failed run's,
or every one with ``keep_workdir: true``, is first copied to the output's
``scratch/`` folder, replacing an earlier copy, so ``CONTROL``,
``SETUP.CFG`` and the model's messages outlive the job. A run killed outright
(``SIGKILL``, a node that fails) cannot clean up, and its workdir stays in
the compute root.

**Every file is written whole.** A result is written under a temporary name
and renamed into place (``atomic_path``), so no reader sees half a file, and
two workers that run the same release by accident write equivalent files,
the last rename winning. Results need no lock.

How runtraj tracks finished work
--------------------------------

**Completion is by file.** A simulation is complete when the model's output
file exists, and so does the file of every stage its variant uses.
:func:`runtraj.output.completed` is the one rule, read from folder listings.
A failure record (``<release id>.failure.yaml`` in the logs) is a note,
removed when the next run of that result starts and never read by completion.

**Identity is content.** A results folder is named from the settings that
made it, so runtraj never deletes or overwrites one: a changed setting makes
a new folder beside the old.

Each result has one expected path, so checking one simulation is a file
lookup. For many (``runtraj status``, or planning a run) runtraj lists each
date folder the selection falls in once, and reads every release's answer
from those listings, so a project of a hundred thousand releases is quick to
check. A notebook, a Slurm task and another project sharing the output
directory see the same files, so they agree on what is finished without
talking to each other. Deleting a result file makes its simulation
unfinished again.

**A folder is found by its settings, read back.** Each folder holds a
``_settings.yaml`` with its settings written out in full
(:doc:`../reference/layout`). runtraj finds a variant's folder by reading
each stored record back through the current config classes and hashing that
(``runtraj.identity``), not by comparing stored digests. So a setting
added in a later version, with a default, still matches folders written
before it; a default whose meaning changed does not, which is right,
because the results would differ. A stage's ``config_class`` must read back
what its ``settings`` wrote (:func:`runtraj.stages.check_stage`). A record
of a model or a stage not installed here is kept as written, and so is a
setting this version no longer has, so such a folder hashes apart from
every current variant. ``runtraj status`` lists
the folders no variant of the project uses. runtraj never deletes one,
because another project may share the directory.

Configuration
-------------

:class:`~runtraj.ProjectConfig` is ``config.yaml``: the ``mets``,
``models``, ``stages`` and ``variants`` blocks, each mapping a name to a
block, beside ``execution`` and ``output``
(:doc:`../reference/configuration`). How it becomes what a run uses:

- **Loading checks, and reads no other file.** Each block and each variant
  is checked when the file loads; an unknown key is refused with the nearest
  known one, and a setting written at the top level is refused with the
  block it belongs in. A ``models`` block is checked by its model's config
  class, found through :func:`runtraj.models.get_model` (the block's
  ``class``, or the built-in model of the block's name). Config classes do
  no I/O while they validate, so a ``config.yaml`` loads offline.
- **A variant's own keys** are ``met``, ``model``, ``realizations`` and
  ``stages``; every other key is a setting of its model. A setting goes on
  the base :class:`~runtraj.models.TransportConfig` (``n_hours``, ``seed``)
  only when the core reads it; the rest are the model's.
- **Resolving** (:meth:`ProjectConfig.resolve
  <runtraj.ProjectConfig.resolve>`, behind ``project.variants``)
  makes one :class:`~runtraj.variant.Variant` per declared variant. It
  validates the variant's model settings once, keeps ``realizations: N`` as
  one ensemble variant, and has each stage resolve its settings
  (:meth:`runtraj.stages.Stage.resolve`), which may read the files they
  name. Which weather a met holds
  (:attr:`~runtraj.variant.Variant.met_settings`) and the model's build
  (:attr:`~runtraj.variant.Variant.build`: for HYSPLIT, the SHA-256 of
  ``hycs_std`` and the version it prints) are read when a hash is first
  needed. So a project opens on a machine without the met files or the
  model, and its folders are compared on what can be read
  (:attr:`~runtraj.variant.Variant.readable_run_settings`).
- **What is recorded.** A model config's fields that change no result are
  in its ``UNRECORDED`` class variable and stay out of the settings records.
  A met's record is built, not dumped: its config's ``settings()``, for
  HYSPLIT the source id in the ARL headers, the grid and time step of the
  first file, the crop and a download's options; for FLEXPART the source,
  the grid and the levels of the first GRIB file, and the time step of the
  files. Where the files are, and
  their names, are never recorded, so moving them keeps every result, and
  two products named alike hash apart. A downloaded HYSPLIT met records no
  grid or step, which its archive fixes; the met files a run read are in its
  particle file.
- **Each part owns its config**, next to the code that uses it: a model's
  config and met config in its package
  (:class:`~runtraj.models.hysplit.HysplitConfig`,
  :class:`~runtraj.models.hysplit.HysplitMetConfig`), a stage's with the
  stage, :class:`~runtraj.ExecutionConfig` in
  ``runtraj.execution``. ``ProjectConfig.mets`` holds each met as written,
  and :meth:`~runtraj.ProjectConfig.met_config` checks it with the
  met config of the model that reads it.

Implementation notes
--------------------

These explain code that looks odd, and what a change must not break.

Results are plain data
^^^^^^^^^^^^^^^^^^^^^^

``sim.particles`` is a pandas DataFrame, with runtraj's methods in the
``.runtraj`` accessor, and every result file records what it needs to be
read alone. A simulation's results are ``cached_property`` attributes of a
frozen value. A missing file raises ``FileNotFoundError``, which is never
cached, so the next read tries again, where a cached ``None`` would hide the
result when it lands. Test presence with ``has("particles")``; never write to a
simulation's ``__dict__``. ``project.simulations`` is built once and each
access returns a copy, so a user's new column stays theirs;
``add_releases`` drops the cache, and a ``config.yaml`` edited by hand needs
a new ``Project``.

A method of ``Project`` that takes a selection works from folder listings
and release ids. It never builds a ``Simulation`` per row, which costs
milliseconds each and adds up to minutes on tens of thousands of rows, and
it opens a file per row only when the file's contents are the answer. The
output directory is a ``Path`` on a filesystem and a ``UPath`` for a URL:
code that touches it takes the local fast path (``os.scandir``, a temporary
file and a rename) when the path is a ``Path``, and the store's fsspec
filesystem (``path.fs``) otherwise.

Met that ran out
^^^^^^^^^^^^^^^^

Met that ran out is a failure, and particles that all left the met's domain
are a complete run, so a particle file may stop before ``n_hours``. The
transport model tells them apart, not the core. HYSPLIT's own warning is not
reliable: it writes only its first ``metpos`` warning in a run, so a domain
exit can hide met that ran out later, and with ``krand: 4`` about one run in
five that reaches a met file cut short drops every particle there with no
warning and reports ``Complete Hysplit``. So HYSPLIT's met fails a run
before it starts when no file holds an hour it needs, or a file is damaged
(:doc:`../reference/meteorology`), and its log is read for the warnings it
does write (:doc:`../reference/hysplit`, "Failure messages").

After the run,
``check_met_stop`` (``runtraj.models.hysplit.particle``) catches a silent
stop that the checks before it missed, whatever its cause: a run that
stopped before ``n_hours`` fails when a particle at its last time step is
more than ``MET_STOP_CELLS`` (5) grid cells from every side of the met
grid. The top is not an edge: HYSPLIT holds a particle that rises above it
at the top (``advpnt.f``). HYSPLIT limits a step to ``tratio`` (0.75) of a
cell, so the limit is in cells, not distance. On HRRR (3 km), NAM (12 km)
and NARR (32 km) grids and their crops, particles that left ended at most
2.0 cells in; on domains a hundred cells across or more, the
furthest-inside particle of runs the met stopped was 34 cells in or more.
On crops 45 to 120 cells across, 3 to 9 % of the met stops tested passed
as domain exits, none in a run's first 6 hours, with at most one particle
in six still in the air. HYSPLIT writes ``off spatial domain of all
grids`` after a domain exit and after a silent met stop alike, so its log
cannot tell them apart. The check takes a particle table and a grid and
nothing of HYSPLIT's, so another model that knows its domain can use it.

The HYSPLIT seed
^^^^^^^^^^^^^^^^

``SETUP.CFG`` gets ``SEED = -(seed + 1)``
(``setup_seed`` in ``runtraj.models.hysplit.driver``), not the user's value.
HYSPLIT sets its generator state to ``-1 + SEED``, and under ``krand: 2``
its generator (``ran1``) re-initializes only from a negative state and
gives every state of -1 or more one stream, so a positive ``SEED`` would do
nothing. ``krand: 4`` is a clock draw with about 5000 values that HYSPLIT
5.4.2 and earlier do not seed (5.5 does), so a seed
under it is recorded and has no effect there; ``krand: 1`` uses it only for
the initial turbulent velocity, so ``seed`` requires ``krand: 2`` or ``4``. ``krand`` is held to
HYSPLIT's documented modes because any other value silently breaks the turbulence
draws. Realization ``k`` of an ensemble runs with ``seed + k``
(:meth:`Variant.transport_for <runtraj.variant.Variant.transport_for>`), so
realization 0 shares the seed of the single run.

Pressure weighting
^^^^^^^^^^^^^^^^^^

:func:`~runtraj.transforms.particle_pwf` fits ``ln p = b + a·z`` to the
heights and pressures of each particle's first row (its release row from
HYSPLIT 5.5, else its first output step) and gives each release height
the pressure slab centered on it, split evenly among the particles released
there. The fit is load-bearing. HYSPLIT's first output step is already one
time step of turbulence past release: on a real 1000-particle column, 394
of 999 adjacent particles are out of order in pressure against release
height. Raw first-step pressures give neighboring particles weights
spanning a factor of 145; the fit gives 1.49, the true hydrostatic ratio
across 3 km. Never "simplify" it to use ``pressure`` directly
(``tests/integration/test_pressure_weighting.py`` guards this). Exact
release positions would not help either: HYSPLIT places each particle at
random inside its own ``1/numpar`` slab of the column (``emspnt.f``), so the
air a particle stands for is its slab, which ``release_height`` is, and the
particle data are needed only for the two-parameter fit.

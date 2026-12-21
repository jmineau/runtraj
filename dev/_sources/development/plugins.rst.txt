Writing a Plug-in
=================

A transport model, a stage, or a backend for another scheduler can live in a
package of your own: ``config.yaml`` names its class by import path, and
runtraj needs no change. This page says how to write each one. The classes
and the test helpers are listed in :doc:`../reference/plugins`.

Adding a transport model
------------------------

A transport model is three classes: its config, its met config and the
model. Each subclasses a runtraj base class that has a default for all but
one or two members, so you write only what your model does differently.
The base classes are in ``src/runtraj/models/base.py``, and ``runtraj.models``
re-exports them. This one leaves every particle where it was released:

.. code-block:: python

   import numpy as np
   import pandas as pd

   from runtraj.models import MetConfig, ModelRun, TransportConfig, TransportModel


   class StillConfig(TransportConfig):  # n_hours and seed come with the base
       n_particles: int = 10


   class StillMet(MetConfig):  # one entry under mets:
       def settings(self):
           return {}  # no weather changes these particles


   class StillModel(TransportModel[StillConfig]):
       name = "still"
       config_class = StillConfig
       met_config_class = StillMet
       needs_workdir = False  # it writes no files

       def run(self, release, config, met, workdir=None, timeout=None):
           hours = np.arange(abs(config.n_hours) + 1) * np.sign(config.n_hours)
           particles = pd.DataFrame(
               {
                   "particle": np.tile(np.arange(1, config.n_particles + 1), len(hours)),
                   "age": np.repeat(hours * 3600, config.n_particles),  # seconds
                   "lon": release.longitude,
                   "lat": release.latitude,
                   "zagl": release.height,
               }
           )
           return ModelRun(result=particles)

.. code-block:: yaml

   models:
     still: {class: mypkg.models.StillModel, n_hours: -24}

A model in a package of its own needs no registration: its block under
``models:`` names it by import path, and every process that opens the
project imports it from there. The run settings record the ``class:``
string as written, so the same class named by two paths
(``mypkg.models.StillModel`` and a re-export, ``mypkg.StillModel``) gets two
settings folders. Pick one path and keep it. A model runtraj supports
goes in ``runtraj.models.MODELS`` under a short name instead. Keep its
package out of the core: the import contracts in ``pyproject.toml`` say how.

**The config** subclasses ``runtraj.models.TransportConfig``, with the
model's own parameters.

-  The base gives the parameters runtraj's own code reads whatever the
   model (``n_hours``, ``seed``). A parameter goes there only when the core
   reads it, so another model is never handed a setting it would ignore.
-  ``UNRECORDED`` is the set of fields that change no particle, empty
   unless the subclass names some.
-  ``settings()`` is what a run records, and ``realizations(n)`` gives
   realization ``k`` with ``seed + k``. Override them only where the model
   differs.

**The met config** subclasses ``runtraj.models.MetConfig``, a pydantic model
that checks one entry under ``mets:`` and owns what is done with its files.
HYSPLIT's is ``runtraj.models.hysplit.HysplitMetConfig``. A met that names no
files keeps every default but ``settings()``.

-  ``settings()`` is what a run records of the met: which weather it is,
   and anything else that changes the particles, never where its files are
   kept. HYSPLIT's are the source id in the ARL headers, the crop and a download's options.
-  ``needs_next_step`` says whether a run that ends exactly on a met step
   also needs the next one. Every run needs the met steps around each time
   it computes at; a met of files finds them for the window
   ``runtraj.models.met_window(release.time, config.n_hours,
   met.needs_next_step)`` when it searches, checks and downloads, so the
   three agree (:doc:`../reference/meteorology`, "The met steps a run
   needs"). It is False unless the subclass sets it, as FLEXPART's does.
-  ``check(releases, n_hours)`` returns what ``runtraj check`` lists before
   any run.
-  ``fetch(windows)`` gets what ``runtraj fetch`` gets, and
   ``downloads()`` says whether ``runtraj submit`` gets the files once
   before the runs.
-  ``open(files, bounds)`` returns the files as ``runtraj.sampling`` reads
   them, ARL file paths or one Dataset in arlmet's layout. A met whose
   files are read at the particles overrides it: the base raises
   ``NotImplementedError``.

**The model** subclasses ``runtraj.models.TransportModel``, typed by its
config (``TransportModel[StillConfig]``). It sets ``name``, ``config_class`` and
``met_config_class`` and implements ``run``. Every other member has a default
for a model that runs one release at a time, reads no files and makes
particles. runtraj calls each member directly, so a misspelled one
(``release_row`` for ``release_rows``) is never called; ``check_model`` reports
it.

-  ``run(release, config, met, workdir=None, timeout=None)``
   runs one release. ``met`` is the met config, with a field named
   ``directory`` or ``subgrid_dir`` made absolute from the project directory;
   the model finds its own met for the time the run covers
   (``runtraj.models.run_window``, ``met_window``). It returns a ``ModelRun``: the result, the log as text, and
   the met files it read. A failed run raises ``SimulationError`` with its
   log. runtraj adds the release heights itself
   (``runtraj.models.run_model``).
-  **The particle table** has the columns of
   ``runtraj.particles.PARTICLE_SCHEMA``, the model's own columns under
   readable names (``pressure``, not a code),
   what a stage reads, and a release row at ``age = 0`` when the model can
   write one (:doc:`../reference/particles`).
-  ``release_rows(particles, release, config)`` is for a model that writes no
   row at ``age = 0``: where each particle of a column or multipoint release
   started, from the particles and the run's config. For a column release the
   height is the center of the slab the particle stands for, and becomes its
   ``release_height`` as it is. Without either, such a release fails.
-  ``columns(config)`` names the particle columns a run with ``config``
   writes, by the particle table's names: the required ones by default.
   HYSPLIT's are its ``varsiwant``, FLEXPART's a fixed set. ``runtraj check``
   reads them before any run (a multipoint release above sea level needs
   ``terrain_height``) and hands them to each stage's ``check``. ``check_model`` holds
   a run to them.
-  ``result(config)`` is for a model that makes another type than
   particles: the type's name in ``runtraj.results.RESULT_TYPES``
   (``concentration``, a ``DataTree`` of grids,
   :doc:`../reference/concentration`; ``trajectories``, the trajectory
   table, :doc:`../reference/trajectories`). ``check_model`` holds the
   result to that type.
-  ``check_releases(releases, config)`` lists the releases the model
   cannot run, as HYSPLIT does for a multipoint release whose points share
   a location. A row whose ``release`` is ``NA`` is about the settings and
   refuses every release (HYSPLIT's ``krand`` 10 to 13 on a build before 5.1.0).
   ``runtraj check`` shows them, and ``run_model`` fails them
   as ``RELEASE_REFUSED`` before ``run`` is called.
-  ``sha256(config)``, ``version(config)`` and
   ``data_files(config)`` describe the build: the checksum of the
   executable it runs (``None`` by default; part of the run's settings), what
   the build reports (recorded beside them), and the checksums of the data
   files a run reads. ``sha256`` raises ``FileNotFoundError`` when the
   executable cannot be found; the project still opens, and its status
   compares stored folders without the build.
-  ``needs_workdir = False`` is for a model that writes no files; it is
   handed ``workdir=None``. Otherwise ``run`` always gets an empty directory:
   runtraj makes a temporary one when the caller gives none.
-  ``log_file`` names the file in the workdir the model writes its log
   to (HYSPLIT's ``hysplit.log``). runtraj reads it in as the run's log, or
   the log of the ``SimulationError`` a failed run raised, so ``run`` need not.

The toy transport model in ``tests/fixtures/models.py`` stands for a model in
another package, and is made unlike HYSPLIT: it runs no program, needs no
workdir, reads no met files, writes no log and no row at ``age = 0``, and
numbers its particles 10, 20, 30, .... ``tests/test_toy_model.py`` runs the
core on it (run, status, check, fetch, a stage, transforms), so a change
that makes the core depend on something only HYSPLIT does fails there.
Test a change to the core on the toy as well as on HYSPLIT.

``runtraj.testing.check_model(model, config, met, release)`` checks the
promises a model keeps: its config uses no key runtraj records beside it
(``RESERVED_SETTINGS``; loading the model by import path refuses it too) and its record reads back, also for its realizations;
its build makes a ``ModelInfo``; and, given a release, the release is run
through the same code a project's run uses (``run`` with a ``timeout``), so its particles have the
table's columns and every one ``columns`` promises, ages that go the way ``n_hours`` does, release heights, and
a particle file that stores them. A release its ``check_releases`` lists must
be refused, not run. Call it in the tests of a model of your own, with a
point, a column and a multipoint release.

``runtraj.testing.check_end_of_met(met, steps, files, run)`` checks the
files a run gets at its end. You give it the met steps a folder holds and
the file of each, and a function that returns the files of a run; it asks
for backward and forward runs that end between two steps, on a step, on the
last step of a file and on the last step of the folder, and holds each to
the steps it needs, with the next one where ``needs_next_step`` is set.
Given a function that runs the model, it also checks that every particle
reaches the end and that the last output has no NaN. Call it on files with
steps an hour apart and with steps several hours apart;
``tests/models/test_end_of_met.py`` does for HYSPLIT and FLEXPART.

Adding a stage
--------------

A stage is what is made from each simulation's results after the transport
model runs: one file per release, from the particles, from the files of
other stages, or both. PYSTILT's footprint is one
(``stilt.footprint.FootprintStage``). Write a stage when you want a product
made for every release of a project, kept in the output directory beside
the particles, and counted by ``runtraj status``. For a calculation you run now
and then, read the particles (``project.particles``) instead.

A stage subclasses ``runtraj.stages.Stage``, typed by its config, and holds
no state. It sets ``name``, ``config_class`` and ``suffix`` and implements ``run``;
the other members have defaults in the base class. This one writes each
release's mean particle height:

.. code-block:: python

   from pydantic import BaseModel

   from runtraj.stages import Stage


   class MeanHeightConfig(BaseModel):
       below: float = 5000.0  # meters above ground


   class MeanHeight(Stage[MeanHeightConfig]):
       name = "mean_height"  # its tree in the output, and its status() column
       config_class = MeanHeightConfig
       suffix = ".txt"  # the extension of its files

       def run(self, config, sim, path):
           zagl = sim.particles["zagl"]
           path.write_text(str(zagl[zagl < config.below].mean()))

.. code-block:: yaml

   stages:
     mean_height:
       class: mypkg.stages.MeanHeight
       below: 3000

-  ``name`` is the name of the stage's block under ``stages:``, its tree in
   the output directory
   (``mean_height/settings=<variant>-<hash>/date=<day>/<release><suffix>``),
   its column in ``project.status()``, and the ``stage`` of a failure record: one
   word for the stage everywhere, so a block under another name is refused.
   Lowercase letters, digits and underscores.
-  ``suffix`` is the extension of the stage's files, with its dot.
-  ``config_class`` is a pydantic model that checks the block's settings
   when ``config.yaml`` loads, without reading a file. A variant changes a
   setting under its own ``stages:`` key, and the variant's keys replace the
   block's; give the class an ``override(block, own)`` classmethod to merge
   them another way, as PYSTILT's ``FootprintConfig`` changes a grid field by field.
-  ``resolve`` (by default, the config as it is) runs once for each
   variant when the project reads its variants. Read the files the settings name there, and raise ``ValueError``
   for a transport model whose particles the stage cannot use (``model`` is
   its name and ``model_settings`` what a run of it records). Return the
   config the runs use.
-  ``settings`` (by default, every field: ``config.model_dump(mode="json")``)
   returns the record that names the stage's settings folder, as plain data. A changed value is a new folder, so leave out what changes
   no result, such as a path. ``config_class`` must read the record back to a
   config with the same record, because a stored folder is found that way.
   ``runtraj.stages.check_stage(stage, config)`` checks it: call it in your
   tests, once for each kind of setting.
-  ``check(config, releases, directory, columns)`` (by default, nothing)
   returns what would stop the stage for the project's releases, for
   ``runtraj check``, as tuples of a short name, the release id or ``None``,
   and a message. ``columns`` are the particle columns the variant's
   transport model will write, so a stage that needs one, such as
   ``terrain_height`` for a release above sea level, says so here when it is missing. Run
   nothing in it.
-  ``run`` makes one simulation's file and writes it at ``path``. It gets the
   simulation: ``sim.particles``, ``sim.release``, ``sim.variant``, and
   ``sim.directory``, where a relative file name in the settings starts. Do
   not change ``sim.particles`` in place, since variants share it. Write one
   file whatever there is to say: a simulation is complete when the model's
   output file exists, and so does the file of every stage its variant uses,
   so a stage that writes nothing leaves its simulations unfinished. Write a
   file that says "nothing here", as an empty footprint does. An error
   fails the simulation at this stage, and the worker records it. On a
   filesystem ``path`` is a hidden temporary name ending in ``suffix``, moved
   into place when ``run`` returns; the stage's earlier file is removed before
   it runs, and so is what a ``run`` that raises has written. So no file made
   from other inputs, and no half-written one, counts as complete. A Parquet
   file may carry ``runtraj.identity.file_stamp(...)`` in its metadata, the
   folder's hash and the runtraj version, as particle and footprint files do.
-  ``reads`` (optional) names the stages whose files this one reads, such
   as ``reads = ("footprint",)``. The stage runs after them and again whenever
   one was made again, and its settings folder is named from theirs too.
   Find a file with ``sim.path("footprint")`` and read it with the reader of
   the package that wrote it. A variant that sets a
   stage to null while another of its stages reads it is refused.
-  ``result`` (optional) is the type of the transport model's result the
   stage reads (``runtraj.results``), ``particles`` when it does not say. A
   stage with ``result = "concentration"`` reads ``sim.concentration``, and a
   variant whose model makes another type refuses it.
-  ``version`` (optional, ``None`` by default) is the version of what the
   stage makes, such as ``version = "2"``. When set it is part of the hash
   that names the stage's settings folders, and recorded as ``stage_version``
   in their ``_settings.yaml``. Raise it only for a fix that changes the
   stage's files: their old files then stop counting, and the stage makes
   new ones in a folder of its own. A stage that never sets it keeps the
   folders it has.

runtraj calls each member directly, so a misspelled one (``read`` for
``reads``) is never called; ``check_stage`` reports it.

``path`` is a ``pathlib.Path``, or a ``upath.UPath`` when the output directory
is on an object store. Write through ``path.open()``, which both have, and
the stage works with either. A table, for example:

.. code-block:: python

   import pyarrow.parquet as pq

   with path.open("wb") as f:
       pq.write_table(table, f, compression="zstd")

Test the stage end to end, as a project runs it, with
``runtraj.testing.run_stage``. It makes a project of one release in a
folder, whose transport model (``runtraj.testing.ReplayModel``) runs
nothing and hands back the particles you give it, runs it as ``runtraj run``
does, and checks that the simulation is complete, that the stage's file is
where completion looks for it, that a second run makes nothing again, and
``check_stage`` on the settings the variant resolved. It needs no transport
model installed, so it belongs in the stage's CI:

.. code-block:: python

   from runtraj.testing import run_stage


   def test_mean_height_runs_in_a_project(tmp_path):
       sim = run_stage(
           "mypkg.stages.MeanHeight",
           particles,
           release,
           tmp_path,
           settings={"below": 3000},
       )
       assert float(sim.path("mean_height").read_text()) < 3000

Pass the blocks of the stages yours reads as ``others``, each with its
``class``.

A stage imports only runtraj's public names, those in a module's
``__all__``, since only those keep their meaning from one version to the
next. A helper of runtraj's that a stage wants, it copies. The toy stages in
``tests/fixtures/stages.py`` stand for a stage in another package and are held
to this by a test.

The stage's package must be installed wherever the project is opened, the
login node that reports status included: a settings folder is named from
the stage's settings, defaults included, and only its config class knows
them. A project whose config names a class that is not installed stops
with a message naming the package.

Changing how work is run
------------------------

``runtraj.execution.run`` (``execution/runner.py``) finds the releases with
missing results and hands them to the backend ``execution.backend`` names
(``get_backend``, ``execution/backends.py``): ``LocalBackend`` calls
``run_releases`` in this process, ``SlurmBackend`` (``execution/slurm.py``),
``PbsBackend`` (``execution/pbs.py``) and ``KubernetesBackend``
(``execution/kubernetes.py``) start tasks. Anything that
differs between backends is a method or attribute of their class, never a
branch on ``execution.backend`` elsewhere. The Slurm backend writes ``releases.txt``,
``releases.parquet`` (the submitted releases' checked rows, which tasks
read in place of ``releases.csv``), ``execution.yaml``, and ``job.sh``
(``job_script``) into ``_slurm/<stamp>/`` and calls ``sbatch``. When a met
downloads, ``fetch.sh`` (``fetch_script``) is submitted first and the array
waits for it.

The unit of work is a command line: ``runtraj run <project> --releases FILE --task I/N``. Any scheduler that can start it with an index can run a
project. The task knows no scheduler: stopped with SIGTERM, it exits with
3, and whoever started it decides whether it runs again (the Slurm job
script requeues it after the time-limit notice or a preemption; a
Kubernetes Job's pod failure policy retries it). Another
scheduler means another ``Backend`` subclass, not another worker: its
``submit`` starts the tasks, and ``run`` (with ``waits = True``) and ``jobs`` are
optional. One in another package is named by its import path in
``backend:``, and its block, its ``config_class`` (a ``BackendConfig``), is
under its ``name``; ``tests/fixtures/backends.py`` is a toy one.

A new ``execution:`` setting goes on its backend's block (``LocalConfig``,
``SlurmConfig``, ``PbsConfig`` or ``KubernetesConfig`` in ``execution/config.py``) with a
description; only a setting that applies wherever a run happens goes on
``ExecutionConfig`` itself. A setting a backend cannot run without is
checked in its block's ``check``, which runs only when that backend is
used. A new built-in backend gets a block of its own, a field of
``ExecutionConfig`` named as ``backend:`` names it, and a line in
``BACKENDS``. Settings that
only ``sbatch`` understands do not need a field: users write them in the
``slurm:`` block by ``sbatch``'s own names.

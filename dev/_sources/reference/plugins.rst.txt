Plug-in Protocol
================

The classes a transport model, a met, a stage or a backend of your own
subclasses, and the functions that test one. ``config.yaml`` names each by
the import path of its class, so a plug-in in a package of your own needs no
registration. :doc:`../development/plugins` says how to write one.

Transport models
----------------

.. A module target for :mod: links. In the py: form autosummary ignores it, and
   currentmodule None keeps the full names below from being read relative to it.

.. py:module:: runtraj.models

.. py:currentmodule:: None

The worker runs a simulation through the transport model its settings name.
runtraj supports HYSPLIT 5.0 and later (:doc:`hysplit`) and FLEXPART 11 (:doc:`flexpart`),
and has no default: ``config.yaml`` names the model in its
``models`` block, and a model in another package by ``class:`` and its import path.
A model fails a run that its meteorology does not cover, as
``MET_COVERAGE``. Particles that all leave the met's domain before the end
of the run are a complete run. Use :func:`~runtraj.testing.check_model` in
the tests of a model of your own.

.. autosummary::
   :toctree: _api
   :nosignatures:

   runtraj.models.TransportModel
   runtraj.models.TransportConfig
   runtraj.models.ModelRun
   runtraj.models.MetConfig
   runtraj.models.get_model
   runtraj.models.run_model
   runtraj.models.MODELS
   runtraj.models.RESERVED_SETTINGS
   runtraj.testing.check_model
   runtraj.testing.check_end_of_met

Stages
------

A stage makes one file per release from a simulation's results, after the
transport model runs. PYSTILT's footprint is one
(``stilt.footprint.FootprintStage``). A ``stages`` block of
``config.yaml`` names its stage's class by import path. In its tests,
:func:`~runtraj.stages.check_stage` checks its
settings record, and :func:`~runtraj.testing.run_stage` runs it end to end
in a project of one release, on particles you give it and with no transport
model installed (:class:`~runtraj.testing.ReplayModel`).

.. autosummary::
   :toctree: _api
   :nosignatures:

   runtraj.stages.Stage
   runtraj.stages.get_stage
   runtraj.stages.ordered
   runtraj.stages.check_stage
   runtraj.stages.RESERVED_NAMES
   runtraj.testing.run_stage
   runtraj.testing.ReplayModel

.. _plugin-backends:

Backends
--------

Where the releases run is a backend, which ``execution.backend`` names
(:doc:`execution`). Each is a
:class:`~runtraj.execution.Backend`, and its block under ``execution`` is
its ``config_class``, a :class:`~runtraj.execution.BackendConfig`.
:func:`~runtraj.execution.run` and :func:`~runtraj.execution.submit` find
it with :func:`~runtraj.execution.get_backend` and hand it the releases
whose results are missing.

A scheduler runtraj does not have can be a backend in a package of your
own, named by the import path of its class:

.. code-block:: yaml

   execution:
     backend: mypkg.backends.QueueBackend
     myqueue:            # the backend's name attribute
       queue: short
       cpus: 4

Its :meth:`~runtraj.execution.Backend.submit` starts the tasks, each of
which runs ``runtraj run <project> --task i/N`` with ``i`` from the
scheduler (``$SLURM_ARRAY_TASK_ID`` in a Slurm array), and returns what
names them. A backend that sets ``waits`` and writes
:meth:`~runtraj.execution.Backend.run` waits for them, so ``runtraj run``
can use it; one that writes :meth:`~runtraj.execution.Backend.jobs` lists
them in ``runtraj status``. The tasks need nothing else: every task splits
the releases the same way (:func:`~runtraj.execution.pending`), skips
what is complete, and exits with a code that says whether to try it again
(:ref:`exit-codes`).

.. autosummary::
   :toctree: _api
   :nosignatures:

   runtraj.execution.Backend
   runtraj.execution.BackendConfig
   runtraj.execution.get_backend
   runtraj.execution.backends.BACKENDS
   runtraj.execution.backends.not_waited

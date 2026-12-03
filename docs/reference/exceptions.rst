Exceptions
==========

Every exception runtraj raises is a :class:`runtraj.RuntrajError`, so one
``except`` clause catches them all:

.. code-block:: python

   import runtraj

   try:
       project.run()
   except runtraj.RuntrajError as error:
       print(f"runtraj stopped: {error}")

Each one also subclasses the builtin that describes it. A
:class:`~runtraj.exceptions.SimulationError` is a ``RuntimeError``, and a
:class:`~runtraj.exceptions.ProgramNotFoundError`, raised when HYSPLIT's or
FLEXPART's program is not there, is a ``FileNotFoundError``.
A :class:`~runtraj.exceptions.SchedulerError`, raised when ``sbatch``, ``qsub``
or ``kubectl`` refuses a job or is missing, is a ``RuntimeError``.
A :class:`~runtraj.exceptions.MeteorologyError`, raised when a met's files
cannot be found, is both. An ``except`` for the builtin catches it too. Plain input checks, such as
a negative particle count, raise ``ValueError``.

Base class
----------

.. autosummary::
   :toctree: _api
   :nosignatures:

   runtraj.RuntrajError

Failed runs
-----------

A worker records a :class:`~runtraj.exceptions.SimulationError` as a failed
simulation (:attr:`runtraj.Simulation.failure`). Its ``reason`` is a short
name for the cause, one of :class:`~runtraj.exceptions.FailureReason` for
every transport model, such as ``MET_COVERAGE``, ``NO_PARTICLE_DATA``, or
``TIMEOUT``. Every reason, with what to do about it, is in the failure
table of :doc:`hysplit`. Two of them come from runtraj itself and can end a
run of any transport model: ``RELEASE_REFUSED``, a release the model's
``check_releases`` refused before the run, and ``NO_RELEASE_ROWS``.

.. autosummary::
   :toctree: _api
   :nosignatures:

   runtraj.exceptions.SimulationError
   runtraj.exceptions.MeteorologyError
   runtraj.exceptions.FailureReason

Stopped runs
------------

A run on ``cpus`` above 1 raises :class:`~runtraj.exceptions.WorkerDiedError` when a
worker process is killed outright, as the out-of-memory killer does. It is not
a failed simulation: nothing is recorded, and running again continues.

.. autosummary::
   :toctree: _api
   :nosignatures:

   runtraj.exceptions.WorkerDiedError

Setup
-----

A project does not open on a machine where a class its ``config.yaml``
names by import path is not installed
(:class:`~runtraj.exceptions.MissingClassError`, an ``ImportError``): a transport
model or a stage in another package. The message names the package to
install, and the ``runtraj`` commands exit with 2.

.. autosummary::
   :toctree: _api
   :nosignatures:

   runtraj.exceptions.MissingClassError
   runtraj.exceptions.ProgramNotFoundError
   runtraj.exceptions.SchedulerError

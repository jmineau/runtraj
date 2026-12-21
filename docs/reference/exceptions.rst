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
   :toctree: api
   :nosignatures:

   runtraj.RuntrajError

Failed runs
-----------

A worker records a :class:`~runtraj.exceptions.SimulationError` as a failed
simulation (:attr:`runtraj.Simulation.failure`). Its ``reason`` is a short
name for the cause, one of :class:`~runtraj.exceptions.FailureReason` for
every transport model, such as ``MET_COVERAGE``, ``NO_PARTICLE_DATA``, or
``TIMEOUT``. Two of them come from runtraj itself and can end a
run of any transport model: ``RELEASE_REFUSED``, a release the model's
``check_releases`` refused before the run, and ``NO_RELEASE_ROWS``.

.. autosummary::
   :toctree: api
   :nosignatures:

   runtraj.exceptions.SimulationError
   runtraj.exceptions.MeteorologyError
   runtraj.exceptions.FailureReason

.. _failure-reasons:

Failure reasons
---------------

Each reason, what it means, and what to do. Where a model differs, the
row says so. HYSPLIT's messages behind ``MET_COVERAGE`` and
``RELEASE_REFUSED`` are in :doc:`hysplit` ("Failure messages").

.. list-table::
   :header-rows: 1
   :widths: 25 75

   * - Reason
     - What happened, and what to do
   * - ``MET_COVERAGE``
     - The meteorology does not cover the run, and the message names the
       file or the hours. Download or crop the file again, or add the
       missing hours (:doc:`/guides/meteorology`). ``runtraj check`` finds
       a missing file before a run.

       - HYSPLIT: also a file that is damaged, a warning in its log, and
         particles that stopped inside the met's domain
         (:ref:`hysplit-met-coverage`). A release outside the met's grid
         fails this way too.
       - FLEXPART: raised before FLEXPART starts, when a file the run needs
         is missing, or the run ends on the first or last file of the
         folder. FLEXPART's met is not checked after the run, and a release
         outside the met's grid fails as ``EXIT_STATUS``.
   * - ``VARYING_MET_INTERVAL``
     - HYSPLIT only. The met files do not all have the same time step, such
       as hourly and 3-hourly files mixed in one directory. Keep one
       product per met.
   * - ``NO_PARTICLE_DATA``
     - The transport model ran but wrote no particles. Read the log
       (``sim.log``): it usually says why. For FLEXPART it wrote no
       ``partoutput`` file, or one that
       :func:`~runtraj.models.flexpart.read_partoutput` refuses.
   * - ``NO_CONCENTRATION_DATA``
     - HYSPLIT's concentration mode wrote no file for a grid, one with no
       sample, or one with fewer samples than the run holds. A
       ``sampling_interval`` longer than the run gives no sample; for
       anything else, read the log.
   * - ``NO_TRAJECTORIES_DATA``
     - HYSPLIT's trajectory mode wrote no ``tdump`` file, or one with no
       row. Read the log.
   * - ``NO_RELEASE_ROWS``
     - Where the particles of a column or multipoint release started is
       not known. HYSPLIT and FLEXPART write no row at ``age = 0``, so
       runtraj works it out
       (:func:`~runtraj.models.hysplit.releases.release_rows`,
       :meth:`~runtraj.models.flexpart.FlexpartModel.release_rows`), and a
       particle it cannot place fails the run; the message says why.
       Another transport model fails this way when it writes no row at
       ``age = 0`` and gives no ``release_rows`` (:doc:`particles`).
   * - ``FORTRAN_RUNTIME_ERROR``
     - HYSPLIT stopped with a Fortran error, which the message names. Read
       the log and the kept workdir's ``MESSAGE`` file.
   * - ``PARTICLE_LIMIT``
     - HYSPLIT reached ``maxpar`` before every location of a multipoint
       release got its particles, so the last ones would have fewer or
       none. Leave ``maxpar`` unset, or raise it (:doc:`/guides/releases`).
   * - ``EXIT_STATUS``
     - The transport model was killed by a signal, or ended with an error.
       The message names the signal or the status, and the log ends with
       its last lines. A ``SIGKILL`` that nothing in runtraj sent is often
       the kernel's out-of-memory killer: ask for more memory per task, or
       run fewer releases at once. The particles it had written are not
       kept, and running again runs the simulation again.

       - HYSPLIT: ``hycs_std`` exited with a non-zero status, and its log
         holds no other known message.
       - FLEXPART: it exited with a non-zero status, or with 0 without its
         closing line (it ends some failed runs with 0). A release outside
         the met's grid ends this way: FLEXPART drops the release and stops
         with ``NO PARTICLE RELEASES ARE DEFINED``. ``runtraj check`` lists
         it as ``met_domain``.
   * - ``RELEASE_REFUSED``
     - The transport model would run the release or a setting wrong, or
       not at all, so runtraj refuses it before the model starts
       (``runtraj check`` lists it too).

       - HYSPLIT: a multipoint release whose points share a location, a
         column release in the trajectory mode, or a setting this HYSPLIT
         version gets wrong (:ref:`hysplit-refusals`).
       - FLEXPART: a multipoint release with more points than ``numpar``:
         raise ``numpar`` to at least the number of points.
   * - ``TIMEOUT``
     - The run took longer than ``timeout`` under ``execution:``. Raise it,
       or look for a slow node or a met file read over a slow filesystem.
   * - an error's name
     - Any other error is recorded by its class, such as ``ValueError``,
       with its traceback. That is usually a bug or a setup problem worth
       reporting.

Stopped runs
------------

A run on ``cpus`` above 1 raises :class:`~runtraj.exceptions.WorkerDiedError` when a
worker process is killed outright, as the out-of-memory killer does. It is not
a failed simulation: nothing is recorded, and running again continues.

.. autosummary::
   :toctree: api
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
   :toctree: api
   :nosignatures:

   runtraj.exceptions.MissingClassError
   runtraj.exceptions.ProgramNotFoundError
   runtraj.exceptions.SchedulerError

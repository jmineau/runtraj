runtraj For FLEXPART Users
==========================

If you run FLEXPART 11 to find where air came from or where a release went,
runtraj runs the FLEXPART you built, from Python. It writes ``COMMAND``,
``RELEASES``, ``OUTGRID``, ``PARTOPTIONS``, ``AVAILABLE`` and ``pathnames``
from a few settings, runs the executable, and returns every particle's
position at every output time as a pandas table. For many release times and
places, and for the same runs under other settings, a project runs them
all, on your computer or as a job array on a scheduler (Slurm, PBS or
Kubernetes), and keeps the particles of each set of settings in a folder of
its own. :doc:`flexpart` says how to set a project up, which met it runs on
and what threads do to a result; this page says where each line of
FLEXPART's files comes from.

FLEXPART's words in runtraj
---------------------------

.. list-table::
   :header-rows: 1
   :widths: 45 55

   * - In FLEXPART
     - In runtraj
   * - One ``&RELEASE`` group, a point at one time
     - A :class:`~runtraj.PointRelease`
   * - A ``&RELEASE`` group with ``Z1`` below ``Z2``
     - A :class:`~runtraj.ColumnRelease`
   * - Several ``&RELEASE`` groups at one time
     - A :class:`~runtraj.MultiPointRelease`
   * - ``ZKIND``, heights above ground (1) or above sea level (2)
     - The release's ``height_ref``, ``"agl"`` or ``"msl"``
   * - The settings of one ``COMMAND`` file
     - A variant, a named set of settings
   * - The ``AVAILABLE`` file
     - Written for each run from the met folder's GRIB files
   * - ``partoutput_*.nc``
     - The particle table, one row per particle per output time

One run
-------

:func:`runtraj.run_trajectories` runs FLEXPART once and returns the
particles. Here 100 particles are followed 12 hours back from 10 m above
ground:

.. code-block:: python

   import runtraj

   release = runtraj.PointRelease(
       time="2023-06-01 18:00", longitude=-111.848, latitude=40.766, height=10
   )
   particles = runtraj.run_trajectories(
       release,
       "/path/to/era5",               # a folder of GRIB files
       model="flexpart",
       directory="/path/to/flexpart", # your FLEXPART checkout
       n_hours=-12,
       numpar=100,
       workdir="run",                 # keep FLEXPART's files
   )

With ``workdir`` the folder keeps what FLEXPART read and wrote:
``pathnames`` and ``AVAILABLE``, the ``options`` folder, ``met`` with links
to the GRIB files of the run's hours, and ``output`` with FLEXPART's
``partoutput_*.nc``. The table has the same columns as HYSPLIT's
(:doc:`particles`), so the same code reads either.

Where each ``COMMAND`` line comes from
--------------------------------------

The settings you can give keep the names they have in ``COMMAND``, in
lowercase (:doc:`../reference/configuration` describes each):

.. list-table::
   :header-rows: 1
   :widths: 40 60

   * - Line
     - Comes from
   * - ``LDIRECT``
     - The sign of ``n_hours``: -1 for a backward run
   * - ``IBDATE``, ``IBTIME``, ``IEDATE``, ``IETIME``
     - The release's time and ``n_hours``
   * - ``LOUTSTEP``, ``LOUTAVER``, ``LRECOUTSTEP``, ``LRECOUTAVER``
     - ``loutstep``, 3600 s unless set: the time between rows of a particle
   * - ``LSYNCTIME``, ``LOUTSAMPLE``, ``LRECOUTSAMPLE``
     - ``lsynctime``, 900 s unless set
   * - ``CTL``, ``IFINE``
     - ``ctl`` (-5) and ``ifine`` (4)
   * - ``LCONVECTION``, ``LTURBULENCE``, ``LSUBGRID``, ``CBLFLAG``
     - The settings of the same names: 1, 1, 0 and 0 unless set
   * - ``NXSHIFT``
     - The met files: 359 for ERA5 that goes round the earth, FLEXPART's
       own default, and 0 for a crop

runtraj fixes the others, because it reads particles and nothing else:

.. list-table::
   :header-rows: 1
   :widths: 40 60

   * - Line
     - Fixed at
   * - ``IPOUT``, ``LNETCDFOUT``
     - 1: particle output, as NetCDF
   * - ``IOUT``, ``IFLUX``, ``NESTED_OUTPUT``, ``SFC_ONLY``, ``LINIT_COND``, ``LCMOUTPUT``
     - 0: no gridded output of any kind
   * - ``IOUTPUTFOREACHRELEASE``
     - 1, without which FLEXPART refuses a backward run
   * - ``IND_SOURCE``, ``IND_RECEPTOR``
     - 1: mass units, which no particle column depends on
   * - ``IPIN``, ``LOUTRESTART``
     - 0 and -1: no restart, read or written
   * - ``MDOMAINFILL``, ``MQUASILAG``, ``LAGESPECTRA``, ``LTURBULENCE_MESO``, ``LOGVERTINTERP``
     - 0
   * - ``MAXTHREADGRID``, ``MAXFILESIZE``
     - 1 and 10000

A ``COMMAND`` option that is fixed here can become a setting when you need
it: `open an issue <https://github.com/jmineau/runtraj/issues>`_.

``RELEASES``, ``OUTGRID`` and the other files
---------------------------------------------

``RELEASES``
   One species, a passive air tracer (the checkout's ``SPECIES_AIRTRACER``),
   with ``MASS`` 1. Every ``&RELEASE`` group starts and ends at the
   release's time (``IDATE1`` = ``IDATE2``), so the particles start
   together. A point release is one group with ``PARTS`` = ``numpar``. A
   column release is ``numpar`` groups of one particle each, in slabs of
   equal depth from ``bottom`` to ``top``. A multipoint release is one
   group for each point, with ``numpar`` shared between them as evenly as it
   goes (:doc:`releases`, "How particles are released").

``OUTGRID``
   One cell of 1 degree around the release. FLEXPART reads the file even
   with gridded output off, and writes nothing to it.

``PARTOPTIONS``
   Position, and the met at each particle that the table holds:
   ``LONGITUDE``, ``LATITUDE``, ``HEIGHT``, ``MIXINGHEIGHT``, ``DENSITY``,
   ``PRESSURE``, ``TOPOGRAPHY``, ``TEMPERATURE`` and ``QV``. Every other
   field is off.

``AVAILABLE`` and ``pathnames``
   The GRIB files the run needs, by the valid time runtraj read from each,
   and the four relative paths of the workdir. FLEXPART keeps a path to 120
   characters, which is why it runs inside the workdir.

:doc:`../reference/flexpart` has the functions that write each file.

What differs from HYSPLIT in runtraj
------------------------------------

The other guides are written with HYSPLIT's settings in their examples.
Where FLEXPART differs, each says so:

- **Repeating a run and ensembles**: no ``seed``; ``threads`` decides
  (:doc:`flexpart`, "Repeating a run").
- **Releases**: the particles of a column or multipoint release
  (:doc:`releases`, "How particles are released").
- **The particle table**: the first row of a particle, and the time between
  rows (:doc:`particles`).
- **Met**: GRIB files from flex_extract in place of ARL files, and no
  download (:doc:`flexpart`, "Meteorology").
- **Concentration grids and single trajectories** are HYSPLIT's only
  (:doc:`concentration`, :doc:`trajectories`).

What runtraj leaves to other tools
----------------------------------

runtraj reads FLEXPART's particle output. FLEXPART's gridded output
(concentrations, source-receptor sensitivities, fluxes), nested output
grids, domain-filling runs, restarts, deposition and species other than the
air tracer come from FLEXPART run on its own, and flex_extract retrieves
the met.

When a run fails, ``project.status()`` gives its reason and ``sim.log``
FLEXPART's output from it. What each reason means for FLEXPART is in
:ref:`failure-reasons`.

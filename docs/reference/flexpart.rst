FLEXPART Integration
====================

.. A module target for :mod: links. In the py: form autosummary ignores it, and
   currentmodule None keeps the full names below from being read relative to it.

.. py:module:: runtraj.models.flexpart

.. py:currentmodule:: None

A variant with ``model: flexpart`` runs `FLEXPART 11
<https://www.flexpart.eu>`_ instead of HYSPLIT. The worker gets it as
:class:`runtraj.models.flexpart.FlexpartModel` (see :doc:`plugins`), which
picks the GRIB files a release needs, writes FLEXPART's input files, runs
the executable you built, and reads the particles it writes. How to build
FLEXPART, which met it runs on, and how its threads change a result are in
:doc:`../guides/flexpart`; this page lists the files and the particles.

What a run does
---------------

FLEXPART keeps each path to 120 characters, so it runs inside the workdir
with relative paths, and the met files it needs are linked into ``met/``
there: every file from the last at or before the run's start to the first
at or after its end, and one more when the run ends exactly on a file, the
one before it for a backward run (:doc:`meteorology`, "The met steps a run
needs"). A run that ends on the first or last file of the folder fails
before FLEXPART starts, as ``MET_COVERAGE``. runtraj writes ``COMMAND``, ``RELEASES``, ``PARTOPTIONS``,
``OUTGRID``, ``AVAILABLE`` and ``pathnames`` for each release, with
particle output every ``loutstep`` seconds and no gridded output. The
settings in the ``flexpart`` block keep the names they have in ``COMMAND``
(:doc:`configuration`).

A column release is ``numpar`` releases of one particle each, stacked from
the bottom up, and a multipoint release is one release for each point with
the particles shared between them, so ``numpar`` is at least the number
of points (``runtraj check`` lists a release that has more).

FLEXPART ends some failed runs with exit status 0, so a run counts as
complete only when its output ends with FLEXPART's closing line. Its
output is the simulation's log. A run that fails records a reason
(:ref:`failure-reasons`).

The particles
-------------

:func:`runtraj.models.flexpart.read_partoutput` reads FLEXPART's
``partoutput_*.nc`` files into the particle table (:doc:`particles`), and
reads a run made outside runtraj too. Beside ``lon``, ``lat`` and ``zagl``,
the table has FLEXPART's values at each particle under the same readable
names as HYSPLIT's:

.. list-table::
   :header-rows: 1

   * - Column
     - FLEXPART's name
     - Unit
     - What it is
   * - ``mixed_layer_height``
     - ``hmix``
     - m
     - Height of the mixed layer above ground.
   * - ``density``
     - ``rho``
     - kg m\ :sup:`-3`
     - Air density.
   * - ``pressure``
     - ``prs``
     - hPa
     - Pressure (FLEXPART writes Pa).
   * - ``temperature``
     - ``T``
     - K
     - Air temperature at the particle. HYSPLIT 5.3.0 and later write the
       virtual temperature under this name (:doc:`particles`).
   * - ``specific_humidity``
     - ``sh``
     - kg kg\ :sup:`-1`
     - Specific humidity.
   * - ``terrain_height``
     - ``to``
     - m
     - Height of the terrain above sea level.

Two things differ from a HYSPLIT table:

- **A particle's first row is one output step after its release**,
  ``loutstep`` seconds, where HYSPLIT's is one time step after. FLEXPART
  skips a particle in the step it is released, so like HYSPLIT it writes no
  row at ``age = 0``.
  FLEXPART numbers particles in the order it releases them, so for a column
  or multipoint release ``release_height`` comes from the particle's number:
  particle *k* of a column starts in slab *k*, and a multipoint release's
  points take their particles in turn
  (:meth:`~runtraj.models.flexpart.FlexpartModel.release_rows`).
- **In a run on GFS made outside runtraj,** ``pressure`` **and** ``density``
  **near the ground are those of the lowest pressure level above the
  terrain.** At a site at 1767 m where
  GFS's surface pressure was 817 hPa, FLEXPART's ``pressure`` at the ground was
  about 792 hPa.

API
---

.. autosummary::
   :toctree: api
   :nosignatures:

   runtraj.models.flexpart.FlexpartModel
   runtraj.models.flexpart.FlexpartConfig
   runtraj.models.flexpart.FlexpartMetConfig
   runtraj.models.flexpart.flexpart_version
   runtraj.models.flexpart.read_partoutput
   runtraj.models.flexpart.PARTICLE_COLUMNS
   runtraj.models.flexpart.model.run_flexpart
   runtraj.models.flexpart.inputs.write_inputs
   runtraj.models.flexpart.inputs.command
   runtraj.models.flexpart.inputs.releases
   runtraj.models.flexpart.inputs.outgrid
   runtraj.models.flexpart.inputs.partoptions
   runtraj.models.flexpart.inputs.available
   runtraj.models.flexpart.met.catalog
   runtraj.models.flexpart.met.files_for
   runtraj.models.flexpart.met.holds_grib
   runtraj.models.flexpart.met.grib_bounds
   runtraj.models.flexpart.met.grib_grid
   runtraj.models.flexpart.met.grib_valid_time
   runtraj.models.flexpart.met.nxshift
   runtraj.models.flexpart.met.open_era5

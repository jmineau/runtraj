The Particle Table
==================

.. currentmodule:: runtraj.particles

A transport model run gives one table: a row per particle per output step.
Everything after the run reads it: the stages, the plots, and the particle
files in the output directory. ``sim.particles`` and
:func:`runtraj.run_trajectories` return it as a pandas DataFrame.
:doc:`layout` says how a particle file stores it.

Every table has five columns, :data:`PARTICLE_SCHEMA`:

.. list-table::
   :header-rows: 1
   :widths: 14 22 64

   * - Column
     - Units
     - Meaning
   * - ``particle``
     - none
     - Particle number, from 1 to ``numpar``. A particle keeps its number
       for the whole run. HYSPLIT calls it ``indx``. Stored and read back
       as int32.
   * - ``age``
     - s
     - Time since release. Negative for a backward run, positive for a
       forward one. HYSPLIT calls it ``time`` and writes it in minutes,
       which runtraj reads as seconds. Stored and read back as
       whole seconds, int32.
   * - ``lon``
     - degrees east
     - Longitude of the particle (HYSPLIT's ``long``).
   * - ``lat``
     - degrees north
     - Latitude of the particle (HYSPLIT's ``lati``).
   * - ``zagl``
     - m
     - Height of the particle above ground.

The float columns, ``lon``, ``lat``, ``zagl``, and any others a model adds, are
float32 or float64, as the transport model computed them, and a particle
file stores them that way: HYSPLIT's are float64 (rounding positions
to float32 can move a particle across a grid-cell edge), FLEXPART's float32.
:func:`~runtraj.read_particles` and
:meth:`~runtraj.output.Output.table` give every float column back as
float64, whatever a file stores, so a table does not depend on which
file was read first; ``particle`` and ``age`` are int32 in a file and in a
table, as ``trajectory`` and ``age`` are in a trajectory table. ``age``
is whole seconds, the unit FLEXPART counts in, so an output step under a minute is kept as it is; a model whose
output times are not whole seconds from the release cannot write
particles (:func:`~runtraj.particles.write_particles` raises).

The release row
---------------

A model should write each particle's release as a row at ``age = 0``. That
row is where the particle started, so it says which release point of a
multipoint release the particle left from, and which slab of a column
release (:func:`add_release_heights`). A model that writes no such row
says where each particle started through its ``release_rows``
(:class:`~runtraj.models.TransportModel`); without either, a column or
multipoint release fails with the reason ``NO_RELEASE_ROWS``.

HYSPLIT writes no release row in any version: its first row is one time step after
release. Its ``release_rows`` matches each particle to a release point from
its first position, and takes a column's particles to be released bottom to
top in ``particle`` order, a column for each minute of ``emisshrs``
(:func:`~runtraj.models.hysplit.releases.release_rows`). A column's slab
is the one its ``release_rows`` gives, from the particle's number, even for a
model that writes release rows: a particle does not start at the height its
release row reports (HYSPLIT scales it by the terrain a minute downwind of the
source), so near a slab's edge the row can fall in the next slab, which would
hold two particles while its own holds none.
FLEXPART writes no release row either: its first row is one output step
after release. Its ``release_rows`` reads where each particle started from
its number, in the order FLEXPART released them (:doc:`flexpart`).

Columns the model adds
----------------------

HYSPLIT writes the variables in ``varsiwant``, which takes HYSPLIT's
lowercase four-letter codes; each becomes a column under a readable name
(:data:`runtraj.models.hysplit.config.PARTICLE_COLUMNS`). ``indx``,
``time``, ``long``, ``lati`` and ``zagl`` are the columns above. The config
refuses any other code when it is read. The name says the quantity, and
where it is taken when that is not at the particle:

.. list-table::
   :header-rows: 1
   :widths: 24 10 16 50

   * - Column
     - HYSPLIT
     - Units
     - Meaning
   * - ``vertical_wind_std``
     - ``sigw``
     - m s⁻¹
     - Standard deviation of the vertical wind at the particle.
   * - ``lagrangian_timescale``
     - ``tlgr``
     - s
     - Lagrangian time scale of the vertical wind at the particle.
   * - ``terrain_height``
     - ``zsfc``
     - m
     - Terrain height above sea level under the particle. ``zagl +
       terrain_height`` is the particle's height above sea level.
   * - ``cloud_index``
     - ``icdx``
     - none
     - Where the convection scheme put the particle: 1 in an updraft, 2
       in the environment, 3 in a downdraft.
   * - ``near_surface_temperature``
     - ``temp``
     - K
     - Temperature at the lowest model level under the particle, the same
       for every particle over one place.
   * - ``temperature``
     - ``temz``
     - K
     - Temperature at the particle. HYSPLIT before 5.3.0 writes the air
       temperature; 5.3.0 and later write :math:`p / (\rho R_d)` from
       ``pressure`` and ``density``, which is the virtual temperature.
   * - ``pressure``
     - ``pres``
     - hPa
     - Pressure at the particle.
   * - ``density``
     - ``dens``
     - kg m⁻³
     - Air density at the particle. HYSPLIT before 5.3.0 writes the
       density of the dry air; 5.3.0 and later the density of the moist
       air, from the virtual temperature.
   * - ``relative_humidity``
     - ``rhfr``
     - fraction
     - Relative humidity at the particle, from 0 to 1.
   * - ``specific_humidity``
     - ``sphu``
     - kg kg⁻¹
     - Specific humidity at a model level near the particle, not
       interpolated to its height.
   * - ``mixed_layer_height``
     - ``mlht``
     - m
     - Mixed-layer height above ground, the mean of the two met times
       around the step.
   * - ``vertical_wind``
     - ``wout``
     - m s⁻¹
     - Mean vertical wind at the particle.
   * - ``flux_sensitivity``
     - ``foot``
     - ppm per (µmol m⁻² s⁻¹)
     - The particle's sensitivity to surface fluxes, summed over the
       output step while it was below ``veght``: HYSPLIT's ``foot``, the
       particle's share of the footprint elements of Lin et al. (2003).
       HYSPLIT computes it with ``ICHEM=8``.
   * - ``surface_layer_time``
     - ``samt``
     - s
     - Time the particle spent below ``veght`` during the step. HYSPLIT
       writes it in minutes; runtraj reads it as seconds, as it does
       ``age``.
   * - ``mass_correction``
     - ``dmas``
     - none
     - The particle's weight as HYSPLIT changed it for mass violation in
       the wind fields; 1 at release.
   * - ``sensible_heat_flux``
     - ``shtf``
     - W m⁻²
     - Sensible heat flux at the ground under the particle; 0 when the
       met files have none.
   * - ``latent_heat_flux``
     - ``whtf``
     - W m⁻²
     - Latent heat flux at the ground under the particle.
   * - ``downward_shortwave``
     - ``dswf``
     - W m⁻²
     - Downward shortwave flux at the ground under the particle. HYSPLIT
       fills it from 5.2.0 (:doc:`hysplit`).
   * - ``total_cloud_cover``
     - ``tcld``
     - the met files'
     - Total cloud cover under the particle, as the met files hold it
       (HYSPLIT takes it as percent); NaN when they have none.
   * - ``low_cloud_cover``
     - ``lcld``
     - the met files'
     - Low cloud cover under the particle, as the met files hold it
       (HYSPLIT takes it as percent); NaN when they have none.
   * - ``rain_rate``
     - ``rain``
     - m min⁻¹
     - Precipitation rate at the ground under the particle.
   * - ``convective_rain_rate``
     - ``crai``
     - m min⁻¹
     - Convective precipitation rate at the ground under the particle;
       -0.9 when the met files have none.
   * - ``convection_limit_height``
     - ``zloc``
     - m
     - Limit of convection height at the met grid point nearest the
       particle; NaN where the met files have none.
   * - ``convective_displacement``
     - ``zcfx``
     - m
     - Vertical displacement by convective flux along the trajectory,
       summed over the steps (the Grell scheme, ``capemin: -2``). HYSPLIT
       reads this code only: ``zfx1`` stops it, and the config refuses
       it.

FLEXPART writes ``mixed_layer_height``, ``density``, ``pressure``,
``temperature``, ``specific_humidity`` and ``terrain_height`` at each
particle, and no other column of this table. :doc:`flexpart` lists them
and where they differ from HYSPLIT's.

A table holds only these names: a particle file written under HYSPLIT's
codes (``foot``, ``mlht``, ...) is read with those columns as they are.

Columns runtraj adds
--------------------

``release_height``
   Release height of each particle, in meters in the release's own
   vertical reference, for column and multipoint releases
   (:func:`add_release_heights`). For a column it is the center of the
   particle's slab, the part of the column the particle stands for.

``time``
   The time of each row, in UTC: the release time plus ``age``. It is
   not stored; reading a particle file adds it, and so does
   :func:`runtraj.run_trajectories`. HYSPLIT starts a release at the
   minute, so for a release time with seconds a HYSPLIT particle was up
   to 59 s earlier than its ``time`` says.

``weight``
   How much each row counts, written by the particle transforms
   (:doc:`transforms`), which multiply it; 1 where none has run. It is not
   stored: a stage applies its transforms when it reads the particles, and
   multiplies what it makes from a row by the row's weight. Pressure
   weighting and an averaging kernel also add ``pressure_weight``,
   ``release_pressure`` and ``ak_weight``.

Checking a table
----------------

.. autosummary::
   :toctree: api
   :nosignatures:

   PARTICLE_SCHEMA
   check_particles

A result file's release
-----------------------

A stage that writes a Parquet file of its own records the release in the
file's metadata with :func:`~runtraj.particles.release_metadata`, and
:func:`~runtraj.particles.stored_release` reads it back from the file's
schema metadata. Neither names the metadata key, which is runtraj's.

.. autosummary::
   :toctree: api
   :nosignatures:

   release_metadata
   stored_release

After a run
-----------

After a run runtraj adds the release heights to any model's particles.
That, with the columns the model wrote, is what a particle file stores and
``sim.particles`` returns: a model that writes no ``flux_sensitivity`` has
none there.

.. autosummary::
   :toctree: api
   :nosignatures:

   add_release_heights

Met columns for a model that writes only positions
--------------------------------------------------

.. module:: runtraj.sampling

A transport model that writes only positions leaves out the columns
HYSPLIT writes from the met. :func:`sample_met` reads ``mixed_layer_height``,
``density``, ``pressure`` and ``terrain_height`` from the met files at each particle's position and
time, as HYSPLIT reads them. Give it the files the run read and the top of
its domain, which a stored run records:

.. code-block:: python

   import runtraj
   from runtraj.sampling import sample_met

   meta = runtraj.particles.particles_metadata(sim.path("particles"))
   sampled = sample_met(
       sim.particles.drop(columns=["mixed_layer_height", "density"]),
       meta.met_files,
       columns=["mixed_layer_height", "density"],
       z_top=meta.settings["z_top"],
   )

The sampled values differ a little from HYSPLIT's own columns, by the
amounts under :func:`sample_met`'s Notes. ``mixed_layer_height`` from
:func:`sample_met` is the met's ``PBLH``. A transport model may find the mixed layer from
the met's profile instead: HYSPLIT does by default (``kmixd: 3``), and
FLEXPART does on ERA5. :func:`calc_pbl_height` finds the mixed layer the
way the run did; give it the run's ``method`` (unset, it is ``"hysplit"`` for
HYSPLIT's particles and refused for another model's). Both functions read
the transport model from ``particles.attrs["transport_model"]``, which a
run's particles and a particle file record: :func:`sample_met` samples
HYSPLIT's particles on HYSPLIT's internal levels and another model's on the
met's own levels, unless ``z_top`` says otherwise.

.. code-block:: python

   from runtraj.sampling import calc_pbl_height

   height = calc_pbl_height(sim.particles, meta.met_files)  # HYSPLIT, kmixd: 3
   height = calc_pbl_height(sim.particles, meta.met_files, method="hysplit_temperature")  # kmixd: 1
   height = calc_pbl_height(particles, met, method="flexpart")  # FLEXPART on ERA5

HYSPLIT's internal levels, which the sampling is done on, depend on its
version when the top is below about 1.1 km (5.4.0 changed them). A HYSPLIT
run prints the ones it used in its ``MESSAGE`` file, and runtraj records
them with the particles: ``sim.particles.attrs["internal_grid"]`` is
``(nlvl, aa, bb, cc)``, where level ``k`` is ``aa k**2 + bb k + cc`` meters.
Both functions use it when the particles have it, so a run is sampled on its
own levels, whatever its version, and a filter or a dropped column keeps it.
Particles with none (a file written before it was recorded, another
transport model's, or a table you made) get the levels of HYSPLIT 5.4.0 and
later for *z_top*.

Met files that are not ARL files, such as GRIB, are read as one Dataset in
:func:`arlmet.open_dataset`'s layout, the way a converter in
``arlmet.converters`` writes it. Both functions take that Dataset in
place of the files, and sample it as they would sample the ARL file
:func:`arlmet.write_dataset` would write from it. The met of a transport
model that reads such files opens them for you: a variant's
``met_config.open(files, bounds)`` (:meth:`runtraj.models.MetConfig.open`)
returns the Dataset, cropped to where the particles are, or the paths of
ARL files as they are (HYSPLIT's).

.. autosummary::
   :toctree: api
   :nosignatures:

   sample_met
   calc_pbl_height

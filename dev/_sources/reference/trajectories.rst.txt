Trajectories
============

.. module:: runtraj.trajectories

A transport model in a trajectory mode, such as HYSPLIT's ``mode:
trajectory`` (:doc:`../guides/trajectories`), follows single air parcels
with the mean wind and no turbulence. Its result is the ``trajectories``
type (:doc:`concentration` lists the types): one table per release, a row
for each trajectory at each output time. ``sim.trajectories`` reads one
simulation's and :meth:`runtraj.Project.trajectories` many.

.. list-table::
   :header-rows: 1
   :widths: 18 18 64

   * - Column
     - Units
     - Meaning
   * - ``trajectory``
     -
     - The trajectory's number in its release, from 1: a point release
       starts one, and a multipoint release one from each point, in the
       order of the points. Stored as int32.
   * - ``time``
     - UTC
     - When the row is, without a time zone, as in the particle table.
   * - ``age``
     - s
     - Time since the release, negative in a backward run. Each
       trajectory has a row at ``age = 0``, where it started. Stored as
       int32.
   * - ``lon``, ``lat``
     - degrees
     - Where the trajectory is.
   * - ``zagl``
     - m
     - Its height above ground.

A model adds a column for each value it writes along the trajectory.
HYSPLIT always writes ``pressure``, and one more for each ``tm_`` setting that
is 1:

.. list-table::
   :header-rows: 1
   :widths: 22 14 14 50

   * - Column
     - Setting
     - Units
     - Meaning (HYSPLIT's label in its file)
   * - ``pressure``
     - always
     - hPa
     - Pressure (``PRESSURE``).
   * - ``potential_temperature``
     - ``tm_tpot``
     - K
     - Potential temperature (``THETA``). Also written when the vertical
       motion is isentropic (``w_option: 2``).
   * - ``temperature``
     - ``tm_tamb``
     - K
     - Air temperature at the trajectory (``AIR_TEMP``).
   * - ``rain_rate``
     - ``tm_rain``
     - m min⁻¹
     - Precipitation rate at the ground (``RAINFALL``, which HYSPLIT
       writes in mm per hour).
   * - ``mixed_layer_height``
     - ``tm_mixd``
     - m
     - Mixed-layer depth (``MIXDEPTH``).
   * - ``relative_humidity``
     - ``tm_relh``
     - fraction
     - Relative humidity, from 0 to 1 (``RELHUMID``, which HYSPLIT writes
       in percent).
   * - ``specific_humidity``
     - ``tm_sphu``
     - kg kg⁻¹
     - Specific humidity (``SPCHUMID``, which HYSPLIT writes in g/kg).
   * - ``water_vapor_mixing_ratio``
     - ``tm_mixr``
     - kg kg⁻¹
     - Water vapor mixing ratio (``H2OMIXRA``, which HYSPLIT writes in g/kg).
   * - ``terrain_height``
     - ``tm_terr``
     - m
     - Terrain height above sea level (``TERR_MSL``). ``zagl +
       terrain_height`` is the trajectory's height above sea level.
   * - ``downward_shortwave``
     - ``tm_dswf``
     - W m⁻²
     - Downward shortwave flux (``SUN_FLUX``).

The values are HYSPLIT's, as its file holds them, to one decimal (three
for ``lon`` and ``lat``). A column that shares its name with a particle
column (:doc:`particles`) is in the particle table's unit: runtraj converts
``rain_rate``, ``relative_humidity``, ``specific_humidity`` and
``water_vapor_mixing_ratio`` from HYSPLIT's (:data:`runtraj.models.hysplit.tdump.TDUMP_SCALE`).
``temperature`` here is the air temperature in every HYSPLIT version, where
a particle table's is the virtual temperature from HYSPLIT 5.3.0.

The table is not the particle table. It has no ``flux_sensitivity`` and no ``weight``,
the particle transforms do not run on it, and a stage that reads particles
is refused on a variant that makes trajectories.

The file of one release is Parquet, under ``trajectories/`` in the output
directory (:doc:`layout`), with the table's columns after a ``release``
column that holds the release id. Its metadata is a particle file's:
``runtraj:release``, ``runtraj:settings``, ``runtraj:met_files``,
``runtraj:hash`` and ``runtraj:version``.

.. autosummary::
   :toctree: api
   :nosignatures:

   TRAJECTORY_SCHEMA
   check_trajectories
   read_trajectories
   write_trajectories
   trajectories_from_table
   TRAJECTORIES_SUFFIX

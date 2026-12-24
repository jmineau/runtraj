Releases
========

A release is a place and time that particles start from, in either
direction. In a backward run, the usual one, the particles start at the
receptor, the place you measured, and are followed back in time toward the
sources that influenced it. In a forward run they start at the source and
are followed forward toward where the air goes. A release placed at a
measurement and followed backward is often called a *receptor*. Pick
the release type that matches how your instrument samples the air.

.. _release-source-receptor:

.. figure:: ../_static/release_source_receptor.svg
   :alt: A factory, the source, sits upwind on the left and a measurement
         tower, the receptor, downwind on the right. A backward run releases
         particles at the top of the tower and follows them back in time
         toward the factory. A forward run releases particles at the factory
         chimney and follows them forward in time toward the tower.
   :align: center
   :width: 100%

   A release is where the particles start. Filled dots: a backward run is
   released at the receptor. Hollow dots: a forward run is released at the
   source.

.. currentmodule:: runtraj

.. list-table::
   :header-rows: 1
   :widths: 25 40 35

   * - Release type
     - Use it for
     - You give it
   * - :class:`PointRelease`
     - An instrument sampling at one point, such as a tower inlet, a flask,
       or an aircraft or vehicle measurement
     - ``longitude``, ``latitude``, ``height``
   * - :class:`ColumnRelease`
     - An instrument measuring the vertical column above one spot, such as a
       ground-based spectrometer (TCCON, EM27/SUN)
     - ``longitude``, ``latitude``, ``bottom``, ``top``
   * - :class:`MultiPointRelease`
     - A slanted line of sight, such as a solar-tracking spectrometer or an
       off-nadir satellite sounding, or any set of
       release points at one time
     - ``longitudes``, ``latitudes``, ``heights`` (arrays)

Every release also needs a ``time`` in UTC. A timezone-aware time is
converted to UTC. A time is kept to the second, so soundings or 1 Hz
measurements seconds apart are separate releases; anything finer is
dropped. HYSPLIT takes its start time to the minute, so it starts a release
at 12:00:40 at 12:00, and two releases 40 s apart at one place run the same
way there; FLEXPART starts on the second. Heights are in meters above ground level. Pass
``height_ref="msl"`` to give them above mean sea level instead.

PointRelease
-------------

This is the most common type. Use it for a fixed surface site or an airborne
sample at one height.

.. ipython:: python

   import runtraj

   release = runtraj.PointRelease(
       time="2023-07-15 18:00:00",
       longitude=-111.848,
       latitude=40.766,
       height=10.0,          # meters above ground
   )

   @savefig releases_point.png width=5in
   release.plot.map();


ColumnRelease
--------------

Use it when the measurement covers a range of heights above one spot.
The particles are released evenly in height between ``bottom`` and
``top``.

.. ipython:: python

   release = runtraj.ColumnRelease(
       time="2023-07-15 18:00:00",
       longitude=-111.848,
       latitude=40.766,
       bottom=50.0,
       top=6000.0,
       height_ref="msl",
   )

   @savefig releases_column.png width=5in
   release.plot.map();

``bottom`` must be below ``top``. Above-ground heights cannot be negative.


MultiPointRelease
------------------

Use it when the instrument looks along a slanted path, so the air it
samples is spread out both horizontally and vertically. OCO-2 soundings and
other satellite views with a full line-of-sight geometry are examples.

.. ipython:: python

   import numpy as np

   release = runtraj.MultiPointRelease(
       time="2023-07-15 18:00:00",
       longitudes=np.linspace(-111.85, -111.80, 10),
       latitudes=np.linspace(40.76,  40.80,  10),
       heights=np.linspace(0.0,    8000.0, 10),
       height_ref="msl",
   )

   @savefig releases_multipoint.png width=5in
   release.plot.map();

The three arrays must have the same length. The release's ID is built from
a hash of its points, so listing the same points in another order gives the
same ID.

.. warning::

   With HYSPLIT, every point must have its own horizontal location. HYSPLIT
   treats consecutive release points at the same latitude and longitude as
   one vertical line source, and releases particles only between the last
   two heights. Stacking several heights at one location would silently drop
   all but the top segment, so HYSPLIT refuses such a release: ``runtraj
   check`` lists it, and its run fails with the reason ``RELEASE_REFUSED``.
   FLEXPART runs it, each point with its own particles.

   For a vertical column, use :class:`ColumnRelease`. For several separate
   heights at one location, run one :class:`PointRelease` per height (a
   distinct ``group`` in the CSV) and combine the results afterward.


Loading releases from a CSV file
---------------------------------

For more than a handful of releases, keep them in a CSV file. The simplest
form has one row per point release:

.. code-block:: text

   time,longitude,latitude,height
   2023-07-15 18:00:00,-111.848,40.766,10
   2023-07-15 19:00:00,-111.848,40.766,10

Write times in ISO 8601, such as ``2023-07-15 18:00:00`` or
``2023-07-15T18:00:00Z``, or as ``YYYYMMDDHHMM``, such as ``202307151800``
(``YYYYMMDDHHMMSS`` with seconds).
A time with an offset, such as ``2023-07-15T12:00:00-06:00``, is converted
to UTC; one without is taken as UTC. Other forms are refused, naming the
row: ``05/07/2023`` could be 5 July or 7 May.

Heights are in meters above ground. For heights above sea level, or to
mix the two in one file, add a ``height_ref`` column with ``agl`` or
``msl`` on each row. Each column has only the name shown here, in lower
case: a file with ``lat``, ``zagl``, ``altitude`` or ``Time`` is refused, naming the column
to use, since under another name the column would be kept as a label. An
``altitude`` column is above sea level as the word says, so the message tells you
to add ``height_ref`` of ``msl`` as well when that is what it holds. So is
a column under another name that holds only ``agl`` and ``msl``, such as
``alt_ref``: every height would be read as above ground.

To build a column or multipoint release, give its rows the same ``group``
value. Rows that share a ``group`` become one release, so they must also
share the same ``time``:

.. code-block:: text

   time,longitude,latitude,height,group
   2023-07-15 18:00:00,-111.848,40.766,0,1
   2023-07-15 18:00:00,-111.848,40.766,3000,1

Two rows at the same location make a :class:`ColumnRelease`. Rows at
different locations make a :class:`MultiPointRelease`.

Any other column is kept on the release in ``attrs``. A column is read as
numbers when every value in it is a plain number (digits, with a minus sign or
a fraction, no leading zero, plus sign or exponent) or a float written the way
Python writes it (``0.3333333333333333``, ``1e-05``; ``1E-05`` and ``1e-5``
are text), so ``elev > 1000`` works. A column of ``True`` and ``False`` is read
as booleans. Any other column is text: a ``site`` of ``001`` or ``1e5``, or a
column that mixes numbers and names, stays as written. A ``scene`` or
``site`` label you add to the file is also a column of
``project.releases`` and ``project.simulations``, so you can select
results by it with pandas:

.. code-block:: python

   sims = project.simulations
   sims[sims.scene == "A"]

   releases = project.releases          # one row per release
   releases[releases.site.isin(["WBB", "UOU"])]

A label may not be named like a column of ``releases.csv`` (``group``,
``longitude``, ``latitude``, ``height``, ``height_ref``, in any case, or
an old name such as ``lat``) or like a column
runtraj adds to those tables (``variant``, ``realization``, ``model``, ``state``, ``stage``, ``reason``,
``message``, a result type such as ``particles``, or the name of one of the
project's stages). Reading or adding such a release is an error that lists
the names.

For a release built from several rows, the first row's labels are used.
``project.release(release_id)`` returns the release itself. A project
reads ``releases.csv`` as a table and builds a release only when you ask
for it, so opening a project of a hundred thousand releases takes a second
or two. The file is still checked as it is read: a longitude out of range
or a column of equal heights is an error at once.
:func:`~runtraj.releases.releases_to_frame` gives releases back as one
table with a row per release point, in the same columns as the file.

A project's ``releases.csv`` is read automatically. To load another CSV,
use :func:`read_releases`, or pass the path to the project:

.. code-block:: python

   releases = runtraj.read_releases("my_releases.csv")
   project.add_releases("my_releases.csv")

Releases you add to a project later are appended to its ``releases.csv``
using the file's own columns. If a new release's
heights are above sea level and the file has no ``height_ref`` column, the
column is added.


How particles are released
--------------------------

``numpar`` is the number of particles released in each simulation.

- A :class:`PointRelease` releases all of them from its one location.
- A :class:`ColumnRelease` spreads them evenly from ``bottom`` to ``top``.
- A :class:`MultiPointRelease` divides them among its locations, and every
  location gets the same number: ``numpar // n`` for ``n`` locations, which
  HYSPLIT's rounding often raises by one. So a run can hold up to ``n``
  more particles than ``numpar``. With 1000 particles over 40 locations,
  each gets 26, 1040 in all; over 56 locations, each gets 17, 952 in all.

HYSPLIT stops releasing when it reaches ``maxpar`` and fills the locations
in order, so a ``maxpar`` set too low would leave the last locations with
fewer particles or none. Leave ``maxpar`` unset: runtraj then gives HYSPLIT
room for every location (``n * (numpar // n + 1)`` for a release of one time
step; a longer ``emisshrs`` releases a share at every one-minute step, and
HYSPLIT rounds each one up: 1000 particles over 3 locations and half an hour
give 12 x 3 x 30 = 1080). A run whose ``maxpar``
cuts a multipoint release short fails as ``PARTICLE_LIMIT``.

A release happens at one time, but HYSPLIT releases its particles over
``emisshrs`` hours, starting at that time. The default,
0.01 hours (36 seconds), is close to an instant, which is what a measurement
at one moment needs. For a source that emits over a period, or an instrument
that averages over one, set ``emisshrs`` to that period in hours:

.. code-block:: yaml

   models:
     hysplit:
       emisshrs: 1.0

The particles are then spread evenly over the hour. :doc:`choosing_settings`
lists the other settings HYSPLIT chooses for you.

FLEXPART releases exactly ``numpar`` particles, all at the release's time:
it has no ``maxpar`` and no ``emisshrs`` here. A :class:`ColumnRelease` puts
one particle in each of ``numpar`` slabs of equal depth from ``bottom`` to
``top``. A :class:`MultiPointRelease` shares ``numpar`` between its
locations as evenly as it goes, the first locations taking any extra: 1000
particles over 40 locations is 25 each, and over 56 locations 18 for the
first 48 and 17 for the rest. ``numpar`` must be at least the number of
locations, or ``runtraj check`` lists the release.

A :class:`ColumnRelease` released over more than a minute is a column of
particles every minute. With ``numpar: 1000`` and ``emisshrs: 0.5``, HYSPLIT
releases 34 particles a minute, each in one of 34 slabs from ``bottom`` to
``top``. HYSPLIT writes no rows at release time, so runtraj knows a
particle's start height only to within its slab, about 29 m in a 1000 m
column, against about 1 m for the default instant release.


Advanced: release heights for multipoint and slant releases
------------------------------------------------------------

Vertical weighting needs each particle's release height, the
``release_height`` column of the particles. HYSPLIT does not record which
release point a particle came from, so runtraj works it out from the first
row HYSPLIT writes for the particle. That row comes one timestep after
release, since HYSPLIT writes none at release. By then the wind
has moved the particle a few hundred meters, which can be more than the
spacing between the points of a slant column.

runtraj recovers release heights in this order:

1. If the release heights are all different and two points are closer
   than 1 km, as in a slant column, it matches particles by height. Height
   changes much less than horizontal position over one timestep, so this
   is accurate to about 20 m.
2. Otherwise it matches by horizontal position, which tells points more
   than 1 km apart reliably, whatever their heights. It warns when
   points that share a height are closer than 1 km, because the match
   cannot be trusted there.

FLEXPART needs no matching. It numbers particles in the order it releases
them, so a particle's number says which point, or which slab of a column,
it started from, however close the points are.


Working with releases in code
------------------------------

The rest of this page is for code that handles any type of release.

Shared interface
~~~~~~~~~~~~~~~~

All three classes have these members:

``release.id``
   A string of the form ``YYYYMMDDHHMM_{location}``, or
   ``YYYYMMDDHHMMSS_{location}`` when the time has seconds. It names the release's
   result files (:doc:`../reference/layout`), so two different releases may
   not share one. For a point or column release it spells out the time,
   position, and heights, with ``msl`` at the end for heights above sea
   level. ``release.location_id`` is the location part.

``release.time``
   The release time, as a :class:`datetime.datetime` in UTC with no
   timezone attached.

``release.height_ref``
   ``"agl"`` or ``"msl"``.

``release.attrs``
   A dictionary of extra labels, such as the extra columns of
   ``releases.csv``. They are not part of the release's ID.

``release.coords()``
   The release's points as a list of ``(longitude, latitude, height)``,
   the order :meth:`Release.from_points` takes, so
   ``Release.from_points(release.time, release.coords())`` gives the same release.
   A :class:`PointRelease` has one point, a :class:`ColumnRelease` two
   (bottom and top), and a :class:`MultiPointRelease` one per location.
   This lets code read coordinates without checking the type.

``release.geometry``
   A shapely geometry: a ``Point``, ``LineString``, or ``MultiPoint``.
   Needs the ``geometry`` extra.

``release.plot.map()``
   A quick map of the release.

``release.to_dict()`` and ``Release.from_dict(d)``
   Convert to and from a JSON-friendly dictionary. The dictionary has a
   ``"kind"`` key (``"point"``, ``"column"``, or ``"multipoint"``), which
   ``Release.from_dict`` uses to rebuild the right class.

Releases are frozen. To change one, make a copy with
``release.model_copy(update={"height": 20})``. Every argument is given by
name, so a longitude cannot be passed as a latitude by mistake.


Checking the type
~~~~~~~~~~~~~~~~~

Use :func:`isinstance` to branch on the release type:

.. code-block:: python

   from runtraj import ColumnRelease, MultiPointRelease, PointRelease

   if isinstance(release, PointRelease):
       print(f"Single point at {release.height} m")
   elif isinstance(release, ColumnRelease):
       print(f"Column from {release.bottom} to {release.top} m")
   elif isinstance(release, MultiPointRelease):
       print(f"Multi-point with {len(release.coords())} locations")

All three are subclasses of :class:`Release`.


Building a release from a list of points
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

:meth:`Release.from_points` takes a list of ``(longitude, latitude,
height)`` tuples and returns the matching type:

- one tuple gives a :class:`PointRelease`;
- two tuples at the same location give a :class:`ColumnRelease`, with
  ``bottom`` and ``top`` in the right order;
- anything else gives a :class:`MultiPointRelease`.

.. code-block:: python

   r = runtraj.Release.from_points(
       time="2023-07-15 18:00:00",
       points=[(-111.848, 40.766, 10.0)],
   )
   # PointRelease

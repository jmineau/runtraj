FLEXPART
========

A project whose ``models`` block names ``flexpart`` runs `FLEXPART 11
<https://www.flexpart.eu>`_ instead of HYSPLIT. Build FLEXPART first
(:ref:`get-flexpart`), then name its checkout, a folder of GRIB files and a
variant in ``config.yaml``:

.. code-block:: yaml

   models:
     flexpart:
       directory: /path/to/flexpart
       n_hours: -24
       numpar: 1000
   mets:
     era5: /path/to/era5
   variants:
     era5: {}

FLEXPART support is new, and two things about FLEXPART 11 itself limit
what you can use it for today: it runs on ERA5 only (on GFS it derives
the surface fluxes near zero), and a run with several threads does not
repeat exactly. Read `Meteorology`_ and
`Repeating a run`_ before you rely on a result.

The settings in the ``flexpart`` block keep the names they have in
FLEXPART's ``COMMAND`` file (:doc:`../reference/configuration`);
:doc:`flexpart_users` says where each line of FLEXPART's input files comes
from and where the other guides differ for FLEXPART, and
:doc:`../reference/flexpart` lists the files runtraj writes for FLEXPART
and the columns of its particles.

FLEXPART writes particles every hour by default. If you change ``loutstep``,
choose an interval in seconds that divides the run length evenly. For
example, with ``n_hours: -3``, runtraj refuses ``loutstep: 7200`` because
FLEXPART would write particles only two hours back and omit the last hour.

Meteorology
-----------

A met for FLEXPART is a directory of GRIB files, one for each time. runtraj
reads each file's valid time from its first message, so the files can have
any names, except that a name cannot hold a space: FLEXPART reads a name up
to its first space. Other files in the directory, such as the index cfgrib
writes beside a GRIB file, are left out.

Retrieve one file more than the hours your runs cover. FLEXPART interpolates
to the time a run ends at between the file at or before that time and the
next one, so a backward run of 24 hours released at 18:00 needs the files
from 17:00 the day before, not from 18:00. Without that file every met value
of the last output would be NaN, so runtraj stops the run before FLEXPART
starts and names the time; ``runtraj check`` lists such a release as
``met_files``.

You don't say which weather model the files come from: runtraj reads it
from the first file's first message, as it reads an ARL file's header for
HYSPLIT. A GRIB message names the center that made it (``centre``), and
ECMWF's name their MARS class too.

ERA5 (``centre`` ``ecmf``, class ``ea``)
   ECMWF's ERA5 on model levels, as `flex_extract
   <https://flexpart.img.univie.ac.at/flexextract/index.html>`_ writes it.
   Both builds read it. We run it with ``eta: true``, the build FLEXPART's
   documentation intends for ECMWF data, which keeps particles on the
   model's own levels. flex_extract writes three precipitation fields,
   which FLEXPART reads only when it was built with ``numpf = 3`` in
   ``src/par_mod.f90``.

GFS (``centre`` ``kwbc``) is refused, because on current GFS ``pgrb2``
files FLEXPART 11 derives the surface heat flux and stress near zero, so
particles released near the ground stay near it. NCEP's ``pgrb2`` files
hold no surface fluxes, so FLEXPART derives them from the 2 m and 10 m
values against its lowest level, which GFS diagnoses from that same layer.
At a mountain site at midday the heat flux came out at 0 W m\ :sup:`-2`
where ERA5 has -228, and particles released near the ground stayed at a
median 8 m in a 1000 m mixed layer. GFS comes back once FLEXPART reads GFS's own fluxes. Any
other GRIB, such as ECMWF's operational analysis (class ``od``), is refused
too, naming what its first file says it is.

``runtraj fetch`` downloads nothing for a FLEXPART met: retrieve the files
with flex_extract. ``runtraj check`` lists a folder with no GRIB file, files
that are not ERA5, each release whose run the files do not cover or that
has one missing in between, and each release outside the files' grid
(:doc:`checking`); a run stops on the first three before FLEXPART starts.

Threads
-------

Each release runs FLEXPART with ``threads`` OpenMP threads, whatever
``OMP_NUM_THREADS`` is set to. runtraj runs ``cpus`` releases at once, so
ask for ``cpus`` times ``threads`` cores.

FLEXPART runs with its stack limit raised as far as the system allows, as
its documentation asks (``ulimit -s unlimited``). runtraj does not set
``OMP_PLACES`` or ``OMP_PROC_BIND``, which that documentation also
suggests: several FLEXPART processes on one node would each bind to the
same cores.

Repeating a run
---------------

FLEXPART has no seed setting, so ``seed`` is refused. It seeds each
thread's random numbers with a fixed number, which is why ``threads``
is part of a run's settings. A run with one thread repeats exactly; a
run with several repeats only in distribution. Two runs 24 hours back on
ERA5 with the eta build and 1000 particles were identical at every output
time with ``threads: 1``. With ``threads: 8`` every particle differed from
the first output on, and the median heights over the first three hours
were 1285 m and 1314 m.

So ``realizations`` above 1 is refused with ``threads: 1``, where every
realization would be the same run. With several threads the realizations
differ, but by how the threads happen to interleave and not by a seed, so
none of them can be made again.

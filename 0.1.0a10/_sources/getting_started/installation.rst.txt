Installation
============

Install runtraj
---------------

Install runtraj from PyPI:

.. code-block:: bash

   pip install "runtraj[visualization]"

This installs runtraj, the ``runtraj`` command-line tool, and matplotlib and
cartopy for plotting maps. Check that it worked:

.. code-block:: bash

   runtraj --help

Optional extras
---------------

Extras add optional features. List them in the brackets, for example
``runtraj[visualization,download]``.

.. list-table::
   :header-rows: 1
   :widths: 22 78

   * - Extra
     - Adds
   * - ``visualization``
     - Plotting (``.runtraj.plot.map()`` on particles, ``.plot.map()`` on releases), with coastlines and country borders from cartopy.
   * - ``geometry``
     - ``release.geometry`` and ``release.points``, as shapely objects.
   * - ``download``
     - Downloading meteorology from NOAA.
   * - ``concentration``
     - Running in the concentration mode (:doc:`../guides/concentration`), whose result is a NetCDF file.
   * - ``flexpart``
     - Reading GRIB meteorology and NetCDF-4 particles, to run FLEXPART (:doc:`../guides/flexpart`).
   * - ``complete``
     - Everything above.

An output directory on an object store needs the fsspec package for it,
such as ``s3fs`` for ``s3://`` or ``gcsfs`` for ``gs://``
(``output`` in :doc:`../reference/configuration`).

.. _get-hysplit:

Get HYSPLIT
-----------

runtraj runs NOAA's HYSPLIT program, ``hycs_std``, but does not include it.
Download HYSPLIT from
`NOAA's Air Resources Laboratory <https://www.ready.noaa.gov/HYSPLIT.php>`_,
which asks you to accept the
`HYSPLIT terms of use <https://www.ready.noaa.gov/HYSPLIT_agreement.php>`_
first. runtraj supports HYSPLIT 5.0 and later. Unpack it, and point
``directory`` at the folder it makes, in a project's ``config.yaml``:

.. code-block:: yaml

   models:
     hysplit:
       directory: /path/to/hysplit

runtraj runs ``exec/hycs_std`` under that folder and reads HYSPLIT's data
tables from its ``bdyfiles/``. Without ``directory`` it runs the first
``hycs_std`` on ``PATH``, which a cluster's HYSPLIT module sets when you
load it. In Python, :func:`runtraj.run_trajectories` takes the transport
model's folder as ``directory=``: HYSPLIT's, as here, or a FLEXPART checkout.

.. tip::

   Make sure ``hycs_std`` has permission to run:
   ``chmod +x exec/hycs_std``.

.. note::

   What a run does differs a little between HYSPLIT versions; read
   :ref:`hysplit-versions` before you choose one. On 5.0.x, for one,
   some runs cannot be repeated.

``runtraj check`` says when a project can find no ``hycs_std``, or one that
cannot run. :doc:`../guides/hysplit_build` has more on choosing a download
and on using more than one build.

.. _get-flexpart:

Get FLEXPART
------------

runtraj includes no FLEXPART, which is GPL-3. Build FLEXPART 11 from its
source as its own documentation describes, and set ``directory`` to the
checkout:

.. code-block:: yaml

   models:
     flexpart:
       directory: /path/to/flexpart

runtraj runs ``src/FLEXPART`` (``make eta=no``), or ``src/FLEXPART_ETA``
(``make eta=yes``) with ``eta: true``, and reads the land-use, surface and
species files from the checkout's ``options/`` folder. Install the
``flexpart`` extra too (``pip install "runtraj[flexpart]"``): it adds
eccodes, which reads the valid time of each GRIB file, cfgrib, which
opens them for :func:`runtraj.sampling.sample_met`, and netcdf4, which reads
the particle files FLEXPART writes.

The SHA-256 of the executable is part of each run's settings, so a rebuilt
FLEXPART gets a new settings folder. The checkout's version is recorded
beside it: a ``version`` file in the checkout if you put one there, else
its git commit.

:doc:`../guides/flexpart` says which met FLEXPART runs on, and how its
threads change a result.

Next: :doc:`quickstart`.

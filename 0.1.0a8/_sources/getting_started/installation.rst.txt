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
     - Reading GRIB meteorology, to run FLEXPART (:doc:`../reference/flexpart`).
   * - ``complete``
     - Everything above.

An output directory on an object store needs the fsspec package for it,
such as ``s3fs`` for ``s3://`` or ``gcsfs`` for ``gs://``
(``output`` in :doc:`../reference/configuration`).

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
load it.

.. tip::

   Make sure ``hycs_std`` has permission to run:
   ``chmod +x exec/hycs_std``.

.. note::

   HYSPLIT 5.0.x never seeds the random numbers of a column release or of
   an ``ichem: 5`` run, so on it those runs differ every time, whatever
   ``seed`` is. Use HYSPLIT 5.1.0 or later when you need to repeat them
   (:ref:`hysplit-versions`).

``runtraj check`` says when a project can find no ``hycs_std``, or one that
cannot run. :doc:`../guides/hysplit_build` has more on choosing a download
and on using more than one build.

Next: :doc:`quickstart`.

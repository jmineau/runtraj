Meteorology
===========

Each transport model reads its meteorology from a met config of its own.
HYSPLIT's, :class:`~runtraj.models.hysplit.HysplitMetConfig`, holds the settings
for one met in ``config.yaml``: ARL files in a directory, or an archive to
download. :class:`~runtraj.models.hysplit.Met` finds the files a
simulation needs, downloads them when ``download`` is set, and crops them
when asked. See :doc:`../guides/meteorology` for how to set it up.

.. autosummary::
   :toctree: api
   :nosignatures:

   runtraj.models.hysplit.HysplitMetConfig
   runtraj.models.hysplit.Met
   runtraj.models.run_window
   runtraj.models.met_window

The met steps a run needs
-------------------------

Every transport model interpolates its meteorology in time, so a run needs
the met steps around every time it computes at: every step from the one at
or before its start to the one at or after its end, whatever the length of
a step or of a file. A met finds a run's files, checks them and downloads
them for that window (:func:`~runtraj.models.met_window`), so the three
agree.

One thing differs between transport models, and each met states it as
``needs_next_step``: whether a run that ends exactly on a met step also
needs the next one, which is the step before it for a backward run.

- **HYSPLIT does not.** A run that ends on a step is given no file past it,
  and reaches its end with values in every column (seen in runs of HYSPLIT
  5.0.2 to 5.4.2 on hourly and 3-hourly files, with that step the first or
  last one in the folder).
- **FLEXPART does.** It interpolates each met value between the two fields
  around the time it is at, the second of them beyond that time
  (``getfields_mod.f90``). When a run ends on the last file FLEXPART is
  given, both fields are that time's, and every met value of the last
  output is NaN. So a run that ends on a file gets the next one too.

A run that needs a step the folder or the archive does not have fails
before the transport model starts, as ``MET_COVERAGE``, and the message
names the time. For FLEXPART that includes a run that ends on the first or
last file of the folder: add the file beyond it, or end the run inside the
files.

In the tests of a met of your own,
:func:`~runtraj.testing.check_end_of_met` asks for the files of runs that
end between two steps, on a step, on the last step of a file and on the last
step of the folder, and can run the transport model on each.

How a met finds its files
-------------------------

These are the exact rules behind :doc:`../guides/meteorology`.

Which files a run reads
~~~~~~~~~~~~~~~~~~~~~~~

Each ARL file's first index record gives its
first time, its grid and the size of a time step, and the second gives the
spacing, so runtraj chooses files by their headers and never by their names.
Files are found anywhere under ``directory``, and links are followed. Lock
files, backup copies ending in ``~``, names ending in ``.partial`` or
``.bad``, and anything that is not an ARL file (such as a README) are
skipped.

A run needs the files from the step at or before its start to the step at
or after its end (`The met steps a run needs`_;
:meth:`Met.files_for <runtraj.models.hysplit.Met.files_for>`).
With 6-hour HRRR files of hourly steps, a backward run released at 23:30
needs the next day's first file, and one released at 23:00 does not. With
daily NAM12 files of 3-hourly steps (00:00 to 21:00), a run released at
22:00 needs the next day's file. A 24-hour backward run on 6-hour HRRR files
needs 5 or 6 files, depending on the release hour. Downloads follow the
same rule, with the archive's own step (arlmet's ``Archive.step``).

The catalog
~~~~~~~~~~~

What the files hold is kept in a table per folder by :func:`arlmet.catalog`
(arlmet's "Cataloging a folder" guide), where arlmet puts it: beside the files
(``.arlmet-catalog-recursive.csv``) when the folder is writable, so every
program and user shares one table, else in arlmet's user cache
(``$ARLMET_CACHE_DIR``, or ``arlmet/catalog`` in the platform's cache folder),
starting from the table the archive's maintainer keeps beside its files.
Each process reads the folder once, opening only the files that are
new or changed, and a run reads it again when the table has no file for one of its hours.
On a large archive the first read takes minutes, so run ``runtraj check``
before a batch: it builds the table, and every simulation starts from it.
Two files in the folder that hold the same time fail the run, naming both:
files of two products or two grids, two copies of one file, or a short copy
of a file beside it. Move one of them out.

Files that fail a run
~~~~~~~~~~~~~~~~~~~~~

These fail a run before HYSPLIT starts, as ``MET_COVERAGE``: an hour
that no file holds, a file whose first index record cannot be read, a file
with one time period, and a damaged file (cut short, an hour written
partway, or records lost to null bytes), found by
:meth:`arlmet.File.check`. Each file is checked once in a process, which
reads every record's header: a few seconds for a 1 GB HRRR file. After the
run, a run that stopped early with a particle more than 5 grid cells inside
the met's grid fails the same way (:doc:`hysplit`, "Failure messages").

Crops
~~~~~

Each crop gets a folder inside ``subgrid_dir``, named by a hash of the met's
product, ``subgrid_bounds`` and ``subgrid_levels``
(:attr:`Met.crop_dir <runtraj.models.hysplit.Met.crop_dir>`), so a new crop
box or another product starts a new folder and projects with the same
product and box share one. Old
folders are not deleted. The crops have a catalog of their own, so a crop
serves a run by the hours its header holds, whatever it is named and
whether or not the archive still has its source. A crop that holds fewer
hours than the archive file it shares a name with is made again when a run
needs the hours it lacks. Where the new crop cannot replace it, as on Windows
while another run reads the short crop, the new one is kept beside it under a
hidden name (a leading dot, then the number of time steps it holds), which the
catalogs skip and later runs that need those hours read. A run records the files it was given: the
archive's, or the crops that held its hours.

What a run records
~~~~~~~~~~~~~~~~~~

The weather product, the grid (its spacing, size and corner grid point) and
the time step are read from the header of the first file in ``directory``
(a download records only its archive's product) when the
project's settings folders are first needed, to run or to read results. So
``directory`` must hold the files on the machine that opens the project
(:meth:`HysplitMetConfig.settings <runtraj.models.hysplit.HysplitMetConfig.settings>`).
A download's options, such as ``wrf27km``'s ``kind`` or ``nams``'s ``domain``,
are recorded when set. A met's ``label`` is recorded beside them when it is set, and not at all
when it is not (:attr:`Variant.met_settings <runtraj.variant.Variant.met_settings>`).
``runtraj check`` lists two mets of one transport model that record the
same settings, as ``met_label``, and a run refuses them: give each a label.

Wind-error statistics
---------------------

Variograms of analysis-minus-observation winds. Fit them to get the
wind-error settings of a run.

.. autosummary::
   :toctree: api
   :nosignatures:

   runtraj.meteorology.variogram
   runtraj.meteorology.fit_variogram
   runtraj.meteorology.VariogramFit

Running
=======

The same project runs on your computer or on an HPC cluster, and only the
``execution`` section of ``config.yaml`` changes. We start every project on
a laptop or one node with a few releases, because a mistake shows up in
minutes there, and move it to Slurm once the results look right.

.. list-table::
   :header-rows: 1
   :widths: 18 52 30

   * - Where
     - Use it when
     - Setup
   * - Your computer
     - You're working in a notebook or script, or have up to a few hundred
       simulations. This is the default.
     - Nothing
   * - :doc:`slurm`
     - You have thousands of simulations and access to an HPC cluster that
       uses Slurm.
     - An ``execution`` section with your account and partition
   * - :doc:`pbs`
     - Your HPC cluster uses PBS Pro or OpenPBS.
     - An ``execution`` section with your queue and account
   * - :doc:`kubernetes`
     - You run many containers at once, such as a Kubernetes Job.
     - A volume the containers share, and ``runtraj run --task``
   * - :doc:`any_scheduler`
     - Another scheduler starts the tasks: LSF, HTCondor, GNU parallel.
     - Files every machine sees, and ``runtraj run --task``

Run a project
-------------

From the command line:

.. code-block:: bash

   runtraj run ./my_project

From Python or a notebook:

.. code-block:: python

   import runtraj

   project = runtraj.Project("./my_project")
   project.run()

Both run every simulation that isn't finished yet and return when they are
done. ``project.run()`` returns the status table of the simulations it ran,
one row per simulation with a ``state`` column. Both read and write the
same project folder, so you can mix them: run with ``runtraj run`` and
analyze in a notebook with ``runtraj.Project("./my_project")``.

A finished simulation is skipped, so running again only runs what is left.
``--no-skip`` (``project.run(skip_existing=False)``) runs every simulation
again.

Use several CPU cores
---------------------

To run several releases at once, set ``cpus`` in the ``local`` block of
``execution``, which holds the settings of a run on this machine:

.. code-block:: yaml

   execution:
     backend: local
     local:
       cpus: 4

or, for one run, ``runtraj run ./my_project --cpus 4``. Each of the ``cpus``
processes runs one release at a time, with all of that release's
variants. Set it to the number of CPU cores you can spare, because each
HYSPLIT run uses one core. A Slurm run has its own ``cpus``, per array task,
in the ``slurm`` block (:doc:`slurm`).

Each process gets its share of the cores as ``OMP_NUM_THREADS``, 4 on a
16-core machine with ``cpus: 4``, so a program that starts a thread per
core does not start 16 in each. To choose another value, export
``OMP_NUM_THREADS`` before the run; runtraj keeps it.

A Python script that calls ``project.run()`` with ``cpus`` above 1 needs its
code under ``if __name__ == "__main__":``. Python 3.14, macOS, and Windows
start each worker by importing the script again, so anything at the top of the
script runs again in every worker. ``Project.init`` there stops with a
``FileExistsError`` because ``config.yaml`` exists. Put the run under the guard:

.. code-block:: python

   import runtraj

   if __name__ == "__main__":
       project = runtraj.Project("./my_project")
       project.run()

``runtraj run --cpus 4`` and a ``cpus`` of 1 need no guard.

You can stop a run at any time with Ctrl-C (or ``SIGTERM`` from ``kill``,
Slurm or Kubernetes), also while it is still opening the project, and
``runtraj run`` exits with 3. Another Ctrl-C or ``SIGTERM`` while it stops
is ignored, so that it can end its workers. Releases that finished stay
finished, and running again starts the ones that were cut off from the
beginning. On Windows, a
run with ``cpus`` above 1 stops its HYSPLIT runs too, but it leaves their
workdirs in the compute root, since Windows ends a worker before it can
remove them.

If a worker process is killed outright, most often by the kernel's
out-of-memory killer, the run stops with an error
(:class:`~runtraj.exceptions.WorkerDiedError`) and ``runtraj run`` exits with 3. The pool
cannot say which release the worker held, so the error names every release
that was in progress. Nothing is marked failed and what finished stays
finished: run it again and only what is missing runs, with a lower ``cpus`` or
more memory per task if memory was the cause. The HYSPLIT or FLEXPART run
the killed worker started is ended too. Its directory in the compute root
is not removed; clear it by hand.

Save now, run later
-------------------

``Project.init`` and ``project.add_releases()`` save settings and
releases to the project folder without running anything.
``add_releases`` returns the ids of the releases it added:

.. code-block:: python

   project = runtraj.Project("./my_project")
   release_ids = project.add_releases(releases)

Any machine that can see the folder can then run the project. To run only
the new releases, every variant of each, give their ids:

.. code-block:: python

   project.run(releases=release_ids)

``runtraj run --releases ids.txt`` does the same from a file with one id
per line.

.. _fetch-once:

Getting the met once
--------------------

With ``download`` set, a run downloads the met files its hours need into the
met ``directory``. Many tasks whose releases fall on the same days, started
together, each download and crop the same files, even when they share the
met directory: none finds a file another is still getting.

``runtraj submit`` gets them once for you: on Slurm with one fetch job
before the array (:ref:`slurm-fetch`), on Kubernetes in each pod in turn
with ``fetch: true`` (:ref:`kubernetes-fetch`). Anywhere else, ``runtraj
fetch`` gets the files once, before the tasks start:

.. code-block:: bash

   runtraj fetch /project

For each met it gets the files that cover the time of every simulation that
has yet to run, cropped to the met's subgrid. They are the files ``runtraj
run`` would ask for, so a run that follows finds them all and downloads
nothing. Run it on one machine, with the met ``directory`` where the tasks
then read it. Simulations that are finished need no met and are
left out; ``--output`` is as for ``runtraj run``, so it reads the same
results.

A met without ``download`` is only checked: ``runtraj fetch`` reports the
files it lacks, as ``runtraj check`` does, and does not make them.

It exits with:

- 0 when every file is there
- 1 when the archive does not have some files; it prints the times of the
  runs that need them
- 2 when the command line is wrong or a met directory cannot be read
- 3 when it was stopped (Ctrl-C, or the SIGTERM that Kubernetes and Slurm
  send), or the archive was busy or could not be reached, which a retry may
  get past
- 4 for any other unexpected error (:ref:`exit-codes`)

Run it again to get the missing files or to finish after a stop: the files
it got are kept. A stop removes the file being downloaded. A process killed
with SIGKILL, which cannot be caught, leaves a hidden
``.<name>.<random>.partial`` file in the met directory; delete it.

Fetches can overlap. Several ``runtraj fetch`` processes, or a fetch beside
runs, can share one met directory: each file is written under a temporary
name and renamed into place when it is whole, so no one reads half a file.
Two that start the same file both download it, and the second to finish
replaces the first with the same contents.

In Python, ``project.fetch()`` does the same and returns the files, one row
each, with the times it could not get files for.

Commands
--------

``runtraj check <project>``
   List what would stop the project's runs, before any run starts, such as
   met files a release's run needs that are not there, a release outside
   the met's crop, or what a stage finds missing. Nothing is run or downloaded. It exits with 0 when it finds
   nothing and 1 when it lists anything.

``runtraj fetch <project>``
   Get the met files the unfinished simulations need, then exit. A met with
   ``download`` downloads what is missing, cropped to its subgrid, so the
   runs that follow download nothing; a met without it is only checked for
   missing files. ``--releases FILE`` and ``--output DIR`` are as for
   ``runtraj run``. It exits with 0 when every file is there, 1 when the
   archive lacks some, and 3 when it was stopped (Ctrl-C or SIGTERM) or the
   archive was busy or unreachable (:ref:`fetch-once`).

   ``runtraj submit`` and ``runtraj run`` fetch first on their own: on Slurm in
   a job the array waits for (:ref:`slurm-fetch`), on Kubernetes in each pod
   in turn with ``fetch: true`` (:ref:`kubernetes-fetch`), and locally before the
   workers start when ``cpus`` is above 1. Run ``runtraj fetch`` yourself to
   see whether the archive has every file before you submit, or before you
   start tasks with ``runtraj run --task`` from another scheduler, which does
   not fetch first (:doc:`any_scheduler`).

``runtraj run <project>``
   Run every unfinished simulation and wait until they are done, here or
   on the scheduler ``execution.backend`` names. Its options:

   - ``--backend`` and ``--n-workers`` override ``config.yaml`` for this run.
   - ``--cpus N`` runs ``N`` releases at once. Ctrl-C or ``SIGTERM`` stops
     them all and exits with 3, as does a worker killed for memory.
   - ``--no-skip`` reruns every simulation, finished or not.
   - ``--releases FILE`` runs only the releases listed in ``FILE``, one
     id per line.
   - ``--output DIR`` uses another output directory than ``config.yaml``
     names.
   - ``--compute-root DIR`` is the compute root: each run gets a new
     workdir in ``DIR``, removed after it succeeds. Projects can share
     one.
   - ``--task I/N`` runs task ``I`` of ``N`` here, as one task of a job
     array (:doc:`any_scheduler`).

``runtraj submit <project>``
   Submit the unfinished simulations as a job array, and return as soon as
   it is submitted (:doc:`slurm`, :doc:`pbs`, :doc:`kubernetes`). It goes to the scheduler ``--backend``
   names, or ``execution.backend`` in ``config.yaml``; with neither,
   ``submit`` is an error.

``runtraj schedule <project>`` and ``runtraj tick <project>``
   Run a project every hour on Kubernetes, for the sites in its
   ``sites.csv``: ``schedule`` makes the CronJob, and ``tick`` is what each
   hour's pod runs (:ref:`kubernetes-schedule`).

``runtraj status <project>``
   Count finished and remaining simulations, and the failed ones by reason.
   List the settings folders in the output directory and which variants
   use them. ``--json`` prints the same as JSON, for a program to read.
   With ``backend: kubernetes``, it lists the project's Jobs too
   (:ref:`kubernetes-submit`).

Every command exits with 0 when all went well, 1 when some simulations
failed or ``runtraj check`` found something, and 3 when a run was stopped
before it finished, so a script can rerun on 3 (:ref:`exit-codes` lists
every code).

When a simulation fails
-----------------------

A failed simulation doesn't stop the others. The worker records why it
failed and goes on, and the next ``runtraj run`` tries it again.
``runtraj status`` counts the failures by reason, and ``sim.failure`` and
``sim.log`` say what went wrong in one. :doc:`checking` explains each
reason and what to do about it.

Execution
=========

.. A module target for :mod: links. In the py: form autosummary ignores it, and
   currentmodule None keeps the full names below from being read relative to it.

.. py:module:: runtraj.execution

.. py:currentmodule:: None

Most users only need ``project.run()``, ``project.submit()``, or
``runtraj run`` (:doc:`../guides/running`). The functions below do the
work underneath.

- :func:`~runtraj.execution.run` is what ``project.run()`` calls. It finds the
  releases with missing results, runs them, and waits until they finish.
  ``task=(i, n)`` runs share ``i`` of ``n`` here (:func:`~runtraj.execution.task_share`),
  which is what ``runtraj run --task i/n`` does.
- :func:`~runtraj.execution.submit` is what ``project.submit()`` calls. It
  hands the releases to the backend, whose tasks each run ``runtraj run
  --task``, and returns the job id at once. With ``backend: slurm`` it writes
  a job array script (:func:`~runtraj.execution.slurm.job_script`) and
  submits it with ``sbatch``; with ``backend: pbs`` it submits a PBS job
  array; with ``backend: kubernetes`` it makes an indexed Job
  (:func:`~runtraj.execution.kubernetes.job_manifest`) and creates it with
  ``kubectl``.
- :func:`~runtraj.execution.kubernetes.schedule_job` is what ``runtraj
  schedule`` calls: a CronJob (:func:`~runtraj.execution.kubernetes.cron_job_manifest`)
  whose pod each hour runs ``runtraj tick``, which adds the hours now due
  (:func:`~runtraj.execution.schedule.add_due_releases`) and runs them.
- :func:`~runtraj.execution.worker.run_result` runs the transport model for one
  :class:`~runtraj.Simulation` and writes its particles and log.
- :func:`~runtraj.execution.worker.run_stages` runs the stages of the variants
  that share those particles: each stage file
  that is missing, in the order the stages read one another, and each
  again when what it reads was made again.
  :func:`~runtraj.execution.worker.run_stage` runs one, which writes its own
  file.
- :func:`~runtraj.execution.worker.run_release` runs every variant of one release,
  skipping what exists. Variants that share particles run the transport model once and
  run their stages on the particles in memory. A failure is recorded
  with the simulation (:attr:`runtraj.Simulation.failure`). Workers are
  always handed releases.
- :func:`~runtraj.execution.pool.run_releases` runs a list of releases, in this
  process or in a process pool.

On Slurm each task of the job array runs one share of the releases
(:func:`~runtraj.execution.task_share`) with ``runtraj run --task``. A local
run happens in this process. A program that starts the tasks itself, on
another scheduler, writes :func:`~runtraj.execution.pending` to the
``releases.txt`` each task reads (``runtraj run --releases``;
:doc:`../guides/any_scheduler`);
:func:`~runtraj.execution.slurm.wait` waits for a Slurm job array by its id.

Running
-------

.. autosummary::
   :toctree: _api
   :nosignatures:

   runtraj.execution.run
   runtraj.execution.submit
   runtraj.execution.pending
   runtraj.execution.task_share
   runtraj.execution.runner.run_here
   runtraj.execution.runner.NOTHING_TO_SUBMIT
   runtraj.execution.config.TASKS_PER_WORKER

Workers
-------

.. autosummary::
   :toctree: _api
   :nosignatures:

   runtraj.execution.runner.resolve_compute_root
   runtraj.execution.worker.run_result
   runtraj.execution.worker.run_stage
   runtraj.execution.worker.run_stages
   runtraj.execution.worker.run_release
   runtraj.execution.pool.run_releases

Backends
--------

Where the releases run is a backend, which ``execution.backend`` names:
``local`` runs them in this process, ``slurm`` as one Slurm job array,
``pbs`` as one PBS job array, ``kubernetes`` as one Kubernetes indexed Job.
A backend of your own subclasses :class:`~runtraj.execution.Backend`
(:ref:`plugin-backends`).

.. autosummary::
   :toctree: _api
   :nosignatures:

   runtraj.execution.backends.apply_options
   runtraj.execution.runner.LocalBackend
   runtraj.execution.slurm.SlurmBackend
   runtraj.execution.pbs.PbsBackend
   runtraj.execution.kubernetes.KubernetesBackend

Slurm job arrays
----------------

.. py:module:: runtraj.execution.slurm

.. py:currentmodule:: None

The Slurm backend is :mod:`runtraj.execution.slurm`: it writes the job
array and fetch scripts, submits them with ``sbatch``, follows the tasks
with ``sacct`` (``squeue`` where it does not answer). The job array script requeues a task that Slurm stops
near its time limit or preempts; the worker only stops, and exits with 3.

.. autosummary::
   :toctree: _api
   :nosignatures:

   runtraj.execution.slurm.job_script
   runtraj.execution.slurm.fetch_script
   runtraj.execution.slurm.wait
   runtraj.execution.slurm.submit_array
   runtraj.execution.slurm.max_array_size
   runtraj.execution.slurm.SLURM_MAX_ARRAY_SIZE
   runtraj.execution.slurm.MAX_REQUEUES
   runtraj.execution.slurm.NOTICE_SECONDS
   runtraj.execution.config.slurm_minutes

PBS job arrays
--------------

.. py:module:: runtraj.execution.pbs

.. py:currentmodule:: None

The PBS backend is :mod:`runtraj.execution.pbs`: it writes the job array
script, submits it with ``qsub``, and follows it with ``qstat``.

.. autosummary::
   :toctree: _api
   :nosignatures:

   runtraj.execution.pbs.job_script
   runtraj.execution.pbs.submit_array
   runtraj.execution.pbs.wait
   runtraj.execution.pbs.max_array_size
   runtraj.execution.pbs.PBS_MAX_ARRAY_SIZE
   runtraj.execution.arrays.write_submission
   runtraj.execution.arrays.array_size
   runtraj.execution.arrays.submission_folder
   runtraj.execution.arrays.task_command
   runtraj.execution.arrays.status_after_job
   runtraj.execution.arrays.RELIST_SECONDS

Kubernetes indexed Jobs
-----------------------

.. py:module:: runtraj.execution.kubernetes

.. py:currentmodule:: None

.. autosummary::
   :toctree: _api
   :nosignatures:

   runtraj.execution.kubernetes.job_manifest
   runtraj.execution.kubernetes.submit_job
   runtraj.execution.kubernetes.project_jobs
   runtraj.execution.kubernetes.job_summary
   runtraj.execution.runner.fetch_shared
   runtraj.execution.inputs.push
   runtraj.execution.inputs.pull
   runtraj.execution.inputs.copy_inputs
   runtraj.execution.inputs.check_output_outside_copy
   runtraj.execution.inputs.hash_inputs
   runtraj.execution.kubernetes.pod_args
   runtraj.execution.kubernetes.project_key
   runtraj.execution.kubernetes.label_value
   runtraj.execution.kubernetes.pull_policy
   runtraj.execution.kubernetes.count_indexes
   runtraj.execution.kubernetes.kubectl_apply
   runtraj.execution.kubernetes.kubectl_create
   runtraj.execution.kubernetes.PROJECT_LABEL
   runtraj.execution.kubernetes.PROJECT_ANNOTATION
   runtraj.execution.kubernetes.RETRIES
   runtraj.execution.kubernetes.KEEP_FINISHED
   runtraj.execution.kubernetes.FS_GROUP
   runtraj.execution.config.SCRATCH
   runtraj.execution.kubernetes.SCRATCH_SIZE
   runtraj.execution.config.check_url
   runtraj.execution.runner.FETCH_LOCK
   runtraj.execution.inputs.has_file
   runtraj.execution.inputs.INPUT_FILES
   runtraj.execution.inputs.RELEASES
   runtraj.execution.inputs.SITES
   runtraj.execution.inputs.TABLES

Running every hour
------------------

.. py:module:: runtraj.execution.schedule

.. py:currentmodule:: None

.. autosummary::
   :toctree: _api
   :nosignatures:

   runtraj.execution.kubernetes.schedule_job
   runtraj.execution.kubernetes.cron_job_manifest
   runtraj.execution.kubernetes.cron_job_name
   runtraj.execution.kubernetes.tick_args
   runtraj.execution.kubernetes.SCHEDULE
   runtraj.execution.kubernetes.TICK_DEADLINE
   runtraj.execution.schedule.add_due_releases
   runtraj.execution.schedule.due_hours
   runtraj.execution.schedule.read_sites
   runtraj.execution.schedule.hourly_releases
   runtraj.execution.schedule.check_now
   runtraj.execution.schedule.SITE_COLUMNS
   runtraj.execution.schedule.WINDOW_HOURS
   runtraj.execution.schedule.DELAY_HOURS
   runtraj.execution.schedule.MAX_DELAY_HOURS
   runtraj.execution.schedule.MAX_BACKFILL_HOURS
   runtraj.execution.inputs.lock
   runtraj.execution.inputs.get
   runtraj.execution.inputs.put

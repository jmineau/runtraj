On Any Scheduler
================

runtraj submits a project to Slurm (:doc:`slurm`), PBS (:doc:`pbs`) and
Kubernetes (:doc:`kubernetes`) itself. Any other scheduler that can start
one command many times, each with its own number, can run a project too:
LSF, HTCondor, a cloud batch service, or GNU parallel on one big machine.
Each start runs one task, and the tasks need nothing from each other.

The task
--------

Every task runs the same command with its own number ``I``, from 0 to
``N - 1``:

.. code-block:: bash

   runtraj run ./my_project --task I/N

Task ``I`` runs every ``N``-th release of the project, starting at
``I``, with the releases put in the order of a hash of their ids: with
``N = 4``, task 1 runs the 2nd, 6th, 10th, and so on, of that order. The
order is unrelated to ``releases.csv``'s, so the releases left to run
spread over the tasks even when they lie together in the file, such as
one site's hours among many sites'. Every task splits the releases the
same way, whether they are finished or not, and then skips those whose
results all exist.
``--cpus`` sets how many of its releases a task runs at once (1 unless the
``local`` block of ``execution`` says otherwise). The task runs here, in
this process, whatever ``execution.backend`` says.

``--releases ids.txt`` runs only the releases listed in a file, one id per
line, in its order; with ``--task`` too, each task takes its share of that
list. A driver that hands out releases itself, from a queue of its own,
gives each start a file of its own and ``--task 0/1``, so that it runs all
of them here.

What a task relies on
---------------------

- **Completion is by file.** A simulation is complete when its result
  file, and the file of each stage its variant uses, exist in the output
  directory. Nothing else records what is done, so the tasks need no
  database and do not talk to each other.
- **Tasks run in any order, and at the same time.** Their shares do not
  overlap, and each run gets a new workdir in the compute root
  (``--compute-root``, else ``RUNTRAJ_COMPUTE_ROOT``, else under
  ``$TMPDIR``), so tasks on one machine can share it.
- **A task run again fills in what is missing.** After a task is stopped,
  preempted or runs out of time, start the same command again: it skips
  what its first start finished. A whole project run again, the same way,
  runs only what no task finished.
- **Every task sees the same releases.** Give every task the same ``N``,
  and do not add releases to ``releases.csv`` while the tasks run, or give
  them all one ``--releases`` file, since a new release moves the shares.
  ``runtraj submit`` gives its tasks such a file for this reason.
- **Every task sees the same files**: the project folder, the met files
  and the output directory, on a filesystem every machine mounts (or the
  output on an object store), and the same transport model program (HYSPLIT's
  ``hycs_std``, FLEXPART's executable), whose checksum is part of each run's
  settings folder.

A met that downloads its files gets them in each task, so tasks whose
releases share a day download the same file at once. Run ``runtraj fetch
./my_project`` first, once, to get them all (:doc:`running`).

``runtraj status ./my_project`` counts what is finished, failed and left,
and ``runtraj status ./my_project --json`` gives the same counts to a
program.

GNU parallel
------------

On one machine with many cores, run 32 tasks, 8 at a time:

.. code-block:: bash

   runtraj check ./my_project
   parallel -j 8 runtraj run ./my_project --task {}/32 ::: $(seq 0 31)
   runtraj status ./my_project

If some tasks exit with 3 (stopped, or a connection error), run the same
``parallel`` line again: only what did not finish runs.

LSF
---

A job array of 100 tasks, 20 at a time, submitted with ``bsub < job.sh``.
LSF numbers the tasks from 1, so the script subtracts 1. At the run limit
(``-W``) LSF sends ``SIGUSR2``, which runtraj does not stop on, so the
script passes it on as the ``SIGTERM`` it does stop on; the task then exits
with 3, and ``-Q "3"`` puts it back in the queue to finish its share. The
``logs`` folder must exist before you submit:

.. code-block:: bash

   #!/bin/bash
   #BSUB -J "runtraj[1-100]%20"
   #BSUB -n 1
   #BSUB -W 2:00
   #BSUB -o logs/%I.log
   #BSUB -Q "3"
   runtraj run /path/to/my_project --task $((LSB_JOBINDEX - 1))/100 &
   pid=$!
   trap 'kill -TERM "$pid"' USR2 TERM INT
   wait "$pid"; code=$?
   # A trapped signal ends the first wait early; the second gets the exit code.
   [ "$code" -gt 128 ] && { wait "$pid"; code=$?; }
   exit "$code"

A Kubernetes indexed Job
------------------------

``runtraj submit`` makes the Job for you (:doc:`kubernetes`); one you
write yourself looks like this. An indexed Job gives each pod its index in
``JOB_COMPLETION_INDEX``, which is the task number:

.. code-block:: yaml

   apiVersion: batch/v1
   kind: Job
   metadata:
     name: runtraj-my-project
   spec:
     completionMode: Indexed
     completions: 20          # N, the number of tasks
     parallelism: 20          # pods running at once
     backoffLimit: 6
     template:
       spec:
         restartPolicy: Never
         containers:
           - name: runtraj
             image: my-registry/runtraj:latest   # any image with runtraj
             command: ["sh", "-c"]
             args: ["exec runtraj run /project --task $JOB_COMPLETION_INDEX/20 --cpus 4"]
             env:
               - name: RUNTRAJ_COMPUTE_ROOT
                 value: /scratch
             resources:
               requests:
                 cpu: "4"
                 memory: 8Gi
             volumeMounts:
               - {name: project, mountPath: /project}
               - {name: met, mountPath: /met, readOnly: true}
               - {name: scratch, mountPath: /scratch}
         volumes:
           - name: project
             persistentVolumeClaim: {claimName: runtraj-project}
           - name: met
             persistentVolumeClaim: {claimName: hrrr-arl}
           - name: scratch
             emptyDir: {}

Every pod needs runtraj and the same transport model program (HYSPLIT's
``hycs_std``, FLEXPART's executable) in its image
(:doc:`../getting_started/installation`); the project folder, the met and
the output directory on volumes all the pods mount, or the output on an
object store (``runtraj run --output s3://bucket/...``, with the pods given
its credentials); and ``RUNTRAJ_COMPUTE_ROOT`` set to a folder on fast
local disk, such as the ``emptyDir`` here, where each run gets its workdir.
The met ``directory`` in ``config.yaml`` must be the path inside the
container (``/met`` here). ``completions`` and the ``N`` in ``--task`` must
match. ``--cpus 4`` runs four releases at once in each pod. ``exec`` makes
``runtraj`` the process that receives Kubernetes' stop signal, so a stopped
pod stops its runs cleanly and exits with code 3, within a few seconds of
the signal and so inside Kubernetes' default 30 s grace period. That holds
for ``--cpus`` above 1 too: the pod's workers and HYSPLIT runs stop with it.

Each pod's exit code says whether to retry it (`Exit codes`_): a
``podFailurePolicy`` that retries on 3 and fails the task on 1 and 4
follows from that table. When the Job is done, ``runtraj status /project``
counts the finished and failed simulations of the whole project. ``runtraj status /project --json``
gives the same counts, per state and variant, as JSON for the program
that drives the Job.

A scheduler you use often
-------------------------

To make ``runtraj submit`` and ``runtraj run`` start the tasks themselves,
write a backend: a class that subclasses ``runtraj.execution.Backend``, in
a package of your own, named in ``execution.backend`` by its import path
(:ref:`the reference <plugin-backends>`).

Exit codes
----------

Each task's exit code says whether to start it again: 3 means retry, 1 and
4 mean look first, and 2 means the command line or the project is wrong
(:ref:`exit-codes` has the table and what counts as each).

The built-in backends do not retry the same things. A Slurm task is put
back in the queue only after the notice before its time limit or a
preemption, at most ten times; a Kubernetes pod is started again on every
exit 3; PBS puts back only a preempted subjob. A scheduler you drive
yourself retries what you tell it to: ``-Q "3"`` in the LSF example above
puts back every task that exits with 3, a connection error included.

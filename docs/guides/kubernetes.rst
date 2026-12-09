Kubernetes
==========

A project can run in many containers at once, such as the pods of a
Kubernetes Job, without Slurm. ``runtraj submit`` makes that Job for you
(:ref:`kubernetes-submit`), and runs a project every hour
(:ref:`kubernetes-schedule`); a Job you write yourself is in
:doc:`any_scheduler`. `Setting up Kubernetes`_ makes the image, the
cluster and the bucket.

Each container runs one share of the releases, ``runtraj run /project
--task 3/20``, as a task on any scheduler does (:doc:`any_scheduler`:
how the releases are shared, what a task relies on, and its exit codes).

What every container needs
--------------------------

- runtraj installed (``pip install runtraj``), and HYSPLIT's ``hycs_std``
  on ``PATH`` or in the HYSPLIT folder ``directory`` names
  (:doc:`../getting_started/installation`). Every container needs the same
  ``hycs_std``: its checksum is part of each run's settings, so another
  build writes to another settings folder. A container that only reports
  status needs none.
- The project folder (``config.yaml`` and ``releases.csv``), the
  meteorology, and the output directory, on a volume all the containers
  share. Results are written there, one file per simulation, so the
  containers do not need to talk to each other. The output directory can
  instead be on an object store (``output: s3://bucket/...``), with the
  containers given its credentials.
  ``runtraj run --output s3://bucket/...`` uses another output directory
  than ``config.yaml`` names, without editing it.
- A compute root, where each run gets its workdir. Set
  ``RUNTRAJ_COMPUTE_ROOT`` to a folder on fast local disk, such as an
  ``emptyDir``.

.. _kubernetes-submit:

Submitting to Kubernetes
------------------------

With ``backend: kubernetes``, ``runtraj submit`` makes one indexed Job and
creates it with ``kubectl``, on the cluster and namespace ``kubectl``
points at. Each pod runs ``runtraj run <project> --task I/N``:

.. code-block:: yaml

   execution:
     backend: kubernetes
     kubernetes:
       image: registry.example.org/runtraj-hysplit:1
       completions: 20           # tasks, N
       parallelism: 10           # pods running at once
       cpus: 4                   # releases each pod runs at once
       memory: 8Gi               # Kubernetes units: 8Gi, not 8G
       inputs: s3://bucket/projects/my_project
       secrets: [bucket-keys]    # a Secret holding the bucket's credentials
       volumes:
         - {claim_name: hrrr-arl, mount_path: /met, read_only: true}
   output: s3://bucket/output

.. code-block:: bash

   runtraj submit /project

It prints the Job's name; ``kubectl get job <name>`` follows it and
``kubectl delete job <name>`` stops it. The manifest is kept in
``_kubernetes/<date_time>_<id>/job.yaml`` in the project.

We recommend putting the inputs on a bucket (``inputs``): ``runtraj submit``
copies ``config.yaml``, ``releases.csv`` and ``tables/`` there, and each pod
copies them to its own disk before it runs, so the pods need no shared
volume for the project. The output directory must then be on a bucket too,
or each pod would write its results to its own disk; ``runtraj submit``
refuses that. Without ``inputs`` the pods open the project folder at the
path it has where you submit, so it must be on a volume they mount at that
path. Copying never deletes: a ``sites.csv`` or a table you removed from the
project stays on the bucket, where the pods still read it, so ``submit`` and
``schedule`` log a warning naming the files the bucket has that the project
does not. Delete them there (``aws s3 rm``, for one).

``image`` is required. runtraj publishes no image: an image needs runtraj,
HYSPLIT's ``hycs_std`` (downloaded from NOAA ARL; :doc:`../getting_started/installation`)
and the packages of the stages the project names. Every pod must have the
same ``hycs_std``, since its checksum is part of each run's settings.

The block is checked when the project opens, so a setting Kubernetes would
refuse stops ``runtraj submit`` before anything reaches the cluster:
``image`` is not empty and has no space; ``namespace`` (one label),
``service_account``, each of ``secrets`` and each volume's ``claim_name``
are Kubernetes names (lowercase letters, digits and ``-``, starting and
ending with a letter or digit); and each volume's ``mount_path`` has no
``:`` (set ``read_only`` rather than writing ``/met:ro``), is not ``/`` or
``/scratch``, and is not another volume's.

Each pod gets an ``emptyDir`` at ``/scratch`` as its ``TMPDIR``, where its
copy of the inputs and its workdirs go, limited to 20 GiB so that a pod
cannot fill its node's disk (it is evicted instead; a met that large goes
on a volume), and one thread per worker. The Job
retries a pod from its exit code (:ref:`exit-codes`): 3 is retried up to
three times per task, 1 and 4 fail that task only, 2 fails the whole Job,
and a pod evicted or preempted is retried without counting. Each pod is
given the hash of ``config.yaml`` and ``releases.csv`` as they were
submitted (``--inputs-hash``) and exits with 2 when what it reads differs:
a ``releases.csv`` changed after submit would split the releases
differently among the tasks. Submit again after changing them.

A Job runs every unfinished release of the project and skips the complete
ones, so ``runtraj submit`` on Kubernetes takes no ``--releases`` and no
``--no-skip``. With a met that downloads, set ``fetch: true`` in the
block when the pods share the met volume, so the files are downloaded once
(:ref:`kubernetes-fetch`).
Afterwards ``runtraj status`` counts the project's simulations, as for any
run, and lists the project's Jobs on the cluster ``kubectl`` points at:

.. code-block:: text

   Project: /project  total=480  complete=455  failed=5  interrupted=0  pending=20
   Jobs:
     runtraj-my-project-x7k2p  running  17 of 20 tasks done, 2 running, 1 failed (tasks 6)  started 2026-10-29T16:00:00Z

A task counts as failed once Kubernetes gave up on it (after its retries,
or at once for exit 1 or 4); ``kubectl logs`` of its pod says why, and the
failed simulations each have a ``.failure.yaml``. The Jobs are found by the
project's name and kept when they were made for this project's inputs, so
another project of the same name is left out. When ``kubectl`` cannot list
them, the line says why and the counts still print. ``runtraj status
--json`` adds them as ``jobs``. When the output directory does not exist
(a typo in ``--output``, or nothing has run yet), ``status`` says so under
``Output:`` instead of only counting every simulation as pending, and
``--json`` has ``output_exists``.

.. _kubernetes-schedule:

Running every hour
------------------

A project for fixed sites, such as towers, can run on its own every hour:
each hour gets a release at each site once its met is out. List the sites in
``sites.csv`` in the project folder, one row each:

.. code-block:: text

   name,longitude,latitude,altitude,altitude_ref
   tower,-111.8476,40.7663,35,agl
   valley,-112.1155,40.5385,5,

``longitude``, ``latitude`` and ``altitude`` are required; ``altitude_ref``
(``agl``, the default, or ``msl``) is optional, and other columns, such as a
name, are ignored. A site that repeats an earlier line is used once, with a
warning that names both lines; a header without the required columns is
refused with the columns the file has. The project needs no
``releases.csv`` to start. Then,
with the same ``kubernetes`` block as for ``runtraj submit``:

.. code-block:: bash

   runtraj schedule /project

It makes a Kubernetes CronJob, with ``kubectl apply``, and prints its name.
At 15 minutes past each hour (UTC) the CronJob starts one pod, which runs
``runtraj tick``. A tick

1. adds a release at each site for each hour of the last day that is at
   least ``--delay`` hours old (8 by default, at most a week, 168), and
   reaches back up to a week
   further to close a gap after the newest hour ``releases.csv`` holds, as
   after an outage;
2. writes ``releases.csv`` back, to the bucket when the inputs are on one;
3. runs those releases in the pod, as ``runtraj run --releases`` would, and
   exits with ``runtraj run``'s code.

Releases whose results exist are skipped, so each tick runs the new hour
and any of the last day that failed before, such as an hour whose met was
not out yet. We recommend the default delay for HRRR: NOAA's archive posts
each 6-hour file about 40 minutes after its last hour, and a run also needs
the hour after its release, so an hour's met is all there about 7 hours 40
minutes later.

With ``inputs`` set, ``runtraj schedule`` copies ``config.yaml``,
``sites.csv`` and ``tables/`` there, and ``releases.csv`` only while the
bucket has none: from then on the bucket's copy is the one each hour adds
to, so read it there. Without ``inputs`` the pods open the project folder
at its path here, as for ``runtraj submit``. A tick locks ``releases.csv``
(a file ``.releases.csv.lock`` beside it) while it adds to it, so a tick
run by hand to fill in a past day waits for the hourly one rather than
writing over its hours:

.. code-block:: bash

   runtraj tick s3://bucket/projects/my_project --now 2026-10-01T00:00

``--now`` is the time to act as if it were, in UTC; a time later than the
clock is refused. Each hour's pod has 45 minutes, unless
``active_deadline_seconds`` gives it another limit, and a pod still running
holds back the next. Scheduling the project again, after editing
``sites.csv`` or the ``kubernetes`` block, replaces its CronJob, which is
named for the project and where its inputs are. The manifest is kept in
``_kubernetes/<date_time>_<id>/cronjob.yaml`` in the project;
``kubectl delete cronjob <name>`` stops the schedule. ``runtraj status``
lists each hour's Job with the others.

.. _kubernetes-fetch:

Fetching the meteorology once
-----------------------------

50 pods whose releases fall on the same days, started together, each
download and crop the same files, even when they share the met directory on
one volume: none finds a file another is still getting (:ref:`fetch-once`).
Put the met ``directory`` on a volume every pod mounts
(read-write, such as a ``ReadWriteMany`` claim) and set ``fetch``:

.. code-block:: yaml

   execution:
     backend: kubernetes
     kubernetes:
       image: registry.example.org/runtraj-hysplit:1
       fetch: true
       volumes:
         - {claim_name: hrrr-arl, mount_path: /met}

``runtraj submit`` then gives each pod ``--fetch``: before its share runs,
a pod gets the met files of every unfinished simulation, as ``runtraj
fetch`` does, holding a lock where the inputs are (``.fetch.lock`` beside
``config.yaml``, on the bucket or the project's volume). The pods take
their turn. The first downloads the files while the others wait; each
after it finds them there and downloads nothing, and starts its share. A
pod that finished leaves a note, ``.fetch.done`` beside the lock, so
the pods after it do not list the project again. A window the archive does
not have counts as finished, since asking again gets the same answer: the
runs that need it fail on their own met check. A pod whose download was
cut off by an error a retry may get past leaves no note, so the next pod
tries again. ``runtraj submit`` removes the
note when it makes the next Job. The lock is rewritten every minute while
it is held, so a long download keeps it. Pods with their own met directories gain nothing from waiting, so
leave ``fetch`` off for them. With no met that downloads, the pods get no
``--fetch``.

Setting up Kubernetes
---------------------

A project runs on Kubernetes once you have four things: a container image
with runtraj and HYSPLIT, a cluster that ``kubectl`` points at, a bucket for
the inputs and results that the pods can reach, and the met. runtraj keeps no
database and runs no service, so the Jobs and CronJobs above are all it
leaves on the cluster.

This part makes each of them. `Try it on your computer`_ runs a small
project on a cluster on your own machine first, with no cloud account.
`Google Cloud`_ makes a real cluster and bucket, and `Another cluster`_ says
what changes elsewhere.

.. _kubernetes-image:

The image
~~~~~~~~~

runtraj publishes no image, since an image has to hold HYSPLIT's
``hycs_std``, which you download from NOAA ARL
(:doc:`../getting_started/installation`). Build one from a Linux HYSPLIT
folder (``exec/hycs_std`` and ``bdyfiles/``), copied next to this
``Dockerfile`` as ``hysplit/``:

.. code-block:: docker

   FROM python:3.13-slim
   RUN apt-get update \
       && apt-get install -y --no-install-recommends tini \
       && rm -rf /var/lib/apt/lists/*
   RUN pip install --no-cache-dir "runtraj[download]" gcsfs
   COPY hysplit/ /opt/hysplit/
   ENV PATH=/opt/hysplit/exec:$PATH
   RUN useradd --create-home --uid 10001 runtraj
   USER 10001
   ENTRYPOINT ["/usr/bin/tini", "--"]

``gcsfs`` reads and writes a Google Cloud Storage bucket; use ``s3fs`` for
an S3 one. ``tini`` runs as process 1, passes Kubernetes' stop signal on to
``runtraj`` (which exits with 3 and is retried) and reaps the finished
HYSPLIT processes. The image runs as user 10001 rather than root, the group
runtraj gives the pods' volumes (``fsGroup``), so a new volume is writable
without further setup. The pods meet the "restricted" Pod Security Standard
that some clusters enforce (``runAsNonRoot``, no privilege escalation, no
capabilities, the runtime's default seccomp profile), so the image must run
as a non-root user given by number (``USER 10001``, not a name). Add the package of each stage your project names, and pin the
versions you ran with. Then build it, and push it to a registry the cluster
can pull from:

.. code-block:: bash

   docker build -t us-central1-docker.pkg.dev/my-project/runs/runtraj-hysplit:1 .
   docker push us-central1-docker.pkg.dev/my-project/runs/runtraj-hysplit:1

and name it in the project's ``config.yaml``:

.. code-block:: yaml

   execution:
     backend: kubernetes
     kubernetes:
       image: us-central1-docker.pkg.dev/my-project/runs/runtraj-hysplit:1

We recommend a private registry: the image holds HYSPLIT, whose terms are
NOAA ARL's. Every pod must run the same ``hycs_std``, since its checksum is
part of each run's settings (:ref:`kubernetes-submit`), and ``runtraj
submit`` and ``status`` look for the results by the checksum of the
``hycs_std`` where they run: submit and check from a machine with the same
build. Give each build a new tag rather than reusing one, so that the pods
of a Job all pull the same image.

Try it on your computer
~~~~~~~~~~~~~~~~~~~~~~~

This runs a small project on a Kubernetes cluster on your own computer,
with `kind <https://kind.sigs.k8s.io/>`_ (Kubernetes in Docker) and a
stand-in S3 server inside the cluster. It takes about ten minutes, on
Linux: the HYSPLIT build below is for Linux on x86-64.

You need Docker, ``kind``, ``kubectl``, `uv <https://docs.astral.sh/uv/>`_
and a clone of the repository:

.. code-block:: bash

   git clone https://github.com/jmineau/runtraj.git
   cd runtraj
   uv sync --extra download
   uv pip install s3fs

The project is ``tests/kubernetes/demo``: two releases at the University of
Utah early on 2021-01-15, three hours back, 100 particles each, with its
inputs and results on the stand-in S3 server (its ``config.yaml`` has the
``kubernetes`` block). It needs a Linux HYSPLIT folder at ``/opt/hysplit``,
here and in the image: put your HYSPLIT folder there, the one with ``exec/``
and ``bdyfiles/`` in it (:doc:`hysplit_build`).

The meteorology
^^^^^^^^^^^^^^^

The pods read the met from a folder your computer shares with the cluster.
Download the one HRRR file the project needs, cropped to Utah (about 30 MB
once cropped; the download itself is 3.4 GB):

.. code-block:: bash

   uv run python -c '
   from arlmet.archives import HRRRArchive
   HRRRArchive().fetch("2021-01-15 00:00", "2021-01-15 05:59", dest_dir="met",
                       bbox=(-114.0, 39.0, -110.0, 42.0))
   '

runtraj reads the met's first file to name the results, so the met must be
at ``/met`` on your computer too, as in the pods:

.. code-block:: bash

   sudo ln -s "$PWD/met" /met

The cluster
^^^^^^^^^^^

Make a cluster whose node sees that folder at ``/met``:

.. code-block:: bash

   cat > kind.yaml <<EOF
   kind: Cluster
   apiVersion: kind.x-k8s.io/v1alpha4
   nodes:
     - role: control-plane
       extraMounts:
         - hostPath: $PWD/met
           containerPath: /met
           readOnly: true
   EOF
   kind create cluster --name runtraj --config kind.yaml

Build the image the demo names (``runtraj:ci``) from the short Dockerfile in
`The image`_ above: save it in a build context next to a copy of the HYSPLIT
folder, using ``s3fs`` for the demo's S3 bucket, then give it to the cluster:

.. code-block:: bash

   mkdir -p image
   cp -r /opt/hysplit image/hysplit
   cat > image/Dockerfile <<'EOF'
   FROM python:3.13-slim
   RUN apt-get update \
       && apt-get install -y --no-install-recommends tini \
       && rm -rf /var/lib/apt/lists/*
   RUN pip install --no-cache-dir "runtraj[download]" s3fs
   COPY hysplit/ /opt/hysplit/
   ENV PATH=/opt/hysplit/exec:$PATH
   RUN useradd --create-home --uid 10001 runtraj
   USER 10001
   ENTRYPOINT ["/usr/bin/tini", "--"]
   EOF
   docker build -t runtraj:ci image
   kind load docker-image runtraj:ci --name runtraj

Start the S3 server. ``tests/kubernetes/cluster.yaml`` also makes the
Secret that tells the pods where it is (``AWS_ENDPOINT_URL``) and a
PersistentVolumeClaim, ``met``, for the met folder:

.. code-block:: bash

   kubectl apply -f tests/kubernetes/cluster.yaml
   kubectl wait --for=condition=available deployment/s3 --timeout=300s
   kubectl port-forward service/s3 5000:5000 &

Run the project
^^^^^^^^^^^^^^^

Point your own shell at the same S3 server, through the port forward, and
make the bucket:

.. code-block:: bash

   export AWS_ACCESS_KEY_ID=test AWS_SECRET_ACCESS_KEY=test
   export AWS_DEFAULT_REGION=us-east-1 AWS_ENDPOINT_URL=http://127.0.0.1:5000
   uv run python -c "import s3fs; s3fs.S3FileSystem().mkdir('runtraj')"

Then submit and check, as on a real cluster:

.. code-block:: bash

   uv run runtraj submit tests/kubernetes/demo
   kubectl get pods --watch                     # Ctrl-C when both are Completed
   uv run runtraj status tests/kubernetes/demo

.. code-block:: text

   Project: .../tests/kubernetes/demo  total=2  complete=2  failed=0  interrupted=0  pending=0
   Jobs:
     runtraj-demo-2j4rc  complete  2 of 2 tasks done, 0 running  started 2026-11-21T00:24:32Z

``kubectl logs`` on a pod shows its ``runtraj run``. Submit again and
nothing is submitted: both simulations are complete. The results are
ordinary runtraj output on the bucket, under ``s3://runtraj/output``.

When you are done:

.. code-block:: bash

   kind delete cluster --name runtraj
   sudo rm /met

.. note::

   ``AWS_ENDPOINT_URL`` sends every S3 request to that server, including a
   met's ``download`` requests to NOAA's bucket. With an S3-compatible
   store such as MinIO, give the pods their met on a volume.

Google Cloud
~~~~~~~~~~~~

You need a Google Cloud project with billing, the
`gcloud CLI <https://cloud.google.com/sdk/docs/install>`_, and ``kubectl``
with its Google sign-in plugin:

.. code-block:: bash

   gcloud components install kubectl gke-gcloud-auth-plugin

   export PROJECT=my-project ZONE=us-central1-a
   gcloud config set project $PROJECT
   gcloud services enable container.googleapis.com storage.googleapis.com \
       artifactregistry.googleapis.com

A registry for the image (`The image`_), private to the project:

.. code-block:: bash

   gcloud artifacts repositories create runs --repository-format=docker \
       --location=us-central1
   gcloud auth configure-docker us-central1-docker.pkg.dev

The bucket
^^^^^^^^^^

.. code-block:: bash

   gcloud storage buckets create gs://my-runs --location=us-central1 \
       --uniform-bucket-level-access

The inputs go under ``gs://my-runs/projects/``, and the results under
``gs://my-runs/output``, so ``config.yaml`` says:

.. code-block:: yaml

   output: gs://my-runs/output
   execution:
     backend: kubernetes
     kubernetes:
       image: us-central1-docker.pkg.dev/my-project/runs/runtraj-hysplit:1
       inputs: gs://my-runs/projects/my_project

The cluster
^^^^^^^^^^^

Make a cluster with one small node, which runs Kubernetes' own pods, and a
pool of bigger nodes for the runs. The pool has no nodes until a Job asks
for them, and goes back to none when the Job is done, so it costs nothing
between runs:

.. code-block:: bash

   gcloud container clusters create runs --zone=$ZONE \
       --workload-pool=$PROJECT.svc.id.goog \
       --addons=GcpFilestoreCsiDriver \
       --machine-type=e2-standard-2 --num-nodes=1
   gcloud container node-pools create work --cluster=runs --zone=$ZONE \
       --machine-type=e2-standard-8 --spot \
       --enable-autoscaling --min-nodes=0 --max-nodes=20
   gcloud container clusters get-credentials runs --zone=$ZONE

``--spot`` makes the pool's nodes Spot VMs, much cheaper, which Google can
take back at any time. A pod lost that way is retried without counting
against its task's retries, so nothing is lost but time; leave ``--spot``
out for nodes that stay. ``--max-nodes`` caps the cost of one run.
``--addons=GcpFilestoreCsiDriver`` is for the met volume below.

A pod asks for ``cpus`` CPUs, and a node keeps a little of its own, so a pod
that asks for all 8 of an 8-CPU machine never starts. Ask for a bit less
(``cpus: 7``), or for half (``cpus: 4``, two pods to a node).

The pods' access to the bucket
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

``--workload-pool`` lets a Kubernetes service account act on the bucket
with no key to keep. Make one and give it the bucket:

.. code-block:: bash

   kubectl create serviceaccount runs
   NUMBER=$(gcloud projects describe $PROJECT --format='value(projectNumber)')
   MEMBER=principal://iam.googleapis.com/projects/$NUMBER/locations/global/workloadIdentityPools/$PROJECT.svc.id.goog/subject/ns/default/sa/runs
   gcloud storage buckets add-iam-policy-binding gs://my-runs \
       --role=roles/storage.objectUser --member=$MEMBER

``roles/storage.objectUser`` reads, writes and deletes files in that bucket
only. Name the service account in the ``kubernetes`` block:

.. code-block:: yaml

   execution:
     backend: kubernetes
     kubernetes:
       image: us-central1-docker.pkg.dev/my-project/runs/runtraj-hysplit:1
       service_account: runs

Your own computer reads and writes the bucket too (``runtraj submit``
copies the inputs there, ``runtraj status`` counts the results). Sign in
once, and install ``gcsfs``:

.. code-block:: bash

   gcloud auth application-default login
   pip install runtraj gcsfs

The met
^^^^^^^

With ``download: hrrr``, the met comes from NOAA's archive, which is
public. Keep it on a volume every pod mounts, so each file is downloaded
once, and set ``fetch`` so the pods get it in turn before they run
(:ref:`kubernetes-fetch`). The pods run on many nodes at once, so the volume must
be one that many nodes can mount and write (``ReadWriteMany``). On Google
Cloud that is Filestore, whose driver the cluster above has:

.. code-block:: bash

   kubectl apply -f - <<EOF
   apiVersion: v1
   kind: PersistentVolumeClaim
   metadata:
     name: met
   spec:
     accessModes: [ReadWriteMany]
     storageClassName: standard-rwx
     resources:
       requests:
         storage: 1Ti
   EOF

Then point the met at it, cropped to your region, and mount it:

.. code-block:: yaml

   mets:
     hrrr:
       download: hrrr
       directory: /met/hrrr
       subgrid_enable: true
       subgrid_bounds: {xmin: -114.0, xmax: -110.0, ymin: 39.0, ymax: 42.0}
   execution:
     backend: kubernetes
     kubernetes:
       image: us-central1-docker.pkg.dev/my-project/runs/runtraj-hysplit:1
       fetch: true
       volumes:
         - {claim_name: met, mount_path: /met}

Each 6-hour HRRR file is 3.4 GB before it is cropped; cropped to the box
above, a year of HRRR is about 30 GB. Filestore is billed for the size you
ask for, used or not.

A met directory on the pod's own disk, such as ``/scratch/met``, works
without a volume, but each pod then downloads every file its releases
need, and the releases of each day are spread over all the pods, so nearly
every pod downloads nearly every file. Leave ``fetch`` off then.

``runtraj schedule`` runs one pod at a time, so any volume works for a
schedule, also a ``ReadWriteOnce`` disk (``accessModes: [ReadWriteOnce]``
and no ``storageClassName``), which costs less.

Run it
^^^^^^

.. code-block:: bash

   runtraj submit ./my_project
   runtraj status ./my_project

`Submitting to Kubernetes`_ has the rest: the retries, what ``status``
lists, and the exit codes; `Running every hour`_ has the hourly schedule.

Another cluster
~~~~~~~~~~~~~~~

Any Kubernetes cluster works, with an ``s3://`` bucket on AWS or any
S3-compatible store. Without a workload identity, put the bucket's keys in
a Secret, and name it in ``secrets``; its keys become the pods'
environment:

.. code-block:: bash

   cat > aws.env <<EOF
   AWS_ACCESS_KEY_ID=...
   AWS_SECRET_ACCESS_KEY=...
   AWS_DEFAULT_REGION=us-west-2
   EOF
   kubectl create secret generic bucket-creds --from-env-file=aws.env
   rm aws.env

.. code-block:: yaml

   output: s3://my-bucket/output
   execution:
     backend: kubernetes
     kubernetes:
       image: registry.example.org/runtraj-hysplit:1
       inputs: s3://my-bucket/projects/my_project
       secrets: [bucket-creds]

On AWS's own clusters (EKS), an IAM role for a service account does what
Workload Identity does above: name that service account in
``service_account`` instead, and give the met an EFS volume
(``ReadWriteMany``). A store other than AWS also needs ``AWS_ENDPOINT_URL``
in the Secret; then the met must come from a volume, since a ``download``
would go to that store too (`Try it on your computer`_).

When you are done
~~~~~~~~~~~~~~~~~

Delete the met volume first, so its Filestore goes with it, then the
cluster:

.. code-block:: bash

   kubectl delete pvc met
   gcloud container clusters delete runs --zone=$ZONE

The bucket stays, with the results. ``gcloud storage rm --recursive
gs://my-runs`` deletes it and everything in it.

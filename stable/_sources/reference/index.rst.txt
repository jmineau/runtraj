API Reference
=============

Every public class and function, grouped by what it is for. To find out how
to do something, start with the :doc:`../guides/index` instead.

:doc:`core`
   ``Project``, the output directory, releases, simulations, particles, and
   grids.

:doc:`particles`
   The particle table a transport model run gives: its columns and units,
   and the met columns sampled for a model that writes only positions.

:doc:`concentration`
   The types of result a transport model makes, and the concentration
   grids of HYSPLIT's concentration mode.

:doc:`trajectories`
   The trajectory table of HYSPLIT's trajectory mode: its columns and
   units.

:doc:`transforms`
   Weighting particle rows (averaging kernels, pressure weighting, loss
   along the way), and sampling a gridded field at particles.

:doc:`layout`
   The files of an output directory, for reading them without runtraj.

:doc:`configuration`
   Every ``config.yaml`` option.

:doc:`cli`
   The ``runtraj`` commands, their options, and the exit codes.

:doc:`meteorology`
   Finding, downloading, and cropping meteorology files.

:doc:`execution`
   Running simulations locally or on a scheduler: run, submit, the workers,
   and the backends.

:doc:`plugins`
   The classes a transport model, a stage or a backend of your own
   subclasses, and the functions that test one.

:doc:`hysplit`
   The low-level HYSPLIT driver.

:doc:`flexpart`
   The files runtraj writes for FLEXPART 11, and its particles.

:doc:`exceptions`
   The exceptions runtraj raises.

.. toctree::
   :maxdepth: 2

   core
   particles
   concentration
   trajectories
   transforms
   layout
   configuration
   cli
   meteorology
   execution
   plugins
   hysplit
   flexpart
   exceptions

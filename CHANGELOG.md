# Changelog

All notable changes to runtraj are listed here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[PEP 440](https://peps.python.org/pep-0440/). runtraj is alpha software: before
1.0, a minor or pre-release version may change the public API.

## [Unreleased]

### Fixed

- A mask made from a table that `status` returned for a pyarrow, polars or pandas selection without `realization` selects the same simulations, not the first ones of the project. (#523)

## [0.1.0a10] - 2026-12-12

### Added

- Check lists a release outside the met's grid as met_domain. (#450)

### Changed

- **Breaking:** Hash the land-use and surface tables and the species file into the settings. (#393)
- **Breaking:** Read a transport model's directory from the project folder, like a met's. (#399)
- **Breaking:** The trajectory table's time is naive UTC, as the particle table's. (#405)
- **Breaking:** Crop the met whenever subgrid_bounds is set; remove subgrid_enable. (#410)
- Tidy the core and execution modules. (#412)
- **Breaking:** Drop Met's unused name, rename Met.check to check_files, and tidy the model code. (#413)
- **Breaking:** Take internal helpers out of __all__ and the API reference. (#415)
- Put the HYSPLIT version rules in one module. (#417)
- **Breaking:** Read the program's SHA-256 in build.py, and import hysplit_version from there. (#418)
- **Breaking:** Remove find_hycs_std, which is find_program("hycs_std", directory). (#419)
- Define FlexpartMetConfig in met.py, as HYSPLIT's met config is. (#420)
- Move three helpers to the module that uses them. (#421)
- **Breaking:** Name pressure weighting's columns release_pressure and pressure_weight. (#427)
- **Breaking:** Remove Simulation.particles_path and has_particles. (#428)
- **Breaking:** A release's vertical position is `height` and `height_ref`, where it was `altitude` and `altitude_ref` (`PointRelease.height`, `MultiPointRelease.heights`, the `releases.csv` and `sites.csv` columns, `Release.from_points`). A table with an `altitude` column is refused with the new name. (#441)
- **Breaking:** Delete PressureWeighting.reads_zsfc. (#493)
- **Breaking:** Backend kubernetes requires completions. (#494)
- **Breaking:** A FLEXPART met records where its grid is, not only its spacing and size. (#502)
- **Breaking:** TransportModel.run drops its window argument. (#495)
- **Breaking:** Refuse HYSPLIT settings no program reads in the mode they are set for. (#496)

### Fixed

- Match a multipoint release's particles by position when the points are far apart. (#388)
- Look for the transport model program of each distinct config. (#389)
- A project without a checkout directory opens, and check lists it. (#390)
- Read HYSPLIT no-data values in the particle file as NaN. (#392)
- Refuse a plug-in config with a field the run settings use. (#394)
- Remove a failure record when the next run starts. (#396)
- Refuse a release label named like a stage when it is added. (#397)
- Refuse a selection with a release id the project does not have. (#398)
- Submit reports a broken config.yaml, not a missing scheduler. (#400)
- FLEXPART's met makes its own checks: no GRIB file, or files that are not ERA5. (#403)
- A met window the archive lacks counts as fetched, so the tasks of a Job do not fetch again. (#404)
- `calc_pbl_height` checks z_top only for the methods that read it. (#407)
- Accept a seed under krand 4, as the realizations of krand 4 carry one. (#430)
- Read a time with a zone, or times with different UTC offsets, as UTC. (#431)
- One rule for the met steps a run gets at its end, so a FLEXPART run's last output has met values. (#432)
- Read another worker's settings file again when Windows refuses the open. (#437)
- Realizations with one thread are refused, since they would repeat one run. (#448)
- A met's crop folder is named by its product as well as its crop box. (#484)
- A downloaded met's archive options are part of its settings. (#485)
- The flexpart extra installs netcdf4, which opens FLEXPART's NetCDF-4 particle files. (#487)
- A stopped run with --no-skip exits with 3. (#492)
- Multipoint particles are matched to the nearest point in meters. (#491)
- A column release's release_height is the slab center its model gave. (#500)
- A project on a plug-in backend runs its own tasks. (#504)
- A release label named like a releases.csv column is refused. (#488)
- A boolean Series selection is read by its index, not its position. (#489)
- Release labels survive a round trip through releases.csv. (#498)
- A pyarrow or polars selection keeps its realization column, and repeated rows count once. (#499)

## [0.1.0a9] - 2026-12-08

### Added

- Kubernetes pods meet the restricted Pod Security Standard and cap the scratch disk. (#301)
- A concentration file records its release as JSON. (#297)

### Changed

- **Breaking:** every column a transport model writes has a readable name (`docs/reference/particles.rst` lists them). (#356)
- **Breaking:** a transport model says which particle columns it writes, and `runtraj check` reads them. (#355)
- **Breaking:** `n_workers` is required with backend `slurm` or `pbs`. (#291)
- **Breaking:** a release time keeps its seconds, and the release id names them. (#293)
- **Breaking:** `age` and `particle` are read back as the int32 they are stored as. (#298)
- **Breaking:** `trajectories()` tells realizations apart, and `particles()` refuses when no variant makes particles. (#296)
- **Breaking:** a transform from another package is named by its class, as a stage or a model is. (#300)
- **Breaking:** one `ProgramNotFoundError` for a transport model's missing program, raised for HYSPLIT and FLEXPART. (#299)
- **Breaking:** `task_share` is off the top level, `Output.write_particles` is deleted, and `VARIANT_NAME_RE` is out of `config.__all__`. (#295)
- **Breaking:** `run_window` moves to `runtraj.models`; `runtraj.meteorology` is the wind-error variograms. (#327)
- **Breaking:** `Variant` moves to `runtraj.variant`; `config.py` keeps `ProjectConfig` and the key checks. (#343)
- **Breaking:** the process pool and `run_releases` move to `runtraj.execution.pool`; `worker.py` runs one release. (#328)
- **Breaking:** the job-array helpers Slurm and PBS share move to `runtraj.execution.arrays`. (#329)
- **Breaking:** HYSPLIT's `driver.py` splits into `build.py` (programs, versions, refusals) and `particle.py` (the particle file, the checks after a run). (#331)
- **Breaking:** HYSPLIT's concentration records move to `concentration_config.py` and `maxpar_for` to `releases.py`; the repeated `ICHEM` and `KAGL` constants are merged. (#333)
- HYSPLIT reads a met's source from arlmet's catalog; runtraj's own folder walk is gone. (#292)
- `sampling.py` is split into field, met and mixed-layer modules. (#324)
- Cropping met files moves from HYSPLIT's `met.py` to `crop.py`. (#332)
- Copying a URL's inputs and the `--backend`, `--n-workers` and `--cpus` options move into `runtraj.execution`. (#325)
- One stop handler, and one workdir and log helper, for every transport model. (#317)
- The inputs' lock moves to a private `runtraj.execution._lock`. (#330)

### Fixed

- A stop that lands as a transport model starts is held until runtraj can end it. (#313)

### Changed

- **Breaking:** a transform from another package is named by `class: mypkg.Class` in `config.yaml`, as a stage or a transport model is, where it was `kind: mypkg.Class`. `kind` names a built-in only, so a class may have a setting of that name. `dump_transform` writes `class` for it, and a missing package raises `MissingClassError`, with the package's name and exit code 2 from the commands, where it was a bare `ImportError`.
- **Breaking:** `runtraj.task_share` is removed from the top level; it is `runtraj.execution.task_share`.
- **Breaking:** `Output.write_particles` is removed; `Output.write_result` writes particles as it does any other result (`runtraj.particles.write_particles` still writes a particle file by path).
- **Breaking:** `Variant` moves from `runtraj.config` to its own module: import it from `runtraj.variant`. `runtraj.config` keeps `ProjectConfig`.
- `runtraj.config.VARIANT_NAME_RE` is no longer in `runtraj.config.__all__`; it stays in the module.
- `Project.trajectories()` returns a `realization` column after `release` and `variant`, as `Project.particles()` does. Before, the rows of every realization of an ensemble came back with nothing to tell them apart.
- `Project.particles()` raises when no variant of the project makes particles, naming what to set, as `concentration()` and `trajectories()` do. It used to return an empty table.
- **Breaking:** `HYSPLITNotFoundError` is `ProgramNotFoundError`, with no alias, and a FLEXPART checkout that has not been built raises it too, where it raised a plain `FileNotFoundError`. It is still a `FileNotFoundError`.
- A concentration file records its release as JSON (`runtraj:release`), as a particle file does, beside the release id. The id of a multipoint release is a hash, so the file could not give its release back. Files written before still read; they lack the attribute.
- `read_particles`, `Project.particles()` and `Output.table` give `age` and `particle` back as int32, as the file stores them and as a trajectory table's `age` and `trajectory` read. They came back as float64, so code written for one result type tripped on the other.
- **Breaking:** a transport model with `needs_workdir` is always handed a workdir: `run_model` makes a temporary one when it is given none, where each model made its own. A model can name the file it writes its log to (`TransportModel.log_file`), and runtraj reads it in as the run's log or the failed run's `SimulationError.log`. HYSPLIT's and FLEXPART's `run` now need a workdir and return no log of their own: call them through `run_model`.
- `Project.run()` and `run_releases`, stopped by SIGTERM, ignore a second SIGTERM while they stop, as `runtraj run` does, so the cleanup that ends the transport model runs is not cut short.

### Fixed

- A Ctrl-C or SIGTERM that came just as HYSPLIT or FLEXPART started could end the worker and leave the model running on to the end. The stop now waits until the model has started, then ends it.

## [0.1.0a8] - 2026-11-29

### Changed

- Requires arlmet 0.1.0b16 (`arlmet>=0.1.0b16,<0.2`). With 0.1.0a7 and arlmet 0.1.0b16, `sample_met` silently sampled the met on 25000 m levels where it should use the met's own.
- Read HYSPLIT's message file as UTF-8, like every other text file.

### Fixed

- `sample_met` with `z_top=None`, and with `"auto"` for particles of a model other than HYSPLIT, samples on the met's own levels again, not on 25000 m levels.

## [0.1.0a7] - 2026-11-29

### Added

- `Bounds.from_bbox((west, south, east, north))` builds a `Bounds` from a bbox, and a four-item tuple or list is read as a bbox where runtraj takes a `Bounds`: the `subgrid_bounds` config field and `particles.runtraj.grid_exits`.

### Changed

- **Breaking:** `releases.csv` takes one name per column: `time`, `longitude`, `latitude`, `altitude`, `group` and `altitude_ref`, in lower case. A column under a name it used to accept (`long`, `lon`, `lati`, `lat`, `zagl`, `zmsl`, `z`, `height_ref`, or any upper case) is refused, naming the column to use. Release ids do not change.
- **Breaking:** the dry deposition's surface layer depth has no default of 50 m. Unset, it is HYSPLIT's own rule: the highest internal level at or below 75 m of the internal grid the particles record, which is 50 m on HRRR's grid. Particles that record no grid are refused, asking for the depth. A stage that left the depth unset records nothing for it, so it gets a new settings folder.
- **Breaking:** `sample_met` and `calc_pbl_height` follow the particles' transport model, named in `attrs["transport_model"]`. `sample_met`'s `z_top` defaults to `"auto"` (HYSPLIT's internal levels for HYSPLIT's particles, the met's own levels for another model's), and `calc_pbl_height`'s `method` defaults to `"hysplit"` for HYSPLIT's particles only. Particles that record no model are refused by default, naming `z_top=25000` or `method="hysplit"`, the old defaults.
- **Breaking:** `FailureReason` is `runtraj.exceptions.FailureReason`, with every reason a simulation fails with, including the new `RELEASE_REFUSED` and `NO_RELEASE_ROWS`. `runtraj.models.hysplit.FailureReason` is gone. The values are unchanged, so failure records written before still read.
- **Breaking:** `MissingClass` is `MissingClassError` and `WorkerDied` is `WorkerDiedError`, with no alias.
- **Breaking:** HYSPLIT's `PARTICLES_ICHEM` and `PARTICLES_SETTINGS` are `PARTICLE_ICHEM` and `PARTICLE_SETTINGS`, and `run_hyts_std(workdir, timeout)` runs `hyts_std` while `run_hycs_std(workdir, timeout)` runs `hycs_std` only; it has no `program` argument.
- **Breaking:** `runtraj.spatial.is_longlat` and `same_crs` are removed, and pyproj is no longer a required dependency (arlmet still installs it). Use `pyproj.CRS.from_user_input(crs).is_geographic`.
- Maps draw country borders instead of US state lines, and `particles.runtraj.plot.map(color_by=...)` takes any numeric column.
- `get_backend` raises `ValueError` for a class that is not a backend, as `get_model` and `get_stage` do; it was `TypeError`.
- A particle file FLEXPART wrote that cannot be read fails the run with reason `NO_PARTICLE_DATA`, and `read_particles` raises `FileNotFoundError` ("No particle file at ...") for a missing file.
- A Slurm submission folder holds `job.id`, the job array's id, as a PBS one does.
- `Oxidation` recovers the temperature from `pres` and `dens` with the gas constant arlmet uses (287.04), 0.003 % from before, and the `lon` and `lat` of a concentration file carry `standard_name` and `axis`.

### Fixed

- A met folder's catalog table is arlmet's own: beside the files when the folder is writable (a hidden `.arlmet-catalog-recursive.csv`, which catalogs skip), else in `ARLMET_CACHE_DIR` or the platform's cache folder. runtraj no longer passes `cache_dir=` to `arlmet.catalog`, so the tables it kept in `subgrid_dir/catalogs` and `runtraj/met_catalogs` are no longer read; delete them.
- A `varsiwant` that is set and holds `dswf` is refused on a `hycs_std` before 5.2.0, which fills `dswf` with 0 in every row. A run that sets no `varsiwant` leaves `dswf` out there.
- `tout` away from 0 is refused outside `mode: trajectory`, where it changed a particle run's settings folder without changing the particles.

## [0.1.0a6] - 2026-11-27

### Added

- Run FLEXPART 11 as a transport model with a `flexpart` block. FLEXPART particles are stored as float32, and every float column reads back as float64.
- Support HYSPLIT 5.0. krand 10 to 13 are refused before 5.1.0.
- A HYSPLIT run records the internal grid it prints in `MESSAGE` with its particles, and `sample_met` and `calc_pbl_height` sample on it.
- A met takes an optional `label`, so two mets that record the same settings can share a project. Without labels they are refused by `run`, `submit` and `runtraj check`, where before the second variant got the first one's particles.

### Changed

- **Breaking:** a project names its transport model. A `config.yaml` or `ProjectConfig` without a `models:` block is refused, and `run_trajectories` takes `model` with no default. No settings folder moves.
- **Breaking:** HYSPLIT's particle mode is `mode: particle`, in the singular; `mode: particles` is refused.
- **Breaking:** `check_model` is imported from `runtraj.testing`, not `runtraj.models`. `runtraj.models` is split into `base`, `registry` and `run`, and re-exports every other public name.
- **Breaking:** a transport model's `release_rows` takes the run's config. A column's particles are numbered by time step, as HYSPLIT releases them, when HYSPLIT writes no release rows; before, a release longer than one step put particles up to the column's height too high.
- Requires arlmet 0.1.0b15.
- Vertical levels are matched without a points-by-levels matrix.
- **Breaking:** `Project.run` and `Project.submit` take every argument by keyword. A release id list passed first was read as `skip_existing`, and the whole project ran or was submitted; it is now a `TypeError`. Pass `releases=` for a selection.
- **Breaking:** `age` (and `samt`) is in whole seconds, not minutes, in the particle table, the trajectory table and the CF export. The HYSPLIT readers convert HYSPLIT's minutes; FLEXPART's seconds are kept. A particle or trajectory file written before reads with the wrong unit: delete it and run again.
- **Breaking:** FLEXPART's particle temperature and the trajectory air temperature are `temz`, and `temp` is always the temperature at the lowest level. A stored FLEXPART particle or trajectory file holding the old `temp` is refused; delete it and run again. HYSPLIT's particle files are unchanged.
- **Breaking:** `run_many`, the transport model's `batched` flag, `run_model_many` and `run_result_batch` are removed, with the worker's batched path. A model runs one release per call.
- **Breaking:** `wait`, `job_script` and `fetch_script` are no longer in `runtraj.execution`; import them from `runtraj.execution.slurm`. `block_name` is removed, and `transport_config`, `STAGE_NAME_RE`, `STAGE_VERSION_RE` and `output.Kind` are out of their `__all__`.
- The refusals that told a user of a pre-release name what to write instead (`receptors.csv`, the `receptor` and `r_idx` columns, a variant's `from:`, a top-level `model`, `file_format`, `file_tres`, `subgrid_buffer`, `n_min`, several nested `ziscale` lists) are removed; those names are now unknown keys or columns.
- shapely is an optional `geometry` extra (included in `complete`); `Release.geometry` and `.points` name the extra when it is missing. The `visualization` extra needs matplotlib 3.8 or later.

### Fixed

- A column's particle k is in slab k on HYSPLIT builds that write release rows.
- FLEXPART takes the number of particles released from `numpar`, and places OUTGRID's cell at the release, not with its longitude and latitude swapped. It ends when the worker that started it is killed outright, as HYSPLIT does.
- HYSPLIT: DSWF is written in upper case, so hycs_std 5.2 and later fill the `dswf` column; ziscale's errors stay right on 5.3.0 and later; each krand=4 realization gets its own seed; the wind error settings are refused in the concentration mode on 5.3.0 and later; a trajectory release off the hour is refused before hyts_std 5.4.0; a `varsiwant` that leaves out a column of the particle table is refused; maxpar is sized for every time step of a multipoint release; a run that needs more than the 128 met files HYSPLIT reads is refused before it starts; met files of one name in different folders each keep their own crop; a short met crop's replacement is kept beside it when the rename is refused; HYSPLIT starts without the `HYSF_*` environment variables; `runtraj check` reports the krand and wind error refusals.
- `releases.csv` reads its coordinates exactly on pandas 2, so a release keeps its id, keeps its time to the minute, and is written in one step, so a stop part way cannot leave it empty or cut short. Backfilled releases stay on the hour.
- One settings hash gets one folder when two projects start it at once, and `status` leaves out a failure record a worker removes while it reads.
- Sampling takes the cell across the seam of a global field instead of `fill_value`.
- A Slurm or PBS wait stops with an error when `sacct` or `qstat` says nothing about the job for 30 minutes, and a SIGTERM while `run` or `tick` opens the project exits with 3, so the Slurm task is requeued.
- A URL project's inputs are copied into a folder of the process's own. Kubernetes spreads the releases left to run over a Job's pods and lists the project for the met once.
- `+proj=latlong` and `+proj=lonlat` are geographic, and a boolean mask with missing values is a selection.
- `oxidation` reads its oxidant field's levels in their own units: a field on pressure levels in Pa (or kPa, mb) is matched to a particle's `pres` in hPa, and levels in m or km to `zagl`, instead of picking the level nearest the number. Levels whose `units` cannot be matched to the particle column are an error; levels with no `units` are taken to be in the particles' units, as before.
- `oxidation` refuses particle times more than one step outside its oxidant field's times, instead of giving them the first or last step, which gave every row of a monthly climatology labeled with another year its December value. Relabel a climatology with the dates of the run.
- A job the scheduler refuses (`sbatch`, `qsub` or `kubectl` refusing it or missing, or `sacct` or `qstat` going silent while a run waits) ends `runtraj submit` and `runtraj run` with the scheduler's own message and exit code 2, not a traceback and exit code 4. The backends raise the new `runtraj.exceptions.SchedulerError`, a `RuntimeError`; a missing `kubectl` was a `FileNotFoundError`.
- An unquoted `time: 12:00:00` (or `walltime`, or any other `h:mm:ss`) in `config.yaml` or an `--execution` file stays the text `12:00:00`. PyYAML read it as the base-60 integer 43200, which Slurm took as 43200 minutes (30 days).
- A variant's `realizations` must be a whole number, 1 or more. A float such as `2.5`, a boolean, a string or a list is refused with an error naming the variant and the value, instead of being rounded (`2.5` ran 2 realizations, `true` ran 1) or ending `runtraj check` in a traceback.
- `Project.status` and `incomplete` list each results tree once per call. A lookup that found no folder listed the whole tree again for every variant, kind and realization, so a 50-member ensemble that had not run yet listed it 150 times; on an object store each listing is a request.
- `runtraj submit` without `--backend`, when `config.yaml` names no backend or `local`, exits with 2 naming the flag and `execution.backend`. `--n-workers` on a backend without workers is refused. A Slurm wait asks `squeue` when `sacct` is silent, and a job gone from `squeue` has ended.
- FLEXPART refuses a `loutstep` below twice `lsynctime`, and a multipoint release with more points than `numpar`, before it runs; both stop FLEXPART.
- A CONTROL file's two-digit year is read as HYSPLIT does (40 to 99 is 19YY, 00 to 39 is 20YY); `ControlFile.write` refuses a release time outside 1940 to 2039.
- A blank `group` cell in `releases.csv` is a release of its own, not a group of every blank row.
- A stage whose config class forbids extra keys gets runtraj's hint for an unknown key.
- A release label named like a column of `project.simulations` or `status()` (or like a stage) is refused, in `releases.csv` and in `add_releases`.
- `ProjectConfig.output` takes a `pathlib.Path` as well as a string, so `Project.init(..., output=Path(...))` works.
- On a filesystem without hard links (SMB, some FUSE mounts), two projects starting one settings hash at once can no longer both claim it.

## [0.1.0a5] - 2026-11-24

### Added

- Run HYSPLIT on Windows (`exec/hycs_std.exe`), and test runtraj on windows-latest.
- Run a project as a PBS Pro or OpenPBS job array with `backend: pbs`.
- A backend is a `Backend` class, found by name or by the import path of its class, so a scheduler runtraj does not submit to can be added from another package.
- A guide to running a project on any scheduler: the `--task` contract, GNU parallel and LSF examples, and the exit codes.
- `runtraj.testing.run_stage` runs a stage end to end through a project, on a replay transport model, so a stage in another package can test itself the way a project runs it.
- A stage may set `version`, which is part of the hash of its settings folders, so a fix that changes a stage's files makes new ones. A stage that never sets it keeps its folders.

### Changed

- **Breaking:** a transport model subclasses `runtraj.models.TransportModel` and a stage subclasses `runtraj.stages.Stage`. Each is a base class with every optional hook at its default, so a model or stage in another package writes `run` and sets its attributes. `BatchedTransportModel` is gone (set `batched = True` and override `run_many`), and so are `runtraj.stages.reads` and `result` (use `stage.reads` and `stage.result`).
- **Breaking:** a transport model's met hooks (`settings`, `check`, `fetch`, `downloads`, `open`) are on its met config, a subclass of `runtraj.models.MetConfig`. HYSPLIT's `MetConfig` is now `HysplitMetConfig`.
- **Breaking:** HYSPLIT's met files are found through `arlmet.catalog`, and runtraj's own `Catalog` is gone. This needs arlmet 0.1.0b14. A missing stretch is named by the met steps no file holds. A file cut partway through a time step is not used, two copies of one file fail a run naming both, and so does a short copy beside a longer one. The first run after upgrading reads every met file once to build the catalog (12 minutes on an archive of 16,724 files), and a task then takes about 5 to 9 seconds to list its folder.
- **Breaking:** a Slurm job array has ten tasks per worker. `n_workers` is the most tasks running at once, `n_tasks` is new, and `array_parallelism` is gone. A task that runs out of time has less left when it starts again.
- A stopped Slurm task is requeued by its job script, not by the worker. A stopped worker exits with 3 on every backend.
- The Slurm backend has a module of its own, `runtraj.execution.slurm`.

### Fixed

- Refuse volumes, names, images and delays that Kubernetes would refuse before anything reaches the cluster. `runtraj status` says when the output directory is missing, `runtraj push` warns about files the bucket has that the project no longer does, and `sites.csv` warns on a repeated site.
- A lock is taken and removed when Windows refuses its file for a moment.

## [0.1.0a4] - 2026-11-21

### Added

- Run HYSPLIT's concentration mode with `mode: concentration` and lists of pollutants and grids. Each release stores its concentration grids in one NetCDF file, read with `project.concentration` and `sim.concentration`.
- Set HYSPLIT's `ichem` in a concentration run: a grid for each release point or emission cycle, conversions between pollutants, mixing ratios, and a mixed-layer level.
- Run HYSPLIT's trajectory program with `mode: trajectory`. Each release stores a trajectory table, read with `project.trajectories` and `sim.trajectories`.
- `sim.result` reads what a simulation made, whatever its type, and `run_trajectories` returns what the settings make.
- A stage names the type of result it reads, particles unless it says.
- With `fetch` set in the `kubernetes` block, each pod gets the met files in turn before its share runs (`runtraj run --fetch`).
- A guide to setting up Kubernetes: the image, kind on your computer, Google Cloud and other clusters.

### Changed

- **Breaking:** a transport model's result has a type, particles or concentration. `ModelRun.particles` is now `ModelRun.result`, a model's `particle_files` is now `result_files(config)`, `Variant.particles_hash` is now `Variant.result_hash`, and the worker's `run_particles` is now `run_result`. Settings folders of particles keep their names.

## [0.1.0a3] - 2026-11-20

### Added

- Submit a project to Kubernetes as an indexed Job.
- Run a project every hour on Kubernetes with `runtraj schedule` and `runtraj tick`.
- `runtraj status` lists a Kubernetes project's Jobs and their tasks.
- Choose how `calc_pbl_height` finds the mixed layer, to match the transport model's run.
- `check_model`, the promises a transport model keeps.
- Export `ControlFile`, `read_namelist`, `stored_release` and `release_metadata`, and name the command group `ExitCodeGroup`.

### Changed

- **Breaking:** the transport model refuses releases and says where its particles started.
- Read HYSPLIT's particle file with pandas' C reader, three times faster than `numpy.loadtxt`.
- arlmet is capped below 0.2, so a release that drops a name cannot break a fresh install.

### Fixed

- Keep a failed run's workdir without the transport model's particle file.
- Read a table of several simulations one trajectory at a time.
- Raise `MeteorologyError`, also a `FileNotFoundError`, when a met's files cannot be found.
- Give each local pool worker its share of the CPUs as `OMP_NUM_THREADS`.
- Refuse inputs that gave a plausible wrong value, and name the argument, file and row when an input is refused. Times with a zone are read in UTC.
- Let `PressureWeighting`'s `surface_pressure` close the bottom slab and set the weights.
- Leave a run of a model that writes no log with no log, not runtraj's started line, and document a missing log.
- Name the download option, the HYSPLIT source and the pystilt extra in three error messages.
- Refuse a negative seed, which gave the same run as its positive.

## [0.1.0a2] - 2026-11-19

### Added

- Met sampling from any format arlmet converts, such as GFS and ERA5 GRIB:
  `sample_met` and `calc_pbl_height` take a Dataset in
  `arlmet.open_dataset`'s layout in place of ARL files. A transport model
  whose met files are not ARL files opens them for this with an optional
  `open_met` method, which `runtraj.models.open_met` calls.

### Changed

- runtraj requires arlmet 0.1.0b12 or later.

### Fixed

- Met sampling takes pressure from the met's vertical levels where the met
  has no `PRES` field, and refuses terrain-following and WRF met without it.
- Particle times that are not whole microseconds are sampled at their own
  time.
- Air density is the dry-air density where the met has no `SPHU`.
- `calc_pbl_height` gives no mixed-layer height where the met lacks the
  surface fluxes (`SHTF`, `USTR`); between a met time without them and one
  with them, it takes the height that exists.
- Met files that do not all hold the same variables are sampled for the
  ones they share, and one error names every variable that is missing. No
  met files at all is a clear error.

## [0.1.0a1] - 2026-11-19

The first release. runtraj runs particle dispersion models at scale: you give
it the times and places particles are released from, the meteorology, and the
settings to run under, and it runs the transport model once for each release,
on your computer or as a Slurm job array, and keeps the particles where you
can find them again.

### Added

- Projects: a folder holding `config.yaml` and `releases.csv`, whose
  simulations are every release under every variant (`runtraj.Project`).
- Releases: `PointRelease`, `ColumnRelease` and `MultiPointRelease`, read from
  and written to `releases.csv`.
- Variants and realizations: several sets of settings in one project, each
  writing to its own settings folder, and repeated runs with different seeds.
- HYSPLIT (`hycs_std`) as the built-in transport model, with its settings in
  a `hysplit` block; runtraj does not include HYSPLIT itself.
- The met catalog: finding the met files each release needs, checking them
  before a run, and downloading NOAA's archives (`runtraj fetch`, with the
  `download` extra).
- Stages, for what is made from the particles after a run, and other
  transport models, both plugged in by the import path of a class.
- Particle transforms for a lifetime, deposition, oxidation, pressure
  weighting and an averaging kernel.
- Met sampling: the met's mixed-layer height, air density, pressure and
  ground height at each particle, read from ARL files as HYSPLIT reads them
  (`runtraj.sampling.sample_met`), and HYSPLIT's mixed-layer height computed
  from the met's profile (`calc_pbl_height`).
- Running: `runtraj run` (or `Project.run()`) on your computer, `runtraj
  submit` as a Slurm job array, and `runtraj status`. A simulation is complete
  when its files exist, so an interrupted run picks up where it stopped.
- `runtraj check`, which finds what would stop a project's runs from its
  inputs alone.
- Output on a local disk or an object store, read back as plain DataFrames
  with the `.runtraj` accessor, and maps with the `visualization` extra.

# AGENTS.md

Orientation for contributors and coding agents working on runtraj: the
architecture, the invariants that must not break, and the workflow. Longer:
[CONTRIBUTING.md](CONTRIBUTING.md) and the docs (`docs/`, <https://jmineau.github.io/runtraj>).

> **Keep this file current.** If you change the module layout, the build/test
> commands, or learn a new invariant or gotcha, update the matching section in
> the same change. A section that no longer matches the code is worse than no
> section: fix it or delete it.
>
> Personal or machine-specific notes (local paths, cluster setup) belong in an
> untracked file, not here. Anything matching `*.local.md` is gitignored for
> this (e.g. `CLAUDE.local.md`); add your tool's local files to `.gitignore` if
> they are not covered. Some agents stop reading `AGENTS.md` once a local
> instruction file exists, so import or reference it from yours.

## Overview

runtraj runs particle dispersion models at scale; it is not a model. It
supports **HYSPLIT** (5.0 and later) and **FLEXPART 11**, installed by the user,
with no default: `config.yaml` names one in its `models` block. Any other model,
and a **stage** (what is made from the particles after a run), plug in by the
import path of a class. Alpha: **no backward-compatibility guarantees before
v1.0**, so prefer the clean design over a compatibility shim.

- **A stage in another package is only ever an example here.** runtraj
  imports no stage and names none in its code; where the docs need one, it is
  PYSTILT's footprint (`stilt.footprint.FootprintStage`), and nothing else of
  that package is named.
- **A change that breaks a plug-in** (the stage or transport model
  protocols, or the output layout) raises the minor version.
- **Config** is what the user writes, a class next to the code that uses it
  (`ProjectConfig`, `HysplitConfig`, ...). **Settings** are what a result was
  made with, as recorded; never a class. They keep a model's codes; columns get
  readable names (`PARTICLE_COLUMNS`). Words: the glossary and CONTRIBUTING.md.

## Architecture

`docs/development/architecture.rst` explains the design; in brief:

- **There is no index, manifest, or registry.** A project is a directory of
  inputs (`Project`: `config.yaml`, `releases.csv`) and an output directory
  (`Output`) several projects can share. Its simulations are releases ×
  variants. A `Variant`'s run settings hash to the folder of its model's
  result; each stage it uses has settings hashed with what the stage reads
  (`runtraj.identity`; `docs/reference/layout.rst`).
- **A model's result has a type** (`runtraj.results`): `particles`,
  `concentration` (a `DataTree`, NetCDF) or `trajectories`. A model's optional
  `result(config)` names it, `Variant.result` holds it; a stage reads one type
  (its optional `result`, `particles` by default) and a variant of another type
  refuses it.
- **`Project` reads; the workers write results.** `Project` writes only its
  inputs and knows no scheduler or compute root. **Tables are plain
  DataFrames; the verbs are on `Project`** (`status`, `incomplete`,
  `particles` take a selection of `project.simulations`); do not wrap the table
  in a class. `Output` has no folder classes: its methods take the kind
  (`particles` or a stage's name).
- **A plug-in imports only names in runtraj's `__all__`s** and copies any
  helper it wants. A package that adds a stage may subclass `Project` and
  `Simulation`; workers and stages get runtraj's classes, and nothing on disk
  names a subclass.

```
src/runtraj/
  cli.py          the runtraj command (Typer)
  project.py      Project: inputs, the simulations table, run/submit, status
  check.py, fetch.py  check_project (what would stop the runs), fetch_project (met the unfinished need)
  output.py       Output: the output directory; `completed`, the completion rule
  simulation.py   Simulation: a frozen (release, variant, output) value
  config.py       ProjectConfig;  variant.py  Variant;  identity.py  settings records, hashes
  stages.py       the Stage base class, get_stage, check_stage;  _plugins.py  a class by import path
  testing.py      run_stage (a stage end to end on the replay model), check_model (a model's promises)
  releases/       release classes, releases.csv, shared validation
  results.py      the result types: suffix, check, write, read; particles/, concentration.py, trajectories.py
  models/         base (the contract), registry (MODELS, get_model), run (run_model); hysplit/, flexpart/
  execution/      ExecutionConfig, backends (get_backend), runner, arrays (what Slurm and PBS arrays share),
                  worker, pool, slurm, pbs, kubernetes, inputs (bucket copies), _lock, schedule
  transforms/     particle transforms, each multiplying the `weight` column
  sampling/       field (sample_field), met (sample_met), mixed_layer (calc_pbl_height)
  meteorology.py, spatial.py, visualization.py, exceptions.py, _paths.py
  _transient.py   whether a retry may get past an error (exit 3 against 4)
  _process.py     a model's program in a session of its own, stopped and watched; `stop_once`, the first stop signal as KeyboardInterrupt
```

**A run** happens where `execution.backend` says: in this process, or as tasks
that each run `runtraj run --task i/N`, which rebuild the project in another
process (so a worker needs nothing outside the project and output directory). A
backend's differences live in its class, never in a branch on its name
(`docs/development/plugins.rst`, "Changing how work is run"). The unit of work is a release:
one model run per run-settings hash, then each missing stage file, after the
stages it `reads` (`run_release`, `run_stages`).

The import contracts in `pyproject.toml` (`just imports`) hold this shape: an
exhaustive `layers` contract (a new top-level module fails until placed), only
`runtraj.models` imports a model's package, no model's package imports
another's, and the project config reads no results and runs nothing. Config
classes do no I/O when they validate; `resolve` reads the files a stage's
settings name, and the model's version. The base `TransportConfig` gets a
parameter only when the core reads it.

## Invariants

- **Completion is by file**: `runtraj.output.completed`, over folder listings,
  is the one rule. Never add another, a registry, or a manifest. Bulk methods
  work from listings and release ids, never a `Simulation` per row.
- **One code path for a disk and an object store, no store class.**
  `Output.directory` is a `Path` (local fast path) or a `UPath` (`path.fs`);
  see `runtraj._paths`. A local output must stay as fast: time a large listing.
- **Identity is content.** runtraj never deletes or overwrites a results folder.
- **Time:** a naive time is UTC, and a time with a zone is converted to naive UTC
  on the way in (`runtraj._time.naive_utc`), never refused or kept as it is: every
  table runtraj gives has naive UTC times.
- **Averaging kernels need finite levels and values.** A missing sample can
  give a particle a NaN weight that a sum skips. Check tables as well as
  inline kernels and name the release for a bad table entry.
- **The CLI stays thin.** Orchestration does not belong in `cli.py`.
- **ARL met I/O goes through [arlmet](https://github.com/jmineau/arl-met)**; FLEXPART's GRIB, through eccodes (valid times) and cfgrib with arlmet's converters (`FlexpartMetConfig.open`).
- **runtraj ships no HYSPLIT file**: `directory/exec/hycs_std` (or `hyts_std`)
  and `bdyfiles/`, else `PATH`. The program's SHA-256 is in the run hash, read on
  first use (`Variant.build`); its printed version is recorded, never hashed.
  Without the program a project still opens (`Variant.readable_run_settings`).
- **Pydantic for all configuration**: plain `Field(default, description=...)`,
  flat inside its block, except a list of flat records the model itself takes
  (HYSPLIT's `pollutants`, `grids`); CONTRIBUTING.md, "Adding configuration fields".

## Development

`just` lists every recipe; CI runs the same ones. Before a pull request:
`just quality-check` (ruff, pyrefly, import contracts, docstring coverage, unit
tests), `just pre-commit`, `just build-docs` (runs every example; warnings are
errors). Tooling comes from [jmineau/python-template](https://github.com/jmineau/python-template).

### Tests

`just test` runs every test without the `integration` marker; warnings are
errors. The `integration` tests run real HYSPLIT or replay the runs recorded in
`tests/recorded/hysplit/<version>/` (`just test-replay 5.4.2`); a change to what
runtraj gives HYSPLIT fails the replay until someone with the builds runs
`just record` (CONTRIBUTING.md, "Testing against real HYSPLIT"; FLEXPART too).

A test file that needs an extra imports it with `require`
(`tests/fixtures/platform.py`): it skips without it, and fails in CI. The toy
stages and toy transport model (`tests/fixtures/stages.py`, `models.py`) stand
for plug-ins in other packages; the toy model is made unlike HYSPLIT on purpose.
Never commit met files.

### Code conventions

- Prefer code a scientist can read and debug over micro-optimizations, unless
  a profile shows the cost; HYSPLIT and I/O dominate real runs.
- **Windows is tested.** Text files use `encoding="utf-8"`; HYSPLIT's inputs
  also `newline="\n"` and `as_posix()` paths. Programs are `.exe` there
  (`build.program_file`), stand-ins `.cmd` (`program_path`); a POSIX-only test
  gets `@not_on_windows("why")`. Windows refuses a rename onto an open file, so
  `_settings.yaml` uses `atomic_path(path, replace=False)` and a met crop that
  cannot be replaced gets a hidden sibling (`crop._spare`).
- Python 3.11+, no backports. NumPy-style docstrings, summary on the second
  line (`D213`). Fix types at the source, not with `typing.cast`; for an error in
  a library's stubs, `# pyrefly: ignore[<code>]` on the line above, after a
  comment saying why.
- Exceptions live in `runtraj/exceptions.py`, each subclassing `RuntrajError`
  and a builtin; plain input checks raise builtins such as `ValueError`.

### Documentation, commits

A user-facing change updates the docs in the same change; examples run when the
docs build, so they use small or public data and seed their random numbers. Voice
and words: CONTRIBUTING.md, "Writing documentation". Conventional Commits, each
message the line a user would read: a pull request leaves `CHANGELOG.md` alone.

## Gotchas

- **Results are plain data**: `sim.particles` is a DataFrame with the
  `.runtraj` accessor; a missing one raises `FileNotFoundError` (test with
  `has("particles")`).
- **`project.simulations` is built once and copied** on each access; a
  hand-edited `config.yaml` needs a new `Project`.
- **A failure record** (`<release id>.failure.yaml`) is a note completion never reads.
- **A stage's `config_class` reads back what its `settings` wrote** (a stored
  folder is found that way; `check_stage`), and its file is written at a
  temporary path (`docs/development/plugins.rst`, "Adding a stage").
- **Met that ran out is a failure; a domain exit is not.** HYSPLIT's warnings
  are unreliable, so `Met.check_files` stops a run on missing or damaged met first,
  and `check_met_stop` fails one that stopped early well inside the domain.
- **One rule for the met steps at a run's end.** A run gets the met steps
  around every time it computes at, found for `runtraj.models.met_window`
  by each met's file search, check and download; a met states only
  `needs_next_step`, whether a run ending exactly on a step also needs the
  next one (HYSPLIT no, FLEXPART yes: without it the last output's met
  values are NaN). `runtraj.testing.check_end_of_met` holds a met to it;
  never widen or trim a window anywhere else.
- **HYSPLIT's and FLEXPART's own behavior** explains code that looks odd
  (`read_cdump` told the `ICHEM`, a trajectory run's short `SETUP.CFG`, line
  sources, `MAXPAR`, FLEXPART's exit status 0): `docs/reference/hysplit.rst`
  and FLEXPART's two pages (`docs/guides/flexpart.rst`, `docs/reference/flexpart.rst`) say what each run showed. Keep them current with the code.
- **Realizations are an axis**: one variant, `realization=k/` partitions, `seed + k`.
- **Release heights come from the `age = 0` row**, or from the model's
  `release_rows` when it writes none, as HYSPLIT does; with neither, a column
  or multipoint run fails `NO_RELEASE_ROWS`.
- **Never name a workdir from the simulation alone**: each run gets a new path
  in the compute root (`_new_workdir`), so projects can share one.
- **The pool is a `ProcessPoolExecutor`** holding at most `cpus` releases. A
  worker killed outright breaks it: `run_releases` raises `WorkerDiedError`.
  Workers must exit on SIGTERM, but the executor's loop catches `SystemExit`, so
  `_pool_run` ends the process itself. Windows has no SIGTERM: `_end_worker`
  ends the tree with `taskkill /T`. A worker killed outright runs no `finally`,
  so the model's process ends with it through `_process.ended_if_this_process_dies`
  (a watchdog `sh` on POSIX, a job object on Windows).
- **A pool with `cpus` above 1 first starts one idle worker**
  (`_check_workers_can_start`, not under `fork`), so a script without
  `if __name__ == "__main__":` gets a clear error instead of a dead pool. Tests
  that fake the pool patch it out.

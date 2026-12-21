# Contributing to runtraj

Bug reports, documentation fixes, and code are all welcome. This page covers
how to set up a checkout, the checks a change has to pass, how to write the
docs, and how to add the most common kinds of extension.
[AGENTS.md](AGENTS.md) describes the architecture and the rules the code
relies on.

## Getting started

1. Fork the repository on GitHub and clone your fork:
   ```bash
   git clone https://github.com/YOUR_USERNAME/runtraj.git
   cd runtraj
   ```
2. Install the package and the development tools into `.venv` with uv:
   ```bash
   uv sync
   ```
3. Install the pre-commit hooks:
   ```bash
   uv run pre-commit install
   ```
4. The unit tests need no HYSPLIT: they put a stand-in first on `PATH`.
   The tests that run HYSPLIT (`integration`) need the test met files, and
   either a HYSPLIT folder's `exec/` on `PATH` (with its data tables in
   `bdyfiles/` beside it) or the runs recorded in this repository:
   `just test-replay 5.4.2` needs no HYSPLIT
   ([Testing against real HYSPLIT](#testing-against-real-hysplit)). Without
   either, those tests are skipped. The FLEXPART ones need a FLEXPART
   build and ERA5 ([Testing against real FLEXPART](#testing-against-real-flexpart)).
   The docs build needs a HYSPLIT folder
   on `PATH` too: `just replay-folder 5.4.2 DEST` makes one that replays the
   recorded runs.

## Making a change

1. Create a branch:
   ```bash
   git checkout -b feature/your-feature-name
   ```
2. Make your change. New behavior needs a test, and a bug fix needs a test
   that fails without the fix. User-facing changes need a docs update.
3. Run the checks:
   ```bash
   just quality-check   # ruff, pyrefly, the import contracts, docstrings, and the unit tests (with the docstring examples)
   just pre-commit      # all pre-commit hooks
   just sync-floors     # optional, then `just test`: every dependency at its minimum, as CI's "minimum dependencies" job does
   ```
4. Commit with a [Conventional Commits](https://www.conventionalcommits.org/)
   message (`fix(slurm): ...`, `docs: ...`), push to your fork, and open a
   pull request. Leave [CHANGELOG.md](CHANGELOG.md) alone: the release notes
   are drafted from these messages when the maintainer releases.

## Testing against real HYSPLIT

runtraj includes no HYSPLIT, and NOAA ARL's builds are not ours to download in
CI, so CI tests runtraj against real HYSPLIT runs recorded where a build is
licensed. A recorded run (a *case*) is one call of a HYSPLIT program: the files
runtraj gave it (`CONTROL`, `SETUP.CFG`, ...), the files it wrote, what it
printed and its exit status. The cases are in `tests/recorded/hysplit/<version>/`,
with a `recorded.yaml` naming the build's SHA-256, its printed version, the
date and the met files. No HYSPLIT program and no met file is committed:
HYSPLIT's results from archived met may be shared, its programs may not.

runtraj supports HYSPLIT 5.0 and later. We record the oldest version
(5.0.2, the last 5.0 release) and the newest:

| Version | Build | Programs |
|---|---|---|
| 5.0.2 | the oldest supported, built from NOAA's repository | `hycs_std`, `hyts_std` |
| 5.4.2 | NOAA ARL's public build, from [ARL's download page](https://www.ready.noaa.gov/HYSPLIT_linux.php) | `hycs_std`, `hyts_std` |

A version in between is recorded only when it changes something runtraj reads.

**Replaying.** `just test-replay VERSION` runs the integration tests with a
HYSPLIT folder whose programs replay the cases: each finds the case with the
same inputs, writes its files and exits as it did. A met folder in `CONTROL`
is compared as `<met>/`, so cases replay on any machine with the test met
files. CI runs it for each version, on Linux, macOS and Windows. `just replay-folder VERSION DEST` makes
such a folder for anything else; put the `exec/` it prints first on `PATH`.
The Kubernetes test replays its own cases, `tests/recorded/kubernetes/5.4.2/`
(`tests/kubernetes/README.md`). The docs build replays 5.4.2 the same way,
with the runs of its pages recorded beside the tests'.

**When a replay fails.** Inputs no case has fail the run, and the test session
lists them at its end ("HYSPLIT runs with no recording"), kept in
`tests/recorded/.misses/` to compare with the cases' `inputs/`. If runtraj now
writes them on purpose (a new setting, a new test), record again. A change that
should not change what runtraj writes is a bug the replay caught.

**Real builds in a private workflow.** A private workflow in the maintainer's
repository builds each version listed here (how, below) and runs `just test-real` on it,
every day when `main` or `dev` moved and by hand for a commit the maintainer
names. It posts a commit status, `HYSPLIT (real)`, to the commit it
tested, naming the versions that passed, and nothing else: no log and no link.
It never runs a pull request on its own. The versions are 5.0.2, 5.1.0, 5.2.3,
5.3.4 and 5.4.2, and `dev` too, which runs but is left out of the posted status
until its known crash (NOAA's `initdat`) is fixed. It lasts as long as the
maintainer has access to ARL's repository: a new maintainer forks ARL's
repository, copies the workflow and sets its access tokens. It runs the FLEXPART
tests below as well, posting `FLEXPART (real)`.

**Building a version.** The recorded runs and the private workflow's nightly tests use
builds of NOAA ARL's source, which "is not to be redistributed to anyone else
without permission", so nothing built is committed. Every version is built the
same way from its tag (`hysplit.vX.Y.Z` in ARL's repository; the development
branch is `dev`) with gfortran 13:

1. Copy `Makefile.inc.gfortran` to `Makefile.inc` and append one line,
   `FFLAGS+= -fallow-argument-mismatch -static`. gfortran 10 and later refuse
   `chmgea.f`'s argument mismatches without the flag.
2. `make library/libhysplit.a` in the source folder, then `make hycs_std hyts_std`
   in `exec/`.
3. Copy the two programs to `<build>/exec/` and `ASCDATA.CFG`, `LANDUSE.ASC`,
   `ROUGLEN.ASC` and `TERRAIN.ASC` from `bdyfiles/` to `<build>/bdyfiles/`.

A static build runs without the compiler's libraries and is repeatable: 5.1.0
built position-independent gives different particles on each run, because they
depend on where the program loads in memory. `dev` is the exception: its
`hycs_std` is linked with OpenMP and, built static, is killed by `SIGSEGV` at
the start of every run, so it is built dynamic: replace the flag with `-Wl,--disable-new-dtags,-rpath,'$$ORIGIN/../lib'` and copy the compiler's
`libgfortran`, `libgomp`, `libquadmath` and `libgcc_s` to `<build>/lib/`.

**Recording.** Recording needs each build, so it is done by hand, on a
machine where HYSPLIT is installed. List the builds in `hysplit-builds.toml`
at the repository's top (it is not committed), one HYSPLIT folder (`exec/`
and `bdyfiles/`) per version:

```toml
[builds]
"5.0.2" = "/path/to/hysplit-5.0.2"
"5.4.2" = "/path/to/hysplit.v5.4.2_RHEL8.10_public"
```

Record on the met files CI uses: the ones `RUNTRAJ_TEST_FETCH_MET=1` downloads
and crops into `tests/met_cache/` with the arlmet in `uv.lock` (23.9 GB
downloaded, 211 MB kept). Another copy of the same hours, cropped another way,
gives other numbers, and a replay stops at its start when the met files differ
from the ones in `recorded.yaml`. Then, with `RUNTRAJ_TEST_MET_DIR` set (or the
met files in `tests/met_cache/`):

```bash
just test-real        # the integration tests on each real build
just record           # replace tests/recorded/hysplit/<version>/ for each build
just record 5.4.2     # one version only
just record-kubernetes  # the Kubernetes test's runs, on 5.4.2, in tests/recorded/kubernetes/
```

`just record` runs the integration tests on the build with a folder whose
programs run the real one and save each call (for 5.4.2, the docs build too),
then writes `recorded.yaml`. A
case leaves out the files runtraj never reads (`NOT_RECORDED` in
`tests/fixtures/replay.py`, `PARTICLE.DAT` the largest), and the rest are
compressed with xz. Commit the cases with the
change that made them. HYSPLIT's random numbers make the particles differ from
run to run unless a run sets a seed, so a new recording changes every case's
output: record only when the inputs changed or a version is added.

**What each version does.** The tests in `tests/integration/test_hysplit_*.py`
pin HYSPLIT behaviors that differ between versions, several of which runtraj
works around. Each asserts what HYSPLIT should do and is marked
`xfail(strict=True)` on the versions with a known bug, so a version that fixes
it fails the run (`XPASS`) as much as one that gains it. They take the version
from `RUNTRAJ_HYSPLIT_VERSION`, which `just test-real` sets from
`hysplit-builds.toml` (`dev` names NOAA's development branch, which counts as
later than every release), else from what `hycs_std` prints, and skip on
replayed and recorded runs.

## Testing against real FLEXPART

The unit tests run FLEXPART's part of runtraj on a stand-in program and a
slice of one real run. The tests in `tests/models/flexpart/test_real_flexpart.py`
(marked `integration`) run a real FLEXPART 11 on ERA5, and skip unless two
environment variables name a build and its met:

- `RUNTRAJ_TEST_FLEXPART_DIR`, a FLEXPART 11 checkout built with `numpf = 3`
  in `src/par_mod.f90`, because flex_extract writes three precipitation
  fields. `make eta=no` builds `src/FLEXPART`, which every test runs;
  `make clean` and then `make eta=yes` adds `src/FLEXPART_ETA`, which the eta
  test runs (it skips without it). The rest of the build is in FLEXPART's own
  documentation.
- `RUNTRAJ_TEST_FLEXPART_MET_DIR`, a folder of hourly ERA5 on model levels
  from flex_extract, from 04:00 to 18:00 UTC on 1 June 2023, over a domain
  around Salt Lake City (the tests were written on 125 to 100° W, 30 to 50° N
  at 0.25°, 21 MB a file).

```bash
RUNTRAJ_TEST_FLEXPART_DIR=/path/to/flexpart RUNTRAJ_TEST_FLEXPART_MET_DIR=/path/to/era5 \
  uv run pytest tests/models/flexpart -m integration
```

Each test is one or two FLEXPART runs of 1000 particles for 6 hours: a point,
a column and a multipoint release, one thread twice (the particles must be the
same), four threads, the eta build, and a run FLEXPART stops with a Fortran
`STOP`, which exits with status 0 and must still fail. On 8 cores of a
cluster node the seven take about 90 s, each run 6 to 12 s, and a build of
either program takes about 20 s on 4 cores. The public CI runs none of them;
the private workflow above does.

## Writing documentation

The sources are in `docs/`: `getting_started/` (install, quickstart),
`guides/` (task-oriented how-tos, one task per page), `reference/` (API pages
built from docstrings, and the table of every `config.yaml` key, made by the
`config-model` directive in `docs/_ext/`), and `development/`
(architecture). A user-facing change updates the docs: the guide
when what the user does changes, the reference otherwise. `just build-docs`
must pass, and warnings are errors. The build is nitpicky, so every
cross-reference must find a page: name an object as its page does
(`` :class:`~runtraj.execution.SlurmConfig` ``, not `SlurmConfig`, in a docstring
that other pages show, such as a summary or a field description), and write a
name that has no page as plain code. The Documentation workflow builds the
docs on every pull request and publishes `main` as `dev/` and each release
under its version.

### Voice

Docs, docstrings, config field descriptions, and CLI help are written for
scientists who want to run the model and trust the result. Our models are the
xarray and MetPy user guides, and Herbie's tutorials.

- **Start from the reader's goal.** Open a page or section with what the
  reader wants to do and why it matters to their result. Then show it.
- **Recommend.** When there is a choice, say which one we would use and why
  ("Start with HRRR, because its 3 km grid resolves the valleys around a
  city"). "We" is the developers, "you" is the reader.
- **Give the reason in the same sentence.** Join cause and effect with
  "because" or "so". Keep one point per paragraph, and let a sentence be as
  long as its reason needs.
- **Show real output, and say what to notice in it.** Prefer an `ipython`
  block to a `code-block`, and a figure to a paragraph that describes one.
- **A guide holds what the reader acts on.** Exact rules, failure behavior,
  file-name rules and internals go in the docstring (Notes) and the
  reference. Measured accuracy goes on a Development page, with its test or
  study. A bug fix changes a guide only when it changes what the user does.
- **Say it once.** A caveat lives on one page, and the others link to it.
- **Use the reader's words.** Release, particles, meteorology.
  Internal names (store key, publish, resolve) belong only on pages about
  internals. Describe a config's fields (its parameters) in plain English,
  naming no class or module. Words to use:

  | Say (user-facing) | Not |
  |---|---|
  | settings folder | key, hash, identity |
  | transport model (in full) | model, when the weather model or a modeled value is near |
  | particles (the table); run (the verb); trajectory (one particle's path) | run as a noun for the result |
  | workdir (one simulation's folder); compute root (where workdirs are made) | scratch, except the output's `scratch/` folder |
  | log, met files | provenance |
  | release id; simulation (a release under a variant) | simulation ID as a folder |
  | the settings of a variant | resolve, record, `model_copy`, frame, handle |
- **Say it plainly.** No metaphors ("a dial worth turning"), no selling
  ("powerful", "seamless"), no filler ("note that", "it's worth noting").
  Use American spelling (meters, modeled, center).

Each kind of page has its own job:

- **Getting Started** tells one story, from a release to its particles,
  and says what to notice in each output.
- **User Guide** pages each cover one task, in the order a user meets them.
  A page opens with why the reader would do it, recommends a default, shows
  real output, and ends by linking to checking for when it goes wrong.
- **API Reference** pages are complete and exact, so the edge cases live
  there.
- **Development** pages hold the architecture.

Some habits make text read as machine-written. Avoid them:

- Colon reveals: "runtraj does one thing: it follows the air." Write
  "runtraj follows the air."
- "X, not Y" contrasts when nobody suggested Y.
- A bold sentence at the start of a paragraph that states its point.
- A page that begins "This page covers", and closing sentences that restate
  the paragraph.
- A run of sentences that each say what something does *not* do.
- Lists of three out of habit.
- Asides about what the code does "deliberately" or used to do.
- Labels invented on one line and referred to later ("the first case").

Before you commit a page, read it top to bottom as someone who has never run
a transport model. If a paragraph is there because of a bug fix, move it to the
reference.

Docstrings follow the NumPy style. The summary line says what the object is
or what the function returns. Parameter descriptions give the meaning and
units, not the type again. Check every example and claim against the code
when you write it.

### API pages

Each class has a page with tables of its attributes and methods, and each
member a page of its own; a subclass lists what it defines and links to what
it inherits. `docs/_templates/autosummary/class.rst` is runtraj's own (it
renders config models through `config-model`). `docs/_ext/api_pages.py`,
from python-template, decides which members get a row (not pydantic's, so no
list of them is kept) and what is inherited.

A property or attribute's page is where its See Also and Examples go, as in
pandas. Give each public one a docstring that says what it is, and add See
Also or Examples where they help; one with no docstring shows an empty row.
Napoleon reads a first line of the form `text: more text` of a property, an
attribute, or module data as `type: description`, so keep a colon out of
the middle of that line.

Module data such as `PARTICLE_SCHEMA` is listed under the package that
exports it (`runtraj.particles`). autodoc looks for its `#:` comment in that
module, where there is none, so `reexported_data_comment` in
`docs/conf.py` takes the comment from the submodule that defines it.
Without the hook, a page shows the docstring of the object's type
("Built-in immutable sequence.").

### Examples in the docs

Examples run when the docs build, so they show real output, and the build
fails when one breaks.

- **A figure in a docstring:** put a `.. plot::` directive in the Examples
  section. Its code runs (doctest `>>>` lines work), and the figure appears
  under it.

  ```rst
  Examples
  --------
  .. plot::

     >>> import matplotlib.pyplot as plt
     >>> _ = plt.plot([0, 1, 2], [0, 1, 4])
  ```

- **Code in an .rst page:** an `.. ipython:: python` block runs and shows
  each line with its output, as in an IPython session. Changing a
  `.. code-block:: python` to `.. ipython:: python` is enough to make it
  run. For a figure, put `@savefig name.png` on the line above the plotting
  call.

  ```rst
  .. ipython:: python

     import matplotlib.pyplot as plt
     import runtraj

     runtraj.__version__

     @savefig squares.png width=5in
     plt.plot([0, 1, 2], [0, 1, 4]);
  ```

  A block that raises or warns fails the build; `:okexcept:` or
  `:okwarning:` under the directive allows one that is meant to. All .rst
  pages share one session, so each page imports and defines what it uses.
  Split a long block so that no multi-line statement is its 10th (or 100th)
  statement: the directive runs only the first line of that one.
- **Examples in docstrings are tests too:** every `>>>` line under `src/` runs
  with `just test` (`--doctest-modules`), so an example that stops matching
  the code fails. One that needs a HYSPLIT run, met files or the network gets
  `# doctest: +SKIP` on its `>>>` line.
- **When they run:** `just build-docs` runs everything, as CI does.
  `just docs-serve` reruns a page's blocks whenever that page is rebuilt.
- **Notebooks, and code cells in Markdown pages,** are off in this project.
  `copier update --data docs_notebooks=true` turns them on; it adds myst-nb,
  and Jupyter with it, to the dev tools.
- **Data:** the docs build on GitHub Actions, so an example uses synthetic
  data, a small file in the repository, or a public download, never a
  machine-specific path. Seed random numbers so the figures don't change from
  build to build.
- **The Getting Started page runs a real simulation** on the met files the
  tests cache (`tests/met_cache`, 14 and 15 January 2021 around Salt Lake),
  in a temporary folder. `just build-docs` needs them: set
  `RUNTRAJ_TEST_MET_DIR` to that folder, or fetch them once with

  ```bash
  RUNTRAJ_TEST_FETCH_MET=1 uv run pytest \
    tests/models/hysplit/test_release_assignment.py::test_hysplit_multipoint_release_points_follow_control_order \
    --setup-only -q
  ```

  The fetch is large. NOAA's HRRR files cover the whole CONUS grid and are
  3.42 GB each; each is downloaded whole and then cropped to the 130 by 129
  cells around Salt Lake, which keeps 30.2 MB. The seven blocks the tests need
  therefore download 23.9 GB, all seven at once into `tests/met_cache`, so that
  folder's disk needs about 24 GB free while it runs. After the crop it holds
  211 MB. The time depends on your connection (at 10 MB/s it is about 40
  minutes). Fetch once, and keep the folder: a file already in it is not
  downloaded again.

  A release on the page must stay inside that time window. `docs.yml`
  restores the same cache the tests use.
- **The guides that open a project start from a sample project**
  (`docs/_ext/docs_examples.py`): four releases an hour apart on 15 January
  2021, run once per docs build (about 40 s) and copied into a temporary
  folder for each page. A page starts it from a hidden block
  (`docs_examples.temp_workdir(sample=True)`) and goes back with
  `os.chdir(docs_cwd)` at its end, so the page's files land in the
  temporary folder.
- **Optional dependencies:** the `dev` group installs
  `runtraj[complete]`, so the plotting extra (`visualization`) is there in
  CI. If an example needs another extra, add `runtraj[extra]` the same way.

## Adding configuration fields

`config.yaml` is blocks: `mets`, `models`, `stages`, and `variants` each map a
name to a block, and `ProjectConfig(...)` and `Project.init(...)` take the same
blocks. Inside a block the settings are flat: fields such as `seed`, `numpar`,
and `ziscale` are keys of the `hysplit` block under `models`. Don't add
nested parameter objects inside a block.

Each HYSPLIT setting is a field of `HysplitConfig`
(`src/runtraj/models/hysplit/config.py`): a plain pydantic
`Field(default, description=...)`. Which input file it goes to is the
HYSPLIT driver's business (`src/runtraj/models/hysplit/driver.py`). A
setting is a `SETUP.CFG` entry in the particle and concentration modes
unless `SETTING_MODES` (in `config.py`, which also says what each mode
records) gives it no mode to write: the `CONTROL` settings (which
`ControlFile` writes), `ziscale` (`ZICONTROL`), the wind- and
mixed-layer-error groups (`WINDERR` and `ZIERR`, in the order of
`WIND_ERROR_SETTINGS` and `ZI_ERROR_SETTINGS`), and the settings runtraj
uses itself. So a new `SETUP.CFG` entry needs only the field, and its
HYSPLIT type in the table in `tests/test_config.py`. Any other new setting
also needs a row in `SETTING_MODES` and a line in the driver; a test fails
if it would land in `SETUP.CFG` unknown to HYSPLIT.

A check in the Code Quality workflow (`.github/workflows/quality.yml`) keeps
HYSPLIT's setting names (`numpar`, `outdt`, `kmixd`, `varsiwant`, ...; the
list is in the workflow) in `runtraj/models/hysplit/`. Elsewhere a line may name one only
where its text also says HYSPLIT, in capitals, as a citation ("HYSPLIT's
`kmixd: 3`"); code that needs the setting belongs in HYSPLIT's package.

## Plug-ins: a transport model, a stage, a backend

How to write a transport model, a stage, or a backend for another scheduler
is in the docs, "Writing a plug-in"
([docs/development/plugins.rst](docs/development/plugins.rst)).

## Output directory and completion

A project is a local directory of inputs (`runtraj.Project`):
`config.yaml` and `releases.csv`. Results go to an output directory
(`runtraj.output.Output`) that `config.yaml` names and that several projects
can share. Each results folder is named by the hash of its settings, so a
changed setting writes a new folder and never overwrites a result.

`Output` knows where each result's file is (`path`), which releases have
one (`present`, from a listing of their date folders), and the one
definition of a finished simulation (`runtraj.output.completed`): the model's output file exists, and so does the
file of every stage the variant uses. `Simulation.is_complete` and
`status()` use it. Every method takes the kind of result, `"particles"` or
a stage's name, so a stage needs no method of its own; it writes its file
at the path `make_path` gives. Don't add another "does this output exist"
check, a registry, or a manifest. Call these instead.

## Building distributions

runtraj is pure Python and includes no HYSPLIT, so one wheel and the source
archive serve every platform. Build and check them with:

```bash
just dist         # the sdist and the wheel, in dist/
```

## Releasing

The version comes from git tags, through setuptools-scm, so there is no
version string to bump.

1. Write the changelog: `just changelog` drafts the entries from the commit
   messages since the last release. Edit them into `CHANGELOG.md` under
   `## [Unreleased]`, then rename that heading to `## [X.Y.Z] - YYYY-MM-DD` and
   start a new empty `## [Unreleased]` above it. Commit (`chore(release): X.Y.Z`)
   and push to `main`.
2. Check that `main`'s last commit has a passing `HYSPLIT (real)` status on
   GitHub. The private workflow posts it on its next daily run, and the
   maintainer can start it by hand. Never release on a red one. Until the
   status posts, run `just test-real` by hand on every real build the
   maintainer has ("Recording" above) and release only if they pass.
3. Run `just release X.Y.Z`. It checks that the tree is clean, that `main` is in
   sync with GitHub, and that the version is newer than every existing tag, then
   pushes the tag `vX.Y.Z`.
4. The Publish workflow builds the tag with `just dist`, uploads it to PyPI and
   creates a GitHub Release from the CHANGELOG section. Zenodo archives the
   release and mints a DOI. The Documentation workflow publishes the docs as
   `X.Y.Z/` in the version dropdown.

Pre-releases (`0.1.0a23`, `0.1.0rc1`) work the same way. Until the first final
release, the newest pre-release is also the docs' default (`stable/`). Once a
final release is out, the pre-releases before it leave the dropdown (see
`DOCS_PRERELEASES` in `.github/workflows/docs.yml` to change that).

## Dependency updates

The versions of the GitHub Actions and the pre-commit hooks are pinned in the
workflows and `.pre-commit-config.yaml`. The template these files come from
bumps them each month, and they reach this project with the next `copier
update`; this project has no Dependabot configuration for them.

`uv.lock` (the dev tools and every dependency) is updated by the Upgrade lock
workflow alone, not by Dependabot, which would leave a package at its old
version when the newest release needs a newer Python than the oldest one this
project supports. On the 1st of each month the workflow runs `uv lock --upgrade`
(`uv.lock` then holds the newest release for each Python; it never raises the
minimum versions in `pyproject.toml`) and, when the lock changes, opens the pull
request `chore/lock-upgrade` (or updates it). GitHub does not start workflows on
a pull request that its own token opened, so the workflow starts every workflow
that can be run by hand (`workflow_dispatch`) on the branch itself; their results
show on the pull request. Merge it when they pass. You can also run it by hand: Actions > Upgrade
lock > Run workflow.

## Template

The tooling (CI workflows, pre-commit, justfile, packaging configuration) comes
from [jmineau/python-template](https://github.com/jmineau/python-template).
`.copier-answers.yml` records the template version; `copier update` pulls in
later template changes. Improvements that would help every package are best
made in the template.

## Pull requests

- Fix or add one thing per pull request, and link the issue it closes
  (`Fixes #N`).
- Leave `CHANGELOG.md` alone; the maintainer writes it at release, from your commit messages.
- Make sure the tests pass and coverage does not drop.

## Reporting bugs

Please include:

- your operating system and Python version
- steps to reproduce the problem
- what you expected and what happened
- any error messages or logs

## Feature requests and questions

Check the [existing issues](https://github.com/jmineau/runtraj/issues) first.
If nothing matches, open a new one describing the feature and why you need
it, or use the "question" label for questions.

## Code of conduct

Be respectful and constructive.

## License

Contributions are released under the project's MIT License.

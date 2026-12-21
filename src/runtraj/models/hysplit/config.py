"""
HYSPLIT's config: every setting that shapes what HYSPLIT makes.

:class:`HysplitConfig` holds them. Most are HYSPLIT's own, under HYSPLIT's
names; a few are used by runtraj itself. Its ``mode`` says what a run
makes: particles (HYSPLIT's particle output, ``ICHEM=8``, the default), concentration
grids, whose pollutants and grids are :class:`Pollutant` and
:class:`ConcentrationGrid` records, or trajectories, from HYSPLIT's
trajectory program ``hyts_std``. Which input file each setting goes to
is the HYSPLIT driver's business (:mod:`runtraj.models.hysplit.driver`).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, ClassVar, Literal, Self

from pydantic import (
    ConfigDict,
    Field,
    ValidationInfo,
    field_validator,
    model_validator,
)

from runtraj.models import TransportConfig
from runtraj.particles import PARTICLE_SCHEMA

from .concentration_config import ConcentrationGrid, Conversion, Pollutant

#: Most hourly ZICONTROL factors HYSPLIT can hold (``ZIPRESC(150)`` in
#: hymodelc.F); it reads more without a bounds check.
MAX_ZISCALE_HOURS = 150

#: The wind-error settings, in the order of the lines of HYSPLIT's WINDERR file.
WIND_ERROR_SETTINGS = ("siguverr", "tluverr", "zcoruverr", "horcoruverr")

#: The mixed-layer error settings, in the order of the lines of HYSPLIT's ZIERR file.
ZI_ERROR_SETTINGS = ("sigzierr", "tlzierr", "horcorzierr")

#: The particle variables ``hycs_std`` writes when ``SETUP.CFG`` names none,
#: its own default ``VARSIWANT``, in its order.
HYSPLIT_VARSIWANT = (
    "time",
    "indx",
    "long",
    "lati",
    "zagl",
    "sigw",
    "tlgr",
    "zsfc",
    "temp",
    "samt",
    "foot",
    "shtf",
    "dmas",
    "dens",
    "rhfr",
    "sphu",
    "dswf",
    "wout",
    "mlht",
    "pres",
)

#: ``SETUP.CFG`` entries written with the same value in every run of the
#: particle mode, which no setting changes. ``ICHEM=8`` is HYSPLIT's particle
#: output mode, the only mode in which ``hycs_std`` opens the particle file
#: runtraj reads, and ``IDSP=2`` is the dispersion scheme that writes its rows:
#: with ``IDSP=1`` the file holds only its header (HYSPLIT 5.1.0 and a 2026 build).
FIXED_SETUP: dict[str, Any] = {"ichem": 8, "idsp": 2}

#: The ``ICHEM`` values of a concentration run that runtraj writes and
#: reads, and what each makes HYSPLIT do. The file has the same form with
#: every one of them; what differs is what a cell or a pollutant of it means,
#: which :func:`~runtraj.models.hysplit.read_cdump` is told.
CONCENTRATION_ICHEM: dict[int, str] = {
    0: "concentration, HYSPLIT's default",
    1: "a grid for each release location (a source-receptor matrix)",
    2: "pollutants that convert into one another (conversions)",
    5: "deposition of whole particles, by probability",
    6: "mass divided by air density: a mixing ratio",
    9: "a lowest level whose top follows the mixed layer",
    10: "a grid for each emission cycle (a matrix by release time)",
}

#: The ``ICHEM`` values a concentration run refuses, and why.
ICHEM_REFUSED: dict[int, str] = {
    3: (
        "HYSPLIT's dust emission needs an emission and an area on each "
        "release location, which a release does not have"
    ),
    4: (
        "it counts on the met model's own grid, for HYSPLIT's chemistry "
        "builds, which runtraj does not run"
    ),
    7: (
        "it carries deposited particles on the sea surface and needs "
        "momentum fluxes in the met files"
    ),
    8: (
        "it is HYSPLIT's particle output, which is mode: particle; a "
        "concentration run that sets it would write no particles"
    ),
    11: (
        "HYSPLIT's daughter products need a DAUGHTER.TXT that its own "
        "preprocessor writes"
    ),
}


#: The particle table's column for each ``varsiwant`` code: the columns of
#: :data:`runtraj.particles.PARTICLE_SCHEMA`, then a readable name for each
#: other variable ``hycs_std`` writes (``output.f``).
PARTICLE_COLUMNS = {
    "indx": "particle",
    "time": "age",
    "long": "lon",
    "lati": "lat",
    "zagl": "zagl",
    "sigw": "vertical_wind_std",
    "tlgr": "lagrangian_timescale",
    "zsfc": "terrain_height",
    "icdx": "cloud_index",
    "temp": "near_surface_temperature",
    "samt": "surface_layer_time",
    "foot": "flux_sensitivity",
    "shtf": "sensible_heat_flux",
    "tcld": "total_cloud_cover",
    "dmas": "mass_correction",
    "dens": "density",
    "rhfr": "relative_humidity",
    "sphu": "specific_humidity",
    "lcld": "low_cloud_cover",
    "zloc": "convection_limit_height",
    "dswf": "downward_shortwave",
    "wout": "vertical_wind",
    "mlht": "mixed_layer_height",
    "rain": "rain_rate",
    "crai": "convective_rain_rate",
    "pres": "pressure",
    "whtf": "latent_heat_flux",
    "temz": "temperature",
    "zcfx": "convective_displacement",
}


#: The ``varsiwant`` codes a particle run must write: the particle table's
#: columns (:data:`runtraj.particles.PARTICLE_SCHEMA`) under HYSPLIT's names.
PARTICLE_REQUIRED = [
    {v: k for k, v in PARTICLE_COLUMNS.items()}.get(name, name)
    for name in PARTICLE_SCHEMA.names
]


#: The values ``hyts_std`` can write along a trajectory beside its pressure,
#: each asked for with its ``tm_`` setting: the setting, HYSPLIT's label for
#: it in the trajectory file, and the column of the trajectory table.
TRAJECTORY_DIAGNOSTICS = (
    ("tm_tpot", "THETA", "potential_temperature"),
    ("tm_tamb", "AIR_TEMP", "temperature"),
    ("tm_rain", "RAINFALL", "rain_rate"),
    ("tm_mixd", "MIXDEPTH", "mixed_layer_height"),
    ("tm_relh", "RELHUMID", "relative_humidity"),
    ("tm_sphu", "SPCHUMID", "specific_humidity"),
    ("tm_mixr", "H2OMIXRA", "water_vapor_mixing_ratio"),
    ("tm_terr", "TERR_MSL", "terrain_height"),
    ("tm_dswf", "SUN_FLUX", "downward_shortwave"),
)

_P, _C, _T = "particle", "concentration", "trajectory"

#: What a mode records and writes of a setting not named in :data:`SETTING_MODES`.
DISPERSION_MODES = ((_P, _C), (_P, _C))

#: For each setting that is not simply the dispersion model's, the modes that
#: record it (``HysplitConfig.settings``) and the modes that write it to
#: ``SETUP.CFG`` (the driver's ``setup_entries``): one
#: table, so what is hashed and what is written cannot drift apart. A
#: setting not named here is recorded and written in the particle and
#: concentration modes and left out of a trajectory run, so a new field of
#: :class:`HysplitConfig` needs a row only when it is something else. A setting
#: with no mode to write goes to another input file (``CONTROL``,
#: ``ZICONTROL``, ``WINDERR``, ``ZIERR`` or ``CHEMRATE.TXT``) or is runtraj's
#: own. A trajectory run takes its settings in the order of the rows.
SETTING_MODES: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "mode": ((_C, _T), ()),
    "n_hours": ((_P, _C, _T), ()),
    "w_option": ((_P, _C, _T), ()),
    "z_top": ((_P, _C, _T), ()),
    **{
        name: ((_P, _C, _T), (_P, _C, _T))
        for name in (
            "delt",
            "tratio",
            "mgmin",
            "khmax",
            "k10m",
            "kmixd",
            "kmix0",
            "tout",
        )
    },
    **{name: ((_T,), (_T,)) for name, _, _ in TRAJECTORY_DIAGNOSTICS},
    **{name: ((_P, _C, _T), (_P, _C, _T)) for name in ("wbbh", "wbwf", "wbwr")},
    "ichem": ((_C,), (_P, _C)),
    "directory": ((), ()),
    **{name: ((_P,), (_P,)) for name in ("varsiwant", "outdt", "veght")},
    "emisshrs": ((_P,), ()),
    **{name: ((_C,), ()) for name in ("pollutants", "grids", "conversions")},
    **{
        name: ((_P, _C), ())
        for name in ("ziscale", *WIND_ERROR_SETTINGS, *ZI_ERROR_SETTINGS)
    },
}

#: The settings only the particle mode records, the particle file's variables
#: and interval, the height of ``flux_sensitivity`` (``veght``), and the release's length (in the
#: concentration mode each pollutant has its own ``hours``). A concentration
#: run leaves them out: neither written nor recorded, so a ``hysplit`` block
#: that sets them for its particle variants serves a concentration variant too.
PARTICLE_SETTINGS = tuple(n for n, (r, _) in SETTING_MODES.items() if r == (_P,))

#: Settings only the concentration mode records and needs at least one of.
CONCENTRATION_SETTINGS = ("pollutants", "grids")

#: Settings only the concentration mode reads, :data:`~runtraj.models.hysplit.config.CONCENTRATION_SETTINGS`
#: and the conversions of ``ichem: 2``. Another mode refuses one that is
#: set, and records none.
CONCENTRATION_ONLY_SETTINGS = (*CONCENTRATION_SETTINGS, "conversions")

#: Settings only the trajectory mode reads, which values are written along a
#: trajectory. Another mode refuses one that is set, and records none.
TRAJECTORY_ONLY_SETTINGS = tuple(name for name, _, _ in TRAJECTORY_DIAGNOSTICS)

#: The defaults of ``hyts_std`` that differ from the dispersion model's,
#: which a trajectory config gets where it sets none: an output row every
#: hour, and no minimum mixed-layer depth.
TRAJECTORY_DEFAULTS: dict[str, Any] = {"tout": 60, "kmix0": 0}

#: Settings of ``hyts_std`` that runtraj fixes in the trajectory mode, with
#: the value each must have when a config sets it, and why.
TRAJECTORY_FIXED = {
    "kagl": (
        1,
        "runtraj writes KAGL=1, so zagl is the height above ground; set "
        "tm_terr: 1 for the terrain height (terrain_height), and add it for heights "
        "above sea level",
    ),
    "nstr": (
        0,
        "a trajectory starts at each release's time; add releases to start "
        "trajectories at more times",
    ),
    "nver": (0, "runtraj does not read the file of a run that splits trajectories"),
}

#: Settings no program reads in some modes, with those modes and why. A
#: ``config.yaml`` that sets one to anything but its default there is refused:
#: it would write and record a value that changes nothing, so the same run
#: would get a new settings folder. A stored run record that holds one still
#: reads back. (``kagl``, ``nstr`` and ``nver`` are refused by
#: :data:`~runtraj.models.hysplit.config.TRAJECTORY_FIXED` in the trajectory mode.)
UNREAD_SETTINGS: dict[str, tuple[tuple[str, ...], str]] = {
    "kagl": (("particle", "concentration"), "only HYSPLIT's trajectory model reads it"),
    "nstr": (("particle", "concentration"), "only HYSPLIT's trajectory model reads it"),
    "nver": (("particle", "concentration"), "only HYSPLIT's trajectory model reads it"),
    "mhrs": (
        ("particle", "concentration", "trajectory"),
        "only HYSPLIT's trajectory model reads it, and runtraj does not write it there",
    ),
    "p10f": (
        ("particle", "concentration", "trajectory"),
        "only HYSPLIT's dust emission module reads it, and runtraj does not run that",
    ),
    "delt": (("particle",), "with ICHEM=8 HYSPLIT always steps 1 minute"),
}

#: ``SETUP.CFG`` entries written in every run of the trajectory mode:
#: heights above ground (``KAGL=1``), as ``zagl`` is in the particle table.
FIXED_TRAJECTORY_SETUP: dict[str, Any] = {"kagl": TRAJECTORY_FIXED["kagl"][0]}

#: The ``CPACK`` values whose concentration file runtraj reads: 0 every cell,
#: 1 and 3 only the cells that are not zero (written the same way).
CPACK_READ = (0, 1, 3)


class HysplitConfig(TransportConfig):
    """
    HYSPLIT's config: every setting that shapes what it makes.

    In ``config.yaml`` they are the keys of the ``hysplit`` block under
    ``models:``, and a variant may override any of them. Most are HYSPLIT ``SETUP.CFG`` entries with
    HYSPLIT's own names; see the HYSPLIT user guide for the full meaning of
    each. The wind-error group (``siguverr``, ``tluverr``, ``zcoruverr``,
    ``horcoruverr``) perturbs the particles' winds, and the mixed-layer group
    (``sigzierr``, ``tlzierr``, ``horcorzierr``) perturbs each particle's
    ``flux_sensitivity`` by a random mixed-layer height error. Each group is set in full
    or not at all. The wind-error group acts in the concentration mode
    only on HYSPLIT 5.2.3 and earlier: later versions apply it only with
    ``IDSP=2``, so a run there is refused.

    In the particle mode runtraj always writes ``ICHEM=8`` and ``IDSP=2``
    (:data:`~runtraj.models.hysplit.config.FIXED_SETUP`), the only values with which HYSPLIT writes
    particles: ``idsp`` is not a setting, and ``ichem`` may be 8 or left
    out there. Some settings act only together with
    another: the puff settings (``conage``, ``kpuff``, ``kspl``, ``krnd``,
    ``splitf`` and the ``fr`` group) when ``initd`` releases puffs, and
    ``khinp`` and ``pinpf`` when ``ninit`` reads particles from a file. A few
    are read only for HYSPLIT's concentration grid or deposition, which
    runtraj does not read. ``delt`` has no effect in this mode, and
    ``config.yaml`` may not set it to anything but 0.

    The defaults are HYSPLIT's own for a dispersion run in this mode
    (``ICHEM=8``). HYSPLIT decides ``capemin``, ``cpack``, ``kblt``,
    ``kmixd``, ``krand`` and ``vscales`` only after it has read
    ``SETUP.CFG``, from the mode and ``numpar``, so they are unset by
    default: an unset setting is not written, and HYSPLIT chooses.
    ``n_hours`` has no default.

    ``mode`` says what a run makes. ``particle`` (the default) is the
    particle table, from HYSPLIT's particle output (``ICHEM=8``). ``concentration`` is
    HYSPLIT's own concentration grids, one grid of each of
    ``grids`` with a variable for each of ``pollutants``. There ``ichem``
    (0 unless set, and recorded) picks one of the other things HYSPLIT can
    count (:data:`~runtraj.models.hysplit.config.CONCENTRATION_ICHEM`); the values runtraj does not run
    are refused with the reason (:data:`~runtraj.models.hysplit.config.ICHEM_REFUSED`), and so are the
    settings HYSPLIT would change, ignore or stop on with the one set. A concentration
    run leaves out the particle file's settings
    (:data:`~runtraj.models.hysplit.config.PARTICLE_SETTINGS`), which a ``hysplit`` block may set for
    its particle variants; ``pollutants``, ``grids`` and ``conversions``
    without ``mode: concentration`` are refused. A particle-mode run
    records no ``mode``, ``pollutants`` or ``grids``, so its settings
    folder is the one it had before the mode existed.

    ``trajectory`` runs HYSPLIT's trajectory program, ``hyts_std``, which
    follows one air parcel from each release location with the mean wind
    and no turbulence, and gives the trajectory table
    (:mod:`runtraj.trajectories`). It reads few settings
    (:data:`~runtraj.models.hysplit.config.SETTING_MODES`): the run's length, vertical motion and
    top, ``tout``, the ``tm_`` settings that add a column each, and a
    handful ``hyts_std`` shares with ``hycs_std``. Every other setting,
    such as ``numpar``, is left out of a trajectory run, neither written
    nor recorded. ``tout`` is 60 and ``kmix0`` is 0 unless set, the
    defaults of ``hyts_std`` (:data:`~runtraj.models.hysplit.config.TRAJECTORY_DEFAULTS`). Heights are
    always above ground (``KAGL=1``), and ``realizations`` above 1 are
    refused, since nothing in a trajectory run is random.
    """

    model_config = ConfigDict(arbitrary_types_allowed=True)

    #: Fields left out of a run's recorded settings. What ``directory`` holds
    #: is recorded instead: the checksum of ``hycs_std`` and of each data
    #: table.
    UNRECORDED: ClassVar[frozenset[str]] = frozenset({"directory"})

    mode: Literal["particle", "concentration", "trajectory"] = Field(
        "particle",
        description=(
            "What HYSPLIT makes: ``particle``, the particle table; "
            "``concentration``, grids of each pollutant's concentration "
            "(``grids`` and ``pollutants``); or ``trajectory``, the "
            "trajectory table, from HYSPLIT's trajectory program "
            "``hyts_std``."
        ),
    )
    pollutants: list[Pollutant] = Field(
        default_factory=list,
        description=(
            "The pollutants of a concentration run, each released at every "
            "release location and counted on every grid. At least one in "
            "``mode: concentration``; none otherwise."
        ),
    )
    grids: list[ConcentrationGrid] = Field(
        default_factory=list,
        description=(
            "The grids of a concentration run. At least one in ``mode: "
            "concentration``; none otherwise."
        ),
    )
    conversions: list[Conversion] = Field(
        default_factory=list,
        description=(
            "The conversions of a concentration run with ``ichem: 2``, each "
            "from one of ``pollutants`` to another. At least one with "
            "``ichem: 2``; none otherwise."
        ),
    )
    ichem: int | None = Field(
        None,
        description=(
            "HYSPLIT's ``ICHEM``, which in ``mode: concentration`` changes "
            "what a run counts: 0 concentration (the default); 1 a grid "
            "for each release location; 2 pollutants that convert "
            "(``conversions``); 5 deposition of whole particles by "
            "probability; 6 mass divided by air density; 9 a lowest level "
            "that follows the mixed layer; 10 a grid for each emission "
            "cycle (``qcycle``). The particle mode is ``ICHEM=8``, the only "
            "value it takes, and a trajectory run reads none."
        ),
    )
    numpar: int = Field(
        2500,
        ge=1,
        description=(
            "Number of particles released per simulation. More particles sample "
            "the turbulence better and take longer to run."
        ),
    )
    directory: Path | None = Field(
        None,
        description=(
            "The HYSPLIT folder as unpacked: runtraj runs ``exec/hycs_std`` "
            "under it and reads the data tables (``ASCDATA.CFG``, "
            "``LANDUSE.ASC``, ``ROUGLEN.ASC``, ``TERRAIN.ASC``) from its "
            "``bdyfiles/``. Unset, the first ``hycs_std`` on ``PATH`` runs, with "
            "the tables of a ``bdyfiles/`` folder beside its folder; runtraj "
            "includes neither. The SHA-256 of ``hycs_std`` and of each table is "
            "part of each run's settings, so runs of different builds are kept "
            "apart. In a project, a relative path starts from the project "
            "directory; ``~`` and ``$VARIABLES`` are expanded."
        ),
    )
    varsiwant: list[str] = Field(
        default_factory=lambda: list(HYSPLIT_VARSIWANT),
        description=(
            "Particle variables ``hycs_std`` writes to the trajectory output, "
            "by the lowercase four-letter names HYSPLIT reads. Each becomes a "
            "column of the particles under a readable name (``pres`` is "
            "``pressure``, ``foot`` is ``flux_sensitivity``; the reference "
            "page on particles lists them all). In ``mode: particle`` it must "
            "hold ``time``, ``indx``, ``long``, ``lati``, and ``zagl``, which "
            "the particle table needs; the other modes do not read it. ``zcfx`` is the vertical "
            "displacement by convective flux along the trajectory, in m. "
            "``SETUP.CFG`` gets ``dswf`` as ``DSWF``, as HYSPLIT 5.2 and later "
            "fills it only then. Earlier versions do not fill ``dswf`` at all "
            "(it is 0 in every row), so a ``varsiwant`` you set that holds "
            "``dswf`` is refused on them. The default is HYSPLIT's own list "
            "of 20; on HYSPLIT before 5.2.0 a run leaves ``dswf`` out of it."
        ),
    )
    capemin: float | None = Field(
        None,
        description=(
            "Convection option. -1 turns convection off, -2 uses the Grell "
            "scheme, and a positive value mixes vertically when CAPE exceeds "
            "it, in J/kg. Unset, HYSPLIT chooses -2 with ``ICHEM=8``."
        ),
    )
    cmass: int = Field(
        0,
        description=(
            "Compute grid concentrations (0) or grid mass (1). "
            "Read only for HYSPLIT's concentration grids (``mode: concentration``), "
            "where 1 makes each cell hold mass, not mass per volume, and "
            "counts no deposition at ``z = 0``."
        ),
    )
    conage: int = Field(
        24,
        description=(
            "Particle age at which particles and puffs convert, in hours, "
            "when ``initd`` is 3 or 4."
        ),
    )
    cpack: int | None = Field(
        None,
        description=(
            "Packing of the binary concentration grid: 0 every point, 1 only "
            "nonzero points. Unset, HYSPLIT chooses 1. Read only for HYSPLIT's "
            "concentration grids (``mode: concentration``), where 2, one "
            "point per grid, is refused: runtraj does not read its file."
        ),
    )
    delt: float = Field(
        0.0,
        description=(
            "Integration time step, in minutes. 0 lets HYSPLIT choose; a "
            "negative value sets the minimum step. With ``ICHEM=8`` HYSPLIT "
            "always steps 1 minute, so ``mode: particle`` refuses another value."
        ),
    )
    dxf: float = Field(
        1.0,
        description=(
            "Horizontal x offset factor for HYSPLIT's meteorological ensemble."
        ),
    )
    dyf: float = Field(
        1.0,
        description=(
            "Horizontal y offset factor for HYSPLIT's meteorological ensemble."
        ),
    )
    dzf: float = Field(
        0.01,
        description=(
            "Vertical offset factor for HYSPLIT's meteorological ensemble "
            "(0.01 is about 250 m)."
        ),
    )
    efile: str = Field(
        "",
        description=("Name of a time-varying emissions file. Blank uses none."),
    )
    emisshrs: float = Field(
        0.01,
        ge=0,
        description="Duration of the particle release, in hours.",
    )
    frhmax: float = Field(
        3.0,
        description=(
            "Maximum horizontal puff-rounding parameter. "
            "Used only for puffs, when ``initd`` is not 0."
        ),
    )
    frhs: float = Field(
        1.0,
        description=(
            "Horizontal puff-rounding fraction for merging. "
            "Used only for puffs, when ``initd`` is not 0."
        ),
    )
    frme: float = Field(
        0.1,
        description=(
            "Mass-rounding fraction for enhanced puff merging. "
            "Used only for puffs, when ``initd`` is not 0."
        ),
    )
    frmr: float = Field(
        0.0,
        description=(
            "Mass-removal fraction for enhanced puff merging. "
            "Used only for puffs, when ``initd`` is not 0."
        ),
    )
    frts: float = Field(
        0.1,
        description=(
            "Temporal puff-rounding fraction. "
            "Used only for puffs, when ``initd`` is not 0."
        ),
    )
    frvs: float = Field(
        0.01,
        description=(
            "Vertical puff-rounding fraction. "
            "Used only for puffs, when ``initd`` is not 0."
        ),
    )
    hscale: float = Field(
        10800.0,
        description="Horizontal Lagrangian timescale, in seconds.",
    )
    initd: int = Field(
        0,
        description=(
            "Initial distribution: 0 3D particles, 1 and 2 3D puffs, 3 and "
            "4 puffs horizontally and particles vertically. Other values are "
            "HYSPLIT's conversions and special modes."
        ),
    )
    k10m: int = Field(
        1,
        description=(
            "Use the 10 m winds and 2 m temperature as the lowest meteorology "
            "level (1) or skip them (0)."
        ),
    )
    kagl: int = Field(
        0,
        description=(
            "Trajectory heights above ground (1) or above sea level (0). "
            "Read only by HYSPLIT's trajectory model, not by ``hycs_std``, so "
            "the other modes refuse another value than 0. "
            "In ``mode: trajectory`` runtraj always writes 1, and refuses "
            "another value."
        ),
    )
    kbls: int = Field(
        1,
        description=(
            "Derive boundary-layer stability from surface fluxes (1) or from "
            "wind and temperature profiles (2)."
        ),
    )
    kblt: int | None = Field(
        None,
        description=(
            "Boundary-layer turbulence scheme: 1 Beljaars, 2 Kantha-Clayson, "
            "3 TKE, 4 measured variances, 5 Hanna. Unset, HYSPLIT chooses 5 "
            "with ``ICHEM=8``."
        ),
    )
    kdef: int = Field(
        0,
        description="Horizontal turbulence from vertical mixing (0) or wind deformation (1).",
    )
    khinp: int = Field(
        0,
        description=(
            "Age, in hours, given to particles read from ``pinpf``. 0 keeps "
            "their own age."
        ),
    )
    khmax: int = Field(
        9999,
        description=(
            "Maximum particle age, in hours. HYSPLIT drops a particle older than this."
        ),
    )
    kmix0: int = Field(
        150,
        description=(
            "Minimum mixed-layer depth, in meters. 0 by default in ``mode: "
            "trajectory``, as in ``hyts_std``."
        ),
    )
    kmixd: int | None = Field(
        None,
        description=(
            "Mixed-layer depth source: 0 from the meteorology, 1 from the "
            "temperature profile, 2 from the TKE profile, 3 from a modified "
            "Richardson number. Unset, HYSPLIT chooses 3 with ``ICHEM=8``."
        ),
    )
    kpuff: int = Field(
        0,
        description=(
            "Horizontal puff growth: linear (0) or empirical (1). "
            "Used only for puffs, when ``initd`` is not 0."
        ),
    )
    krand: Literal[0, 1, 2, 3, 4, 10, 11, 12, 13] | None = Field(
        None,
        description=(
            "How HYSPLIT draws the random numbers for turbulence. 0, or "
            "unset, picks 2 when ``numpar`` is 5000 or less and 1 otherwise. 1 uses a "
            "precomputed table. 2 draws them during the run and is the only "
            "mode that uses ``seed``. 3 uses no random numbers (a diagnostic "
            "mode). 4 draws them during the run from a clock-based seed, so "
            "every run differs; there are about 5000 possible seeds. 10 to 13 "
            "are modes 0 to 3 with a random initial seed, new in HYSPLIT "
            "5.1.0 and refused before it. HYSPLIT does not "
            "check this value and other values silently break the turbulence, "
            "so runtraj rejects them."
        ),
    )
    seed: int | None = Field(
        None,
        description=(
            "Random seed for a reproducible run. Different seeds give "
            "different runs. Requires ``krand: 2`` or ``krand: 4``. HYSPLIT 5.4.2 "
            "and earlier ignore the seed under ``krand: 4``, which seeds each "
            "run from the clock (the development branch, the coming 5.5, "
            "reseeds from it, outside ``ichem: 8``); they ignore it under "
            "``krand`` 10 to 13 too, and under 1 use it only for the initial "
            "turbulent velocity. HYSPLIT 5.0.x never seeds "
            "the random numbers of a column release or an ``ichem: 5`` run, so "
            "the seed does not reach them there. Must be 0 or more: "
            "runtraj writes it to ``SETUP.CFG`` as ``-(seed + 1)``, because "
            "HYSPLIT reseeds its generator only from a negative value and "
            "gives every ``SEED`` of 0 or more the same stream, so a seed "
            "and its negative would give the same run. Realization ``k`` of "
            "a variant runs with ``seed + k``, so realization 0 shares the "
            "unperturbed run's seed."
        ),
    )
    krnd: int = Field(
        6,
        description=(
            "Enhanced puff-merging interval, in hours. "
            "Used only for puffs, when ``initd`` is not 0."
        ),
    )
    kspl: int = Field(
        1,
        description=(
            "Standard puff-splitting interval, in hours. "
            "Used only for puffs, when ``initd`` is not 0."
        ),
    )
    kwet: int = Field(
        1,
        description=(
            "Precipitation for wet removal from the meteorology (1) or from "
            "an external file (2). Read only for deposition, which runtraj's "
            "``CONTROL`` turns off."
        ),
    )
    kzmix: int = Field(
        0,
        description=(
            "Vertical mixing adjustment: 0 none, 1 a single PBL-average value, "
            "2 scale by ``tvmix``."
        ),
    )
    maxdim: int = Field(
        1,
        description=("Maximum number of pollutants carried on one particle."),
    )
    maxpar: int | None = Field(
        None,
        description=(
            "Maximum number of particles in a simulation. Unset gives every "
            "release location its full share: ``numpar`` for one location, "
            "``n * (numpar // n + 1)`` for n, more when ``emisshrs`` spans "
            "several time steps; and a concentration run, which "
            "releases over many time steps, ``numpar`` and HYSPLIT's rounding "
            "for each emission cycle. A set value that stops a "
            "multipoint release before its last location fails the run."
        ),
    )
    mgmin: int = Field(
        10,
        description="Minimum meteorological subgrid size, in grid points.",
    )
    mhrs: int = Field(
        0,
        description=(
            "Trajectory restart duration limit, in hours. "
            "Read only by HYSPLIT's trajectory model, not by ``hycs_std``, "
            "and runtraj does not write it there, so every mode refuses "
            "another value than 0."
        ),
    )
    nbptyp: int = Field(
        1,
        description=("Number of particle-size bins per pollutant type."),
    )
    ncycl: int = Field(
        0,
        description=("Cycle time of the particle dump file, in hours."),
    )
    ndump: int = Field(
        0,
        description=(
            "Interval between particle dumps to ``poutf``, in hours. 0 "
            "writes none. runtraj does not keep the dump file."
        ),
    )
    ninit: int = Field(
        1,
        description=(
            "Particle initialization from ``pinpf``: 0 none, 1 once at the "
            "start, 2 add every hour, 3 replace every hour. A file that does "
            "not exist is skipped."
        ),
    )
    nstr: int = Field(
        0,
        description=(
            "Trajectory restart interval, in hours. "
            "Read only by HYSPLIT's trajectory model, not by ``hycs_std``, so "
            "the other modes refuse another value than 0. "
            "Refused in ``mode: trajectory``, where each release starts its "
            "own trajectories."
        ),
    )
    nturb: int = Field(
        0,
        description="Turbulence on (0) or off (1).",
    )
    nver: int = Field(
        0,
        description=(
            "Trajectory vertical split number. "
            "Read only by HYSPLIT's trajectory model, not by ``hycs_std``, so "
            "the other modes refuse another value than 0. "
            "Refused in ``mode: trajectory``."
        ),
    )
    outdt: int = Field(
        0,
        ge=0,
        description=(
            "Interval between particle outputs in the particle file, in "
            "minutes. 0 writes every time step. HYSPLIT writes no particles "
            "for a negative value, so it is refused. "
            "Only at 0 does runtraj check where the particles of a run that "
            "stopped early ended, to tell met that ran out from particles that "
            "left the met's domain."
        ),
    )
    p10f: float = Field(
        1.0,
        description=(
            "Dust threshold velocity sensitivity factor, read only by "
            "HYSPLIT's dust emission module, which runtraj does not run, so "
            "every mode refuses another value than 1."
        ),
    )
    pinbc: str = Field(
        "PARINBC",
        description=("Particle input file for time-varying boundary conditions."),
    )
    pinpf: str = Field(
        "PARINIT",
        description=("Particle input file read at initialization (``ninit``)."),
    )
    poutf: str = Field(
        "PARDUMP",
        description=("Particle dump output file (``ndump``)."),
    )
    qcycle: float = Field(
        0.0,
        description="Emission cycling period, in hours. 0 turns cycling off.",
    )
    rhb: int = Field(
        80,
        description=(
            "Relative humidity that defines a cloud base, in percent, for wet removal."
        ),
    )
    rht: int = Field(
        60,
        description=(
            "Relative humidity that defines a cloud top, in percent, for wet removal."
        ),
    )
    splitf: float = Field(
        1.0,
        description=(
            "Factor for the automatic horizontal splitting size. A negative "
            "value turns the automatic sizing off. "
            "Used only for puffs, when ``initd`` is not 0."
        ),
    )
    tkerd: float = Field(
        0.18,
        description="Ratio w'²/(u'²+v'²) of TKE components when unstable.",
    )
    tkern: float = Field(
        0.18,
        description="Ratio w'²/(u'²+v'²) of TKE components when stable.",
    )
    tlfrac: float = Field(
        0.1,
        description=(
            "Fraction of the vertical Lagrangian timescale used as the time "
            "step of the dispersion scheme."
        ),
    )
    tout: int = Field(
        0,
        ge=0,
        description=(
            "Trajectory output interval, in minutes: the time between the "
            "rows of a trajectory. Read only in ``mode: trajectory``, where "
            "it is 60 by default, and under an hour must divide 60 (HYSPLIT "
            "lowers any other to one that does). Another mode refuses it when "
            "set: that mode does not read it, and it would only change the "
            "settings folder."
        ),
    )
    tm_tpot: Literal[0, 1] = Field(
        0,
        description=(
            "Write the potential temperature along each trajectory (1), as "
            "``potential_temperature``, in K. In ``mode: trajectory`` only."
        ),
    )
    tm_tamb: Literal[0, 1] = Field(
        0,
        description=(
            "Write the air temperature along each trajectory (1), as "
            "``temperature``, in K. In ``mode: trajectory`` only."
        ),
    )
    tm_rain: Literal[0, 1] = Field(
        0,
        description=(
            "Write the rainfall along each trajectory (1), as ``rain_rate``, "
            "in m per minute, the particle table's unit (HYSPLIT writes mm "
            "per hour). In ``mode: trajectory`` only."
        ),
    )
    tm_mixd: Literal[0, 1] = Field(
        0,
        description=(
            "Write the mixed-layer depth along each trajectory (1), as "
            "``mixed_layer_height``, in m. In ``mode: trajectory`` only."
        ),
    )
    tm_relh: Literal[0, 1] = Field(
        0,
        description=(
            "Write the relative humidity along each trajectory (1), as "
            "``relative_humidity``, as a fraction from 0 to 1, the particle "
            "table's unit (HYSPLIT writes percent). In ``mode: trajectory`` only."
        ),
    )
    tm_sphu: Literal[0, 1] = Field(
        0,
        description=(
            "Write the specific humidity along each trajectory (1), as "
            "``specific_humidity``, in kg/kg, the particle table's unit "
            "(HYSPLIT writes g/kg). In ``mode: trajectory`` only."
        ),
    )
    tm_mixr: Literal[0, 1] = Field(
        0,
        description=(
            "Write the water vapor mixing ratio along each trajectory (1), "
            "as ``water_vapor_mixing_ratio``, in kg/kg, the particle table's unit "
            "(HYSPLIT writes g/kg). In ``mode: trajectory`` only."
        ),
    )
    tm_terr: Literal[0, 1] = Field(
        0,
        description=(
            "Write the terrain height along each trajectory (1), as "
            "``terrain_height``, in m above sea level. In ``mode: trajectory`` only."
        ),
    )
    tm_dswf: Literal[0, 1] = Field(
        0,
        description=(
            "Write the downward shortwave flux along each trajectory (1), "
            "as ``downward_shortwave``, in W/m2. In ``mode: trajectory`` only."
        ),
    )
    tratio: float = Field(
        0.75,
        description=(
            "Advection stability ratio: the fraction of a grid cell a "
            "particle may move in one time step."
        ),
    )
    tvmix: float = Field(
        1.0,
        description="Vertical mixing scale factor, used by the ``kzmix`` scaling modes.",
    )
    veght: float = Field(
        0.5,
        gt=0,
        description=(
            "Height below which HYSPLIT counts a particle's time toward its "
            "``flux_sensitivity``: the depth surface fluxes are mixed through. A value of 1 "
            "or less is a fraction of the mixed-layer height; a larger value is "
            "meters above ground."
        ),
    )
    vscale: float = Field(
        200.0,
        description="Vertical Lagrangian timescale, in seconds.",
    )
    vscaleu: float = Field(
        200.0,
        description="Vertical Lagrangian timescale in an unstable boundary layer, in seconds.",
    )
    vscales: float | None = Field(
        None,
        description=(
            "Vertical Lagrangian timescale in a stable boundary layer, in "
            "seconds. -1 uses the Hanna timescale, which varies with the "
            "turbulence, and then ``vscaleu`` is not used. Unset, HYSPLIT "
            "chooses -1 with ``ICHEM=8``."
        ),
    )
    w_option: int = Field(
        0,
        description=(
            "Vertical motion method: 0 the meteorology's vertical velocity, "
            "1 isobaric, 2 isentropic, 3 constant density, 4 constant sigma."
        ),
    )
    wbbh: float = Field(
        0.0,
        description=(
            "Height at which the fixed vertical velocity switches from rise to "
            "fall, in meters. Used by vertical motion option 9."
        ),
    )
    wbwf: float = Field(
        0.0,
        description="Fixed fall velocity, in m/s. Used by vertical motion options 9 and 10.",
    )
    wbwr: float = Field(
        0.0,
        description="Fixed rise velocity, in m/s. Used by vertical motion option 9.",
    )
    wvert: bool = Field(
        True,
        description="Interpolate WRF fields vertically with the WRF scheme instead of HYSPLIT's.",
    )
    z_top: float = Field(
        25000.0,
        gt=0,
        description="Top of HYSPLIT's computational domain, in meters above ground.",
    )
    ziscale: float | list[float] = Field(
        1.0,
        description=(
            "Factor applied to the mixed-layer height, written to HYSPLIT's "
            "``ZICONTROL`` file. 1.0 leaves it unscaled. A single value applies "
            "to every hour of the run. A list gives one factor per hour from "
            "the release (at most 150), and later hours are unscaled. HYSPLIT "
            "applies ``kmix0`` after the factor, so the mixed layer never drops "
            "below ``kmix0``. A negative value uses the meteorology's own PBL "
            "height where the met files carry one. A number and a list of that "
            "number run alike but are two settings folders."
        ),
    )
    siguverr: float | None = Field(
        None,
        ge=0,
        description="Standard deviation of the horizontal wind error, in m/s.",
    )
    tluverr: float | None = Field(
        None,
        ge=0,
        description="Correlation timescale of the horizontal wind error, in minutes.",
    )
    zcoruverr: float | None = Field(
        None,
        ge=0,
        description="Vertical correlation length of the horizontal wind error, in meters.",
    )
    horcoruverr: float | None = Field(
        None,
        ge=0,
        description="Horizontal correlation length of the horizontal wind error, in km.",
    )
    sigzierr: float | None = Field(
        None,
        ge=0,
        description="Standard deviation of the mixed-layer height error, in percent.",
    )
    tlzierr: float | None = Field(
        None,
        ge=0,
        description="Correlation timescale of the mixed-layer height error, in minutes.",
    )
    horcorzierr: float | None = Field(
        None,
        ge=0,
        description="Horizontal correlation length of the mixed-layer height error, in km.",
    )

    @field_validator("varsiwant", mode="before")
    @classmethod
    def _refuse_zfx1(cls, value: Any) -> Any:
        """Refuse ``zfx1``, which ``hycs_std`` stops on, and name ``zcfx``, which it reads."""
        if isinstance(value, list) and any(
            isinstance(name, str) and name.lower() == "zfx1" for name in value
        ):
            raise ValueError(
                "'zfx1' is not a varsiwant name: hycs_std stops with 'Weird "
                "variable'. HYSPLIT reads 'zcfx' for the vertical displacement "
                "by convective flux."
            )
        return value

    @field_validator("varsiwant")
    @classmethod
    def _known_codes(cls, value: list[str]) -> list[str]:
        """Refuse a name ``hycs_std`` does not read, as the keys of :data:`PARTICLE_COLUMNS` are the ones it does."""
        for name in value:
            if name not in PARTICLE_COLUMNS:
                raise ValueError(
                    f"{name!r} is not a varsiwant name HYSPLIT reads; "
                    f"they are {', '.join(map(repr, PARTICLE_COLUMNS))}."
                )
        return value

    @field_validator("ziscale", mode="before")
    @classmethod
    def _flatten_ziscale(cls, value: Any) -> Any:
        """
        Read a one-element nested list, ``[[0.8, 0.9]]``, as ``[0.8, 0.9]``.

        Both mean the same factors, so they must hash the same.
        """
        if isinstance(value, list) and len(value) == 1 and isinstance(value[0], list):
            return value[0]
        return value

    @model_validator(mode="before")
    @classmethod
    def _trajectory_defaults(cls, data: Any) -> Any:
        """Give a trajectory config the defaults of ``hyts_std`` where it sets none (:data:`~runtraj.models.hysplit.config.TRAJECTORY_DEFAULTS`)."""
        if isinstance(data, dict) and data.get("mode") == "trajectory":
            return {**TRAJECTORY_DEFAULTS, **data}
        return data

    @model_validator(mode="before")
    @classmethod
    def _concentration_ichem(cls, data: Any) -> Any:
        """Give a concentration config ``ichem: 0``, HYSPLIT's own, where it sets none, so every record holds it."""
        if (
            isinstance(data, dict)
            and data.get("mode") == "concentration"
            and data.get("ichem") is None
        ):
            return {**data, "ichem": 0}
        return data

    @model_validator(mode="after")
    def _refuse_unread_settings(self, info: ValidationInfo) -> Self:
        """Refuse, in ``config.yaml``, a setting no program reads in this mode (:data:`~runtraj.models.hysplit.config.UNREAD_SETTINGS`); a stored run record that holds one still reads."""
        if not (info.context or {}).get("config_yaml"):
            return self
        unread = [
            f"{name}={getattr(self, name)} ({why})"
            for name, (modes, why) in UNREAD_SETTINGS.items()
            if self.mode in modes
            and getattr(self, name) != type(self).model_fields[name].default
        ]
        if unread:
            raise ValueError(
                f"Not read in mode: {self.mode}: {'; '.join(unread)}. Delete "
                "each such line from config.yaml: its value changes nothing."
            )
        return self

    @model_validator(mode="after")
    def _validate_mode(self) -> Self:
        """Refuse the settings of another mode, a concentration run without a pollutant or a grid, and a trajectory run HYSPLIT would change."""
        if self.mode != "trajectory":
            # tout is not in TRAJECTORY_ONLY_SETTINGS: other modes record it (0), so it
            # stays in their settings folder; it is refused only when set.
            used = [n for n in (*TRAJECTORY_ONLY_SETTINGS, "tout") if getattr(self, n)]
            if used:
                raise ValueError(
                    f"{', '.join(used)} are settings of HYSPLIT's mode: "
                    f"trajectory, and this config's mode is {self.mode}. Set "
                    "mode: trajectory, or leave them out."
                )
        if self.mode != "concentration":
            used = [n for n in CONCENTRATION_ONLY_SETTINGS if getattr(self, n)]
            if used:
                raise ValueError(
                    f"{', '.join(used)} are settings of HYSPLIT's mode: "
                    f"concentration, and this config's mode is {self.mode}. Set "
                    "mode: concentration, or leave them out."
                )
        if self.mode == "particle":
            lacking = [c for c in PARTICLE_REQUIRED if c not in self.varsiwant]
            if lacking:
                raise ValueError(
                    f"varsiwant lacks {', '.join(map(repr, lacking))}, which the "
                    f"particle table needs ({', '.join(PARTICLE_REQUIRED)}): "
                    "HYSPLIT writes only the columns varsiwant names. Add "
                    f"{'it' if len(lacking) == 1 else 'them'}, or leave varsiwant "
                    "out for the default."
                )
        if self.mode == "trajectory":
            self._validate_trajectory()
        if self.mode == "particle" and self.ichem not in (None, FIXED_SETUP["ichem"]):
            raise ValueError(
                f"ichem={self.ichem} is not a setting of mode: particle, "
                f"which is HYSPLIT's ICHEM={FIXED_SETUP['ichem']}: with another "
                "value HYSPLIT writes no particles. Set mode: concentration "
                "on the variant that counts on a grid, with ichem there, or "
                "leave ichem out."
            )
        if self.mode != "concentration":
            return self
        for name in CONCENTRATION_SETTINGS:
            records = getattr(self, name)
            if not records:
                raise ValueError(
                    f"HYSPLIT's mode: concentration needs at least one of {name}."
                )
            names = [r.name for r in records]
            twice = sorted({n for n in names if names.count(n) > 1})
            if twice:
                raise ValueError(
                    f"Two of {name} are named {twice}: each needs its own name."
                )
        if self.cpack is not None and self.cpack not in CPACK_READ:
            raise ValueError(
                f"cpack={self.cpack} is not read: runtraj reads HYSPLIT's "
                f"concentration files with cpack {', '.join(map(str, CPACK_READ))}."
            )
        self._validate_ichem()
        return self

    def _validate_ichem(self) -> None:
        """Refuse an ``ichem`` runtraj does not run, and the settings HYSPLIT would change, ignore or stop on with the one set."""
        ichem = self.ichem
        if ichem in ICHEM_REFUSED:
            raise ValueError(f"ichem={ichem} is not run: {ICHEM_REFUSED[ichem]}.")
        if ichem not in CONCENTRATION_ICHEM:
            raise ValueError(
                f"ichem={ichem} is not one of HYSPLIT's, which ignores it. "
                f"Use one of {', '.join(map(str, CONCENTRATION_ICHEM))}."
            )
        if self.conversions and ichem != 2:
            raise ValueError(
                "conversions are read only with ichem: 2. Set ichem: 2, or "
                "leave them out."
            )
        why = f"ichem={ichem} ({CONCENTRATION_ICHEM[ichem]})"
        if ichem in (1, 10) and len(self.pollutants) != 1:
            raise ValueError(
                f"{why} takes one pollutant, not {len(self.pollutants)}: "
                "HYSPLIT uses the pollutants of the file for the release "
                "locations or the emission cycles, and drops every pollutant "
                "after the first."
            )
        if ichem in (1, 2) and self.nbptyp != 1:
            raise ValueError(
                f"{why} needs nbptyp: 1, not {self.nbptyp}: HYSPLIT stops."
            )
        if ichem in (1, 5, 10) and self.maxdim != 1:
            raise ValueError(f"{why} needs maxdim: 1, not {self.maxdim}.")
        if ichem == 2:
            self._validate_conversions()
        if ichem == 5 and self.initd != 0:
            raise ValueError(
                f"{why} releases particles only: HYSPLIT would change "
                f"initd={self.initd} to 0. Set initd: 0."
            )
        if ichem == 9:
            for grid in self.grids:
                if not 1 <= grid.levels[0] <= 100:
                    raise ValueError(
                        f"Grid {grid.name!r}: with {why} the first of levels is "
                        "a percentage of the mixed layer depth, 1 to 100, not "
                        f"{grid.levels[0]}. A level of 0, for deposition, is "
                        "not counted with it."
                    )
        if ichem == 10:
            self._validate_cycles()

    def _validate_conversions(self) -> None:
        """Refuse an ``ichem: 2`` run whose particles cannot carry its pollutants, or whose conversions name none."""
        names = [p.name for p in self.pollutants]
        if len(names) < 2 or self.maxdim != len(names):
            raise ValueError(
                "ichem=2 converts pollutants carried on one particle: it needs "
                "two pollutants or more, and maxdim set to their number "
                f"({len(names)}), not {self.maxdim}. With maxdim: 1 HYSPLIT "
                "stops and leaves an empty file."
            )
        if not self.conversions:
            raise ValueError(
                "ichem=2 needs at least one of conversions: without them "
                "HYSPLIT converts the first pollutant to the second at 0.10 "
                "per hour. Write that conversion, or your own."
            )
        for c in self.conversions:
            unknown = [n for n in (c.source, c.product) if n not in names]
            if unknown:
                raise ValueError(
                    f"A conversion names {unknown}, which is not one of "
                    f"pollutants ({names})."
                )

    def _validate_cycles(self) -> None:
        """Refuse an ``ichem: 10`` run whose emission cycles HYSPLIT would drop or not make."""
        qcycle = self.qcycle
        hours = self.pollutants[0].hours
        if self.n_hours is not None and self.n_hours < 0:
            raise ValueError(
                "ichem=10 needs a forward run: in a backward one HYSPLIT "
                "releases the first emission cycle only and leaves the others "
                "zero."
            )
        if qcycle < 1 or qcycle != int(qcycle):
            raise ValueError(
                "ichem=10 gives a grid to each emission cycle of qcycle "
                f"hours, and qcycle={qcycle!r} must be a whole number of hours, "
                "1 or more: HYSPLIT stops on 0, and releases only some of "
                "the cycles that are shorter than an hour."
            )
        if self.n_hours is not None and (self.n_hours % qcycle or self.n_hours > 999):
            raise ValueError(
                f"ichem=10: n_hours={self.n_hours} must be a multiple of "
                f"qcycle={qcycle!r}, and 999 at most. HYSPLIT makes "
                "n_hours // qcycle cycles and releases nothing after them."
            )
        if hours > qcycle:
            raise ValueError(
                f"ichem=10: the pollutant is released for {hours!r} hours in "
                f"each cycle, longer than qcycle={qcycle!r}. Give it hours of "
                f"{qcycle!r} or less."
            )
        if self.efile.strip():
            raise ValueError("ichem=10 cannot be used with an efile: HYSPLIT stops.")

    def _validate_trajectory(self) -> None:
        """Refuse a trajectory config whose ``tout`` HYSPLIT would lower, or that sets what runtraj fixes."""
        tout = self.tout
        if tout < 1 or (tout < 60 and 60 % tout):
            fits = [m for m in (1, 2, 3, 4, 5, 6, 10, 12, 15, 20, 30) if m < tout]
            raise ValueError(
                f"tout={tout}: in mode: trajectory the output interval is 1 "
                "minute or more, and under an hour it must divide 60, or "
                f"HYSPLIT lowers it (to {fits[-1] if fits else 1}). Use one "
                "of 1, 2, 3, 4, 5, 6, 10, 12, 15, 20, 30, or 60 or more."
            )
        for name, (value, why) in TRAJECTORY_FIXED.items():
            if name in self.model_fields_set and getattr(self, name) != value:
                raise ValueError(
                    f"{name}={getattr(self, name)} is not a setting of mode: "
                    f"trajectory: {why}. Leave {name} out."
                )

    def settings(self) -> dict[str, Any]:
        """
        Return what a run records of this config: the settings of its mode.

        A particle-mode record has no ``mode``, ``ichem``, ``pollutants``,
        ``grids``, ``conversions`` or ``tm_`` setting, so it is the record (and the settings folder) a
        run had before the modes existed. A concentration-mode record has
        no :data:`~runtraj.models.hysplit.config.PARTICLE_SETTINGS`, and a trajectory-mode record only
        the settings ``hyts_std`` reads (:data:`~runtraj.models.hysplit.config.SETTING_MODES`).
        """
        record = super().settings()
        return {name: record[name] for name in settings_in(self.mode, written=False)}

    @model_validator(mode="after")
    def _validate_error_params(self) -> Self:
        """Require each error group to be set in full or not at all."""
        for name, fields in (("XY", WIND_ERROR_SETTINGS), ("ZI", ZI_ERROR_SETTINGS)):
            unset = [getattr(self, f) is None for f in fields]
            if any(unset) and not all(unset):
                raise ValueError(
                    f"Inconsistent {name} error parameters: all must be set or all None"
                )
        return self

    @model_validator(mode="after")
    def _validate_ziscale(self) -> Self:
        """Reject ziscale values that are empty, zero, or longer than 150 hours."""
        hourly = self.hourly_ziscale()
        if not hourly:
            raise ValueError("ziscale cannot be empty; use 1.0 for no scaling.")
        if any(v == 0.0 for v in hourly):
            raise ValueError(
                "ziscale of 0 would collapse the mixed layer to kmix0. "
                "Use 1.0 for no scaling."
            )
        if any(v != 1.0 for v in hourly) and len(hourly) > MAX_ZISCALE_HOURS:
            raise ValueError(
                f"ziscale gives {len(hourly)} hourly factors, but HYSPLIT holds at "
                f"most {MAX_ZISCALE_HOURS}. A scalar ziscale is repeated for "
                "every hour, so it needs abs(n_hours) <= "
                f"{MAX_ZISCALE_HOURS}; for longer runs give a list of up to "
                f"{MAX_ZISCALE_HOURS} factors, after which the mixed layer "
                "is unscaled."
            )
        return self

    @model_validator(mode="after")
    def _validate_seed(self) -> Self:
        """Require a seed of 0 or more, and ``krand`` 2 or 4, when a seed is set."""
        if self.seed is not None and self.seed < 0:
            raise ValueError(
                f"seed={self.seed} must be 0 or more: runtraj writes the seed "
                "to SETUP.CFG as -(seed + 1) because HYSPLIT reseeds only from "
                "a negative value, so a seed and its negative would give the "
                "same run, and the realizations of a negative seed would "
                "repeat one another. Use a seed of 0 or more."
            )
        if self.seed is not None and self.krand not in (2, 4):
            got = "krand unset" if self.krand is None else f"krand={self.krand}"
            raise ValueError(
                f"seed={self.seed} requires krand=2 or krand=4 (got {got}): the "
                "hycs_std of HYSPLIT 5.1.0 discards the namelist seed under krand "
                "10-13 and uses it only for the initial turbulent velocity under "
                "krand=1. Set krand=2, or drop the seed."
            )
        return self

    def hourly_ziscale(self) -> list[float]:
        """Return ``ziscale`` as one factor per hour: a single value repeated over the run, or the list as given."""
        if isinstance(self.ziscale, int | float):
            return [float(self.ziscale)] * max(abs(self.n_hours), 1)
        return [float(v) for v in self.ziscale]

    def realizations(self, n: int) -> list[Self]:
        """
        Return *n* realizations of this config, realization ``k`` with ``seed + k``.

        Realization 0 uses the configured seed. Under ``krand=4`` with no
        seed, realization ``k`` runs with seed ``k``: HYSPLIT 5.4.2 and
        earlier ignore it and seed each run from the clock, and the
        development branch (the coming 5.5), outside ``ichem=8``, reseeds
        from ``SEED`` and would repeat a run with the same one.

        Raises
        ------
        ValueError
            If *n* is more than one and the runs would repeat one another:
            a trajectory run draws no random numbers, and otherwise only ``krand=4`` (HYSPLIT seeds each run from the clock) and
            ``krand=2`` with a seed give each realization its own draws.
        """
        if n > 1 and self.mode == "trajectory":
            raise ValueError(
                f"realizations={n} with mode: trajectory would run the same "
                "trajectories each time: hyts_std draws no random numbers. "
                "Leave realizations out."
            )
        if n > 1 and not (
            self.krand == 4 or (self.krand == 2 and self.seed is not None)
        ):
            raise ValueError(
                f"realizations={n} requires krand=4 or krand=2 with a seed (got "
                f"krand={self.krand}, seed={self.seed}): under krand=4 HYSPLIT "
                "seeds each run from the clock; under krand=2 runtraj gives each "
                "realization its own seed. Any other mode would repeat the same "
                "perturbation."
            )
        configs = super().realizations(n)
        if self.krand == 4 and self.seed is None:
            return [c.model_copy(update={"seed": k}) for k, c in enumerate(configs)]
        return configs


def settings_in(mode: str, written: bool) -> list[str]:
    """
    Return the settings *mode* writes to ``SETUP.CFG`` (*written*), or else records, by name.

    The order is that of the :class:`HysplitConfig` fields, and for a
    trajectory run that of the rows of :data:`SETTING_MODES`.
    """
    names = SETTING_MODES if mode == _T else HysplitConfig.model_fields
    return [
        name
        for name in names
        if mode in SETTING_MODES.get(name, DISPERSION_MODES)[written]
    ]


__all__ = [
    "CONCENTRATION_ICHEM",
    "CONCENTRATION_ONLY_SETTINGS",
    "CONCENTRATION_SETTINGS",
    "CPACK_READ",
    "ICHEM_REFUSED",
    "FIXED_SETUP",
    "FIXED_TRAJECTORY_SETUP",
    "SETTING_MODES",
    "TRAJECTORY_DEFAULTS",
    "TRAJECTORY_DIAGNOSTICS",
    "TRAJECTORY_FIXED",
    "TRAJECTORY_ONLY_SETTINGS",
    "PARTICLE_SETTINGS",
    "PARTICLE_COLUMNS",
    "PARTICLE_REQUIRED",
    "HYSPLIT_VARSIWANT",
    "MAX_ZISCALE_HOURS",
    "WIND_ERROR_SETTINGS",
    "ZI_ERROR_SETTINGS",
    "HysplitConfig",
    "settings_in",
]

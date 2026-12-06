"""
Sampling gridded fields and meteorology at points, such as particle positions.

:func:`sample_field` reads a gridded field, such as a surface flux or a
mole fraction: an :class:`xarray.DataArray` on a regular ``lat``/``lon``
grid (``y``/``x`` for a projected grid), with an optional vertical
dimension and an optional ``time`` dimension. Each point takes the value of
the cell it falls in. Use it to read a field at particle positions: an
oxidant along each trajectory (:class:`~runtraj.transforms.Oxidation`), a
mole fraction where each particle ends, or a surface flux under each
particle. Units are not converted.

:func:`sample_met` reads met at particle positions as HYSPLIT does, for
the columns HYSPLIT writes from the met (``mixed_layer_height``, ``density``, ``pressure``,
``terrain_height``), which a transport model that writes only positions leaves out.
:func:`calc_pbl_height` finds the mixed-layer height from the met, as the
transport model of the run did (HYSPLIT's ``kmixd``, or FLEXPART's
method). Both read ARL files, or met in another
format converted by arlmet (:meth:`runtraj.models.MetConfig.open` opens a
run's met files the way its transport model reads them).
"""

from runtraj.sampling.field import nearest_cell, sample_field, vertical_dim
from runtraj.sampling.met import sample_met
from runtraj.sampling.mixed_layer import calc_pbl_height

__all__ = [
    "calc_pbl_height",
    "nearest_cell",
    "sample_field",
    "sample_met",
    "vertical_dim",
]

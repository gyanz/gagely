"""USGS data retrieval package built on ``dataretrieval.waterdata``.

Phase 1 — daily values, continuous data, site and time-series metadata.

Submodules ``daily`` and ``continuous`` mirror each other; their helpers
share names (``get_flow``, ``get_stage``, ``to_dss``, ``flow_to_dss``,
``stage_to_dss``), so go through the submodule to disambiguate::

    from gageus.usgs import daily, continuous

    daily.flow_to_dss("flow.dss", "08354900", sdate="2000-01-01")
    continuous.to_dss("iv.dss", "12362500", param="flow", sdate="2026-01-01")

The endpoint-named functions are re-exported at the package level::

    from gageus.usgs import get_daily, get_continuous

    df = get_daily("08354900", param="flow", sdate="2020-01-01")
"""

from . import daily, continuous
from .daily import get_daily
from .continuous import get_continuous
from .metadata import get_sites, get_timeseries_metadata
from ._core import PARAM_CODES, STAT_CODES, configure_usgs

__all__ = [
    # submodules
    "daily",
    "continuous",
    # endpoint shortcuts
    "get_daily",
    "get_continuous",
    # metadata
    "get_sites",
    "get_timeseries_metadata",
    # reference tables
    "PARAM_CODES",
    "STAT_CODES",
    # configuration
    "configure_usgs",
]

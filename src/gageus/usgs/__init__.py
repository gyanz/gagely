"""USGS data retrieval package built on ``dataretrieval.waterdata``.

Phase 1 — daily values, continuous data, site and time-series metadata.

Typical usage::

    from gageus.usgs import get_flow, get_sites

    df = get_flow("08354900", sdate="2020-01-01")
    sites = get_sites("08354900")
"""

from .daily import (
    get_daily,
    get_daily_to_dss,
    get_flow,
    get_flow_to_dss,
    get_stage,
    get_stage_to_dss,
)
from .continuous import (
    get_continuous,
    get_continuous_flow,
    get_continuous_stage,
    get_continuous_to_dss,
)
from .metadata import get_sites, get_timeseries_metadata
from ._core import PARAM_CODES, STAT_CODES, configure_usgs

__all__ = [
    # daily
    "get_daily",
    "get_flow",
    "get_stage",
    "get_daily_to_dss",
    "get_flow_to_dss",
    "get_stage_to_dss",
    # continuous
    "get_continuous",
    "get_continuous_flow",
    "get_continuous_stage",
    "get_continuous_to_dss",
    # metadata
    "get_sites",
    "get_timeseries_metadata",
    # reference tables
    "PARAM_CODES",
    "STAT_CODES",
    # configuration
    "configure_usgs",
]

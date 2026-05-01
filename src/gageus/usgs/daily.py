"""Daily-value retrieval from USGS waterdata API."""

import logging
from datetime import datetime
from typing import Any, Dict, FrozenSet, List, Optional, Union

import pandas as pd
from dataretrieval import waterdata
from pydsstools.core import DssPathName

from ._core import (
    DateLike,
    _KwargSpec,
    _get_site_names,
    _norm_date,
    _open_dss,
    _param_code,
    _prepare_waterdata_kwargs,
    _resolve_sites,
    _site_ids,
    _stat_code,
    _time_param,
    _write_df_to_dss,
)

__all__ = [
    "get_daily",
    "get_flow",
    "get_stage",
    "get_daily_to_dss",
    "get_flow_to_dss",
    "get_stage_to_dss",
]

# ---------------------------------------------------------------------------
# Kwargs specification
# ---------------------------------------------------------------------------

_DAILY_PROPERTIES: FrozenSet[str] = frozenset({
    "geometry",
    "id",
    "time_series_id",
    "monitoring_location_id",
    "parameter_code",
    "statistic_id",
    "time",
    "value",
    "unit_of_measure",
    "approval_status",
    "qualifier",
    "last_modified",
})

# Args already handled by the wrapper — forbidden in **kwargs
_DAILY_BLOCKED: FrozenSet[str] = frozenset({
    "monitoring_location_id",
    "parameter_code",
    "statistic_id",
    "time",
    "convert_type",
})

# Valid extra kwargs callers may pass; validated before forwarding to waterdata
_DAILY_KWARGS: Dict[str, _KwargSpec] = {
    "return_metadata": _KwargSpec(
        types=(bool,),
        description="bool — when True return (DataFrame, BaseMetadata) tuple",
        default=False,
    ),
    "properties": _KwargSpec(
        types=(list,),
        valid_values=_DAILY_PROPERTIES,
        description="list of property names to include in the response",
        default=["time", "value", "approval_status"],
    ),
    "approval_status": _KwargSpec(
        types=(str,),
        valid_values=frozenset({"Approved", "Provisional"}),
        list_allowed=True,
        description="'Approved', 'Provisional', or a list of both; default None returns both",
    ),
    "filter_lang": _KwargSpec(
        types=(str,),
        valid_values=frozenset({"cql-text", "cql-json"}),
        description="'cql-text' or 'cql-json'",
    ),
    "skip_geometry": _KwargSpec(
        types=(bool,),
        description="bool",
        default=True,
    ),
    "limit": _KwargSpec(
        types=(int,),
        description="positive integer",
    ),
    "bbox": _KwargSpec(
        types=(list,),
        description="[min_lon, min_lat, max_lon, max_lat]",
    ),
    "time_series_id": _KwargSpec(
        types=(str,),
        list_allowed=True,
        description="str or list of str",
    ),
    "daily_id": _KwargSpec(
        types=(str,),
        list_allowed=True,
        description="str or list of str",
    ),
    "unit_of_measure": _KwargSpec(
        types=(str,),
        list_allowed=True,
        description="str or list of str",
    ),
    "qualifier": _KwargSpec(
        types=(str,),
        list_allowed=True,
        description="str or list of str",
    ),
    "value": _KwargSpec(
        types=(str,),
        list_allowed=True,
        description="str or list of str",
    ),
    "last_modified": _KwargSpec(
        types=(str,),
        description="ISO datetime string",
    ),
    "filter": _KwargSpec(
        types=(str,),
        description="CQL2 filter expression string",
    ),
}

# Properties the to_dss functions always need regardless of caller's list
_DSS_REQUIRED_PROPERTIES = {"monitoring_location_id", "time", "value", "unit_of_measure"}


def _ensure_dss_properties(waterdata_kw: Dict[str, Any]) -> None:
    """Merge DSS-required columns into the properties list if present."""
    if "properties" in waterdata_kw:
        props = set(waterdata_kw["properties"]) | _DSS_REQUIRED_PROPERTIES
        waterdata_kw["properties"] = list(props)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def get_daily(
    site_id: Union[str, List[str]],
    param: str = "flow",
    sdate: DateLike = "1900-01-01",
    edate: Optional[DateLike] = None,
    statistic: str = "mean",
    **kwargs: Any,
) -> pd.DataFrame:
    """Return USGS daily values from ``waterdata.get_daily()``.

    Parameters
    ----------
        site_id: string or list
            USGS site ID(s). Bare IDs (``"08354900"``) or prefixed
            (``"USGS-08354900"``) are both accepted.

        param: string
            Sensor type alias (e.g. ``"flow"``, ``"stage"``) or raw 5-digit
            parameter code. Default ``"flow"``.

        sdate: string, datetime, or HecTime
            Start date. Default ``"1900-01-01"`` retrieves full history.

        edate: string, datetime, or HecTime, optional
            End date. Defaults to today.

        statistic: string
            Daily statistic alias (``"mean"``, ``"max"``, ``"min"``,
            ``"median"``) or raw 5-digit statistic code. Default ``"mean"``.

        **kwargs
            Optional arguments forwarded to ``waterdata.get_daily()``.
            Blocked (wrapper-controlled): ``monitoring_location_id``,
            ``parameter_code``, ``statistic_id``, ``time``, ``convert_type``.

            Valid extra kwargs:

            * ``return_metadata`` (bool, default False) — when True return
              ``(DataFrame, BaseMetadata)`` instead of the DataFrame.
            * ``properties`` (list) — columns to include; default
              ``["time", "value", "approval_status"]``. Pass
              ``properties=None`` to return all available columns.
              Valid values: ``monitoring_location_id``, ``time_series_id``,
              ``parameter_code``, ``statistic_id``, ``value``,
              ``unit_of_measure``, ``approval_status``, ``qualifier``,
              ``last_modified``, ``geometry``, ``id``.
            * ``approval_status`` (str | list) — ``"Approved"``,
              ``"Provisional"``, or ``["Approved", "Provisional"]``.
              Default ``None`` returns both.
            * ``filter_lang`` (str) — ``"cql-text"`` or ``"cql-json"``.
            * ``skip_geometry`` (bool).
            * ``limit`` (int, > 0).
            * ``bbox`` (list of 4 floats: [min_lon, min_lat, max_lon, max_lat]).
            * ``time_series_id``, ``daily_id``, ``unit_of_measure``,
              ``qualifier``, ``value``, ``last_modified`` (str | list).
            * ``filter`` (str) — CQL2 filter expression.

    Returns
    -------
        DataFrame with columns ``monitoring_location_id``, ``time``
        (UTC datetime64), ``value`` (float64), ``unit_of_measure``,
        ``approval_status``, and others depending on ``properties``.
    """
    param_code = _param_code(param)
    stat_code = _stat_code(statistic)
    sdate_s = _norm_date(sdate, "1900-01-01")
    edate_s = _norm_date(edate, datetime.now().strftime("%Y-%m-%d"))
    prefixed = _site_ids(site_id)
    time_param = _time_param(sdate_s, edate_s)

    return_metadata, waterdata_kw = _prepare_waterdata_kwargs(
        _DAILY_BLOCKED, _DAILY_KWARGS, kwargs
    )

    df, md = waterdata.get_daily(
        monitoring_location_id=prefixed,
        parameter_code=param_code,
        statistic_id=stat_code,
        time=time_param,
        **waterdata_kw,
    )

    if return_metadata:
        return df, md
    return df


def get_flow(
    site_id: Union[str, List[str]],
    sdate: DateLike = "1900-01-01",
    edate: Optional[DateLike] = None,
    statistic: str = "mean",
    **kwargs: Any,
) -> pd.DataFrame:
    """Fetch daily streamflow (parameter 00060).

    Shortcut for ``get_daily(..., param='flow')``.
    See :func:`get_daily` for full documentation including valid kwargs.
    """
    return get_daily(
        site_id, param="flow", sdate=sdate, edate=edate,
        statistic=statistic, **kwargs,
    )


def get_stage(
    site_id: Union[str, List[str]],
    sdate: DateLike = "1900-01-01",
    edate: Optional[DateLike] = None,
    statistic: str = "mean",
    **kwargs: Any,
) -> pd.DataFrame:
    """Fetch daily gage height / stage (parameter 00065).

    Shortcut for ``get_daily(..., param='stage')``.
    See :func:`get_daily` for full documentation including valid kwargs.
    """
    return get_daily(
        site_id, param="stage", sdate=sdate, edate=edate,
        statistic=statistic, **kwargs,
    )


def get_daily_to_dss(
    output: Union[str, "HecDss.Open"],
    site_id: Union[str, int, List, Dict],
    param: str = "flow",
    sdate: DateLike = "1900-01-01",
    edate: Optional[DateLike] = None,
    statistic: str = "mean",
    **kwargs: Any,
) -> List[DssPathName]:
    """Download daily values and write to a DSS file.

    Parameters
    ----------
        output: string or HecDss.Open object
            Destination DSS file path or an already-open HecDss object.

        site_id: string, int, list, or dict
            USGS site ID(s). Dict keys become the APART part of the DSS
            pathname.

        param: string
            Sensor type. Default ``"flow"``.

        sdate: string, datetime, or HecTime
            Start date. Default ``"1900-01-01"``.

        edate: string, datetime, or HecTime, optional
            End date. Defaults to today.

        statistic: string
            Daily statistic. Default ``"mean"``.

        **kwargs
            Forwarded to ``get_daily()``. ``return_metadata`` is accepted
            but ignored (DSS functions always return pathnames). DSS-required
            columns (``monitoring_location_id``, ``time``, ``value``,
            ``unit_of_measure``) are merged into ``properties`` automatically.

    Returns
    -------
        List of DssPathName objects written, one per site with data.
    """
    param_code = _param_code(param)
    stat_code = _stat_code(statistic)
    site_map = _resolve_sites(site_id)
    prefixed_ids = list(site_map.keys())

    # Ensure DSS-required columns are present regardless of caller's properties
    kwargs.pop("return_metadata", None)
    _, waterdata_kw = _prepare_waterdata_kwargs(_DAILY_BLOCKED, _DAILY_KWARGS, kwargs)
    _ensure_dss_properties(waterdata_kw)

    sdate_s = _norm_date(sdate, "1900-01-01")
    edate_s = _norm_date(edate, datetime.now().strftime("%Y-%m-%d"))
    time_param = _time_param(sdate_s, edate_s)

    df, _ = waterdata.get_daily(
        monitoring_location_id=prefixed_ids,
        parameter_code=param_code,
        statistic_id=stat_code,
        time=time_param,
        **waterdata_kw,
    )

    if df.empty:
        logging.warning("No daily data returned for the requested sites")
        return []

    site_names = _get_site_names(prefixed_ids)
    pathnames: List[DssPathName] = []

    with _open_dss(output) as fidout:
        for prefixed_id, apart in site_map.items():
            pathname = _write_df_to_dss(
                fidout=fidout,
                df=df,
                site_id=prefixed_id,
                param_code=param_code,
                stat_code=stat_code,
                apart=apart,
                site_name=site_names.get(prefixed_id, ""),
                interval="1DAY",
            )
            if pathname is not None:
                pathnames.append(pathname)

    return pathnames


def get_flow_to_dss(
    output: Union[str, "HecDss.Open"],
    site_id: Union[str, int, List, Dict],
    sdate: DateLike = "1900-01-01",
    edate: Optional[DateLike] = None,
    statistic: str = "mean",
    **kwargs: Any,
) -> List[DssPathName]:
    """Download daily streamflow and write to a DSS file.

    Shortcut for ``get_daily_to_dss(..., param='flow')``.
    See :func:`get_daily_to_dss` for full documentation including valid kwargs.
    """
    return get_daily_to_dss(
        output, site_id, param="flow", sdate=sdate, edate=edate,
        statistic=statistic, **kwargs,
    )


def get_stage_to_dss(
    output: Union[str, "HecDss.Open"],
    site_id: Union[str, int, List, Dict],
    sdate: DateLike = "1900-01-01",
    edate: Optional[DateLike] = None,
    statistic: str = "mean",
    **kwargs: Any,
) -> List[DssPathName]:
    """Download daily gage height / stage and write to a DSS file.

    Shortcut for ``get_daily_to_dss(..., param='stage')``.
    See :func:`get_daily_to_dss` for full documentation including valid kwargs.
    """
    return get_daily_to_dss(
        output, site_id, param="stage", sdate=sdate, edate=edate,
        statistic=statistic, **kwargs,
    )

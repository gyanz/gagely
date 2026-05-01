"""Continuous (instantaneous/high-frequency) retrieval from USGS waterdata API."""

import logging
from datetime import datetime
from typing import Any, Dict, FrozenSet, List, Optional, Union

import pandas as pd
from dataretrieval import waterdata
from pydsstools.core import DssPathName

from ._core import (
    DateLike,
    _KwargSpec,
    _fetch_chunked,
    _get_site_names,
    _norm_date,
    _open_dss,
    _param_code,
    _prepare_waterdata_kwargs,
    _resolve_sites,
    _site_ids,
    _write_df_to_dss,
)

__all__ = [
    "get_continuous",
    "get_continuous_flow",
    "get_continuous_stage",
    "get_continuous_to_dss",
]

# ---------------------------------------------------------------------------
# Kwargs specification
# ---------------------------------------------------------------------------

_CONTINUOUS_PROPERTIES: FrozenSet[str] = frozenset({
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

_CONTINUOUS_BLOCKED: FrozenSet[str] = frozenset({
    "monitoring_location_id",
    "parameter_code",
    "statistic_id",
    "time",
    "convert_type",
})

_CONTINUOUS_KWARGS: Dict[str, _KwargSpec] = {
    "return_metadata": _KwargSpec(
        types=(bool,),
        description="bool — when True return (DataFrame, BaseMetadata) tuple",
        default=False,
    ),
    "properties": _KwargSpec(
        types=(list,),
        valid_values=_CONTINUOUS_PROPERTIES,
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
    "continuous_id": _KwargSpec(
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

_DSS_REQUIRED_PROPERTIES = {"monitoring_location_id", "time", "value", "unit_of_measure"}


def _ensure_dss_properties(waterdata_kw: Dict[str, Any]) -> None:
    if "properties" in waterdata_kw:
        props = set(waterdata_kw["properties"]) | _DSS_REQUIRED_PROPERTIES
        waterdata_kw["properties"] = list(props)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def get_continuous(
    site_id: Union[str, List[str]],
    param: str = "flow",
    sdate: Optional[DateLike] = None,
    edate: Optional[DateLike] = None,
    **kwargs: Any,
) -> pd.DataFrame:
    """Return USGS continuous (instantaneous) values from ``waterdata.get_continuous()``.

    The waterdata API caps individual requests at 3 years. This function
    automatically chunks longer date ranges and concatenates the results.

    Parameters
    ----------
        site_id: string or list
            USGS site ID(s). Bare IDs (``"08354900"``) or prefixed
            (``"USGS-08354900"``) are both accepted.

        param: string
            Sensor type alias (e.g. ``"flow"``, ``"stage"``) or raw 5-digit
            parameter code. Default ``"flow"``.

        sdate: string, datetime, or HecTime, optional
            Start date. Defaults to 3 years before today when omitted.

        edate: string, datetime, or HecTime, optional
            End date. Defaults to today when omitted.

        **kwargs
            Optional arguments forwarded to ``waterdata.get_continuous()``.
            Blocked (wrapper-controlled): ``monitoring_location_id``,
            ``parameter_code``, ``statistic_id``, ``time``, ``convert_type``.

            Valid extra kwargs:

            * ``return_metadata`` (bool, default False) — when True and the
              request fits in one chunk, return ``(DataFrame, BaseMetadata)``.
              Ignored for multi-chunk requests (metadata from last chunk only).
            * ``properties`` (list) — columns to include; default
              ``["time", "value", "approval_status"]``. Pass
              ``properties=None`` to return all available columns.
            * ``approval_status`` (str | list) — ``"Approved"``,
              ``"Provisional"``, or ``["Approved", "Provisional"]``.
              Default ``None`` returns both.
            * ``filter_lang`` (str) — ``"cql-text"`` or ``"cql-json"``.
            * ``skip_geometry`` (bool).
            * ``limit`` (int, > 0).
            * ``bbox`` (list of 4 floats).
            * ``time_series_id``, ``continuous_id``, ``unit_of_measure``,
              ``qualifier``, ``value``, ``last_modified`` (str | list).
            * ``filter`` (str) — CQL2 filter expression.

    Returns
    -------
        DataFrame with columns ``monitoring_location_id``, ``time``
        (UTC datetime64), ``value`` (float64), ``unit_of_measure``,
        ``approval_status``, and others depending on ``properties``.
    """
    param_code = _param_code(param)
    edate_s = _norm_date(edate, datetime.now().strftime("%Y-%m-%d"))
    sdate_s = _norm_date(sdate, None)
    prefixed = _site_ids(site_id)

    return_metadata, waterdata_kw = _prepare_waterdata_kwargs(
        _CONTINUOUS_BLOCKED, _CONTINUOUS_KWARGS, kwargs
    )

    if sdate_s is None:
        df, md = waterdata.get_continuous(
            monitoring_location_id=prefixed,
            parameter_code=param_code,
            **waterdata_kw,
        )
        if return_metadata:
            return df, md
        return df

    df = _fetch_chunked(
        fn=waterdata.get_continuous,
        site_ids=prefixed,
        param_code=param_code,
        stat_code=None,
        sdate=sdate_s,
        edate=edate_s,
        **waterdata_kw,
    )
    return df


def get_continuous_flow(
    site_id: Union[str, List[str]],
    sdate: Optional[DateLike] = None,
    edate: Optional[DateLike] = None,
    **kwargs: Any,
) -> pd.DataFrame:
    """Fetch continuous streamflow (parameter 00060).

    Shortcut for ``get_continuous(..., param='flow')``.
    See :func:`get_continuous` for full documentation including valid kwargs.
    """
    return get_continuous(site_id, param="flow", sdate=sdate, edate=edate, **kwargs)


def get_continuous_stage(
    site_id: Union[str, List[str]],
    sdate: Optional[DateLike] = None,
    edate: Optional[DateLike] = None,
    **kwargs: Any,
) -> pd.DataFrame:
    """Fetch continuous gage height / stage (parameter 00065).

    Shortcut for ``get_continuous(..., param='stage')``.
    See :func:`get_continuous` for full documentation including valid kwargs.
    """
    return get_continuous(site_id, param="stage", sdate=sdate, edate=edate, **kwargs)


def get_continuous_to_dss(
    output: Union[str, "HecDss.Open"],
    site_id: Union[str, int, List, Dict],
    param: str = "flow",
    sdate: Optional[DateLike] = None,
    edate: Optional[DateLike] = None,
    **kwargs: Any,
) -> List[DssPathName]:
    """Download continuous values and write to a DSS file.

    Data is stored as an irregular time series (E-part ``IR-MONTH``,
    data type ``INST``).

    Parameters
    ----------
        output: string or HecDss.Open object
            Destination DSS file path or an already-open HecDss object.

        site_id: string, int, list, or dict
            USGS site ID(s). Dict keys become the APART part of the DSS
            pathname.

        param: string
            Sensor type. Default ``"flow"``.

        sdate: string, datetime, or HecTime, optional
            Start date.

        edate: string, datetime, or HecTime, optional
            End date. Defaults to today.

        **kwargs
            Forwarded to ``get_continuous()``. ``return_metadata`` is
            accepted but ignored. DSS-required columns are merged into
            ``properties`` automatically.

    Returns
    -------
        List of DssPathName objects written, one per site with data.
    """
    param_code = _param_code(param)
    stat_code = "00011"
    site_map = _resolve_sites(site_id)
    prefixed_ids = list(site_map.keys())

    kwargs.pop("return_metadata", None)
    _, waterdata_kw = _prepare_waterdata_kwargs(
        _CONTINUOUS_BLOCKED, _CONTINUOUS_KWARGS, kwargs
    )
    _ensure_dss_properties(waterdata_kw)

    edate_s = _norm_date(edate, datetime.now().strftime("%Y-%m-%d"))
    sdate_s = _norm_date(sdate, None)

    if sdate_s is None:
        df, _ = waterdata.get_continuous(
            monitoring_location_id=prefixed_ids,
            parameter_code=param_code,
            **waterdata_kw,
        )
    else:
        df = _fetch_chunked(
            fn=waterdata.get_continuous,
            site_ids=prefixed_ids,
            param_code=param_code,
            stat_code=None,
            sdate=sdate_s,
            edate=edate_s,
            **waterdata_kw,
        )

    if df.empty:
        logging.warning("No continuous data returned for the requested sites")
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
                interval="IR-MONTH",
            )
            if pathname is not None:
                pathnames.append(pathname)

    return pathnames

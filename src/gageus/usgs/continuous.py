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
    "get_continuous_flow_to_dss",
    "get_continuous_stage_to_dss",
]

# ---------------------------------------------------------------------------
# Kwargs specification
# ---------------------------------------------------------------------------

_CONTINUOUS_PROPERTIES: FrozenSet[str] = frozenset({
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
    "continuous_id",
})

_CONTINUOUS_BLOCKED: FrozenSet[str] = frozenset({
    "monitoring_location_id",
    "parameter_code",
    "statistic_id",
    "time",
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
        default=["monitoring_location_id", "time", "value", "approval_status"],
    ),
    "approval_status": _KwargSpec(
        types=(str,),
        valid_values=frozenset({"Approved", "Provisional"}),
        list_allowed=True,
        description="'Approved', 'Provisional', or a list of both; default None returns both",
    ),
    "limit": _KwargSpec(
        types=(int,),
        description="positive integer",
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
    "convert_type": _KwargSpec(
        types=(bool,),
        description="bool — when False all columns are returned as raw strings; "
                    "must be True (default) for DSS writes",
        default=True,
    ),
}

_DSS_DEFAULT_PROPERTIES = [
    "monitoring_location_id", "time", "value", "unit_of_measure", "approval_status",
]


def _infer_interval_seconds(times: pd.Series, sample_size: int = 20) -> Optional[int]:
    """Return the sampling interval in seconds, confirmed over a head window.

    USGS continuous data is gap-free in time, so consecutive diffs are all
    equal. We take the first *sample_size* timestamps, compute their diffs,
    and assert uniformity before returning the interval. This catches the
    case where the upstream contract is violated rather than silently
    producing a wrong E-part.

    Returns ``None`` if fewer than 2 samples are available.

    Raises
    ------
    ValueError
        If the sampled diffs are not all identical.
    """
    if len(times) < 2:
        return None
    head = times.iloc[:sample_size].sort_values()
    diffs = head.diff().dropna()
    if diffs.empty:
        return None
    unique = diffs.unique()
    if len(unique) > 1:
        raise ValueError(
            "Non-uniform interval in first %d samples: %s"
            % (len(head), [str(u) for u in unique])
        )
    return int(diffs.iloc[0].total_seconds())


def _infer_interval_epart(times: pd.Series) -> Optional[str]:
    """Return the DSS E-part for the inferred interval, or ``None``."""
    seconds = _infer_interval_seconds(times)
    if seconds is None:
        return None
    return DssPathName.interval_to_epart(seconds)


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
            ``parameter_code``, ``statistic_id``, ``time``.

            Valid extra kwargs:

            * ``return_metadata`` (bool, default False) — when True and the
              request fits in one chunk, return ``(DataFrame, BaseMetadata)``.
              Ignored for multi-chunk requests (metadata from last chunk only).
            * ``properties`` (list) — columns to include; default
              ``["monitoring_location_id", "time", "value", "approval_status"]``.
              Pass ``properties=None`` to return all available columns.
            * ``approval_status`` (str | list) — ``"Approved"``,
              ``"Provisional"``, or ``["Approved", "Provisional"]``.
              Default ``None`` returns both.
            * ``limit`` (int, > 0).
            * ``time_series_id``, ``continuous_id``, ``unit_of_measure``,
              ``qualifier``, ``value``, ``last_modified`` (str | list).
            * ``convert_type`` (bool, default True) — when False, columns
              are returned as raw strings instead of typed values. Must be
              True if the result will be written to DSS.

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
) -> List[DssPathName]:
    """Download continuous values and write to a DSS file.

    The sampling interval is inferred per site from the returned ``time``
    column (e.g. 900 s → E-part ``15MIN``); data is written as a regular
    time series with that E-part. Sites with only one row fall back to
    ``IR-DAY``.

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

    Returns
    -------
        List of DssPathName objects written, one per site with data.
    """
    param_code = _param_code(param)
    stat_code = "00011"
    site_map = _resolve_sites(site_id)
    prefixed_ids = list(site_map.keys())

    df = get_continuous(
        prefixed_ids,
        param=param,
        sdate=sdate,
        edate=edate,
        properties=list(_DSS_DEFAULT_PROPERTIES),
        convert_type=True,
    )

    if df.empty:
        logging.warning("No continuous data returned for the requested sites")
        return []

    site_names = _get_site_names(prefixed_ids)
    pathnames: List[DssPathName] = []
    empty_sites: List[str] = []

    total = len(site_map)
    with _open_dss(output) as fidout:
        for i, (prefixed_id, apart) in enumerate(site_map.items(), start=1):
            site_times = df.loc[df["monitoring_location_id"] == prefixed_id, "time"]
            if site_times.empty:
                empty_sites.append(prefixed_id)
                continue
            interval = _infer_interval_epart(site_times) or "IR-DAY"
            logging.debug(
                "[%d/%d] Writing continuous values for site %s to DSS (E-part=%s)",
                i, total, prefixed_id, interval,
            )
            pathname = _write_df_to_dss(
                fidout=fidout,
                df=df,
                site_id=prefixed_id,
                param_code=param_code,
                stat_code=stat_code,
                apart=apart,
                site_name=site_names.get(prefixed_id, ""),
                interval=interval,
            )
            if pathname is not None:
                pathnames.append(pathname)
            else:
                empty_sites.append(prefixed_id)

    if empty_sites:
        logging.warning("No data written for %d site(s): %s", len(empty_sites), empty_sites)

    return pathnames


def get_continuous_flow_to_dss(
    output: Union[str, "HecDss.Open"],
    site_id: Union[str, int, List, Dict],
    sdate: Optional[DateLike] = None,
    edate: Optional[DateLike] = None,
) -> List[DssPathName]:
    """Download continuous streamflow and write to a DSS file.

    Shortcut for ``get_continuous_to_dss(..., param='flow')``.
    See :func:`get_continuous_to_dss` for full documentation.
    """
    return get_continuous_to_dss(
        output, site_id, param="flow", sdate=sdate, edate=edate,
    )


def get_continuous_stage_to_dss(
    output: Union[str, "HecDss.Open"],
    site_id: Union[str, int, List, Dict],
    sdate: Optional[DateLike] = None,
    edate: Optional[DateLike] = None,
) -> List[DssPathName]:
    """Download continuous gage height / stage and write to a DSS file.

    Shortcut for ``get_continuous_to_dss(..., param='stage')``.
    See :func:`get_continuous_to_dss` for full documentation.
    """
    return get_continuous_to_dss(
        output, site_id, param="stage", sdate=sdate, edate=edate,
    )

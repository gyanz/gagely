"""Continuous (instantaneous/high-frequency) retrieval from USGS waterdata API."""

import logging
from datetime import datetime
from typing import Dict, List, Optional, Union

import pandas as pd
from dataretrieval import waterdata
from pydsstools.core import DssPathName

from ._core import (
    DateLike,
    _fetch_chunked,
    _get_site_names,
    _norm_date,
    _open_dss,
    _param_code,
    _resolve_sites,
    _site_ids,
    _stat_code,
    _write_df_to_dss,
)

__all__ = [
    "get_continuous",
    "get_continuous_flow",
    "get_continuous_stage",
    "get_continuous_to_dss",
]


def get_continuous(
    site_id: Union[str, List[str]],
    param: str = "flow",
    sdate: Optional[DateLike] = None,
    edate: Optional[DateLike] = None,
    *,
    return_metadata: bool = False,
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

        return_metadata: bool
            When True and the request fits in one chunk, return
            ``(DataFrame, BaseMetadata)`` instead of just the DataFrame.
            For multi-chunk requests the metadata from the last chunk is
            returned.

    Returns
    -------
        DataFrame with columns ``monitoring_location_id``, ``time``
        (UTC datetime64), ``value`` (float64), ``unit_of_measure``,
        ``statistic_id``, ``parameter_code``, and others.
    """
    param_code = _param_code(param)
    edate_s = _norm_date(edate, datetime.now().strftime("%Y-%m-%d"))
    sdate_s = _norm_date(sdate, None)

    prefixed = _site_ids(site_id)

    # If no sdate is given, make a single un-chunked request
    if sdate_s is None:
        df, md = waterdata.get_continuous(
            monitoring_location_id=prefixed,
            parameter_code=param_code,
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
    )
    return df


def get_continuous_flow(
    site_id: Union[str, List[str]],
    sdate: Optional[DateLike] = None,
    edate: Optional[DateLike] = None,
) -> pd.DataFrame:
    """Fetch continuous streamflow (parameter 00060).

    Shortcut for ``get_continuous(..., param='flow')``.
    See :func:`get_continuous` for full documentation.
    """
    return get_continuous(site_id, param="flow", sdate=sdate, edate=edate)


def get_continuous_stage(
    site_id: Union[str, List[str]],
    sdate: Optional[DateLike] = None,
    edate: Optional[DateLike] = None,
) -> pd.DataFrame:
    """Fetch continuous gage height / stage (parameter 00065).

    Shortcut for ``get_continuous(..., param='stage')``.
    See :func:`get_continuous` for full documentation.
    """
    return get_continuous(site_id, param="stage", sdate=sdate, edate=edate)


def get_continuous_to_dss(
    output: Union[str, "HecDss.Open"],
    site_id: Union[str, int, List, Dict],
    param: str = "flow",
    sdate: Optional[DateLike] = None,
    edate: Optional[DateLike] = None,
) -> List[DssPathName]:
    """Download continuous values and write to a DSS file.

    Data is stored as an irregular time series (E-part ``IR-MONTH``,
    data type ``INST``), consistent with other irregular series in this
    package.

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
    # statistic_id "00011" = instantaneous; use a generic INST stat code
    stat_code = "00011"
    site_map = _resolve_sites(site_id)
    prefixed_ids = list(site_map.keys())

    df = get_continuous(prefixed_ids, param=param, sdate=sdate, edate=edate)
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

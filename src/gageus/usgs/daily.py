"""Daily-value retrieval from USGS waterdata API."""

import logging
from datetime import datetime
from typing import Dict, List, Optional, Union

import pandas as pd
from dataretrieval import waterdata
from pydsstools.core import DssPathName

from ._core import (
    DateLike,
    _data_type,
    _get_site_names,
    _norm_date,
    _open_dss,
    _param_code,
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


def get_daily(
    site_id: Union[str, List[str]],
    param: str = "flow",
    sdate: DateLike = "1900-01-01",
    edate: Optional[DateLike] = None,
    statistic: str = "mean",
    *,
    return_metadata: bool = False,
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

        return_metadata: bool
            When True return ``(DataFrame, BaseMetadata)`` instead of just
            the DataFrame.

    Returns
    -------
        DataFrame indexed by row with columns ``monitoring_location_id``,
        ``time`` (UTC datetime64), ``value`` (float64), ``unit_of_measure``,
        ``statistic_id``, ``parameter_code``, and others.
    """
    param_code = _param_code(param)
    stat_code = _stat_code(statistic)
    sdate_s = _norm_date(sdate, "1900-01-01")
    edate_s = _norm_date(edate, datetime.now().strftime("%Y-%m-%d"))
    prefixed = _site_ids(site_id)
    time_param = _time_param(sdate_s, edate_s)

    df, md = waterdata.get_daily(
        monitoring_location_id=prefixed,
        parameter_code=param_code,
        statistic_id=stat_code,
        time=time_param,
    )

    if return_metadata:
        return df, md
    return df


def get_flow(
    site_id: Union[str, List[str]],
    sdate: DateLike = "1900-01-01",
    edate: Optional[DateLike] = None,
    statistic: str = "mean",
    *,
    return_metadata: bool = False,
) -> pd.DataFrame:
    """Fetch daily streamflow (parameter 00060).

    Shortcut for ``get_daily(..., param='flow')``.
    See :func:`get_daily` for full documentation.
    """
    return get_daily(
        site_id, param="flow", sdate=sdate, edate=edate,
        statistic=statistic, return_metadata=return_metadata,
    )


def get_stage(
    site_id: Union[str, List[str]],
    sdate: DateLike = "1900-01-01",
    edate: Optional[DateLike] = None,
    statistic: str = "mean",
    *,
    return_metadata: bool = False,
) -> pd.DataFrame:
    """Fetch daily gage height / stage (parameter 00065).

    Shortcut for ``get_daily(..., param='stage')``.
    See :func:`get_daily` for full documentation.
    """
    return get_daily(
        site_id, param="stage", sdate=sdate, edate=edate,
        statistic=statistic, return_metadata=return_metadata,
    )


def get_daily_to_dss(
    output: Union[str, "HecDss.Open"],
    site_id: Union[str, int, List, Dict],
    param: str = "flow",
    sdate: DateLike = "1900-01-01",
    edate: Optional[DateLike] = None,
    statistic: str = "mean",
) -> List[DssPathName]:
    """Download daily values and write to a DSS file.

    Parameters
    ----------
        output: string or HecDss.Open object
            Destination DSS file path or an already-open HecDss object.

        site_id: string, int, list, or dict
            USGS site ID(s). Dict keys become the APART part of the DSS
            pathname (useful as a basin/project label).

        param: string
            Sensor type. Default ``"flow"``.

        sdate: string, datetime, or HecTime
            Start date. Default ``"1900-01-01"``.

        edate: string, datetime, or HecTime, optional
            End date. Defaults to today.

        statistic: string
            Daily statistic. Default ``"mean"``.

    Returns
    -------
        List of DssPathName objects written, one per site with data.

    Raises
    ------
        ValueError
            If ``param`` or ``statistic`` is not recognised.
    """
    param_code = _param_code(param)
    stat_code = _stat_code(statistic)
    site_map = _resolve_sites(site_id)           # {prefixed_id: apart}
    prefixed_ids = list(site_map.keys())

    df = get_daily(prefixed_ids, param=param, sdate=sdate, edate=edate, statistic=statistic)
    if df.empty:
        logging.warning("No daily data returned for the requested sites")
        return []

    site_names = _get_site_names(prefixed_ids)   # {prefixed_id: name}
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
) -> List[DssPathName]:
    """Download daily streamflow and write to a DSS file.

    Shortcut for ``get_daily_to_dss(..., param='flow')``.
    See :func:`get_daily_to_dss` for full documentation.
    """
    return get_daily_to_dss(
        output, site_id, param="flow", sdate=sdate, edate=edate, statistic=statistic,
    )


def get_stage_to_dss(
    output: Union[str, "HecDss.Open"],
    site_id: Union[str, int, List, Dict],
    sdate: DateLike = "1900-01-01",
    edate: Optional[DateLike] = None,
    statistic: str = "mean",
) -> List[DssPathName]:
    """Download daily gage height / stage and write to a DSS file.

    Shortcut for ``get_daily_to_dss(..., param='stage')``.
    See :func:`get_daily_to_dss` for full documentation.
    """
    return get_daily_to_dss(
        output, site_id, param="stage", sdate=sdate, edate=edate, statistic=statistic,
    )

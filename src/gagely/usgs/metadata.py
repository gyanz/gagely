"""Site and time-series metadata from USGS waterdata API."""

from typing import Any, List, Optional, Tuple, Union

import pandas as pd
from dataretrieval import waterdata

from ._core import _param_code, _site_ids

__all__ = ["get_sites", "get_timeseries_metadata"]


def get_sites(
    site_id: Union[str, List[str], None] = None,
    *,
    state: Optional[str] = None,
    huc: Optional[str] = None,
    bbox: Optional[Tuple[float, float, float, float]] = None,
    site_type: str = "stream",
    skip_geometry: bool = True,
    **kwargs: Any,
) -> pd.DataFrame:
    """Return site information from ``waterdata.get_monitoring_locations()``.

    Parameters
    ----------
        site_id: string or list, optional
            USGS site ID(s). Bare IDs (``"08354900"``) or prefixed
            (``"USGS-08354900"``) are both accepted.

        state: string, optional
            Two-letter state abbreviation (e.g. ``"TX"``).

        huc: string, optional
            Hydrologic Unit Code (8 digits, e.g. ``"13060001"``).

        bbox: tuple of 4 floats, optional
            Bounding box ``(min_lon, min_lat, max_lon, max_lat)`` in WGS84.

        site_type: string
            Site type filter. Default ``"stream"``. Pass ``None`` to omit.

        skip_geometry: bool
            When True (default) geometry is excluded from the response.
            Pass ``False`` to include point geometry for each site.

        return_metadata: bool (kwarg)
            When True return ``(DataFrame, BaseMetadata)`` instead of just
            the DataFrame.

    Returns
    -------
        DataFrame with one row per site. Key columns:
        ``monitoring_location_id``, ``monitoring_location_name``,
        ``state_name``, ``hydrologic_unit_code``, ``drainage_area``,
        ``altitude``, ``time_zone_abbreviation``.

    Raises
    ------
        ValueError
            If no filter argument is provided.
    """
    return_metadata: bool = kwargs.pop("return_metadata", False)

    kw: dict = {}
    if site_id is not None:
        kw["monitoring_location_id"] = _site_ids(site_id)
    if state is not None:
        kw["state_name"] = [state.upper()]
    if huc is not None:
        kw["hydrologic_unit_code"] = [huc]
    if bbox is not None:
        kw["bbox"] = list(bbox)
    if site_type is not None:
        kw["site_type"] = [site_type]

    if not kw:
        raise ValueError(
            "At least one filter argument (site_id, state, huc, bbox) is required."
        )

    kw["skip_geometry"] = skip_geometry
    df, md = waterdata.get_monitoring_locations(**kw)

    if return_metadata:
        return df, md
    return df


def get_timeseries_metadata(
    site_id: Union[str, List[str]],
    param: Optional[str] = None,
    *,
    skip_geometry: bool = True,
    **kwargs: Any,
) -> pd.DataFrame:
    """Return time-series metadata from ``waterdata.get_time_series_metadata()``.

    Parameters
    ----------
        site_id: string or list
            USGS site ID(s).

        param: string, optional
            Sensor type alias (e.g. ``"flow"``, ``"stage"``) or raw 5-digit
            parameter code. When omitted all parameters are returned.

        skip_geometry: bool
            When True (default) geometry is excluded from the response.
            Pass ``False`` to include point geometry for each time series.

        return_metadata: bool (kwarg)
            When True return ``(DataFrame, BaseMetadata)`` instead of just
            the DataFrame.

    Returns
    -------
        DataFrame with one row per time series. Key columns:
        ``time_series_id``, ``monitoring_location_id``, ``parameter_code``,
        ``parameter_name``, ``statistic_id``, ``unit_of_measure``,
        ``begin``, ``end``.
    """
    return_metadata: bool = kwargs.pop("return_metadata", False)

    kw: dict = {"monitoring_location_id": _site_ids(site_id)}
    if param is not None:
        kw["parameter_code"] = _param_code(param)
    kw["skip_geometry"] = skip_geometry

    df, md = waterdata.get_time_series_metadata(**kw)

    if return_metadata:
        return df, md
    return df

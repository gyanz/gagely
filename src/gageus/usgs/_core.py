"""Shared helpers for the gageus.usgs package."""

import logging
import os
from contextlib import nullcontext
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple, Union

import pandas as pd
from pydsstools.core import DssPathName, HecTime, UNDEFINED
from pydsstools.heclib.dss import HecDss

__all__: List[str] = []

_USGS_PAT_ENV = "API_USGS_PAT"


def configure_usgs(api_key: str) -> None:
    """Set the USGS Personal Access Token used by all data requests.

    Stores the key in the ``API_USGS_PAT`` environment variable, which
    ``dataretrieval`` reads automatically on each request.

    Parameters
    ----------
        api_key: string
            Personal Access Token obtained from
            https://api.waterdata.usgs.gov/

    Usage
    -----
        >>> from gageus.usgs import configure_usgs
        >>> configure_usgs("your_api_key_here")
    """
    os.environ[_USGS_PAT_ENV] = api_key


# ---------------------------------------------------------------------------
# Parameter and statistic code tables
# ---------------------------------------------------------------------------

PARAM_CODES: Dict[str, str] = {
    "flow":        "00060",
    "stage":       "00065",
    "temp":        "00010",
    "turbidity":   "63680",
    "do":          "00300",
    "ph":          "00400",
    "conductance": "00095",
    "sediment":    "80154",
}

STAT_CODES: Dict[str, str] = {
    "mean":   "00003",
    "max":    "00001",
    "min":    "00002",
    "median": "00008",
}

# DSS C-part label for each parameter code
_PARAM_LABELS: Dict[str, str] = {
    "00060": "FLOW",
    "00065": "STAGE",
    "00010": "TEMP-WATER",
    "63680": "TURBIDITY",
    "00300": "DO",
    "00400": "PH",
    "00095": "CONDUCTANCE",
    "80154": "SEDIMENT",
}

# DSS data_type for each statistic code
_STAT_DATA_TYPE: Dict[str, str] = {
    "00003": "PER-AVE",  # mean
    "00001": "INST",     # max
    "00002": "INST",     # min
    "00008": "INST",     # median
}

DateLike = Union[str, datetime, HecTime]

# ---------------------------------------------------------------------------
# Site-ID normalisation
# ---------------------------------------------------------------------------

def _site_ids(site: Union[str, List[str]]) -> List[str]:
    """Return site IDs with USGS- prefix as required by dataretrieval."""
    if isinstance(site, str):
        site = [site]
    return [s if s.upper().startswith("USGS-") else f"USGS-{s}" for s in site]


def _bare_id(site_id: str) -> str:
    """Strip USGS- prefix."""
    return site_id[5:] if site_id.upper().startswith("USGS-") else site_id


def _resolve_sites(
    site: Union[str, int, List, Dict],
) -> Dict[str, str]:
    """Return {prefixed_site_id: apart_label} for any site_id form.

    str/int/list → apart_label is "".
    dict → keys become apart_labels, values are the site IDs.
    """
    if isinstance(site, (str, int)):
        ids = _site_ids([str(site)])
        return {ids[0]: ""}
    if isinstance(site, dict):
        result: Dict[str, str] = {}
        for label, raw in site.items():
            prefixed = _site_ids([str(raw)])[0]
            result[prefixed] = label
        return result
    if isinstance(site, (list, tuple)):
        ids = _site_ids([str(s) for s in site])
        return {sid: "" for sid in ids}
    raise ValueError(
        "site_id must be str, int, list, or dict, got %r" % type(site).__name__
    )

# ---------------------------------------------------------------------------
# Param / statistic resolution
# ---------------------------------------------------------------------------

def _param_code(param: str) -> str:
    """Resolve alias or pass through a raw 5-digit code."""
    if param in PARAM_CODES.values():
        return param
    code = PARAM_CODES.get(param.lower())
    if code is None:
        raise ValueError(
            "param must be one of %s or a 5-digit code, got %r"
            % (list(PARAM_CODES), param)
        )
    return code


def _stat_code(statistic: str) -> str:
    """Resolve alias or pass through a raw 5-digit code."""
    if statistic in STAT_CODES.values():
        return statistic
    code = STAT_CODES.get(statistic.lower())
    if code is None:
        raise ValueError(
            "statistic must be one of %s or a 5-digit code, got %r"
            % (list(STAT_CODES), statistic)
        )
    return code

# ---------------------------------------------------------------------------
# Date helpers
# ---------------------------------------------------------------------------

def _norm_date(d: Optional[DateLike], default: Optional[str] = None) -> Optional[str]:
    """Convert date to ISO date string; return default when d is falsy."""
    if not d:
        return default
    if isinstance(d, HecTime):
        d = d.python_datetime
    if isinstance(d, datetime):
        return d.strftime("%Y-%m-%d")
    return str(d)


def _time_param(sdate: Optional[str], edate: Optional[str]) -> Optional[str]:
    """Build the ISO 8601 interval string for the waterdata ``time`` parameter."""
    if sdate and edate:
        return f"{sdate}T00:00:00Z/{edate}T23:59:59Z"
    if sdate:
        return f"{sdate}T00:00:00Z/.."
    if edate:
        return f"../{edate}T23:59:59Z"
    return None

# ---------------------------------------------------------------------------
# DSS helpers
# ---------------------------------------------------------------------------

def _cpart(param_code: str) -> str:
    return _PARAM_LABELS.get(param_code, param_code)


def _data_type(stat_code: str) -> str:
    return _STAT_DATA_TYPE.get(stat_code, "INST")


def _open_dss(output: Union[str, "HecDss.Open"]):
    """Return a context manager for the DSS output file."""
    if isinstance(output, HecDss.Open):
        return nullcontext(output)
    s = str(output)
    if not s.lower().endswith(".dss"):
        s += ".dss"
    return HecDss.Open(s, mode="rw")


def _write_df_to_dss(
    fidout: "HecDss.Open",
    df: pd.DataFrame,
    site_id: str,
    param_code: str,
    stat_code: str,
    apart: str = "",
    site_name: str = "",
    interval: str = "1DAY",
) -> Optional[DssPathName]:
    """Write one site's rows from a waterdata DataFrame to a DSS path.

    Returns the DssPathName written, or None if the site had no data.
    """
    site_df = df[df["monitoring_location_id"] == site_id].copy()
    if site_df.empty:
        logging.warning("No data in DataFrame for site %s", site_id)
        return None

    # Strip UTC timezone so pydsstools receives naive datetimes
    t = site_df["time"]
    if t.dt.tz is not None:
        t = t.dt.tz_localize(None)
    times = t.dt.to_pydatetime().tolist()

    values = site_df["value"].fillna(UNDEFINED).tolist()
    unit = (
        site_df["unit_of_measure"].iloc[0]
        if "unit_of_measure" in site_df.columns
        else ""
    )

    bpart = site_name or _bare_id(site_id)
    pathname = DssPathName(
        "/%s/%s/%s/%s/%s/%s/"
        % (apart, bpart, _cpart(param_code), "", interval, "USGS " + _bare_id(site_id))
    )

    fidout.del_path(pathname)
    fidout.put_ts(
        pathname,
        values=values,
        times=times,
        data_units=unit,
        data_type=_data_type(stat_code),
    )
    logging.debug("wrote %d values to %s", len(values), pathname)
    return pathname

# ---------------------------------------------------------------------------
# Site name lookup
# ---------------------------------------------------------------------------

def _get_site_names(prefixed_ids: List[str]) -> Dict[str, str]:
    """Return {prefixed_id: monitoring_location_name} for the given sites."""
    try:
        from dataretrieval import waterdata
        df, _ = waterdata.get_monitoring_locations(
            monitoring_location_id=prefixed_ids,
            skip_geometry=True,
        )
        return {
            row["monitoring_location_id"]: row.get("monitoring_location_name", "")
            for _, row in df.iterrows()
        }
    except Exception as exc:
        logging.warning("Could not fetch site names: %s", exc)
        return {}

# ---------------------------------------------------------------------------
# Chunked fetch for continuous data (3-year API limit)
# ---------------------------------------------------------------------------

_CHUNK_DAYS = 365 * 3


def _fetch_chunked(
    fn,
    site_ids: List[str],
    param_code: str,
    stat_code: Optional[str],
    sdate: str,
    edate: str,
    **kw: Any,
) -> pd.DataFrame:
    """Call *fn* in ≤3-year windows and concatenate results.

    Used for ``waterdata.get_continuous`` which caps requests at 3 years.
    """
    start = datetime.strptime(sdate, "%Y-%m-%d")
    end = datetime.strptime(edate, "%Y-%m-%d")
    chunks: List[pd.DataFrame] = []
    window_start = start

    while window_start < end:
        window_end = min(window_start + timedelta(days=_CHUNK_DAYS), end)
        time_param = _time_param(
            window_start.strftime("%Y-%m-%d"),
            window_end.strftime("%Y-%m-%d"),
        )
        call_kw: Dict[str, Any] = dict(kw)
        if stat_code:
            call_kw["statistic_id"] = stat_code
        df, _ = fn(
            monitoring_location_id=site_ids,
            parameter_code=param_code,
            time=time_param,
            **call_kw,
        )
        if not df.empty:
            chunks.append(df)
        window_start = window_end

    if not chunks:
        return pd.DataFrame()
    return pd.concat(chunks).drop_duplicates(subset=["monitoring_location_id", "time"]).reset_index(drop=True)

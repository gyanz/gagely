"""Shared helpers for the gageus.usgs package."""

import logging
import os
from contextlib import nullcontext
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Dict, FrozenSet, List, Optional, Tuple, Union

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
# Kwarg validation framework
# ---------------------------------------------------------------------------

@dataclass
class _KwargSpec:
    """Describes one optional kwarg that callers may pass to a fetch function."""
    types: Tuple[type, ...]
    description: str
    valid_values: Optional[FrozenSet[Any]] = None  # None = open-ended
    list_allowed: bool = False                     # True → str | list[str]
    default: Any = None                            # None → not forwarded unless set


def _validate_extra_kwargs(
    blocked: FrozenSet[str],
    spec: Dict[str, "_KwargSpec"],
    kwargs: Dict[str, Any],
) -> None:
    """Validate *kwargs* against *spec*; raise TypeError on any violation.

    Checks (in order):
    1. Blocked args — controlled by the wrapper, must not be in kwargs.
    2. Unknown args — not in spec and not blocked.
    3. Type — value must be an instance of spec.types (or a list thereof
       when list_allowed is True).
    4. Valid values — when spec.valid_values is set, each scalar (or each
       element of a list) must be a member of that set.
    5. Special range rules — ``limit`` must be > 0; ``bbox`` must have
       exactly 4 numeric elements.
    Skips all checks for values that are None (= "not provided").
    """
    overlap = blocked & kwargs.keys()
    if overlap:
        raise TypeError(
            "These arguments are controlled by the wrapper and cannot be "
            "passed via kwargs: %s" % sorted(overlap)
        )

    unknown = kwargs.keys() - spec.keys() - blocked
    if unknown:
        raise TypeError(
            "Unknown kwargs: %s. Valid extra kwargs are: %s"
            % (sorted(unknown), sorted(spec))
        )

    for name, value in kwargs.items():
        if value is None:
            continue
        s = spec[name]

        # Type check
        allowed_types = (list,) + s.types if s.list_allowed else s.types
        if not isinstance(value, allowed_types):
            raise TypeError(
                "%r must be %s, got %s"
                % (name, s.description, type(value).__name__)
            )

        # Enum check — applies to each element for lists
        if s.valid_values is not None:
            elements = value if isinstance(value, list) else [value]
            bad = [e for e in elements if e not in s.valid_values]
            if bad:
                raise ValueError(
                    "%r got invalid value(s) %s. Must be one of: %s"
                    % (name, bad, sorted(s.valid_values))
                )

        # Special checks
        if name == "limit" and value <= 0:
            raise ValueError("'limit' must be a positive integer, got %d" % value)
        if name == "bbox":
            if len(value) != 4 or not all(isinstance(v, (int, float)) for v in value):
                raise ValueError(
                    "'bbox' must be a list of 4 numeric values "
                    "[min_lon, min_lat, max_lon, max_lat], got %r" % (value,)
                )


def _apply_defaults(
    spec: Dict[str, "_KwargSpec"],
    kwargs: Dict[str, Any],
) -> None:
    """Inject spec defaults for any key not already present in *kwargs*."""
    for name, s in spec.items():
        if name not in kwargs and s.default is not None:
            kwargs[name] = s.default


def _prepare_waterdata_kwargs(
    blocked: FrozenSet[str],
    spec: Dict[str, "_KwargSpec"],
    kwargs: Dict[str, Any],
) -> Tuple[bool, Dict[str, Any]]:
    """Validate, apply defaults, extract return_metadata, strip Nones.

    Returns ``(return_metadata, waterdata_kwargs)``.
    """
    _validate_extra_kwargs(blocked, spec, kwargs)
    _apply_defaults(spec, kwargs)
    return_metadata: bool = kwargs.pop("return_metadata", False)
    waterdata_kw = {k: v for k, v in kwargs.items() if v is not None}
    return return_metadata, waterdata_kw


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


def _infer_interval_seconds(times: pd.Series) -> Optional[int]:
    """Return the modal sampling interval in seconds across all of *times*.

    Computes consecutive diffs over the full sorted series and returns the
    most common diff in seconds. Logs a warning if more than one unique
    diff is found (USGS data can have gaps; the modal interval is what we
    densify against in :func:`_densify_site_df`).

    Returns ``None`` if fewer than 2 samples are available.
    """
    if len(times) < 2:
        return None
    diffs = times.sort_values().diff().dropna()
    if diffs.empty:
        return None
    counts = diffs.value_counts()
    modal_diff = counts.index[0]
    modal_seconds = int(modal_diff.total_seconds())
    if len(counts) > 1:
        anomalies = [
            (int(d.total_seconds()), int(c))
            for d, c in counts.iloc[1:4].items()
        ]
        logging.warning(
            "Non-uniform intervals: modal=%ds (%d/%d rows); top anomalies %s",
            modal_seconds, int(counts.iloc[0]), int(counts.sum()), anomalies,
        )
    return modal_seconds


def _infer_interval_epart(times: pd.Series) -> Optional[str]:
    """Return the DSS E-part for the modal interval in *times*, or ``None``."""
    seconds = _infer_interval_seconds(times)
    if seconds is None:
        return None
    return DssPathName.interval_to_epart(seconds)


def _densify_site_df(
    site_df: pd.DataFrame,
    interval_seconds: int,
    site_id: str,
) -> pd.DataFrame:
    """Reindex one site's rows onto a regular ``interval_seconds`` grid.

    Bridges gaps between ``site_df["time"].min()`` and ``.max()`` by
    inserting rows at every missing slot. The new rows carry
    ``monitoring_location_id == site_id`` (so downstream filters still
    match) and a forward-filled ``unit_of_measure``; ``value`` and
    ``approval_status`` stay NaN — ``_write_df_to_dss`` stamps the value
    with ``UNDEFINED`` on write.

    The grid is bounded by the data's own extent, not the user-requested
    sdate/edate; only internal gaps are filled, not the requested window.
    """
    df = site_df.sort_values("time").drop_duplicates(subset="time", keep="first")

    # Fast path: every consecutive diff already matches the interval → no gaps,
    # no reindex needed.
    diffs = df["time"].diff().dropna()
    if (diffs == pd.Timedelta(seconds=interval_seconds)).all():
        return df

    target = pd.date_range(
        start=df["time"].min(), end=df["time"].max(), freq=f"{interval_seconds}s"
    )
    densified = (
        df.set_index("time").reindex(target).rename_axis("time").reset_index()
    )
    densified["monitoring_location_id"] = site_id
    if "unit_of_measure" in densified.columns:
        densified["unit_of_measure"] = densified["unit_of_measure"].ffill().bfill()
    n_filled = len(densified) - len(df)
    if n_filled > 0:
        logging.debug(
            "Site %s: filled %d / %d slots with no-data",
            site_id, n_filled, len(densified),
        )
    return densified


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

    if not pd.api.types.is_datetime64_any_dtype(site_df["time"]):
        raise TypeError(
            "DSS write requires a typed 'time' column (datetime64), got %s. "
            "Was the data fetched with convert_type=False?"
            % site_df["time"].dtype
        )
    if not pd.api.types.is_numeric_dtype(site_df["value"]):
        raise TypeError(
            "DSS write requires a numeric 'value' column, got %s. "
            "Was the data fetched with convert_type=False?"
            % site_df["value"].dtype
        )

    # pydsstools wants naive datetimes plus a tzid string
    t = site_df["time"]
    if t.dt.tz is None:
        tzid = "UTC"
    else:
        offset = t.iloc[0].utcoffset()
        total_minutes = int(offset.total_seconds() // 60)
        sign = "+" if total_minutes >= 0 else "-"
        hours, minutes = divmod(abs(total_minutes), 60)
        tzid = f"UTC{sign}{hours:02d}:{minutes:02d}"
        t = t.dt.tz_localize(None)
    # TODO: Regular time-series is assumed, which means just the first time is needed. Review this later.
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
        count = len(values),
        values=values,
        start_time=times[0],
        data_units=unit,
        data_type=_data_type(stat_code),
        tzid=tzid,
    )
    logging.debug(
        "wrote %d values (%s → %s) to %s",
        len(values), times[0], times[-1], pathname,
    )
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

import logging
import json
from contextlib import nullcontext
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple, Union
import urllib.request
import urllib.error
from urllib.parse import urlencode

from pydsstools.core import HecTime, DssPathName, UNDEFINED
from pydsstools.heclib.dss import HecDss

__all__ = [
    "fetch_to_dss",
    "fetch_flow_to_dss",
    "fetch_stage_to_dss",
    "fetch_timeseries",
    "fetch_flow_timeseries",
    "fetch_stage_timeseries",
    "USGSRequestError",
]

headers = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; WOW64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/55.0.2883.87 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
}

NWIS_BASE_URL = "https://waterservices.usgs.gov/nwis/dv/"

PARAM_ALLOWED = {"flow": "00060", "stage": "00065"}


class USGSRequestError(Exception):
    """HTTP or transport error while fetching USGS NWIS data."""


def fetch_timeseries(
    site_id: str,
    param: str = "flow",
    sdate: Union[str, datetime, HecTime] = "1700-01-01",
    edate: Optional[Union[str, datetime, HecTime]] = None,
) -> Tuple[List[datetime], List[float], Dict[str, Any]]:
    """Fetch USGS daily-value time-series data and return (times, values, meta).

    Parameters
    ----------
        site_id: string
            USGS gage site ID.

        param: string
            Sensor type to fetch: ``"flow"`` (parameter code 00060) or
            ``"stage"`` (parameter code 00065). Default ``"flow"``.

        sdate: string, datetime, or HecTime
            Start date of the data (default ``"1700-01-01"`` fetches all
            available history).

        edate: string, datetime, or HecTime, optional
            End date of the data; defaults to today when omitted.

    Returns
    -------
        ``(times, values, meta)`` tuple.  ``times`` and ``values`` are empty
        lists and ``meta`` is an empty dict if the response has no data.

        ``meta`` keys:

        * ``"site_name"``  - USGS site name string.
        * ``"unit"``       - unit code string (e.g. ``"ft3/s"``).
        * ``"interval"``   - DSS E-part string: ``"1DAY"`` or ``"1HOUR"``.
        * ``"param_desc"`` - first clause of the variable description.

    Raises
    ------
        ValueError
            If ``param`` is not ``"flow"`` or ``"stage"``.
        USGSRequestError
            On HTTP or transport failure.

    """
    param_code = PARAM_ALLOWED.get(param.lower())
    if param_code is None:
        raise ValueError(
            "param must be one of %s, got %r" % (list(PARAM_ALLOWED), param)
        )

    if isinstance(sdate, HecTime):
        sdate = sdate.python_datetime.strftime("%Y-%m-%d")
    elif isinstance(sdate, datetime):
        sdate = sdate.strftime("%Y-%m-%d")

    if not edate:
        edate = datetime.now().date().strftime("%Y-%m-%d")
    elif isinstance(edate, HecTime):
        edate = edate.python_datetime.strftime("%Y-%m-%d")
    elif isinstance(edate, datetime):
        edate = edate.strftime("%Y-%m-%d")

    url = NWIS_BASE_URL + "?" + urlencode({
        "site": site_id,
        "startDT": sdate,
        "endDT": edate,
        "variable": param_code,
        "format": "json,1.1",
    })
    logging.debug("url=%s", url)

    req = urllib.request.Request(url, None, headers=headers)
    try:
        with urllib.request.urlopen(req) as res:
            jdata = json.loads(res.read())
    except (urllib.error.URLError, OSError) as exc:
        raise USGSRequestError(
            "HTTP error fetching USGS site %s" % site_id
        ) from exc

    ts_list = jdata["value"]["timeSeries"]
    if not ts_list or not ts_list[0]["values"][0]["value"]:
        logging.warning("No data for gage %s", site_id)
        return [], [], {}

    ts_entry = ts_list[0]
    ts = ts_entry["values"][0]["value"]
    site_name = ts_entry["sourceInfo"]["siteName"]
    param_desc = ts_entry["variable"]["variableDescription"].split(",")[0]
    unit = ts_entry["variable"]["unit"]["unitCode"]
    nodata = ts_entry["variable"].get("noDataValue",None)
    logging.debug("param_desc=%s  unit=%s  nodata=%s", param_desc, unit, nodata)

    # Infer interval from first few timestamps
    sample_dates: List[datetime] = []
    for row in ts[:10]:
        sample_dates.append(datetime.fromisoformat(row["dateTime"]))
    diffs = [
        (b - a).total_seconds() / 3600.0
        for a, b in zip(sample_dates, sample_dates[1:])
    ]
    interval = "1HOUR" if diffs and min(diffs) < 24 else "1DAY"
    logging.debug("inferred interval=%s", interval)

    nodata_str = str(nodata) if nodata is not None else None

    times: List[datetime] = []
    values: List[float] = []
    for row in ts:
        if nodata_str is not None and row["value"] == nodata_str:
            v = UNDEFINED
        else:
            try:
                v = float(row["value"])
            except (TypeError, ValueError):
                v = UNDEFINED
        times.append(datetime.fromisoformat(row["dateTime"]))
        values.append(v)

    meta: Dict[str, Any] = {
        "site_name": site_name,
        "unit": unit,
        "interval": interval,
        "param_desc": param_desc,
    }
    return times, values, meta


def fetch_flow_timeseries(
    site_id: str,
    sdate: Union[str, datetime, HecTime] = "1700-01-01",
    edate: Optional[Union[str, datetime, HecTime]] = None,
) -> Tuple[List[datetime], List[float], Dict[str, Any]]:
    """Fetch USGS daily streamflow (parameter 00060) for a single site.

    Thin wrapper around :func:`fetch_timeseries` with ``param="flow"``.
    See that function for full parameter and return documentation.
    """
    return fetch_timeseries(site_id, param="flow", sdate=sdate, edate=edate)


def fetch_stage_timeseries(
    site_id: str,
    sdate: Union[str, datetime, HecTime] = "1700-01-01",
    edate: Optional[Union[str, datetime, HecTime]] = None,
) -> Tuple[List[datetime], List[float], Dict[str, Any]]:
    """Fetch USGS daily gage height / stage (parameter 00065) for a single site.

    Thin wrapper around :func:`fetch_timeseries` with ``param="stage"``.
    See that function for full parameter and return documentation.
    """
    return fetch_timeseries(site_id, param="stage", sdate=sdate, edate=edate)


def fetch_to_dss(
    output: Union[str, HecDss.Open],
    site: Union[str, int, List, Dict],
    param: str = "flow",
    sdate: Union[str, datetime, HecTime] = "1700-01-01",
    edate: Optional[Union[str, datetime, HecTime]] = None,
) -> List[DssPathName]:
    """Copy USGS daily-value flow or stage time-series data to a DSS file.

    Parameters
    ----------
        output: string or HecDss.Open object
            Destination DSS file path or an already-open HecDss object.

        site: string, int, list, or dict
            USGS gage site ID, list of site IDs, or dict mapping
            description → site ID (description becomes APART of the pathname).

        param: string
            Sensor type to fetch: ``"flow"`` (parameter code 00060) or
            ``"stage"`` (parameter code 00065). Default ``"flow"``.

        sdate: string, datetime, or HecTime
            Start date of the data (default ``"1700-01-01"`` fetches all
            available history).

        edate: string, datetime, or HecTime, optional
            End date of the data; defaults to today when omitted.

    Returns
    -------
        List of DssPathName objects written, one per site with data.

    Raises
    ------
        ValueError
            If ``param`` is not ``"flow"`` or ``"stage"``, or ``site`` is
            not a recognized type.
        USGSRequestError
            On HTTP or transport failure.

    Usage
    -----
        >>> fetch_to_dss('output.dss', '08354900', 'flow', '2000-01-01')
        >>> fetch_to_dss('output.dss', {'Rio Grande': '08354900'}, 'flow', '2000-01-01')

    """
    if isinstance(site, (int, str)):
        site_alias: List[str] = [str(site)]
        site_code: List[str] = [str(site)]
    elif isinstance(site, dict):
        site_alias = list(site.keys())
        site_code = list(site.values())
    elif isinstance(site, (list, tuple)):
        site_alias = [str(x) for x in site]
        site_code = [str(x) for x in site]
    else:
        raise ValueError(
            "site must be a string, int, list, or dict, got %r" % type(site).__name__
        )

    if PARAM_ALLOWED.get(param.lower()) is None:
        raise ValueError(
            "param must be one of %s, got %r" % (list(PARAM_ALLOWED), param)
        )

    if isinstance(output, HecDss.Open):
        ctx = nullcontext(output)
    else:
        if not str(output).lower().endswith(".dss"):
            output = str(output) + ".dss"
        ctx = HecDss.Open(output, mode="rw")

    pathnames: List[DssPathName] = []

    with ctx as fidout:
        for alias, siteid in zip(site_alias, site_code):
            times, values, meta = fetch_timeseries(siteid, param, sdate, edate)
            if not times:
                continue

            apart = alias if alias != siteid else ""
            pathname = DssPathName(
                "/%s/%s/%s/%s/%s/%s/"
                % (apart, meta["site_name"], param.upper(), "", meta["interval"], "USGS " + siteid)
            )

            fidout.del_path(pathname)
            fidout.put_ts(
                pathname,
                values=values,
                times=times,
                data_units=meta["unit"],
                data_type="INST",
            )
            pathnames.append(pathname)
            logging.debug("wrote %d values to %s", len(values), pathname)

    return pathnames


def fetch_flow_to_dss(
    output: Union[str, HecDss.Open],
    site: Union[str, int, List, Dict],
    sdate: Union[str, datetime, HecTime] = "1700-01-01",
    edate: Optional[Union[str, datetime, HecTime]] = None,
) -> List[DssPathName]:
    """Copy USGS daily streamflow (parameter 00060) to a DSS file.

    Thin wrapper around :func:`fetch_to_dss` with ``param="flow"``.
    See that function for full parameter and return documentation.
    """
    return fetch_to_dss(output, site, param="flow", sdate=sdate, edate=edate)


def fetch_stage_to_dss(
    output: Union[str, HecDss.Open],
    site: Union[str, int, List, Dict],
    sdate: Union[str, datetime, HecTime] = "1700-01-01",
    edate: Optional[Union[str, datetime, HecTime]] = None,
) -> List[DssPathName]:
    """Copy USGS daily gage height / stage (parameter 00065) to a DSS file.

    Thin wrapper around :func:`fetch_to_dss` with ``param="stage"``.
    See that function for full parameter and return documentation.
    """
    return fetch_to_dss(output, site, param="stage", sdate=sdate, edate=edate)


# Site 07383500 has nodata values at 2020-12-23
if __name__ == "__main__":
    usgs_gages = {
        "First Site": "07383500",
        "Second Site": "12362500",
    }
    fetch_to_dss("dss_out.dss", usgs_gages, "flow", sdate="2020-01-01")

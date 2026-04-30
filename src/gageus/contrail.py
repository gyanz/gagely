import logging
import sys
from contextlib import nullcontext
from datetime import datetime
from typing import Any, Dict, List, Mapping, Optional, Tuple, Union
import urllib.request
import urllib.error
from urllib.parse import urlencode
from xml.etree import ElementTree
import xml.etree.ElementTree as etree
from pydsstools.heclib.dss import HecDss
from pydsstools.core import HecTime

__all__ = ["fetch_to_dss", "fetch_timeseries"]

headers = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; WOW64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/55.0.2883.87 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
}

CONTRAIL_SYSTEM_KEY = None

CONTRAIL_URL = None

CONTRAIL_SENSOR_CLASSES = {
    10: "Rain Increment (in)",
    11: "Rain Accumulation (in)",
    20: "Stage (ft)",
    25: "Flow Volume (cfs)",
    40: "Wind Velocity (mph)",
    44: "Wind Direction (degN)",
    50: "Relative humidity (%)",
    51: "Soil Moisture (%)",
    53: "Barometric Pressure (mBar)",
    84: "Evapotranspiration Rate (mm/hr)",
}

__url_date_format = "%Y-%m-%d %H:%M:%S"

__response_data_tag = "row"

__response_error_tag = "error"

UNDEFINED = -9999.0


def fetch_to_dss(
    output: Union[str, HecDss.Open],
    sensor_class: int,
    sdate: Union[str, datetime, HecTime],
    *,
    edate: Optional[Union[str, datetime, HecTime]] = None,
    site_id: Optional[str] = None,
    or_site_id: Optional[str] = None,
    timezone: str = "UTC",
    apart: str = "",
    bpart: str = "",
    dpart: str = "",
    data_tag: str = __response_data_tag,
    error_tag: str = __response_error_tag,
) -> None:
    """Copy irregular time-series data from Contrail Data Exchange to dss file

    Parameter
    ---------
        output: string or HecDss.Open object
            destination dss file path or object

        sensor_class: integer
            integer value representing type of sensor such as rainfall, stage, flow, soil moisture, etc.

        sdate: string, datetime, or HecTime
            start date of the data

        site_id: string, optional
            local site id of gage. Provide this OR ``or_site_id``, not both.

        or_site_id: string, optional
            OneRain site id of gage. Provide this OR ``site_id``, not both.

        edate: string, datetime, or HecTime, optional
            end date of the data; defaults to today

        apart, bpart, dpart: string, optional
            DSS pathname parts

        timezone: string
            timezone of the requested data

        data_tag, error_tag: string
            XML tags for data rows and server-side errors

    Returns
    -------
        None

    Usage
    -----
        >>> from pydsstools.utils import set_systemkey, fetch_to_dss
        >>> set_systemkey('Valid System Key obtained from OneRain')
        >>> fetch_to_dss(output='dss_out.dss',or_site_id=200,sensor_class=10,sdate='2000-01-01')

    """

    _site_filter(site_id, or_site_id, required=True)

    cpart = " ".join(CONTRAIL_SENSOR_CLASSES[sensor_class].split()[0:-1])
    epart = "IR-MONTH"
    if or_site_id is not None:
        fpart = "OneRain Site ID %s" % or_site_id
    else:
        fpart = "Site ID %s" % site_id
    pathname = "/%s/%s/%s/%s/%s/%s/" % (apart, bpart, cpart, dpart, epart, fpart)

    unit = CONTRAIL_SENSOR_CLASSES[sensor_class].split()[-1][1:-1]
    data_type = "INST"
    if sensor_class == 11:
        data_type = "PER-CUM"

    times, values = fetch_timeseries(
        sensor_class=sensor_class,
        sdate=sdate,
        site_id=site_id,
        or_site_id=or_site_id,
        edate=edate,
        timezone=timezone,
        data_tag=data_tag,
        error_tag=error_tag,
    )
    if not times:
        logging.warning("Empty data retrieved from Contrail")
        return

    if isinstance(output, HecDss.Open):
        ctx = nullcontext(output)
    else:
        if not output.lower().endswith(".dss"):
            output = output + ".dss"
        ctx = HecDss.Open(output, mode="rw")

    with ctx as fidout:
        fidout.del_path(pathname)
        fidout.put_ts(
            pathname,
            values=values,
            times=times,
            data_units=unit,
            data_type=data_type,
            tzid=timezone,
        )


def fetch_timeseries(
    sensor_class: int,
    sdate: Optional[Union[str, datetime, HecTime]] = None,
    *,
    edate: Optional[Union[str, datetime, HecTime]] = None,
    site_id: Optional[str] = None,
    or_site_id: Optional[str] = None,
    timezone: str = "UTC",
    data_tag: str = __response_data_tag,
    error_tag: str = __response_error_tag,
) -> Tuple[List[datetime], List[float]]:
    """
    Parameter
    ---------
        sensor_class: integer
            integer value representing type of sensor such as rainfall, stage, flow, soil moisture, etc.

        sdate: string, datetime, or HecTime, optional
            start date of the data; when None, both sdate and edate are
            omitted from the request

        site_id: string, optional
            local site id of gage. Provide this OR ``or_site_id``, not both.

        or_site_id: string, optional
            OneRain site id of gage. Provide this OR ``site_id``, not both.

        edate: string, datetime, or HecTime, optional
            end date of the data; ignored when sdate is None

        timezone: string
            timezone of the returned data

        data_tag: string
            XML tag containing each data row

        error_tag: string
            XML tag containing server-side errors

    Returns
    -------
        (times, values) tuple. Empty lists if the response has no data rows.

        Requesting with OneRain Contrail IDs (``or_site_id``) returns only
        OneRain Contrail IDs. Requesting with aliases (``site_id``) returns
        both OneRain Contrail IDs and Alias IDs. Requests with OneRain
        Contrail IDs are more efficient because no extra database table joins
        are necessary to find the data via the Alias IDs.

    Raises
    ------
        ContrailServerException
            On sensor lookup failure, HTTP/transport error, malformed XML,
            or a server-reported error in the response.

    Notes
    -----
        Row format varies by site ID form used in the request:

        ``or_site_id`` + ``or_sensor_id`` (7 fields)::

            [0] or_site_id   [1] or_sensor_id   [2] report_time
            [3] obs_time     [4] value          [5] secondary    [6] status

        ``site_id`` + ``sensor_id`` (11 fields, 3 local-ID columns prepended)::

            [0] site_id      [1] sensor_id      [2] or_site_id   [3] or_sensor_id
            [4] sensor_class [5] report_time    [6] obs_time     [7] value        [8] secondary    [9] status    [10] unit

    """
    sdate_ht = HecTime(sdate) if sdate is not None else None
    edate_ht = HecTime(edate) if sdate is not None and edate is not None else None

    _site_filter(site_id, or_site_id, required=True)
    sensor_id=get_sensor_id(
        sensor_class=sensor_class,
        site_id=site_id,
        or_site_id=or_site_id,
        or_id=or_site_id is not None,
    )
    logging.info(f"sensor_id={sensor_id} for sensor_class={sensor_class}")
    url = _build_sensor_data_url(
        sensor_id=sensor_id,
        site_id=site_id,
        or_site_id=or_site_id,
        sdate=sdate_ht,
        edate=edate_ht,
        timezone=timezone,
    )

    xml_content = _fetch_contrail_bytes(url)

    try:
        root = etree.fromstring(xml_content)
    except etree.ParseError as exc:
        raise ContrailServerException(
            "Invalid XML from Contrail", [str(exc)]
        ) from exc

    errors = [err.text for err in root.iter(error_tag) if err.text]
    if errors:
        raise ContrailServerException("Error with Contrail Data Retrieval", errors)

    field_offset = 3 if site_id is not None else 0
    times: List[datetime] = []
    values: List[float] = []
    for row in root.iter(data_tag):
        fields = row.text.strip().split(",")
        try:
            date_time = datetime.strptime(fields[3 + field_offset], __url_date_format)
        except (IndexError, ValueError):
            logging.debug("Skipping malformed row: %r", row.text)
            continue
        try:
            value = float(fields[4 + field_offset])
        except (IndexError, ValueError):
            value = UNDEFINED
        times.append(date_time)
        values.append(value)

    logging.debug("times=%r, values=%r", times, values)
    return times, values

def get_sensor_id(
    sensor_class: int,
    *,
    site_id: Optional[str] = None,
    or_site_id: Optional[str] = None,
    or_id: bool = True,
    timeout: float = 30.0,
) -> str:
    """Look up the sensor id for a given site / sensor class.

    Parameters
    ----------
        sensor_class: integer
            Sensor class to look up (e.g. 10 for rain increment).

        site_id, or_site_id: optional
            Provide exactly one to identify the site.

        or_id: bool
            If True (default), return the OneRain sensor id
            (``or_sensor_id``). If False, return the local sensor id
            (``sensor_id``).

        timeout: float
            HTTP timeout in seconds.

    Raises
    ------
        ContrailServerException
            If no sensor metadata matches, or the requested id field is
            absent from the response.
    """
    _site_filter(site_id, or_site_id, required=True)

    metadata = get_sensor_metadata(
        site_id=site_id,
        or_site_id=or_site_id,
        sensor_class=sensor_class,
        timeout=timeout,
    )

    if not metadata:
        raise ContrailServerException(
            "No sensor metadata found",
            ["site_id=%s, or_site_id=%s, class=%s" % (site_id, or_site_id, sensor_class)],
        )

    field = "or_sensor_id" if or_id else "sensor_id"
    value = metadata[0].get(field)
    if not value:
        raise ContrailServerException(
            "No %s in sensor metadata" % field,
            [str(metadata[0])],
        )
    return value


def get_sensor_info(
    sensor_class: int,
    *,
    site_id: Optional[str] = None,
    or_site_id: Optional[str] = None,
    timeout: float = 30.0,
) -> Dict[str, Optional[str]]:
    """Look up a single sensor and return its full metadata as a dict.

    Unlike :func:`get_sensor_metadata`, which accepts all filters as optional
    and returns a list of zero or more matches, this function requires both a
    site identifier and a sensor class, guarantees exactly one result, and
    raises :exc:`ContrailServerException` if no matching sensor is found.
    Use :func:`get_sensor_metadata` when you need to browse or filter across
    multiple sensors; use this function when you know exactly which sensor you
    want and need its complete metadata record.

    Parameters
    ----------
        sensor_class: integer
            Sensor class to look up (e.g. 10 for rain increment).

        site_id, or_site_id:
            Provide exactly one to identify the site.

        timeout: float
            HTTP timeout in seconds.

    Returns
    -------
        dict mapping metadata field names to values for the matched sensor
        (e.g. ``or_sensor_id``, ``sensor_id``, ``sensor_class``, ``units``).

    Raises
    ------
        ContrailServerException
            If no sensor matches the given site and class.
    """
    _site_filter(site_id, or_site_id, required=True)

    metadata = get_sensor_metadata(
        site_id=site_id,
        or_site_id=or_site_id,
        sensor_class=sensor_class,
        timeout=timeout,
    )

    if not metadata:
        raise ContrailServerException(
            "No sensor metadata found",
            ["site_id=%s, or_site_id=%s, class=%s" % (site_id, or_site_id, sensor_class)],
        )

    return metadata[0]


def get_sensor_metadata(
    *,
    site_id: Optional[str] = None,
    or_site_id: Optional[str] = None,
    sensor_class: Optional[int] = None,
    timeout: float = 30.0,
) -> List[Dict[str, Optional[str]]]:
    """Call Contrail GetSensorMetaData and return the parsed response.

    Parameters
    ----------
        site_id: optional
            Local site id to filter on. Provide this OR ``or_site_id``, not both.

        or_site_id: optional
            OneRain site id to filter on. Provide this OR ``site_id``, not both.

        sensor_class: optional
            Sensor class to filter on. Omit to query across all classes.
            If ``sensor_class`` is provided, exactly one of ``site_id`` or
            ``or_site_id`` must also be provided.

        If all three are None, returns metadata for every sensor accessible
        under the configured URL/system key.

    Returns
    -------
        list of dicts, one per <row> in the XML response. Each row dict
        maps child-element tag → text. Rows with only text content (no
        child elements) are returned as {"_text": <text>} so the caller
        can decide how to split them.
    """
    extra_params: Dict[str, Any] = dict(
        _site_filter(site_id, or_site_id, required=sensor_class is not None)
    )
    if sensor_class is not None:
        extra_params["class"] = sensor_class

    xml_content = _fetch_metadata_bytes(
        "GetSensorMetaData",
        extra_params,
        timeout=timeout,
    )
    return _parse_metadata_rows(xml_content, "GetSensorMetaData")


def get_site_metadata(
    *,
    site_id: Optional[str] = None,
    or_site_id: Optional[str] = None,
    timeout: float = 30.0,
) -> List[Dict[str, Optional[str]]]:
    """Call Contrail GetSiteMetaData and return the parsed response.

    Parameters
    ----------
        site_id: optional
            Local site id to filter on. Provide this OR ``or_site_id``, not both.

        or_site_id: optional
            OneRain site id to filter on. Provide this OR ``site_id``, not both.

        If both are None, returns metadata for every site accessible
        under the configured URL/system key.

    Returns
    -------
        list of dicts, one per <row> in the XML response. Each row dict
        maps child-element tag → text. Rows with only text content (no
        child elements) are returned as {"_text": <text>} so the caller
        can decide how to split them.
    """
    extra_params: Dict[str, Any] = dict(_site_filter(site_id, or_site_id))

    xml_content = _fetch_metadata_bytes(
        "GetSiteMetaData",
        extra_params,
        timeout=timeout,
    )
    return _parse_metadata_rows(xml_content, "GetSiteMetaData")


def configure_contrail(url="",system_key=""):
    global CONTRAIL_URL
    global CONTRAIL_SYSTEM_KEY
    CONTRAIL_URL = url 
    CONTRAIL_SYSTEM_KEY = system_key

class ContrailServerException(Exception):
    def __init__(self, value, msg):
        self.value = value
        self.msg = msg

    def __str__(self):
        return "\n".join(self.msg)


def _parse_metadata_rows(
    xml_content: bytes,
    method: str,
) -> List[Dict[str, Optional[str]]]:
    try:
        root = etree.fromstring(xml_content)
    except etree.ParseError as exc:
        raise ContrailServerException(
            "Invalid XML from Contrail method %s" % method, [str(exc)]
        ) from exc

    errors = [err.text for err in root.iter(__response_error_tag) if err.text]
    if errors:
        raise ContrailServerException(
            "Error from Contrail method %s" % method, errors
        )

    rows: List[Dict[str, Optional[str]]] = []
    for row in root.iter(__response_data_tag):
        children = list(row)
        if children:
            rows.append({child.tag: child.text for child in children})
        elif row.text:
            rows.append({"_text": row.text.strip()})
    return rows


def _fetch_metadata_bytes(
    method: str,
    extra_params: Mapping[str, Any],
    timeout: float = 30.0,
) -> bytes:
    params = {"method": method, "system_key": CONTRAIL_SYSTEM_KEY}
    params.update(extra_params)
    url = "%s/DataAPI?%s" % (CONTRAIL_URL, urlencode(params))
    logging.info(f"Metadata Method URL = {url}")
    req = urllib.request.Request(url, None, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as res:
            return res.read()
    except (urllib.error.URLError, OSError) as exc:
        raise ContrailServerException(
            "Error calling Contrail method %s" % method, [str(exc)]
        ) from exc


def _build_sensor_data_url(
    sensor_id: str,
    site_id: Optional[str],
    or_site_id: Optional[str],
    sdate: Optional[HecTime] = None,
    edate: Optional[HecTime] = None,
    timezone: str = "UTC",
) -> str:
    site_param = dict(_site_filter(site_id, or_site_id, required=True))
    params: Dict[str, Any] = {
        "method": "GetSensorData",
        "tz": timezone,
        "system_key": CONTRAIL_SYSTEM_KEY,
        "concise": "true",
    }
    params.update(site_param)
    if site_id is not None:
        params["sensor_id"] = sensor_id
    else:
        params["or_sensor_id"] = sensor_id
    if sdate is not None:
        params["data_start"] = sdate.datetime().strftime(__url_date_format)
    if edate is not None:
        params["data_end"] = edate.datetime().strftime(__url_date_format)
    url =  "%s/DataAPI?%s" % (CONTRAIL_URL, urlencode(params))
    logging.info(f"GetSensorData Method URL = {url}")
    return url


def _fetch_contrail_bytes(url: str, timeout: float = 30.0) -> bytes:
    req = urllib.request.Request(url, None, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as res:
            return res.read()
    except (urllib.error.URLError, OSError) as exc:
        raise ContrailServerException(
            "Contrail HTTP request failed", [str(exc)]
        ) from exc


def _site_filter(
    site_id: Optional[str],
    or_site_id: Optional[str],
    required: bool = False,
) -> Dict[str, str]:
    """Return the API param dict for whichever site identifier was supplied.

    Raises ValueError if both are provided, or if ``required`` and neither is.
    """
    if site_id is not None and or_site_id is not None:
        raise ValueError("Provide site_id or or_site_id, not both")
    if site_id is not None:
        return {"site_id": site_id}
    if or_site_id is not None:
        return {"or_site_id": or_site_id}
    if required:
        raise ValueError("site_id or or_site_id is required")
    return {}

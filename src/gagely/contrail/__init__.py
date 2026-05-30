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
from pydsstools.core import HecTime, DssPathName, LocationInfo

import pandas as pd
from gagely._dss_utils import _infer_interval_seconds, _densify_timeseries, _FILL_PROFILES
from .gage_lookup import resolve_gages, validate_gages, GageResolutionError

__all__ = [
    "fetch_to_dss",
    "fetch_timeseries",
    "get_site_metadata",
    "get_sensor_metadata",
    "ContrailServerException",
    "ContrailHttpError",
    "ContrailResponseError",
    "NoSensorMetadata",
    "MissingMetadataField",
    "resolve_gages",
    "validate_gages",
    "GageResolutionError",
]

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
    apart: Optional[str] = None,
    bpart: Optional[str] = None,
    cpart: Optional[str] = None,
    dpart: Optional[str] = None,
    epart: Optional[str] = None,
    fpart: Optional[str] = None,
    dss_version: Optional[int] = None,
    location: Optional[LocationInfo] = None,
    regular: bool = False,
    fill_profile: str = "undefined",
    data_tag: str = __response_data_tag,
    error_tag: str = __response_error_tag,
) -> "DssPathName":
    """Copy irregular time-series data from Contrail Data Exchange to a DSS file.

    Parameters
    ----------
        output: string or HecDss.Open object
            Destination DSS file path or an already-open HecDss object.

        sensor_class: integer
            Integer value representing the type of sensor (e.g. 10 = rain
            increment, 20 = stage, 25 = flow). See ``CONTRAIL_SENSOR_CLASSES``.

        sdate: string, datetime, or HecTime
            Start date of the data.

        site_id: string, optional
            Local site id of gage. Provide this OR ``or_site_id``, not both.

        or_site_id: string, optional
            OneRain site id of gage. Provide this OR ``site_id``, not both.

        edate: string, datetime, or HecTime, optional
            End date of the data; defaults to current time when omitted.

        apart, bpart, cpart, dpart, epart, fpart: string, optional
            DSS pathname parts. Defaults: apart = site location name,
            bpart = site id, cpart = sensor type name, epart = inferred from
            data interval when ``regular=True``, otherwise ``IR-MONTH``,
            fpart = ``Contrail Data``. A caller-supplied ``epart`` always wins.

        regular: bool, default False
            When ``True``, infer the modal sampling interval from the fetched
            timestamps and use it to set ``epart`` (e.g. ``"15MIN"``),
            overriding any caller-supplied value. Internal time gaps are filled
            according to ``fill_profile`` and the record is written as a
            regular time-series (``start_time`` API). Falls back to
            ``IR-MONTH`` with a warning when the interval cannot be inferred
            (fewer than 2 samples).

        fill_profile: str, default ``"undefined"``
            How gap slots are filled when ``regular=True``. One of
            ``"undefined"`` (stamp UNDEFINED / -9999.0), ``"ffill"``
            (forward-fill), ``"bfill"`` (backward-fill), or
            ``"interpolate"`` (linear). Ignored when ``regular=False``.

        timezone: string
            Timezone of the requested data (default ``UTC``).

        data_tag, error_tag: string
            XML tags for data rows and server-side errors.

    Returns
    -------
        DssPathName written to, or ``None`` if no data was retrieved.

    Usage
    -----
        >>> contrail.configure_contrail(url='https://contrail.example.com', system_key='<key>')
        >>> contrail.fetch_to_dss('output.dss', sensor_class=10, sdate='2024-01-01', or_site_id='200')

    """

    sensor_class = int(sensor_class)
    site_param = _site_filter(site_id, or_site_id, required=True)

    if apart is None:
        apart = ""
        site_meta = get_site_metadata(**site_param)
        if site_meta:
            apart = site_meta[0].get("location","")
        if not apart:
            logging.warning("Location information used as APART of pathname is not available")

    if bpart is None:
        bpart = str(list(site_param.values())[0])
        logging.debug(f"{list(site_param.keys())[0]} is used as BPART of pathname")

    if cpart is None:
        cpart = " ".join(CONTRAIL_SENSOR_CLASSES[sensor_class].split()[0:-1])

    if fpart is None:
        fpart = "Contrail Data"

    unit = (CONTRAIL_SENSOR_CLASSES[sensor_class].split()[-1][1:-1]).upper()

    if sensor_class in (10, 11):
        data_type = "PER-CUM"
    else:
        data_type = "INST-VAL"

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

    times = [t.replace(second=0) for t in times]

    if fill_profile not in _FILL_PROFILES:
        raise ValueError(f"fill_profile must be one of {_FILL_PROFILES!r}, got {fill_profile!r}")

    if regular:
        interval_seconds = _infer_interval_seconds(pd.Series(times))
        if interval_seconds is None:
            logging.warning(
                "Could not infer regular interval (too few samples); "
                "falling back to IR-MONTH"
            )
        else:
            epart = DssPathName.interval_to_epart(interval_seconds)
            times, values = _densify_timeseries(times, values, interval_seconds, fill_profile)
    if epart is None:
        epart = "IR-MONTH"

    pathname = DssPathName("/%s/%s/%s/%s/%s/%s/" % (apart, bpart, cpart, "", epart, fpart))

    if isinstance(output, HecDss.Open):
        ctx = nullcontext(output)
    else:
        if not output.lower().endswith(".dss"):
            output = output + ".dss"
        ctx = HecDss.Open(output, mode="rw", version=dss_version)

    with ctx as fidout:
        fidout.del_path(pathname)
        if regular and epart != "IR-MONTH":
            fidout.put_ts(
                pathname,
                location,
                values=values,
                start_time=times[0],
                data_units=unit,
                data_type=data_type,
                tzid=timezone,
            )
        else:
            fidout.put_ts(
                pathname,
                location,
                values=values,
                times=times,
                data_units=unit,
                data_type=data_type,
                tzid=timezone,
            )
    return pathname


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
    """Fetch irregular time-series data from Contrail and return (times, values).

    Parameters
    ----------
        sensor_class: integer
            Integer value representing the type of sensor (e.g. 10 = rain
            increment, 20 = stage, 25 = flow). See ``CONTRAIL_SENSOR_CLASSES``.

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
    sensor_class = int(sensor_class)
    sdate_ht = HecTime(sdate) if sdate is not None else None
    edate_ht = HecTime(edate) if sdate is not None and edate is not None else None

    _site_filter(site_id, or_site_id, required=True)
    sensor_id=get_sensor_id(
        sensor_class=sensor_class,
        site_id=site_id,
        or_site_id=or_site_id,
        or_id=or_site_id is not None,
    )
    logging.debug(f"sensor_id={sensor_id} for sensor_class={sensor_class}")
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
        raise ContrailResponseError(
            "Invalid XML from Contrail", [str(exc)]
        ) from exc

    errors = [err.text for err in root.iter(error_tag) if err.text]
    if errors:
        raise ContrailResponseError("Error with Contrail Data Retrieval", errors)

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
        raise NoSensorMetadata(
            "No sensor metadata found",
            ["site_id=%s, or_site_id=%s, class=%s" % (site_id, or_site_id, sensor_class)],
        )

    field = "or_sensor_id" if or_id else "sensor_id"
    value = metadata[0].get(field)
    if not value:
        raise MissingMetadataField(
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
        raise NoSensorMetadata(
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


def configure_contrail(url="", system_key=""):
    """Set the Contrail base URL and system key used by all fetch functions.

    Must be called once before any data or metadata requests.

    Parameters
    ----------
        url: string
            Base URL of the Contrail server (e.g. ``https://contrail.example.com``).

        system_key: string
            System key issued by OneRain for authentication.
    """
    global CONTRAIL_URL
    global CONTRAIL_SYSTEM_KEY
    CONTRAIL_URL = url
    CONTRAIL_SYSTEM_KEY = system_key

class ContrailServerException(Exception):
    """Base class for Contrail failures.

    Subclassed below for specific failure modes so callers can catch
    individual cases (``except NoSensorMetadata`` to skip a gage,
    ``except ContrailHttpError`` to abort the run, etc.) while still
    being able to catch every Contrail failure with this base class.

    Attributes
    ----------
    value : str
        Short description of what went wrong.
    msg : list[str]
        Zero or more detail strings (request params, server errors,
        offending XML, etc.).
    """

    def __init__(self, value, msg=None):
        self.value = value
        self.msg = list(msg) if msg else []
        super().__init__(self._format())

    def _format(self) -> str:
        if not self.msg:
            return self.value
        return "%s: %s" % (self.value, " | ".join(self.msg))

    def __str__(self) -> str:
        return self._format()

    def __repr__(self) -> str:
        return "%s(%r, %r)" % (self.__class__.__name__, self.value, self.msg)


class ContrailHttpError(ContrailServerException):
    """Network / transport failure while calling a Contrail endpoint."""


class ContrailResponseError(ContrailServerException):
    """Contrail returned malformed XML or an ``<error>`` tag."""


class NoSensorMetadata(ContrailServerException):
    """No sensor metadata matched the given site / sensor_class filter."""


class MissingMetadataField(ContrailServerException):
    """A required field is absent from a sensor metadata record."""


def _parse_metadata_rows(
    xml_content: bytes,
    method: str,
) -> List[Dict[str, Optional[str]]]:
    try:
        root = etree.fromstring(xml_content)
    except etree.ParseError as exc:
        raise ContrailResponseError(
            "Invalid XML from Contrail method %s" % method, [str(exc)]
        ) from exc

    errors = [err.text for err in root.iter(__response_error_tag) if err.text]
    if errors:
        raise ContrailResponseError(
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
    logging.debug(f"Metadata Method URL = {url}")
    req = urllib.request.Request(url, None, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as res:
            return res.read()
    except (urllib.error.URLError, OSError) as exc:
        raise ContrailHttpError(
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
    logging.debug(f"GetSensorData Method URL = {url}")
    return url


def _fetch_contrail_bytes(url: str, timeout: float = 30.0) -> bytes:
    req = urllib.request.Request(url, None, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as res:
            return res.read()
    except (urllib.error.URLError, OSError) as exc:
        raise ContrailHttpError(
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

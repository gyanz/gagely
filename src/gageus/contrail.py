import logging
import sys
from datetime import datetime
from typing import List, Optional, Tuple, Union
import urllib.request
import urllib.error
from urllib.parse import urlencode
from xml.etree import ElementTree
import xml.etree.ElementTree as etree
from pydsstools.heclib.dss import HecDss
from pydsstools.core import TimeSeriesContainer, HecTime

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
    site_id: str,
    sensor_class: int,
    sdate: Union[str, datetime, HecTime],
    edate: Optional[Union[str, datetime, HecTime]] = None,
    apart: str = "",
    bpart: str = "",
    dpart: str = "",
    timezone: str = "UTC",
    data_tag: str = __response_data_tag,
    error_tag: str = __response_error_tag,
) -> None:
    """Copy irregular time-series data from Contrail Data Exchange to dss file

    Parameter
    ---------
        output: string or HecDss.Open object
            destination dss file path or object

        site_id: string
            OneRain site id of gage

        sensor_class: integer
            integer value representing type of sensor such as rainfall, stage, flow, soil moisture, etc.

        sdate: string, datetime, or HecTime
            start date of the data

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
        >>> fetch_to_dss(output='dss_out.dss',site_id=200,sensor_class=10,sdate='2000-01-01')

    """

    close_dss = False
    if isinstance(output, HecDss.Open):
        fidout = output
    else:
        if not output[-4::].lower() != ".dss":
            output = output + ".dss"
        fidout = HecDss.Open(output)
        close_dss = True

    cpart = " ".join(CONTRAIL_SENSOR_CLASSES[sensor_class].split()[0:-1])
    epart = "IR-MONTH"
    fpart = "OneRain Site ID %s" % (site_id)
    pathname = "/%s/%s/%s/%s/%s/%s/" % (apart, bpart, cpart, dpart, epart, fpart)

    unit = CONTRAIL_SENSOR_CLASSES[sensor_class].split()[-1][1:-1]
    data_type = "INST"
    if sensor_class == 11:
        data_type = "PER-CUM"

    try:
        fidout.deletePathname(pathname)
        tsc = TimeSeriesContainer()
        tsc.pathname = pathname
        tsc.type = data_type
        tsc.units = unit
        tsc.interval = -1
        time_values = fetch_timeseries(
            site_id=site_id,
            sensor_class=sensor_class,
            sdate=sdate,
            edate=edate,
            timezone=timezone,
            data_tag=data_tag,
            error_tag=error_tag,
        )
        if not time_values[0]:
            logging.warn("Empty data retrieved from Contrail")
            return
        times = [HecTime(x).python_datetime for x in time_values[0]]
        tsc.times = times
        tsc.values = time_values[1]
        tsc.numberValues = len(tsc.times)
        fidout.put_ts(tsc)
    finally:
        if close_dss:
            fidout.close()


def fetch_timeseries(
    site_id: str,
    sensor_class: int,
    sdate: Union[str, datetime, HecTime],
    edate: Optional[Union[str, datetime, HecTime]] = None,
    timezone: str = "UTC",
    data_tag: str = __response_data_tag,
    error_tag: str = __response_error_tag,
) -> Tuple[List[datetime], List[float]]:
    """
    Parameter
    ---------
        site_id: string
            OneRain site id of gage

        sensor_class: integer
            integer value representing type of sensor such as rainfall, stage, flow, soil moisture, etc.

        sdate: string, datetime, or HecTime
            start date of the data

        edate: string, datetime, or HecTime, optional
            end date of the data; defaults to now

        timezone: string
            timezone of the returned data

        data_tag: string
            XML tag containing each data row

        error_tag: string
            XML tag containing server-side errors

    Returns
    -------
        (times, values) tuple. Empty lists if the response has no data rows.

    Raises
    ------
        ContrailServerException
            On sensor lookup failure, HTTP/transport error, malformed XML,
            or a server-reported error in the response.

    """
    sdate_ht = HecTime(sdate)
    edate_ht = HecTime(edate if edate is not None else datetime.now())

    url = _build_contrail_url(site_id, sensor_class, sdate_ht, edate_ht, timezone)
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

    times: List[datetime] = []
    values: List[float] = []
    for row in root.iter(data_tag):
        fields = row.text.strip().split(",")
        try:
            date_time = datetime.strptime(fields[2], __url_date_format)
        except (IndexError, ValueError):
            logging.debug("Skipping malformed row: %r", row.text)
            continue
        try:
            value = float(fields[4])
        except (IndexError, ValueError):
            value = UNDEFINED
        times.append(date_time)
        values.append(value)

    logging.debug("times=%r, values=%r", times, values)
    return times, values

def get_sensor_id(
    or_site_id: str,
    sensor_class: int,
    timeout: float = 30.0,
) -> str:
    params = urlencode({
        "method": "GetSensorData",
        "or_site_id": or_site_id,
        "class": sensor_class,
        "system_key": CONTRAIL_SYSTEM_KEY,
        "concise": "false",
    })
    url = "%s/DataAPI?%s" % (CONTRAIL_URL, params)

    req = urllib.request.Request(url, None, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as res:
            xml_content = res.read()
    except (urllib.error.URLError, OSError) as exc:
        raise ContrailServerException(
            "Error retrieving or_sensor_id", [str(exc)]
        ) from exc

    try:
        root = etree.fromstring(xml_content)
    except etree.ParseError as exc:
        raise ContrailServerException(
            "Invalid XML from sensor lookup", [str(exc)]
        ) from exc

    for sen_id in root.iter("or_sensor_id"):
        if sen_id.text:
            return sen_id.text

    raise ContrailServerException(
        "No sensor id found for site/class",
        ["or_site_id=%s, class=%s" % (or_site_id, sensor_class)],
    )

def set_systemkey(key):
    global CONTRAIL_SYSTEM_KEY
    CONTRAIL_SYSTEM_KEY = key

def set_url(url):
    global CONTRAIL_URL
    CONTRAIL_URL = url 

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

def _build_contrail_url(
    site_id: str,
    sensor_class: int,
    sdate: HecTime,
    edate: HecTime,
    timezone: str,
) -> str:
    sdate_string = sdate.datetime().strftime(__url_date_format)
    edate_string = edate.datetime().strftime(__url_date_format)
    sensor_id = get_sensor_id(site_id, sensor_class)

    params = urlencode({
        "method": "GetSensorData",
        "or_site_id": site_id,
        "or_sensor_id": sensor_id,
        "data_start": sdate_string,
        "data_end": edate_string,
        "tz": timezone,
        "system_key": CONTRAIL_SYSTEM_KEY,
        "concise": "true",
    })
    url = "%s/DataAPI?%s" % (CONTRAIL_URL, params)
    logging.debug(
        "site id=%s, sensor id=%s, start date=%r, end date=%r, timezone=%s",
        site_id, sensor_id, sdate, edate, timezone,
    )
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

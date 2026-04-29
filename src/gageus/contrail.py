import logging
import sys
from datetime import datetime
from typing import List, Optional, Tuple, Union
import urllib.request
import urllib.error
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

__url_space_filler = "%20"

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

    except Exception as e:
        raise e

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
) -> Optional[Tuple[List[datetime], List[float]]]:
    """
    Parameter
    ---------
        site_id: string
            OneRain site id of gage

        sensor_class: integer
            integer value representing type of sensor such as rainfall, stage, flow, soil moisture, etc.

        sdate: string or datetime object
            start date of the data

        edate: string or datetime object, optional
            end date of the data; defaults to today

        timezone: string
            timezone of the returned data

        data_tag: string
            XML tag containing each data row

        error_tag: string
            XML tag containing server-side errors

    Returns
    -------
        times, values tuples

    """
    sdate = HecTime(sdate)
    edate = HecTime(edate if edate is not None else datetime.now())
    url = _build_contrail_url(site_id, sensor_class, sdate, edate, timezone)
    if url is None:
        return None

    res = _open_contrail_url(url)
    if res is not None:
        xml_content = res.read()
        tree = etree.ElementTree(etree.fromstring(xml_content))
        root = tree.getroot()

        error = []
        for err in root.iter(error_tag):
            error.append(err.text)
        if error:
            raise ContrailServerException("Error with Contrail Data Retrieval", error)
        times = []
        values = []

        for row in root.iter(data_tag):
            data = row.text.strip().split(",")
            print(data)
            date_time = datetime.strptime(data[2], __url_date_format)
            try:
                value = float(data[4])
            except:
                value = UNDEFINED
            times.append(date_time)
            values.append(value)
        logging.debug("times=%r,values=%r" % (times, values))
        return times, values

def get_sensor_id(or_site_id, sensor_class):
    url = (
        "%s/DataAPI?method=%s&or_site_id=%s&" "class=%d&" "system_key=%s&concise=%s"
    ) % (
        CONTRAIL_URL,
        "GetSensorData",
        or_site_id,
        sensor_class,
        CONTRAIL_SYSTEM_KEY,
        "false",
    )

    sensor_id = None
    try:
        req = urllib.request.Request(url, None, headers=headers)
        res = urllib.request.urlopen(req)
        if not res is None:
            xml_content = res.read()
            tree = etree.ElementTree(etree.fromstring(xml_content))
            root = tree.getroot()
            for sen_id in root.iter("or_sensor_id"):
                sensor_id = sen_id.text
    except:
        logging.error("Error retrieving or_sensor_id", exc_info=True)

    return sensor_id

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
):
    sdate_string = sdate.datetime().strftime(__url_date_format)
    edate_string = edate.datetime().strftime(__url_date_format)
    sensor_id = get_sensor_id(site_id, sensor_class)
    if sensor_id is None:
        logging.error(
            "Invalid sensor id return for provided site_id and sensor class"
        )
        return None
    url = (
        "%s/DataAPI?method=%s&or_site_id=%s&or_sensor_id=%s&"
        "data_start=%s&data_end=%s&tz=%s&system_key=%s&concise=%s"
    ) % (
        CONTRAIL_URL,
        "GetSensorData",
        site_id,
        sensor_id,
        sdate_string,
        edate_string,
        timezone,
        CONTRAIL_SYSTEM_KEY,
        "true",
    )
    logging.debug(
        ("site id=%s, sensor id=%s, start date=%r, end date=%r, timezone=%s")
        % (site_id, sensor_id, sdate, edate, timezone)
    )
    return url.replace(" ", __url_space_filler)


def _open_contrail_url(url):
    try:
        req = urllib.request.Request(url, None, headers=headers)
    except:
        logging.error("Error with Contrail Server Request", exc_info=True)
    else:
        try:
            resource = urllib.request.urlopen(req)
        except urllib.error.HTTPError:
            logging.error("HTTPError!", exc_info=True)

        except:
            logging.error("Error with url open command!", exc_info=True)
        else:
            return resource
    return None

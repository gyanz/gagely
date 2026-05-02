# gage-us

`gage-us` provides Python utilities for retrieving US weather, streamflow,
rainfall, and related gage data from services such as Contrail and USGS, with
helpers for writing time-series data to HEC-DSS through `pydsstools`.

The Python import package is named `gageus`.

## Installation

Install from a local checkout:

```powershell
python -m pip install .
```

For development:

```powershell
python -m pip install -e ".[dev]"
```

## Versioning

Package versions are derived from git tags with `setuptools-scm`.

Use tags such as:

```powershell
git tag v0.1.0
```

Then build/install from that tagged checkout.

## Basic Usage

### USGS

The USGS package wraps `dataretrieval.waterdata` and adds DSS-write
helpers. Set the personal access token once per process, then call any
of the data functions.

**Daily values to DSS** (period-mean, written as a regular `1DAY`
series — each row is shifted to the period-end timestamp DSS expects):

```python
from gageus.usgs import configure_usgs, get_flow_to_dss

configure_usgs("YOUR_USGS_API_KEY")
get_flow_to_dss(
    output="flow.dss",
    site_id="08354900",
    sdate="2000-01-01",
)
```

**Continuous (instantaneous) values to DSS** (sampling interval is
inferred per site from the data, e.g. `15MIN` for a typical 15-minute
gage; internal time gaps are filled with the no-data sentinel
`UNDEFINED`):

```python
from gageus.usgs import get_continuous_to_dss

get_continuous_to_dss(
    output="iv.dss",
    site_id="12362500",
    param="flow",
    sdate="2026-01-01",
)
```

**Returning a DataFrame instead of writing to DSS:**

```python
from gageus.usgs import get_flow, get_continuous_flow

daily = get_flow("08354900", sdate="2020-01-01")
iv = get_continuous_flow("12362500", sdate="2026-01-01")
```

`site_id` accepts a single id, a list, or a dict mapping label → id
(the dict keys become the DSS APART). Bare USGS ids (`"08354900"`) and
prefixed ones (`"USGS-08354900"`) are both accepted.

Other shortcuts: `get_stage` / `get_stage_to_dss`,
`get_continuous_stage`, `get_daily` / `get_daily_to_dss` (any parameter
+ statistic via the `param` and `statistic` args).

### Contrail

```python
from gageus.contrail import configure_contrail, fetch_to_dss

configure_contrail(url="https://contrail.example.com", system_key="YOUR_KEY")
fetch_to_dss(
    output="rainfall.dss",
    sensor_class=10,
    sdate="2000-01-01",
    or_site_id=200,
)
```

Resolve gage names to Contrail `or_site_id` values before fetching:

```python
from gageus.contrail import get_site_metadata, validate_gages

site_meta = get_site_metadata()
gage_to_or_id = validate_gages(
    ["Catons Chapel FD Station 2", "Pigeon Forge City Hall"],
    site_meta,
)
```

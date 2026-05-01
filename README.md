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

```python
from gageus.usgs import configure_usgs, get_flow_to_dss

configure_usgs("YOUR_USGS_API_KEY")
get_flow_to_dss(
    output="flow.dss",
    site_id="08354900",
    sdate="2000-01-01",
)
```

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

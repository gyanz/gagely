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

```python
from gageus.usgs import gage2dss

gage2dss(
    output="flow.dss",
    site="08354900",
    param="flow",
    sdate="2000-01-01",
)
```

```python
from gageus.contrail import fetch_to_dss, set_systemkey

set_systemkey("YOUR_CONTRAIL_SYSTEM_KEY")
fetch_to_dss(
    output="rainfall.dss",
    or_site_id=200,
    sensor_class=10,
    sdate="2000-01-01",
)
```

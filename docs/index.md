# multimodalpy

Transport networks for Spanish municipalities, from OpenStreetMap and official
GTFS data.

Give `multimodalpy` the name of a municipality in Spain and it downloads and
standardizes its transport networks, one layer per mode: walking, cycling and
driving from OpenStreetMap, and bus and train from the official GTFS feeds of
Spain's National Access Point (NAP). The layers share the same column names and
are written as GeoJSON, Shapefile, GeoPackage, NetworkX graphs or sparse
matrices for shortest-path calculations. On the walking, cycling, driving and
multimodal networks it also computes isochrones and shortest paths
(`multimodalpy.analysis`).

Any study area of your own works, anywhere: its streets come from
OpenStreetMap and its bus and train from the GTFS feeds you give. In Spain
(peninsular Spain, the Balearic Islands, Ceuta and Melilla; not the Canary
Islands), a municipality can be given by name and the bus and train feeds come
from the National Access Point too. Each mode is exported as its own network and, with
`multimodal=True`, all of them are also joined into one multimodal network
(walking to and from stops, waiting, transfers, parking a bike or a car).

## Installation

```bash
pip install multimodalpy
```

See the [README](https://github.com/aivilor/multimodalpy#installation) for
installing from source and for development.

## Quick start

```python
import multimodalpy as mmp

manifest = mmp.download_network(
    "Valencia",
    modes=["walking", "bike", "driving"],
    output_dir="output",
    formats="geojson",
)
```

The same from the command line:

```bash
multimodalpy --area Valencia --modes walking bike driving --formats geojson
```

Bus and train (`modes=["bus", "train"]`) also need a free NAP API key, passed
as `api_key=`, in the `NAP_API_KEY` environment variable or in a `.env` file in
the working folder or a parent folder; see the
[README](https://github.com/aivilor/multimodalpy#bus-and-train-nap-api-key).
Every output column is described in
[DATA_SCHEMA.md](https://github.com/aivilor/multimodalpy/blob/main/DATA_SCHEMA.md).

```{toctree}
:maxdepth: 2
:caption: Contents

api
```
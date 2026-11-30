# multimodalpy

[![Tests](https://github.com/aivilor/multimodalpy/actions/workflows/tests.yml/badge.svg)](https://github.com/aivilor/multimodalpy/actions/workflows/tests.yml)
[![PyPI version](https://img.shields.io/pypi/v/multimodalpy.svg)](https://pypi.org/project/multimodalpy/)
[![Python versions](https://img.shields.io/pypi/pyversions/multimodalpy.svg)](https://pypi.org/project/multimodalpy/)
[![Documentation](https://readthedocs.org/projects/multimodalpy/badge/?version=latest)](https://multimodalpy.readthedocs.io)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

Transport networks for Spanish municipalities, from OpenStreetMap and official GTFS data.

Give `multimodalpy` the name of a municipality in Spain and it downloads and
standardizes its transport networks, one layer per mode:

- **Walking, cycling and driving** from OpenStreetMap (via `osmnx`), with every
  intersection as a node and a travel time on every edge.
- **Bus and train** from the official GTFS feeds published on Spain's
  [National Access Point (NAP)](https://nap.transportes.gob.es), as stop-to-stop
  edges with travel times and trip counts by period of the day.

All modes share the same column names, and the layers are written as GeoJSON,
Shapefile, GeoPackage, NetworkX graphs or sparse matrices, ready for GIS or
network analysis. On the walking, cycling, driving and multimodal networks,
`multimodalpy` also computes isochrones (the area reachable from a point within
a travel time) and shortest paths between sets of points.

> **Scope.** Any study area of your own, anywhere: a polygon gets its streets
> from OpenStreetMap and its bus and train from the GTFS feeds you give. In
> Spain (peninsular Spain, the Balearic Islands, Ceuta and Melilla; not the
> Canary Islands), a municipality can be given by name and the bus and train
> feeds come from the National Access Point too.
>
> **Status.** Each mode is exported as its own network and, with
> `multimodal=True`, all of them are also joined into one multimodal network
> (walking to and from stops, waiting, transfers, parking a bike or a car).

## Installation

```bash
pip install multimodalpy
```

Python 3.11 or newer is required. No separate GDAL install is needed:
`geopandas`/`pyogrio` ship prebuilt GDAL bindings via wheels.

To install from source:

```bash
git clone https://github.com/aivilor/multimodalpy.git
cd multimodalpy
python -m venv .venv
source .venv/bin/activate  # on Windows: .venv\Scripts\activate
pip install -e .
```

For development (tests, linting, type-checking, docs):

```bash
pip install -e . --group dev
```

(requires pip ≥ 25.1 for `--group`; alternatively, with [uv](https://docs.astral.sh/uv/): `uv sync --group dev`)

## Quick start

Street networks need no setup:

```python
import multimodalpy as mmp

manifest = mmp.download_network(
    "Valencia",
    modes=["walking", "bike", "driving"],
    output_dir="output",
    formats="geojson",
)
print(manifest["files"])
```

The first run downloads the municipal boundaries file (about 50 MB) and caches
it, so later runs start straight away.

### Bus and train: NAP API key

Public transport data comes from the NAP API, which needs a free API key:
register on the [NAP portal](https://nap.transportes.gob.es). The key is looked
for in this order:

1. `download_network(..., api_key="...")`, or `--api-key` in the command line;
2. the `NAP_API_KEY` environment variable;
3. a `.env` file in the folder you run Python from **or any parent folder**
   (so a `.env` at the root of your project also works from `notebooks/`):

```bash
NAP_API_KEY=your-key-here
```

`.env` is in the repository's `.gitignore`, so the key is not committed by
accident. Prefer the environment variable or `.env` over `--api-key`, which
stays in your shell history.

```python
manifest = mmp.download_network("Valencia", modes=["walking", "bus", "train"])
```

The key is checked before anything is downloaded. Without one, a warning says
so straight away and bus/train are skipped; the street layers are still written.
If the NAP rejects the key, or has no feeds for the area, the street layers are
also written and a warning explains why there is no bus or train data
(`manifest["gtfs_status"]`).

### Bus and train feeds from outside the NAP

Some operators publish their GTFS somewhere other than the NAP, e.g. on their
own website or on a regional open data portal. Add such feeds with
`gtfs_feeds`, as addresses named after their output folder (for local GTFS
files, see `build_network()` below):

```python
manifest = mmp.download_network(
    boundaries_path="pateval.geojson",
    modes=["bus"],
    gtfs_feeds={"my_operator": "https://example.org/gtfs.zip"},
)
```

They are processed like the NAP's feeds (`bus/my_operator/`) and listed in
`gtfs_report.csv` with `source = user`. A list of sources works too, each named
after its file. Without a NAP key, only these feeds are used. In the command
line: `--gtfs-feed my_operator=https://example.org/gtfs.zip` (repeat it for
several).

Check first that the feed is not already on the NAP: the Generalitat
Valenciana's interurban bus GTFS on `gvinterbus.gva.es`, for example, is the
same as the NAP's dataset 1325 (`genvalenciana_interurbano`). A feed of
`gtfs_feeds` with the same routes between the same stops in the area as one
already written is not written again: `gtfs_report.csv` lists it as
`duplicate`, naming the feed it repeats, and a warning says so.

### Your own study area

To work on an area that is not one municipality (a metropolitan area, a
district, a planning area), pass a Shapefile, GeoJSON or GeoPackage with its
polygon as `boundaries_path`. No name or code columns are needed, and any CRS
works as long as the file defines one. A GeoPackage with several layers is read
from its only polygon layer:

```python
manifest = mmp.download_network(
    boundaries_path="pateval.geojson",
    modes=["walking", "bus", "train"],
    output_dir="output",
)
manifest["provinces"]       # [{"code": 46, "name": "Valencia/València"}]
manifest["municipalities"]  # every municipality in the area
```

The polygons in the file are merged into one, and everything is downloaded and
clipped to it. It is crossed with the packaged municipal boundaries to know which
provinces' bus and train feeds to download: a province counts when it holds at
least 5% of the area, so the edges of a polygon drawn with another precision do
not add neighbouring provinces. The files are named after the file
(`pateval.gpkg`) unless you pass `area_name`. Use
`multimodalpy.find_area(boundaries_path=...)` to check the provinces and
municipalities before downloading.

An area outside Spain works the same way: it has no provinces or
municipalities, the NAP is not asked (no API key is needed) and its bus and
train come from `gtfs_feeds`:

```python
manifest = mmp.download_network(
    boundaries_path="lisboa.geojson",
    modes=["walking", "bus"],
    gtfs_feeds={"carris": "https://example.org/carris_gtfs.zip"},
    output_dir="lisboa",
)
```

Without `gtfs_feeds`, bus and train are skipped with a warning and the streets
are written. An area that only grazes Spain (no province holds 5% of it) is
treated as outside Spain, with a warning.

### Command line

```bash
multimodalpy --area Valencia --modes walking bus \
    --output-dir output --formats geojson geopackage --buffer-m 500
multimodalpy --boundaries pateval.geojson --modes walking bus
```

It prints where the networks were written and what could not be, for
instance:

```text
Written to output/ (details in manifest.json)
  streets: walking
  streets from: Geofabrik (valencia), data of 2026-11-29
  bus/train: 2 feed(s): emt_valencia, metrovalencia
```

Periods of your own for the GTFS columns are given with `--gtfs-peak-period
morning=7-10` (repeat it for several). Run `multimodalpy --help` for every
option. `python -m multimodalpy` works the same way.

### Streets: Geofabrik or Overpass

The walking, bike and driving networks come from OpenStreetMap. By default
(`osm_source="geofabrik"`) multimodalpy downloads the smallest
[Geofabrik](https://download.geofabrik.de) extract that holds the study area
(for Spain, one per autonomous community; at a border, the neighbouring ones
when that is cheaper than the whole country), crops it to the area and builds
each network from it:

- An extract is downloaded **once into a cache** shared by every download
  (next to the municipal boundaries, `pooch.os_cache("multimodalpy")`), and
  downloaded again only when Geofabrik has a newer one. Geofabrik regenerates
  its extracts every night, so a region is downloaded at most once a day,
  whatever the number of study areas. pyrosm, which downloads them, refuses a
  fourth full download of the same file in 24 hours.
- The networks are built with osmnx's own filters and steps, exactly as from
  an Overpass query: the same data gives the same network from either source.
- The manifest says where the data came from: `osm_source`, the extracts
  (`osm_extracts`, with their address and size) and the date of their data
  (`osm_data_date`). The command line prints it:
  `streets from: Geofabrik (valencia), data of 2026-11-29`.
- `keep_osm_pbf=True` (`--keep-osm-pbf`) keeps the data cropped to the area in
  `osm_pbf/<area>.osm.pbf`, a small file that `build_network(osm_pbf=...)`
  builds the networks from again, offline.
- If Geofabrik can't be reached, the bus and train networks are written anyway
  and the street modes are listed in `failed_modes`, as with Overpass below.

```python
mmp.download_network("Valencia", modes=["walking", "driving"], keep_osm_pbf=True)
mmp.download_network("Valencia", modes=["walking"], osm_source="overpass")
```

#### The Overpass server

With `osm_source="overpass"` (`--osm-source overpass`), the networks are
downloaded through an
[Overpass API](https://wiki.openstreetmap.org/wiki/Overpass_API) server, by
default the public `overpass-api.de`, as before multimodalpy 1.0.0. It is run
by volunteers and is often at capacity: it then answers with an error page
instead of data.

- All the street modes asked for come from **a single query**: the ways of
  every mode are downloaded at once and each network is built from its own
  ways, exactly as osmnx would build it from a query of its own. Three modes
  are one request to the server instead of three.
- A temporary failure (server busy, timeout, lost connection) is **retried four
  times**, waiting 10, 20, 40 and 80 seconds, and each retry is logged.
- A **refusal** (HTTP 406 or 403) is not retried. Since April 2026
  `overpass-api.de` blocks heavy or automated use for a while and answers
  those clients this way; the block usually lifts by itself after some hours
  without requests, and every retry would count against you. The error says
  so: wait, or use another server (below).
- Before each query the server's `/status` page is read, and multimodalpy
  waits only when it announces that no slot is free yet (the wait is logged).
  A server without that page, or without a rate limit, is queried straight
  away; an answer already in the cache makes no request at all.
- If the streets still can't be downloaded, the bus and train networks are
  written anyway; the street modes are listed in the manifest's `failed_modes`
  and reported with a warning. Since they share one query, they fail together. Only if nothing at all could be downloaded does
  `download_network()` raise `OSMDownloadError`, which says which network and
  which server failed.
- Every answer is cached, so **running the same call again later** only
  downloads what is missing. The cache is kept in the same folder as the
  municipal boundaries (`pooch.os_cache("multimodalpy")`), not in your
  working directory.
- To use **another Overpass server**, pass its `.../api` address (the OSM wiki
  keeps a [list of public instances](https://wiki.openstreetmap.org/wiki/Overpass_API#Public_Overpass_API_instances);
  some cover only one country, and their availability changes). There is no
  automatic switch to another server:

  ```python
  mmp.download_network("Valencia", modes=["walking"], osm_source="overpass",
                       overpass_url="https://overpass.private.coffee/api")
  ```

  A large area may also need a longer `osm_timeout` (in seconds).

Please be gentle with these public servers: their usage policies, listed with
the instances, ask for moderate use. For many areas or frequent downloads, run your own
Overpass instance and point `overpass_url` to it.

### Networks from files you already have

`build_network()` writes the networks of a study area, exactly as
`download_network()` does, from files you already have, and downloads nothing:

- a folder written by `download_network()` (`source_dir`): its street networks
  and the GTFS zips it kept in `gtfs_zips/` (kept by default);
- street networks of your own (`osm_networks`): a multimodalpy folder or
  GeoPackage, the edges (and nodes) of another tool as GeoPackage, GeoJSON or
  Shapefile, or an osmnx GraphML;
- an OpenStreetMap file (`osm_pbf`), such as a Geofabrik extract you
  downloaded or the `osm_pbf/<area>.osm.pbf` a download kept: it is cropped to
  the area and the networks of `pbf_modes` are built from it as a download
  builds them;
- local GTFS zips or folders (`gtfs_feeds`).

Everything is clipped to the study area (required) and standardized as in a
download, so the output folder looks the same and the same files always give
the same result. Download once what you don't have, then build:

```python
mmp.download_network("Valencia", modes=["driving", "bus"], output_dir="raw/valencia")

mmp.build_network(
    source_dir="raw/valencia",                           # driving and the NAP's feeds
    osm_networks={"walking": "data/footpaths.gpkg"},     # your own network
    gtfs_feeds={"metrobus": "data/metrobus_gtfs.zip"},   # a feed of your own
    area_name="Valencia",
    gtfs_service_date="2026-12-02",
    formats=["geopackage", "matrix"],
    output_dir="networks/valencia_2026-12-02",
)
```

Running only the second step again is how you try another date, other periods,
other formats or a smaller area. A network of yours needs edges (lines) that say
which nodes they join (`from_node`/`to_node`, or `u`/`v`, `source`/`target`):
`length`, `tts` and `edge_id` are computed if missing. A mode in `osm_networks`
replaces the same mode in `source_dir` and in `osm_pbf`. In the command line:
`multimodalpy build --source-dir raw/valencia --osm-network walking=data/footpaths.gpkg --area Valencia`,
or `multimodalpy build --osm-pbf valencia-latest.osm.pbf --pbf-modes walking driving --area Valencia`.

## What you get

```
output/
├── study_area_boundary.geojson
├── walking/                 nodes  edges
├── bike/                    nodes  edges
├── driving/                 nodes  edges
├── bus/<dataset>/           nodes  edges  schedule.csv
├── train/<dataset>/         nodes  edges  schedule.csv
├── multimodal/              nodes  edges  matrix.npz   with multimodal=True
└── <area>.gpkg              only with formats="geopackage"
```

- **Street edges** (every mode): `edge_id`, `from_node`, `to_node`, `highway`,
  `lanes`, `maxspeed`, `name`, `oneway`, `reversed`, `length` (metres) and `tts`
  (travel time in seconds), plus the original tags in `hwy_raw` and `spd_raw`.
- **Transit edges**: one edge per pair of consecutive stops and route, with the
  number of trips and the mean, median, minimum and maximum travel time, overall
  and by period of the day and type of day.
- **Nodes**: for streets, every intersection, dead end and shape point, with
  its role in `node_role`; for transit, the stops (`node_id`, `stop_name`).

Every column, the travel-time model and how each value is computed are described
in [DATA_SCHEMA.md](DATA_SCHEMA.md).

### The multimodal network

`multimodal=True` joins walking, bus, train, bike and driving into one network,
in `multimodal/`: stops are boarded and left on foot (boarding waits half the
time between departures of the line), transfers are walk → board, and a bike or
car can be parked to go on foot. It needs walking, bus or train, and a
`gtfs_service_date`, since the waiting times come from one day's departures:

```python
mmp.build_network(
    osm_networks={"walking": "streets/walking.gpkg", "driving": "streets/driving.gpkg"},
    gtfs_feeds={"emt": "feeds/emt.zip", "metro": "feeds/metro.zip"},
    area_name="Valencia",
    gtfs_service_date="2026-11-25",
    multimodal=True,
    parking_seconds={"driving": 420},   # 5 min by car and 1 min by bike by default
    formats="geopackage",
)
```

Every bus line of every feed goes to the `bus` layer and every rail line to
`train`. The weights are scenarios: `length` and the mean and median travel
times, for the whole day and each period of the day. See the
[Multimodal network section of DATA_SCHEMA.md](DATA_SCHEMA.md#multimodal-network).

`isochrones` and `shortest_path` travel on it: trips start and end on foot,
`weight` is a scenario (`tts_m`, the mean daily time, by default), and a bike or
car of one's own is given with `vehicles`, waiting at the origin or parked
somewhere else:

```python
from multimodalpy import isochrones, shortest_path

morning = isochrones("output/multimodal", (-0.3763, 39.4699), [15, 30],
                     weight="tts_m_mor")
by_car = shortest_path("output/multimodal", (-0.3763, 39.4699),
                       (-0.3546, 39.4562), None, weight="tts_m_mor",
                       vehicles={"driving": "origin"})
```

### Shortest paths: the matrix format

`formats="matrix"` writes each network as one `matrix.npz`: a directed
sparse adjacency matrix (CSR) with one vector per weight (`tts` and `length`
for streets, the travel-time statistics for bus and train). Read it with
`read_matrix` and pass it to scipy's shortest-path functions:

```python
from scipy.sparse.csgraph import dijkstra

from multimodalpy import read_matrix

data = read_matrix("output/walking")
origin = data.nodes.index[data.nodes["node_id"] == 1234][0]
seconds = dijkstra(data.matrix, indices=origin, limit=600)
```

For bus and train the matrix holds in-vehicle times only: waiting and transfers
are not modelled there, but they are in the multimodal network's
`multimodal/matrix.npz`. See the
[Matrix section of DATA_SCHEMA.md](DATA_SCHEMA.md#matrix-matrixnpz).

### Isochrones

`isochrones` draws the area reachable from one or more origins within each
travel time, on a walking, bike, driving or multimodal network:

```python
from multimodalpy import isochrones

areas = isochrones(
    "output",                     # output folder of download_network()
    origins=(-0.3763, 39.4699),   # (x, y) in the network's CRS, or a node_id
    cutoffs=[5, 10, 15],          # minutes
    mode="walking",
)
areas.to_file("isochrones.geojson")
```

It reads the network in any output format (`matrix.npz` is the fastest) and
returns one polygon per origin and cutoff, in the network's CRS. By default
(`method="edges"`) the area is a band of `buffer_distance` metres (25) along the
streets reached, so it follows the street network; `method="hull"` draws a
concave hull around them instead, faster when most of the network is reached.
With `weight="length"` the cutoffs are metres. Coordinates are snapped to the
nearest node within `max_snap_distance` metres (250). On the multimodal network
the area drawn is the walking network reached, by any means (see "The
multimodal network"); a bus or train network alone is refused, since it has no
walking access, waits or transfers.

### Shortest paths

`shortest_path` finds the shortest path from every origin to every destination
within a travel time or distance, on a walking, bike, driving or multimodal
network:

```python
from multimodalpy import shortest_path

paths = shortest_path(
    "output",
    origins=[(-0.3763, 39.4699)],                          # node_ids or (x, y)
    destinations=[(-0.3546, 39.4562), (-0.3881, 39.4789)],
    threshold=30,                                          # minutes
    mode="walking",
)
paths[["origin", "destination", "time_min", "length_m"]]
```

It returns a GeoDataFrame with one row per origin and destination within the
threshold: the travel time (`time_min`) and length (`length_m`) of the path,
whatever it minimises (`weight="tts"`, the default, or `weight="length"`), its
number of edges and the path as a line. Pairs beyond the threshold are left
out. For large origin-destination tables, `geometry=False` skips drawing the
paths and is much faster.

## Main options

| Option | Default | What it does |
|---|---|---|
| `modes` | `["walking"]` | Any of `walking`, `bike`, `driving`, `bus`, `train`. Spanish synonyms work too (`caminable`, `bicicleta`, `coche`). |
| `output_dir` | `"output"` | Folder to write to. |
| `formats` | `"geojson"` | `geojson`, `shapefile`, `geopackage`, `networkx`, `matrix`, or a list to write several at once. |
| `crs` | `"EPSG:4326"` | CRS of every output layer, e.g. `"EPSG:25830"` for metres in Spain. |
| `province` | `None` | Province name or INE code, to choose between towns that share a name (e.g. `"Castejón"` exists in Cuenca and Navarra). Only with a municipality name. |
| `area_code` | `None` | The municipality's 5-digit INE code (`"46250"` for València) or its full INSPIRE `NATCODE`, instead of its name. |
| `buffer_m` | `0` | Widen the download area by this many metres, so streets and routes crossing the municipal boundary are not cut. The exported boundary stays exact. |
| `connect_parts` | `True` | For municipalities in several separate parts (e.g. Donostia/San Sebastián), add the shortest roads joining them, marked `connector=True`. `--no-connect-parts` in the CLI. |
| `boundaries_path` | `None` | A Shapefile, GeoJSON or GeoPackage with your own study area, instead of a municipality (see "Your own study area"). |
| `osm_source` | `"geofabrik"` | Where the street networks come from: a Geofabrik extract or (`"overpass"`) an Overpass server (see "Streets: Geofabrik or Overpass"). `--osm-source` in the CLI. |
| `keep_osm_pbf` | `False` | Keep the Geofabrik data cropped to the area in `osm_pbf/`, for `build_network(osm_pbf=...)`. |
| `overpass_url` | `None` | With `osm_source="overpass"`: the Overpass server; by default the public `overpass-api.de`. |
| `osm_timeout` | `None` | With `osm_source="overpass"`: seconds to wait for each answer (osmnx's 180 by default). |
| `write_schedule` | `False` | Also write the trip-by-trip timetable of each GTFS feed. |
| `keep_gtfs_zips` | `True` | Keep the GTFS zips downloaded, for `build_network(source_dir=...)`; `False` deletes them. |
| `gtfs_hour_range` | `None` | Only keep trips leaving in an hour window, e.g. `(7, 9)`; it may cross midnight, `(22, 2)`. |
| `gtfs_feeds` | `None` | GTFS feeds from outside the NAP, `{name: address}` (see "Bus and train feeds from outside the NAP"; local files go to `build_network()`). |
| `gtfs_service_date` | `None` | Count only the trips that run on this day, e.g. `"2026-11-25"`, so trip counts are that day's frequencies. By default every trip of the feed counts once, whatever days it runs. |
| `multimodal` | `False` | Also build the multimodal network (see "The multimodal network"). `--multimodal` in the CLI. |
| `parking_seconds` | `{"driving": 300, "bike": 60}` | With `multimodal`: seconds to park each vehicle and walk away. |
| `max_access_m` | `500` | With `multimodal`: furthest a stop may be from the walking network, in metres. |

`download_network()` writes the files and returns a manifest (a dictionary
listing them and what happened to every network), also saved as
`manifest.json` in the output folder.

## The library

| Module | What it is for |
|---|---|
| `multimodalpy.network` | `download_network()`; `build_network()`, the same from local files; `download_osm()` and `download_gtfs()` return the layers in memory (GeoDataFrames) instead of writing them. |
| `multimodalpy.area` | `find_area()`: the study area's polygon, provinces and municipalities. |
| `multimodalpy.io` | `read_matrix()` and `read_graph()`, to read the files written. |
| `multimodalpy.analysis` | `isochrones()`, `shortest_path()` and the other network analyses. |

`download_network`, `build_network`, `find_area`, `read_matrix`, `read_graph`,
`isochrones` and `shortest_path` are also available from the package itself (`multimodalpy.find_area`). See the
[API reference](https://multimodalpy.readthedocs.io/en/latest/user-reference.html).

## How it works

1. **Study area.** The municipality name is matched in the boundaries file
   (accents, bilingual names such as `Elx/Elche` and small typos are handled)
   to get its polygon and province code. If the name fits several
   municipalities, you get the list of candidates and pick one with
   `province` or `area_code`, instead of a merged area. A polygon of your own
   (`boundaries_path`) is crossed with the municipal boundaries instead, to get
   the provinces and municipalities it overlaps.
2. **Streets.** The Geofabrik extract that holds the polygon (widened by
   `buffer_m` if set) is downloaded (or taken from the cache) and cropped to
   it, and `osmnx` builds the network of each mode from it (or downloads it
   from an Overpass server with `osm_source="overpass"`, retrying when it is
   busy). If the municipality is made of separate parts, the
   shortest roads joining them are added, so the network is not split into
   islands.
   `multimodalpy` adds a node at every real intersection, splits the edges
   there and computes a travel time per mode.
3. **Public transport.** The GTFS feeds of the area's provinces are downloaded from the NAP,
   clipped to the area and turned into stop-to-stop edges with timetable
   statistics.
4. **Export.** Every layer is written in the requested formats with the same
   column names across modes.

## Documentation

API reference: <https://multimodalpy.readthedocs.io>. Column-level
details are in [DATA_SCHEMA.md](DATA_SCHEMA.md), and changes between versions in
[CHANGELOG.md](CHANGELOG.md).

## Getting help & contributing

- Found a bug or have a feature request? [Open an issue](https://github.com/aivilor/multimodalpy/issues).
- Want to contribute? See [CONTRIBUTING.md](CONTRIBUTING.md) for development setup and the contribution process.
- This project follows a [Code of Conduct](CODE_OF_CONDUCT.md).
- Licensed under the [MIT License](LICENSE).

## Citation

If you use `multimodalpy` in your research, please cite the software and state
the version you used. On GitHub, the "Cite this repository" button in the
sidebar gives a ready-made citation (APA, BibTeX) from
[`CITATION.cff`](CITATION.cff).

> Villalba Ortiz, A. (2026). *multimodalpy: Easy creation of multimodal
> transport networks from OpenStreetMap and GTFS data* (Version X.Y.Z)
> [Computer software]. https://doi.org/10.5281/zenodo.NNNNNNN

```bibtex
@software{villalba_multimodalpy,
  author    = {Villalba Ortiz, Aida},
  title     = {multimodalpy: Easy creation of multimodal transport networks
               from OpenStreetMap and GTFS data},
  year      = {2026},
  version   = {0.7.0},
  doi       = {10.5281/zenodo.NNNNNNN},
  url       = {https://github.com/aivilor/multimodalpy},
  license   = {MIT}
}
```

Each release is archived on Zenodo with its own DOI; the DOI above is the one
for all versions. Use the version DOI listed on the
[Zenodo record](https://doi.org/10.5281/zenodo.NNNNNNN) when you need to cite
the exact release you ran.
# Data sources

## Streets: OpenStreetMap

The walking, bike and driving networks come from OpenStreetMap, built with
osmnx's filters for each mode. Every intersection becomes a node, and every
edge gets a length and a travel time for its mode (see the
[Data schema](data-schema.md#travel-time-tts)). The data can come from three
places, which give the same network for the same data.

### Geofabrik (default)

With `osm_source="geofabrik"`, multimodalpy downloads the smallest
[Geofabrik](https://download.geofabrik.de) extract that holds the study area
(for Spain, one per autonomous community; at a border, the neighbouring
extracts when that is cheaper than the whole country), crops it to the area and
builds each network from it.

- An extract is downloaded **once into a cache** shared by every download, and
  again only when Geofabrik has a newer one. Geofabrik regenerates its extracts
  every night, so a region is downloaded at most once a day, whatever the
  number of study areas. pyrosm, which downloads them, refuses a fourth full
  download of the same file in 24 hours.
- The manifest says where the data came from: `osm_source`, the extracts
  (`osm_extracts`, with their address and size) and the date of their data
  (`osm_data_date`).
- `keep_osm_pbf=True` keeps the data cropped to the area as
  `osm_pbf/<area>.osm.pbf`, a small file to build the networks again offline
  with `build_network(osm_pbf=...)`.

### Overpass

With `osm_source="overpass"`, the networks come from an
[Overpass API](https://wiki.openstreetmap.org/wiki/Overpass_API) server, by
default the public `overpass-api.de`, run by volunteers and often at capacity.
All the street modes asked for come from a single query; a temporary failure is
retried four times (after 10, 20, 40 and 80 s), and a refusal (HTTP 403 or 406,
the server blocking heavy use for a while) is not retried. Every answer is
cached, so a rerun only downloads what is missing. Another server is given with
`overpass_url` (the OSM wiki lists
[public instances](https://wiki.openstreetmap.org/wiki/Overpass_API#Public_Overpass_API_instances)),
and a large area may need a longer `osm_timeout`. Please keep to the servers'
usage policies; for many areas, run your own instance.

### An OSM file

`build_network(osm_pbf="spain-latest.osm.pbf", pbf_modes=["walking", "driving"])`
crops a PBF file you already have (a Geofabrik extract, or the one a download
kept) to the area and builds the networks from it, without downloading.

If the streets can't be obtained, the bus and train networks are written
anyway; the street modes are listed in the manifest's `failed_modes` with the
reason, and a warning says so. Only when nothing at all could be downloaded is
`OSMDownloadError` raised.

## Bus and train: GTFS feeds

### Spain's National Access Point

In Spain, the GTFS feeds of every province the area overlaps are downloaded
from the [NAP](https://nap.transportes.gob.es), which needs a free
[API key](../installation.md#bus-and-train-in-spain-the-nap-api-key). Each
feed is clipped to the area and turned into stop-to-stop edges with trip counts
and travel times, overall and by period and type of day. Only feeds of the
modes asked for are kept, judging by each feed's own routes. `gtfs_report.csv`
says what happened to every dataset: written, with nothing in the area, no
service on the date, a duplicate, or failed.

### Feeds of your own

Operators that publish elsewhere, and every operator outside Spain, are added
with `gtfs_feeds`, as addresses named after their output folder:

```python
mmp.download_network(
    boundaries_path="pateval.geojson",
    modes=["bus"],
    gtfs_feeds={"metrobus": "https://gvinterbus.gva.es/estatico/gtfs.zip"},
)
```

They are processed like the NAP's (`bus/metrobus/`) and listed in
`gtfs_report.csv` with `source = user`. A feed with the same routes between the
same stops in the area as one already written is not written again (it is
reported as `duplicate`): the GVA's interurban buses, for instance, are also
the NAP's dataset 1325. Local zips and folders go to `build_network()`.

### The service date

`gtfs_service_date="2026-12-02"` counts only the trips that run on that day, so
trip counts are that day's frequencies; the multimodal network needs it. By
default every trip of the feed counts once, whatever days it runs.
`gtfs_hour_range=(7, 22)` keeps only trips leaving in that window, and
`gtfs_peak_periods={"morning": (7, 10), ...}` sets your own periods.

## Building from files you already have

`build_network()` writes the networks of a study area exactly as
`download_network()` does, from local files, and downloads nothing:

- `source_dir`: a folder written by `download_network()`, with its street
  networks and the GTFS zips it kept in `gtfs_zips/`;
- `osm_networks`: street networks of your own (a multimodalpy folder or
  GeoPackage, edges as GeoPackage, GeoJSON or Shapefile, or an osmnx GraphML);
- `osm_pbf`: an OpenStreetMap file;
- `gtfs_feeds`: local GTFS zips or folders.

```python
mmp.download_network("Valencia", modes=["driving", "bus"], output_dir="raw/valencia")

mmp.build_network(
    source_dir="raw/valencia",                          # driving and the NAP's feeds
    osm_networks={"walking": "data/footpaths.gpkg"},    # your own network
    gtfs_feeds={"metrobus": "data/metrobus_gtfs.zip"},  # a feed of your own
    area_name="Valencia",
    gtfs_service_date="2026-12-02",
    formats=["geopackage", "matrix"],
    output_dir="networks/valencia_2026-12-02",
)
```

Running only the second step again is how you try another date, other
periods, other formats or a smaller area. A network of yours needs edges
(lines) that say which nodes they join (`from_node`/`to_node`, `u`/`v` or
`source`/`target`); `length`, `tts` and `edge_id` are computed when missing.
`osm_networks` wins over `osm_pbf`, and both over `source_dir`.

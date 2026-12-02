# Outputs and options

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
├── manifest.json            what the call did
├── gtfs_report.csv          with bus or train: what happened to each feed
├── gtfs_zips/               the GTFS zips downloaded (kept by default)
├── osm_pbf/<area>.osm.pbf   the OpenStreetMap data of the area (keep_osm_pbf=True)
└── <area>.gpkg              only with formats="geopackage"
```

- **Street edges** (every street mode): `edge_id`, `from_node`, `to_node`,
  `highway`, `lanes`, `maxspeed`, `name`, `oneway`, `reversed`, `length`
  (metres) and `tts` (travel time in seconds), plus the original tags in
  `hwy_raw` and `spd_raw`.
- **Transit edges**: one edge per pair of consecutive stops and line, with the
  number of trips, the length along the line's shape and the mean, median,
  minimum and maximum travel time, overall and by period of the day and type of
  day.
- **Nodes**: for streets, every intersection, dead end and shape point, with its
  role in `node_role`; for transit, the stops.
- **The multimodal network**: see [The multimodal network](multimodal-network.md).

Every layer can be written as GeoJSON, Shapefile, GeoPackage, a NetworkX graph
(`graph.json`) or a sparse matrix (`matrix.npz`), several at once with a list:
`formats=["geopackage", "matrix"]`. The [Data schema](data-schema.md) describes
every column, the travel-time model and how each value is computed.

## Main options

`download_network()` and `build_network()` share most of them; the
[User Reference](../user-reference.md) lists all.

| Option | Default | What it does |
|---|---|---|
| `modes` | `["walking"]` | Any of `walking`, `bike`, `driving`, `bus`, `train`. Spanish synonyms work too (`caminable`, `bicicleta`, `coche`). |
| `output_dir` | `"output"` | Folder to write to. |
| `formats` | `"geojson"` | `geojson`, `shapefile`, `geopackage`, `networkx`, `matrix`, or a list. |
| `crs` | `"EPSG:4326"` | CRS of every output layer, e.g. `"EPSG:25830"` for metres in Spain. |
| `boundaries_path` | `None` | Your own study area, instead of a municipality (see [Study area](study-area.md)). |
| `province`, `area_code` | `None` | To choose between municipalities that share a name, or give its INE code. |
| `buffer_m` | `0` | Widen the download area by this many metres. |
| `connect_parts` | `True` | Join the parts of a municipality in several pieces. |
| `osm_source` | `"geofabrik"` | Where the streets come from: Geofabrik or `"overpass"` (see [Data sources](data-sources.md)). |
| `keep_osm_pbf` | `False` | Keep the OpenStreetMap data cropped to the area in `osm_pbf/`. |
| `overpass_url`, `osm_timeout` | `None` | With `osm_source="overpass"`: the server and its time limit. |
| `gtfs_feeds` | `None` | GTFS feeds of your own, `{name: address}`. |
| `gtfs_service_date` | `None` | Count only the trips of that day, e.g. `"2026-12-02"`. |
| `gtfs_hour_range` | `None` | Only trips leaving in an hour window, e.g. `(7, 22)`; it may cross midnight. |
| `gtfs_peak_periods` | 7–9 h and 17–20 h | Your own periods of the day, `{"morning": (7, 10), ...}`. |
| `write_schedule` | `False` | Also write the trip-by-trip timetable of each feed. |
| `keep_gtfs_zips` | `True` | Keep the GTFS zips downloaded, for `build_network(source_dir=...)`. |
| `multimodal` | `False` | Also build the multimodal network. |
| `parking_seconds` | `{"driving": 300, "bike": 60}` | With `multimodal`: seconds to park each vehicle. |
| `max_access_m` | `500` | With `multimodal`: furthest a stop may be from the walking network. |

## The manifest

`download_network()` and `build_network()` return a manifest, also saved as
`manifest.json`: the area (its provinces and municipalities), the modes, the
files written, where the data came from (`osm_source`, `osm_extracts`,
`osm_data_date`, `gtfs_report`) and anything that went wrong (`failed_modes`,
`gtfs_status`, `unconnected_parts`). See the
[Data schema](data-schema.md#download_network-parameters-that-shape-the-output).

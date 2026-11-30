# Data schema

Reference for everything `multimodalpy.download_network()` writes to disk: where
each layer goes, what every column means and how each value is computed.

## Output layout

```
output_dir/
├── study_area_boundary.geojson
├── driving/                 nodes  edges
├── walking/                 nodes  edges
├── bike/                    nodes  edges
├── bus/<dataset>/           nodes  edges  schedule.csv
├── train/<dataset>/         nodes  edges  schedule.csv
├── multimodal/              nodes  edges  matrix.npz   with multimodal=True
├── manifest.json            what download_network() did (the returned manifest)
├── gtfs_report.csv          with bus or train: what happened to each GTFS dataset
├── gtfs_zips/               the GTFS zips downloaded (keep_gtfs_zips=True, the default)
├── osm_pbf/<area>.osm.pbf   the OpenStreetMap data of the area (keep_osm_pbf=True)
└── <area>.gpkg              only with formats="geopackage"
```

GeoJSON and Shapefile write one file per layer inside its mode folder (a
Shapefile is five files: `.shp`, `.shx`, `.dbf`, `.prj`, `.cpg`). GeoPackage is a
single file at the root holding every layer, so it is not split into folders.
`schedule.csv` is only written with `write_schedule=True`. NetworkX writes one `graph.json`
 per mode folder instead of `nodes` and `edges`
(see [NetworkX graphs](#networkx-graphs-graphjson)), and the matrix export one
`matrix.npz` (see [Matrix](#matrix-matrixnpz)).



The same layer has a file path in GeoJSON and Shapefile and a layer name inside
the GeoPackage:

| Content | File (GeoJSON / Shapefile) | GeoPackage layer |
|---|---|---|
| Study area | `study_area_boundary` | `study_area_boundary` |
| OSM nodes | `<mode>/nodes` | `osm_<mode>_nodes` |
| OSM edges | `<mode>/edges` | `osm_<mode>_edges` |
| GTFS stops | `<bus\|train>/<dataset>/nodes` | `gtfs_<dataset>_nodes` |
| GTFS edges | `<bus\|train>/<dataset>/edges` | `gtfs_<dataset>_edges` |
| GTFS schedule | `<bus\|train>/<dataset>/schedule.csv` | `gtfs_<dataset>_schedule` (attribute table) |
| Multimodal nodes | `multimodal/nodes` | `multimodal_nodes` |
| Multimodal edges | `multimodal/edges` | `multimodal_edges` |

The study area layer has one row, the area's polygon, with these columns.
GeoJSON, Shapefile and GeoPackage store no lists, so the lists are written as
text joined with `"; "` (`"46; 12"`); `find_area()` returns them as lists.

| Column | Content |
|---|---|
| `area_name` | Label of the area: the name given, or the boundaries file's name |
| `prov_codes`, `prov_names` | INE codes and names of the provinces whose GTFS feeds are downloaded |
| `mun_codes`, `mun_names` | 5-digit INE codes and names of the municipalities in the area |
| `match_col`, `match_val`, `match_rows`, `area_code` | How a municipality name was found (the column and value matched, and the rows merged); with your own polygon, only `match_rows` (polygons merged) |
| `source` | Boundaries file read |

Every column name has at most ten characters, so none is cut short in a
Shapefile.

`<mode>` is `driving`, `walking` or `bike`. `<dataset>` is the name of the GTFS
file downloaded from the NAP, normalised and without the timestamp the NAP puts
in front of it (`20261119_050013_RENFE_CERCA.zip` gives `renfe_cerca`), so it is
the same on every download. A feed of `gtfs_feeds` takes the name given to it
(`{"my_operator": ...}` gives `my_operator`), or its file name. Two feeds that end up
with the same name get `_2`, `_3`… in the order they were processed: the NAP's
first, then those of `gtfs_feeds` in the order given.

A GTFS dataset goes under `train/` when most of its routes have a rail
`route_type` in `routes.txt` and under `bus/` otherwise. Rail types are the
basic tram 0, subway 1, rail 2, cable tram 5, funicular 7 and monorail 12, and
the extended (European HVT) railway 100–199 (e.g. 101 high-speed rail, used by
OUIGO), suburban, urban and metro rail 300–699, tram 900–999 and funicular
1400–1499. The feed itself is read rather than the NAP metadata, because the NAP
declares some datasets as bus and rail at once (Cercanías Renfe). An unreadable
feed is treated as bus.

Only the feeds of the modes asked for are written: a feed the NAP returns for
`bus` whose routes turn out to be rail (or the other way round) is skipped and
listed in the manifest's `skipped_datasets`, e.g. `{"renfe_cerca": "train"}`.

### GTFS report (`gtfs_report.csv`)

With bus or train, `gtfs_report.csv` and the manifest's `gtfs_report` list every
NAP dataset of the area's provinces and every feed of `gtfs_feeds`, and what
happened to it, one row per file (or per dataset, when nothing was downloaded
from it):

| Column | Meaning |
|---|---|
| `source` | `nap`, or `user` for a feed of `gtfs_feeds` |
| `province_code`, `dataset_id`, `dataset_name` | Province and NAP dataset (its name in the NAP); for a feed of `gtfs_feeds`, only `dataset_name`: the name given, or the file name |
| `transport_types` | Transport types the NAP declares for the dataset, e.g. `Autobús / Ferroviario` |
| `file_id`, `file_name` | NAP file; for a feed of `gtfs_feeds`, its file name |
| `zip_file` | Name of the feed's zip in `gtfs_zips/`, which `build_network(source_dir=...)` reads |
| `status` | `written`; `nothing_in_area` (written, but no edge touches the area); `skipped_mode` (its routes are of a mode not asked for); `not_requested_type` (its declared types are not among the modes asked for, so it was not downloaded); `no_service_on_date` (no trip on `gtfs_service_date`: not written, and `error` gives the dates its calendar covers); `duplicate` (a feed of `gtfs_feeds` with the same routes between the same stops in the area as a feed already written, usually a NAP dataset: not written, and `error` names it); `failed` (download) or `failed_processing` |
| `dataset`, `mode` | Output name (`bus/<dataset>/`) and mode |
| `routes`, `stops`, `edges` | Routes, stops and edges in the study area |
| `error` | Why it failed, or which feed it repeats |

A dataset that could not be used at all (every file failed, or processing did)
raises a `UserWarning` naming it. One that got a file is fine even if the NAP
lists other files it no longer serves. The NAP only offers what is published for
each province: an operator missing from the report is not on the NAP.

## `download_network()` parameters that shape the output

| Parameter | Default | Effect |
|---|---|---|
| `formats` | `"geojson"` | A format or a list of formats. With a list, download and normalisation run once and only the writing step repeats. |
| `crs` | `"EPSG:4326"` | CRS of every output layer. |
| `connect_parts` | `True` | Add the roads joining the parts of a multi-part municipality (see "Municipalities in several parts"). |
| `osm_source` | `"geofabrik"` | Where the street networks come from (see "Street data" in [From study area to data](#from-study-area-to-data)): a Geofabrik extract, or `"overpass"`. |
| `keep_osm_pbf` | `False` | With Geofabrik, keep the OpenStreetMap data cropped to the area as `osm_pbf/<area>.osm.pbf`. |
| `gtfs_service_date` | `None` | Count only the GTFS trips that run on this day (see [Which trips count](#which-trips-count)). |
| `gtfs_feeds` | `None` | GTFS feeds from outside the NAP, `{name: source}` or a list of sources (http(s) addresses; local files go to `build_network()`). Processed like the NAP's, and listed in the manifest's `gtfs_feeds`. Without a NAP key, only these are used. |
| `write_schedule` | `False` | Also write the trip-by-trip timetable of each GTFS feed. Off by default because it is by far the largest part of a download. |
| `keep_gtfs_zips` | `True` | Keep the zips downloaded from the NAP and from the addresses in `gtfs_feeds`, so `build_network(source_dir=...)` can process them again without downloading. `False` deletes them once the layers are written. Local feeds are never deleted. |
| `multimodal` | `False` | Also build the [multimodal network](#multimodal-network) in `multimodal/`. Needs walking, bus or train, and `gtfs_service_date`. |
| `parking_seconds` | `{"driving": 300, "bike": 60}` | With `multimodal`: seconds to park each vehicle and walk away. |
| `max_access_m` | `500` | With `multimodal`: furthest a stop may be from the walking network, in metres. |

`download_network()` prints nothing (the command line prints a short summary).
It returns a manifest, also saved as `manifest.json` in the output folder
(`manifest_file`), with the `multimodalpy_version` that wrote it, the area
(`area_name`, `boundaries_path`, and its `provinces` and `municipalities` as
`{"code", "name"}` lists), the files written
(`files`, and `files_by_format` when several formats were asked for) and, when a
public transport mode was requested but produced no data, a `gtfs_status` field
saying why. When parts of a multi-part municipality could not be connected, an
`unconnected_parts` field lists them per mode, e.g. `{"driving": [3]}`.

With street modes, `osm_source` says where their data came from:
`"geofabrik"`, with `osm_extracts` (each extract's `id`, `name`, `url` and
download size in `bytes`) and `osm_data_date` (the date of the data in the
extract, e.g. `"2026-11-29T21:21:33Z"`; the oldest when there are several), and
`osm_pbf_file` with `keep_osm_pbf`; or `"overpass"`, with `overpass_server`.
When an OpenStreetMap network could not be obtained, a `failed_modes` field
gives the reason per mode, e.g.
`{"bike": "Could not download the walking and bike networks ... HTTP 502 ..."}`;
the other networks are written as usual. The street modes come from a single
Geofabrik extract or Overpass query, so when it fails they are all listed; a
mode can also fail alone when the area has no street of its kind. Diagnostic messages go through `logging` and are silent unless the
application enables them, e.g. `logging.basicConfig(level=logging.INFO)`.

With `multimodal=True` the manifest has a `multimodal` entry: `written`, the
`folder`, the nodes of each layer (`layers`), the feeds of each transit layer
(`datasets`), the `scenarios`, `parking_seconds`, `max_access_m`,
`walking_speed_kmh` and `stops_without_access` (see below). When the network
can't be built (the walking network failed to download), `written` is `false`
and `reason` says why.

`build_network()` returns the same manifest, with `built_with` set to
`"build_network"` and the sources it used: `source_dir` (or `null`),
`osm_networks` (the file each street network came from) and `gtfs_feeds`.
With `osm_pbf` it also has `osm_source` `"pbf"`, `osm_pbf` (the file) and
`osm_data_date` (the date of its data, if the file has one).
`connect_parts` is not there, since it only applies to downloads and `osm_pbf`.

## Column names

No column name is longer than **10 characters**. That is the Shapefile limit:
longer names get truncated and the resulting collisions are resolved with
numeric suffixes (`trip_count`, `trip_cou_1`, …), so the same column used to end
up with a different name depending on the format. The short names are applied to
all three formats alike, so a column is called the same everywhere.

The abbreviations are listed at the end of this document.

---

## OSM nodes

| Column | Type | Meaning |
|---|---|---|
| `node_id` | text | Node identifier, unique within the layer |
| `node_role` | text | Topological role of the node, see below |
| `geometry` | Point | Node position |

`node_role` is derived from the number of edge segments meeting at the node:

| Value | Segments | Meaning |
|---|---|---|
| `isolated_vertex` | 0 | Not connected to any edge |
| `endpoint` | 1 | Dead end |
| `linear_vertex` | 2 | Interior vertex of a single edge geometry |
| `through_endpoint` | 2 | Two edges meeting end to end, with no branching |
| `intersection` | 3 or more | Junction |

## OSM edges

| Column | Type | Meaning |
|---|---|---|
| `edge_id` | text | OSM way id (`osmid`), see note below |
| `from_node` | text | `node_id` of the start node |
| `to_node` | text | `node_id` of the end node |
| `highway` | text | A single valid OSM `highway` tag |
| `hwy_raw` | text | Original tag(s), joined with `;` when there were several |
| `lanes` | text | Number of lanes as tagged in OSM, possibly `;`-joined |
| `maxspeed` | number | Speed limit in **km/h** |
| `spd_raw` | text | Original `maxspeed` tag |
| `name` | text | Street name |
| `oneway` | boolean | One-way segment |
| `reversed` | boolean | Geometry drawn against the direction of travel |
| `length` | number | Length in metres |
| `tts` | number | Travel time in seconds, see below |
| `connector` | boolean | Road outside the municipality, added to join its parts (see "Municipalities in several parts"); `false` everywhere else |
| `geometry` | LineString | Edge geometry |

These 15 columns are always present, in this order, in every output format
(GeoPackage, GeoJSON, Shapefile and the NetworkX `graph.json`, where they are
the edge attributes and `geometry` is WKT). A column the network has no tag for
(e.g. `lanes` on a walking network) is written empty rather than dropped.

**One row per OSM way.** When osmnx simplifies the graph it can merge several OSM
ways into a single edge. That edge is written once per original way, each row
with its own `edge_id` and the same geometry and nodes.

### `highway` and `maxspeed`

A merged edge carries the tags of every way it came from, which used to be
flattened into values that do not exist in OSM: `footway;steps`,
`unclassified;track`, `residential;tertiary`. On the walking network of Gijón
there were 87 distinct `highway` values, 69 of them compound, affecting 28,578 of
266,286 edges. `maxspeed` had the same problem with text such as `"30 mph"`,
`"30;50"` or `"walk"`.

- `highway` keeps the **first** tag of a compound value; a single tag is left
  untouched. The full original value stays in `hwy_raw`.
- `maxspeed` is parsed to km/h: `mph` values are converted, and when several
  values are given the **highest** one is kept (`"30;50"` → 50). Values with no
  number (`"walk"`, `"signals"`, `"none"`, `"variable"`) become empty. The
  original text stays in `spd_raw`.

> Note for maintainers: the exported `highway` is produced by
> `_primary_highway()`, **not** by `_normalize_highway()`. The latter groups ways
> by free-flow speed and collapses anything walkable (`track`, `path`,
> `living_street`, `bridleway`, …) into `footway`. That is right for picking a
> speed and wrong for labelling.

### Travel time (`tts`)

`tts = length / free-flow speed + stop penalty at the arrival node`.

| Mode | Free-flow speed | Stop penalty |
|---|---|---|
| `walking` | 5 km/h, constant | none |
| `bike` | 15 km/h, constant | yes, see below |
| `driving` | `maxspeed` if valid, otherwise by road type, otherwise 30 km/h | yes, see below |

For `bike` the profile also defines a 25 km/h cap, but since cycling speed does
not read `maxspeed` it is always 15 km/h and the cap never applies.

Default `driving` speeds when there is no valid `maxspeed` (km/h):

| Road type | km/h | Road type | km/h |
|---|---|---|---|
| `motorway` | 100 | `tertiary` | 40 |
| `motorway_link` | 70 | `tertiary_link` | 30 |
| `trunk` | 80 | `residential` | 30 |
| `trunk_link` | 50 | `living_street` | 15 |
| `primary` | 60 | `unclassified` | 30 |
| `primary_link` | 40 | `service` | 20 |
| `secondary` | 50 | anything else | 30 |
| `secondary_link` | 40 | | |

The stop penalty depends on the `highway` tag of the node the edge arrives at. If
the node has no known tag but is an `intersection`, the generic penalty applies.

| Arrival node | `driving` (s) | `bike` (s) |
|---|---|---|
| `traffic_signals` | 15 | 8 |
| `stop` | 4 | 3 |
| `mini_roundabout` | 3 | 2 |
| `crossing` | 3 | 2 |
| `give_way` | 2 | 1 |
| any other `intersection` | 6 | 3 |

---

## GTFS stops

| Column | Type | Meaning |
|---|---|---|
| `node_id` | text | `stop_id` in the GTFS feed |
| `stop_name` | text | Stop name |
| `station_id` | text | `stop_id` of the station the stop belongs to (`parent_station`, e.g. the station of a platform), empty if none. Stops with the same `station_id` are the platforms of one station |
| `in_area` | boolean | Whether the stop is inside the study area |
| `geometry` | Point | Stop position |

The stops are the ones the [edges](#gtfs-edges) use: every stop that starts or
ends an edge, and only those. A feed's `stops.txt` often lists stops no trip
serves (a regional stop catalogue, stations, entrances), and those are left out.
An edge that crosses the boundary ends at a stop outside the study area: that
stop is kept with `in_area = false`, so every edge has both its nodes.

## GTFS edges

One edge per pair of consecutive stops of a route, with travel time statistics
aggregated over every trip that runs it. Columns are listed with their former,
long name.

### Which trips count

By default every trip of the feed counts once, whatever days it runs: `trips`
is the number of different trips in the feed's whole calendar. A feed with
several timetables (winter and summer, Monday–Thursday and Friday) adds them
up, so `trips` is not a daily frequency.

With `gtfs_service_date` (`"2026-11-25"`) only the trips that run that day
count, as the GTFS reference defines it: the services of `calendar.txt` whose
date range holds the day and that run on its day of the week, plus the ones
`calendar_dates.txt` adds that day, minus the ones it removes. `trips` and the
per-period columns are then that day's frequencies, the schedule holds that
day's trips, and the [type of day](#by-type-of-day) columns are filled for the
day's type only (a Wednesday fills `*_wd` and leaves `*_we` empty). A feed with
no trip that day (an expired timetable, say) is not written: it appears in the
report as `no_service_on_date`, with the dates its calendar covers, and raises
a `UserWarning`. The manifest records the date as `gtfs_service_date`.

A trip defined in `frequencies.txt` ("every 10 minutes from 07:00 to 21:00") is
counted once per departure: each departure from `start_time` up to, but not
including, `end_time` is a trip of its own, with the template trip's times
between stops.

A segment that takes more than 3 hours between two consecutive stops is an error
in the feed (a time typed on the wrong hour or day): its travel time is left
empty, so it counts in `trips` but not in the travel times, and a `UserWarning`
says how many there were in the study area.

### Identification

| Column | Former name | Meaning |
|---|---|---|
| `edge_id` | — | Edge identifier: `<dataset>_<route_id>_<from_node>_<to_node>`, unique in the layer |
| `from_node` | — | Origin stop |
| `to_node` | — | Destination stop |
| `route_id` | — | Route identifier |
| `route_sh` | `route_short_name` | Short route name (e.g. `"L1"`) |
| `route_ln` | `route_long_name` | Long route name |
| `route_type` | — | GTFS `route_type` of the route, a number: 3 bus, 1 metro, 0 tram, 2 rail, or an extended code (e.g. 109 suburban railway). A feed can mix modes; each edge keeps its own |
| `length` | — | Length of the segment in metres: along the trips' shape where the feed has one (see [Length](#length)), otherwise in a straight line between the stops |
| `len_src` | `length_source` | Where `length` comes from: `shape` or `straight` |
| `geometry` | — | The piece of the trips' shape between the two stops, or a straight line where `len_src` is `straight` |

### Length

A feed may draw the path of its trips in `shapes.txt` (optional in GTFS). The
two stops of a segment are placed on its trip's shape, in the order the trip
calls at them, so a line that passes the same stop twice (a circular route)
puts each call on the right pass; `length` is the distance along the shape
between them. Trips that share a shape and stops are measured once. When the
trips of an edge follow different shapes, `length` is the median of their
segment lengths and the geometry is the most common piece.

The length is measured in a straight line between the stops (`len_src` is
`straight`) when the trip has no shape, its `shape_id` is not in
`shapes.txt`, a stop is more than 100 m from the shape (the shape is then
probably not the trip's path there), or both stops fall on the same point of
the shape. `shape_dist_traveled` is not used: feeds give it in different
units. The study area is tested on the straight segment, as for the schedule,
so drawing edges along their shapes does not change which edges are kept.

### Whole day

| Column | Former name | Meaning |
|---|---|---|
| `trips` | `trip_count` | Number of trips running the edge |
| `tts_m` | `travel_time_seconds_mean` | Mean travel time, seconds |
| `tts_md` | `travel_time_seconds_median` | Median |
| `tts_mn` | `travel_time_seconds_min` | Minimum |
| `tts_mx` | `travel_time_seconds_max` | Maximum |

### By period of the day

Default periods: morning peak 07:00–09:00, evening peak 17:00–20:00, rest of the
day everything else. They can be changed with `gtfs_peak_periods`. Periods with
names of your own get a three-letter code instead of `pam` / `ppm`: their first
three letters (`{"morning": (6, 9)}` gives `tts_m_mor`, `tm_mor_wd`…), or `p1`,
`p2`… in order when those clash. `pam`, `ppm` and `rod` always mean the default
periods. The manifest's `gtfs_period_codes` gives each period's code, e.g.
`{"morning": "mor", "rest_of_day": "rod"}`. A period runs from its start hour up
to, not including, its end hour, and may cross midnight (`{"night": (22, 6)}`);
periods cannot overlap. A trip belongs to the period of its departure from the
edge's first stop; times past midnight in the feed (`25:10:00`) count as that
hour of the day.

| Column | Former name | Meaning |
|---|---|---|
| `tts_m_pam` | `travel_time_seconds_mean_peak_am` | Mean, morning peak |
| `tts_m_ppm` | `travel_time_seconds_mean_peak_pm` | Mean, evening peak |
| `tts_m_rod` | `travel_time_seconds_mean_rest_of_day` | Mean, rest of day |
| `tts_md_pam` | `travel_time_seconds_median_peak_am` | Median, morning peak |
| `tts_md_ppm` | `travel_time_seconds_median_peak_pm` | Median, evening peak |
| `tts_md_rod` | `travel_time_seconds_median_rest_of_day` | Median, rest of day |
| `trips_pam` | `trip_count_peak_am` | Trips, morning peak |
| `trips_ppm` | `trip_count_peak_pm` | Trips, evening peak |
| `trips_rod` | `trip_count_rest_of_day` | Trips, rest of day |

### By type of day

A trip counts as weekday if its service runs on any day from Monday to Friday,
and as weekend if on Saturday or Sunday; a daily service counts in both. With
`gtfs_service_date`, only the day's own type is filled.

| Column | Former name | Meaning |
|---|---|---|
| `tts_m_wd` | `travel_time_seconds_mean_weekday` | Mean, weekday |
| `tts_m_we` | `travel_time_seconds_mean_weekend` | Mean, weekend |
| `trips_wd` | `trip_count_weekday` | Trips, weekday |
| `trips_we` | `trip_count_weekend` | Trips, weekend |

### Period × type of day

The most abbreviated ones, because the four parts do not fit in ten characters
any other way. `tm_` is mean travel time and `trp_` is number of trips.

| Column | Former name | Meaning |
|---|---|---|
| `tm_pam_wd` | `travel_time_seconds_mean_peak_am_weekday` | Mean, morning peak, weekday |
| `tm_pam_we` | `travel_time_seconds_mean_peak_am_weekend` | Mean, morning peak, weekend |
| `tm_ppm_wd` | `travel_time_seconds_mean_peak_pm_weekday` | Mean, evening peak, weekday |
| `tm_ppm_we` | `travel_time_seconds_mean_peak_pm_weekend` | Mean, evening peak, weekend |
| `tm_rod_wd` | `travel_time_seconds_mean_rest_of_day_weekday` | Mean, rest of day, weekday |
| `tm_rod_we` | `travel_time_seconds_mean_rest_of_day_weekend` | Mean, rest of day, weekend |
| `trp_pam_wd` | `trip_count_peak_am_weekday` | Trips, morning peak, weekday |
| `trp_pam_we` | `trip_count_peak_am_weekend` | Trips, morning peak, weekend |
| `trp_ppm_wd` | `trip_count_peak_pm_weekday` | Trips, evening peak, weekday |
| `trp_ppm_we` | `trip_count_peak_pm_weekend` | Trips, evening peak, weekend |
| `trp_rod_wd` | `trip_count_rest_of_day_weekday` | Trips, rest of day, weekday |
| `trp_rod_we` | `trip_count_rest_of_day_weekend` | Trips, rest of day, weekend |

### Packed summaries

| Column | Former name | Meaning |
|---|---|---|
| `days_week` | `days_of_week_summary` | Days the edge runs, `\|`-joined (`monday\|tuesday`) |
| `h_tts` | `hourly_travel_times` | Mean travel time per hour band, `"08-09:420\|09-10:395"` |
| `h_trips` | `hourly_trip_counts` | Trips per hour band, same format |

## GTFS schedule

Written only with `write_schedule=True`: one row per trip and edge, with no geometry.
It is clipped like the [edges](#gtfs-edges): it holds the segments of the trips
that touch the study area, so every row has its edge. Join it to the edges by
`edge_id`: each row matches exactly one edge, the one of its route. Each
departure of a trip defined in `frequencies.txt` is a row of its own, with
`trip_id` `<trip_id>@<departure time>` (`L1_template@07:20:00`).

`days_active` is the number of dates the trip's service runs on, as the GTFS
reference defines them: the days of the week `calendar.txt` marks between its
start and end dates, plus the dates `calendar_dates.txt` adds, minus the ones it
removes. `active_days_of_week`, `runs_weekday`, `runs_weekend` and `day_type`
describe which days of the week those are.

## NetworkX graphs (`graph.json`)

With `formats="networkx"` each network is written as one
`graph.json`: `<mode>/graph.json` for OSM and `<bus|train>/<dataset>/graph.json`
for GTFS, next to `study_area_boundary.geojson`. Each file is a NetworkX
`MultiDiGraph` in node-link JSON:

```json
{
  "directed": true,
  "multigraph": true,
  "graph": {"crs": "EPSG:4326"},
  "nodes": [{"id": 1, "x": -0.37, "y": 39.47, "node_role": "intersection"}],
  "edges": [{"source": 1, "target": 2, "key": 0, "edge_id": 10, "...": "...",
             "geometry": "LINESTRING (-0.37 39.47, -0.36 39.47)"}]
}
```

- The edge list is always under `"edges"`, whatever networkx version wrote it.
  Files written before this was fixed may use `"links"`.
- `graph.crs` is the CRS of the node `x` / `y` and of the edge geometries, the
  same as the `crs` passed to `download_network()`.
- `geometry` is WKT text.
- Several edges can join the same pair of nodes; `key` tells them apart.

| | OSM graph | GTFS graph |
|---|---|---|
| Node `id` | `node_id` (integer) | `stop_id` (text) |
| Node attributes | `x`, `y`, `node_role` | `x`, `y`, `stop_name`, `in_area` |
| Edge attributes | the 14 [OSM edge](#osm-edges) columns | the [GTFS edge](#gtfs-edges) columns, with their long names |

`from_node` / `to_node` repeat `source` / `target`. They are kept so every edge
carries the same columns as in the other formats.

A GTFS edge that crosses the study-area boundary keeps its stop outside the
area, which the stops layer drops. In the graph that stop is still a node, with
its position taken from the edge geometry and its name from the feed.

Read a file with `multimodalpy.read_graph`, which accepts either edge key
and turns `geometry` into shapely objects:

```python
from multimodalpy import read_graph

G = read_graph("output/walking/graph.json")
G.graph["crs"]                          # 'EPSG:4326'
u, v, k, attrs = next(iter(G.edges(keys=True, data=True)))
attrs["geometry"]                       # shapely LineString
```

Without multimodalpy, use networkx directly:
`json_graph.node_link_graph(json.load(f), edges="edges")`.

## Multimodal network

With `multimodal=True`, `download_network()` and `build_network()` also join the
networks of the study area into one network, in `multimodal/`: walking, bus,
train, bike and driving as the five layers of a multilayer network (Kivelä et
al. 2014), where a traveller can walk to a stop, ride, get off, walk on, board
another line, or leave a bike or a car to go on foot. It is written in every
format of `formats` (`multimodal/nodes`, `multimodal/edges`, `multimodal/graph.json`
with `networkx`) and always as `multimodal/matrix.npz` (see
[Multimodal network matrix](#multimodal-network-matrix)), the file the analyses
read. The full network repeats every street of `walking/`, `bike/` and
`driving/` and adds one column per scenario: for a large area, GeoPackage is
much smaller and faster to open than GeoJSON.

It needs a walking network (stops are reached and transfers made on foot), bus
or train, and `gtfs_service_date`: the waiting times come from the departures
of one day. Without any of them a `ValueError` is raised before anything is
downloaded or read.

### Layers and nodes (`multimodal/nodes`)

| Column | Meaning |
|---|---|
| `layer` | `walking`, `bus`, `train`, `bike` or `driving` |
| `node_id` | Street layers: the OSM node, as in the layer's own network (the same street node is in each street layer it belongs to). Transit layers: `<dataset>:<route_id>:<stop_id>`, one node per stop and line |
| `group` | Vehicle the traveller has: `none` (walking, bus, train), `bike` or `car` (driving) |
| `in_area` | `false` for the stops outside the study area that end a segment crossing its boundary |
| `dataset`, `route_id`, `route_type`, `stop_id`, `station_id` | Transit nodes: the feed, the line, its GTFS `route_type`, the stop and its station (see [GTFS stops](#gtfs-stops)) |
| `geometry` | Point |

Each line goes to the layer of its own `route_type` (rail types, as listed in
[Output layout](#output-layout), to `train`; any other to `bus`), whatever feed it
comes from: every bus line of every feed is in the `bus` layer, and a feed that
mixes modes (a metro line and a replacement bus) is split line by line. Its
single-mode folder (`bus/<dataset>/` or `train/<dataset>/`) does not change. A
line is a feed's `route_id`, so two feeds with the same `route_id` never clash.

### Edges (`multimodal/edges`)

One edge per pair of nodes (parallel edges, such as an OSM way written once per
way it was merged from, keep the minimum of each weight), the same edges as the
matrix:

| Column | Meaning |
|---|---|
| `from_layer`, `from_node`, `to_layer`, `to_node` | The two node-layers |
| `edge_type` | `street`, `transit`, `board`, `alight` or `park` |
| `dataset`, `route_id` | Transit, boarding and alighting edges: the feed and the line |
| one column per scenario | The weights below; empty (`null` in GeoJSON) where the edge can't be travelled in that scenario |
| `geometry` | Streets: the street. Transit: the GTFS edge (along the shape, see [Length](#length)). Boarding and alighting: a straight line between the stop and its walking node. Parking: a line of length zero at the node |

### Scenarios (weights)

`length` (metres) and the mean and median travel time (`tts_m`, `tts_md`,
seconds), for the whole day and for each period of `gtfs_peak_periods`
(`length_<p>`, `tts_m_<p>`, `tts_md_<p>` with the period codes, e.g. `pam`,
`ppm`, `rod`). Each scenario is one weight over the whole network:

| Edge | Time scenarios | Length scenarios |
|---|---|---|
| `street` | `tts` of the single-mode network (with the stop penalties of bike and driving) | `length` |
| `transit` | Mean or median of the trips' times between the two stops in the period (`tts_m_<p>`, `tts_md_<p>` of the GTFS edge); empty without trips | `length` of the GTFS edge; empty without trips in the period |
| `board` | Walk from the walking node to the stop (straight distance at 5 km/h) **plus half the headway**: half the length of the period divided by the departures of the line from the stop in it. Empty if the line has no departure there | Walking distance; empty without departures |
| `alight` | Walk from the stop to the walking node | Walking distance |
| `park` | `parking_seconds` of the vehicle | 0 |

The length of a period is the hours of `gtfs_hour_range` (or the whole day)
that fall in it; a trip departs from a stop in the period of its departure time.
Each trip counts once, even a circular line that calls at a stop twice.

**Boarding and alighting.** Each stop connects to its nearest walking node, if
it is within `max_access_m` (500 m by default). A stop further away can't be
boarded or left: it is listed in the manifest's `multimodal.stops_without_access`
(as `<dataset>:<route_id>:<stop_id>`) and reported with a `UserWarning`.

**Parking.** From a bike or driving node to the same node on foot, at every node
the vehicle's layer and the walking layer share: 300 s by car (looking for a
space and walking from it) and 60 s by bike (locking it) by default. Search
times vary a lot by place and time of day (Shoup 2021): set `parking_seconds`
for your area.

**Couplings.** Layers are only joined through walking: boarding, alighting and
parking. There is no edge from walking to a vehicle (a parked vehicle is not
picked up again in the stored network), between bus and train, between bike and
driving, or between two lines or feeds: a transfer is alight → walk → board, and
pays the walk and the new wait. Stops of two feeds on the same pavement connect
to the same walking node, so changing between them costs only the wait.

### Queries

`isochrones()` and `shortest_path()` take the multimodal network
(`output/multimodal`, or the output folder with `mode="multimodal"`):

- **On foot at both ends.** Origins and destinations are nodes of the walking
  layer: a `node_id` is a walking node (`1234` or `"1234"`), and a coordinate
  snaps to the nearest walking node. Stops and the streets of other layers are
  passed through, never started from or ended at.
- **Weight = scenario.** `weight` is one of the scenarios above, `tts_m` by
  default; cutoffs and thresholds are minutes for a time and metres for a
  length. `shortest_path()` gives the time and length of the same period:
  `tts_m_pam` or `tts_md_pam` with `length_pam`, `length_pam` with `tts_m_pam`
  (the mean), `tts_m` with `length`.
- **Isochrones** draw the walking edges reached, by any means; `n_nodes` counts
  walking nodes.
- **Vehicles.** Without `vehicles`, no bike or car of one's own is used: the
  network has edges to park a vehicle but none to take one. `vehicles` adds it
  for one query, as `{vehicle: where}` with `vehicle` `"bike"` or `"driving"`
  (or a synonym):
  - `"origin"`: the vehicle waits at every origin; the search also starts, at
    no cost, from the nearest node of its layer (within `max_snap_distance`).
  - a `node_id` or a coordinate: the vehicle is parked at that node, which must
    be a node of both its layer and the walking one (a coordinate takes the
    nearest such node). A pick-up edge walking → vehicle is added there, at no
    cost, so the trip may walk to it and drive or ride on.

  Either way the vehicle must be parked at a shared node (paying
  `parking_seconds`) before the destination, which is reached on foot. In the
  matrix, the pick-up edges of a query have `edge_type` `pick_up`; they are
  never written to the files.

### Limits

- **Frequencies, not timetables.** Passengers are assumed to arrive at random
  and wait half the headway; timetables are not synchronised along a trip. Half
  the headway holds for regular services; on long headways many passengers time
  their arrival instead (Ingvardson et al. 2018).
- **Common lines.** Two lines on the same corridor do not combine their
  frequencies: each has its own wait and a path takes the better one, so waits
  are overestimated where several lines serve the same stops (Chriqui & Robillard
  1975; Stewart & Byrd 2023).
- **Periods are separate scenarios.** There is no clock: a trip does not move
  from one period into the next.
- **Static street speeds**: no congestion, no turn penalties, no crowding.
- **Parking** is allowed at every shared node, with one time for the whole area.
- **A vehicle is not brought back**: a query does not require the bike or car
  to end where it was found, and a vehicle left on the way can't be picked up
  again.

The model, its notation and the literature behind it are described in the
documentation.

## Matrix (`matrix.npz`)

With `formats="matrix"` each network is written as one `matrix.npz`:
`<mode>/matrix.npz` for OSM and `<bus|train>/<dataset>/matrix.npz` for GTFS,
next to `study_area_boundary.geojson`. It is the network as a **directed sparse
adjacency matrix** in CSR (compressed sparse row) form, made for shortest-path
calculations such as isochrones: row = origin node, column = destination node,
and one value per edge for each weight.

It is built from the same final layers as the other formats, but it only keeps
what a shortest-path calculation needs. Edge geometries, `edge_id`, names and
trip counts stay in the layers.

### Contents

A `.npz` file is a zip of NumPy arrays, each under a key:

| Key | Type | Content |
|---|---|---|
| `format`, `shape`, `indptr`, `indices`, `data` | | The scipy CSR layout. `data` is the default weight again, so `scipy.sparse.load_npz` opens the file directly. |
| `w_<weight>` | float64 | One vector per weight (`w_tts`, `w_tts_m_pam`, …), aligned with `indices`. |
| `node_id` | integer (OSM) / text (GTFS) | The `node_id` of each row, as in the `nodes` layer. |
| `node_x`, `node_y` | float64 | Node position, in the CRS given in `meta`. |
| `node_in_area` | boolean | `false` for GTFS stops outside the study area (see below). |
| `node_layer` | text | Network of the node: `walking`, `bike`, `driving`, `bus/<dataset>` or `train/<dataset>`; in the [multimodal network](#multimodal-network-matrix), its layer. |
| `meta` | text | JSON metadata, see below. |
| `edge_type` | text | Multimodal network only: kind of each edge, aligned with `indices` (see below). |

No array holds Python objects, so the file is read without pickle.

### How CSR stores the edges

`indices` and every weight vector list all the edges one after another, grouped
by origin row and sorted by destination. `indptr` has one value per row plus
one: the edges leaving row `i` are at positions `indptr[i]` to
`indptr[i + 1] - 1`. Two equal values in a row mean that node has no outgoing
edges. With three nodes and the edges A→B 30 s, A→C 50 s, B→C 20 s and
C→A 45 s:

| | A (0) | B (1) | C (2) |
|---|---|---|---|
| **A (0)** | | 30 | 50 |
| **B (1)** | | | 20 |
| **C (2)** | 45 | | |

```
indptr  = [0, 2, 3, 4]
indices = [1, 2, 2, 0]
w_tts   = [30, 50, 20, 45]
```

The matrix is not symmetric: a one-way street, or different times in each
direction, is an edge in one direction only, or with a different weight in each.

### Weights

| Network | Weights | Unit | Default |
|---|---|---|---|
| walking, bike, driving | `tts`, `length` | seconds, metres | `tts` |
| bus, train | the 18 travel-time columns of the [GTFS edges](#gtfs-edges): `tts_m`, `tts_md`, `tts_mn`, `tts_mx`, `tts_m_pam`, …, `tm_rod_we` | seconds | `tts_m` |

A GTFS matrix only has the weights present in its edge layer.

### Rules

- **One entry per (origin, destination) pair.** Parallel edges (several OSM ways
  merged into one edge, several routes between the same two stops) keep the
  **minimum of each weight, taken separately**, so the minimum `tts` and the
  minimum `length` can come from different edges.
- **`inf`** means the edge exists but cannot be travelled with that weight, e.g.
  a GTFS edge with no trips in that period, or a missing value. A missing entry
  means there is no edge.
- **Zero weights are kept** as edges; shortest-path algorithms such as scipy's
  `dijkstra` treat them as free edges.
- **Self-loops are dropped**: they never shorten a path.
- **Direction.** OSM edges are already directed (a two-way street is one edge in
  each direction), so one-way streets are respected.
- **Node order.** OSM rows follow the `nodes` layer, including isolated nodes,
  which are rows with no edges. GTFS rows follow the [stops layer](#gtfs-stops),
  which already holds the stops outside the study area that end an edge crossing
  the boundary, with `node_in_area = false` (its `in_area`).

### Metadata (`meta`)

| Field | Content |
|---|---|
| `format_version` | Version of this layout: 1 for the networks of one mode, 2 for the multimodal network. |
| `layer`, `mode`, `dataset` | Network of the file (`dataset` is `null` for OSM). |
| `area` | Municipality name passed to `download_network()`. |
| `crs` | CRS of `node_x` / `node_y`, the `crs` passed to `download_network()`. |
| `weights` | Weight names and units, e.g. `[{"name": "tts", "unit": "s"}, …]`. |
| `default_weight` | Weight stored in `data`. |
| `gtfs_periods` | GTFS only: start and end hour of each peak period behind `pam` / `ppm`, e.g. `{"peak_am": [7, 9], "peak_pm": [17, 20]}`. `rod` is every other hour. |
| `gtfs_period_codes` | GTFS only: code of each period in the weight names, e.g. `{"peak_am": "pam", "peak_pm": "ppm", "rest_of_day": "rod"}`. |
| `gtfs_hour_range` | GTFS only: the `gtfs_hour_range` passed to `download_network()`, or `null`. |
| `gtfs_service_date` | GTFS only: the `gtfs_service_date` the trip counts are of (`"2026-11-25"`), or `null` when they cover the feed's whole calendar. |
| `layer_offsets` | Multimodal network only: first row of each layer, e.g. `{"walking": 0, "bus": 5120, "train": 6300, "bike": 6420, "driving": 11200}`. |
| `layer_groups` | Multimodal network only: the layers of each vehicle group. |
| `multimodalpy_version` | Version that wrote the file. |

A newer `format_version` is rejected when reading instead of being misread:
multimodalpy 1.0.0 reads versions 1 and 2. The networks of one mode are still
written as version 1, so older versions of multimodalpy read them.

### Multimodal network matrix

The multimodal network (`multimodal/matrix.npz`, format version 2) is the
**supra-adjacency matrix** of a multilayer network (Kivelä et al. 2014): every
node of every layer is a row, and the edges between layers (boarding,
alighting, parking) sit outside the diagonal blocks. It has the same arrays as
any other matrix, plus `edge_type`, and its weights are the scenarios of the
multimodal network.

**Layers and rows.** Five layers, always in this order and each in one
contiguous block of rows: `walking`, `bus`, `train`, `bike`, `driving`.
`meta["layer_offsets"]` gives the first row of each (a layer with no nodes
starts where the next one does), so the rows of a layer are from its offset to
the next layer's. A street node is in every street layer it belongs to (the
same OSM `node_id` in `walking` and `driving`, two rows); a transit node is a
stop and a line, `<dataset>:<route_id>:<stop_id>`. `node_id` is text, because
the layers mix OSM numbers and GTFS ids.

**Vehicle groups.** `meta["layer_groups"]` is `{"none": ["walking", "bus",
"train"], "bike": ["bike"], "car": ["driving"]}`: where the traveller has a
vehicle. A path only goes from a vehicle group to `none` (by parking), never
back, so the matrix is block lower-triangular by group.

**Edge types.** Given by the layers each edge joins; no other pair of layers
is joined:

| `edge_type` | From | To |
|---|---|---|
| `street` | a street layer | the same layer |
| `transit` | `bus` or `train` | the same layer (the same line) |
| `board` | `walking` | `bus` or `train` |
| `alight` | `bus` or `train` | `walking` |
| `park` | `bike` or `driving` | `walking`, at the same node |

There is no edge from walking to a vehicle (a parked vehicle is not picked up
again in the stored network), between bus and train, between bike and driving,
or between two lines: a transfer is alight → walk → board. Parallel edges keep
the minimum of each weight, as in any matrix; zero weights (the length of
parking) are edges.

### Reading

`multimodalpy.read_matrix` takes the file or its folder and returns the matrix
of one weight as a `scipy.sparse.csr_array`, the node table and the metadata:

```python
from scipy.sparse.csgraph import dijkstra

from multimodalpy import read_matrix

data = read_matrix("output/walking")              # default weight: tts
data.meta["crs"]                                  # 'EPSG:4326'
origin = data.nodes.index[data.nodes["node_id"] == 1234][0]
seconds = dijkstra(data.matrix, indices=origin, limit=600)
reached = data.nodes[seconds <= 600]              # nodes within 10 minutes

peak = read_matrix("output/bus/<dataset>", weight="tm_pam_wd")
```

Without multimodalpy, `scipy.sparse.load_npz(path)` returns the default weight
and `numpy.load(path)` every array.

The functions of `multimodalpy.analysis` (`isochrones`, `shortest_path`) work on
this matrix, and turn every other format into it first.

---

## From study area to data

**Municipality → polygon.** The name is looked up in the boundaries file in
increasingly loose steps, and the first step with a hit decides: the whole name,
one part of a bilingual name (`Elche` → `Elx/Elche`), whole words inside a name
(`Castellón` → `Castelló de la Plana/Castellón de la Plana`, not `Castellonet`),
any substring, and finally a small typo (at least 80% similar, a swap of two
adjacent letters counting as one edit). Accents and case are ignored.

The rows found must be **one** municipality (same `NATCODE`); a municipality
drawn as several polygons is dissolved into one. If a name matches several
different municipalities (`Castejón` exists in Cuenca and Navarra, `Alcalá` is in
16 names), the lookup fails with `AmbiguousAreaError` listing them, instead of
merging them into one area spanning several provinces. Pass `province=` (name or
INE code) or `area_code=` (5-digit INE code or full `NATCODE`) to choose. Matches
looser than an official name emit a `UserWarning` naming the area picked, and so
do the 7 non-municipal territories in the file (Gibraltar, Isla del Perejil, …),
which belong to no province.

The default file covers peninsular Spain, the Balearic Islands, Ceuta and
Melilla, **not the Canary Islands**.

**Your own polygon → provinces and municipalities.** With `boundaries_path`, the
file's polygons are the study area, merged into one whatever their columns.
The file must define its CRS; any one is accepted and converted. The area is
crossed with the municipal boundaries, measuring areas in an equal-area CRS
(EPSG:3035):

- a **province** counts when it holds at least **5%** of the area, and its GTFS
  feeds are downloaded. A polygon drawn along municipal lines, but with another
  precision, grazes the neighbouring municipalities; without a minimum, each
  sliver would add a province to the download;
- a **municipality** is listed when at least 5% of it is inside the area, or
  it holds at least 5% of the area (a small area inside a large municipality);
- if more than 5% of the area is outside the municipal boundaries (the sea,
  Portugal), a `UserWarning` says so, since the NAP has no bus or train data
  there;
- if no province holds 5% of the area, it is treated as an **area outside
  Spain**: no provinces and no municipalities (with a `UserWarning` when part
  of it is in Spain).

**An area outside Spain** (anywhere else, including the Canary Islands, which
the municipal boundaries don't cover) is a study area like any other: its
streets come from OpenStreetMap (a Geofabrik extract of its region, Overpass or
`osm_pbf`), its bus and train only from `gtfs_feeds`, since the NAP is not
asked (no API key is needed), and the manifest's `provinces` and
`municipalities` are empty. Without `gtfs_feeds`, bus and train are skipped with
a `UserWarning` and `gtfs_status` says why. The equal-area CRS above
(EPSG:3035) is only used for areas that overlap the municipal boundaries.

OSM is downloaded and GTFS clipped with the user's polygon, not with the
municipalities'. `area_code` and `province` only apply to a search by name.

**Street data: Geofabrik or Overpass.** With `osm_source="geofabrik"` (the
default), the area osmnx would download (the study area, or the convex hull of
its parts with `connect_parts`, plus the 500 m osmnx adds around it before
cutting the network) chooses the Geofabrik extracts: the smallest single extract
that contains it (an extract counts as containing it when less than 0.1% of it
lies outside, e.g. a strip of sea), unless a few smaller extracts cover it
together for fewer bytes, chosen greedily by area added per byte. Only
Geofabrik's extracts are used: they are cut so that every way crossing their
edge is whole. The extracts are cropped to that area plus 200 m with pyrosm (a
way with a node inside is kept whole, with all its nodes), and the ways with a
`highway` tag are read with osmium as an Overpass answer. Each network is then
built from the ways that pass osmnx's filter for its mode, through the steps of
`osmnx.graph_from_polygon` (graph of the widened area, simplification, cut to
the area), so it is the network Overpass gives for the same data.
`build_network(osm_pbf=...)` does the same with your file instead of the
extracts.

**Boundary buffer.** The exported `study_area_boundary` is always the exact
municipal boundary. `buffer_m` (default 0) widens only the area used to download
OSM and clip GTFS, so streets and routes crossing the boundary are not cut. OSM
streets with at least one end inside the area are kept (`truncate_by_edge`).

**Municipalities in several parts.** Some municipalities are several separate
polygons, e.g. Donostia/San Sebastián and its exclaves. Downloading only inside
them leaves the walking, bike and driving networks split into islands, because
the roads between the parts run through neighbouring municipalities. With
`connect_parts=True` (the default) the network is downloaded once over the
convex hull of the parts plus 1 km, cut to the municipality as usual, and the
shortest roads (by length) from the largest part to each other part and back
are added; both directions are needed because of one-way streets. Only those
roads are added, marked `connector=True`. Parts are numbered from 1, the largest;
a part with streets but no road to the others within that area (an island, say)
stays disconnected, is listed in the manifest's `unconnected_parts` and raises a
`UserWarning`. Single-polygon municipalities are downloaded exactly as before.

**Municipality → GTFS feeds.** The NAP endpoint `/conjunto-dato/region/{id}`
only accepts **INE province codes, 1 to 52**. The `/region` listing also returns
about 8,300 municipality and autonomous-community entries that share the same id
space: the municipality ones return 404, and the autonomous-community ones fall
inside the province range and silently return **another province's data**. So
the province is never matched by name. It is read from the boundary's
`NATCODE`, shaped `<2 country><2 region><2 province><5 municipality>`, and used
directly as the region id. A study area spanning several provinces downloads
the feeds of each one; a feed published for several of them (Renfe) is
downloaded once.

## Known limitations

- In the **networkx** export, GTFS graphs keep the long attribute names
  (`trip_count`, `travel_time_seconds_mean`, …), since JSON has no name length
  limit. OSM graphs follow the edge schema above.
- `lanes` is still exported as text and can hold `;`-joined values.
- In the **networkx** export, OSM node ids are integers and GTFS node ids are
  text, so the graphs cannot be joined on node id as they are.
- In the **matrix** export, the routes between the same two stops are merged
  into one GTFS edge with the fastest time, and waiting times, frequencies and
  transfers are not modelled: a GTFS matrix gives in-vehicle travel times only.
- With `gtfs_service_date`, the trips counted are those of that day's services,
  including their times past midnight (`25:10:00` is 01:10 the next morning).
  The trips of the previous day's services that run after midnight are not
  counted on the date, as most GTFS tools do.
- The OSM edges are one row per OSM way (see [OSM edges](#osm-edges)): an edge
  merged from several ways is written once per way, so adding up `length`
  counts it more than once.

## Abbreviations

| Abbreviation | Meaning |
|---|---|
| `tts` | travel time in seconds |
| `tm` | mean travel time (four-part columns) |
| `trips`, `trp` | number of trips |
| `m`, `md`, `mn`, `mx` | mean, median, minimum, maximum |
| `pam`, `ppm`, `rod` | morning peak, evening peak, rest of day (other periods: see `gtfs_period_codes`) |
| `wd`, `we` | weekday, weekend |
| `h_` | per hour band |
| `sh`, `ln` | short name, long name |
| `raw` | original OSM value, not normalised |
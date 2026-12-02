# Outside Spain: Almada, in the Lisbon metropolitan area

multimodalpy works anywhere: a polygon gives the study area, Geofabrik the
streets, and the GTFS feeds you choose the bus and train. This tutorial builds
the multimodal network of Almada, south of Lisbon across the Tagus, with the
buses of [Carris Metropolitana](https://www.carrismetropolitana.pt), which runs
the buses of most of the Lisbon metropolitan area.

No API key is needed: the NAP is only asked for areas in Spain.

## 1. The study area

Any polygon works. Here Almada's boundary comes from OpenStreetMap, through
osmnx's geocoder (which asks Nominatim):

```python
import osmnx as ox

almada = ox.geocode_to_gdf("Almada, Portugal")
almada[["geometry"]].to_file("almada.geojson")
```

A polygon drawn by hand in QGIS, or one from an official source, works just as
well. multimodalpy finds no Spanish province in it:

```python
import multimodalpy as mmp

area = mmp.find_area(boundaries_path="almada.geojson")
area[["area_name", "prov_codes", "mun_codes"]]   # almada, [], []
```

## 2. Downloading the networks

Carris Metropolitana publishes its GTFS feed at
`https://api.carrismetropolitana.pt/gtfs` (see its
[GTFS repository](https://github.com/carrismetropolitana/gtfs) for the
licence). It is given with `gtfs_feeds`, named after the output folder:

```python
manifest = mmp.download_network(
    boundaries_path="almada.geojson",
    modes=["walking", "bus", "bike", "driving"],
    gtfs_feeds={"carris_metropolitana": "https://api.carrismetropolitana.pt/gtfs"},
    gtfs_service_date="2026-12-02",   # inside the feed's calendar
    multimodal=True,
    buffer_m=500,
    output_dir="almada",
)
manifest["osm_extracts"]   # Geofabrik's extract of Portugal
manifest["gtfs_report"]
```

- The streets come from Geofabrik's extract of Portugal, chosen because it holds
  the area, downloaded once and cached.
- The whole feed is downloaded, then clipped to the area: only the lines that
  serve Almada stay, with their stops just outside it.
- `gtfs_service_date` must be a day the feed runs: a date outside its calendar
  is reported as `no_service_on_date` in `gtfs_report.csv`, and the multimodal
  network then has streets only.

Other operators are added to the same dictionary: the river ferries, the
tram of the south bank or the trains each publish their own GTFS feed, and the
multimodal network puts every bus line in its `bus` layer and every tram, metro
or rail line in `train`, whatever feed it comes from.

## 3. Isochrones and paths

From Almada's ferry pier at Cacilhas, at the morning peak (7–9 h), on foot and
by bus:

```python
cacilhas = (-9.1478, 38.6876)

areas = mmp.isochrones(
    "almada/multimodal", cacilhas, [10, 20, 30], weight="tts_m_pam"
)
areas.explore(column="cutoff")
```

And to Costa da Caparica's beach, by bus or with a bike waiting at the pier:

```python
beach = (-9.2380, 38.6420)

by_bus = mmp.shortest_path(
    "almada/multimodal", cacilhas, beach, None, weight="tts_m_pam"
)
by_bike = mmp.shortest_path(
    "almada/multimodal", cacilhas, beach, None, weight="tts_m_pam",
    vehicles={"bike": "origin"},
)
by_bus[["time_min", "length_m"]], by_bike[["time_min", "length_m"]]
```

The bike's trip ends locking it near the beach (one minute by default,
`parking_seconds`) and walking the last metres.

## 4. Without feeds

Asked for bus or train with no `gtfs_feeds`, an area outside Spain gets its
streets and a warning: the NAP has no feeds for it, and `manifest["gtfs_status"]`
says to give them with `gtfs_feeds`.

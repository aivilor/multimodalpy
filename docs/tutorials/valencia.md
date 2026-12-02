# The Valencia metropolitan area

This tutorial builds the multimodal network of the Valencia metropolitan area
(the city and the municipalities around it) and uses it to compare how far
people get by public transport and by car in the morning peak.

You need a [NAP API key](../installation.md#bus-and-train-in-spain-the-nap-api-key)
in the `NAP_API_KEY` environment variable or a `.env` file. The whole run takes
some minutes, most of them downloading.

## 1. The study area

The area is that of the *Pla d'Acció Territorial de l'Àrea Metropolitana de
València* (PATEVAL), published by the Institut Cartogràfic Valencià (ICV). Its
polygon is downloaded from the ICV's map service and saved as a GeoJSON file:

```python
import geopandas as gpd
import requests

ICV = (
    "http://carto.icv.gva.es/arcgis/rest/services/"
    "tm_infraestructuras/ordenacion_territorial/MapServer/56/query"
)
answer = requests.post(
    ICV,
    data={
        "where": "1=1",
        "outFields": "*",
        "returnGeometry": "true",
        "outSR": 25830,
        "f": "geojson",
    },
    timeout=60,
)
answer.raise_for_status()
pateval = gpd.read_file(answer.text).set_crs(25830, allow_override=True)
pateval.to_file("pateval.geojson")
```

The polygon is © Institut Cartogràfic Valencià, Generalitat, under the CC BY
4.0 licence: credit it in maps and papers made with it.

Before downloading anything, check what multimodalpy makes of it:

```python
import multimodalpy as mmp

area = mmp.find_area(boundaries_path="pateval.geojson", area_name="Valencia")
area[["prov_names", "mun_names"]]
```

The area lies in the province of Valencia, whose NAP feeds will be downloaded,
and lists its municipalities.

## 2. Downloading the networks

```python
manifest = mmp.download_network(
    boundaries_path="pateval.geojson",
    area_name="Valencia",
    modes=["walking", "bus", "train", "bike", "driving"],
    gtfs_service_date="2026-12-02",   # a Wednesday
    multimodal=True,
    buffer_m=500,
    formats="geopackage",
    output_dir="AMV",
)
```

- `buffer_m=500` widens the area by 500 m, so streets and lines crossing its
  edge are not cut there; the exported boundary stays exact.
- The streets come from Geofabrik's extract of the Valencian Community,
  downloaded once and cached; `manifest["osm_extracts"]` and
  `manifest["osm_data_date"]` say which one and how recent.
- Bus and train come from every NAP feed of the province: the city buses
  (EMT), Metrovalencia, Renfe's commuter trains, the interurban buses and
  others. `gtfs_service_date` keeps the trips that run on that day, which give
  the frequencies and waits of the multimodal network.
- `formats="geopackage"` writes every layer in `AMV/valencia.gpkg`; the
  multimodal network is also written as `AMV/multimodal/matrix.npz`, the file
  the analyses read.

What happened to each feed is in `AMV/gtfs_report.csv`:

```python
import pandas as pd

report = pd.read_csv("AMV/gtfs_report.csv")
report[["dataset", "status", "routes", "stops", "edges"]]
manifest["multimodal"]["layers"]   # nodes per layer
```

A feed reported as `nothing_in_area` serves other parts of the province, and
`no_service_on_date` has no trips on 2 December. Feeds published outside the
NAP are added with `gtfs_feeds`; the Generalitat's interurban bus feed on
`gvinterbus.gva.es`, for instance, is already the NAP's dataset 1325, so adding
it would only be reported as a `duplicate`.

## 3. Looking at the networks

Every layer is in the GeoPackage:

```python
import geopandas as gpd

walking = gpd.read_file("AMV/valencia.gpkg", layer="osm_walking_edges")
metro = gpd.read_file("AMV/valencia.gpkg", layer="gtfs_metrovalencia_edges")
multimodal_edges = gpd.read_file("AMV/valencia.gpkg", layer="multimodal_edges")
multimodal_edges["edge_type"].value_counts()
```

The GTFS layers are named after their dataset: see `report["dataset"]` for the
names in your download. In QGIS, open `valencia.gpkg` and add the layers you
want.

## 4. Isochrones: public transport against the car

From the Plaça de l'Ajuntament, in the city centre, at the morning peak (7–9 h,
scenario `tts_m_pam`):

```python
centre = (-0.3763, 39.4699)

by_transit = mmp.isochrones(
    "AMV/multimodal", centre, [15, 30, 45], weight="tts_m_pam"
)
by_car = mmp.isochrones(
    "AMV/multimodal", centre, [15, 30, 45], weight="tts_m_pam",
    vehicles={"driving": "origin"},
)

by_transit["area_km2"] = by_transit.to_crs(25830).area / 1e6
by_car["area_km2"] = by_car.to_crs(25830).area / 1e6
pd.DataFrame({"transit": by_transit["area_km2"], "car": by_car["area_km2"]},
             index=by_transit["cutoff"])
```

Both start and end on foot. With `vehicles={"driving": "origin"}`, the trip may
also drive from the start and must park (5 minutes by default,
`parking_seconds`) before walking to its destination; it can also leave the car
and take the metro. Mapping both shows where public transport competes with
the car:

```python
ax = by_car.iloc[::-1].plot(column="cutoff", alpha=0.4, figsize=(8, 8))
by_transit.iloc[::-1].boundary.plot(ax=ax, color="black", linewidth=0.5)
```

## 5. Travel times between municipalities

A table of morning travel times from the centres of three municipalities to
the Universitat Politècnica de València's Vera campus, without drawing the
paths:

```python
origins = {
    "Paterna": (-0.4405, 39.5025),
    "Torrent": (-0.4652, 39.4370),
    "Burjassot": (-0.4136, 39.5097),
}
upv = (-0.3445, 39.4810)

table = mmp.shortest_path(
    "AMV/multimodal", list(origins.values()), upv, None,
    weight="tts_m_pam", geometry=False,
)
table.insert(0, "from", list(origins))
table[["from", "time_min", "length_m", "n_edges"]]
```

`threshold=None` keeps every pair with a path, in the order of the origins. A
point further than 250 m from the walking network (`max_snap_distance`) raises
a `ValueError` saying how far it is. The median scenario
(`weight="tts_md_pam"`) is less sensitive to a few slow trips, and
`vehicles={"driving": "origin"}` gives the same table by car.

## 6. Doing it again, offline

The street networks and the GTFS zips (`AMV/gtfs_zips/`) are kept, so another
date or other periods need no download:

```python
mmp.build_network(
    source_dir="AMV",
    boundaries_path="pateval.geojson",
    area_name="Valencia",
    gtfs_service_date="2026-12-05",   # a Saturday
    buffer_m=500,
    multimodal=True,
    formats="geopackage",
    output_dir="AMV_saturday",
)
```

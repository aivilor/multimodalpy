# Getting Started

## What multimodalpy does

multimodalpy turns open data into transport networks you can analyse, in three
steps:

1. **A study area.** The name of a Spanish municipality (`"Valencia"`), or a
   polygon of your own anywhere (`boundaries_path="my_area.geojson"`).
2. **Its networks.** One network per mode, with the same columns in all of
   them: walking, bike and driving from OpenStreetMap, bus and train from GTFS
   feeds. With `multimodal=True`, all of them are also joined into **the
   multimodal network**, where trips combine walking, public transport and a
   bike or car of one's own.
3. **Analysis.** Isochrones and shortest paths on any of them, or your own
   analysis on the files: GIS layers, NetworkX graphs or sparse matrices.

## Key ideas

**Single-mode networks.** Each mode is a directed network of nodes and edges.
Street edges carry a `length` in metres and a travel time `tts` in seconds for
that mode. Bus and train edges join consecutive stops of a line and carry the
number of trips and their travel times, for the whole day and for each period
of the day: by default the morning peak (7–9 h, code `pam`), the evening peak
(17–20 h, `ppm`) and the rest of the day (`rod`); see
[periods](user-guide/data-schema.md#by-period-of-the-day).

**The multimodal network.** The five networks become the layers of one network
(walking, bus, train, bike, driving). A stop is boarded and left on foot, and
boarding waits half the time between departures of the line; a change of line
is get off → walk → board. A bike or car can be parked at any street node to go
on on foot. Its weights are **scenarios**: `length`, and the mean (`tts_m`) and
median (`tts_md`) travel time for the whole day or a period (`tts_m_pam` for
the morning peak). See
[The multimodal network](user-guide/multimodal-network.md).

**The service date.** Bus and train frequencies come from one day's timetable,
`gtfs_service_date`: the multimodal network needs it, and the bus and train
networks are more meaningful with it.

**The manifest.** Every call writes `manifest.json` next to the networks, and
returns it: the files written, where the data came from (Geofabrik extract,
GTFS feeds, data dates) and anything that went wrong, such as a feed that
could not be used.

## A first analysis

Download the networks of València with its multimodal network. Bus and train
need a [NAP API key](installation.md#bus-and-train-in-spain-the-nap-api-key):

```python
import multimodalpy as mmp

manifest = mmp.download_network(
    "Valencia",
    modes=["walking", "bus", "train", "bike", "driving"],
    gtfs_service_date="2026-12-02",  # a Wednesday
    multimodal=True,
    output_dir="valencia",
)
manifest["files"]
```

The streets come from the Geofabrik extract of the Valencian Community
(downloaded once, then cached), and bus and train from the NAP feeds of the
province: EMT, Metrovalencia, Renfe and others. The folder holds one subfolder
per network, `multimodal/` among them.

Where can you get in 15 and 30 minutes from the city centre in the morning peak,
on foot and by public transport?

```python
centre = (-0.3763, 39.4699)  # longitude, latitude (the network's CRS)
areas = mmp.isochrones(
    "valencia/multimodal", centre, [15, 30], weight="tts_m_pam"
)
areas.explore()
```

And how long does it take to the Malvarrosa beach, on foot and by public
transport, or with a car waiting at the start?

```python
beach = (-0.3230, 39.4790)
by_transit = mmp.shortest_path(
    "valencia/multimodal", centre, beach, None, weight="tts_m_pam"
)
by_car = mmp.shortest_path(
    "valencia/multimodal", centre, beach, None, weight="tts_m_pam",
    vehicles={"driving": "origin"},
)
by_transit[["time_min", "length_m"]], by_car[["time_min", "length_m"]]
```

The same download from the command line:

```bash
multimodalpy --area Valencia --modes walking bus train bike driving \
    --gtfs-service-date 2026-12-02 --multimodal --output-dir valencia
```

## FAQ

**Do I need an API key?** Only for Spain's bus and train feeds, from the NAP:
see [Installation](installation.md#bus-and-train-in-spain-the-nap-api-key).
Streets, feeds you give yourself and areas outside Spain need none.

**Can I use it outside Spain?** Yes. Give your polygon as `boundaries_path` and
the area's GTFS feeds as `gtfs_feeds`; the streets come from Geofabrik, which
covers the world. See [Study area](user-guide/study-area.md) and the
[Almada tutorial](tutorials/almada.md).

**Which date should I choose?** An ordinary weekday inside the period every
feed covers, such as a Wednesday outside holidays. A feed with no trips that day
is reported in `gtfs_report.csv` as `no_service_on_date`.

**Why is there no bus or train in my output?** The manifest's `gtfs_status`
and `gtfs_report.csv` say why: no key, no feed for the area, no service on the
date, or a feed that failed.

**It took long, and the next run is faster: why?** The municipal boundaries
and the Geofabrik extracts are downloaded once and cached; a region's extract
is downloaded again only when Geofabrik has a newer one. Use
`build_network()` to process again files you already have, without
downloading: see [Data sources](user-guide/data-sources.md).

**Where are the columns explained?** In the
[Data schema](user-guide/data-schema.md).

**How do I cite it?** See
[Citing multimodalpy](further-reading.md#citing-multimodalpy).

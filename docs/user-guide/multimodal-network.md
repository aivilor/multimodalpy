# The multimodal network

The multimodal network is a single directed network in which a trip can
combine walking, bus, train, a bike and a car, as people travel:

- walk to a stop, **wait** for the line, ride, get off and walk on;
- **change lines**: get off, walk (perhaps to another stop or another
  operator's), wait for the next line;
- ride a **bike** or drive a **car** of one's own, park it and go on on foot.

Each mode is a **layer**, and moving between layers is an edge with a cost:
boarding, getting off or parking. The network is written as GIS layers, as a
NetworkX graph and as a sparse matrix, and [isochrones and shortest
paths](analysis.md) run on it directly.

## Building it

Pass `multimodal=True` to `download_network()` or `build_network()`:

```python
import multimodalpy as mmp

manifest = mmp.download_network(
    "Valencia",
    modes=["walking", "bus", "train", "bike", "driving"],
    gtfs_service_date="2026-12-02",
    multimodal=True,
    output_dir="valencia",
)
manifest["multimodal"]  # nodes per layer, feeds, scenarios, stops without access
```

It needs:

- a **walking** network: stops are reached and transfers made on foot;
- **bus or train** (from the NAP or `gtfs_feeds`);
- a **service date**, `gtfs_service_date`: the waits come from that day's
  departures.

Bike and driving are optional layers. Without any requirement a `ValueError` is
raised before anything is downloaded. The single-mode networks are written as
usual, and the multimodal one in `multimodal/`, in every format of `formats`
and always as `multimodal/matrix.npz`, the file the analyses read.

Two options shape it:

| Option | Default | What it sets |
|---|---|---|
| `parking_seconds` | `{"driving": 300, "bike": 60}` | Time to park each vehicle and walk away (looking for a space and walking from it; locking the bike). Search times vary a lot between places and times of day: set your own. |
| `max_access_m` | `500` | The furthest a stop may be from the walking network, in metres. A stop further away can't be boarded and is listed in the manifest. |

## Layers and nodes

The layers are, in this order, `walking`, `bus`, `train`, `bike` and
`driving`:

- **Street layers** have the nodes and edges of their single-mode network. The
  same street node (an OSM node) appears in each street layer it belongs to.
- **Transit layers** have one node per stop *and line*,
  `<dataset>:<route_id>:<stop_id>`, so each line has its own boarding point
  and its own wait at each stop. Each line goes to the layer of its own GTFS
  `route_type`: every bus line of every feed is in `bus`, every metro, tram or
  rail line in `train`, and a feed that mixes modes is split line by line.
  Several feeds per layer are normal (a city's buses, the interurban buses, the
  metro, the railway).

## Edges and their costs

| Edge | From → to | Travel time | Length |
|---|---|---|---|
| `street` | within a street layer | the single-mode `tts` | `length` |
| `transit` | consecutive stops of a line | mean or median of the trips' times | along the line's shape |
| `board` | walking node → stop of a line | walk to the stop **+ half the headway** | walk |
| `alight` | stop of a line → walking node | walk from the stop | walk |
| `park` | bike or driving node → same node on foot | `parking_seconds` | 0 |

Each stop connects to its nearest walking node within `max_access_m`; walking is
5 km/h. The headway is the length of the period divided by the departures of
the line from that stop. There are no other edges: no direct changes between
lines, feeds or layers (a change is get off → walk → board), and none from
walking to a vehicle. A bike or car is only used when a query says where it is
([`vehicles`](analysis.md#vehicles)).

## Scenarios

The weights are **scenarios**, each a complete set of costs for the whole
network:

- `length`, in metres;
- `tts_m` and `tts_md`: the mean and median travel time over the day, in
  seconds;
- the same for each period of the day: `length_<p>`, `tts_m_<p>` and
  `tts_md_<p>`, with the period codes `pam` (morning peak, 7–9 h), `ppm`
  (evening peak, 17–20 h) and `rod` (rest of the day) by default, or those of
  your own `gtfs_peak_periods`.

A line with no departures in a period can't be boarded in that period's
scenarios: its edges are infinite there (empty in the GIS layers). The
analyses take a scenario as `weight`, `tts_m` by default.

## Limits

The network is **frequency-based**: passengers arrive at random and wait half
the time between departures, and timetables are not synchronised along a trip.
That holds for regular services; on long headways people time their arrival
instead. Two lines on the same corridor don't combine their frequencies, so the
wait is overestimated where several lines serve the same stops. Periods are
separate scenarios (a trip does not move from one into the next), street speeds
are static, and parking takes the same time everywhere in the area.

[The model](multimodal-model.md) states all this formally, with the literature
behind each choice. The [Data schema](data-schema.md#multimodal-network)
describes every column and file, and the
[multimodal network matrix](data-schema.md#multimodal-network-matrix) its
storage.

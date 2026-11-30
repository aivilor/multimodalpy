# Analysis

`isochrones()` and `shortest_path()` work on any network multimodalpy writes:
walking, bike, driving and the multimodal network. They read it in any output
format (an output folder with `mode=`, a network folder, a `matrix.npz`,
`graph.json` or GeoPackage file, or what `read_matrix()` and `read_graph()`
return); `matrix.npz` is the fastest. Points are a `node_id` or coordinates in
the network's CRS, snapped to the nearest node within `max_snap_distance`
metres (250). A bus or train network alone is refused: it has no walking
access, waits or transfers, which only the multimodal network has.

## Isochrones

The area reachable from one or more origins within each cutoff:

```python
import multimodalpy as mmp

areas = mmp.isochrones(
    "output",                     # output folder of download_network()
    origins=(-0.3763, 39.4699),   # (x, y) in the network's CRS, or a node_id
    cutoffs=[5, 10, 15],          # minutes
    mode="walking",
)
areas.to_file("isochrones.geojson")
```

One polygon per origin and cutoff, in the network's CRS. By default
(`method="edges"`) the area is a band of `buffer_distance` metres (25) along the
streets reached, so it follows the street network; `method="hull"` draws a
concave hull around them instead, faster when most of the network is reached.
With a length as `weight` the cutoffs are metres. `merge_origins=True` gives one
area reachable from the nearest of several origins.

## Shortest paths

The shortest path from every origin to every destination within a threshold:

```python
paths = mmp.shortest_path(
    "output",
    origins=[(-0.3763, 39.4699)],
    destinations=[(-0.3546, 39.4562), (-0.3881, 39.4789)],
    threshold=30,                 # minutes; None keeps every pair with a path
    mode="walking",
)
paths[["origin", "destination", "time_min", "length_m"]]
```

One row per pair within the threshold, with the travel time (`time_min`) and
length (`length_m`) of the path whatever it minimises, its number of edges and
the path as a line. `geometry=False` skips drawing the paths, much faster for
large origin–destination tables.

## On the multimodal network

On the [multimodal network](multimodal-network.md) a trip starts and ends on
foot: origins and destinations are walking nodes (a `node_id` is a walking
node, a coordinate snaps to the nearest one), and it may board and leave buses
and trains on the way. `weight` is a scenario, `tts_m` (the mean daily time) by
default:

```python
morning = mmp.isochrones(
    "output/multimodal", (-0.3763, 39.4699), [15, 30], weight="tts_m_pam"
)
trips = mmp.shortest_path(
    "output/multimodal", (-0.3763, 39.4699), (-0.3230, 39.4790), None,
    weight="tts_md_pam",
)
```

Isochrones draw the walking network reached, by any means; stops and lines are
not drawn. Shortest paths report the time and length of the same period as the
weight: `tts_md_pam` gives `length_pam` metres, and `length_pam` gives
`tts_m_pam` minutes.

### Vehicles

Without `vehicles`, no bike or car of one's own is used: on foot and by bus and
train only. `vehicles` puts one on the network for that query, as
`{vehicle: where}`:

```python
# A car waiting at the origin: the trip may start driving.
mmp.shortest_path("output/multimodal", origin, destination, None,
                  vehicles={"driving": "origin"})

# A bike parked at a node (or the nearest node to a coordinate): the trip may
# walk there, pick it up and ride on.
mmp.isochrones("output/multimodal", origin, [20],
               vehicles={"bike": 123456789})
```

Either way, the vehicle is parked at a node it shares with the walking network
before the destination, reached on foot, paying `parking_seconds`. A query does
not require the vehicle to end where it was found.

## Your own analysis: the matrix

`formats="matrix"` writes each network as one `matrix.npz`, a directed sparse
adjacency matrix (CSR) with one vector per weight. Read it with `read_matrix()`
and pass it to scipy:

```python
from scipy.sparse.csgraph import dijkstra

data = mmp.read_matrix("output/walking")
origin = data.nodes.index[data.nodes["node_id"] == 1234][0]
seconds = dijkstra(data.matrix, indices=origin, limit=600)
```

`read_graph()` gives the same network as a NetworkX graph. See the
[Data schema](data-schema.md#matrix-matrixnpz) for the format.

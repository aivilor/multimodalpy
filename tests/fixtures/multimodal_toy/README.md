# Multimodal test network

A small multimodal network built by hand, with its expected result worked
out from the model of the multimodal network (v1.0.0, issue #70). The tests
in `tests/test_multimodal_spec.py` build it with `build_network` and compare
the output with `expected.json`.

`make_toy.py` writes every file in this folder. Edit the script, not the
files, and run it from the repository root:

```
python tests/fixtures/multimodal_toy/make_toy.py
```

`expected.json` is computed in that script straight from the formulas below,
without multimodalpy, so the library is checked against an independent
result. `test_expected_results_are_up_to_date` fails if the file and the
script disagree.

## Build options

| Option | Value |
|---|---|
| `gtfs_service_date` | `2026-11-25` (a Wednesday) |
| `gtfs_hour_range` | `(6, 10)`: the day lasts 4 h = 14 400 s |
| `gtfs_peak_periods` | `{"morning": (7, 9)}`: code `mor`, 2 h = 7200 s |
| rest of day | code `rod`: 06–07 and 09–10, 2 h = 7200 s |
| walking speed | 5 km/h = 1.3889 m/s |
| parking | 300 s by car, 60 s by bike |
| maximum access distance | 500 m |

Scenarios (weights): `length`, `length_mor`, `length_rod`, `tts_m`,
`tts_md`, `tts_m_mor`, `tts_md_mor`, `tts_m_rod`, `tts_md_rod`. Names
without a period are the whole day.

## Streets (`osm/`)

A grid of two rows and four columns, about 860 m between columns and 556 m
between rows, near València. Node ids are `1000 + 10 × row + column`:

```
        2001 (footway end, walking only)
          |
1010 — 1011 — 1012 — 1013          row 1
 |      |      |      |
1000 — 1001 — 1002 — 1003 — 3001   row 0 (3001: motorway link, driving only)
```

| Layer | Streets |
|---|---|
| walking | every street both ways, plus the footway 1012–2001 |
| bike | every street both ways |
| driving | every street both ways except row 1, one-way eastbound; plus the motorway link 1003–3001 |

So the parking nodes, shared by the vehicle layer and the walking layer, are
the eight grid nodes for both bike and driving: 2001 has no vehicles and
3001 has no walkers.

Street weights are not written in `expected.json`: in the multimodal network
they must be those of the single-mode network of the same build (`length`
for the length scenarios, `tts` for the time scenarios; `tts` already
includes the stop penalties of bike and driving).

## Transit (`gtfs/`)

Three feeds; every trip runs on weekdays (`WD`) unless said otherwise.

| Feed | Line | Type | Stops | Shape | Trips (start) | Seconds between stops |
|---|---|---|---|---|---|---|
| `bus_a` | `1` | bus | A1–A2–A3–A4 on row 0 | yes, bends north between A2 and A3 | 06:30, 07:00, 07:30, 08:00, 08:30, 09:30, 11:00 | 120, 180, 120 (the 08:30 trip: 120, 300, 120) |
| `bus_a` | `1` | | | | 07:45 at weekends only | 60, 60, 60 |
| `bus_a` | `C` | bus | A2–A3–A5–A2–A1 (calls at A2 twice) | yes, straight pieces | 07:15, 08:15 | 100 each |
| `bus_b` | `1` | bus | B1–B2–B3–B4 | no `shapes.txt` | 07:10, 07:40, 08:10, 09:10 | 150, 90, 200 |
| `mixed` | `M` | metro (1) | M1–M2–M3 on row 1 | yes, straight | every 10 min, 06:00–09:50 (24) | 60, 120 |
| `mixed` | `R` | bus (3) | M1–M3 | no | 07:05, 08:05 | 400 |

Stops are on grid nodes except two: A5 is 0.0001° north of 1011 (11.10 m),
and B4 is 0.008° east of 1013 (688 m, beyond the 500 m limit). B1 is on the
same pavement as A3 (node 1002), in another feed. Both feeds have a line
`1`: their nodes must not clash.

The 11:00 trip is outside the hour range and the weekend trip does not run
on the service date: neither counts anywhere.

## Expected result

### Layers and nodes

Order of the layers: walking, bus, train, bike, driving. Groups: `none`
(walking, bus, train), `bike`, `car` (driving).

Transit nodes are stop–line pairs, `<dataset>:<route_id>:<stop_id>`, in the
layer of the line's own `route_type`:

- bus (14): `bus_a:1:` A1 A2 A3 A4; `bus_a:C:` A2 A3 A5 A1; `bus_b:1:` B1 B2
  B3 B4; `mixed:R:` M1 M3
- train (3): `mixed:M:` M1 M2 M3

The `mixed` feed holds one metro line and one bus line. Its single-mode
output goes into one folder (`bus/mixed/`, the feed's majority mode), but in
the multimodal network line `M` is in the train layer and line `R` in the
bus layer.

### Transit segments

The weight of a segment is the mean (`tts_m`) or median (`tts_md`) of the
times observed in the period; with no trip in the period, infinite (`null`
in `expected.json`). Examples:

- `bus_a:1:A2 → A3`: morning times 180, 180, 180, 300 → mean 210, median
  180; rest of day 180, 180 → 180; whole day 180 × 5 and 300 → mean 200,
  median 180.
- `bus_a:C:*` and `mixed:R:M1 → M3`: no trips in the rest of day → infinite
  in `tts_*_rod` and in `length_rod`.

Length (`length`, `length_<p>`): along the shape between the two stops, or
the straight line if the line has no shape; infinite in a period without
trips. `bus_a:1:A2 → A3` measures 968.33 m along its shape against 860.50 m
in a straight line. Every other shape is made of straight pieces between
stops, so its segments measure the straight distance. Distances are
geodesic (WGS84); the tests accept 0.5 %.

### Boarding and alighting

Each stop connects to its nearest walking node if it is within 500 m. B4's
nearest walking node is 688 m away, so B4 has no boarding and no alighting
(it can still be reached from B3, as a dead end).

Boarding (walking → transit) = access time + half the headway, where the
headway is the length of the period divided by the departures of the line
from the stop in it (each trip counted once, even line `C` at A2, which it
calls at twice). With no departure in the period, infinite.

| Boarding node | Morning (7200 s) | Rest of day (7200 s) | Whole day (14 400 s) |
|---|---|---|---|
| `bus_a:1:` A1, A2, A3 | 4 → 900 s | 2 → 1800 s | 6 → 1200 s |
| `bus_a:1:A4`, `bus_a:C:A1`, `mixed:M:M3`, `mixed:R:M3` | 0 → ∞ | 0 → ∞ | 0 → ∞ |
| `bus_a:C:` A2, A3, A5 | 2 → 1800 s | 0 → ∞ | 2 → 3600 s |
| `bus_b:1:` B1, B2, B3 | 3 → 1200 s | 1 → 3600 s | 4 → 1800 s |
| `mixed:M:` M1, M2 | 12 → 300 s | 12 → 300 s | 24 → 300 s |
| `mixed:R:M1` | 2 → 1800 s | 0 → ∞ | 2 → 3600 s |

Access time is the straight distance from the walking node to the stop at
walking speed: 0 for stops on grid nodes, 11.10 m / 1.3889 m/s = 7.99 s for
A5. So boarding `bus_a:C:A5` in the morning costs 7.99 + 1800 = 1807.99 s.
Its length is the access distance (0 or 11.10 m), infinite with no
departures in the period.

Alighting (transit → walking) = the access time, with no wait, in every
scenario; its length is the access distance.

### Parking

From each parking node of the vehicle layer to the same node of the walking
layer: 300 s by car and 60 s by bike in every time scenario, 0 in the
length scenarios. There are no edges from walking to a vehicle layer, none
between bus and train, none between bike and driving, and none between
lines or feeds: a transfer is alight → walk → board.

### Queries

From node 1010 to node 1013 in the morning (`tts_m_mor`), the metro is the
fastest: board `mixed:M:M1` (0 + 300 s), M1 → M2 (60 s), M2 → M3 (120 s),
alight (0 s): 480 s. Walking the three blocks takes about 1858 s. The query
tests compare `shortest_path` with a plain Dijkstra over this expected
network and the single-mode street networks.

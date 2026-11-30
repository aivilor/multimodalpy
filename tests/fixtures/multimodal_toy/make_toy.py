"""Write the multimodal test network and its expected results.

Run from the repository root to regenerate every file in this folder:

    python tests/fixtures/multimodal_toy/make_toy.py

The input files (streets and GTFS feeds) are small enough to read and edit
by hand. ``expected.json`` is computed here straight from the formulas of
the multimodal model (``README.md`` shows the arithmetic), without using
multimodalpy: it is the reference the library is tested against, so it must
not depend on the library.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

from pyproj import Geod

HERE = Path(__file__).resolve().parent
GEOD = Geod(ellps="WGS84")

#: The build options the expected results are for.
SERVICE_DATE = "2026-11-25"  # a Wednesday
HOUR_RANGE = (6, 10)
PEAK_PERIODS = {"morning": (7, 9)}
#: Period codes as multimodalpy names them, and their length in seconds.
PERIODS = {"mor": 2 * 3600, "rod": 2 * 3600}  # rest of day: 06-07 and 09-10
DAY_SECONDS = (HOUR_RANGE[1] - HOUR_RANGE[0]) * 3600

WALK_SPEED = 5 / 3.6  # m/s
PARKING_SECONDS = {"driving": 300.0, "bike": 60.0}
MAX_ACCESS_M = 500.0

SCENARIOS = [
    "length",
    *(f"length_{p}" for p in PERIODS),
    "tts_m",
    "tts_md",
    *(f"tts_{s}_{p}" for p in PERIODS for s in ("m", "md")),
]

# ---------------------------------------------------------------------------
# Streets: a 2 x 4 grid, about 860 m between columns and 556 m between rows
# ---------------------------------------------------------------------------
LON0, LAT0, DLON, DLAT = -0.38, 39.47, 0.01, 0.005


def grid(r: int, c: int) -> tuple[int, tuple[float, float]]:
    return 1000 + 10 * r + c, (round(LON0 + c * DLON, 6), round(LAT0 + r * DLAT, 6))


NODES: dict[int, tuple[float, float]] = dict(
    grid(r, c) for r in range(2) for c in range(4)
)
NODES[2001] = (round(LON0 + 2 * DLON, 6), round(LAT0 + DLAT + 0.002, 6))  # footway end
NODES[3001] = (round(LON0 + 3 * DLON + 0.005, 6), LAT0)  # motorway link end

ROWS = [[1000 + 10 * r + c for c in range(4)] for r in range(2)]
COLUMNS = [[1000 + c, 1010 + c] for c in range(4)]


def pairs(line: list[int]) -> list[tuple[int, int]]:
    return list(zip(line, line[1:], strict=False))


def both(edges: list[tuple[int, int]]) -> list[tuple[int, int]]:
    return edges + [(v, u) for u, v in edges]


ROW0, ROW1 = pairs(ROWS[0]), pairs(ROWS[1])
COLS = [edge for column in COLUMNS for edge in pairs(column)]

#: mode -> list of (from, to, highway). Two-way streets have one row per
#: direction, as multimodalpy writes them.
STREETS: dict[str, list[tuple[int, int, str]]] = {
    # Every street both ways, plus a footway only walkers can use.
    "walking": [(u, v, "residential") for u, v in both(ROW0 + ROW1 + COLS)]
    + [(u, v, "footway") for u, v in both([(1012, 2001)])],
    # Row 1 is one-way eastbound for cars; a motorway link only cars use.
    "driving": [(u, v, "residential") for u, v in both(ROW0 + COLS) + ROW1]
    + [(u, v, "motorway_link") for u, v in both([(1003, 3001)])],
    # Bikes: every street both ways, no footway, no motorway link.
    "bike": [(u, v, "residential") for u, v in both(ROW0 + ROW1 + COLS)],
}

# ---------------------------------------------------------------------------
# Transit
# ---------------------------------------------------------------------------
STOPS: dict[str, dict[str, tuple[float, float]]] = {
    "bus_a": {
        "A1": NODES[1000],
        "A2": NODES[1001],
        "A3": NODES[1002],
        "A4": NODES[1003],
        "A5": (NODES[1011][0], round(NODES[1011][1] + 0.0001, 6)),  # ~11 m off
    },
    "bus_b": {
        "B1": NODES[1002],  # same pavement as bus_a's A3
        "B2": NODES[1012],
        "B3": NODES[1013],
        "B4": (round(NODES[1013][0] + 0.008, 6), NODES[1013][1]),  # ~690 m off
    },
    "mixed": {"M1": NODES[1010], "M2": NODES[1011], "M3": NODES[1013]},
}

BEND = (round(LON0 + 1.5 * DLON, 6), round(LAT0 + 0.002, 6))

#: dataset -> route_id -> (route_type, shape points or None).
ROUTES: dict[str, dict[str, tuple[int, list[tuple[float, float]] | None]]] = {
    "bus_a": {
        # The shape bends north between A2 and A3: that segment is longer
        # along the shape than in a straight line.
        "1": (3, [NODES[1000], NODES[1001], BEND, NODES[1002], NODES[1003]]),
        # Calls at A2 twice (A2 -> A3 -> A5 -> A2 -> A1).
        "C": (
            3,
            [
                NODES[1001],
                NODES[1002],
                STOPS["bus_a"]["A5"],
                NODES[1001],
                NODES[1000],
            ],
        ),
    },
    # Same route_id as bus_a's line 1, on purpose. No shapes.txt.
    "bus_b": {"1": (3, None)},
    # A metro line with a shape and a replacement bus without one.
    "mixed": {"M": (1, [NODES[1010], NODES[1011], NODES[1013]]), "R": (3, None)},
}


def hms(seconds: int) -> str:
    return f"{seconds // 3600:02d}:{seconds % 3600 // 60:02d}:{seconds % 60:02d}"


def at(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 3600 + int(m) * 60


#: dataset -> list of (route_id, service_id, trip_id, start, stops, seconds
#: between consecutive stops).
TRIPS: dict[str, list[tuple[str, str, str, int, list[str], list[int]]]] = {
    "bus_a": [
        *(
            ("1", "WD", f"1_{t.replace(':', '')}", at(t), ["A1", "A2", "A3", "A4"], s)
            for t, s in (
                ("06:30", [120, 180, 120]),
                ("07:00", [120, 180, 120]),
                ("07:30", [120, 180, 120]),
                ("08:00", [120, 180, 120]),
                ("08:30", [120, 300, 120]),  # slow: mean and median differ
                ("09:30", [120, 180, 120]),
                ("11:00", [120, 180, 120]),  # outside the hour range
            )
        ),
        # Runs at weekends only: not on the service date.
        ("1", "WE", "1_we_0745", at("07:45"), ["A1", "A2", "A3", "A4"], [60] * 3),
        *(
            (
                "C",
                "WD",
                f"C_{t.replace(':', '')}",
                at(t),
                ["A2", "A3", "A5", "A2", "A1"],
            )
            + ([100] * 4,)
            for t in ("07:15", "08:15")
        ),
    ],
    "bus_b": [
        ("1", "WD", f"b1_{t.replace(':', '')}", at(t), ["B1", "B2", "B3", "B4"])
        + ([150, 90, 200],)
        for t in ("07:10", "07:40", "08:10", "09:10")
    ],
    "mixed": [
        *(
            ("M", "WD", f"M_{hms(t)[:5].replace(':', '')}", t, ["M1", "M2", "M3"])
            + ([60, 120],)
            for t in range(at("06:00"), at("10:00"), 600)
        ),
        *(
            ("R", "WD", f"R_{t.replace(':', '')}", at(t), ["M1", "M3"], [400])
            for t in ("07:05", "08:05")
        ),
    ],
}

CALENDAR = (
    "service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,"
    "start_date,end_date\n"
    "WD,1,1,1,1,1,0,0,20260101,20261231\n"
    "WE,0,0,0,0,0,1,1,20260101,20261231\n"
)


# ---------------------------------------------------------------------------
# Writing the inputs
# ---------------------------------------------------------------------------
def write_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8")


def write_streets() -> None:
    for mode, edges in STREETS.items():
        features = [
            {
                "type": "Feature",
                "properties": {"u": u, "v": v, "highway": highway},
                "geometry": {
                    "type": "LineString",
                    "coordinates": [list(NODES[u]), list(NODES[v])],
                },
            }
            for u, v, highway in edges
        ]
        write_json(
            HERE / "osm" / f"{mode}.geojson",
            {"type": "FeatureCollection", "features": features},
        )


def write_area() -> None:
    lon0, lat0, lon1, lat1 = -0.39, 39.465, -0.33, 39.485
    ring = [[lon0, lat0], [lon1, lat0], [lon1, lat1], [lon0, lat1], [lon0, lat0]]
    write_json(
        HERE / "area.geojson",
        {
            "type": "FeatureCollection",
            "features": [
                {
                    "type": "Feature",
                    "properties": {"area_name": "Toy"},
                    "geometry": {"type": "Polygon", "coordinates": [ring]},
                }
            ],
        },
    )


def write_text(path: Path, header: str, rows: list[list[object]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [header] + [",".join(str(value) for value in row) for row in rows]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_feeds() -> None:
    for dataset, stops in STOPS.items():
        folder = HERE / "gtfs" / dataset
        write_text(
            folder / "agency.txt",
            "agency_id,agency_name,agency_url,agency_timezone",
            [[dataset, f"Toy {dataset}", "https://example.org", "Europe/Madrid"]],
        )
        write_text(
            folder / "stops.txt",
            "stop_id,stop_name,stop_lat,stop_lon",
            [[sid, f"Stop {sid}", lat, lon] for sid, (lon, lat) in stops.items()],
        )
        routes = ROUTES[dataset]
        write_text(
            folder / "routes.txt",
            "route_id,agency_id,route_short_name,route_long_name,route_type",
            [[rid, dataset, rid, f"Line {rid}", rt] for rid, (rt, _) in routes.items()],
        )
        has_shapes = any(shape for _, shape in routes.values())
        trips = TRIPS[dataset]
        trip_rows = []
        for route_id, service_id, trip_id, *_ in trips:
            row: list[object] = [route_id, service_id, trip_id]
            if has_shapes:
                row.append(f"S_{route_id}" if routes[route_id][1] else "")
            trip_rows.append(row)
        write_text(
            folder / "trips.txt",
            "route_id,service_id,trip_id" + (",shape_id" if has_shapes else ""),
            trip_rows,
        )
        stop_times = []
        for _, _, trip_id, start, calls, gaps in trips:
            clock = start
            for seq, stop in enumerate(calls, start=1):
                stop_times.append([trip_id, hms(clock), hms(clock), stop, seq])
                if seq <= len(gaps):
                    clock += gaps[seq - 1]
        write_text(
            folder / "stop_times.txt",
            "trip_id,arrival_time,departure_time,stop_id,stop_sequence",
            stop_times,
        )
        (folder / "calendar.txt").write_text(CALENDAR, encoding="utf-8")
        if has_shapes:
            shape_rows = [
                [f"S_{rid}", lat, lon, seq]
                for rid, (_, shape) in routes.items()
                if shape
                for seq, (lon, lat) in enumerate(shape, start=1)
            ]
            write_text(
                folder / "shapes.txt",
                "shape_id,shape_pt_lat,shape_pt_lon,shape_pt_sequence",
                shape_rows,
            )


# ---------------------------------------------------------------------------
# Expected results, from the model's formulas
# ---------------------------------------------------------------------------
def metres(a: tuple[float, float], b: tuple[float, float]) -> float:
    return float(GEOD.inv(a[0], a[1], b[0], b[1])[2])


def along(points: list[tuple[float, float]]) -> float:
    return sum(metres(a, b) for a, b in pairs(points))  # type: ignore[arg-type]


def mean(values: list[float]) -> float:
    return sum(values) / len(values)


def median(values: list[float]) -> float:
    ordered = sorted(values)
    mid = len(ordered) // 2
    return ordered[mid] if len(ordered) % 2 else (ordered[mid - 1] + ordered[mid]) / 2


def period_of(seconds: int) -> str | None:
    """Period code of a departure, or None outside the hour range."""
    hour = seconds // 3600
    if not HOUR_RANGE[0] <= hour < HOUR_RANGE[1]:
        return None
    start, end = PEAK_PERIODS["morning"]
    return "mor" if start <= hour < end else "rod"


def segment_lengths(dataset: str, route_id: str) -> dict[tuple[str, str], tuple]:
    """(from, to) -> (metres, source) for every segment of a line."""
    stops = STOPS[dataset]
    shape = ROUTES[dataset][route_id][1]
    result: dict[tuple[str, str], tuple] = {}
    for *_, calls, _ in (t for t in TRIPS[dataset] if t[0] == route_id):
        for a, b in pairs(calls):  # type: ignore[arg-type]
            straight = metres(stops[a], stops[b])
            if shape is None:
                result[(a, b)] = (straight, "straight")
            elif (dataset, route_id, a, b) == ("bus_a", "1", "A2", "A3"):
                result[(a, b)] = (along([stops[a], BEND, stops[b]]), "shape")
            else:
                # Every other shape segment is the straight line between stops.
                result[(a, b)] = (straight, "shape")
    return result


def layer_of(route_type: int) -> str:
    return "train" if route_type in (0, 1, 2) else "bus"


def nearest_walking_node(point: tuple[float, float]) -> tuple[int | None, float]:
    walking = {u for u, v, _ in STREETS["walking"]} | {
        v for u, v, _ in STREETS["walking"]
    }
    best = min(walking, key=lambda node: metres(point, NODES[node]))
    distance = metres(point, NODES[best])
    return (best, distance) if distance <= MAX_ACCESS_M else (None, distance)


def expected() -> dict:
    inf = math.inf
    transit_nodes: list[dict] = []
    edges: list[dict] = []
    segments: list[dict] = []
    no_access: list[dict] = []

    for dataset, routes in ROUTES.items():
        for route_id, (route_type, _) in routes.items():
            layer = layer_of(route_type)
            trips = [
                t
                for t in TRIPS[dataset]
                if t[0] == route_id and t[1] == "WD"  # WD runs on the date
            ]

            def node(stop: str, dataset: str = dataset, route_id: str = route_id):
                return f"{dataset}:{route_id}:{stop}"

            # Observed segment times and departures, by period.
            times: dict[tuple[str, str], dict[str, list[float]]] = {}
            departures: dict[str, dict[str, set[str]]] = {}
            served: list[str] = []
            for _, _, trip_id, start, calls, gaps in trips:
                clock = start
                for i, stop in enumerate(calls):
                    if stop not in served:
                        served.append(stop)
                    if i == len(calls) - 1:
                        break
                    period = period_of(clock)
                    if period is not None:
                        key = (stop, calls[i + 1])
                        bucket = times.setdefault(key, {})
                        for p in (period, "day"):
                            bucket.setdefault(p, []).append(gaps[i])
                            departures.setdefault(stop, {}).setdefault(p, set()).add(
                                trip_id
                            )
                    else:
                        times.setdefault((stop, calls[i + 1]), {})
                    clock += gaps[i]

            lengths = segment_lengths(dataset, route_id)
            for (a, b), by_period in times.items():
                weights: dict[str, float] = {}
                length, source = lengths[(a, b)]
                for p in ("day", *PERIODS):
                    values = by_period.get(p, [])
                    suffix = "" if p == "day" else f"_{p}"
                    weights[f"length{suffix}"] = length if values else inf
                    weights[f"tts_m{suffix}"] = mean(values) if values else inf
                    weights[f"tts_md{suffix}"] = median(values) if values else inf
                edges.append(
                    {
                        "from_layer": layer,
                        "from_node": node(a),
                        "to_layer": layer,
                        "to_node": node(b),
                        "edge_type": "transit",
                        "weights": weights,
                    }
                )
                segments.append(
                    {
                        "dataset": dataset,
                        "route_id": route_id,
                        "from_node": a,
                        "to_node": b,
                        "length": length,
                        "len_src": source,
                    }
                )

            for stop in served:
                transit_nodes.append(
                    {
                        "layer": layer,
                        "node_id": node(stop),
                        "dataset": dataset,
                        "route_id": route_id,
                        "stop_id": stop,
                        "route_type": route_type,
                    }
                )
                walk_node, distance = nearest_walking_node(STOPS[dataset][stop])
                if walk_node is None:
                    no_access.append({"node_id": node(stop), "distance_m": distance})
                    continue
                access = distance / WALK_SPEED
                board: dict[str, float] = {}
                alight: dict[str, float] = {}
                for p in ("day", *PERIODS):
                    suffix = "" if p == "day" else f"_{p}"
                    n = len(departures.get(stop, {}).get(p, set()))
                    span = DAY_SECONDS if p == "day" else PERIODS[p]
                    wait = 0.5 * span / n if n else inf
                    board[f"length{suffix}"] = distance if n else inf
                    alight[f"length{suffix}"] = distance
                    for stat in ("m", "md"):
                        board[f"tts_{stat}{suffix}"] = access + wait
                        alight[f"tts_{stat}{suffix}"] = access
                edges.append(
                    {
                        "from_layer": "walking",
                        "from_node": walk_node,
                        "to_layer": layer,
                        "to_node": node(stop),
                        "edge_type": "board",
                        "weights": board,
                    }
                )
                edges.append(
                    {
                        "from_layer": layer,
                        "from_node": node(stop),
                        "to_layer": "walking",
                        "to_node": walk_node,
                        "edge_type": "alight",
                        "weights": alight,
                    }
                )

    parking: dict[str, list[int]] = {}
    walking_nodes = {u for u, _, _ in STREETS["walking"]}
    for mode, seconds in PARKING_SECONDS.items():
        nodes = sorted({u for u, _, _ in STREETS[mode]} & walking_nodes)
        parking[mode] = nodes
        for u in nodes:
            weights = {
                name: (0.0 if name.startswith("length") else seconds)
                for name in SCENARIOS
            }
            edges.append(
                {
                    "from_layer": mode,
                    "from_node": u,
                    "to_layer": "walking",
                    "to_node": u,
                    "edge_type": "park",
                    "weights": weights,
                }
            )

    def jsonable(value: float) -> float | None:
        return None if math.isinf(value) else round(value, 6)

    for edge in edges:
        edge["weights"] = {name: jsonable(edge["weights"][name]) for name in SCENARIOS}
    for segment in segments:
        segment["length"] = round(segment["length"], 6)
    for item in no_access:
        item["distance_m"] = round(item["distance_m"], 3)

    return {
        "about": (
            "Expected multimodal network of the test network, from the model's "
            "formulas (README.md). null weight = infinite (cannot be travelled)."
        ),
        "options": {
            "gtfs_service_date": SERVICE_DATE,
            "gtfs_hour_range": list(HOUR_RANGE),
            "gtfs_peak_periods": {k: list(v) for k, v in PEAK_PERIODS.items()},
        },
        "walk_speed_mps": WALK_SPEED,
        "parking_seconds": PARKING_SECONDS,
        "max_access_m": MAX_ACCESS_M,
        "scenarios": SCENARIOS,
        "layer_order": ["walking", "bus", "train", "bike", "driving"],
        "layer_groups": {
            "none": ["walking", "bus", "train"],
            "bike": ["bike"],
            "car": ["driving"],
        },
        "transit_nodes": transit_nodes,
        "parking_nodes": parking,
        "no_access": no_access,
        "edges": edges,
        "gtfs_segments": segments,
        "tolerance": {
            "relative_metres": 0.005,
            "absolute_seconds": 0.1,
        },
    }


def main() -> None:
    write_streets()
    write_area()
    write_feeds()
    write_json(HERE / "expected.json", expected())


if __name__ == "__main__":
    main()

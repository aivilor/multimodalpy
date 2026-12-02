"""The multimodal network: walking, bus, train, bike and driving as one network.

Private module. It builds, from the single-mode networks of a study area,
the multilayer network of the model (``claude/modelo-matematico-red-
multimodal.md`` in the project; DATA_SCHEMA.md, "Multimodal network"):

- five layers, walking, bus, train, bike and driving; the street layers
  are the OSM networks as built, the transit layers hold one node per stop
  and line (``<dataset>:<route_id>:<stop_id>``), each line in the layer of
  its own ``route_type``, whatever feed it comes from;
- boarding (walking -> stop of a line: walk to the stop plus half the
  headway of the line there) and alighting (stop -> walking: the walk) at
  the walking node nearest each stop, if it is within ``max_access_m``;
- parking (bike or car -> walking, at every node both layers share), with
  a fixed time;
- one weight per scenario: ``length`` and the mean and median travel times
  (``tts_m``, ``tts_md``), for the whole day and for each period.

It returns the nodes and edges as layers, for the geographic formats, and
the supra-adjacency matrix (:func:`multimodalpy._matrix.build_supra_matrix`).
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import geopandas as gpd
    import pandas as pd

    from ._matrix import NetworkMatrix

#: Time from arriving by vehicle to walking away, in seconds: looking for a
#: space and walking from it by car (Salonen & Toivonen 2013), locking it
#: by bike. Search times vary a lot by place and time of day: set your own.
DEFAULT_PARKING_SECONDS: dict[str, float] = {"driving": 300.0, "bike": 60.0}

#: Furthest a stop may be from the walking network, in metres. A stop
#: further from every walking node gets no boarding or alighting.
DEFAULT_MAX_ACCESS_M = 500.0

STREET_LAYERS = ("walking", "bike", "driving")
TRANSIT_LAYERS = ("bus", "train")
VEHICLE_LAYERS = ("bike", "driving")

_GTFS_MEAN = "travel_time_seconds_mean"
_GTFS_MEDIAN = "travel_time_seconds_median"


def walking_speed_mps() -> float:
    """Return the walking speed of the walking network (5 km/h) in m/s."""
    from ._osm import MODE_SPEED_PROFILES

    return float(MODE_SPEED_PROFILES["walk"]["fallback_speed_kmh"]) / 3.6  # type: ignore[arg-type]


@dataclass
class MultimodalNetwork:
    """The multimodal network of a study area.

    Attributes
    ----------
    nodes, edges : geopandas.GeoDataFrame
        The network as layers, in the output CRS. One edge per pair of
        node-layers (parallel edges merged, minimum of each weight), the
        same edges as the matrix; infinite weights are empty (``NaN``).
    matrix : NetworkMatrix
        The supra-adjacency matrix.
    summary : dict
        What the manifest records: layers and their sizes, feeds of each
        transit layer, scenarios, costs used and stops without access.
    """

    nodes: gpd.GeoDataFrame
    edges: gpd.GeoDataFrame
    matrix: NetworkMatrix
    summary: dict[str, Any] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# Options
# ---------------------------------------------------------------------------
def parking_costs(parking_seconds: Mapping[str, float] | None) -> dict[str, float]:
    """Return the parking time of each vehicle layer: the defaults, updated.

    Keys are vehicle modes (``"driving"``, ``"bike"`` or a synonym such as
    ``"car"``); values are seconds, zero or more.
    """
    from ._osm import _network_type

    costs = dict(DEFAULT_PARKING_SECONDS)
    for mode, seconds in (parking_seconds or {}).items():
        try:
            label = _network_type(mode)[1]
        except ValueError:
            label = str(mode)
        if label not in VEHICLE_LAYERS:
            raise ValueError(
                f"parking_seconds: '{mode}' is not a vehicle; use 'driving' or 'bike'."
            )
        value = float(seconds)
        if not math.isfinite(value) or value < 0:
            raise ValueError(
                f"parking_seconds: the time for {label} must be zero or more seconds."
            )
        costs[label] = value
    return costs


def check_options(
    *,
    street_modes: list[str],
    transit_requested: bool,
    service_date: Any,
    parking_seconds: Mapping[str, float] | None,
    max_access_m: float,
) -> dict[str, float]:
    """Refuse, before anything is processed, what the network can't be built from.

    ``street_modes`` are the street networks the call will have (labels:
    ``walking``, ``bike``, ``driving``). Returns the parking costs.
    """
    if "walking" not in street_modes:
        raise ValueError(
            "The multimodal network needs a walking network: stops are reached, "
            "and transfers made, on foot. Add 'walking' to the modes (or a "
            "walking network to osm_networks)."
        )
    if not transit_requested:
        raise ValueError(
            "The multimodal network needs bus or train: add 'bus' or 'train' to "
            "the modes, or GTFS feeds."
        )
    if service_date is None:
        raise ValueError(
            "The multimodal network needs gtfs_service_date: its waiting times "
            "come from the departures of one day (without a date, the trips of "
            "every day of the feed's calendar are counted together)."
        )
    if not math.isfinite(float(max_access_m)) or float(max_access_m) <= 0:
        raise ValueError("max_access_m must be a positive number of metres.")
    return parking_costs(parking_seconds)


# ---------------------------------------------------------------------------
# Periods and scenarios
# ---------------------------------------------------------------------------
def period_seconds(
    peak_periods: Mapping[str, tuple[int, int]] | None,
    hour_range: tuple[int, int] | None,
) -> dict[str, float]:
    """Length in seconds of each period (by code) and of the day (``day``).

    The hours kept (``hour_range``, or all 24) go to the first peak period
    that holds them, the rest to ``rest_of_day``, as the GTFS processing
    assigns trips (:func:`multimodalpy._gtfs.classify_period`).
    """
    from ._gtfs import DEFAULT_PEAK_PERIODS, hour_in_range, period_codes

    periods = dict(peak_periods or DEFAULT_PEAK_PERIODS)
    codes = period_codes(periods)
    hours = [
        hour
        for hour in range(24)
        if hour_range is None or hour_in_range(hour, hour_range[0], hour_range[1])
    ]
    seconds = dict.fromkeys(codes.values(), 0.0)
    for hour in hours:
        name = next(
            (n for n, (a, b) in periods.items() if hour_in_range(hour, a, b)),
            "rest_of_day",
        )
        seconds[codes[name]] += 3600.0
    return {**seconds, "day": 3600.0 * len(hours)}


def scenario_names(peak_periods: Mapping[str, tuple[int, int]] | None) -> list[str]:
    """Weights of the multimodal network, in order.

    ``length`` and the mean and median travel times for the whole day, then
    for each period: ``length``, ``length_<p>``, ``tts_m``, ``tts_md``,
    ``tts_m_<p>``, ``tts_md_<p>``.
    """
    from ._gtfs import DEFAULT_PEAK_PERIODS, period_codes

    codes = list(period_codes(dict(peak_periods or DEFAULT_PEAK_PERIODS)).values())
    return [
        "length",
        *(f"length_{code}" for code in codes),
        "tts_m",
        "tts_md",
        *(f"tts_{stat}_{code}" for code in codes for stat in ("m", "md")),
    ]


def _suffix(code: str) -> str:
    return "" if code == "day" else f"_{code}"


# ---------------------------------------------------------------------------
# Building the network
# ---------------------------------------------------------------------------
def _layer_of(route_type: object) -> str:
    """``train`` for a rail ``route_type``, ``bus`` for anything else."""
    from ._gtfs import is_rail_route_type

    try:
        if route_type is None or (
            isinstance(route_type, float) and math.isnan(route_type)
        ):
            return "bus"
        return "train" if is_rail_route_type(int(route_type)) else "bus"  # type: ignore[call-overload]
    except (TypeError, ValueError):
        return "bus"


def _xy(points: gpd.GeoSeries) -> tuple[Any, Any]:
    import numpy as np

    xs = np.array([np.nan if g is None or g.is_empty else g.x for g in points])
    ys = np.array([np.nan if g is None or g.is_empty else g.y for g in points])
    return xs, ys


def build_multimodal_network(
    osm_results: Mapping[str, Mapping[str, Any]],
    gtfs_results: Mapping[str, Mapping[str, Any]],
    *,
    peak_periods: Mapping[str, tuple[int, int]] | None,
    hour_range: tuple[int, int] | None,
    parking_seconds: Mapping[str, float] | None = None,
    max_access_m: float = DEFAULT_MAX_ACCESS_M,
    meta: Mapping[str, Any] | None = None,
) -> MultimodalNetwork:
    """Build the multimodal network from the single-mode networks.

    Parameters
    ----------
    osm_results : mapping
        ``{mode: {"nodes", "edges"}}`` of the street networks
        (``walking`` required, ``bike`` and ``driving`` optional), as the
        OSM processing returns them, in the output CRS.
    gtfs_results : mapping
        ``{dataset: {"nodes", "edges", "departures"}}`` of the GTFS feeds,
        as :func:`multimodalpy._gtfs.process_gtfs_feeds` returns them for a
        service date.
    peak_periods, hour_range
        The GTFS options the feeds were processed with.
    parking_seconds : mapping, optional
        Parking time by vehicle (see :func:`parking_costs`).
    max_access_m : float
        Furthest walking node a stop connects to, in metres.
    meta : mapping, optional
        Extra metadata for the matrix (``area``, ``gtfs_service_date``...).
    """
    import geopandas as gpd
    import numpy as np
    import pandas as pd
    from scipy.spatial import cKDTree
    from shapely.geometry import LineString

    from ._gtfs import DEFAULT_PEAK_PERIODS, period_codes
    from ._matrix import build_supra_matrix
    from ._osm import _metric_crs

    if "walking" not in osm_results:
        raise ValueError("The multimodal network needs a walking network.")
    periods = dict(peak_periods or DEFAULT_PEAK_PERIODS)
    codes = period_codes(periods)  # name -> code
    spans = period_seconds(periods, hour_range)  # code -> seconds, and "day"
    scenarios = scenario_names(periods)
    parking = parking_costs(parking_seconds)
    speed = walking_speed_mps()
    walking_nodes = osm_results["walking"]["nodes"]
    crs = walking_nodes.crs
    metric = _metric_crs(walking_nodes)

    node_rows: list[pd.DataFrame] = []
    edge_rows: list[pd.DataFrame] = []

    # 1) Street layers: the single-mode networks as they are.
    street_ids: dict[str, set[str]] = {}
    for layer in STREET_LAYERS:
        out = osm_results.get(layer)
        if out is None or out["edges"] is None or out["edges"].empty:
            continue
        nodes = out["nodes"]
        xs, ys = _xy(nodes.geometry)
        node_rows.append(
            pd.DataFrame(
                {
                    "layer": layer,
                    "node_id": nodes["node_id"].astype(str).to_numpy(),
                    "x": xs,
                    "y": ys,
                    "in_area": True,
                    "geometry": nodes.geometry.to_numpy(),
                }
            )
        )
        street_ids[layer] = set(nodes["node_id"].astype(str))
        edges = out["edges"]
        street = pd.DataFrame(
            {
                "from_layer": layer,
                "from_node": edges["from_node"].astype(str).to_numpy(),
                "to_layer": layer,
                "to_node": edges["to_node"].astype(str).to_numpy(),
                "geometry": edges.geometry.to_numpy(),
            }
        )
        length = pd.to_numeric(edges["length"], errors="coerce").to_numpy(float)
        tts = pd.to_numeric(edges["tts"], errors="coerce").to_numpy(float)
        for name in scenarios:
            street[name] = length if name.startswith("length") else tts
        edge_rows.append(street)

    # 2) Transit layers: one node per stop and line, the line's segments.
    walk_xy = np.column_stack(_xy(walking_nodes.to_crs(metric).geometry))
    walk_ids = walking_nodes["node_id"].astype(str).to_numpy()
    walk_geoms = walking_nodes.geometry.to_numpy()
    tree = cKDTree(walk_xy)
    datasets: dict[str, list[str]] = {layer: [] for layer in TRANSIT_LAYERS}
    no_access: list[dict[str, Any]] = []
    transit_nodes: list[pd.DataFrame] = []
    for dataset, out in gtfs_results.items():
        edges = out.get("edges")
        if edges is None or edges.empty:
            continue
        stops = out["nodes"].copy()
        stops["node_id"] = stops["node_id"].astype(str)
        stops = stops.drop_duplicates("node_id").set_index("node_id")
        segs = edges.copy()
        segs["route_id"] = segs["route_id"].astype(str)
        segs["from_node"] = segs["from_node"].astype(str)
        segs["to_node"] = segs["to_node"].astype(str)
        segs["_layer"] = [
            _layer_of(v) for v in segs.get("route_type", [None] * len(segs))
        ]
        prefix = dataset + ":" + segs["route_id"] + ":"
        segment = pd.DataFrame(
            {
                "from_layer": segs["_layer"].to_numpy(),
                "from_node": (prefix + segs["from_node"]).to_numpy(),
                "to_layer": segs["_layer"].to_numpy(),
                "to_node": (prefix + segs["to_node"]).to_numpy(),
                "dataset": dataset,
                "route_id": segs["route_id"].to_numpy(),
                "geometry": segs.geometry.to_numpy(),
            }
        )
        length = pd.to_numeric(segs.get("length"), errors="coerce").to_numpy(float)
        # The whole day, then each period: (code, name in the GTFS columns).
        for code, period in [("day", ""), *((c, f"_{n}") for n, c in codes.items())]:
            mean_col = f"{_GTFS_MEAN}{period}"
            median_col = f"{_GTFS_MEDIAN}{period}"
            mean = pd.to_numeric(segs.get(mean_col), errors="coerce").to_numpy(float)
            median = pd.to_numeric(segs.get(median_col), errors="coerce").to_numpy(
                float
            )
            served = np.isfinite(mean)
            segment[f"length{_suffix(code)}"] = np.where(served, length, np.inf)
            segment[f"tts_m{_suffix(code)}"] = np.where(served, mean, np.inf)
            segment[f"tts_md{_suffix(code)}"] = np.where(
                np.isfinite(median), median, np.inf
            )
        edge_rows.append(segment)

        # Stop-line nodes: both ends of every segment of the line.
        cols = ["route_id", "_layer"] + (["route_type"] if "route_type" in segs else [])
        ends = pd.concat(
            [
                segs[[*cols, end]].rename(columns={end: "stop_id"})
                for end in ("from_node", "to_node")
            ],
            ignore_index=True,
        ).drop_duplicates(["route_id", "stop_id"])
        ends = ends[ends["stop_id"].isin(stops.index)]
        geoms = stops.loc[ends["stop_id"], "geometry"].to_numpy()
        xs, ys = _xy(gpd.GeoSeries(geoms, crs=crs))
        tnodes = pd.DataFrame(
            {
                "layer": ends["_layer"].to_numpy(),
                "node_id": (
                    dataset + ":" + ends["route_id"] + ":" + ends["stop_id"]
                ).to_numpy(),
                "x": xs,
                "y": ys,
                "in_area": (
                    stops.loc[ends["stop_id"], "in_area"]
                    .fillna(True)
                    .astype(bool)
                    .to_numpy()
                    if "in_area" in stops.columns
                    else True
                ),
                "dataset": dataset,
                "route_id": ends["route_id"].to_numpy(),
                "stop_id": ends["stop_id"].to_numpy(),
                "route_type": (
                    pd.to_numeric(ends["route_type"], errors="coerce").to_numpy()
                    if "route_type" in ends
                    else np.nan
                ),
                "station_id": (
                    stops.loc[ends["stop_id"], "station_id"].to_numpy()
                    if "station_id" in stops.columns
                    else None
                ),
                "geometry": geoms,
            }
        )
        transit_nodes.append(tnodes)
        for layer in sorted(set(tnodes["layer"])):
            datasets[layer].append(dataset)

        # 3) Boarding and alighting at the nearest walking node.
        stop_metric = gpd.GeoSeries(geoms, crs=crs).to_crs(metric)
        distance, nearest = tree.query(np.column_stack(_xy(stop_metric)))
        reachable = distance <= max_access_m
        for node_id, d in zip(
            tnodes["node_id"][~reachable], distance[~reachable], strict=True
        ):
            no_access.append({"node_id": node_id, "distance_m": float(d)})
        departures = out.get("departures")
        counts: dict[tuple[str, str, str], float] = {}
        if departures is not None and not departures.empty:
            for route, stop, period, n in zip(
                departures["route_id"].astype(str),
                departures["stop_id"].astype(str),
                departures["period"].astype(str),
                departures["departures"],
                strict=True,
            ):
                counts[(route, stop, period)] = float(n)
        reach = tnodes[reachable]
        walk_node = walk_ids[nearest[reachable]]
        d = distance[reachable]
        access = d / speed
        lines = [
            LineString([(w.x, w.y), (g.x, g.y)])
            for w, g in zip(
                walk_geoms[nearest[reachable]], reach["geometry"], strict=True
            )
        ]
        board = pd.DataFrame(
            {
                "from_layer": "walking",
                "from_node": walk_node,
                "to_layer": reach["layer"].to_numpy(),
                "to_node": reach["node_id"].to_numpy(),
                "dataset": dataset,
                "route_id": reach["route_id"].to_numpy(),
                "geometry": lines,
            }
        )
        alight = pd.DataFrame(
            {
                "from_layer": reach["layer"].to_numpy(),
                "from_node": reach["node_id"].to_numpy(),
                "to_layer": "walking",
                "to_node": walk_node,
                "dataset": dataset,
                "route_id": reach["route_id"].to_numpy(),
                "geometry": [LineString(line.coords[::-1]) for line in lines],
            }
        )
        for code, span in spans.items():
            n = np.array(
                [
                    counts.get((route, stop, code), 0.0)
                    for route, stop in zip(
                        reach["route_id"], reach["stop_id"], strict=True
                    )
                ]
            )
            with np.errstate(divide="ignore", invalid="ignore"):
                wait = np.where(n > 0, 0.5 * span / n, np.inf)
            suffix = _suffix(code)
            board[f"length{suffix}"] = np.where(n > 0, d, np.inf)
            alight[f"length{suffix}"] = d
            for stat in ("m", "md"):
                board[f"tts_{stat}{suffix}"] = access + wait
                alight[f"tts_{stat}{suffix}"] = access
        edge_rows += [board, alight]

    # 4) Parking: from a vehicle to walking, at every node they share.
    walking_set = street_ids.get("walking", set())
    for layer in VEHICLE_LAYERS:
        shared = sorted(street_ids.get(layer, set()) & walking_set)
        if not shared:
            continue
        where = pd.Series(walk_geoms, index=walk_ids)
        where = where[~where.index.duplicated()]
        park = pd.DataFrame(
            {
                "from_layer": layer,
                "from_node": shared,
                "to_layer": "walking",
                "to_node": shared,
                "geometry": [
                    LineString([(g.x, g.y), (g.x, g.y)]) for g in where.loc[shared]
                ],
            }
        )
        for name in scenarios:
            park[name] = 0.0 if name.startswith("length") else parking[layer]
        edge_rows.append(park)

    # 5) Nodes in order (transit: by dataset, line and stop) and the matrix.
    if transit_nodes:
        transit = pd.concat(transit_nodes, ignore_index=True)
        transit = transit.sort_values(["dataset", "route_id", "stop_id"], kind="stable")
        node_rows.append(transit)
    node_table = pd.concat(node_rows, ignore_index=True)
    edge_table = pd.concat(edge_rows, ignore_index=True)
    unit = {name: ("m" if name.startswith("length") else "s") for name in scenarios}
    matrix = build_supra_matrix(
        node_table[["layer", "node_id", "x", "y", "in_area"]],
        edge_table,
        weights=unit,
        default_weight="tts_m",
        meta={
            "crs": None if crs is None else str(crs),
            **dict(meta or {}),
            "gtfs_periods": {name: list(hours) for name, hours in periods.items()},
            "gtfs_period_codes": codes,
            "gtfs_hour_range": None if hour_range is None else list(hour_range),
            "period_seconds": spans,
            "parking_seconds": parking,
            "max_access_m": float(max_access_m),
            "walking_speed_mps": speed,
            "datasets": datasets,
        },
    )

    # 6) The layers: nodes in the matrix order, one edge per matrix entry.
    group = {
        layer: g
        for g, members in matrix.meta["layer_groups"].items()
        for layer in members
    }
    order = matrix.nodes[["layer", "node_id"]]
    keyed = node_table.drop_duplicates(["layer", "node_id"]).set_index(
        ["layer", "node_id"]
    )
    keyed = keyed.loc[
        list(zip(order["layer"], order["node_id"], strict=True))
    ].reset_index()
    keyed.insert(2, "group", keyed["layer"].map(group))
    for column in ("dataset", "route_id", "stop_id", "station_id", "route_type"):
        if column not in keyed:
            keyed[column] = None
    keyed["route_type"] = pd.to_numeric(keyed["route_type"], errors="coerce").astype(
        "Int64"
    )
    node_layer = gpd.GeoDataFrame(
        keyed[
            [
                "layer",
                "node_id",
                "group",
                "in_area",
                "dataset",
                "route_id",
                "route_type",
                "stop_id",
                "station_id",
                "geometry",
            ]
        ],
        geometry="geometry",
        crs=crs,
    )

    for column in ("dataset", "route_id"):
        if column not in edge_table:
            edge_table[column] = None
    edge_table["edge_type"] = [
        _edge_type(a, b)
        for a, b in zip(edge_table["from_layer"], edge_table["to_layer"], strict=True)
    ]
    keys = ["from_layer", "from_node", "to_layer", "to_node"]
    # Self-loops never shorten a path (the matrix drops them too).
    same = (edge_table["from_layer"] == edge_table["to_layer"]) & (
        edge_table["from_node"] == edge_table["to_node"]
    )
    edge_table = edge_table[~same]
    aggregations: dict[str, Any] = {name: "min" for name in scenarios}
    aggregations.update(
        {
            "edge_type": "first",
            "dataset": "first",
            "route_id": "first",
            "geometry": "first",
        }
    )
    merged = edge_table.groupby(keys, sort=False, as_index=False).agg(aggregations)
    for name in scenarios:
        merged[name] = merged[name].replace([np.inf, -np.inf], np.nan)
    edge_layer = gpd.GeoDataFrame(
        merged[[*keys, "edge_type", "dataset", "route_id", *scenarios, "geometry"]],
        geometry="geometry",
        crs=crs,
    )

    summary = {
        "layers": {
            layer: int((matrix.nodes["layer"] == layer).sum())
            for layer in matrix.meta["layer_offsets"]
        },
        "datasets": datasets,
        "scenarios": scenarios,
        "parking_seconds": parking,
        "max_access_m": float(max_access_m),
        "walking_speed_kmh": round(speed * 3.6, 6),
        "stops_without_access": [item["node_id"] for item in no_access],
        "edges": int(matrix.n_edges),
    }
    return MultimodalNetwork(
        nodes=node_layer, edges=edge_layer, matrix=matrix, summary=summary
    )


def _edge_type(from_layer: str, to_layer: str) -> str:
    from ._matrix import EDGE_TYPES

    return EDGE_TYPES[(str(from_layer), str(to_layer))]

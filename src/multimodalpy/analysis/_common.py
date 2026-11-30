"""Shared steps of the network analyses: load, snap, cost.

Private module. Every analysis in :mod:`multimodalpy.analysis` turns the
network into the CSR matrix of the ``matrix`` format, snaps its points to
nodes and runs scipy's Dijkstra; those steps live here so they are written
once.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import numpy as np

    from .._matrix import NetworkMatrix

#: Cutoff unit for each weight unit: travel times are given in minutes,
#: distances in metres.
CUTOFF_UNITS = {"s": ("min", 60.0), "m": ("m", 1.0)}


# ---------------------------------------------------------------------------
# Network
# ---------------------------------------------------------------------------
def check_network_mode(matrix: NetworkMatrix, analysis: str) -> None:
    """Reject the networks the analyses can't use: bus and train alone.

    A bus or train network alone has no walking access, waits or
    transfers; the multimodal network has them. ``analysis`` names the
    calculation in the message (``"Isochrones"``).
    """
    from .._matrix import GTFS_MODES

    mode = matrix.meta.get("mode")
    layer = str(matrix.meta.get("layer") or "")
    if mode in GTFS_MODES or layer.split("/")[0] in GTFS_MODES:
        raise NotImplementedError(
            f"{analysis} for {mode or layer} networks alone are not available: a "
            "bus or train network has no walking access, waiting times or "
            "transfers. Use the multimodal network (multimodal=True), or a "
            "walking, bike or driving network."
        )


def is_multimodal(matrix: NetworkMatrix) -> bool:
    """Tell whether ``matrix`` is a multimodal network."""
    from .._matrix import MULTIMODAL_MODE

    return matrix.meta.get("mode") == MULTIMODAL_MODE


#: Layer of the multimodal network where every trip starts and ends: on foot.
WALKING_LAYER = "walking"


def point_layer(matrix: NetworkMatrix) -> str | None:
    """Layer origins and destinations snap to: walking on a multimodal network."""
    return WALKING_LAYER if is_multimodal(matrix) else None


def layer_mask(matrix: NetworkMatrix, layer: str | None) -> np.ndarray:
    """Rows of ``layer`` (every row with ``None``)."""
    import numpy as np

    if layer is None:
        return np.ones(matrix.n_nodes, dtype=bool)
    return (matrix.nodes["layer"].astype(str) == layer).to_numpy()


# ---------------------------------------------------------------------------
# Weights and cutoffs
# ---------------------------------------------------------------------------
def resolve_weight(matrix: NetworkMatrix, weight: str | None) -> str:
    """``weight``, or the network's default (``tts``; ``tts_m`` if multimodal)."""
    return matrix.default_weight if weight is None else weight


def weight_unit(matrix: NetworkMatrix, weight: str) -> str:
    """Return the unit of ``weight`` (``"s"`` or ``"m"``) from the metadata."""
    if weight not in matrix.weights:
        raise ValueError(
            f"Weight '{weight}' is not in this network. "
            f"Available: {', '.join(sorted(matrix.weights))}"
        )
    unit = _units(matrix).get(weight) or {"tts": "s", "length": "m"}.get(weight)
    if unit not in CUTOFF_UNITS:
        raise ValueError(f"Weight '{weight}' has no time or distance unit.")
    return unit


def _units(matrix: NetworkMatrix) -> dict[str, str | None]:
    """Return the unit of each weight, as the metadata gives it."""
    return {
        entry["name"]: entry.get("unit") for entry in matrix.meta.get("weights", [])
    }


def measure_weights(matrix: NetworkMatrix, weight: str) -> dict[str, str | None]:
    """Return the weights that give a path's travel time and length.

    ``{"time": ..., "length": ...}``, ``None`` where the network lacks one.
    On a single-mode network, ``tts`` and ``length``. On the multimodal
    network, the time and length of the same period as ``weight``:
    ``tts_md_mor`` (the median morning time) goes with ``length_mor``, and
    ``length_mor`` with ``tts_m_mor`` (the mean); ``tts_m`` and ``length``
    for the whole day.
    """
    if not is_multimodal(matrix):
        names = {"time": "tts", "length": "length"}
    else:
        parts = weight.split("_")
        if parts[0] == "length":
            period = parts[1:]
            names = {"time": "_".join(["tts", "m", *period]), "length": weight}
        else:
            period = parts[2:]
            names = {"time": weight, "length": "_".join(["length", *period])}
    return {
        key: name if name in matrix.weights else None for key, name in names.items()
    }


def cutoff_values(
    cutoffs: float | Sequence[float], weight_unit: str
) -> tuple[list[float], list[float], str]:
    """Validate the cutoffs and convert them to the weight's unit.

    Returns the cutoffs as given (sorted, without repeats), the same values
    in the weight's unit (seconds or metres) and the cutoff unit label.
    """
    values = [cutoffs] if isinstance(cutoffs, (int, float)) else list(cutoffs)
    if not values:
        raise ValueError("cutoffs cannot be empty.")
    try:
        numbers = sorted({float(value) for value in values})
    except (TypeError, ValueError):
        raise ValueError(f"cutoffs must be numbers, got {values!r}.") from None
    if numbers[0] <= 0:
        raise ValueError(f"cutoffs must be greater than 0, got {numbers[0]:g}.")
    label, factor = CUTOFF_UNITS[weight_unit]
    return numbers, [value * factor for value in numbers], label


# ---------------------------------------------------------------------------
# Coordinates in metres
# ---------------------------------------------------------------------------
def metric_transformer(matrix: NetworkMatrix) -> tuple[Any, Any]:
    """Return (to-metric transformer, metric CRS) for the network's nodes.

    A CRS already in metres is used as is; otherwise (e.g. EPSG:4326) the
    UTM zone of the network is estimated from its nodes.
    """
    import geopandas as gpd
    from pyproj import CRS, Transformer

    crs_text = matrix.meta.get("crs")
    if not crs_text:
        raise ValueError(
            "The network has no CRS, so distances cannot be measured. Networks "
            "written by multimodalpy always have one."
        )
    crs = CRS.from_user_input(crs_text)
    units = {axis.unit_name for axis in crs.axis_info}
    if crs.is_projected and units <= {"metre", "meter"}:
        metric = crs
    else:
        nodes = matrix.nodes.dropna(subset=["x", "y"])
        points = gpd.GeoSeries(gpd.points_from_xy(nodes["x"], nodes["y"]), crs=crs)
        metric = points.estimate_utm_crs()
    return Transformer.from_crs(crs, metric, always_xy=True), metric


# ---------------------------------------------------------------------------
# Points (origins, destinations)
# ---------------------------------------------------------------------------
def is_coordinate(value: object) -> bool:
    """Tell whether ``value`` is a coordinate: two numbers or a shapely Point."""
    if hasattr(value, "geom_type"):
        return getattr(value, "geom_type", None) == "Point"
    return (
        isinstance(value, tuple)
        and len(value) == 2
        and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in value)
    )


def _xy(value: Any) -> tuple[float, float]:
    """Return the x / y of a coordinate tuple or a shapely Point."""
    if hasattr(value, "geom_type"):
        return float(value.x), float(value.y)
    return float(value[0]), float(value[1])


def point_list(points: object, role: str = "origin") -> list[object]:
    """One point or a list of them. A tuple of two numbers is a coordinate."""
    if is_coordinate(points) or isinstance(points, (str, int)):
        return [points]
    if hasattr(points, "item") and getattr(points, "ndim", 1) == 0:  # numpy scalar
        return [points]
    try:
        items = list(points)  # type: ignore[call-overload]
    except TypeError:
        return [points]
    if not items:
        raise ValueError(f"{role}s cannot be empty.")
    return items


def snap_points(
    matrix: NetworkMatrix,
    points: object,
    max_snap_distance: float,
    *,
    role: str = "origin",
    layer: str | None = None,
) -> np.ndarray:
    """Matrix rows of the points (origins or destinations).

    A ``node_id`` is used as is. A coordinate ``(x, y)`` or shapely Point, in
    the network's CRS, is snapped to the nearest node that can be used in
    that ``role``: with outgoing edges for an origin, with incoming edges
    for a destination. If that node is further than ``max_snap_distance``
    metres, it is an error rather than a silent start from (or arrival at)
    a distant point. With ``layer``, only that layer's nodes count, and a
    ``node_id`` is matched as text (the same street node is in several
    layers of the multimodal network).
    """
    import numpy as np
    import pandas as pd
    from scipy.spatial import cKDTree

    label = role.capitalize()
    where = "the network" if layer is None else f"the {layer} layer"
    items = point_list(points, role)
    rows = np.empty(len(items), dtype=np.int64)
    in_layer = layer_mask(matrix, layer)
    if not in_layer.any():
        raise ValueError(f"The network has no {layer} layer.")
    if layer is None:
        layer_rows = np.arange(matrix.n_nodes)
        ids = pd.Index(matrix.nodes["node_id"])
    else:
        layer_rows = np.flatnonzero(in_layer)
        ids = pd.Index(matrix.nodes["node_id"].astype(str).to_numpy()[layer_rows])

    coordinates = [i for i, item in enumerate(items) if is_coordinate(item)]
    is_point = set(coordinates)  # a set: thousands of points stay fast
    for i, item in enumerate(items):
        if i in is_point:
            continue
        position = ids.get_indexer([item if layer is None else str(item)])[0]
        if position < 0:
            raise ValueError(f"{label} node_id {item!r} is not in {where}.")
        rows[i] = layer_rows[position]

    if coordinates:
        transformer, _ = metric_transformer(matrix)
        if role == "destination":
            degree = np.bincount(matrix.indices, minlength=matrix.n_nodes)
        else:
            degree = np.diff(matrix.indptr)
        xy = matrix.nodes[["x", "y"]].to_numpy(dtype=float)
        candidates = np.flatnonzero(
            (degree > 0) & np.isfinite(xy).all(axis=1) & in_layer
        )
        if candidates.size == 0:
            raise ValueError(
                f"{where.capitalize()} has no nodes with edges for a {role}."
            )
        node_x, node_y = transformer.transform(xy[candidates, 0], xy[candidates, 1])
        tree = cKDTree(np.column_stack([node_x, node_y]))
        for i in coordinates:
            item = items[i]
            x, y = _xy(item)
            point = transformer.transform(x, y)
            distance, nearest = tree.query(point)
            if distance > max_snap_distance:
                raise ValueError(
                    f"{label} {x, y} is {distance:.0f} m from the nearest "
                    f"{'network' if layer is None else layer} node, more than "
                    f"max_snap_distance={max_snap_distance:g} m. "
                    "Check that the coordinates are in the network's CRS "
                    f"({matrix.meta.get('crs')})."
                )
            rows[i] = candidates[nearest]
    return rows


# ---------------------------------------------------------------------------
# Vehicles (multimodal network)
# ---------------------------------------------------------------------------
#: Layers of the multimodal network travelled with a vehicle of one's own.
VEHICLE_LAYERS = ("bike", "driving")
#: Cost of picking up a parked vehicle (the model's c^pick): none.
PICK_UP_COST = 0.0
#: ``vehicles`` value for a vehicle waiting at the origin.
AT_ORIGIN = "origin"


@dataclass
class Query:
    """What a search runs on: the network and where each origin starts.

    ``matrix`` is the network with this query's pick-up edges (none without
    ``vehicles``); ``origins`` the walking (or only) row of each origin, the
    one results are labelled with; ``sources`` every row each origin starts
    from at no cost (its walking node and the vehicles waiting there).
    """

    matrix: NetworkMatrix
    origins: np.ndarray
    sources: list[np.ndarray]


def plan_query(
    matrix: NetworkMatrix,
    origins: object,
    vehicles: dict[str, Any] | None,
    max_snap_distance: float,
) -> Query:
    """Snap the origins and put the vehicles of ``vehicles`` on the network.

    ``vehicles`` (multimodal network only) maps ``"bike"`` or ``"driving"``
    (or a synonym) to where that vehicle is:

    - ``"origin"``: at every origin; the search also starts from the nearest
      node of its layer (within ``max_snap_distance``), so the trip may
      begin by riding or driving it.
    - a ``node_id`` or a coordinate: parked there, at a node of both its
      layer and the walking one (the nearest such node to a coordinate).
      Walking there and picking it up (at no cost) becomes possible for
      this query only.

    Without it no vehicle is used: the multimodal network has no edge from
    walking to a vehicle layer, only those to park one.
    """
    import numpy as np

    layer = point_layer(matrix)
    rows = snap_points(matrix, origins, max_snap_distance, layer=layer)
    sources = [np.array([row]) for row in rows]
    if not vehicles:
        return Query(matrix, rows, sources)
    if not is_multimodal(matrix):
        raise ValueError(
            "vehicles needs the multimodal network (download_network(..., "
            "multimodal=True)): on a single-mode network the mode is the vehicle."
        )
    pick_from: list[int] = []
    pick_to: list[int] = []
    for name, place in vehicles.items():
        vehicle = _vehicle_layer(matrix, name)
        if isinstance(place, str) and place == AT_ORIGIN:
            xy = matrix.nodes[["x", "y"]].to_numpy(dtype=float)[rows]
            try:
                waiting = snap_points(
                    matrix,
                    [(float(x), float(y)) for x, y in xy],
                    max_snap_distance,
                    layer=vehicle,
                )
            except ValueError as exc:
                raise ValueError(f"vehicles={{{name!r}: 'origin'}}: {exc}") from None
            sources = [
                np.append(source, row)
                for source, row in zip(sources, waiting, strict=True)
            ]
        else:
            walk, ride = _parking_place(matrix, vehicle, place, max_snap_distance)
            pick_from.append(walk)
            pick_to.append(ride)
    if pick_from:
        matrix = with_edges(
            matrix, np.array(pick_from), np.array(pick_to), PICK_UP_COST
        )
    return Query(matrix, rows, sources)


def _vehicle_layer(matrix: NetworkMatrix, name: str) -> str:
    """Layer of a ``vehicles`` key (``"car"`` -> ``"driving"``), checked."""
    from .._osm import _network_type

    try:
        layer = _network_type(str(name))[1]
    except ValueError:
        layer = None
    if layer not in VEHICLE_LAYERS:
        raise ValueError(
            f"vehicles: {name!r} is not a vehicle; use {' or '.join(VEHICLE_LAYERS)}."
        )
    if not layer_mask(matrix, layer).any():
        raise ValueError(f"vehicles: the network has no {layer} layer.")
    return layer


def _parking_place(
    matrix: NetworkMatrix, vehicle: str, place: object, max_snap_distance: float
) -> tuple[int, int]:
    """Rows (walking, vehicle) of the node where a vehicle is parked."""
    import numpy as np
    from scipy.spatial import cKDTree

    ids = matrix.nodes["node_id"].astype(str).to_numpy()
    walking = {
        node: row
        for row, node in zip(
            np.flatnonzero(layer_mask(matrix, WALKING_LAYER)),
            ids[layer_mask(matrix, WALKING_LAYER)],
            strict=True,
        )
    }
    vehicle_rows = np.flatnonzero(layer_mask(matrix, vehicle))
    shared = np.array(
        [row for row in vehicle_rows if ids[row] in walking], dtype=np.int64
    )
    if shared.size == 0:
        raise ValueError(f"vehicles: no {vehicle} node is also a walking node.")
    if is_coordinate(place):
        transformer, _ = metric_transformer(matrix)
        xy = matrix.nodes[["x", "y"]].to_numpy(dtype=float)[shared]
        node_x, node_y = transformer.transform(xy[:, 0], xy[:, 1])
        x, y = _xy(place)
        distance, nearest = cKDTree(np.column_stack([node_x, node_y])).query(
            transformer.transform(x, y)
        )
        if distance > max_snap_distance:
            raise ValueError(
                f"vehicles: the {vehicle} vehicle at {x, y} is {distance:.0f} m from "
                f"the nearest node where it can be parked, more than "
                f"max_snap_distance={max_snap_distance:g} m."
            )
        ride = int(shared[nearest])
    else:
        found = [row for row in shared if ids[row] == str(place)]
        if not found:
            raise ValueError(
                f"vehicles: {vehicle} node {place!r} is not a place where the "
                f"vehicle can be left: it must be a node of both the {vehicle} "
                "and the walking networks."
            )
        ride = int(found[0])
    return int(walking[ids[ride]]), ride


def with_edges(
    matrix: NetworkMatrix, rows: np.ndarray, cols: np.ndarray, cost: float
) -> NetworkMatrix:
    """Return ``matrix`` plus edges ``rows[i] -> cols[i]`` of ``cost`` in every weight.

    The edges stay sorted by row and column, as the CSR format keeps them.
    """
    import dataclasses

    import numpy as np

    n = matrix.n_nodes
    old_rows = np.repeat(np.arange(n), np.diff(matrix.indptr))
    all_rows = np.concatenate([old_rows, rows])
    all_cols = np.concatenate([matrix.indices, cols])
    order = np.lexsort((all_cols, all_rows))
    added = np.full(len(rows), cost, dtype=np.float64)
    weights = {
        name: np.concatenate([values, added])[order]
        for name, values in matrix.weights.items()
    }
    edge_type = None
    if matrix.edge_type is not None:
        kinds = np.full(len(rows), "pick_up", dtype=object)
        edge_type = np.concatenate([matrix.edge_type.astype(object), kinds])[order]
    counts = np.bincount(all_rows, minlength=n)
    indptr = np.concatenate([[0], np.cumsum(counts)]).astype(matrix.indptr.dtype)
    return dataclasses.replace(
        matrix,
        indptr=indptr,
        indices=all_cols[order].astype(matrix.indices.dtype),
        weights=weights,
        edge_type=edge_type,
    )


# ---------------------------------------------------------------------------
# Travel costs
# ---------------------------------------------------------------------------
def travel_costs(
    matrix: NetworkMatrix,
    weight: str,
    sources: Sequence[Any],
    limit: float,
    *,
    merge_origins: bool,
) -> np.ndarray:
    """Cost from the origins to every node, ``inf`` beyond ``limit``.

    ``sources`` holds the row, or the rows, each origin starts from at no
    cost (an array of rows: one per origin). One row
    of costs per origin, the cheapest from any of its rows; or a single row
    (the cost from the nearest origin) with ``merge_origins``. Origins that
    start from one row each share one scipy Dijkstra.
    """
    import numpy as np
    from scipy.sparse.csgraph import dijkstra

    sources = [np.atleast_1d(source) for source in sources]
    graph = matrix.to_scipy(weight)
    if merge_origins:
        rows = np.unique(np.concatenate(sources))
        return np.atleast_2d(
            dijkstra(graph, directed=True, indices=rows, limit=limit, min_only=True)
        )
    if all(len(source) == 1 for source in sources):
        rows = np.array([source[0] for source in sources])
        return np.atleast_2d(dijkstra(graph, directed=True, indices=rows, limit=limit))
    return np.vstack(
        [
            dijkstra(graph, directed=True, indices=source, limit=limit, min_only=True)
            for source in sources
        ]
    )

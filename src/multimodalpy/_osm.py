"""OpenStreetMap networks: download (osmnx) and standardization.

This module downloads the walking, bike and driving networks of a study
area with ``osmnx`` and converts an ``osmnx`` graph into normalized node and edge
layers ready for GeoPandas / QGIS. Its most important part is the
explicit creation of topology nodes (intersections, endpoints and linear
vertices) from the edges' geometry, so the network stays complete even
when ``osmnx`` simplifies the routing graph.

Private module: the public entry point is ``multimodalpy.network``.

Main functions:

- ``normalize_osm_graph(graph, ...)``              -> ``(nodes_gdf, edges_gdf)``
- ``derive_topology_nodes_from_edges(...)``        -> topology nodes layer
- ``split_edges_with_topology_nodes(...)``         -> edges split at real nodes
- ``add_mode_travel_time(edges, nodes, mode=...)`` -> travel time (``tts``)
- ``build_final_osm_layers(graph, ...)``           -> final layers ready to export
- ``add_edge_travel_time(graph, speed_kmh)``       -> simple travel time (legacy)
- ``download_osm(boundary, modes=...)``             -> download + final layers

Several modes are downloaded with a single Overpass query (see
``_SharedDownload``), and each network is then built from it exactly as
``osmnx.graph_from_polygon`` builds it from its own query.

No file is written here; that's done by ``_writers``.
"""

from __future__ import annotations

import json
import logging
import re
import tempfile
import warnings
from collections import Counter, OrderedDict
from collections.abc import Callable, Iterable
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

if TYPE_CHECKING:
    import geopandas as gpd
    import networkx as nx

from ._boundaries import study_area_geometry
from ._overpass import (
    OSMDownloadError,
    call_overpass,
    overpass_error,
    overpass_server,
    overpass_settings,
)
from ._text import normalize_name

logger = logging.getLogger(__name__)

# CRS of the graphs downloaded by osmnx. The output CRS is decided in the
# main function (``main``); defaults to WGS84 (EPSG:4326), the universal CRS.
SOURCE_CRS = "EPSG:4326"
# Decimals used to decide that two vertices are the same topology node.
# The topology is always built in a projected CRS in metres (see
# ``_metric_crs``), never in the output CRS, so 3 decimals means 1 mm
# whatever ``output_crs`` the user asks for. Rounding in the output CRS
# made the result depend on it: in EPSG:4326, 3 decimals of a degree is
# ~100 m and merged separate intersections into a single node.
TOPOLOGY_ROUND_DIGITS = 3


def _json_safe(value: object) -> object:
    """Convert a value to a type serializable in GeoJSON/attributes."""
    try:
        if value != value:  # NaN
            return None
    except Exception:
        pass
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    try:
        return json.dumps(value, ensure_ascii=False)
    except TypeError:
        return str(value)


def _clean_for_file(gdf: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """Clean non-scalar columns so the layer can be exported to a file."""
    cleaned = gdf.copy()
    for column in cleaned.columns:
        if column != cleaned.geometry.name:
            cleaned[column] = cleaned[column].map(_json_safe)
    return cleaned


def _coord_key(
    x: float, y: float, round_digits: int = TOPOLOGY_ROUND_DIGITS
) -> tuple[float, float]:
    return (round(float(x), round_digits), round(float(y), round_digits))


def _is_metric(crs) -> bool:
    """Return True if ``crs`` is projected and its axes are in metres."""
    if crs is None or not crs.is_projected:
        return False
    return all(axis.unit_name in {"metre", "meter"} for axis in crs.axis_info[:2])


def _metric_crs(*gdfs: gpd.GeoDataFrame | None):
    """Choose the projected CRS (in metres) the topology is built in.

    If the data is already in a metric projected CRS, that one is kept;
    otherwise (e.g. EPSG:4326, as osmnx returns it) the local UTM zone is
    estimated from the data. The choice depends only on the input data,
    never on the requested output CRS, so the resulting network is the
    same whatever ``output_crs`` is. Returns ``None`` if there is no
    geometry to decide from.
    """
    for gdf in gdfs:
        if gdf is None or gdf.crs is None or gdf.empty:
            continue
        if _is_metric(gdf.crs):
            return gdf.crs
        return gdf.estimate_utm_crs()
    return None


def _column_values(gdf: gpd.GeoDataFrame, column: str) -> list:
    """Values of ``column`` as a plain list, or ``None`` per row if it's absent.

    Equivalent to ``row.get(column)`` inside ``iterrows()``, without
    building a pandas Series per row.
    """
    if column in gdf.columns:
        return gdf[column].tolist()
    return [None] * len(gdf)


def _iter_line_coords(geometry) -> list[list[tuple[float, float]]]:
    if geometry is None or geometry.is_empty:
        return []
    if geometry.geom_type == "LineString":
        return [list(geometry.coords)]
    if geometry.geom_type == "MultiLineString":
        return [list(part.coords) for part in geometry.geoms]
    return []


def _flatten_to_string(value: object, sep: str = ";") -> object:
    """Flatten list-valued columns into a single string.

    Applies to ``highway``, ``lanes``, ``maxspeed`` and ``name``, joining
    their values with ``sep``.

    OSMnx stores a list in these fields when a simplified edge comes from
    several OSM 'ways' with different values for that attribute (e.g.
    ``highway=['residential', 'tertiary']``). After exporting to a file
    (GeoJSON/Shapefile/GeoPackage) lists aren't a valid column type, so
    they're flattened to text here.
    """
    if value is None:
        return None
    if isinstance(value, (list, tuple, set)):
        parts = [str(v) for v in value if v is not None]
        return sep.join(parts) if parts else None
    return value


def _first_if_list(value: object) -> object:
    """Keep the first element if the value is a list (e.g. ``oneway``/``reversed``)."""
    if isinstance(value, (list, tuple)):
        return value[0] if value else None
    return value


def _primary_highway(value: object) -> object:
    """Return a single valid OSM ``highway`` label.

    When simplifying the graph, osmnx merges several 'ways' into one
    edge, and ``_flatten_to_string`` joins their labels with ';'
    (``"footway;steps"``), a value that doesn't exist in OSM. This
    resolves it by keeping the first one; the original is kept in
    ``hwy_raw``.

    Not to be confused with :func:`_normalize_highway`, which groups by
    free-flow speed and collapses any walkable way to ``"footway"``.
    That's useful for picking a speed, but not for labeling: it would
    turn ``track`` or ``path`` into ``footway``.
    """
    if value is None:
        return None
    tokens = [token.strip() for token in str(value).split(";") if token.strip()]
    return tokens[0] if tokens else None


def derive_topology_nodes_from_edges(
    nodes: gpd.GeoDataFrame,
    edges: gpd.GeoDataFrame,
    *,
    layer_id: str,
    round_digits: int = TOPOLOGY_ROUND_DIGITS,
) -> gpd.GeoDataFrame:
    """Build a complete nodes layer from the edges' vertices.

    OSMnx's simplified graphs keep the routing graph compact, so the
    geometry's intermediate vertices aren't always present in the
    exported nodes layer. This function creates one node per unique edge
    vertex and classifies it as an endpoint, linear vertex or
    intersection. If a derived node matches an original OSMnx node, its
    metadata is kept.

    Vertices are matched in a projected CRS in metres (see
    ``_metric_crs``): if the layers come in a geographic CRS they are
    projected for the matching and the result is returned in the edges'
    original CRS. ``round_digits`` is therefore in metres (3 = 1 mm).
    Each node keeps the exact coordinates of its first occurrence, not the
    rounded matching key.
    """
    import geopandas as gpd
    from shapely.geometry import Point

    if edges.empty:
        return nodes.copy()

    output_crs = edges.crs
    work_crs = _metric_crs(edges)
    if work_crs is not None and not _is_metric(edges.crs):
        edges = edges.to_crs(work_crs)
        if not nodes.empty and nodes.crs is not None:
            nodes = nodes.to_crs(work_crs)

    # Plain lists instead of ``iterrows()``, which builds a pandas Series
    # per row and was most of the cost of this function on large networks.
    original_by_coord: dict[tuple[float, float], dict] = {}
    if not nodes.empty:
        attributes = nodes.drop(columns=nodes.geometry.name).to_dict("records")
        for geom, attrs in zip(nodes.geometry, attributes, strict=True):
            if geom is None or geom.is_empty:
                continue
            key = _coord_key(geom.x, geom.y, round_digits)
            original_by_coord.setdefault(key, attrs)

    stats: dict[tuple[float, float], dict[str, object]] = {}
    for edge_geometry in edges.geometry:
        seen_in_feature: set[tuple[float, float]] = set()
        for part in _iter_line_coords(edge_geometry):
            if len(part) < 2:
                continue

            endpoint_keys = {
                _coord_key(part[0][0], part[0][1], round_digits),
                _coord_key(part[-1][0], part[-1][1], round_digits),
            }
            for coord in part:
                x, y = coord[0], coord[1]
                key = _coord_key(x, y, round_digits)
                entry = stats.setdefault(
                    key,
                    {
                        # Exact coordinates of the first occurrence.
                        "x": float(x),
                        "y": float(y),
                        "incident_segment_count": 0,
                        "incident_feature_count": 0,
                        "endpoint_occurrences": 0,
                        "vertex_occurrences": 0,
                    },
                )
                entry["vertex_occurrences"] = cast(int, entry["vertex_occurrences"]) + 1
                seen_in_feature.add(key)
                if key in endpoint_keys:
                    entry["endpoint_occurrences"] = (
                        cast(int, entry["endpoint_occurrences"]) + 1
                    )
            # part[1:] is always one shorter, by design
            for start, end in zip(part, part[1:], strict=False):
                start_key = _coord_key(start[0], start[1], round_digits)
                end_key = _coord_key(end[0], end[1], round_digits)
                if start_key == end_key:
                    continue
                stats[start_key]["incident_segment_count"] = (
                    cast(int, stats[start_key]["incident_segment_count"]) + 1
                )
                stats[end_key]["incident_segment_count"] = (
                    cast(int, stats[end_key]["incident_segment_count"]) + 1
                )

        for key in seen_in_feature:
            stats[key]["incident_feature_count"] = (
                cast(int, stats[key]["incident_feature_count"]) + 1
            )

    role_counts: Counter[str] = Counter()
    records: list[dict[str, object]] = []
    geometries: list[Point] = []
    for idx, (key, entry) in enumerate(stats.items(), start=1):
        degree = cast(int, entry["incident_segment_count"])
        endpoint_occurrences = cast(int, entry["endpoint_occurrences"])
        if degree <= 0:
            node_role = "isolated_vertex"
        elif degree == 1:
            node_role = "endpoint"
        elif degree == 2:
            node_role = (
                "through_endpoint" if endpoint_occurrences > 0 else "linear_vertex"
            )
        else:
            node_role = "intersection"
        role_counts[node_role] += 1

        original = original_by_coord.get(key, {})
        original_osm_id = original.get("osm_id")
        record = {
            **original,
            "node_id": original.get("node_id")
            or original_osm_id
            or f"{layer_id}_topology_node_{idx:07d}",
            "source_osm_id": original_osm_id,
            "type": "node",
            "layer": layer_id,
            "feature_role": "node",
            "node_role": node_role,
            "node_origin": "osm_node" if original else "derived_from_edge_geometry",
            "incident_segment_count": degree,
            "incident_feature_count": cast(int, entry["incident_feature_count"]),
            "endpoint_occurrences": endpoint_occurrences,
            "vertex_occurrences": cast(int, entry["vertex_occurrences"]),
            "coordinate_round_digits": round_digits,
        }
        records.append(record)
        geometries.append(Point(cast(float, entry["x"]), cast(float, entry["y"])))

    topology_nodes = gpd.GeoDataFrame(records, geometry=geometries, crs=edges.crs)
    if output_crs is not None and topology_nodes.crs != output_crs:
        topology_nodes = topology_nodes.to_crs(output_crs)
    topology_nodes.attrs["node_role_counts"] = dict(sorted(role_counts.items()))
    return _clean_for_file(topology_nodes)


# ---------------------------------------------------------------------------
# Splitting edges at real topology nodes
# ---------------------------------------------------------------------------
def split_edges_with_topology_nodes(
    edges: gpd.GeoDataFrame,
    topology_nodes: gpd.GeoDataFrame,
    *,
    round_digits: int = TOPOLOGY_ROUND_DIGITS,
    split_roles: tuple[str, ...] = (
        "intersection",
        "through_endpoint",
        "linear_vertex",
    ),
) -> gpd.GeoDataFrame:
    """Split each edge into segments between "real" topology nodes.

    A simplified OSMnx graph only keeps the endpoints (``u``/``v``) of
    each edge as nodes. If there's a point within that geometry where
    another street actually crosses or ends (e.g. a dead-end street that
    connects mid-block), that point stays "hidden" as just another
    vertex of the geometry. This function uses the topology nodes layer
    (see ``derive_topology_nodes_from_edges``) to cut the edge exactly at
    those points, generating shorter segments with their own
    ``from_node`` / ``to_node`` and a ``length`` distributed
    proportionally to the edge's original length.

    ``split_roles`` controls which topology-node types count as valid
    cut points. By default it cuts at:

    - "intersection": several edges converge there.
    - "through_endpoint": another edge's endpoint falls there, even if
      the degree is 2.
    - "linear_vertex": any other intermediate vertex of the geometry (a
      plain shape point, with no other edge touching it). Included to
      get the finest possible segment at every original geometry
      vertex; this also brings the split closer to the real boundaries
      between the OSM 'ways' that were merged into the same simplified
      edge (information that would otherwise be lost). Note: since it
      cuts at every vertex, edges with very detailed geometries (curvy
      streets, etc.) will generate many more segments and nodes than
      before.

    To go back to the previous behavior (not cutting at plain shape
    vertices), pass ``split_roles=("intersection", "through_endpoint")``.

    As in ``derive_topology_nodes_from_edges``, vertices are matched in a
    projected CRS in metres; layers in a geographic CRS are projected for
    the matching and the result is returned in the edges' original CRS.
    """
    import math

    import geopandas as gpd
    from shapely.geometry import LineString

    if edges.empty:
        return edges.copy()

    output_crs = edges.crs
    work_crs = _metric_crs(edges)
    if work_crs is not None and not _is_metric(edges.crs):
        edges = edges.to_crs(work_crs)
    if (
        topology_nodes is not None
        and not topology_nodes.empty
        and topology_nodes.crs is not None
        and edges.crs is not None
        and topology_nodes.crs != edges.crs
    ):
        topology_nodes = topology_nodes.to_crs(edges.crs)

    # Plain lists instead of ``iterrows()`` (see
    # ``derive_topology_nodes_from_edges``). Only ``node_id`` and
    # ``node_role`` of each topology node are needed here.
    node_lookup: dict[tuple[float, float], dict] = {}
    if topology_nodes is not None and not topology_nodes.empty:
        has_node_id = "node_id" in topology_nodes.columns
        node_ids = _column_values(topology_nodes, "node_id")
        node_roles = _column_values(topology_nodes, "node_role")
        for geom, node_id, node_role in zip(
            topology_nodes.geometry, node_ids, node_roles, strict=True
        ):
            if geom is None or geom.is_empty:
                continue
            key = _coord_key(geom.x, geom.y, round_digits)
            found = {"node_role": node_role}
            if has_node_id:  # otherwise from/to fall back to the osmnx u/v
                found["node_id"] = node_id
            node_lookup[key] = found

    records: list[dict[str, object]] = []
    edge_attributes = edges.drop(columns=edges.geometry.name).to_dict("records")
    for edge_geometry, base_attrs in zip(edges.geometry, edge_attributes, strict=True):
        parts = _iter_line_coords(edge_geometry)
        if not parts:
            continue

        edge_length_m = float(base_attrs.get("length") or 0.0)

        for part in parts:
            if len(part) < 2:
                continue

            # Cut points: always the endpoints, plus any intermediate
            # vertex that corresponds to a "real" topology node.
            split_indices = {0, len(part) - 1}
            for i in range(1, len(part) - 1):
                coord = part[i]
                x, y = coord[0], coord[1]
                key = _coord_key(x, y, round_digits)
                node = node_lookup.get(key)
                if node is not None and node.get("node_role") in split_roles:
                    split_indices.add(i)
            ordered_indices = sorted(split_indices)

            # "Planar" length of each micro-segment, only used to
            # distribute the real length (meters) proportionally across
            # the segments.
            # Same value as ``LineString([a, b]).length``, without creating
            # a shapely object per micro-segment.
            seg_planar_lengths = [
                math.sqrt((x1 - x0) * (x1 - x0) + (y1 - y0) * (y1 - y0))
                for (x0, y0, *_), (x1, y1, *_) in zip(part, part[1:], strict=False)
            ]
            total_planar = sum(seg_planar_lengths) or 1e-12
            # sliding window, lengths differ by one on purpose
            for start_idx, end_idx in zip(
                ordered_indices[:-1], ordered_indices[1:], strict=False
            ):
                if start_idx == end_idx:
                    continue
                sub_coords = part[start_idx : end_idx + 1]
                if len(sub_coords) < 2:
                    continue
                sub_geom = LineString(sub_coords)
                sub_planar = sum(seg_planar_lengths[start_idx:end_idx])
                fraction = sub_planar / total_planar
                sub_length_m = edge_length_m * fraction

                start_key = _coord_key(sub_coords[0][0], sub_coords[0][1], round_digits)
                end_key = _coord_key(sub_coords[-1][0], sub_coords[-1][1], round_digits)
                start_node = node_lookup.get(start_key, {})
                end_node = node_lookup.get(end_key, {})

                record = dict(base_attrs)
                record["from_node"] = start_node.get("node_id", base_attrs.get("from"))
                record["to_node"] = end_node.get("node_id", base_attrs.get("to"))
                record["length"] = sub_length_m
                record["geometry"] = sub_geom
                records.append(record)

    split_gdf = gpd.GeoDataFrame(records, geometry="geometry", crs=edges.crs)
    if output_crs is not None and split_gdf.crs != output_crs:
        split_gdf = split_gdf.to_crs(output_crs)
    return split_gdf


# ---------------------------------------------------------------------------
# Free-flow speeds and stop penalties by mode
# ---------------------------------------------------------------------------
# Default speeds (km/h) by road type, used for "drive" when there's no
# valid maxspeed.
DEFAULT_HWY_SPEEDS_KMH: dict[str, float] = {
    "motorway": 100,
    "motorway_link": 70,
    "trunk": 80,
    "trunk_link": 50,
    "primary": 60,
    "primary_link": 40,
    "secondary": 50,
    "secondary_link": 40,
    "tertiary": 40,
    "tertiary_link": 30,
    "residential": 30,
    "living_street": 15,
    "unclassified": 30,
    "service": 20,
}

# Free-flow speed profile per mode. "walk" always uses a constant speed;
# "bike" has a hard cap even if the tag suggests a higher speed; "drive"
# uses ``maxspeed`` if valid, otherwise the per-road-type table.
MODE_SPEED_PROFILES: dict[str, dict[str, object]] = {
    "drive": {
        "hwy_speeds_kmh": DEFAULT_HWY_SPEEDS_KMH,
        "fallback_speed_kmh": 30.0,
        "max_speed_kmh": None,
        "use_maxspeed_tag": True,
    },
    "bike": {
        "hwy_speeds_kmh": None,
        "fallback_speed_kmh": 15.0,
        "max_speed_kmh": 25.0,  # hard cap: bikes can't exceed 25-30 km/h
        "use_maxspeed_tag": False,
    },
    "walk": {
        "hwy_speeds_kmh": None,
        "fallback_speed_kmh": 5.0,  # constant speed of 5 km/h
        "max_speed_kmh": 5.0,
        "use_maxspeed_tag": False,
    },
}

# Stop penalty (seconds) applied on arrival at a node, based on the
# node's ``highway`` tag (traffic signals, stop, etc.) or, if no tag is
# available, the node's generic topological role ("intersection").
# "walk" carries no penalty: the constant speed given takes priority.
MODE_STOP_PENALTIES_SEC: dict[str, dict[str, float]] = {
    "drive": {
        "traffic_signals": 15.0,
        "stop": 4.0,
        "mini_roundabout": 3.0,
        "give_way": 2.0,
        "crossing": 3.0,
        "generic_intersection": 6.0,
    },
    "bike": {
        "traffic_signals": 8.0,
        "stop": 3.0,
        "mini_roundabout": 2.0,
        "give_way": 1.0,
        "crossing": 2.0,
        "generic_intersection": 3.0,
    },
    "walk": {},
}


def _parse_maxspeed_kmh(value: object) -> float | None:
    """Parse the OSM ``maxspeed`` tag.

    Accepts a number, text, a list, "30 mph", or ';'-separated values
    like "30;50" or "20;walk".
    """
    if value is None:
        return None
    if isinstance(value, (list, tuple, set)):
        parts = value
    elif isinstance(value, (int, float)):
        return float(value)
    else:
        text = str(value).strip().lower()
        if not text or text in {"none", "signals", "variable", "walk"}:
            return None
        parts = text.split(";") if ";" in text else [text]

    numeric_values: list[float] = []
    for part in parts:
        part_text = str(part).strip().lower()
        if not part_text or part_text in {"none", "signals", "variable", "walk"}:
            continue
        match = re.search(r"(\d+(\.\d+)?)", part_text)
        if not match:
            continue
        number = float(match.group(1))
        numeric_values.append(number * 1.60934 if "mph" in part_text else number)

    if not numeric_values:
        return None
    return max(numeric_values)


# Any known pedestrian/walkway variant in OSM collapses to "footway".
WALKING_HIGHWAY_ALIASES: set[str] = {
    "footway",
    "path",
    "steps",
    "pedestrian",
    "living_street",
    "track",
    "corridor",
    "elevator",
    "bridleway",
}


def _normalize_highway(highway_value: object) -> object:
    """Normalize compound highway tags (';'-separated or lists).

    Collapses any known pedestrian variant to 'footway'.
    """
    if isinstance(highway_value, (list, tuple)):
        tokens = [str(v) for v in highway_value if v is not None]
    elif isinstance(highway_value, str) and ";" in highway_value:
        tokens = highway_value.split(";")
    elif highway_value is None:
        return highway_value
    else:
        tokens = [str(highway_value)]

    tokens = [t.strip() for t in tokens if t and t.strip()]
    if any(t in WALKING_HIGHWAY_ALIASES for t in tokens):
        return "footway"
    return tokens[0] if tokens else highway_value


def _hwy_free_flow_speed_kmh(highway_value: object, profile: dict) -> float:
    hwy_speeds = profile.get("hwy_speeds_kmh")
    fallback = float(profile["fallback_speed_kmh"])
    if not hwy_speeds:
        return fallback
    highway_value = _normalize_highway(highway_value)
    return float(hwy_speeds.get(highway_value, fallback))


def add_mode_travel_time(
    edges: gpd.GeoDataFrame,
    nodes: gpd.GeoDataFrame,
    *,
    mode: str,
    length_col: str = "length",
    to_node_col: str = "to_node",
    output_col: str = "tts",
) -> gpd.GeoDataFrame:
    """Compute the travel time per edge (``tts``, in seconds).

    time = free_flow_time (length / speed) + stop_penalty

    - ``walk``: constant speed of 5 km/h, no stop penalty.
    - ``bike``: speed capped at a maximum of 25 km/h (even if the
      segment suggests more), with a reduced stop penalty compared to
      driving.
    - ``drive``: speed from ``maxspeed``/road type, with a stop penalty
      based on the arrival node's type (traffic signals, stop, etc., or
      a generic penalty if the node is an intersection with no known
      tag).

    The penalty is applied based on the **arrival** node
    (``to_node``): every time the route enters a node with a stop,
    the corresponding delay is added.
    """
    if mode not in MODE_SPEED_PROFILES:
        valid = ", ".join(sorted(MODE_SPEED_PROFILES))
        raise ValueError(f"Mode '{mode}' not supported. Valid values: {valid}")

    profile = MODE_SPEED_PROFILES[mode]
    penalties = MODE_STOP_PENALTIES_SEC.get(mode, {})

    # Plain lists instead of ``iterrows()`` (see
    # ``derive_topology_nodes_from_edges``).
    node_role_by_id: dict[object, object] = {}
    node_highway_by_id: dict[object, object] = {}
    if nodes is not None and not nodes.empty and "node_id" in nodes.columns:
        for node_id, node_role, node_highway in zip(
            _column_values(nodes, "node_id"),
            _column_values(nodes, "node_role"),
            _column_values(nodes, "highway"),
            strict=True,
        ):
            node_role_by_id[node_id] = node_role
            node_highway_by_id[node_id] = node_highway

    edges = edges.copy()
    travel_times: list[float] = []
    for length, maxspeed, highway, to_node in zip(
        _column_values(edges, length_col),
        _column_values(edges, "maxspeed"),
        _column_values(edges, "highway"),
        _column_values(edges, to_node_col),
        strict=True,
    ):
        length_m = float(length or 0.0)

        if profile.get("use_maxspeed_tag"):
            speed_kmh = _parse_maxspeed_kmh(maxspeed)
            if not speed_kmh:
                speed_kmh = _hwy_free_flow_speed_kmh(highway, profile)
        else:
            speed_kmh = cast(float, profile["fallback_speed_kmh"])

        max_speed_kmh = profile.get("max_speed_kmh")
        if max_speed_kmh is not None:
            speed_kmh = min(speed_kmh, cast(float, max_speed_kmh))
        if not speed_kmh or speed_kmh <= 0:
            speed_kmh = cast(float, profile["fallback_speed_kmh"])

        meters_per_sec = speed_kmh * 1000 / 3600
        free_flow_sec = length_m / meters_per_sec if meters_per_sec > 0 else 0.0

        penalty_sec = 0.0
        if penalties:
            node_highway_tag = node_highway_by_id.get(to_node)
            node_role = node_role_by_id.get(to_node)
            if node_highway_tag in penalties:
                penalty_sec = penalties[node_highway_tag]
            elif node_role == "intersection":
                penalty_sec = penalties.get("generic_intersection", 0.0)

        travel_times.append(free_flow_sec + penalty_sec)

    edges[output_col] = travel_times
    return edges


def add_edge_travel_time(
    graph: nx.MultiDiGraph, travel_speed_kmh: float
) -> nx.MultiDiGraph:
    """Add travel time (minutes) to the edges using length and speed.

    Simple (legacy) version: constant speed for the whole graph, no stop
    penalty. For the per-mode calculation with a stop penalty, use
    ``add_mode_travel_time``.
    """
    meters_per_minute = travel_speed_kmh * 1000 / 60
    if meters_per_minute <= 0:
        raise ValueError("travel_speed_kmh must be greater than zero.")

    for _u, _v, _key, data in graph.edges(data=True, keys=True):
        length = data.get("length")
        if length is not None:
            data["time"] = float(length) / meters_per_minute
    return graph


def normalize_osm_graph(
    graph: nx.MultiDiGraph,
    *,
    layer_id: str,
    output_crs: str | None = SOURCE_CRS,
    travel_speed_kmh: float | None = None,
    topology_nodes: bool = True,
    clean_edges_for_export: bool = True,
) -> tuple[gpd.GeoDataFrame, gpd.GeoDataFrame]:
    """Normalize an OSMnx graph into node and edge GeoDataFrames.

    Returns
    -------
        nodes_gdf: OSM graph nodes (intersections/endpoints after
            OSMnx's simplification, or full topology nodes if
            ``topology_nodes=True``).
        edges_gdf: OSM graph edges with their attributes.

    The topology is always derived in a projected CRS in metres chosen
    from the graph itself (see ``_metric_crs``), and only then reprojected
    to ``output_crs``, so the nodes do not depend on the output CRS.
    ``output_crs=None`` leaves both layers in that metric working CRS
    (used by ``build_final_osm_layers``, which still needs to split the
    edges before reprojecting).

    ``clean_edges_for_export=False`` leaves the edges' list-valued
    columns (``osmid``, ``highway``, ``lanes``, ``maxspeed``, ``name``,
    ``reversed``) as Python lists instead of converting them to JSON
    text. Used internally by ``build_final_osm_layers``, which needs the
    "live" lists to explode them (``explode('osmid')``) and flatten them
    before exporting. To export these edges directly to a file, either
    keep the default (``True``) or clean them afterward with
    ``_clean_for_file``.
    """
    import osmnx as ox

    if travel_speed_kmh is not None:
        graph = add_edge_travel_time(graph, travel_speed_kmh)

    nodes, edges = ox.graph_to_gdfs(graph, nodes=True, edges=True)

    nodes = nodes.reset_index().rename(columns={"osmid": "osm_id"})
    edges = edges.reset_index()
    if "u" in edges.columns and "v" in edges.columns:
        edges["from"] = edges["u"]
        edges["to"] = edges["v"]

    nodes["type"] = "node"
    edges["type"] = "edge"
    nodes["layer"] = layer_id
    edges["layer"] = layer_id

    work_crs = _metric_crs(edges, nodes) or edges.crs
    nodes = _clean_for_file(nodes.to_crs(work_crs))
    edges = edges.to_crs(work_crs)
    edges = _clean_for_file(edges) if clean_edges_for_export else edges
    if topology_nodes:
        nodes = derive_topology_nodes_from_edges(nodes, edges, layer_id=layer_id)
    if output_crs is not None:
        nodes = nodes.to_crs(output_crs)
        edges = edges.to_crs(output_crs)
    return nodes, edges


# ---------------------------------------------------------------------------
# Full pipeline: OSMnx graph -> final node/edge layers
# ---------------------------------------------------------------------------
FINAL_EDGE_COLUMNS = [
    "osmid",
    "from_node",
    "to_node",
    "highway",
    "hwy_raw",
    "lanes",
    "maxspeed",
    "spd_raw",
    "name",
    "oneway",
    "reversed",
    "length",
    "tts",
    "connector",
    "geometry",
]
FINAL_EDGE_RENAME = {"osmid": "edge_id"}
# Standard schema of the exported OSM edges, identical in every output
# format (GeoPackage, GeoJSON, Shapefile and NetworkX): same names, same
# order, and always present (empty when the network has no such tag).
STANDARD_EDGE_COLUMNS = [FINAL_EDGE_RENAME.get(c, c) for c in FINAL_EDGE_COLUMNS]
FINAL_NODE_COLUMNS = ["node_id", "node_role", "geometry"]


def build_final_osm_layers(
    graph: nx.MultiDiGraph,
    *,
    layer_id: str,
    mode: str,
    output_crs: str = SOURCE_CRS,
    round_digits: int = TOPOLOGY_ROUND_DIGITS,
) -> tuple[gpd.GeoDataFrame, gpd.GeoDataFrame]:
    """Full pipeline: OSMnx graph -> final node and edge layers.

    Steps:

    1. Normalize the graph (``normalize_osm_graph``): nodes + edges +
       topology nodes derived from the geometry.
    2. Split each edge at the "real" topology nodes
       (``split_edges_with_topology_nodes``), generating
       ``from_node`` / ``to_node``.
    3. Explode ``osmid`` (one row per original osmid merged into the
       simplified edge) and convert the list-valued columns to text
       (``highway``, ``lanes``, ``maxspeed``, ``name``).
    4. Compute the travel time (``tts``, seconds) based on the mode
       (``drive``/``bike``/``walk``), with free-flow speed + a stop
       penalty based on the arrival node (``add_mode_travel_time``).
    5. Select and rename the final node columns (``node_id``,
       ``node_role``, ``geometry``) and edge columns, always all of
       them and in this order (``STANDARD_EDGE_COLUMNS``): ``edge_id``,
       ``from_node``, ``to_node``, ``highway``, ``hwy_raw``, ``lanes``,
       ``maxspeed``, ``spd_raw``, ``name``, ``oneway``, ``reversed``,
       ``length``, ``tts``, ``connector``, ``geometry``.

    ``connector`` is ``True`` on the roads added outside the study area to
    join the parts of a multi-part municipality (the graph's ``connector``
    edge attribute, see ``download_osm``) and ``False``
    everywhere else.

    Steps 1-2 run in a projected CRS in metres chosen from the graph
    (``_metric_crs``); both layers are reprojected to ``output_crs`` only
    at the end, so the network's topology is the same for any output CRS.
    """
    nodes, edges = normalize_osm_graph(
        graph,
        layer_id=layer_id,
        output_crs=None,  # stay in the metric working CRS until the end
        topology_nodes=True,
        clean_edges_for_export=False,
    )

    edges = split_edges_with_topology_nodes(edges, nodes, round_digits=round_digits)

    if "osmid" in edges.columns:
        edges = edges.explode("osmid", ignore_index=True)

    for col in ("highway", "lanes", "maxspeed", "name"):
        if col in edges.columns:
            edges[col] = edges[col].map(_flatten_to_string)
    for col in ("oneway", "reversed"):
        if col in edges.columns:
            edges[col] = edges[col].map(_first_if_list)

    edges = add_mode_travel_time(edges, nodes, mode=mode)
    if "_tts_file" in edges.columns:
        # A local network that already had travel times (see _local_osm):
        # kept, shared out by length if the edge was split.
        import pandas as pd

        given = pd.to_numeric(edges["_tts_file"], errors="coerce")
        whole = pd.to_numeric(edges["_len_file"], errors="coerce")
        share = (edges["length"] / whole).where(whole > 0, 1.0)
        edges["tts"] = (given * share).where(given.notna(), edges["tts"])

    # Done after computing travel time, so that calculation still sees
    # the original values.
    if "highway" in edges.columns:
        edges["hwy_raw"] = edges["highway"]
        edges["highway"] = edges["highway"].map(_primary_highway)
    if "maxspeed" in edges.columns:
        edges["spd_raw"] = edges["maxspeed"]
        edges["maxspeed"] = edges["maxspeed"].map(_parse_maxspeed_kmh)

    # Only edges added to join the parts of a multi-part area carry
    # connector=True; edges without the attribute are ordinary ones.
    edges["connector"] = (
        edges["connector"].eq(True) if "connector" in edges.columns else False
    )

    # Every standard column is always present, in the standard order,
    # even if this network has no such tag (e.g. no ``lanes`` on a
    # walking network): missing ones are added empty.
    for col in FINAL_EDGE_COLUMNS:
        if col not in edges.columns:
            edges[col] = None
    edges_final = _clean_for_file(edges[FINAL_EDGE_COLUMNS]).rename(
        columns=FINAL_EDGE_RENAME
    )

    node_cols = [c for c in FINAL_NODE_COLUMNS if c in nodes.columns]
    nodes_final = _clean_for_file(nodes[node_cols])

    # A fixed order, from the network itself: the same streets give the same
    # files (and matrix rows) whether they were downloaded or read from a
    # file, where the graph's own order differs.
    nodes_final = nodes_final.iloc[
        sorted(range(len(nodes_final)), key=_ordered(nodes_final, ["node_id"]))
    ].reset_index(drop=True)
    edges_final = edges_final.iloc[
        sorted(
            range(len(edges_final)),
            key=_ordered(edges_final, ["from_node", "to_node", "edge_id"]),
        )
    ].reset_index(drop=True)
    return nodes_final.to_crs(output_crs), edges_final.to_crs(output_crs)


def _ordered(layer: gpd.GeoDataFrame, columns: list[str]) -> Callable[[int], tuple]:
    """Sort key of a layer's rows: ``columns`` as text, then the geometry."""
    values = [layer[column].astype(str).tolist() for column in columns]
    shapes = [geom.wkb if geom is not None else b"" for geom in layer.geometry]
    return lambda row: (*(column[row] for column in values), shapes[row])


# ---------------------------------------------------------------------------
# Download (osmnx)
# ---------------------------------------------------------------------------
# Supported OSM modes (walking / bike / driving). Several input synonyms
# are accepted (Spanish/English), but the resulting layer and file name
# always use the canonical English label: "walking", "bike", "driving"
# (see ``NETWORK_TYPE_TO_LAYER_LABEL``).
OSM_NETWORK_TYPES = {
    "caminable": "walk",
    "walk": "walk",
    "peatonal": "walk",
    "walking": "walk",
    "bicicleta": "bike",
    "bike": "bike",
    "bicycle": "bike",
    "coche": "drive",
    "car": "drive",
    "drive": "drive",
    "carretera": "drive",
    "driving": "drive",
}


# Canonical layer/file label for each osmnx ``network_type``.
NETWORK_TYPE_TO_LAYER_LABEL = {
    "walk": "walking",
    "bike": "bike",
    "drive": "driving",
}


# ---------------------------------------------------------------------------
# Multi-part study areas (e.g. Donostia/San Sebastián with its exclaves)
# ---------------------------------------------------------------------------
# Extra margin around the convex hull of the parts when looking for the
# roads that connect them. A connecting route that leaves this area is not
# found, and the part is reported as unconnected.
CONNECT_MARGIN_M = 1000.0


def _area_parts(polygon) -> list:
    """Polygons of a (multi)polygon, largest first (part 1 is the main one)."""
    import geopandas as gpd

    if polygon.geom_type != "MultiPolygon":
        return [polygon]
    parts = gpd.GeoSeries(list(polygon.geoms), crs="EPSG:4326")
    areas = parts.to_crs(parts.estimate_utm_crs()).area
    return [parts.iloc[i] for i in areas.sort_values(ascending=False).index]


def _connection_area(polygon, margin_m: float = CONNECT_MARGIN_M):
    """Convex hull of all parts plus ``margin_m``, where connecting roads are sought."""
    import geopandas as gpd

    hull = gpd.GeoSeries([polygon.convex_hull], crs="EPSG:4326")
    metric = hull.to_crs(hull.estimate_utm_crs())
    return metric.buffer(margin_m).to_crs("EPSG:4326").iloc[0]


def _shortest_edge_key(graph, u, v) -> object:
    """Key of the shortest of the parallel edges between ``u`` and ``v``."""
    edges = graph.get_edge_data(u, v)
    return min(edges, key=lambda key: edges[key].get("length", 0.0))


def _connect_parts(graph, area_graph, parts: list) -> tuple[object, list[int]]:
    """Add to ``area_graph`` the shortest paths joining every part to the main one.

    ``graph`` is the network over the whole connection area and
    ``area_graph`` the same network cut to the study area. For each part
    other than the main one (part 1, the largest), the shortest path by
    ``length`` from the main part to it and the one back are looked up in
    ``graph``; both are needed because of one-way streets. Edges of those
    paths that are not already in ``area_graph`` are added with
    ``connector=True``; every other edge gets ``connector=False``.

    Returns the connected graph and the numbers (1-based, largest part
    first) of the parts that have streets but could not be reached in both
    directions. Parts with no streets at all (e.g. a small islet) are
    skipped.
    """
    import networkx as nx
    import numpy as np
    import shapely

    connected = area_graph.copy()
    nx.set_edge_attributes(connected, False, "connector")

    node_ids = np.array(list(area_graph.nodes))
    xs = np.array([area_graph.nodes[n]["x"] for n in node_ids], dtype=float)
    ys = np.array([area_graph.nodes[n]["y"] for n in node_ids], dtype=float)
    part_nodes = [
        set(node_ids[shapely.contains_xy(part, xs, ys)].tolist()) if len(xs) else set()
        for part in parts
    ]
    main = next((nodes for nodes in part_nodes if nodes), None)
    if main is None:
        return connected, []

    # One search from the whole main part in each direction covers every
    # other part.
    forward_m, forward = nx.multi_source_dijkstra(graph, main, weight="length")
    backward_m, backward = nx.multi_source_dijkstra(
        graph.reverse(copy=False), main, weight="length"
    )

    def closest_path(nodes, distances, paths):
        reached = [n for n in nodes if n in distances]
        if not reached:
            return None
        return paths[min(reached, key=lambda n: distances[n])]

    unconnected: list[int] = []
    for number, nodes in enumerate(part_nodes, start=1):
        if not nodes or nodes is main:
            continue
        to_part = closest_path(nodes, forward_m, forward)
        from_part = closest_path(nodes, backward_m, backward)
        if to_part is None or from_part is None:
            unconnected.append(number)
            continue
        steps = list(zip(to_part, to_part[1:], strict=False))
        # ``backward`` paths run main -> part on the reversed graph, so in
        # the real network they go part -> main.
        steps += [(v, u) for u, v in zip(from_part, from_part[1:], strict=False)]
        for u, v in steps:
            key = _shortest_edge_key(graph, u, v)
            if connected.has_edge(u, v, key):
                continue
            for node in (u, v):
                if node not in connected:
                    connected.add_node(node, **graph.nodes[node])
            connected.add_edge(
                u, v, key, **{**graph.edges[u, v, key], "connector": True}
            )
    return connected, unconnected


def _download_polygon(polygon, connect_parts: bool):
    """Polygon whose network is downloaded: the area, or the hull of its parts.

    A multi-part area joined with ``connect_parts`` is downloaded over the
    convex hull of its parts (see :func:`_download_connected_graph`).
    """
    if connect_parts and polygon.geom_type == "MultiPolygon":
        return _connection_area(polygon)
    return polygon


def _download_connected_graph(
    polygon,
    *,
    network_type: str,
    simplify: bool,
    retain_all: bool,
    truncate_by_edge: bool,
    graph_from_polygon: Callable[..., Any] | None = None,
):
    """OSM graph of a multi-part area, with the roads that join its parts.

    The network is downloaded once over the convex hull of the parts (plus
    ``CONNECT_MARGIN_M``) and then cut to the study area exactly as
    ``osmnx.graph_from_polygon`` does (simplify over the larger area, then
    truncate), so the streets inside the area are the same as before. Only
    the shortest connecting paths are added back (see ``_connect_parts``).
    """
    import osmnx as ox

    graph = (graph_from_polygon or ox.graph_from_polygon)(
        _connection_area(polygon),
        network_type=network_type,
        simplify=simplify,
        retain_all=True,
        truncate_by_edge=truncate_by_edge,
    )
    area_graph = ox.truncate.truncate_graph_polygon(
        graph, polygon, truncate_by_edge=truncate_by_edge
    )
    connected, unconnected = _connect_parts(graph, area_graph, _area_parts(polygon))
    if not retain_all:
        connected = ox.truncate.largest_component(connected, strongly=False)
    return connected, unconnected


def _download_graph(
    polygon,
    *,
    network_type: str,
    simplify: bool,
    retain_all: bool,
    truncate_by_edge: bool,
    connect_parts: bool,
    graph_from_polygon: Callable[..., Any] | None = None,
) -> tuple[object, list[int]]:
    """OSM graph of the study area and its unconnected parts (if several).

    ``graph_from_polygon`` builds each graph: ``osmnx.graph_from_polygon``
    (one query per call) by default, or a :class:`_SharedDownload`'s.
    """
    import osmnx as ox

    if connect_parts and polygon.geom_type == "MultiPolygon":
        return _download_connected_graph(
            polygon,
            network_type=network_type,
            simplify=simplify,
            retain_all=retain_all,
            truncate_by_edge=truncate_by_edge,
            graph_from_polygon=graph_from_polygon,
        )
    graph = (graph_from_polygon or ox.graph_from_polygon)(
        polygon,
        network_type=network_type,
        simplify=simplify,
        retain_all=retain_all,
        truncate_by_edge=truncate_by_edge,
    )
    return graph, []


# ---------------------------------------------------------------------------
# One Overpass query for several modes
# ---------------------------------------------------------------------------
# osmnx sends one query per network type (``graph_from_polygon``), so three
# modes meant three requests to an often busy server, mostly for the same
# streets. Here the ways of every mode asked for are downloaded with one
# query, the union of osmnx's filters, and each network is built from the
# ways that match its own filter, through the same osmnx steps
# ``graph_from_polygon`` follows. This uses osmnx internals (``_overpass``
# and ``graph._create_graph``, unchanged from 2.0 to 2.2); if they are
# missing, or a filter can't be read, each mode gets its own query again.

# One ``["key"]``, ``["key"="value"]``, ``["key"!="value"]``,
# ``["key"~"regex"]`` or ``["key"!~"regex"]`` condition of a way filter.
_FILTER_CLAUSE = re.compile(r'\["([^"]+)"(?:(=|!=|~|!~)"([^"]*)")?\]')


def _parse_way_filter(way_filter: str) -> list[tuple[str, str | None, str]] | None:
    """Split an Overpass way filter into ``(key, operator, value)`` conditions.

    Returns ``None`` if any part is something else (a regex on the key, a
    case-insensitive match...), so the caller can fall back to osmnx.
    """
    clauses: list[tuple[str, str | None, str]] = []
    position = 0
    for match in _FILTER_CLAUSE.finditer(way_filter):
        if match.start() != position:
            return None
        key, operator, value = match.groups()
        clauses.append((key, operator, value or ""))
        position = match.end()
    if position != len(way_filter) or not clauses:
        return None
    return clauses


def _tags_match(tags: dict[str, str], clauses) -> bool:
    """Whether a way with ``tags`` passes every condition, as Overpass decides.

    ``!=`` and ``!~`` also pass when the key is missing; regular expressions
    match anywhere in the value and are case-sensitive.
    """
    for key, operator, value in clauses:
        tag = tags.get(key)
        if operator is None:
            passed = tag is not None
        elif operator == "=":
            passed = tag == value
        elif operator == "!=":
            passed = tag != value
        elif operator == "~":
            passed = tag is not None and re.search(value, tag) is not None
        else:  # "!~"
            passed = tag is None or re.search(value, tag) is None
        if not passed:
            return False
    return True


def _keep_ways(response: dict, clauses) -> dict:
    """Keep only the ways of an Overpass answer that pass ``clauses``, and their nodes.

    The answer to that filter alone: the other ways and the nodes only they
    use are dropped, so the graph has no stray nodes.
    """
    elements = response.get("elements", [])
    ways = {
        element["id"]
        for element in elements
        if element.get("type") == "way"
        and _tags_match(element.get("tags", {}), clauses)
    }
    nodes = {
        node
        for element in elements
        if element.get("type") == "way" and element["id"] in ways
        for node in element.get("nodes", [])
    }
    kept = [
        element
        for element in elements
        if (element.get("type") == "way" and element["id"] in ways)
        or (element.get("type") == "node" and element.get("id") in nodes)
    ]
    return {**response, "elements": kept}


class _SharedDownload:
    """The networks of several modes from a single Overpass query.

    :meth:`fetch` downloads, for a polygon, the ways of every network type
    with one query (one per piece if osmnx splits a very large area);
    :meth:`graph_from_polygon` then builds one network from that answer,
    with the arguments and result of ``osmnx.graph_from_polygon``.
    Raises ``_SharedDownloadUnavailable`` when built if the osmnx internals
    it needs are missing or a filter can't be read.
    """

    def __init__(self, network_types: Iterable[str]) -> None:
        try:
            from osmnx import _overpass as ox_overpass
            from osmnx import graph as ox_graph

            self._request = ox_overpass._overpass_request
            self._settings = ox_overpass._make_overpass_settings
            self._pieces = ox_overpass._make_overpass_polygon_coord_strs
            self._create_graph = ox_graph._create_graph
            filters = {
                network_type: ox_overpass._get_network_filter(network_type)
                for network_type in network_types
            }
        except (ImportError, AttributeError) as exc:
            raise _SharedDownloadUnavailable(f"osmnx internals changed: {exc}") from exc
        self._filters = filters
        self._clauses = {}
        for network_type, way_filter in filters.items():
            clauses = _parse_way_filter(way_filter)
            if clauses is None:
                raise _SharedDownloadUnavailable(
                    f"cannot read the {network_type} filter {way_filter!r}"
                )
            self._clauses[network_type] = clauses
        self._answers: dict[bytes, list[dict]] = {}

    @staticmethod
    def _buffered(polygon):
        """Widen the polygon by 500 m, the area osmnx downloads before cutting."""
        from osmnx import projection

        polygon_utm, crs_utm = projection.project_geometry(polygon)
        buffered, _ = projection.project_geometry(
            polygon_utm.buffer(500), crs=crs_utm, to_latlong=True
        )
        return buffered

    def fetch(self, polygon) -> None:
        """Download the ways of every network type around ``polygon``, once."""
        key = polygon.wkb
        if key in self._answers:
            return
        settings = self._settings()
        answers = []
        for piece in self._pieces(self._buffered(polygon)):
            ways = "".join(
                f"way{way_filter}(poly:{piece!r});"
                for way_filter in self._filters.values()
            )
            query = f"{settings};(({ways});>;);out;"
            answers.append(self._request(OrderedDict(data=query)))
        self._answers[key] = answers

    def graph_from_polygon(
        self,
        polygon,
        *,
        network_type: str,
        simplify: bool = True,
        retain_all: bool = False,
        truncate_by_edge: bool = False,
    ):
        """``osmnx.graph_from_polygon``, built from the answer of :meth:`fetch`."""
        import networkx as nx
        from osmnx import settings, simplification, stats, truncate

        self.fetch(polygon)  # already done by download_osm, inside the retries
        buffered = self._buffered(polygon)
        answers = [
            _keep_ways(answer, self._clauses[network_type])
            for answer in self._answers[polygon.wkb]
        ]
        bidirectional = network_type in settings.bidirectional_network_types
        graph_buffered = self._create_graph(answers, bidirectional)
        graph_buffered = truncate.truncate_graph_polygon(
            graph_buffered, buffered, truncate_by_edge=truncate_by_edge
        )
        if not retain_all:
            graph_buffered = truncate.largest_component(graph_buffered, strongly=False)
        if simplify:
            graph_buffered = simplification.simplify_graph(graph_buffered)
        graph = truncate.truncate_graph_polygon(
            graph_buffered, polygon, truncate_by_edge=truncate_by_edge
        )
        if not retain_all:
            graph = truncate.largest_component(graph, strongly=False)
        street_counts = stats.count_streets_per_node(graph_buffered, nodes=graph.nodes)
        nx.set_node_attributes(graph, values=street_counts, name="street_count")
        return graph

    def error(self, exc: BaseException, mode: str) -> OSMDownloadError | None:
        """Return the error for a failure to build ``mode``'s network, or ``None``."""
        return overpass_error(exc, mode)


class _PbfDownload(_SharedDownload):
    """The networks of every mode from the streets read from a PBF file.

    The answer of :func:`_pbf.read_pbf_answer` takes the place of the
    Overpass query: every network is built from it with its own filter,
    through the same osmnx steps, so a network from a PBF file is the one
    Overpass would give for the same data. ``source`` names where the data
    came from in errors (``download.geofabrik.de`` or the file).
    """

    def __init__(
        self, network_types: Iterable[str], answer: dict, *, source: str
    ) -> None:
        super().__init__(network_types)
        self._answer = answer
        self.source = source

    def fetch(self, polygon) -> None:
        """Nothing to download: the file holds the streets around ``polygon``."""
        self._answers.setdefault(polygon.wkb, [self._answer])

    def error(self, exc: BaseException, mode: str) -> OSMDownloadError | None:
        if type(exc).__name__ != "InsufficientResponseError":
            return None
        reason = str(exc).splitlines()[0][:200]
        return OSMDownloadError(
            f"Could not build the {mode} network from OpenStreetMap: {reason} "
            f"(OSM data from {self.source}).",
            mode=mode,
            server=self.source,
        )


class _SharedDownloadUnavailable(Exception):
    """A single query can't be used here; each mode gets its own."""


def _shared_download(network_types: list[str]) -> _SharedDownload | None:
    """Return a :class:`_SharedDownload` for several network types, or ``None``.

    ``None`` for a single one (osmnx's own query is the same), or when the
    shared query can't be used; then each mode is downloaded on its own.
    """
    if len(network_types) < 2:
        return None
    try:
        return _SharedDownload(network_types)
    except _SharedDownloadUnavailable as exc:
        logger.info("One Overpass query per mode: %s", exc)
        return None


# ---------------------------------------------------------------------------
# OSM data from PBF files (Geofabrik or a local file)
# ---------------------------------------------------------------------------
#: Where :func:`download_osm` takes the streets from: Geofabrik's extracts
#: (the default) or an Overpass API server.
OSM_SOURCES = ("geofabrik", "overpass")
#: Metres osmnx downloads around the area before cutting the network to it.
OSMNX_BUFFER_M = 500.0
#: Metres added to that when cropping a PBF file, so that a way crossing
#: the edge of osmnx's area with no node inside it is kept too.
PBF_CROP_MARGIN_M = 200.0


def check_osm_source(osm_source: str) -> str:
    """Return ``osm_source`` checked: ``"geofabrik"`` or ``"overpass"``.

    Any other value raises ``ValueError``; case and spaces don't matter.
    """
    value = str(osm_source).strip().lower()
    if value not in OSM_SOURCES:
        raise ValueError(
            f"osm_source must be one of {', '.join(map(repr, OSM_SOURCES))}. "
            f"Received: {osm_source!r}"
        )
    return value


def _buffered_m(polygon, metres: float):
    """``polygon`` (lon/lat) widened by ``metres``, in its UTM zone."""
    from osmnx import projection

    polygon_utm, crs_utm = projection.project_geometry(polygon)
    buffered, _ = projection.project_geometry(
        polygon_utm.buffer(metres), crs=crs_utm, to_latlong=True
    )
    return buffered


def _pbf_download(
    polygon,
    network_types: list[str],
    *,
    osm_pbf: str | Path | None,
    connect_parts: bool,
    pbf_output: str | Path | None,
    info: dict[str, Any],
) -> _PbfDownload:
    """Get the streets around ``polygon`` from Geofabrik or ``osm_pbf``.

    The area osmnx would download (the study area, or the hull of its parts
    with ``connect_parts``, plus ``OSMNX_BUFFER_M``) chooses the Geofabrik
    extracts (see :func:`_pbf.find_geofabrik_extracts`); they, or
    ``osm_pbf``, are cropped to it plus ``PBF_CROP_MARGIN_M``, written to
    ``pbf_output`` (or a temporary file), and read. ``info`` gets where the
    data came from: ``osm_source`` (``"geofabrik"`` or ``"pbf"``),
    ``osm_extracts`` or ``osm_pbf``, and ``osm_data_date``.

    Raises ``_pbf.PBFSourceError`` if the data can't be obtained.
    """
    from . import _pbf

    area = _download_polygon(polygon, connect_parts)
    if osm_pbf is None:
        extracts = _pbf.find_geofabrik_extracts(_buffered_m(area, OSMNX_BUFFER_M))
        logger.info(
            "OpenStreetMap data from Geofabrik: %s",
            ", ".join(extract.id for extract in extracts),
        )
        inputs = [_pbf.download_extract(extract) for extract in extracts]
        info["osm_source"] = "geofabrik"
        info["osm_extracts"] = [extract.as_dict() for extract in extracts]
        source = _pbf.GEOFABRIK_HOST
    else:
        inputs = [Path(osm_pbf)]
        info["osm_source"] = "pbf"
        info["osm_pbf"] = str(osm_pbf)
        source = Path(osm_pbf).name
    dates = [date for date in map(_pbf.pbf_timestamp, inputs) if date]
    # Several extracts: the oldest data among them.
    info["osm_data_date"] = min(dates) if dates else None

    crop = _buffered_m(area, OSMNX_BUFFER_M + PBF_CROP_MARGIN_M)
    with tempfile.TemporaryDirectory(prefix="multimodalpy-") as folder:
        output = (
            Path(folder) / "study_area.osm.pbf" if pbf_output is None else pbf_output
        )
        _pbf.crop_pbf(inputs, crop, output)
        answer = _pbf.read_pbf_answer(output)
    try:
        return _PbfDownload(network_types, answer, source=source)
    except _SharedDownloadUnavailable as exc:
        raise _pbf.PBFSourceError(
            f"this osmnx can't build networks from OSM files ({exc}); "
            "use osm_source='overpass'."
        ) from exc


def _pbf_error(
    exc: Exception, mode: str, *, server: str, hint: str
) -> OSMDownloadError:
    """Return the :class:`OSMDownloadError` for a failure to get PBF data."""
    networks = "networks" if " and " in mode else "network"
    return OSMDownloadError(
        f"Could not get the {mode} {networks} from OpenStreetMap: {exc}{hint}",
        mode=mode,
        server=server,
        transient=bool(getattr(exc, "transient", False)),
    )


def _joined(labels: list[str]) -> str:
    """Join labels: ``walking``, ``walking and bike``, ``walking, bike and driving``."""
    return (
        labels[0] if len(labels) == 1 else ", ".join(labels[:-1]) + " and " + labels[-1]
    )


# ---------------------------------------------------------------------------
# Download and standardize the OSM layers
# ---------------------------------------------------------------------------
def _network_type(mode: str) -> tuple[str, str]:
    """``(osmnx network_type, layer label)`` of a mode or its synonym."""
    network_type = OSM_NETWORK_TYPES.get(normalize_name(mode))
    if network_type is None:
        valid = ", ".join(sorted(OSM_NETWORK_TYPES))
        raise ValueError(f"Unknown OSM mode '{mode}'. Valid values: {valid}")
    return network_type, NETWORK_TYPE_TO_LAYER_LABEL[network_type]


def download_osm(
    boundary: gpd.GeoDataFrame,
    *,
    modes: Iterable[str] = ("caminable",),
    output_crs: str = "EPSG:4326",
    simplify: bool = True,
    retain_all: bool = True,
    buffer_m: float = 0.0,
    truncate_by_edge: bool = True,
    connect_parts: bool = True,
    osm_source: str = "geofabrik",
    osm_pbf: str | Path | None = None,
    pbf_output: str | Path | None = None,
    source_info: dict[str, Any] | None = None,
    overpass_url: str | None = None,
    osm_timeout: float | None = None,
    failures: dict[str, OSMDownloadError] | None = None,
) -> dict[str, dict[str, object]]:
    """Download OSM network layers for the given modes and standardizes them.

    Returns ``{mode: {"nodes": gdf, "edges": gdf, "graph": osmnx_graph,
    "unconnected_parts": list[int]}}``,
    where ``mode`` is always the canonical English label ("walking", "bike",
    "driving"), regardless of the synonym used in ``modes`` (e.g. "coche",
    "car", "drive" and "driving" all produce the "driving" key).

    ``nodes``/``edges`` are already the final layers, ready to export (see
    the "OSM nodes" and "OSM edges" sections of ``DATA_SCHEMA.md``):

    - ``nodes``: ``node_id``, ``node_role``, ``geometry``.
    - ``edges``: ``edge_id``, ``from_node``, ``to_node``, ``highway``,
      ``hwy_raw``, ``lanes``, ``maxspeed``, ``spd_raw``, ``name``, ``oneway``,
      ``reversed``, ``length``,
      ``tts`` (travel time in seconds: free-flow speed + stop penalty based
      on the mode), ``geometry``.

    Travel time is computed automatically based on the network mode
    (``walking``: constant 5 km/h with no penalty; ``bike``: speed capped
    at 25 km/h with a reduced stop penalty; ``driving``: speed from
    ``maxspeed``/road type with a stop penalty based on the arrival node).
    ``travel_speed_kmh`` no longer needs to be specified.

    ``buffer_m`` widens the download area by that many metres (see
    :func:`study_area_geometry`). ``truncate_by_edge=True`` keeps streets
    that cross the area's edge (at least one end inside) instead of
    dropping them, so the network is not disconnected at the boundary.

    ``connect_parts=True`` (the default) joins the parts of a municipality
    made of several separate polygons (e.g. Donostia/San Sebastián and its
    exclaves): the shortest roads between them, which run through
    neighbouring municipalities, are added to the network and marked with
    ``connector=True`` in the edges layer. Parts are numbered from 1, the
    largest; any part with streets that cannot be reached is listed in
    ``unconnected_parts`` and reported with a ``UserWarning``. A
    single-polygon area is downloaded exactly as before.

    ``osm_source`` says where the streets come from:

    - ``"geofabrik"`` (the default): the smallest Geofabrik extract that
      holds the area (``download.geofabrik.de``, updated daily; a few
      neighbouring ones at a border), downloaded once into a shared cache
      (``_pbf.geofabrik_cache_dir``) and downloaded again only when
      Geofabrik has a newer one, then cropped to the area. A failure
      raises :class:`~multimodalpy.network.OSMDownloadError` for every mode.
    - ``"overpass"``: an Overpass API server, ``overpass_url`` (by default
      ``overpass-api.de``, or the one set in
      ``osmnx.settings.overpass_url``), waiting up to ``osm_timeout``
      seconds for each answer (osmnx's 180 s by default). A temporary
      failure (server busy, timeout, lost connection) is retried four
      times, waiting 10, 20, 40 and 80 s; what still fails raises
      :class:`~multimodalpy.network.OSMDownloadError`, naming the network
      and the server. Answers are cached (see
      ``_overpass.osm_cache_dir``), so a rerun only downloads what is
      missing. Several modes are downloaded with a single query; if it
      fails, every mode fails with it.

    ``osm_pbf``, an OSM file (``.osm.pbf``) of your own that holds the area,
    is read instead of either. From a PBF file every network is built as
    osmnx builds it from its Overpass query, with the same filters, so both
    sources give the same network for the same data. ``pbf_output`` keeps
    the PBF cropped to the area there. ``source_info``, a dict, gets where
    the data came from: ``osm_source`` (``"geofabrik"``, ``"overpass"`` or
    ``"pbf"``), ``osm_extracts`` (Geofabrik: ``id``, ``name``, ``url`` and
    ``bytes`` of each), ``osm_pbf`` (the file), ``osm_data_date`` (the
    date of the data in the file, if it has one) or ``overpass_server``.

    By default the first network that can't be downloaded raises
    :class:`~multimodalpy.network.OSMDownloadError`. With a ``failures``
    dict, it is recorded there instead (``{mode: error}``) and the networks
    that could be built are returned.
    """
    try:
        import osmnx  # noqa: F401 - only checks it's installed
    except ImportError as exc:
        raise ImportError(
            "Install osmnx to download OSM networks: pip install osmnx"
        ) from exc

    # Unknown modes fail before anything is downloaded; synonyms count once.
    wanted: dict[str, str] = {}
    for mode in modes:
        network_type, label = _network_type(mode)
        wanted.setdefault(label, network_type)
    labels = list(wanted)

    # A wrong source or a missing file fails before anything is downloaded.
    if osm_pbf is not None:
        if not Path(osm_pbf).is_file():
            raise FileNotFoundError(f"osm_pbf does not exist: {osm_pbf}")
        source = "pbf"
    else:
        source = check_osm_source(osm_source)

    polygon = study_area_geometry(boundary, buffer_m=buffer_m)
    results: dict[str, dict[str, object]] = {}
    failed: dict[str, OSMDownloadError] = {} if failures is None else failures
    info: dict[str, Any] = {} if source_info is None else source_info
    with overpass_settings(overpass_url, osm_timeout):
        shared: _SharedDownload | None
        if source == "overpass":
            info["osm_source"] = "overpass"
            info["overpass_server"] = overpass_server()
            shared = _shared_download(list(wanted.values()))
            if shared is not None:
                try:
                    call_overpass(
                        partial(
                            shared.fetch, _download_polygon(polygon, connect_parts)
                        ),
                        mode=_joined(labels),
                    )
                except OSMDownloadError as exc:
                    if failures is None:
                        raise
                    failed.update(dict.fromkeys(labels, exc))
                    return results
        else:
            from ._pbf import GEOFABRIK_HOST, PBFSourceError

            try:
                shared = _pbf_download(
                    polygon,
                    list(wanted.values()),
                    osm_pbf=osm_pbf,
                    connect_parts=connect_parts,
                    pbf_output=pbf_output,
                    info=info,
                )
            except PBFSourceError as exc:
                error = _pbf_error(
                    exc,
                    _joined(labels),
                    server=GEOFABRIK_HOST if osm_pbf is None else str(osm_pbf),
                    hint=(
                        " Try again later, or download from an Overpass server "
                        "with osm_source='overpass'."
                        if osm_pbf is None
                        else ""
                    ),
                )
                if failures is None:
                    raise error from exc
                failed.update(dict.fromkeys(labels, error))
                return results
        for label in labels:
            try:
                results.update(
                    _download_mode(
                        polygon,
                        label,
                        output_crs=output_crs,
                        simplify=simplify,
                        retain_all=retain_all,
                        truncate_by_edge=truncate_by_edge,
                        connect_parts=connect_parts,
                        shared=shared,
                    )
                )
            except OSMDownloadError as exc:
                if failures is None:
                    raise
                failed[label] = exc
    return results


def _download_mode(
    polygon,
    mode: str,
    *,
    output_crs: str,
    simplify: bool,
    retain_all: bool,
    truncate_by_edge: bool,
    connect_parts: bool,
    shared: _SharedDownload | None = None,
) -> dict[str, dict[str, object]]:
    """Download and standardize one OSM mode (see :func:`download_osm`).

    With ``shared``, the network is built from its answer, already
    downloaded; otherwise it gets its own query.
    """
    network_type, layer_key = _network_type(mode)
    download = partial(
        _download_graph,
        polygon,
        network_type=network_type,
        simplify=simplify,
        retain_all=retain_all,
        truncate_by_edge=truncate_by_edge,
        connect_parts=connect_parts,
    )
    if shared is None:
        graph, unconnected = call_overpass(download, mode=layer_key)
    else:
        try:
            graph, unconnected = download(graph_from_polygon=shared.graph_from_polygon)
        except Exception as exc:
            # e.g. no street of this mode in the answer.
            error = shared.error(exc, layer_key)
            if error is None:
                raise
            raise error from exc
    if unconnected:
        warnings.warn(
            f"No {layer_key} route was found to part(s) "
            f"{', '.join(map(str, unconnected))} of the study area "
            f"(numbered from 1, the largest); they stay disconnected.",
            UserWarning,
            stacklevel=3,  # the caller of download_osm
        )
    nodes, edges = build_final_osm_layers(
        graph,
        layer_id=layer_key,
        mode=network_type,
        output_crs=output_crs,
    )
    return {
        layer_key: {
            "nodes": nodes,
            "edges": edges,
            "graph": graph,
            "unconnected_parts": unconnected,
        }
    }

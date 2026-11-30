"""Sparse adjacency matrix (CSR) of a network, and its ``matrix.npz`` file.

Private module: not part of the public API. ``_writers`` writes and ``io`` reads
the files; the format is described in the "Matrix" section of
``DATA_SCHEMA.md``.

The core knows nothing about OSM or GTFS: :func:`build_network_matrix` takes
a node table and an edge table (``from_node``, ``to_node`` and one column per
weight) and returns a :class:`NetworkMatrix`. The OSM and GTFS adapters only
turn the final layers into those two tables. The multimodal network will be
built the same way, from more edge tables (street-stop links, transfers).

Rows are origins and columns destinations; the matrix is directed. Each
weight is a vector aligned with ``indices``, so every weight shares one
structure.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np
import pandas as pd

if TYPE_CHECKING:
    import geopandas as gpd
    from scipy.sparse import csr_array

logger = logging.getLogger(__name__)

#: Highest version of the ``matrix.npz`` layout this multimodalpy reads. A
#: file with a higher version is rejected instead of misread. Single-mode
#: networks are still written as version 1 (older multimodalpy reads them);
#: the multimodal network is version 2 (:data:`MULTIMODAL_FORMAT_VERSION`).
FORMAT_VERSION = 2
SINGLE_MODE_FORMAT_VERSION = 1

#: Weights of the OSM networks and their units.
OSM_WEIGHTS: dict[str, str] = {"tts": "s", "length": "m"}
OSM_DEFAULT_WEIGHT = "tts"

#: Travel-time columns of the GTFS edge layers (short names), all in seconds,
#: with the default periods (see :func:`gtfs_weights` for other periods).
#: Trip counts are left out on purpose: they are not travel times.
GTFS_WEIGHTS: dict[str, str] = {
    name: "s"
    for name in (
        "tts_m",
        "tts_md",
        "tts_mn",
        "tts_mx",
        "tts_m_pam",
        "tts_m_ppm",
        "tts_m_rod",
        "tts_md_pam",
        "tts_md_ppm",
        "tts_md_rod",
        "tts_m_wd",
        "tts_m_we",
        "tm_pam_wd",
        "tm_pam_we",
        "tm_ppm_wd",
        "tm_ppm_we",
        "tm_rod_wd",
        "tm_rod_we",
    )
}
GTFS_DEFAULT_WEIGHT = "tts_m"


def gtfs_weights(periods: Mapping[str, object] | None = None) -> dict[str, str]:
    """Travel-time weights of a GTFS layer built with these ``periods``.

    The same 18 statistics as :data:`GTFS_WEIGHTS`, with the period codes of
    the periods actually used (``gtfs_peak_periods``), so their travel times
    become weights too.
    """
    from ._gtfs import period_codes

    codes = list(period_codes(periods).values())
    names = ["tts_m", "tts_md", "tts_mn", "tts_mx"]
    names += [f"tts_m_{code}" for code in codes]
    names += [f"tts_md_{code}" for code in codes]
    names += ["tts_m_wd", "tts_m_we"]
    names += [f"tm_{code}_{day}" for code in codes for day in ("wd", "we")]
    return dict.fromkeys(names, "s")


# Keys of the scipy CSR layout, so ``scipy.sparse.load_npz`` opens the file.
_SCIPY_KEYS = ("format", "shape", "indptr", "indices", "data")
_WEIGHT_PREFIX = "w_"
_NODE_KEYS = {
    "layer": "node_layer",
    "node_id": "node_id",
    "x": "node_x",
    "y": "node_y",
    "in_area": "node_in_area",
}
NODE_COLUMNS = tuple(_NODE_KEYS)


@dataclass
class NetworkMatrix:
    """A directed network as a CSR adjacency structure with named weights.

    Attributes
    ----------
    indptr : numpy.ndarray
        ``n_nodes + 1`` offsets: the edges leaving row ``i`` are at
        positions ``indptr[i]`` to ``indptr[i + 1]`` of ``indices``.
    indices : numpy.ndarray
        Destination row of each edge.
    weights : dict[str, numpy.ndarray]
        One float64 vector per weight, aligned with ``indices``. ``inf``
        means the edge cannot be travelled with that weight.
    nodes : pandas.DataFrame
        One row per matrix row, in order: ``layer``, ``node_id``, ``x``,
        ``y``, ``in_area``.
    meta : dict
        Metadata stored as JSON in the file (CRS, weights and units, ...).
    edge_type : numpy.ndarray or None
        Reserved for the multimodal network; ``None`` in single-mode files.
    """

    indptr: np.ndarray
    indices: np.ndarray
    weights: dict[str, np.ndarray]
    nodes: pd.DataFrame
    meta: dict[str, Any]
    edge_type: np.ndarray | None = None

    @property
    def n_nodes(self) -> int:
        """Number of nodes (rows and columns of the matrix)."""
        return len(self.indptr) - 1

    @property
    def n_edges(self) -> int:
        """Number of stored (origin, destination) pairs."""
        return len(self.indices)

    @property
    def default_weight(self) -> str:
        """Name of the weight used when none is given."""
        return str(self.meta["default_weight"])

    def to_scipy(self, weight: str | None = None) -> csr_array:
        """Return the matrix of one weight as a ``scipy.sparse.csr_array``.

        Explicit zero weights are kept as edges.
        """
        from scipy.sparse import csr_array

        name = self.default_weight if weight is None else weight
        if name not in self.weights:
            raise KeyError(
                f"Weight '{name}' is not in this matrix. "
                f"Available: {', '.join(sorted(self.weights))}"
            )
        return csr_array(
            (self.weights[name], self.indices, self.indptr),
            shape=(self.n_nodes, self.n_nodes),
        )


# ---------------------------------------------------------------------------
# Generic builder
# ---------------------------------------------------------------------------
def _endpoint_coords(geometries: Sequence[Any], end: int) -> tuple[list, list]:
    """Return the x / y of the first (``end=0``) or last (``-1``) vertex."""
    xs: list[float] = []
    ys: list[float] = []
    for geom in geometries:
        if geom is None or geom.is_empty:
            xs.append(np.nan)
            ys.append(np.nan)
            continue
        x, y = geom.coords[end][:2]
        xs.append(float(x))
        ys.append(float(y))
    return xs, ys


def _missing_endpoint_nodes(
    edges: pd.DataFrame, from_idx: np.ndarray, to_idx: np.ndarray
) -> pd.DataFrame:
    """Nodes referenced by the edges but missing from the node table.

    Their position is the matching end of the edge geometry. GTFS stops and
    stop-to-stop edges are clipped to the study area separately, so an edge
    crossing the boundary keeps a stop the stops layer dropped.
    """
    parts = []
    has_geometry = "geometry" in edges.columns
    for column, idx, end in (("from_node", from_idx, 0), ("to_node", to_idx, -1)):
        missing = idx < 0
        if not missing.any():
            continue
        subset = edges.loc[missing]
        if has_geometry:
            xs, ys = _endpoint_coords(list(subset["geometry"]), end)
        else:
            xs = ys = [np.nan] * len(subset)
        parts.append(
            pd.DataFrame({"node_id": subset[column].to_numpy(), "x": xs, "y": ys})
        )
    if not parts:
        return pd.DataFrame(columns=["node_id", "x", "y"])
    found = pd.concat(parts, ignore_index=True)
    # The same stop can be the end of several edges: one row per stop, in
    # order of first appearance, with the first position that is known
    # (``first()`` skips missing values).
    return found.groupby("node_id", sort=False, as_index=False).first()


def build_network_matrix(
    nodes: pd.DataFrame,
    edges: pd.DataFrame,
    *,
    weights: Mapping[str, str],
    default_weight: str,
    layer: str,
    meta: Mapping[str, Any] | None = None,
) -> NetworkMatrix:
    """Build a :class:`NetworkMatrix` from a node table and an edge table.

    Parameters
    ----------
    nodes : pandas.DataFrame
        ``node_id``, ``x``, ``y`` and, optionally, ``in_area`` (default
        ``True``). Its order is the order of the matrix rows.
    edges : pandas.DataFrame
        ``from_node``, ``to_node``, one column per weight and, optionally,
        ``geometry`` (used to place endpoints missing from ``nodes``).
    weights : mapping
        Weight column -> unit. Columns missing from ``edges`` are skipped.
    default_weight : str
        Weight returned when none is asked for.
    layer : str
        Value of the ``layer`` node column (``"walking"``, ``"bus/<dataset>"``).
    meta : mapping, optional
        Extra metadata (``crs``, ``mode``, ``area``, ...).

    Returns
    -------
    NetworkMatrix
        One entry per (origin, destination) pair, with the minimum of each
        weight taken separately over parallel edges. Self-loops are dropped
        and missing weights become ``inf``.

    Raises
    ------
    ValueError
        If ``nodes`` has repeated ``node_id`` values, or if no weight column
        is present in ``edges``.
    """
    node_table = pd.DataFrame(
        {
            "node_id": nodes["node_id"].to_numpy(),
            "x": pd.to_numeric(nodes["x"], errors="coerce").to_numpy(dtype=float),
            "y": pd.to_numeric(nodes["y"], errors="coerce").to_numpy(dtype=float),
            "in_area": (
                nodes["in_area"].to_numpy(dtype=bool)
                if "in_area" in nodes.columns
                else np.ones(len(nodes), dtype=bool)
            ),
        }
    )
    if node_table["node_id"].duplicated().any():
        repeated = node_table.loc[node_table["node_id"].duplicated(), "node_id"]
        raise ValueError(
            f"Repeated node_id in the node table: {list(repeated.unique()[:5])}"
        )

    present = {name: unit for name, unit in weights.items() if name in edges.columns}
    if not present:
        raise ValueError(
            f"None of the weight columns {list(weights)} is in the edge table."
        )
    if default_weight not in present:
        default_weight = next(iter(present))

    # 1) node_id -> row. Endpoints missing from the node table are appended.
    index = pd.Index(node_table["node_id"])
    from_idx = index.get_indexer(edges["from_node"])
    to_idx = index.get_indexer(edges["to_node"])
    extra = _missing_endpoint_nodes(edges, from_idx, to_idx)
    if not extra.empty:
        extra["in_area"] = False
        node_table = pd.concat([node_table, extra], ignore_index=True)
        index = pd.Index(node_table["node_id"])
        from_idx = index.get_indexer(edges["from_node"])
        to_idx = index.get_indexer(edges["to_node"])

    # 2) Edge table with row numbers; NaN weights cannot be travelled.
    table = pd.DataFrame({"row": from_idx, "col": to_idx})
    for name in present:
        values = pd.to_numeric(edges[name], errors="coerce").to_numpy(dtype=float)
        table[name] = np.where(np.isnan(values), np.inf, values)

    # 3) Self-loops never shorten a path.
    loops = table["row"] == table["col"]
    if loops.any():
        logger.info("Matrix %s: dropped %d self-loop edges.", layer, int(loops.sum()))
        table = table.loc[~loops]

    # 4) One entry per (origin, destination), minimum of each weight. sort=True
    #    leaves the rows ordered by origin and then destination (CSR order).
    table = table.groupby(["row", "col"], sort=True, as_index=False).min()

    n_nodes = len(node_table)
    rows = table["row"].to_numpy()
    index_dtype = (
        np.int32 if max(n_nodes, len(table)) < np.iinfo(np.int32).max else np.int64
    )
    counts = np.bincount(rows, minlength=n_nodes)
    indptr = np.concatenate([[0], np.cumsum(counts)]).astype(index_dtype)
    indices = table["col"].to_numpy().astype(index_dtype)

    node_table.insert(0, "layer", layer)
    node_table = node_table[list(NODE_COLUMNS)]

    full_meta: dict[str, Any] = {
        "format_version": SINGLE_MODE_FORMAT_VERSION,
        "layer": layer,
        **dict(meta or {}),
        "weights": [{"name": name, "unit": unit} for name, unit in present.items()],
        "default_weight": default_weight,
        "multimodalpy_version": _package_version(),
    }
    return NetworkMatrix(
        indptr=indptr,
        indices=indices,
        weights={name: table[name].to_numpy(dtype=np.float64) for name in present},
        nodes=node_table.reset_index(drop=True),
        meta=full_meta,
    )


def _package_version() -> str:
    try:
        return version("multimodalpy")
    except PackageNotFoundError:
        return "0.0.0+unknown"


# ---------------------------------------------------------------------------
# Adapters: final layers -> node and edge tables
# ---------------------------------------------------------------------------
def _point_xy(layer: gpd.GeoDataFrame) -> tuple[np.ndarray, np.ndarray]:
    xs = np.array([np.nan if g is None or g.is_empty else g.x for g in layer.geometry])
    ys = np.array([np.nan if g is None or g.is_empty else g.y for g in layer.geometry])
    return xs, ys


def _crs_text(*layers: gpd.GeoDataFrame | None) -> str | None:
    for layer in layers:
        crs = getattr(layer, "crs", None)
        if crs is not None:
            return str(crs)
    return None


def osm_network_matrix(
    nodes: gpd.GeoDataFrame,
    edges: gpd.GeoDataFrame,
    *,
    mode: str,
    meta: Mapping[str, Any] | None = None,
) -> NetworkMatrix:
    """Build the matrix of an OSM network from its final layers.

    Weights: ``tts`` (seconds, default) and ``length`` (metres). The edge
    layer is already directed: a two-way street has one row per direction.
    """
    xs, ys = _point_xy(nodes)
    node_table = pd.DataFrame(
        {"node_id": nodes["node_id"].to_numpy(), "x": xs, "y": ys}
    )
    return build_network_matrix(
        node_table,
        edges,
        weights=OSM_WEIGHTS,
        default_weight=OSM_DEFAULT_WEIGHT,
        layer=mode,
        meta={
            "mode": mode,
            "dataset": None,
            "crs": _crs_text(edges, nodes),
            **dict(meta or {}),
        },
    )


def gtfs_network_matrix(
    stops: gpd.GeoDataFrame,
    edges: gpd.GeoDataFrame,
    *,
    mode: str,
    dataset: str,
    periods: Mapping[str, Sequence[int]] | None = None,
    meta: Mapping[str, Any] | None = None,
) -> NetworkMatrix:
    """Build the matrix of a GTFS dataset from its final layers.

    ``edges`` must use the short column names of the GTFS edge layer
    (``tts_m``, ``tm_pam_wd``, ...). Weights: the travel-time columns of
    :func:`gtfs_weights` present in the layer, ``tts_m`` by default. Stops
    outside the study area keep the ``in_area`` of the stops layer; any
    stop reached by an edge but missing from it is appended with
    ``in_area=False``. ``periods`` (period name -> start and end hour) is
    stored in the metadata as ``gtfs_periods``, since it gives the hours
    behind ``pam`` / ``ppm`` / ``rod``, with each period's code in
    ``gtfs_period_codes``.
    """
    from ._gtfs import period_codes

    xs, ys = _point_xy(stops)
    node_table = pd.DataFrame(
        {"node_id": stops["node_id"].astype(str).to_numpy(), "x": xs, "y": ys}
    )
    if "in_area" in stops.columns:
        node_table["in_area"] = stops["in_area"].fillna(True).astype(bool).to_numpy()
    edge_table = edges.copy()
    edge_table["from_node"] = edge_table["from_node"].astype(str)
    edge_table["to_node"] = edge_table["to_node"].astype(str)
    gtfs_periods = (
        {name: list(hours) for name, hours in periods.items()} if periods else None
    )
    return build_network_matrix(
        node_table,
        edge_table,
        weights=gtfs_weights(periods),
        default_weight=GTFS_DEFAULT_WEIGHT,
        layer=f"{mode}/{dataset}",
        meta={
            "mode": mode,
            "dataset": dataset,
            "crs": _crs_text(edges, stops),
            "gtfs_periods": gtfs_periods,
            "gtfs_period_codes": period_codes(periods),
            **dict(meta or {}),
        },
    )


# ---------------------------------------------------------------------------
# Multimodal network: the supra-adjacency matrix
# ---------------------------------------------------------------------------
#: Layers of the multimodal network, in the order of the matrix rows: the
#: layers where the traveller has no vehicle first, then bike and car.
MULTIMODAL_LAYERS = ("walking", "bus", "train", "bike", "driving")

#: Vehicle state of each layer (Liao, Arentze & Timmermans 2014). A path
#: can only go from a vehicle group to ``none`` (by parking), never back,
#: so the matrix is block lower-triangular by group.
LAYER_GROUPS: dict[str, list[str]] = {
    "none": ["walking", "bus", "train"],
    "bike": ["bike"],
    "car": ["driving"],
}

#: Version of the multimodal ``matrix.npz`` layout (single-mode files keep
#: version 1: see :data:`FORMAT_VERSION`).
MULTIMODAL_FORMAT_VERSION = 2

#: Kind of each edge, given by the layers it joins: within a street layer,
#: within a transit layer, walking -> transit (boarding), transit -> walking
#: (alighting), and bike or car -> walking at the same node (parking). No
#: other pair of layers is joined: a transfer is alight -> walk -> board,
#: and a vehicle is never picked up again in the stored network.
EDGE_TYPES: dict[tuple[str, str], str] = {
    **{(layer, layer): "street" for layer in ("walking", "bike", "driving")},
    **{(layer, layer): "transit" for layer in ("bus", "train")},
    **{("walking", layer): "board" for layer in ("bus", "train")},
    **{(layer, "walking"): "alight" for layer in ("bus", "train")},
    **{(layer, "walking"): "park" for layer in ("bike", "driving")},
}


def build_supra_matrix(
    nodes: pd.DataFrame,
    edges: pd.DataFrame,
    *,
    weights: Mapping[str, str],
    default_weight: str,
    meta: Mapping[str, Any] | None = None,
) -> NetworkMatrix:
    """Build the supra-adjacency matrix of a multimodal network.

    The matrix of the multilayer network of the model (Kivelä et al. 2014):
    one row per node-layer, the layers contiguous in the order of
    :data:`MULTIMODAL_LAYERS`, and the couplings between layers off the
    diagonal blocks.

    Parameters
    ----------
    nodes : pandas.DataFrame
        One row per node-layer: ``layer`` (one of
        :data:`MULTIMODAL_LAYERS`), ``node_id``, ``x``, ``y`` and,
        optionally, ``in_area`` (default ``True``). Within a layer the rows
        keep their order. The same ``node_id`` may be in several layers (an
        OSM node of walking and driving), but only once in each.
    edges : pandas.DataFrame
        ``from_layer``, ``from_node``, ``to_layer``, ``to_node`` and one
        column per weight. An ``edge_type`` column, if present, must agree
        with the one the layers give (:data:`EDGE_TYPES`).
    weights : mapping
        Weight column -> unit. Every one must be in ``edges``.
    default_weight : str
        Weight stored as the scipy ``data`` of the file.
    meta : mapping, optional
        Extra metadata (``crs``, ``area``, the scenarios...).

    Returns
    -------
    NetworkMatrix
        With ``edge_type`` per edge and, in ``meta``, ``format_version`` 2,
        ``layer_offsets`` (first row of each layer, every layer listed: an
        empty one starts where the next does) and ``layer_groups``. Node
        ids are text, since the layers mix OSM numbers and GTFS ids. As in
        :func:`build_network_matrix`: one entry per pair with the minimum
        of each weight, ``NaN`` -> ``inf``, zero weights kept, self-loops
        dropped.

    Raises
    ------
    ValueError
        For an unknown layer, a node repeated in a layer, an edge whose
        ends are not in ``nodes``, a pair of layers the model does not join
        (walking -> driving, bus -> train, ...), a parking edge between two
        different nodes, an ``edge_type`` that disagrees with the layers,
        or a missing weight column.
    """
    node_layers = nodes["layer"].astype(str)
    unknown = sorted(set(node_layers) - set(MULTIMODAL_LAYERS))
    if unknown:
        raise ValueError(
            f"Unknown layers {unknown}: the multimodal layers are "
            f"{', '.join(MULTIMODAL_LAYERS)}."
        )
    missing = [name for name in weights if name not in edges.columns]
    if missing:
        raise ValueError(f"Weight columns missing from the edges: {missing}.")
    if default_weight not in weights:
        raise ValueError(f"Default weight '{default_weight}' is not a weight.")

    # 1) Rows: layers in the model's order, each keeping its own order.
    rank = node_layers.map({layer: i for i, layer in enumerate(MULTIMODAL_LAYERS)})
    order = np.argsort(rank.to_numpy(), kind="stable")
    node_table = pd.DataFrame(
        {
            "layer": node_layers.to_numpy()[order],
            "node_id": nodes["node_id"].astype(str).to_numpy()[order],
            "x": pd.to_numeric(nodes["x"], errors="coerce").to_numpy(float)[order],
            "y": pd.to_numeric(nodes["y"], errors="coerce").to_numpy(float)[order],
            "in_area": (
                nodes["in_area"].fillna(True).to_numpy(dtype=bool)[order]
                if "in_area" in nodes.columns
                else np.ones(len(nodes), dtype=bool)
            ),
        }
    )
    keys = pd.MultiIndex.from_arrays([node_table["layer"], node_table["node_id"]])
    if keys.has_duplicates:
        repeated = keys[keys.duplicated()].unique()[:5]
        raise ValueError(f"Nodes repeated in a layer: {list(repeated)}.")

    # 2) Edge kinds, from the layers they join.
    from_layer = edges["from_layer"].astype(str).to_numpy()
    to_layer = edges["to_layer"].astype(str).to_numpy()
    from_node = edges["from_node"].astype(str).to_numpy()
    to_node = edges["to_node"].astype(str).to_numpy()
    kinds = np.array(
        [EDGE_TYPES.get(pair) for pair in zip(from_layer, to_layer, strict=True)],
        dtype=object,
    )
    invalid = pd.isna(kinds)
    if invalid.any():
        bad = zip(from_layer[invalid], to_layer[invalid], strict=True)
        pairs = sorted({f"{a} -> {b}" for a, b in bad})
        raise ValueError(
            f"The model joins no such layers: {', '.join(pairs[:5])}. Layers are "
            "joined only through walking (boarding, alighting, parking)."
        )
    parking = kinds == "park"
    if (from_node[parking] != to_node[parking]).any():
        raise ValueError("A parking edge must join a node to the same node on foot.")
    if "edge_type" in edges.columns:
        given = edges["edge_type"].astype(str).to_numpy()
        if (given != kinds.astype(str)).any():
            raise ValueError(
                "edge_type disagrees with the layers of some edges; it is given "
                "by them: " + ", ".join(f"{k}: {v}" for k, v in EDGE_TYPES.items())
            )

    # 3) Rows of the edge ends.
    rows = keys.get_indexer(pd.MultiIndex.from_arrays([from_layer, from_node]))
    cols = keys.get_indexer(pd.MultiIndex.from_arrays([to_layer, to_node]))
    lost = (rows < 0) | (cols < 0)
    if lost.any():
        first = int(np.flatnonzero(lost)[0])
        raise ValueError(
            f"{int(lost.sum())} edges have an end that is not a node, e.g. "
            f"({from_layer[first]}, {from_node[first]}) -> "
            f"({to_layer[first]}, {to_node[first]})."
        )

    table = pd.DataFrame({"row": rows, "col": cols, "edge_type": kinds.astype(str)})
    for name in weights:
        values = pd.to_numeric(edges[name], errors="coerce").to_numpy(dtype=float)
        table[name] = np.where(np.isnan(values), np.inf, values)
    table = table.loc[table["row"] != table["col"]]
    # One entry per pair; the kind is the same for every parallel edge (the
    # layers give it), so it is part of the key.
    table = table.groupby(["row", "col", "edge_type"], sort=True, as_index=False).min()

    n_nodes = len(node_table)
    index_dtype = (
        np.int32 if max(n_nodes, len(table)) < np.iinfo(np.int32).max else np.int64
    )
    counts = np.bincount(table["row"].to_numpy(), minlength=n_nodes)
    indptr = np.concatenate([[0], np.cumsum(counts)]).astype(index_dtype)

    # First row of each layer; an empty layer starts where the next one does.
    layers = node_table["layer"].to_numpy()
    offsets: dict[str, int] = {}
    start = n_nodes
    for layer in reversed(MULTIMODAL_LAYERS):
        found = np.flatnonzero(layers == layer)
        start = int(found[0]) if len(found) else start
        offsets[layer] = start

    full_meta: dict[str, Any] = {
        "format_version": MULTIMODAL_FORMAT_VERSION,
        "layer": "multimodal",
        "mode": "multimodal",
        "dataset": None,
        **dict(meta or {}),
        "layer_offsets": {layer: offsets[layer] for layer in MULTIMODAL_LAYERS},
        "layer_groups": {
            group: list(members) for group, members in LAYER_GROUPS.items()
        },
        "weights": [{"name": name, "unit": unit} for name, unit in weights.items()],
        "default_weight": default_weight,
        "multimodalpy_version": _package_version(),
    }
    return NetworkMatrix(
        indptr=indptr,
        indices=table["col"].to_numpy().astype(index_dtype),
        weights={name: table[name].to_numpy(dtype=np.float64) for name in weights},
        nodes=node_table,
        meta=full_meta,
        edge_type=table["edge_type"].to_numpy(dtype=str),
    )


# ---------------------------------------------------------------------------
# File: matrix.npz
# ---------------------------------------------------------------------------
def _node_id_array(values: pd.Series) -> np.ndarray:
    """Integer ids stay int64; anything else is stored as text (no pickle)."""
    if pd.api.types.is_integer_dtype(values):
        return values.to_numpy(dtype=np.int64)
    return values.astype(str).to_numpy(dtype=str)


def write_matrix(matrix: NetworkMatrix, path: str | Path) -> Path:
    """Write ``matrix`` as a compressed ``.npz`` file.

    The file holds the scipy CSR keys (``data`` is the default weight), so
    ``scipy.sparse.load_npz`` opens it directly. Nothing is pickled.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    nodes = matrix.nodes
    arrays: dict[str, np.ndarray] = {
        "format": np.array("csr"),
        "shape": np.array([matrix.n_nodes, matrix.n_nodes], dtype=np.int64),
        "indptr": matrix.indptr,
        "indices": matrix.indices,
        "data": matrix.weights[matrix.default_weight],
        "meta": np.array(json.dumps(matrix.meta, ensure_ascii=False)),
        _NODE_KEYS["layer"]: nodes["layer"].astype(str).to_numpy(dtype=str),
        _NODE_KEYS["node_id"]: _node_id_array(nodes["node_id"]),
        _NODE_KEYS["x"]: nodes["x"].to_numpy(dtype=np.float64),
        _NODE_KEYS["y"]: nodes["y"].to_numpy(dtype=np.float64),
        _NODE_KEYS["in_area"]: nodes["in_area"].to_numpy(dtype=bool),
    }
    for name, values in matrix.weights.items():
        arrays[f"{_WEIGHT_PREFIX}{name}"] = values
    if matrix.edge_type is not None:
        arrays["edge_type"] = matrix.edge_type.astype(str)
    # np.savez adds ".npz" when the name lacks it; write through a file
    # object so the path is exactly the one given.
    with path.open("wb") as handle:
        np.savez_compressed(handle, **arrays)  # type: ignore[arg-type]
    return path


def read_network_matrix(path: str | Path) -> NetworkMatrix:
    """Read a ``matrix.npz`` written by :func:`write_matrix`.

    Reads single-mode files (format version 1) and the multimodal network
    (version 2, with ``edge_type`` and the layers in ``meta``).

    Raises
    ------
    ValueError
        If the file was written with a newer format version, or its arrays
        do not fit together.
    """
    with np.load(Path(path), allow_pickle=False) as data:
        files = set(data.files)
        missing = [
            key
            for key in (*_SCIPY_KEYS, "meta", *_NODE_KEYS.values())
            if key not in files
        ]
        if missing:
            raise ValueError(f"{path} is not a multimodalpy matrix: missing {missing}.")
        meta = json.loads(str(data["meta"]))
        file_version = int(meta.get("format_version", 0))
        if file_version > FORMAT_VERSION:
            raise ValueError(
                f"{path} uses matrix format version {file_version}; this "
                f"multimodalpy reads up to version {FORMAT_VERSION}. Upgrade "
                "multimodalpy to read it."
            )
        indptr = data["indptr"]
        indices = data["indices"]
        weights = {
            key[len(_WEIGHT_PREFIX) :]: data[key]
            for key in data.files
            if key.startswith(_WEIGHT_PREFIX)
        }
        nodes = pd.DataFrame({column: data[key] for column, key in _NODE_KEYS.items()})
        edge_type = data["edge_type"] if "edge_type" in files else None

    n_nodes = len(indptr) - 1
    problems = []
    if len(nodes) != n_nodes:
        problems.append(f"{len(nodes)} nodes for {n_nodes} rows")
    if int(indptr[-1]) != len(indices):
        problems.append(f"indptr ends at {int(indptr[-1])} for {len(indices)} edges")
    problems.extend(
        f"weight '{name}' has {len(values)} values for {len(indices)} edges"
        for name, values in weights.items()
        if len(values) != len(indices)
    )
    if edge_type is not None and len(edge_type) != len(indices):
        problems.append(f"{len(edge_type)} edge types for {len(indices)} edges")
    if "layer_offsets" in meta and len(nodes) == n_nodes:
        problems.extend(_layer_problems(nodes["layer"].to_numpy(), meta))
    if problems:
        raise ValueError(f"{path} is inconsistent: {'; '.join(problems)}.")
    return NetworkMatrix(
        indptr=indptr,
        indices=indices,
        weights=weights,
        nodes=nodes,
        meta=meta,
        edge_type=edge_type,
    )


def _layer_problems(layers: np.ndarray, meta: Mapping[str, Any]) -> list[str]:
    """Where the rows of a multimodal file disagree with its layer offsets."""
    offsets = meta["layer_offsets"]
    problems = []
    for i, layer in enumerate(MULTIMODAL_LAYERS):
        if layer not in offsets:
            problems.append(f"no offset for layer {layer}")
            continue
        start = int(offsets[layer])
        end = next(
            (int(offsets[nxt]) for nxt in MULTIMODAL_LAYERS[i + 1 :] if nxt in offsets),
            len(layers),
        )
        if end < start or (layers[start:end] != layer).any():
            problems.append(f"rows {start}-{end} are not all {layer}")
        elif int((layers == layer).sum()) != end - start:
            problems.append(f"layer {layer} is not contiguous")
    return problems


# ---------------------------------------------------------------------------
# Loading a network from any output format
# ---------------------------------------------------------------------------
#: Networks whose final layers can be turned into a matrix here. Bus and
#: train layers are only loaded from ``matrix.npz`` for now.
OSM_MODES = ("walking", "bike", "driving")
GTFS_MODES = ("bus", "train")
#: Folder of the multimodal network; only its ``matrix.npz`` is loaded.
MULTIMODAL_MODE = "multimodal"

MATRIX_FILE = "matrix.npz"
GRAPH_FILE = "graph.json"
_LAYER_FILES = (("geojson", ".geojson"), ("shapefile", ".shp"))


def _is_matrix_data(obj: object) -> bool:
    """``io.MatrixData`` without importing ``io``."""
    return all(hasattr(obj, name) for name in ("matrix", "nodes", "meta", "weight"))


def _matrix_from_matrix_data(data: Any) -> NetworkMatrix:
    """Wrap a ``read_matrix`` result. It holds a single weight."""
    csr = data.matrix.tocsr()
    csr.sort_indices()
    meta = dict(data.meta)
    meta["weights"] = [
        entry for entry in meta.get("weights", []) if entry.get("name") == data.weight
    ] or [{"name": data.weight, "unit": None}]
    meta["default_weight"] = data.weight
    return NetworkMatrix(
        indptr=np.asarray(csr.indptr),
        indices=np.asarray(csr.indices),
        weights={data.weight: np.asarray(csr.data, dtype=np.float64)},
        nodes=data.nodes.reset_index(drop=True),
        meta=meta,
    )


def _matrix_from_graph(graph: Any, *, mode: str | None) -> NetworkMatrix:
    """Build the matrix of a street graph (``read_graph`` or in memory).

    Nodes need ``x`` / ``y``; edges need ``tts`` (and, optionally,
    ``length``), the attributes of the OSM graphs written by multimodalpy.
    """
    nodes = pd.DataFrame(
        [
            {"node_id": node, "x": attrs.get("x"), "y": attrs.get("y")}
            for node, attrs in graph.nodes(data=True)
        ],
        columns=["node_id", "x", "y"],
    )
    rows = [
        {
            "from_node": u,
            "to_node": v,
            "tts": attrs.get("tts"),
            "length": attrs.get("length"),
        }
        for u, v, attrs in graph.edges(data=True)
    ]
    edges = pd.DataFrame(rows, columns=["from_node", "to_node", "tts", "length"])
    if edges.empty or edges["tts"].isna().all():
        raise ValueError(
            "The graph has no 'tts' travel times on its edges. Only walking, "
            "bike and driving graphs written by multimodalpy can be used."
        )
    if nodes[["x", "y"]].isna().any().any():
        raise ValueError("Every graph node needs 'x' and 'y' coordinates.")
    label = mode or "network"
    return build_network_matrix(
        nodes,
        edges,
        weights=OSM_WEIGHTS,
        default_weight=OSM_DEFAULT_WEIGHT,
        layer=label,
        meta={"mode": mode, "dataset": None, "crs": graph.graph.get("crs")},
    )


def _matrix_from_layer_files(
    nodes_path: Path, edges_path: Path, *, mode: str, **read_kwargs: Any
) -> NetworkMatrix:
    import geopandas as gpd

    nodes = gpd.read_file(nodes_path, **read_kwargs.get("nodes", {}))
    edges = gpd.read_file(edges_path, **read_kwargs.get("edges", {}))
    return osm_network_matrix(nodes, edges, mode=mode)


def _matrix_from_geopackage(path: Path, *, mode: str) -> NetworkMatrix | None:
    """Matrix of ``mode`` from a GeoPackage, or None if it lacks the layers."""
    import geopandas as gpd

    names = set(gpd.list_layers(path)["name"])
    nodes_layer, edges_layer = f"osm_{mode}_nodes", f"osm_{mode}_edges"
    if not {nodes_layer, edges_layer} <= names:
        return None
    nodes = gpd.read_file(path, layer=nodes_layer)
    edges = gpd.read_file(path, layer=edges_layer)
    return osm_network_matrix(nodes, edges, mode=mode)


def _modes_in(root: Path) -> list[str]:
    """Network folders found in an output folder of ``download_network()``."""
    found = [
        mode
        for mode in (*OSM_MODES, *GTFS_MODES, MULTIMODAL_MODE)
        if (root / mode).is_dir()
    ]
    for gpkg in sorted(root.glob("*.gpkg")):
        import geopandas as gpd

        names = set(gpd.list_layers(gpkg)["name"])
        found += [
            mode
            for mode in OSM_MODES
            if f"osm_{mode}_edges" in names and mode not in found
        ]
    return found


def _resolve_folder(path: Path, mode: str | None) -> tuple[Path, Path, str]:
    """Return (mode folder, output root, mode) for a folder given by the user.

    ``path`` can be a mode folder (``output/walking``) or the output root of
    ``download_network()`` together with ``mode``.
    """
    if mode is not None:
        mode = mode.strip().lower()
    if path.name in (*OSM_MODES, *GTFS_MODES, MULTIMODAL_MODE):
        if mode is not None and mode != path.name:
            raise ValueError(
                f"{path} is the '{path.name}' network, but mode='{mode}' was given."
            )
        return path, path.parent, path.name
    if path.parent.name in GTFS_MODES:  # output/bus/<dataset>
        return path, path.parent.parent, path.parent.name
    available = _modes_in(path)
    if mode is None:
        if len(available) == 1:
            mode = available[0]
        else:
            raise ValueError(
                f"{path} holds several networks or none was recognised: pass "
                f"mode= (available: {', '.join(available) or 'none'})."
            )
    return path / mode, path, mode


def _load_from_path(path: Path, mode: str | None) -> NetworkMatrix:
    if path.is_file():
        if path.suffix == ".npz":
            return read_network_matrix(path)
        if path.suffix == ".json":
            from .io import read_graph

            folder_mode = mode or (
                path.parent.name if path.parent.name in OSM_MODES else None
            )
            return _matrix_from_graph(
                read_graph(path, parse_geometry=False), mode=folder_mode
            )
        if path.suffix == ".gpkg":
            if mode is None:
                raise ValueError(f"Pass mode= to read a network from {path}.")
            matrix = _matrix_from_geopackage(path, mode=mode)
            if matrix is None:
                raise ValueError(f"{path} has no '{mode}' network layers.")
            return matrix
        raise ValueError(f"Unsupported network file: {path}")
    if not path.is_dir():
        raise FileNotFoundError(f"No network at {path}.")

    folder, root, mode = _resolve_folder(path, mode)
    # Same order as the cost of rebuilding the matrix: the matrix itself,
    # then the graph, then the layers.
    if (folder / MATRIX_FILE).is_file():
        return read_network_matrix(folder / MATRIX_FILE)
    if mode in OSM_MODES:
        if (folder / GRAPH_FILE).is_file():
            from .io import read_graph

            return _matrix_from_graph(
                read_graph(folder / GRAPH_FILE, parse_geometry=False), mode=mode
            )
        for gpkg in sorted(root.glob("*.gpkg")):
            matrix = _matrix_from_geopackage(gpkg, mode=mode)
            if matrix is not None:
                return matrix
        for _, suffix in _LAYER_FILES:
            nodes_path = folder / f"nodes{suffix}"
            edges_path = folder / f"edges{suffix}"
            if nodes_path.is_file() and edges_path.is_file():
                return _matrix_from_layer_files(nodes_path, edges_path, mode=mode)
    raise FileNotFoundError(
        f"No '{mode}' network found in {path}: looked for {MATRIX_FILE}"
        + (
            f", {GRAPH_FILE}, a GeoPackage, and nodes/edges GeoJSON or Shapefile"
            if mode in OSM_MODES
            else ""
        )
        + "."
    )


def load_network_matrix(network: Any, *, mode: str | None = None) -> NetworkMatrix:
    """Turn any network multimodalpy writes or reads into a NetworkMatrix.

    ``network`` can be:

    - a :class:`NetworkMatrix`, returned as is;
    - the result of ``read_matrix`` (it holds a single weight);
    - a networkx graph, e.g. from ``read_graph``;
    - a path: a ``matrix.npz``, ``graph.json`` or ``.gpkg`` file, a network
      folder (``output/walking``) or the output folder of ``download_network()`` with
      ``mode=``. In a folder the first format found is used, in this order:
      ``matrix.npz``, ``graph.json``, GeoPackage, GeoJSON, Shapefile.

    Every format other than ``matrix.npz`` is converted with the same
    builder as the matrix export, so the result is the same whatever the
    format. Only ``matrix.npz`` is read for bus, train and the multimodal
    network (``output/multimodal`` or ``mode="multimodal"``).

    Raises
    ------
    FileNotFoundError
        If no network is found at the path.
    ValueError
        If ``mode`` is needed and missing, or the input cannot be used.
    TypeError
        For any other kind of object.
    """
    if isinstance(network, NetworkMatrix):
        return network
    if _is_matrix_data(network):
        return _matrix_from_matrix_data(network)
    if isinstance(network, (str, Path)):
        return _load_from_path(Path(network), mode)
    if (
        hasattr(network, "nodes")
        and hasattr(network, "edges")
        and hasattr(network, "graph")
    ):
        return _matrix_from_graph(network, mode=mode)
    raise TypeError(
        "network must be a path, a networkx graph or the result of read_matrix; "
        f"got {type(network).__name__}."
    )

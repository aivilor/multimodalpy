"""Specification of the multimodal network (v1.0.0, #70) on a test network.

The network, its inputs and its expected result are in
``tests/fixtures/multimodal_toy/`` (see the README there). The expected result
comes from the model's formulas, not from multimodalpy.

The multimodal network is written over several branches. Tests for what is
not written yet are marked ``xfail(strict=True)`` with the branch that makes
them pass: each branch removes the marks of the tests it makes pass (with
``strict``, a test that passes while still marked fails the run).

The query API used here (scenario names as ``weight``, ``vehicles``) is a
proposal; branch 5 fixes it and adapts these tests if it changes.
"""

from __future__ import annotations

import heapq
import importlib.util
import json
import math
import warnings
from pathlib import Path
from typing import Any

import geopandas as gpd
import numpy as np
import pytest
from shapely.geometry import Point

from multimodalpy import network
from multimodalpy._matrix import read_network_matrix

DATA = Path(__file__).parent / "fixtures" / "multimodal_toy"
EXPECTED = json.loads((DATA / "expected.json").read_text(encoding="utf-8"))
SCENARIOS: list[str] = EXPECTED["scenarios"]
TOL_M = EXPECTED["tolerance"]["relative_metres"]
TOL_S = EXPECTED["tolerance"]["absolute_seconds"]
STREET_LAYERS = ("walking", "bike", "driving")
DATASETS = ("bus_a", "bus_b", "mixed")
OPTIONS: dict[str, Any] = {
    "gtfs_service_date": EXPECTED["options"]["gtfs_service_date"],
    "gtfs_hour_range": tuple(EXPECTED["options"]["gtfs_hour_range"]),
    "gtfs_peak_periods": {
        name: tuple(hours)
        for name, hours in EXPECTED["options"]["gtfs_peak_periods"].items()
    },
}

BRANCH_5 = pytest.mark.xfail(strict=True, reason="branch 5: multimodal queries")


# ---------------------------------------------------------------------------
# Building the test network
# ---------------------------------------------------------------------------
def _area() -> gpd.GeoDataFrame:
    area = gpd.read_file(DATA / "area.geojson")
    area["prov_codes"] = [[46]]
    area["prov_names"] = [["Valencia/València"]]
    area["mun_codes"] = [["46250"]]
    area["mun_names"] = [["València"]]
    return area


def _inputs(*, streets: tuple[str, ...] = STREET_LAYERS) -> dict[str, Any]:
    return {
        "osm_networks": {mode: DATA / "osm" / f"{mode}.geojson" for mode in streets},
        "gtfs_feeds": {name: DATA / "gtfs" / name for name in DATASETS},
        "area_name": "Toy",
    }


def build(output_dir: Path, **options: Any) -> tuple[dict, list[str]]:
    """Build the test network; returns the manifest and the warnings."""
    with (
        pytest.MonkeyPatch.context() as patch,
        warnings.catch_warnings(record=True) as caught,
    ):
        warnings.simplefilter("always")
        patch.setattr(network, "find_area", lambda *args, **kwargs: _area())
        manifest = network.build_network(
            **_inputs(), output_dir=output_dir, **OPTIONS, **options
        )
    return manifest, [str(warning.message) for warning in caught]


class Builds:
    """The builds the tests share, made on first use.

    Built inside the tests rather than in pytest fixtures, so that a build that
    fails (the multimodal one, until branch 4) fails the test, which
    ``xfail`` expects, instead of erroring in the fixture.
    """

    def __init__(self, root: Path) -> None:
        self.root = root
        self._done: dict[str, tuple[Path, dict, list[str]]] = {}
        self._failed: dict[str, BaseException] = {}

    def _get(self, name: str, **options: Any) -> tuple[Path, dict, list[str]]:
        if name in self._failed:
            raise self._failed[name]
        if name not in self._done:
            folder = self.root / name
            try:
                manifest, caught = build(folder, **options)
            except Exception as exc:
                self._failed[name] = exc
                raise
            self._done[name] = (folder, manifest, caught)
        return self._done[name]

    def single(self) -> Path:
        """Single-mode networks only, as multimodalpy builds them today."""
        return self._get("single", formats=["geojson", "matrix"])[0]

    def multimodal(self) -> tuple[Path, dict, list[str]]:
        """With the multimodal network. ``formats`` leaves out "matrix" on
        purpose: the multimodal matrix is written anyway."""
        return self._get("multimodal", formats=["geojson"], multimodal=True)


@pytest.fixture(scope="module")
def builds(tmp_path_factory) -> Builds:
    return Builds(tmp_path_factory.mktemp("multimodal_toy"))


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _inf(value: float | None) -> float:
    return math.inf if value is None else float(value)


def _close(name: str, actual: float, expected: float | None) -> bool:
    target = _inf(expected)
    if math.isinf(target) or math.isinf(actual):
        return math.isinf(target) and math.isinf(actual)
    if name.startswith("length"):
        return actual == pytest.approx(target, rel=TOL_M, abs=1e-6)
    return actual == pytest.approx(target, abs=TOL_S)


def _node_key(layer: str, node_id: Any) -> tuple[str, str]:
    return str(layer), str(node_id)


def _matrix_edges(matrix: Any) -> dict[tuple, dict[str, Any]]:
    """(from layer, from node, to layer, to node) -> type and weights."""
    nodes = matrix.nodes
    layers = nodes["layer"].astype(str).to_numpy()
    ids = nodes["node_id"].astype(str).to_numpy()
    rows = np.repeat(np.arange(matrix.n_nodes), np.diff(matrix.indptr))
    cols = matrix.indices
    types = matrix.edge_type
    edges: dict[tuple, dict[str, Any]] = {}
    for k, (r, c) in enumerate(zip(rows, cols, strict=True)):
        key = (layers[r], ids[r], layers[c], ids[c])
        edges[key] = {
            "edge_type": None if types is None else str(types[k]),
            "weights": {name: float(w[k]) for name, w in matrix.weights.items()},
        }
    return edges


def _single_mode_edges(folder: Path, mode: str) -> dict[tuple, dict[str, float]]:
    """(from, to) -> weights of a single-mode network of the build.

    From its ``matrix.npz`` if the build wrote one, otherwise from its
    edges layer, with the minimum of each weight per pair, as the matrix
    keeps it.
    """
    path = folder / mode / "matrix.npz"
    if path.exists():
        matrix = read_network_matrix(path)
        return {
            (a, b): edge["weights"]
            for (_, a, _, b), edge in _matrix_edges(matrix).items()
        }
    edges = gpd.read_file(folder / mode / "edges.geojson")
    edges["from_node"] = edges["from_node"].astype(str)
    edges["to_node"] = edges["to_node"].astype(str)
    least = edges.groupby(["from_node", "to_node"])[["length", "tts"]].min()
    return {
        pair: {"length": float(row["length"]), "tts": float(row["tts"])}
        for pair, row in least.iterrows()
    }


def _gtfs_edges(folder: Path, dataset: str) -> gpd.GeoDataFrame:
    (path,) = folder.glob(f"*/{dataset}/edges.geojson")
    return gpd.read_file(path)


def _xy(node: int) -> tuple[float, float]:
    """Coordinates of a street node, from the walking input."""
    streets = gpd.read_file(DATA / "osm" / "walking.geojson")
    for u, v, line in zip(streets["u"], streets["v"], streets.geometry, strict=True):
        if u == node:
            return line.coords[0]
        if v == node:
            return line.coords[-1]
    raise KeyError(node)


def _reference_costs(
    folder: Path,
    scenario: str,
    sources: dict[tuple[str, str], float],
    extra: list[tuple[tuple[str, str], tuple[str, str], float]] = (),  # type: ignore[assignment]
) -> dict[tuple[str, str], float]:
    """Plain Dijkstra over the expected network.

    Street edges from the single-mode networks of the build, every other
    edge from ``expected.json``, plus ``extra`` edges (pick-up couplings).
    """
    graph: dict[tuple[str, str], list[tuple[tuple[str, str], float]]] = {}
    street_weight = "length" if scenario.startswith("length") else "tts"
    for mode in STREET_LAYERS:
        for (a, b), weights in _single_mode_edges(folder, mode).items():
            graph.setdefault((mode, a), []).append(((mode, b), weights[street_weight]))
    for edge in EXPECTED["edges"]:
        cost = _inf(edge["weights"][scenario])
        if math.isfinite(cost):
            a = _node_key(edge["from_layer"], edge["from_node"])
            b = _node_key(edge["to_layer"], edge["to_node"])
            graph.setdefault(a, []).append((b, cost))
    for a, b, cost in extra:
        graph.setdefault(a, []).append((b, cost))
    best: dict[tuple[str, str], float] = {}
    queue = [(cost, node) for node, cost in sources.items()]
    heapq.heapify(queue)
    while queue:
        cost, node = heapq.heappop(queue)
        if node in best:
            continue
        best[node] = cost
        for nxt, weight in graph.get(node, []):
            if nxt not in best:
                heapq.heappush(queue, (cost + weight, nxt))
    return best


# ---------------------------------------------------------------------------
# The test network itself (passes today)
# ---------------------------------------------------------------------------
def test_expected_results_are_up_to_date():
    spec = importlib.util.spec_from_file_location("make_toy", DATA / "make_toy.py")
    assert spec is not None and spec.loader is not None
    make_toy = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(make_toy)
    assert json.loads(json.dumps(make_toy.expected())) == EXPECTED


def test_test_network_builds_with_the_current_library(builds):
    """The inputs give the single-mode networks the expected result assumes."""
    folder = builds.single()
    nodes = {
        mode: set(gpd.read_file(folder / mode / "nodes.geojson")["node_id"].astype(int))
        for mode in STREET_LAYERS
    }
    grid = {1000 + 10 * r + c for r in range(2) for c in range(4)}
    assert nodes == {"walking": grid | {2001}, "bike": grid, "driving": grid | {3001}}
    assert nodes["driving"] & nodes["walking"] == set(
        EXPECTED["parking_nodes"]["driving"]
    )
    assert nodes["bike"] & nodes["walking"] == set(EXPECTED["parking_nodes"]["bike"])

    # Segment times already come out of the GTFS processing: they must
    # agree with the expected transit edges.
    column = {"tts_m": "tts_m", "tts_md": "tts_md"}
    column |= {
        f"tts_{s}_{p}": f"tts_{s}_{p}" for s in ("m", "md") for p in ("mor", "rod")
    }
    for edge in EXPECTED["edges"]:
        if edge["edge_type"] != "transit":
            continue
        dataset, route, a = edge["from_node"].split(":")
        b = edge["to_node"].split(":")[2]
        edges = _gtfs_edges(folder, dataset)
        row = edges[
            (edges["route_id"].astype(str) == route)
            & (edges["from_node"].astype(str) == a)
            & (edges["to_node"].astype(str) == b)
        ]
        assert len(row) == 1, edge
        for scenario, name in column.items():
            value = row.iloc[0][name]
            actual = math.inf if value is None or np.isnan(value) else float(value)
            assert _close(scenario, actual, edge["weights"][scenario]), (edge, scenario)


# ---------------------------------------------------------------------------
# GTFS segment length (branch 2)
# ---------------------------------------------------------------------------
def test_gtfs_segments_are_measured_along_the_shape(builds):
    folder = builds.single()
    for segment in EXPECTED["gtfs_segments"]:
        edges = _gtfs_edges(folder, segment["dataset"])
        row = edges[
            (edges["route_id"].astype(str) == segment["route_id"])
            & (edges["from_node"].astype(str) == segment["from_node"])
            & (edges["to_node"].astype(str) == segment["to_node"])
        ]
        assert len(row) == 1, segment
        assert row.iloc[0]["length"] == pytest.approx(segment["length"], rel=TOL_M)
        assert row.iloc[0]["len_src"] == segment["len_src"]


def test_gtfs_edge_geometry_follows_the_shape(builds):
    """bus_a line 1 bends north between A2 and A3: so does its edge."""
    edges = _gtfs_edges(builds.single(), "bus_a")
    row = edges[
        (edges["route_id"].astype(str) == "1")
        & (edges["from_node"].astype(str) == "A2")
        & (edges["to_node"].astype(str) == "A3")
    ]
    line = row.geometry.iloc[0]
    assert line.distance(Point(-0.365, 39.472)) < 1e-6


# ---------------------------------------------------------------------------
# The multimodal network (branch 4)
# ---------------------------------------------------------------------------
def test_multimodal_network_is_written(builds):
    folder, manifest, _ = builds.multimodal()
    assert (folder / "multimodal" / "matrix.npz").exists()  # "matrix" not asked
    assert (folder / "multimodal" / "nodes.geojson").exists()
    assert (folder / "multimodal" / "edges.geojson").exists()
    assert manifest["multimodal"]


def test_layers_are_contiguous_in_the_model_order(builds):
    folder, _, _ = builds.multimodal()
    matrix = read_network_matrix(folder / "multimodal" / "matrix.npz")
    assert matrix.meta["format_version"] == 2
    layers = matrix.nodes["layer"].astype(str).to_numpy()
    order = [
        layer for i, layer in enumerate(layers) if i == 0 or layer != layers[i - 1]
    ]
    assert order == EXPECTED["layer_order"]
    offsets = matrix.meta["layer_offsets"]
    for layer in EXPECTED["layer_order"]:
        start = int(np.flatnonzero(layers == layer)[0])
        assert offsets[layer] == start
    assert {k: list(v) for k, v in matrix.meta["layer_groups"].items()} == EXPECTED[
        "layer_groups"
    ]
    assert set(matrix.weights) == set(SCENARIOS)


def test_transit_nodes_are_stop_line_pairs_in_the_layer_of_their_line(builds):
    folder, _, _ = builds.multimodal()
    matrix = read_network_matrix(folder / "multimodal" / "matrix.npz")
    nodes = matrix.nodes
    transit = nodes[nodes["layer"].isin(["bus", "train"])]
    actual = set(zip(transit["layer"], transit["node_id"].astype(str), strict=True))
    expected = {(n["layer"], n["node_id"]) for n in EXPECTED["transit_nodes"]}
    assert actual == expected


def test_street_edges_are_those_of_the_single_mode_networks(builds):
    folder, _, _ = builds.multimodal()
    edges = _matrix_edges(read_network_matrix(folder / "multimodal" / "matrix.npz"))
    for mode in STREET_LAYERS:
        single = _single_mode_edges(folder, mode)
        layer_edges = {
            (a, b): edge for (la, a, lb, b), edge in edges.items() if la == lb == mode
        }
        assert set(layer_edges) == set(single), mode
        for pair, edge in layer_edges.items():
            assert edge["edge_type"] == "street"
            for scenario, value in edge["weights"].items():
                source = "length" if scenario.startswith("length") else "tts"
                assert value == pytest.approx(single[pair][source]), (mode, pair)


def test_transit_and_coupling_edges_match_the_model(builds):
    folder, _, _ = builds.multimodal()
    edges = _matrix_edges(read_network_matrix(folder / "multimodal" / "matrix.npz"))
    others = {
        key: edge
        for key, edge in edges.items()
        if not (key[0] == key[2] and key[0] in STREET_LAYERS)
    }
    expected = {
        (
            e["from_layer"],
            str(e["from_node"]),
            e["to_layer"],
            str(e["to_node"]),
        ): e
        for e in EXPECTED["edges"]
    }
    assert set(others) == set(expected)
    for key, edge in expected.items():
        assert others[key]["edge_type"] == edge["edge_type"], key
        for scenario in SCENARIOS:
            actual = others[key]["weights"][scenario]
            assert _close(scenario, actual, edge["weights"][scenario]), (key, scenario)


def test_couplings_only_go_through_walking(builds):
    """No walking -> vehicle, bus <-> train or bike <-> driving edges; the
    matrix is block lower-triangular by vehicle group."""
    folder, _, _ = builds.multimodal()
    matrix = read_network_matrix(folder / "multimodal" / "matrix.npz")
    group = {
        layer: i
        for i, name in enumerate(("none", "bike", "car"))
        for layer in EXPECTED["layer_groups"][name]
    }
    for la, _, lb, _ in _matrix_edges(matrix):
        if la == lb:
            continue
        assert "walking" in (la, lb), (la, lb)
        assert group[lb] <= group[la], (la, lb)


def test_stops_without_walking_access_are_reported(builds):
    _, manifest, caught = builds.multimodal()
    (missing,) = EXPECTED["no_access"]
    assert any("access" in message and "1" in message for message in caught)
    assert missing["node_id"] in json.dumps(manifest)


def test_infinite_weights_are_null_in_geojson(builds):
    folder, _, _ = builds.multimodal()
    edges = gpd.read_file(folder / "multimodal" / "edges.geojson")
    board = edges[
        (edges["to_node"].astype(str) == "bus_a:C:A1") & (edges["edge_type"] == "board")
    ]
    assert len(board) == 1
    assert board[SCENARIOS].isna().all(axis=None)


def test_multimodal_needs_a_walking_network(tmp_path):
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(network, "find_area", lambda *args, **kwargs: _area())
        with pytest.raises(ValueError, match="walking"):
            network.build_network(
                **_inputs(streets=("bike", "driving")),
                output_dir=tmp_path,
                multimodal=True,
                **OPTIONS,
            )
    assert not any(tmp_path.iterdir())  # refused before writing anything


def test_multimodal_needs_a_service_date(tmp_path):
    options = {k: v for k, v in OPTIONS.items() if k != "gtfs_service_date"}
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(network, "find_area", lambda *args, **kwargs: _area())
        with pytest.raises(ValueError, match="gtfs_service_date"):
            network.build_network(
                **_inputs(), output_dir=tmp_path, multimodal=True, **options
            )
    assert not any(tmp_path.iterdir())


# ---------------------------------------------------------------------------
# Branch 5: queries
# ---------------------------------------------------------------------------
PAIRS = [
    (1010, 1013),
    (1000, 1002),
    (1000, 1013),
    (1000, 2001),
    (1013, 1000),
    (1003, 1010),
]


@BRANCH_5
@pytest.mark.parametrize(
    "scenario", ["tts_m_mor", "tts_md_mor", "tts_m_rod", "tts_m", "length"]
)
def test_shortest_paths_on_foot_and_by_transit(builds, scenario):
    from multimodalpy.analysis import shortest_path

    folder, _, _ = builds.multimodal()
    for origin, destination in PAIRS:
        reference = _reference_costs(folder, scenario, {("walking", str(origin)): 0.0})
        result = shortest_path(
            folder / "multimodal",
            _xy(origin),
            _xy(destination),
            None,
            weight=scenario,
            geometry=False,
        )
        expected = reference[("walking", str(destination))]
        if scenario.startswith("length"):
            assert result["length_m"].iloc[0] == pytest.approx(expected, rel=TOL_M)
        else:
            assert result["time_min"].iloc[0] * 60 == pytest.approx(expected, abs=TOL_S)


@BRANCH_5
def test_the_metro_is_faster_than_walking(builds):
    """The worked example of the README: 1010 -> 1013 in the morning."""
    from multimodalpy.analysis import shortest_path

    folder, _, _ = builds.multimodal()
    result = shortest_path(
        folder / "multimodal", _xy(1010), _xy(1013), None, weight="tts_m_mor"
    )
    assert result["time_min"].iloc[0] * 60 == pytest.approx(480.0, abs=TOL_S)


@BRANCH_5
def test_a_car_at_the_origin(builds):
    from multimodalpy.analysis import shortest_path

    folder, _, _ = builds.multimodal()
    sources = {("walking", "1000"): 0.0, ("driving", "1000"): 0.0}
    reference = _reference_costs(folder, "tts_m_mor", sources)
    result = shortest_path(
        folder / "multimodal",
        _xy(1000),
        _xy(1013),
        None,
        weight="tts_m_mor",
        vehicles={"driving": "origin"},
    )
    assert result["time_min"].iloc[0] * 60 == pytest.approx(
        reference[("walking", "1013")], abs=TOL_S
    )


@BRANCH_5
def test_a_car_parked_elsewhere(builds):
    """The car waits at 1003: walk there, pick it up (no cost by default),
    drive, park. It can't be used anywhere else."""
    from multimodalpy.analysis import shortest_path

    folder, _, _ = builds.multimodal()
    pick_up = [(("walking", "1003"), ("driving", "1003"), 0.0)]
    for origin, destination in [(1000, 1013), (1013, 1000)]:
        reference = _reference_costs(
            folder, "tts_m_mor", {("walking", str(origin)): 0.0}, pick_up
        )
        result = shortest_path(
            folder / "multimodal",
            _xy(origin),
            _xy(destination),
            None,
            weight="tts_m_mor",
            vehicles={"driving": 1003},
        )
        assert result["time_min"].iloc[0] * 60 == pytest.approx(
            reference[("walking", str(destination))], abs=TOL_S
        )


@BRANCH_5
def test_isochrone_reaches_further_by_metro(builds):
    """From 1010, 9 minutes in the morning reach 1013 by metro (8 min) but
    not 1003 (about 14.7 min)."""
    from multimodalpy.analysis import isochrones

    folder, _, _ = builds.multimodal()
    result = isochrones(folder / "multimodal", _xy(1010), [9], weight="tts_m_mor")
    polygon = result.to_crs("EPSG:4326").geometry.iloc[0]
    assert polygon.contains(Point(_xy(1013)))
    assert not polygon.contains(Point(_xy(1003)))

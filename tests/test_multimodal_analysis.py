"""Isochrones and shortest paths on the multimodal network.

On the test network of ``tests/fixtures/multimodal_toy``; the results are
compared with a plain Dijkstra over its expected network
(``test_multimodal_spec._reference_costs``). The specification tests there
check the worked examples; these check the rest of the behaviour.
"""

from __future__ import annotations

import math

import pytest
from shapely.geometry import LineString, Point

from multimodalpy._matrix import read_network_matrix
from multimodalpy.analysis import isochrones, shortest_path
from test_multimodal_spec import TOL_S, _reference_costs, _xy, build


@pytest.fixture(scope="module")
def folder(tmp_path_factory):
    """The test network built with its multimodal network."""
    root = tmp_path_factory.mktemp("multimodal_queries")
    build(root, formats=["geojson"], multimodal=True)
    return root


def _seconds(result) -> float:
    return float(result["time_min"].iloc[0]) * 60


# ---------------------------------------------------------------------------
# Points: on foot
# ---------------------------------------------------------------------------
def test_node_ids_are_walking_nodes(folder):
    by_id = shortest_path(folder / "multimodal", 1010, 1013, None, weight="tts_m_mor")
    by_xy = shortest_path(
        folder / "multimodal", _xy(1010), _xy(1013), None, weight="tts_m_mor"
    )
    assert _seconds(by_id) == pytest.approx(_seconds(by_xy))
    assert by_id["origin"].iloc[0] == "1010"
    assert by_id["destination"].iloc[0] == "1013"
    # Text or number, it is the same node.
    by_text = shortest_path(folder / "multimodal", "1010", "1013", None)
    assert by_text["origin"].iloc[0] == "1010"


def test_a_node_off_the_walking_network_is_refused(folder):
    # 3001 is a driving node only.
    with pytest.raises(ValueError, match="not in the walking layer"):
        shortest_path(folder / "multimodal", 3001, 1013, None)
    with pytest.raises(ValueError, match="not in the walking layer"):
        isochrones(folder / "multimodal", "bus_a:1:A1", 5)


def test_points_snap_to_walking_nodes(folder):
    """A point on top of the driving-only node 3001 starts on foot nearby."""
    matrix = read_network_matrix(folder / "multimodal" / "matrix.npz")
    row = matrix.nodes[matrix.nodes["node_id"] == "3001"].iloc[0]
    result = shortest_path(
        folder / "multimodal", (row["x"], row["y"]), 1013, None, max_snap_distance=5000
    )
    walking = set(matrix.nodes.loc[matrix.nodes["layer"] == "walking", "node_id"])
    assert result["origin"].iloc[0] in walking


# ---------------------------------------------------------------------------
# Weights and measures
# ---------------------------------------------------------------------------
def test_the_default_weight_is_the_mean_daily_time(folder):
    default = shortest_path(folder / "multimodal", 1000, 1013, None)
    daily = shortest_path(folder / "multimodal", 1000, 1013, None, weight="tts_m")
    assert _seconds(default) == pytest.approx(_seconds(daily))
    areas = isochrones(folder / "multimodal", 1000, 10)
    assert areas["unit"].iloc[0] == "min"


@pytest.mark.parametrize(
    ("weight", "time", "length"),
    [
        ("tts_m_mor", "tts_m_mor", "length_mor"),
        ("tts_md_mor", "tts_md_mor", "length_mor"),
        ("length_mor", "tts_m_mor", "length_mor"),
        ("tts_m", "tts_m", "length"),
        ("length", "tts_m", "length"),
    ],
)
def test_time_and_length_are_those_of_the_same_period(folder, weight, time, length):
    from multimodalpy.analysis._common import measure_weights

    matrix = read_network_matrix(folder / "multimodal" / "matrix.npz")
    assert measure_weights(matrix, weight) == {"time": time, "length": length}


def test_the_metro_trip_has_its_length_too(folder):
    result = shortest_path(folder / "multimodal", 1010, 1013, None, weight="tts_m_mor")
    reference = _reference_costs(folder, "tts_m_mor", {("walking", "1010"): 0.0})
    assert _seconds(result) == pytest.approx(reference[("walking", "1013")], abs=TOL_S)
    assert math.isfinite(result["length_m"].iloc[0])
    assert result["length_m"].iloc[0] > 0
    assert result["n_edges"].iloc[0] >= 3  # walk to the stop, ride, walk away
    assert isinstance(result.geometry.iloc[0], LineString)


def test_threshold_leaves_out_longer_trips(folder):
    result = shortest_path(
        folder / "multimodal", 1010, [1013, 1003], 9, weight="tts_m_mor"
    )
    assert list(result["destination"]) == ["1013"]


# ---------------------------------------------------------------------------
# Isochrones
# ---------------------------------------------------------------------------
def test_isochrones_count_and_draw_walking_nodes_only(folder):
    matrix = read_network_matrix(folder / "multimodal" / "matrix.npz")
    walking = int((matrix.nodes["layer"] == "walking").sum())
    areas = isochrones(folder / "multimodal", 1010, [1, 60], weight="tts_m_mor")
    assert areas["n_nodes"].tolist()[-1] <= walking
    # A minute on foot: the metro stop is boarded but nothing far is drawn.
    small = areas.geometry.iloc[0]
    assert small.contains(Point(_xy(1010)))
    assert not small.contains(Point(_xy(1013)))


def test_isochrones_from_several_origins(folder):
    apart = isochrones(folder / "multimodal", [1000, 1013], 3, weight="tts_m_mor")
    merged = isochrones(
        folder / "multimodal", [1000, 1013], 3, weight="tts_m_mor", merge_origins=True
    )
    assert list(apart["origin"]) == ["1000", "1013"]
    assert merged["origin"].iloc[0] == "1000;1013"
    union = apart.geometry.iloc[0].union(apart.geometry.iloc[1])
    assert merged.geometry.iloc[0].symmetric_difference(union).area < 1e-12

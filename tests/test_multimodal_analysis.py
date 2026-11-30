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


# ---------------------------------------------------------------------------
# Vehicles
# ---------------------------------------------------------------------------
def test_a_bike_at_the_origin(folder):
    sources = {("walking", "1000"): 0.0, ("bike", "1000"): 0.0}
    reference = _reference_costs(folder, "tts_m_mor", sources)
    result = shortest_path(
        folder / "multimodal",
        1000,
        1013,
        None,
        weight="tts_m_mor",
        vehicles={"bicicleta": "origin"},
    )
    assert _seconds(result) == pytest.approx(reference[("walking", "1013")], abs=TOL_S)


def test_a_vehicle_is_only_used_when_given(folder):
    walking = shortest_path(folder / "multimodal", 1000, 1013, None, weight="tts_m_mor")
    by_car = shortest_path(
        folder / "multimodal",
        1000,
        1013,
        None,
        weight="tts_m_mor",
        vehicles={"car": "origin"},
    )
    assert _seconds(by_car) < _seconds(walking)
    # The car of one query is not left in the network for the next.
    again = shortest_path(folder / "multimodal", 1000, 1013, None, weight="tts_m_mor")
    assert _seconds(again) == pytest.approx(_seconds(walking))


def test_a_parked_car_found_by_its_coordinates(folder):
    by_id = shortest_path(
        folder / "multimodal", 1000, 1013, None, vehicles={"driving": 1003}
    )
    x, y = _xy(1003)
    by_xy = shortest_path(
        folder / "multimodal", 1000, 1013, None, vehicles={"driving": (x + 1e-5, y)}
    )
    assert _seconds(by_xy) == pytest.approx(_seconds(by_id))


def test_several_origins_each_with_its_car(folder):
    together = shortest_path(
        folder / "multimodal",
        [1000, 1013],
        [1003, 1010],
        None,
        weight="tts_m_mor",
        vehicles={"driving": "origin"},
    )
    for origin in (1000, 1013):
        alone = shortest_path(
            folder / "multimodal",
            origin,
            [1003, 1010],
            None,
            weight="tts_m_mor",
            vehicles={"driving": "origin"},
        )
        mine = together[together["origin"] == str(origin)]
        assert list(mine["time_min"]) == pytest.approx(list(alone["time_min"]))


def test_isochrones_with_a_car_reach_further(folder):
    on_foot = isochrones(folder / "multimodal", 1000, 5, weight="tts_m_mor")
    by_car = isochrones(
        folder / "multimodal", 1000, 5, weight="tts_m_mor", vehicles={"car": "origin"}
    )
    assert by_car["n_nodes"].iloc[0] >= on_foot["n_nodes"].iloc[0]
    assert by_car.geometry.iloc[0].area >= on_foot.geometry.iloc[0].area * 0.999
    merged = isochrones(
        folder / "multimodal",
        [1000, 1013],
        5,
        weight="tts_m_mor",
        vehicles={"car": "origin"},
        merge_origins=True,
    )
    assert merged["n_nodes"].iloc[0] >= by_car["n_nodes"].iloc[0]


@pytest.mark.parametrize(
    ("vehicles", "message"),
    [
        ({"walking": "origin"}, "not a vehicle"),
        ({"bus": "origin"}, "not a vehicle"),
        ({"driving": 3001}, "both the driving and the walking"),
        ({"driving": (10.0, 10.0)}, "where it can be parked"),
    ],
)
def test_wrong_vehicles_are_refused(folder, vehicles, message):
    with pytest.raises(ValueError, match=message):
        shortest_path(folder / "multimodal", 1000, 1013, None, vehicles=vehicles)


def test_vehicles_need_the_multimodal_network(folder):
    with pytest.raises(ValueError, match="multimodal network"):
        shortest_path(folder / "walking", 1000, 1013, None, vehicles={"car": "origin"})


def test_pick_up_edges_keep_the_matrix_sorted(folder):
    import numpy as np

    from multimodalpy.analysis._common import with_edges

    matrix = read_network_matrix(folder / "multimodal" / "matrix.npz")
    rows = np.array([0, matrix.n_nodes - 1])
    cols = np.array([matrix.n_nodes - 1, 0])
    extended = with_edges(matrix, rows, cols, 0.0)
    assert extended.n_edges == matrix.n_edges + 2
    keys = np.repeat(np.arange(extended.n_nodes), np.diff(extended.indptr))
    keys = keys * extended.n_nodes + extended.indices
    assert (np.diff(keys) > 0).all()
    assert list(extended.edge_type).count("pick_up") == 2
    assert matrix.n_edges == len(matrix.indices)  # the original is untouched

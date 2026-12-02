"""Tests for building the multimodal network (_multimodal).

They build the test network of ``tests/fixtures/multimodal_toy`` from its
single-mode networks, as the processing step leaves them, and compare with
its expected result. ``test_multimodal_spec.py`` checks the same network
through ``build_network``.
"""

from __future__ import annotations

import math

import numpy as np
import pytest

from multimodalpy import _gtfs, _multimodal
from multimodalpy._local_osm import load_osm_network
from test_multimodal_spec import (
    DATA,
    DATASETS,
    EXPECTED,
    OPTIONS,
    SCENARIOS,
    STREET_LAYERS,
    _area,
    _close,
    _matrix_edges,
    build,
)


@pytest.fixture(scope="module")
def results():
    """The single-mode networks of the test network, as processed."""
    boundary = _area()
    osm = {}
    for mode in STREET_LAYERS:
        osm.update(
            load_osm_network(
                DATA / "osm" / f"{mode}.geojson",
                mode,
                boundary,
                buffer_m=0.0,
                output_crs="EPSG:4326",
            )
        )
    gtfs = _gtfs.process_gtfs_feeds(
        [(DATA / "gtfs" / name, name, None) for name in DATASETS],
        boundary,
        modes=[1, 2],
        report=[],
        hour_range=OPTIONS["gtfs_hour_range"],
        peak_periods=OPTIONS["gtfs_peak_periods"],
        include_schedule_table=False,
        service_date=_gtfs.parse_service_date(OPTIONS["gtfs_service_date"]),
    )
    return osm, gtfs


def _build(results, **options):
    osm, gtfs = results
    return _multimodal.build_multimodal_network(
        osm,
        gtfs,
        peak_periods=OPTIONS["gtfs_peak_periods"],
        hour_range=OPTIONS["gtfs_hour_range"],
        **options,
    )


def test_transit_and_coupling_edges_follow_the_model(results):
    network = _build(results)
    edges = _matrix_edges(network.matrix)
    others = {
        key: edge
        for key, edge in edges.items()
        if not (key[0] == key[2] and key[0] in STREET_LAYERS)
    }
    expected = {
        (e["from_layer"], str(e["from_node"]), e["to_layer"], str(e["to_node"])): e
        for e in EXPECTED["edges"]
    }
    assert set(others) == set(expected)
    for key, edge in expected.items():
        assert others[key]["edge_type"] == edge["edge_type"]
        for scenario in SCENARIOS:
            actual = others[key]["weights"][scenario]
            assert _close(scenario, actual, edge["weights"][scenario]), (key, scenario)


def test_street_edges_keep_their_single_mode_weights(results):
    osm, _ = results
    edges = _matrix_edges(_build(results).matrix)
    for mode in STREET_LAYERS:
        layer = osm[mode]["edges"]
        expected = {
            (str(u), str(v)): (length, tts)
            for u, v, length, tts in zip(
                layer["from_node"],
                layer["to_node"],
                layer["length"],
                layer["tts"],
                strict=True,
            )
        }
        found = {
            (a, b): edge["weights"]
            for (la, a, lb, b), edge in edges.items()
            if la == lb == mode
        }
        assert set(found) == set(expected)
        for pair, weights in found.items():
            for scenario, value in weights.items():
                length, tts = expected[pair]
                source = length if scenario.startswith("length") else tts
                assert value == pytest.approx(source)


def test_lines_go_to_the_layer_of_their_route_type(results):
    nodes = _build(results).nodes
    mixed = nodes[nodes["dataset"] == "mixed"]
    assert set(mixed.loc[mixed["route_id"] == "M", "layer"]) == {"train"}
    assert set(mixed.loc[mixed["route_id"] == "R", "layer"]) == {"bus"}
    assert set(nodes.loc[nodes["layer"] == "train", "route_type"]) == {1}


def test_layers_match_the_matrix(results):
    network = _build(results)
    matrix = network.matrix
    assert list(network.nodes["layer"]) == list(matrix.nodes["layer"])
    assert list(network.nodes["node_id"]) == list(matrix.nodes["node_id"])
    assert len(network.edges) == matrix.n_edges
    assert set(network.nodes["group"]) == {"none", "bike", "car"}
    # Infinite weights are empty in the layers (null in GeoJSON).
    board = network.edges[
        (network.edges["to_node"] == "bus_a:C:A1")
        & (network.edges["edge_type"] == "board")
    ]
    assert board[SCENARIOS].isna().all(axis=None)
    assert not np.isinf(network.edges[SCENARIOS].to_numpy(dtype=float)).any()


def test_summary(results):
    summary = _build(results).summary
    assert summary["stops_without_access"] == ["bus_b:1:B4"]
    assert summary["datasets"] == {
        "bus": ["bus_a", "bus_b", "mixed"],
        "train": ["mixed"],
    }
    assert summary["layers"]["train"] == 3
    assert summary["parking_seconds"] == {"driving": 300.0, "bike": 60.0}
    assert summary["scenarios"] == SCENARIOS


def test_options_change_access_and_parking(results):
    """With 5 m of access, A5 (11 m from the walking node) has none; parking
    by car takes what is asked."""
    network = _build(results, max_access_m=5.0, parking_seconds={"car": 120})
    assert "bus_a:C:A5" in network.summary["stops_without_access"]
    edges = _matrix_edges(network.matrix)
    assert ("walking", "1011", "bus", "bus_a:C:A5") not in edges
    park = edges[("driving", "1000", "walking", "1000")]
    assert park["weights"]["tts_m"] == 120.0
    assert park["weights"]["length"] == 0.0


@pytest.mark.parametrize(
    ("periods", "hours", "expected"),
    [
        ({"morning": (7, 9)}, (6, 10), {"mor": 7200, "rod": 7200, "day": 14400}),
        (None, None, {"pam": 7200, "ppm": 10800, "rod": 68400, "day": 86400}),
        ({"night": (22, 2)}, (20, 3), {"nig": 14400, "rod": 10800, "day": 25200}),
        ({"morning": (7, 9)}, (10, 12), {"mor": 0, "rod": 7200, "day": 7200}),
    ],
)
def test_period_seconds(periods, hours, expected):
    assert _multimodal.period_seconds(periods, hours) == expected


def test_scenario_names():
    assert _multimodal.scenario_names({"morning": (7, 9)}) == SCENARIOS
    assert _multimodal.scenario_names(None)[:4] == [
        "length",
        "length_pam",
        "length_ppm",
        "length_rod",
    ]


def test_parking_costs():
    assert _multimodal.parking_costs(None) == {"driving": 300.0, "bike": 60.0}
    assert _multimodal.parking_costs({"car": 0, "bicycle": 30}) == {
        "driving": 0.0,
        "bike": 30.0,
    }
    with pytest.raises(ValueError, match="not a vehicle"):
        _multimodal.parking_costs({"walking": 10})
    with pytest.raises(ValueError, match="zero or more"):
        _multimodal.parking_costs({"driving": -1})
    with pytest.raises(ValueError, match="zero or more"):
        _multimodal.parking_costs({"driving": math.inf})


def test_check_options():
    good = {
        "street_modes": ["walking", "driving"],
        "transit_requested": True,
        "service_date": "2026-11-25",
        "parking_seconds": None,
        "max_access_m": 500.0,
    }
    assert _multimodal.check_options(**good) == _multimodal.DEFAULT_PARKING_SECONDS
    for change, message in [
        ({"street_modes": ["driving"]}, "walking"),
        ({"transit_requested": False}, "bus or train"),
        ({"service_date": None}, "gtfs_service_date"),
        ({"max_access_m": 0}, "max_access_m"),
    ]:
        with pytest.raises(ValueError, match=message):
            _multimodal.check_options(**{**good, **change})


# ---------------------------------------------------------------------------
# Through build_network and download_network
# ---------------------------------------------------------------------------
def test_written_in_every_format(tmp_path):
    from multimodalpy import read_graph
    from multimodalpy._matrix import read_network_matrix

    folder = tmp_path / "out"
    manifest, _ = build(
        folder,
        formats=["geojson", "shapefile", "geopackage", "networkx"],
        multimodal=True,
    )
    matrix = read_network_matrix(folder / "multimodal" / "matrix.npz")
    for name in ("nodes", "edges"):
        assert (folder / "multimodal" / f"{name}.geojson").exists()
        assert (folder / "multimodal" / f"{name}.shp").exists()
        assert f"toy.gpkg::multimodal_{name}" in manifest["files"]
    graph = read_graph(folder / "multimodal" / "graph.json")
    assert graph.number_of_nodes() == matrix.n_nodes
    assert graph.number_of_edges() == matrix.n_edges
    assert graph.nodes["bus/bus_a:1:A1"]["layer"] == "bus"
    assert "multimodal/matrix.npz" in manifest["files"]
    # Shapefile names fit in ten characters: every scenario column is there.
    import geopandas as gpd

    edges = gpd.read_file(folder / "multimodal" / "edges.shp")
    assert set(SCENARIOS) <= set(edges.columns)


def test_options_reach_the_manifest_and_the_matrix(tmp_path):
    from multimodalpy._matrix import read_network_matrix

    folder = tmp_path / "out"
    manifest, _ = build(
        folder,
        formats="matrix",
        multimodal=True,
        parking_seconds={"driving": 120},
        max_access_m=700,
    )
    entry = manifest["multimodal"]
    assert entry["written"] is True
    assert entry["parking_seconds"] == {"driving": 120.0, "bike": 60.0}
    assert entry["stops_without_access"] == []  # B4 is 688 m away
    matrix = read_network_matrix(folder / "multimodal" / "matrix.npz")
    assert matrix.meta["parking_seconds"]["driving"] == 120.0
    assert matrix.meta["gtfs_service_date"] == OPTIONS["gtfs_service_date"]
    edges = _matrix_edges(matrix)
    assert edges[("driving", "1000", "walking", "1000")]["weights"]["tts_m"] == 120.0
    assert ("walking", "1013", "bus", "bus_b:1:B4") in edges


def test_download_network_checks_the_options_before_downloading(monkeypatch, tmp_path):
    from multimodalpy import network

    def no_area(*args, **kwargs):
        raise AssertionError("the study area was looked up")

    monkeypatch.setattr(network, "find_area", no_area)
    common = {"output_dir": tmp_path / "out", "multimodal": True, "api_key": "k"}
    with pytest.raises(ValueError, match="walking"):
        network.download_network(
            "Toy", modes=["driving", "bus"], gtfs_service_date="2026-11-25", **common
        )
    with pytest.raises(ValueError, match="bus or train"):
        network.download_network(
            "Toy", modes=["walking"], gtfs_service_date="2026-11-25", **common
        )
    with pytest.raises(ValueError, match="gtfs_service_date"):
        network.download_network("Toy", modes=["walking", "bus"], **common)
    with pytest.raises(ValueError, match="not a vehicle"):
        network.download_network(
            "Toy",
            modes=["walking", "bus"],
            gtfs_service_date="2026-11-25",
            parking_seconds={"bus": 10},
            **common,
        )
    assert not (tmp_path / "out").exists()


# ---------------------------------------------------------------------------
# Command line
# ---------------------------------------------------------------------------
def test_command_line_forwards_the_multimodal_options(monkeypatch):
    from multimodalpy import _cli, network

    captured: dict = {}
    monkeypatch.setattr(
        network, "download_network", lambda **kwargs: captured.update(kwargs) or {}
    )
    _cli.main(
        [
            "--area", "Valencia",
            "--modes", "walking", "bus",
            "--gtfs-service-date", "2026-11-25",
            "--multimodal",
            "--parking-seconds", "driving=420",
            "--parking-seconds", "bike=30.5",
            "--max-access-m", "300",
        ]
    )  # fmt: skip
    assert captured["multimodal"] is True
    assert captured["parking_seconds"] == {"driving": 420.0, "bike": 30.5}
    assert captured["max_access_m"] == 300.0

    captured.clear()
    _cli.main(["--area", "Valencia"])
    assert captured["multimodal"] is False
    assert captured["parking_seconds"] is None
    assert captured["max_access_m"] == 500.0


@pytest.mark.parametrize(
    "arguments",
    [
        ["--multimodal", "--parking-seconds", "driving"],
        ["--multimodal", "--parking-seconds", "driving=-3"],
        ["--parking-seconds", "driving=60"],  # without --multimodal
    ],
)
def test_command_line_refuses_wrong_parking_times(monkeypatch, arguments):
    from multimodalpy import _cli, network

    monkeypatch.setattr(network, "download_network", lambda **kwargs: {})
    with pytest.raises(SystemExit):
        _cli.main(["--area", "Valencia", *arguments])


def test_multimodalpy_build_multimodal(monkeypatch, tmp_path, capsys):
    from multimodalpy import _cli, network

    monkeypatch.setattr(network, "find_area", lambda *args, **kwargs: _area())
    folder = tmp_path / "out"
    arguments = ["build", "--area", "Toy", "--output-dir", str(folder)]
    for mode in STREET_LAYERS:
        arguments += ["--osm-network", f"{mode}={DATA / 'osm' / f'{mode}.geojson'}"]
    for name in DATASETS:
        arguments += ["--gtfs-feed", f"{name}={DATA / 'gtfs' / name}"]
    arguments += [
        "--gtfs-service-date", "2026-11-25",
        "--gtfs-hour-range", "6", "10",
        "--gtfs-peak-period", "morning=7-9",
        "--multimodal",
    ]  # fmt: skip
    with pytest.warns(UserWarning, match="access"):
        _cli.main(arguments)
    printed = capsys.readouterr().out
    assert "multimodal: multimodal/ (walking 9, bus 14, train 3" in printed
    assert "1 stop(s) without walking access" in printed
    assert (folder / "multimodal" / "matrix.npz").exists()

"""Street networks from Geofabrik or a PBF file (``download_osm``).

The networks built from a PBF file must be the ones the Overpass path
builds from the same streets: the fake Overpass server of
``test_osm_shared_query`` and the PBF files of ``test_pbf`` hold the same
hand-labelled ways. Geofabrik is never reached: choosing and downloading
its extracts are fakes that hand over a PBF written by the test.
"""

from __future__ import annotations

import pandas as pd
import pytest
from shapely.geometry import MultiPolygon, box

from multimodalpy import _osm, _pbf
from multimodalpy._overpass import OSMDownloadError
from multimodalpy._pbf import PBFSourceError
from test_osm_shared_query import (
    AREA,
    MODES,
    WAYS,
    _boundary,
    _graph_contents,
    fake_overpass_server,
)
from test_pbf import TIMESTAMP, write_pbf

EXTRACT = _pbf.OSMExtract(
    id="valencia",
    name="Valencia",
    url="https://download.geofabrik.de/europe/spain/valencia-latest.osm.pbf",
    bytes=141532296,
)
TWO_PARTS = MultiPolygon(
    [box(-0.41, 39.46, -0.399, 39.48), box(-0.396, 39.46, -0.39, 39.48)]
)


@pytest.fixture
def server(monkeypatch):
    """The fake Overpass server of ``test_osm_shared_query``."""
    return fake_overpass_server(monkeypatch)


@pytest.fixture
def geofabrik(monkeypatch, tmp_path):
    """Fake Geofabrik: one extract, a PBF of ``WAYS`` (``state['ways']``)."""
    state: dict = {"areas": [], "downloads": [], "ways": WAYS, "fail": None}

    def find(area, **kwargs):
        state["areas"].append(area)
        if state["fail"]:
            raise state["fail"]
        return [EXTRACT]

    def download(extract, **kwargs):
        state["downloads"].append(extract)
        path = tmp_path / "cache" / "valencia-latest.osm.pbf"
        path.parent.mkdir(exist_ok=True)
        return write_pbf(path, ways=state["ways"], node_tags=False)

    monkeypatch.setattr(_pbf, "find_geofabrik_extracts", find)
    monkeypatch.setattr(_pbf, "download_extract", download)
    return state


@pytest.mark.parametrize(
    "geometry", [AREA, TWO_PARTS], ids=["one polygon", "two parts"]
)
def test_geofabrik_gives_the_networks_overpass_gives(server, geofabrik, geometry):
    labels = list(MODES.values())
    overpass = _osm.download_osm(
        _boundary(geometry), modes=labels, osm_source="overpass"
    )
    pbf = _osm.download_osm(_boundary(geometry), modes=labels, osm_source="geofabrik")
    assert len(server["queries"]) == 1  # only the Overpass run asked the server
    for label in labels:
        assert _graph_contents(pbf[label]["graph"]) == _graph_contents(
            overpass[label]["graph"]
        )
        for layer in ("nodes", "edges"):
            pd.testing.assert_frame_equal(pbf[label][layer], overpass[label][layer])
        assert pbf[label]["unconnected_parts"] == overpass[label]["unconnected_parts"]


def test_each_network_gets_the_ways_of_its_mode(geofabrik):
    results = _osm.download_osm(
        _boundary(), modes=list(MODES.values()), osm_source="geofabrik"
    )
    for network_type, label in MODES.items():
        expected = {way_id for way_id, _, _, types in WAYS if network_type in types}
        osmids = set()
        for _, _, data in results[label]["graph"].edges(data=True):
            ids = data["osmid"]
            osmids |= set(ids) if isinstance(ids, list) else {ids}
        assert osmids == expected


def test_the_extract_is_chosen_for_the_area_osmnx_downloads(geofabrik):
    info: dict = {}
    _osm.download_osm(
        _boundary(), modes=["walking"], osm_source="geofabrik", source_info=info
    )
    (area,) = geofabrik["areas"]
    # The study area plus osmnx's 500 m (about 0.0045 degrees of latitude).
    assert area.contains(AREA)
    assert area.bounds[1] == pytest.approx(AREA.bounds[1] - 0.0045, abs=3e-4)
    assert geofabrik["downloads"] == [EXTRACT]
    assert info == {
        "osm_source": "geofabrik",
        "osm_extracts": [EXTRACT.as_dict()],
        "osm_data_date": TIMESTAMP,
    }


def test_the_cropped_file_can_be_kept(geofabrik, tmp_path):
    kept = tmp_path / "out" / "osm_pbf" / "Test.osm.pbf"
    _osm.download_osm(
        _boundary(), modes=["walking"], osm_source="geofabrik", pbf_output=kept
    )
    answer = _pbf.read_pbf_answer(kept)
    assert {e["id"] for e in answer["elements"] if e["type"] == "way"} == {
        way_id for way_id, *_ in WAYS
    }


def test_a_local_pbf_file_is_read_instead_of_any_download(server, tmp_path):
    path = write_pbf(tmp_path / "mine.osm.pbf", node_tags=False)
    info: dict = {}
    results = _osm.download_osm(
        _boundary(), modes=["walking", "driving"], osm_pbf=path, source_info=info
    )
    assert set(results) == {"walking", "driving"}
    assert server["queries"] == []
    assert info == {
        "osm_source": "pbf",
        "osm_pbf": str(path),
        "osm_data_date": TIMESTAMP,
    }


def test_a_missing_pbf_file_fails_before_anything(server, tmp_path):
    with pytest.raises(FileNotFoundError, match="missing.osm.pbf"):
        _osm.download_osm(
            _boundary(), modes=["walking"], osm_pbf=tmp_path / "missing.osm.pbf"
        )
    assert server["queries"] == []


def test_an_unknown_source_fails_before_anything():
    with pytest.raises(ValueError, match="osm_source"):
        _osm.download_osm(_boundary(), modes=["walking"], osm_source="bbbike")


def test_the_overpass_source_records_its_server(server):
    info: dict = {}
    _osm.download_osm(
        _boundary(), modes=["walking"], osm_source="overpass", source_info=info
    )
    assert info == {"osm_source": "overpass", "overpass_server": "overpass-api.de"}


def test_geofabrik_failing_fails_every_mode(geofabrik):
    geofabrik["fail"] = PBFSourceError("the server did not answer", transient=True)
    failures: dict = {}
    results = _osm.download_osm(
        _boundary(),
        modes=["walking", "bike"],
        osm_source="geofabrik",
        failures=failures,
    )
    assert results == {}
    assert list(failures) == ["walking", "bike"]
    error = failures["walking"]
    assert error is failures["bike"]
    assert error.server == "download.geofabrik.de"
    assert error.transient
    assert "walking and bike networks" in str(error)
    assert "osm_source='overpass'" in str(error)

    with pytest.raises(OSMDownloadError, match="did not answer"):
        _osm.download_osm(_boundary(), modes=["walking"], osm_source="geofabrik")


def test_a_mode_without_streets_in_the_file_fails_alone(geofabrik):
    geofabrik["ways"] = [way for way in WAYS if way[3] == {"walk"}]
    failures: dict = {}
    results = _osm.download_osm(
        _boundary(),
        modes=["walking", "driving"],
        osm_source="geofabrik",
        failures=failures,
    )
    assert list(results) == ["walking"]
    assert list(failures) == ["driving"]
    error = failures["driving"]
    assert error.server == "download.geofabrik.de"
    assert not error.transient
    assert "driving network" in str(error)


# ---------------------------------------------------------------------------
# download_network and build_network
# ---------------------------------------------------------------------------
@pytest.fixture
def study_area(monkeypatch):
    """Make every area name the toy study area (``AREA``)."""
    from multimodalpy import network

    monkeypatch.setattr(network, "find_area", lambda *args, **kwargs: _boundary())


def test_download_network_records_and_keeps_the_geofabrik_data(
    geofabrik, study_area, tmp_path
):
    from multimodalpy import network

    manifest = network.download_network(
        "Test",
        modes=["walking", "driving"],
        output_dir=tmp_path / "out",
        osm_source="geofabrik",
        keep_osm_pbf=True,
    )
    assert manifest["osm_source"] == "geofabrik"
    assert manifest["osm_extracts"] == [EXTRACT.as_dict()]
    assert manifest["osm_data_date"] == TIMESTAMP
    assert manifest["osm_pbf_file"] == "osm_pbf/test.osm.pbf"
    assert (tmp_path / "out" / "osm_pbf" / "test.osm.pbf").exists()
    assert (tmp_path / "out" / "walking" / "edges.geojson").exists()
    assert (tmp_path / "out" / "driving" / "edges.geojson").exists()


def test_download_network_keeps_no_pbf_by_default(geofabrik, study_area, tmp_path):
    from multimodalpy import network

    manifest = network.download_network(
        "Test", modes=["walking"], output_dir=tmp_path, osm_source="geofabrik"
    )
    assert "osm_pbf_file" not in manifest
    assert not (tmp_path / "osm_pbf").exists()


def test_download_network_records_the_overpass_server(server, study_area, tmp_path):
    from multimodalpy import network

    manifest = network.download_network(
        "Test", modes=["walking"], output_dir=tmp_path, osm_source="overpass"
    )
    assert manifest["osm_source"] == "overpass"
    assert manifest["overpass_server"] == "overpass-api.de"
    assert "osm_extracts" not in manifest


@pytest.mark.parametrize(
    ("options", "message"),
    [
        ({"osm_source": "bbbike"}, "osm_source"),
        ({"osm_source": "overpass", "keep_osm_pbf": True}, "keep_osm_pbf"),
    ],
)
def test_download_network_refuses_wrong_osm_options_first(
    monkeypatch, tmp_path, options, message
):
    from multimodalpy import network

    monkeypatch.setattr(network, "find_area", lambda *a, **k: pytest.fail())
    with pytest.raises(ValueError, match=message):
        network.download_network(
            "Test", modes=["walking"], output_dir=tmp_path / "out", **options
        )
    assert not (tmp_path / "out").exists()


def test_build_network_builds_the_networks_of_a_pbf_file(study_area, tmp_path):
    from multimodalpy import network

    path = write_pbf(tmp_path / "region.osm.pbf")
    manifest = network.build_network(
        osm_pbf=path,
        pbf_modes=["walking", "coche"],
        area_name="Test",
        output_dir=tmp_path / "out",
        formats=["geojson", "matrix"],
    )
    assert manifest["built_with"] == "build_network"
    assert manifest["osm_modes"] == ["walking", "driving"]
    assert manifest["osm_networks"] == {"walking": str(path), "driving": str(path)}
    assert manifest["osm_source"] == "pbf"
    assert manifest["osm_pbf"] == str(path)
    assert manifest["osm_data_date"] == TIMESTAMP
    for mode in ("walking", "driving"):
        assert (tmp_path / "out" / mode / "edges.geojson").exists()
        assert (tmp_path / "out" / mode / "matrix.npz").exists()


def test_build_network_gives_the_networks_a_download_gives(
    geofabrik, study_area, tmp_path
):
    import geopandas as gpd

    from multimodalpy import network

    network.download_network(
        "Test",
        modes=["bike"],
        output_dir=tmp_path / "download",
        osm_source="geofabrik",
        keep_osm_pbf=True,
    )
    network.build_network(
        osm_pbf=tmp_path / "download" / "osm_pbf" / "test.osm.pbf",
        pbf_modes=["bike"],
        area_name="Test",
        output_dir=tmp_path / "build",
    )
    for layer in ("nodes", "edges"):
        downloaded = gpd.read_file(tmp_path / "download" / "bike" / f"{layer}.geojson")
        built = gpd.read_file(tmp_path / "build" / "bike" / f"{layer}.geojson")
        pd.testing.assert_frame_equal(built, downloaded)


def test_own_networks_win_over_the_pbf_file(study_area, tmp_path):
    from multimodalpy import network

    path = write_pbf(tmp_path / "region.osm.pbf")
    network.build_network(osm_pbf=path, area_name="Test", output_dir=tmp_path / "first")
    manifest = network.build_network(
        {"walking": tmp_path / "first" / "walking"},
        osm_pbf=path,
        pbf_modes=["walking", "bike"],
        area_name="Test",
        output_dir=tmp_path / "second",
    )
    assert manifest["osm_networks"] == {
        "bike": str(path),
        "walking": str(tmp_path / "first" / "walking"),
    }


def test_build_network_checks_the_pbf_options_first(monkeypatch, tmp_path):
    from multimodalpy import network

    monkeypatch.setattr(network, "find_area", lambda *a, **k: pytest.fail())
    with pytest.raises(FileNotFoundError, match="missing.osm.pbf"):
        network.build_network(
            osm_pbf=tmp_path / "missing.osm.pbf", area_name="Test", output_dir=tmp_path
        )
    path = write_pbf(tmp_path / "region.osm.pbf")
    with pytest.raises(ValueError, match="Unknown OSM mode"):
        network.build_network(
            osm_pbf=path, pbf_modes=["bus"], area_name="Test", output_dir=tmp_path
        )


# ---------------------------------------------------------------------------
# Command line
# ---------------------------------------------------------------------------
def test_cli_passes_the_osm_source(monkeypatch):
    from multimodalpy import _cli, network

    called: list = []
    monkeypatch.setattr(
        network, "download_network", lambda **kwargs: called.append(kwargs) or {}
    )
    _cli.main(["--area", "Valencia", "--osm-source", "geofabrik", "--keep-osm-pbf"])
    assert called[0]["osm_source"] == "geofabrik"
    assert called[0]["keep_osm_pbf"] is True
    _cli.main(["--area", "Valencia", "--osm-source", "overpass"])
    assert called[1]["osm_source"] == "overpass"
    assert called[1]["keep_osm_pbf"] is False


def test_cli_build_passes_the_pbf_file(monkeypatch):
    from multimodalpy import _cli, network

    received: dict = {}

    def fake_build(osm_networks, gtfs_feeds, **kwargs):
        received.update(kwargs)
        return {}

    monkeypatch.setattr(network, "build_network", fake_build)
    _cli.main(
        ["build", "--area", "Valencia", "--osm-pbf", "spain.osm.pbf",
         "--pbf-modes", "walking", "driving", "--no-connect-parts"]
    )  # fmt: skip
    assert received["osm_pbf"] == "spain.osm.pbf"
    assert received["pbf_modes"] == ["walking", "driving"]
    assert received["connect_parts"] is False


@pytest.mark.parametrize(
    ("manifest", "line"),
    [
        (
            {
                "osm_source": "geofabrik",
                "osm_extracts": [EXTRACT.as_dict()],
                "osm_data_date": TIMESTAMP,
            },
            "  streets from: Geofabrik (valencia), data of 2026-11-29",
        ),
        (
            {"osm_source": "pbf", "osm_pbf": "/data/spain.osm.pbf"},
            "  streets from: spain.osm.pbf",
        ),
        (
            {"osm_source": "overpass", "overpass_server": "overpass-api.de"},
            "  streets from: Overpass (overpass-api.de)",
        ),
    ],
)
def test_the_summary_says_where_the_streets_came_from(manifest, line):
    from multimodalpy import _cli

    text = _cli.summary({"output_dir": "out", "osm_modes": ["walking"], **manifest})
    assert line in text.splitlines()


def test_geofabrik_is_the_default_source(geofabrik, study_area, monkeypatch, tmp_path):
    from multimodalpy import _cli, network

    info: dict = {}
    _osm.download_osm(_boundary(), modes=["walking"], source_info=info)
    assert info["osm_source"] == "geofabrik"
    manifest = network.download_network("Test", output_dir=tmp_path)
    assert manifest["osm_source"] == "geofabrik"
    assert len(geofabrik["downloads"]) == 2

    called: list = []
    monkeypatch.setattr(
        network, "download_network", lambda **kwargs: called.append(kwargs) or {}
    )
    _cli.main(["--area", "Valencia"])
    assert called[0]["osm_source"] == "geofabrik"

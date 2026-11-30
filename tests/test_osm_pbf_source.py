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

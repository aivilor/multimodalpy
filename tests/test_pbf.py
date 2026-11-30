"""OpenStreetMap data from PBF files (``_pbf``): reading, cropping, extracts.

The PBF files are written in each test with osmium, from the hand-labelled
streets of ``test_osm_shared_query`` (``WAYS``), plus a building and a node
no street uses. Geofabrik is never reached: its index (``pyrosm``'s
``find_extracts``) and downloads are fakes.
"""

from __future__ import annotations

from pathlib import Path

import geopandas as gpd
import osmium
import pytest
from shapely.geometry import box

from multimodalpy import _osm, _pbf
from multimodalpy._pbf import PBFSourceError
from test_osm_shared_query import MODES, NODES, WAYS

# The real functions: conftest replaces them so that no test reaches Geofabrik.
find_geofabrik_extracts = _pbf.find_geofabrik_extracts
download_extract = _pbf.download_extract

TIMESTAMP = "2026-11-29T21:21:33Z"
BUILDING_WAY = 900
LONELY_NODE = 999


def write_pbf(
    path: Path,
    *,
    ways=WAYS,
    nodes=NODES,
    timestamp: str | None = TIMESTAMP,
    extras: bool = True,
    node_tags: bool = True,
) -> Path:
    """Write ``ways`` (``WAYS`` rows) and ``nodes`` (``{id: (lat, lon)}``) as PBF.

    With ``extras``, also a building (a way without ``highway``) and a node
    no way uses. With ``node_tags``, node 100 is a traffic light. Sorted by
    type and id, as Geofabrik's.
    """
    header = osmium.io.Header()
    if timestamp:
        header.set("osmosis_replication_timestamp", timestamp)
    all_nodes = dict(nodes)
    if extras:
        all_nodes[LONELY_NODE] = (39.470, -0.400)
    path.unlink(missing_ok=True)  # osmium won't overwrite it
    with osmium.SimpleWriter(str(path), header=header) as writer:
        for node_id in sorted(all_nodes):
            lat, lon = all_nodes[node_id]
            signals = node_tags and node_id == 100
            tags = {"highway": "traffic_signals"} if signals else {}
            writer.add_node(
                osmium.osm.mutable.Node(id=node_id, location=(lon, lat), tags=tags)
            )
        rows = [(way_id, list(refs), dict(tags)) for way_id, refs, tags, _ in ways]
        if extras:
            rows.append((BUILDING_WAY, [100, 101, 111, 100], {"building": "yes"}))
        for way_id, refs, tags in sorted(rows):
            writer.add_way(osmium.osm.mutable.Way(id=way_id, nodes=refs, tags=tags))
    return path


@pytest.fixture
def pbf_file(tmp_path) -> Path:
    return write_pbf(tmp_path / "streets.osm.pbf")


def _ids(answer: dict, kind: str) -> set[int]:
    return {e["id"] for e in answer["elements"] if e["type"] == kind}


# ---------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------
def test_every_street_and_its_nodes_are_read(pbf_file):
    answer = _pbf.read_pbf_answer(pbf_file)
    assert _ids(answer, "way") == {way_id for way_id, *_ in WAYS}
    assert _ids(answer, "node") == set(NODES)  # not the lonely node
    ways = {e["id"]: e for e in answer["elements"] if e["type"] == "way"}
    for way_id, refs, tags, _ in WAYS:
        assert ways[way_id]["nodes"] == list(refs)
        assert ways[way_id]["tags"] == tags
    nodes = {e["id"]: e for e in answer["elements"] if e["type"] == "node"}
    assert nodes[100]["tags"] == {"highway": "traffic_signals"}
    assert "tags" not in nodes[101]
    assert (nodes[101]["lat"], nodes[101]["lon"]) == pytest.approx(NODES[101])
    # Overpass puts the nodes first.
    kinds = [e["type"] for e in answer["elements"]]
    assert kinds == sorted(kinds, key=lambda kind: kind != "node")


def test_each_network_filter_keeps_the_ways_of_its_mode(pbf_file):
    from osmnx import _overpass as ox_overpass

    answer = _pbf.read_pbf_answer(pbf_file)
    for network_type in MODES:
        clauses = _osm._parse_way_filter(ox_overpass._get_network_filter(network_type))
        kept = _osm._keep_ways(answer, clauses)
        expected = {way_id for way_id, _, _, types in WAYS if network_type in types}
        assert _ids(kept, "way") == expected


def test_an_unreadable_file_is_a_clear_error(tmp_path):
    bad = tmp_path / "bad.osm.pbf"
    bad.write_bytes(b"not a pbf")
    with pytest.raises(PBFSourceError, match="bad.osm.pbf"):
        _pbf.read_pbf_answer(bad)


def test_the_data_date_comes_from_the_header(tmp_path):
    assert _pbf.pbf_timestamp(write_pbf(tmp_path / "a.osm.pbf")) == TIMESTAMP
    assert _pbf.pbf_timestamp(write_pbf(tmp_path / "b.osm.pbf", timestamp=None)) is None
    assert _pbf.pbf_timestamp(tmp_path / "missing.osm.pbf") is None


# ---------------------------------------------------------------------------
# Cropping
# ---------------------------------------------------------------------------
def test_crop_keeps_whole_ways_with_a_node_inside(pbf_file, tmp_path):
    # Around the first row of nodes only (lat 39.464).
    area = box(-0.41, 39.462, -0.39, 39.466)
    out = _pbf.crop_pbf([pbf_file], area, tmp_path / "crop" / "area.osm.pbf")
    assert out.exists()
    answer = _pbf.read_pbf_answer(out)
    row0 = {n for n, (lat, _) in NODES.items() if lat < 39.466}
    expected = {way_id for way_id, refs, _, _ in WAYS if row0 & set(refs)}
    assert _ids(answer, "way") == expected
    # Whole ways: every node of a kept way, also those outside the area.
    ways = [e for e in answer["elements"] if e["type"] == "way"]
    assert _ids(answer, "node") == {n for way in ways for n in way["nodes"]}
    assert _ids(answer, "node") - row0  # some lie outside


def test_overlapping_files_are_joined_once(tmp_path):
    first = write_pbf(tmp_path / "a.osm.pbf", ways=WAYS[:8])
    second = write_pbf(tmp_path / "b.osm.pbf", ways=WAYS[5:])
    out = _pbf.crop_pbf(
        [first, second], box(-0.5, 39.4, -0.3, 39.6), tmp_path / "c.pbf"
    )
    answer = _pbf.read_pbf_answer(out)
    ways = [e["id"] for e in answer["elements"] if e["type"] == "way"]
    assert sorted(ways) == [way_id for way_id, *_ in WAYS]


def test_a_crop_that_fails_names_the_file(tmp_path):
    bad = tmp_path / "bad.osm.pbf"
    bad.write_bytes(b"not a pbf")
    with pytest.raises(PBFSourceError, match="bad.osm.pbf"):
        _pbf.crop_pbf([bad], box(0, 0, 1, 1), tmp_path / "out.osm.pbf")


# ---------------------------------------------------------------------------
# Choosing the Geofabrik extracts
# ---------------------------------------------------------------------------
# A country (0..10) holding two regions that meet at x=5.
COUNTRY = ("country", box(0, 0, 10, 10), 1000)
WEST = ("west", box(0, 0, 5.2, 10), 200)
EAST = ("east", box(4.8, 0, 10, 10), 300)


def _index(rows, area, *, provider="Geofabrik", others=()):
    """pyrosm's find_extracts table for ``rows`` ``(id, geometry, bytes)``."""
    records = [
        {
            "provider": provider,
            "id": extract_id,
            "name": extract_id.title(),
            "url": f"https://download.geofabrik.de/{extract_id}-latest.osm.pbf",
            "bytes": size,
            "contains": geometry.covers(area),
            "geometry": geometry,
        }
        for extract_id, geometry, size in rows
    ]
    records += [{**record, "provider": "Movisda"} for record in others]
    columns = ["provider", "id", "name", "url", "bytes", "contains", "geometry"]
    return gpd.GeoDataFrame(records, columns=columns, geometry="geometry", crs=4326)


@pytest.fixture
def index(monkeypatch):
    """Fake pyrosm.find_extracts: answers with ``index['rows']``."""
    import pyrosm

    state: dict = {"rows": [COUNTRY, WEST, EAST], "calls": [], "fail": None}

    def find_extracts(area, **kwargs):
        state["calls"].append(kwargs)
        if state["fail"]:
            raise state["fail"]
        return _index(state["rows"], area)

    monkeypatch.setattr(pyrosm, "find_extracts", find_extracts)
    return state


def _chosen(area, tmp_path):
    return [e.id for e in find_geofabrik_extracts(area, cache_dir=tmp_path)]


def test_the_smallest_extract_holding_the_area_is_chosen(index, tmp_path):
    assert _chosen(box(1, 1, 2, 2), tmp_path) == ["west"]
    assert _chosen(box(8, 1, 9, 2), tmp_path) == ["east"]
    (call,) = index["calls"][:1]
    assert call["directory"] == str(tmp_path)
    assert call["tolerance"] == _pbf.COVER_TOLERANCE
    assert call["headers"]["User-Agent"].startswith("multimodalpy/")


def test_an_area_at_a_border_takes_both_regions_when_cheaper(index, tmp_path):
    # Across x=5 but not inside the 4.8-5.2 overlap.
    assert _chosen(box(4, 1, 6, 2), tmp_path) == ["west", "east"]


def test_the_country_wins_when_the_regions_cost_more(index, tmp_path):
    index["rows"] = [("country", box(0, 0, 10, 10), 400), WEST, EAST]
    assert _chosen(box(4, 1, 6, 2), tmp_path) == ["country"]


def test_extracts_of_other_providers_are_not_used(monkeypatch, tmp_path):
    import pyrosm

    def find_extracts(area, **kwargs):
        movisda = {
            "id": "tile",
            "name": "Tile",
            "url": "https://osm.download.movisda.io/tile.osm.pbf",
            "bytes": 1,
            "contains": True,
            "geometry": box(0, 0, 10, 10),
        }
        return _index([WEST], area, others=[movisda])

    monkeypatch.setattr(pyrosm, "find_extracts", find_extracts)
    (extract,) = find_geofabrik_extracts(box(1, 1, 2, 2), cache_dir=tmp_path)
    assert extract.id == "west"
    assert extract.as_dict() == {
        "id": "west",
        "name": "West",
        "url": "https://download.geofabrik.de/west-latest.osm.pbf",
        "bytes": 200,
    }


def test_an_area_outside_every_extract_is_a_clear_error(index, tmp_path):
    index["rows"] = [WEST]
    with pytest.raises(PBFSourceError, match="do not cover"):
        find_geofabrik_extracts(box(4, 1, 7, 2), cache_dir=tmp_path)
    index["rows"] = []
    with pytest.raises(PBFSourceError, match="No Geofabrik extract"):
        find_geofabrik_extracts(box(20, 20, 21, 21), cache_dir=tmp_path)


def test_an_unreachable_index_is_a_temporary_error(index, tmp_path):
    index["fail"] = OSError("no connection")
    with pytest.raises(PBFSourceError, match="no connection") as caught:
        find_geofabrik_extracts(box(1, 1, 2, 2), cache_dir=tmp_path)
    assert caught.value.transient


# ---------------------------------------------------------------------------
# Downloading
# ---------------------------------------------------------------------------
EXTRACT = _pbf.OSMExtract(
    id="valencia",
    name="Valencia",
    url="https://download.geofabrik.de/europe/spain/valencia-latest.osm.pbf",
    bytes=141532296,
)


def test_an_extract_is_downloaded_into_the_cache_only_if_newer(monkeypatch, tmp_path):
    from pyrosm.utils import download as pyrosm_download

    seen = {}

    def download(url, filename, update, target_dir, **kwargs):
        seen.update(url=url, filename=filename, update=update, target_dir=target_dir)
        seen.update(kwargs)
        return str(Path(target_dir) / filename)

    monkeypatch.setattr(pyrosm_download, "download", download)
    path = download_extract(EXTRACT, cache_dir=tmp_path / "cache")
    assert path == tmp_path / "cache" / "valencia-latest.osm.pbf"
    assert seen["url"] == EXTRACT.url
    assert seen["update"] is True  # asks whether it changed
    assert seen["headers"]["User-Agent"].startswith("multimodalpy/")
    assert (tmp_path / "cache").is_dir()


@pytest.mark.parametrize(
    ("error_name", "transient"),
    [("DownloadError", True), ("RequestRefusedError", False)],
)
def test_a_failed_download_is_a_clear_error(
    monkeypatch, tmp_path, error_name, transient
):
    from pyrosm.utils import download as pyrosm_download

    error = type(error_name, (Exception,), {})

    def download(*args, **kwargs):
        raise error("3 downloads in 24 hours")

    monkeypatch.setattr(pyrosm_download, "download", download)
    with pytest.raises(PBFSourceError, match="valencia") as caught:
        download_extract(EXTRACT, cache_dir=tmp_path)
    assert caught.value.transient is transient


def test_the_cache_is_shared_by_every_call():
    assert _pbf.geofabrik_cache_dir().name == "geofabrik"
    assert _pbf.geofabrik_cache_dir().parent.name == "multimodalpy"

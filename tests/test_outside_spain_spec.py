"""Specification: study areas outside Spain (#119).

A polygon of your own anywhere in the world is a study area: its streets
come from Geofabrik (or Overpass, or an OSM file), and its bus and train
networks from ``gtfs_feeds``, since the NAP only has Spain's. The packaged
municipal boundaries are replaced by a synthetic file with one Valencian
municipality, and Geofabrik and the GTFS download by fakes: nothing is
downloaded.

Tests for what is not written yet are marked ``xfail(strict=True)``; the
commit that makes them pass removes the mark.
"""

from __future__ import annotations

import warnings

import geopandas as gpd
import pytest
from shapely.geometry import box

from multimodalpy import _boundaries, _pbf, area, network
from test_osm_shared_query import NODES
from test_pbf import write_pbf

OUTSIDE = pytest.mark.xfail(strict=True, reason="#119: study areas outside Spain")

# The test streets moved from Valencia to Lisbon.
LISBON_NODES = {
    node: (round(lat - 0.75, 7), round(lon - 8.75, 7))
    for node, (lat, lon) in NODES.items()
}
LISBON = box(-9.17, 38.70, -9.13, 38.74)
BOGOTA = box(-74.12, 4.60, -74.05, 4.66)
# Valencia (EPSG:25830): the only municipality of the synthetic file.
VALENCIA = box(720_000, 4_370_000, 730_000, 4_380_000)


@pytest.fixture(autouse=True)
def packaged(tmp_path, monkeypatch):
    """The packaged municipal boundaries: one Valencian municipality."""
    gdf = gpd.GeoDataFrame(
        {
            "NAMEUNIT": ["València"],
            "NATCODE": ["34104646250"],
            "NATLEVNAME": ["Municipio"],
        },
        geometry=[VALENCIA],
        crs="EPSG:25830",
    ).to_crs("EPSG:4258")
    path = tmp_path / "packaged.shp"
    gdf.to_file(path)
    monkeypatch.setattr(_boundaries, "_default_boundaries_path", lambda: path)
    return path


def _polygon_file(tmp_path, geometry, name, crs="EPSG:4326"):
    path = tmp_path / f"{name}.geojson"
    gpd.GeoDataFrame({"name": [name]}, geometry=[geometry], crs=crs).to_file(path)
    return path


@pytest.fixture
def lisbon_streets(monkeypatch, tmp_path):
    """Fake Geofabrik with the test streets in Lisbon; returns their PBF file."""
    path = write_pbf(tmp_path / "portugal-latest.osm.pbf", nodes=LISBON_NODES)
    extract = _pbf.OSMExtract(
        id="portugal",
        name="Portugal",
        url="https://download.geofabrik.de/europe/portugal-latest.osm.pbf",
        bytes=1,
    )
    monkeypatch.setattr(_pbf, "find_geofabrik_extracts", lambda area, **k: [extract])
    monkeypatch.setattr(_pbf, "download_extract", lambda extract, **k: path)
    return path


@pytest.fixture
def gtfs_calls(monkeypatch):
    """Fake GTFS download: records its keyword arguments, returns nothing."""
    calls: list[dict] = []

    def download_gtfs(area_name, boundary, zip_dir, **kwargs):
        calls.append(kwargs)
        return {}

    monkeypatch.setattr(network, "download_gtfs", download_gtfs)
    return calls


# ---------------------------------------------------------------------------
# The study area
# ---------------------------------------------------------------------------
@OUTSIDE
@pytest.mark.parametrize(
    ("geometry", "name"),
    [(LISBON, "lisboa"), (BOGOTA, "bogota")],
    ids=["Lisbon", "Bogota"],
)
def test_a_polygon_outside_spain_is_a_study_area(tmp_path, geometry, name):
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        found = area.find_area(boundaries_path=_polygon_file(tmp_path, geometry, name))
    row = found.iloc[0]
    assert row["area_name"] == name
    assert row["prov_codes"] == []
    assert row["prov_names"] == []
    assert row["mun_codes"] == []
    assert row["mun_names"] == []
    assert found.geometry.iloc[0].equals_exact(geometry, 1e-9)


@OUTSIDE
def test_a_polygon_barely_in_spain_has_no_province_and_says_so(tmp_path):
    # 2% of it in the Valencian municipality, the rest outside the file.
    study = box(729_800, 4_370_000, 739_800, 4_380_000)
    path = _polygon_file(tmp_path, study, "frontera", crs="EPSG:25830")
    with pytest.warns(UserWarning, match="gtfs_feeds"):
        row = area.find_area(boundaries_path=path).iloc[0]
    assert row["prov_codes"] == []


# ---------------------------------------------------------------------------
# Downloading and building
# ---------------------------------------------------------------------------
@OUTSIDE
def test_download_network_takes_only_your_feeds_outside_spain(
    tmp_path, monkeypatch, lisbon_streets, gtfs_calls
):
    monkeypatch.delenv("NAP_API_KEY")  # not needed: the NAP is not asked
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        manifest = network.download_network(
            boundaries_path=_polygon_file(tmp_path, LISBON, "lisboa"),
            modes=["walking", "bus"],
            gtfs_feeds={"carris": "https://example.org/carris_gtfs.zip"},
            output_dir=tmp_path / "out",
        )
    (call,) = gtfs_calls
    assert call["use_nap"] is False
    assert call["feeds"] == {"carris": "https://example.org/carris_gtfs.zip"}
    assert manifest["provinces"] == []
    assert manifest["municipalities"] == []
    assert manifest["osm_extracts"][0]["id"] == "portugal"
    assert (tmp_path / "out" / "walking" / "edges.geojson").exists()


@OUTSIDE
def test_bus_outside_spain_without_feeds_is_explained(
    tmp_path, lisbon_streets, gtfs_calls
):
    with pytest.warns(UserWarning, match="gtfs_feeds"):
        manifest = network.download_network(
            boundaries_path=_polygon_file(tmp_path, LISBON, "lisboa"),
            modes=["walking", "bus"],
            output_dir=tmp_path / "out",
        )
    assert gtfs_calls == []
    assert "gtfs_feeds" in manifest["gtfs_status"]
    assert (tmp_path / "out" / "walking" / "edges.geojson").exists()


@OUTSIDE
def test_build_network_outside_spain(tmp_path, lisbon_streets):
    manifest = network.build_network(
        osm_pbf=lisbon_streets,
        pbf_modes=["walking", "driving"],
        boundaries_path=_polygon_file(tmp_path, LISBON, "lisboa"),
        output_dir=tmp_path / "out",
        formats=["geojson", "matrix"],
    )
    assert manifest["provinces"] == []
    assert manifest["osm_modes"] == ["walking", "driving"]
    assert (tmp_path / "out" / "driving" / "matrix.npz").exists()

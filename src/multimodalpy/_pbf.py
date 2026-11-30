"""OpenStreetMap data from PBF files: Geofabrik extracts and local files.

Private module. What :func:`multimodalpy.download_network` uses for its street
networks by default (``osm_source="geofabrik"``) and
:func:`multimodalpy.build_network` for ``osm_pbf``:

1. :func:`find_geofabrik_extracts`: the smallest Geofabrik extract that
   contains the area (or, at a border, the fewest that cover it together),
   found with pyrosm, which knows Geofabrik's index of extracts.
2. :func:`download_extract`: download it into a cache shared by every call
   (pyrosm resumes a cut download, asks the server whether a file changed
   before downloading it again, and refuses a fourth full download of the
   same file in 24 hours).
3. :func:`crop_pbf`: crop it (or join and crop several) to the area, with
   pyrosm: a way with a node inside the area is kept whole.
4. :func:`read_pbf_answer`: read the ways with a ``highway`` tag and their
   nodes as an Overpass answer, so the networks are built from it exactly
   as from Overpass, with the same filters (see ``_osm._PbfDownload``).

Geofabrik regenerates its extracts every day; the date of the data is in the
file's header (:func:`pbf_timestamp`).
"""

from __future__ import annotations

import logging
import warnings
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

GEOFABRIK = "Geofabrik"
GEOFABRIK_HOST = "download.geofabrik.de"

#: Share of the area that may lie outside an extract that counts as holding
#: it (a strip of sea that a coastal boundary reaches past the extract):
#: pyrosm's default, 0.1 %.
COVER_TOLERANCE = 0.001


class PBFSourceError(RuntimeError):
    """OSM data could not be obtained from a PBF file or from Geofabrik.

    ``transient`` says whether trying again later may work (a failed
    download), as :class:`~multimodalpy.network.OSMDownloadError`'s.
    """

    def __init__(self, message: str, *, transient: bool = False) -> None:
        super().__init__(message)
        self.transient = transient


@dataclass(frozen=True)
class OSMExtract:
    """A Geofabrik extract to download.

    Its ``id`` (``valencia``), name, URL and download size in bytes
    (``None`` if unknown).
    """

    id: str
    name: str
    url: str
    bytes: int | None

    def as_dict(self) -> dict[str, Any]:
        """Return the extract as a dict, as the manifest lists it."""
        return {"id": self.id, "name": self.name, "url": self.url, "bytes": self.bytes}


def _headers() -> dict[str, str]:
    """Multimodalpy's User-Agent, sent with every request to Geofabrik."""
    from ._overpass import user_agent

    return {"User-Agent": user_agent()}


def geofabrik_cache_dir() -> Path:
    """Folder for the extracts downloaded and pyrosm's indexes, shared by every call."""
    import pooch

    return Path(pooch.os_cache("multimodalpy")) / "geofabrik"


# ---------------------------------------------------------------------------
# Choosing and downloading extracts
# ---------------------------------------------------------------------------
def find_geofabrik_extracts(
    area: Any, *, cache_dir: Path | None = None
) -> list[OSMExtract]:
    """Return the Geofabrik extracts to download for ``area`` (lon/lat polygon).

    The smallest single extract that contains the area, unless a few
    smaller ones cover it together for fewer bytes (an area at the border
    of two regions: both regions rather than the whole country). The
    cover is built greedily, each time with the extract that adds the most
    area per byte. Only Geofabrik's extracts are used: they are cut so
    that every way crossing their edge is whole.

    Raises
    ------
    PBFSourceError
        If Geofabrik's index can't be read, or its extracts don't cover the
        area.
    """
    import pyrosm

    folder = geofabrik_cache_dir() if cache_dir is None else Path(cache_dir)
    try:
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            table = pyrosm.find_extracts(
                area,
                directory=str(folder),
                headers=_headers(),
                progress=False,
                tolerance=COVER_TOLERANCE,
            )
    except Exception as exc:  # noqa: BLE001 - reported with the reason
        raise PBFSourceError(
            f"Could not read the list of Geofabrik extracts: {exc}", transient=True
        ) from exc
    for warning in caught:
        # Other providers' indexes, sizes read from pyrosm's copy: not ours.
        logger.info("pyrosm: %s", warning.message)
    table = table[table["provider"] == GEOFABRIK]
    if table.empty:
        raise PBFSourceError("No Geofabrik extract overlaps the study area.")
    return _choose_extracts(table, area)


def _choose_extracts(table: Any, area: Any) -> list[OSMExtract]:
    """Choose the extracts of ``table`` (pyrosm's columns) to download for ``area``."""
    import pandas as pd
    import shapely

    sizes = pd.to_numeric(table["bytes"], errors="coerce")
    table = table.assign(_size=sizes.fillna(float("inf"))).reset_index(drop=True)

    def extract(index: int) -> OSMExtract:
        row = table.loc[index]
        size = row["_size"]
        return OSMExtract(
            id=str(row["id"]),
            name=str(row["name"]),
            url=str(row["url"]),
            bytes=None if size == float("inf") else int(size),
        )

    holding = table[table["contains"].astype(bool)].sort_values("_size", kind="stable")
    single = None if holding.empty else int(holding.index[0])

    # The fewest that cover it, greedily, for an area at a border.
    target = _area_geometry(area)
    left = target
    cover: list[int] = []
    candidates = table
    while left.area > target.area * COVER_TOLERANCE and not candidates.empty:
        # Shares of the area: degrees are fine (no warning from geopandas).
        gain = pd.Series(
            shapely.area(shapely.intersection(candidates.geometry.values, left)),
            index=candidates.index,
        )
        useful = gain > target.area * 1e-9
        if not useful.any():
            break
        score = candidates["_size"][useful] / gain[useful]
        best = int(score.idxmin())
        cover.append(best)
        left = left.difference(table.geometry.values[best])
        candidates = candidates.drop(index=best)
    covered = left.area <= target.area * COVER_TOLERANCE

    if single is not None and (
        not covered
        or len(cover) == 1
        or table["_size"][single] <= table["_size"][cover].sum()
    ):
        return [extract(single)]
    if covered:
        return [extract(index) for index in cover]
    raise PBFSourceError(
        f"The Geofabrik extracts do not cover the study area: "
        f"{left.area / target.area:.1%} of it is left out."
    )


def _area_geometry(area: Any) -> Any:
    """``area`` as one geometry: a geometry, a GeoDataFrame or a GeoSeries."""
    geometry = getattr(area, "geometry", None)
    if geometry is not None and hasattr(geometry, "union_all"):
        return geometry.union_all()
    return area


def download_extract(extract: OSMExtract, *, cache_dir: Path | None = None) -> Path:
    """Download ``extract`` into the cache (or keep the copy there) and return it.

    The server is asked whether the file changed since the copy in the
    cache was downloaded, and only a changed file is downloaded again, so
    a region is downloaded at most once a day, whatever the study areas.

    Raises
    ------
    PBFSourceError
        If the download fails (pyrosm retries temporary failures first) or
        pyrosm refuses it (the same file downloaded three times in 24 h).
    """
    from pyrosm.utils.download import download

    folder = geofabrik_cache_dir() if cache_dir is None else Path(cache_dir)
    folder.mkdir(parents=True, exist_ok=True)
    filename = extract.url.rstrip("/").rsplit("/", 1)[-1]
    try:
        path = download(
            extract.url,
            filename,
            update=True,
            target_dir=str(folder),
            headers=_headers(),
            progress=False,
        )
    except Exception as exc:  # noqa: BLE001 - reported with the reason
        refused = type(exc).__name__ == "RequestRefusedError"
        raise PBFSourceError(
            f"Could not download the Geofabrik extract {extract.id} ({extract.url}): "
            f"{exc}",
            transient=not refused,
        ) from exc
    return Path(path)


# ---------------------------------------------------------------------------
# Cropping and reading
# ---------------------------------------------------------------------------
def crop_pbf(
    inputs: Sequence[str | Path], polygon: Any, output_path: str | Path
) -> Path:
    """Crop one PBF file, or join and crop several, to ``polygon`` (lon/lat).

    A node is kept when it lies inside the polygon or on its boundary, and
    a way with a kept node is kept whole, with all its nodes (pyrosm's
    ``merge_pbf``). The inputs must be sorted by type and id, as
    Geofabrik's are.

    Raises
    ------
    PBFSourceError
        If a file can't be read or cropped.
    """
    import pyrosm

    output = Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    try:
        pyrosm.merge_pbf(
            [str(path) for path in inputs],
            output_path=str(output),
            polygon=polygon,
            progress=False,
        )
    except Exception as exc:  # noqa: BLE001 - reported with the reason
        names = ", ".join(Path(path).name for path in inputs)
        raise PBFSourceError(f"Could not crop the OSM file(s) {names}: {exc}") from exc
    return output


def read_pbf_answer(path: str | Path) -> dict[str, Any]:
    """Read the streets of a PBF file as an Overpass answer.

    Every way with a ``highway`` tag, with its tags and nodes, and those
    nodes, with their tags: what osmnx's Overpass query for a network
    returns before its filter is applied (``_osm._keep_ways`` applies it).
    Nodes without a valid location are left out.

    Raises
    ------
    PBFSourceError
        If the file can't be read.
    """
    import osmium

    ways: list[dict[str, Any]] = []
    needed: set[int] = set()
    try:
        ways_in_file: Iterable[Any] = osmium.FileProcessor(str(path), osmium.osm.WAY)
        for way in ways_in_file:
            tags = {tag.k: tag.v for tag in way.tags}
            if "highway" not in tags:
                continue
            refs = [node.ref for node in way.nodes]
            needed.update(refs)
            ways.append({"type": "way", "id": way.id, "nodes": refs, "tags": tags})
        nodes: list[dict[str, Any]] = []
        nodes_in_file: Iterable[Any] = osmium.FileProcessor(str(path), osmium.osm.NODE)
        for node in nodes_in_file:
            if node.id not in needed or not node.location.valid():
                continue
            element: dict[str, Any] = {
                "type": "node",
                "id": node.id,
                "lat": node.location.lat,
                "lon": node.location.lon,
            }
            tags = {tag.k: tag.v for tag in node.tags}
            if tags:
                element["tags"] = tags
            nodes.append(element)
    except Exception as exc:  # noqa: BLE001 - reported with the file
        raise PBFSourceError(f"Could not read the OSM file {path}: {exc}") from exc
    return {"version": 0.6, "elements": nodes + ways}


def pbf_timestamp(path: str | Path) -> str | None:
    """Date of the data in a PBF file (its replication timestamp), or ``None``.

    Geofabrik's extracts carry it (``2026-11-29T21:21:33Z``); a file
    without it, or one that can't be read, gives ``None``.
    """
    import osmium

    try:
        reader = osmium.io.Reader(str(path), osmium.osm.osm_entity_bits.NOTHING)
        try:
            value = reader.header().get("osmosis_replication_timestamp")
        finally:
            reader.close()
    except Exception:  # noqa: BLE001 - the date is optional
        return None
    return value or None

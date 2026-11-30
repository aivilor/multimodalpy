"""Transport networks: download, standardize and write them.

:func:`download_network` is the library's main function: give it a
municipality (or a file with your own study area) and the modes, and it
writes every network in the formats requested::

    import multimodalpy as mmp

    mmp.download_network(
        "Valencia",
        modes=["walking", "bike", "bus"],
        output_dir="output",
        formats=["geojson", "matrix"],
    )
    mmp.download_network(boundaries_path="metro_area.geojson", modes=["bus"])

:func:`download_osm` and :func:`download_gtfs` return the standardized
layers in memory instead, for a study area from :func:`multimodalpy.find_area`.

Modes are split between the two sources: "walking", "bike" and "driving"
come from OpenStreetMap; "bus" and "train" from GTFS feeds: those of your own
(``gtfs_feeds``) and, for a study area in Spain, the official feeds of
Spain's National Access Point (NAP), which needs a free API key. With
``multimodal=True`` all of them are also joined into one multimodal network.
"""

from __future__ import annotations

import datetime
import logging
import shutil
import warnings
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import geopandas as gpd
    import pandas as pd

from . import _gtfs
from ._boundaries import boundary_for_export, find_area
from ._gtfs import download_gtfs
from ._local_osm import OSMNetworkFileError, OSMSource, load_osm_network
from ._nap import NAPAuthenticationError, missing_nap_key_message, resolve_nap_api_key
from ._osm import OSM_NETWORK_TYPES, _network_type, check_osm_source, download_osm
from ._overpass import OSMDownloadError
from ._text import slugify
from ._writers import (
    MANIFEST_FILE,
    _gtfs_to_graph_json,
    _multimodal_to_graph_json,
    _osm_layers_to_graph_json,
    _write_layers,
    _write_matrices,
    _write_schedule_tables,
    write_manifest,
)

__all__ = [
    "FORMATS",
    "NAPAuthenticationError",
    "OSMDownloadError",
    "OSMNetworkFileError",
    "build_network",
    "download_gtfs",
    "download_network",
    "download_osm",
]

logger = logging.getLogger(__name__)


# User mode -> download backend mapping. Any synonym recognized by
# ``_osm.OSM_NETWORK_TYPES`` is accepted (e.g. "driving", "coche",
# "car", "drive" are equivalent); the resulting layer always uses the
# canonical English label ("walking", "bike", "driving").
OSM_MODES = set(OSM_NETWORK_TYPES)
# NAP: 1 = bus, 2 = rail.
GTFS_MODE_TO_NAP = {
    "bus": 1,
    "train": 2,
}

VALID_MODES = OSM_MODES | set(GTFS_MODE_TO_NAP)
#: Output formats accepted by :func:`download_network`.
FORMATS = ("geojson", "shapefile", "geopackage", "networkx", "matrix")


# ---------------------------------------------------------------------------
# Mode classification
# ---------------------------------------------------------------------------
def _output_formats(formats: str | Sequence[str]) -> tuple[list[str], bool]:
    """Check the formats asked for; return them without repeats, and if one string.

    ``formats`` accepts a single string ("geojson") or several (["geojson",
    "shapefile"]). With several, the networks are built once and only the
    writing step is repeated.
    """
    single_output_type = isinstance(formats, str)
    requested_types = [formats] if single_output_type else list(formats)
    if not requested_types:
        raise ValueError("formats cannot be empty.")
    output_formats: list[str] = []
    for file_type in requested_types:
        normalized = str(file_type).strip().lower()
        if normalized not in FORMATS:
            raise ValueError(
                f"Format '{file_type}' is not valid. Options: {', '.join(FORMATS)}"
            )
        if normalized not in output_formats:  # ignore duplicates
            output_formats.append(normalized)
    return output_formats, single_output_type


def _split_modes(modes: Sequence[str]) -> tuple[list[str], set[int]]:
    osm_modes: list[str] = []
    nap_modes: set[int] = set()
    for mode in modes:
        key = str(mode).strip().lower()
        if key in OSM_MODES:
            osm_modes.append(key)
        elif key in GTFS_MODE_TO_NAP:
            nap_modes.add(GTFS_MODE_TO_NAP[key])
        else:
            valid = ", ".join(sorted(VALID_MODES))
            raise ValueError(f"Unknown mode '{mode}'. Valid modes: {valid}")
    return osm_modes, nap_modes


# ---------------------------------------------------------------------------
# Main function
# ---------------------------------------------------------------------------
#: Columns of ``gtfs_report`` (manifest and ``gtfs_report.csv``), in order.
_GTFS_REPORT_COLUMNS = (
    "source",
    "province_code",
    "dataset_id",
    "dataset_name",
    "transport_types",
    "file_id",
    "file_name",
    "zip_file",
    "status",
    "dataset",
    "mode",
    "routes",
    "stops",
    "edges",
    "error",
)


def _gtfs_report_rows(rows: list[dict[str, object]]) -> list[dict[str, object]]:
    """Return the report rows with the public columns, in order, JSON-ready."""
    clean = []
    for row in rows:
        out = {}
        for column in _GTFS_REPORT_COLUMNS:
            value = row.get(column)
            if value is not None and value != value:  # NaN
                value = None
            out[column] = value
        clean.append(out)
    return clean


def _unusable_gtfs_datasets(rows: list[dict[str, object]]) -> list[str]:
    """List the NAP datasets that gave nothing: every file or processing failed.

    A dataset that got at least one file is fine even if others failed (the
    NAP lists files it no longer serves, e.g. some of Cercanías Renfe's).
    """
    by_dataset: dict[object, list[dict[str, object]]] = {}
    for row in rows:
        key = row.get("dataset_id") or row.get("dataset_name") or row.get("file_name")
        by_dataset.setdefault(key, []).append(row)
    unusable = []
    for dataset_rows in by_dataset.values():
        statuses = {row["status"] for row in dataset_rows}
        failed = statuses & {"failed", "failed_processing"}
        if failed and not statuses & {"written", "nothing_in_area", "skipped_mode"}:
            row = next(r for r in dataset_rows if r["status"] in failed)
            name = row.get("dataset_name") or row.get("dataset") or row.get("file_name")
            error = str(row.get("error") or row["status"])
            unusable.append(f"{name} ({error[:120]})")
    return unusable


def download_network(
    area_name: str | None = None,
    modes: Sequence[str] = ("walking",),
    output_dir: str | Path = "output",
    *,
    boundaries_path: str | Path | None = None,
    crs: str = "EPSG:4326",
    formats: str | Sequence[str] = "geojson",
    # Optional extras (not essential for basic use):
    area_code: str | None = None,
    api_key: str | None = None,
    gtfs_hour_band_size: int = 1,
    gtfs_hour_range: tuple[int, int] | None = None,
    gtfs_peak_periods: dict[str, tuple[int, int]] | None = None,
    gtfs_service_date: str | datetime.date | None = None,
    gtfs_feeds: _gtfs.GTFSFeeds | None = None,
    write_schedule: bool = False,
    keep_gtfs_zips: bool = True,
    province: int | str | None = None,
    buffer_m: float = 0.0,
    connect_parts: bool = True,
    osm_source: str = "geofabrik",
    keep_osm_pbf: bool = False,
    overpass_url: str | None = None,
    osm_timeout: float | None = None,
    multimodal: bool = False,
    parking_seconds: dict[str, float] | None = None,
    max_access_m: float = 500.0,
) -> dict:
    """Download a study area's transport networks and write them to disk.

    Finds the study area (see :func:`multimodalpy.find_area`): a
    municipality by name, or the polygon in ``boundaries_path``. Then it
    downloads each mode (walking, bike and driving from OpenStreetMap, bus
    and train from the NAP), standardizes them to the columns in
    ``DATA_SCHEMA.md`` and writes them in every format requested.

    Parameters
    ----------
    area_name : str, optional
        Name of the municipality to download. With ``boundaries_path`` it is
        only the label of the output files (``<area_name>.gpkg``) and the
        manifest, and defaults to the file name.
    modes : list[str]
        Transport modes to download. Options: "walking", "bike", "driving",
        "bus", "train".
    output_dir : str | Path
        Folder to write to. Created if it does not exist.
    boundaries_path : str | Path, optional
        Shapefile (.shp), GeoJSON (.geojson) or GeoPackage (.gpkg) with
        your own study area: its polygons (merged into one) are the area,
        whatever their columns, in any CRS (the file must define one),
        anywhere in the world. The Spanish provinces holding at least 5% of
        it give the NAP's bus and train feeds; an area outside Spain has
        none, so its bus and train come only from ``gtfs_feeds``.
        Everything is clipped to the polygon. Not combined with
        ``area_code`` or ``province``.
    crs : str
        Output CRS. Defaults to "EPSG:4326" (WGS84, universal). Set another
        one (e.g. "EPSG:25830") to project the network.
    formats : str | list[str]
        Output format(s): "geojson" (default), "shapefile", "geopackage",
        "networkx" or "matrix". Accepts a list to write several in a single
        pass (e.g. ["geojson", "matrix"]): the download and normalization
        only happen once, and only the writing step is repeated, instead of
        redoing the whole pipeline per format. "matrix" writes one
        ``matrix.npz`` per network: a directed sparse adjacency matrix
        (CSR) with one vector per weight, for shortest-path calculations
        (see "Matrix" in ``DATA_SCHEMA.md``).
    NOTE on the OSM layers (walking/bike/driving): travel time (``tts``, in
        seconds) is computed automatically based on the mode (free-flow
        speed + stop penalty; see "Travel time" in ``DATA_SCHEMA.md``), so
        a constant speed parameter is no longer accepted for OSM.
    gtfs_hour_band_size : int
        Width in hours of the bands of the GTFS edges' hourly summary
        (``h_tts`` and ``h_trips``, e.g. ``"07-08:300;08-09:420"``).
        Defaults to 1; one of 1, 2, 3, 4, 6, 8, 12 or 24, so the bands
        split the day evenly. It changes only that summary: the other
        columns and the matrix weights are the same whatever the band size.
    gtfs_hour_range : (int, int), optional
        If set (e.g. (7, 9)), only GTFS trips whose departure falls in that
        hour window are considered (useful for peak vs off-peak): from the
        start hour (0 to 23) up to, not including, the end hour (0 to 24).
        A range may cross midnight: ``(22, 2)`` keeps the departures from
        22:00 to 01:59. Times past midnight in the feed (``25:10:00``)
        count as that hour of the day (01).
    gtfs_peak_periods : dict, optional
        Peak periods for the per-column breakdown of the GTFS edges layer
        (option A). Defaults to: peak_am 07-09, peak_pm 17-20, rest_of_day
        for everything else. Periods with names of your own, e.g.
        ``{"morning": (6, 9), "evening": (18, 21)}``, get a three-letter
        code in the short column names (``tts_m_mor``, ``tm_eve_wd``; or
        ``p1``, ``p2``... if the first three letters clash), listed in the
        manifest's ``gtfs_period_codes``. Hours as in ``gtfs_hour_range``
        (a period may cross midnight, ``{"night": (22, 6)}``); periods
        cannot overlap.
    gtfs_service_date : str | datetime.date, optional
        Count the GTFS trips of this day only (``"2026-11-25"``,
        ``"20261125"`` or a ``datetime.date``): the trips whose service runs
        that day, as the feed's ``calendar.txt`` and ``calendar_dates.txt``
        say. Then ``trips`` and the per-period columns are that day's
        frequencies, and the weekday/weekend columns are filled for its type
        of day only. By default every trip of the feed counts once, whatever
        days it runs, so a feed with several timetables (winter and summer,
        Monday-Thursday and Friday) adds them up. A feed with no trip that
        day is not written (``no_service_on_date`` in ``gtfs_report``, with
        the dates its calendar covers) and raises a ``UserWarning``.
    gtfs_feeds : dict | list, optional
        GTFS feeds from outside the NAP, processed like the NAP's for the
        "bus"/"train" modes asked for: ``{name: source}`` (the name is the
        output folder, ``bus/<name>/``), or a list of sources, named after
        their files. A source is an http(s) address, downloaded into
        ``gtfs_zips/``, e.g. ``{"my_operator": "https://example.org/gtfs.zip"}``;
        a local GTFS zip or folder raises a ``ValueError``: use
        :func:`build_network` for those. A feed with the same routes and
        stops in the area as one already written is not written again.
        Without a NAP API key, the NAP is skipped with a ``UserWarning`` and
        only these feeds are used; outside Spain they are the only feeds,
        and no key is needed. Each one has a row in ``gtfs_report`` with
        ``source="user"``.
    write_schedule : bool
        Also write the trip-by-trip schedule table for each GTFS feed.
        Disabled by default, since it's by far the heaviest part of a
        download.
    api_key : str, optional
        NAP API key, only needed for "bus" / "train" in Spain. If not given, it's
        read from the ``NAP_API_KEY`` environment variable or a ``.env``
        file in the working folder or one of its parents. It's checked
        before anything is downloaded: without a key, bus/train are
        skipped with a ``UserWarning`` and the other layers are written.
    keep_gtfs_zips : bool
        Keep the GTFS zip files downloaded (from the NAP and ``gtfs_feeds``)
        in ``gtfs_zips/``. On by default, since :func:`build_network` needs
        them to process the feeds again (another ``gtfs_service_date``,
        other periods) without downloading; the NAP's files also change
        over time. ``False`` deletes them once the layers are written, to
        save disk space.
    area_code : str, optional
        The municipality's 5-digit INE code or INSPIRE NATCODE, to pick it
        exactly (then ``area_name`` is not needed).
    province : str | int, optional
        Province name or INE code (1-52), to choose between municipalities
        that share a name (e.g. "Castejón" exists in Cuenca and Navarra).
    buffer_m : float
        Widen the download area by this many metres so streets and transit
        routes crossing the municipal boundary are not cut at it. The
        exported ``study_area_boundary`` stays the exact boundary.
        Defaults to 0 (no buffer).
    connect_parts : bool
        For municipalities made of several separate parts (e.g.
        Donostia/San Sebastián and its exclaves), add the shortest roads
        joining the parts to the walking/bike/driving networks, marked
        ``connector=True``, so the network is not split into islands.
        Parts that can't be reached are listed in the manifest's
        ``unconnected_parts``. Defaults to True; has no effect on
        single-polygon municipalities.
    osm_source : str
        Where the walking, bike and driving networks come from:
        ``"geofabrik"``, the smallest extract of OpenStreetMap that holds
        the area from https://download.geofabrik.de (updated every day; a
        few neighbouring ones for an area at a border), cropped to the
        area; or ``"overpass"``, an Overpass API server (``overpass_url``,
        ``osm_timeout``). Both build the same networks from the same data.
        Extracts are kept in a cache shared by every download and
        downloaded again only when Geofabrik has a newer one. The manifest
        says which source, extracts and date of the data were used.
        Defaults to ``"geofabrik"``; before multimodalpy 1.0.0 the networks
        always came from Overpass.
    keep_osm_pbf : bool
        With ``osm_source="geofabrik"``, keep the OpenStreetMap data cropped
        to the area as ``osm_pbf/<area>.osm.pbf``, to build the networks
        again with ``build_network(osm_pbf=...)``. Defaults to False.
    overpass_url : str, optional
        With ``osm_source="overpass"``: the Overpass API server for the
        OpenStreetMap networks (all the modes asked for are downloaded with
        a single query): its ``.../api``
        address (e.g. ``"https://overpass.private.coffee/api"``; see the
        list of public instances in the OpenStreetMap wiki). Defaults to
        ``osmnx.settings.overpass_url`` (the public ``overpass-api.de``,
        often at capacity). A temporary failure is retried four times
        (10, 20, 40 and 80 s) before giving up; there's no automatic switch
        to another server.
    osm_timeout : float, optional
        With ``osm_source="overpass"``: seconds to wait for each Overpass
        answer, also the time limit the
        server is asked to respect. Defaults to osmnx's 180 s; a large area
        may need more.
    multimodal : bool
        Also build the multimodal network: walking, bus, train, bike and
        driving as one network, where stops are boarded and left on foot
        (waiting half the time between departures of the line on boarding)
        and a bike or car can be parked to go on foot. Written in
        ``multimodal/`` in every format of ``formats``, and always as
        ``multimodal/matrix.npz``, the file :func:`isochrones` and
        :func:`shortest_path` use. Needs ``"walking"`` and ``"bus"`` or
        ``"train"`` in ``modes``, and ``gtfs_service_date`` (the waiting
        times come from one day's departures). Defaults to False. See the
        "Multimodal network" section of DATA_SCHEMA.md.
    parking_seconds : dict, optional
        With ``multimodal``: the time, in seconds, it takes to park each
        vehicle and walk away, ``{"driving": 300, "bike": 60}`` by
        default (looking for a space and walking from it by car; locking it
        by bike). Search times vary a lot between places and times of day:
        give your own. Only the vehicles given change.
    max_access_m : float
        With ``multimodal``: the furthest a stop may be from the walking
        network, in metres (500 by default). A stop further from every
        walking node can't be boarded or left; they are listed in the
        manifest and reported with a ``UserWarning``.

    Returns
    -------
    dict
        Manifest with the area (with its ``provinces`` and
        ``municipalities``), the modes, the folder and the files written,
        also saved as ``manifest.json`` in ``output_dir`` (its
        ``manifest_file``), with the ``multimodalpy_version`` that wrote it.

        ``gtfs_report`` (also written as ``gtfs_report.csv``) says what
        happened to every NAP dataset of the area's provinces and to every
        feed of ``gtfs_feeds`` (``source`` ``"nap"`` or ``"user"``): ``written``
        (with its ``routes``, ``stops`` and ``edges`` in the area),
        ``nothing_in_area``, ``skipped_mode``, ``not_requested_type`` (its
        declared ``transport_types`` are not among the modes asked for),
        ``no_service_on_date`` (with ``gtfs_service_date``), ``failed``
        (download) or ``failed_processing``, with the ``error``.
        A dataset that could not be used at all raises a ``UserWarning``.

        A GTFS feed whose routes are of a mode that wasn't requested
        (the NAP declares some feeds as both bus and rail) is skipped and
        listed in the manifest's ``skipped_datasets`` (``{dataset: mode}``).

        ``osm_source`` says where the street networks came from, with
        ``osm_extracts`` (Geofabrik: ``id``, ``name``, ``url`` and ``bytes``
        of each extract) and ``osm_data_date`` (the date of their data), or
        ``overpass_server``; ``osm_pbf_file`` is the file kept with
        ``keep_osm_pbf``.

        If an OpenStreetMap network can't be downloaded (see
        ``osm_source``), the other networks are still downloaded and
        written: the failure is listed in the manifest's ``failed_modes``
        and reported with a ``UserWarning``. The walking, bike and driving
        networks come from a single Geofabrik extract or Overpass query, so
        when it fails, all of them are listed.

    Raises
    ------
    OSMDownloadError
        If no network at all could be downloaded because Geofabrik or the
        Overpass server failed (at capacity, timeout, lost connection).
    """
    if isinstance(modes, str):
        modes = [modes]
    output_formats, single_output_type = _output_formats(formats)
    # A wrong source fails before anything is downloaded.
    osm_source = check_osm_source(osm_source)
    if keep_osm_pbf and osm_source != "geofabrik":
        raise ValueError(
            "keep_osm_pbf keeps the Geofabrik data cropped to the area: it "
            f"needs osm_source='geofabrik' (received {osm_source!r})."
        )

    osm_modes, nap_modes = _split_modes(modes)
    # Wrong hour options fail before anything is downloaded.
    _gtfs.check_hour_options(gtfs_hour_range, gtfs_hour_band_size, gtfs_peak_periods)
    # So does a malformed date.
    service_date = (
        None
        if gtfs_service_date is None
        else _gtfs.parse_service_date(gtfs_service_date)
    )
    # So do a missing local feed and gtfs_feeds without bus or train.
    feed_sources = _gtfs.user_feed_sources(gtfs_feeds)
    _gtfs.refuse_local_feeds(feed_sources)
    if feed_sources and not nap_modes:
        raise ValueError(
            "gtfs_feeds needs 'bus' or 'train' in modes: only the feeds of the "
            "modes asked for are processed."
        )
    # And what the multimodal network can't be built without.
    multimodal_options = (
        _multimodal_options(
            street_modes=[_network_type(mode)[1] for mode in osm_modes],
            transit_requested=bool(nap_modes),
            service_date=service_date,
            parking_seconds=parking_seconds,
            max_access_m=max_access_m,
        )
        if multimodal
        else None
    )

    # 1) Resolve the study area (always in WGS84 for osmnx / GTFS clipping),
    #    before creating anything: a wrong area fails without side effects.
    boundary = find_area(
        area_name,
        boundaries_path,
        area_code=area_code,
        province=province,
        target_crs="EPSG:4326",
    )
    # The label find_area settled on: the name given, the municipality's
    # name (with area_code alone) or the boundaries file's name.
    area_name = str(boundary["area_name"].iloc[0])

    # Check the NAP key before downloading anything: otherwise a missing
    # key only shows up after the OSM step, which can take minutes. An area
    # with no Spanish province (outside Spain) has no NAP feeds: only
    # gtfs_feeds are used, and no key is needed.
    gtfs_error: str | None = None
    use_nap = False
    if nap_modes and _outside_spain(boundary):
        api_key = None
        if not feed_sources:
            gtfs_error = f"ValueError: {_NO_PROVINCE_MESSAGE}"
            warnings.warn(
                f"Bus/train will be skipped. {_NO_PROVINCE_MESSAGE}",
                UserWarning,
                stacklevel=2,
            )
    elif nap_modes:
        api_key = resolve_nap_api_key(api_key)
        use_nap = api_key is not None
        if api_key is None:
            gtfs_error = f"ValueError: {missing_nap_key_message()}"
            skipped_what = (
                "The NAP will be skipped and only gtfs_feeds used."
                if feed_sources
                else "Bus/train will be skipped."
            )
            warnings.warn(
                f"{skipped_what} {missing_nap_key_message()}",
                UserWarning,
                stacklevel=2,
            )
    # Missing bus/train is reported at the end, unless it was just now.
    warned_gtfs = gtfs_error is not None

    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    osm_results: dict[str, dict[str, Any]] = {}
    gtfs_results: dict[str, dict[str, Any]] = {}

    # 2) OSM, every mode with a single Overpass query. A network that can't
    #    be downloaded (after the retries) is recorded instead of raised: the
    #    others, and the GTFS, are still written, and the failure is
    #    reported at the end and in the manifest.
    osm_failures: dict[str, OSMDownloadError] = {}
    osm_info: dict[str, Any] = {}
    if osm_modes:
        pbf_file = (
            f"{_OSM_PBF_FOLDER}/{slugify(area_name)}.osm.pbf" if keep_osm_pbf else None
        )
        osm_results.update(
            download_osm(
                boundary,
                modes=osm_modes,
                output_crs=crs,
                buffer_m=buffer_m,
                connect_parts=connect_parts,
                osm_source=osm_source,
                pbf_output=None if pbf_file is None else output_dir / pbf_file,
                source_info=osm_info,
                overpass_url=overpass_url,
                osm_timeout=osm_timeout,
                failures=osm_failures,
            )
        )
        if pbf_file is not None and (output_dir / pbf_file).exists():
            osm_info["osm_pbf_file"] = pbf_file
        for exc in dict.fromkeys(osm_failures.values()):
            logger.warning("%s The other networks are still downloaded.", exc)

    # 3) GTFS (bus / train) via NAP.
    gtfs_zips_dir = output_dir / "gtfs_zips"
    skipped_datasets: dict[str, str] = {}
    gtfs_report: list[dict[str, object]] = []
    if nap_modes and (use_nap or feed_sources):
        # A failure here (NAP 404, corrupt feed, network outage) shouldn't
        # throw away the OSM layers already built: it's logged, noted in
        # the manifest, and whatever could be obtained is written anyway.
        try:
            gtfs_results = download_gtfs(
                area_name,
                boundary,
                gtfs_zips_dir,
                modes=nap_modes,
                output_crs=crs,
                api_key=api_key,
                hour_band_size=gtfs_hour_band_size,
                hour_range=gtfs_hour_range,
                peak_periods=gtfs_peak_periods,
                include_schedule_table=write_schedule,
                buffer_m=buffer_m,
                skipped=skipped_datasets,
                report=gtfs_report,
                service_date=service_date,
                feeds=gtfs_feeds,
                use_nap=use_nap,
            )
        except Exception as exc:  # noqa: BLE001 - logged and execution continues
            gtfs_error = f"{type(exc).__name__}: {exc}"
            gtfs_results = {}
            logger.warning(
                "Could not download GTFS data: %s. "
                "Only the available layers will be written.",
                gtfs_error,
            )
    # Nothing at all could be downloaded: there is nothing to write, so the
    # (first) OSM failure is raised instead of an empty result.
    if osm_failures and not osm_results and not gtfs_results:
        raise next(iter(osm_failures.values()))

    if nap_modes and not keep_gtfs_zips:
        shutil.rmtree(gtfs_zips_dir, ignore_errors=True)
    # The name of each feed's zip in gtfs_zips/, for build_network(source_dir=).
    for row in gtfs_report:
        path = row.get("path")
        if path and Path(str(path)).parent.resolve() == gtfs_zips_dir.resolve():
            row["zip_file"] = Path(str(path)).name

    return _write_networks(
        boundary,
        output_dir,
        output_formats=output_formats,
        single_output_type=single_output_type,
        crs=crs,
        osm_results=osm_results,
        gtfs_results=gtfs_results,
        gtfs_report=gtfs_report,
        gtfs_peak_periods=gtfs_peak_periods,
        gtfs_hour_range=gtfs_hour_range,
        service_date=service_date,
        write_schedule=write_schedule,
        manifest_head={
            "boundaries_path": None
            if boundaries_path is None
            else str(boundaries_path),
            "modes": list(modes),
            "buffer_m": buffer_m,
            "connect_parts": connect_parts,
            **osm_info,
        },
        osm_modes=osm_modes,
        osm_failures=osm_failures,
        gtfs_requested=bool(nap_modes),
        gtfs_error=gtfs_error,
        warn_no_gtfs=not warned_gtfs,
        feed_sources=feed_sources,
        skipped_datasets=skipped_datasets,
        multimodal=multimodal_options,
    )


# Statuses of a feed in a source_dir's gtfs_report that build_network takes
# up again: those processed before (a date with no service may have some
# now; a repeated feed is found to repeat again). Failed downloads and feeds
# of other modes stay out.
_REUSED_GTFS_STATUSES = frozenset(
    {"written", "nothing_in_area", "no_service_on_date", "duplicate"}
)


def _source_dir_gtfs(
    source_dir: Path, report: list[dict[str, object]]
) -> list[tuple[Path, str | None, dict[str, object] | None]]:
    """List the GTFS zips a download kept in ``source_dir``, ready to process.

    With the folder's ``manifest.json`` (multimodalpy 0.7.0 or later), each
    feed keeps its name and its ``source`` (``"nap"`` or ``"user"``), and
    only the feeds the download used come back. Without it, every zip in
    ``gtfs_zips/`` is taken, named after its file.
    """
    import json

    zips_dir = source_dir / "gtfs_zips"
    manifest_path = source_dir / MANIFEST_FILE
    rows: list[dict[str, object]] = []
    if manifest_path.exists():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        rows = [
            row
            for row in manifest.get("gtfs_report") or []
            if row.get("zip_file") and row.get("status") in _REUSED_GTFS_STATUSES
        ]
    feeds: list[tuple[Path, str | None, dict[str, object] | None]] = []
    if rows:
        for old in rows:
            path = zips_dir / str(old["zip_file"])
            if not path.exists():
                continue
            row: dict[str, object] = {
                key: old.get(key)
                for key in (
                    "source",
                    "province_code",
                    "dataset_id",
                    "dataset_name",
                    "transport_types",
                    "file_id",
                    "file_name",
                    "zip_file",
                )
                if old.get(key) is not None
            }
            row["path"] = str(path)
            report.append(row)
            feeds.append((path, str(old.get("dataset") or "") or None, row))
    elif zips_dir.is_dir():
        for path in sorted(zips_dir.glob("*.zip")):
            row = {"source": "source_dir", "file_name": path.name, "path": str(path)}
            report.append(row)
            feeds.append((path, None, row))
    return feeds


def _source_dir_osm_modes(source_dir: Path) -> list[str]:
    """List the OSM networks written as layers in ``source_dir`` (walking...)."""
    import pyogrio

    from ._osm import NETWORK_TYPE_TO_LAYER_LABEL

    found = []
    gpkgs = sorted(source_dir.glob("*.gpkg"))
    gpkg_layers = {str(row[0]) for path in gpkgs for row in pyogrio.list_layers(path)}
    for label in NETWORK_TYPE_TO_LAYER_LABEL.values():
        folder = source_dir / label
        in_folder = folder.is_dir() and any(
            (folder / f"edges{suffix}").exists() for suffix in (".geojson", ".shp")
        )
        if in_folder or f"osm_{label}_edges" in gpkg_layers:
            found.append(label)
    return found


def build_network(
    osm_networks: dict[str, OSMSource] | None = None,
    gtfs_feeds: _gtfs.GTFSFeeds | None = None,
    *,
    source_dir: str | Path | None = None,
    osm_pbf: str | Path | None = None,
    pbf_modes: Sequence[str] = ("walking",),
    area_name: str | None = None,
    boundaries_path: str | Path | None = None,
    area_code: str | None = None,
    province: int | str | None = None,
    output_dir: str | Path = "output",
    crs: str = "EPSG:4326",
    formats: str | Sequence[str] = "geojson",
    buffer_m: float = 0.0,
    connect_parts: bool = True,
    gtfs_hour_band_size: int = 1,
    gtfs_hour_range: tuple[int, int] | None = None,
    gtfs_peak_periods: dict[str, tuple[int, int]] | None = None,
    gtfs_service_date: str | datetime.date | None = None,
    write_schedule: bool = False,
    multimodal: bool = False,
    parking_seconds: dict[str, float] | None = None,
    max_access_m: float = 500.0,
) -> dict:
    """Build a study area's networks from files you already have.

    Like :func:`download_network`, but nothing is downloaded: the street
    networks and GTFS feeds come from local files, and are clipped to the
    study area, standardized and written exactly as a download is, so
    :func:`read_matrix`, :func:`read_graph`, :func:`isochrones` and
    :func:`shortest_path` work the same on the result. The same files and
    options always give the same output. Use it to reprocess a download
    (another service date, other periods or formats, a smaller area)
    without downloading again, and to combine a download with networks of
    your own.

    Parameters
    ----------
    osm_networks : dict, optional
        Street networks of your own, ``{mode: source}`` with ``mode``
        ``"walking"``, ``"bike"`` or ``"driving"`` (or a synonym). A source
        is a folder or GeoPackage written by multimodalpy; a GeoPackage,
        GeoJSON or Shapefile of edges (lines) from another tool, alone or
        as ``{"edges": path, "nodes": path}``; or an osmnx GraphML file.
        The edges need the nodes they join (``from_node``/``to_node``, or
        ``u``/``v``, ``source``/``target``) and a geometry; ``length``,
        ``tts`` and ``edge_id`` are computed when missing, as for a
        download. A mode given here wins over the same mode in
        ``source_dir``.
    gtfs_feeds : dict | list, optional
        GTFS feeds of your own, as in :func:`download_network` but only
        local zips or folders: ``{name: path}`` or a list of paths. An
        address is refused (download it with :func:`download_network`).
    source_dir : str | Path, optional
        A folder written by :func:`download_network`: its street networks
        (written as GeoJSON, Shapefile or GeoPackage) and the GTFS zips it
        kept in ``gtfs_zips/`` (``keep_gtfs_zips=True``, the default) are
        used, each feed with its name. Without those zips its bus and train
        networks are not used, with a ``UserWarning``.
    osm_pbf : str | Path, optional
        An OpenStreetMap file (``.osm.pbf``) that holds the study area: a
        Geofabrik extract (e.g. ``spain-latest.osm.pbf``), a file of your
        own, or the ``osm_pbf/<area>.osm.pbf`` a download kept
        (``keep_osm_pbf=True``). It is cropped to the area and the networks
        of ``pbf_modes`` are built from it exactly as
        :func:`download_network` builds them from Geofabrik. A mode given
        here wins over the same mode in ``source_dir``; ``osm_networks``
        wins over both.
    pbf_modes : list[str]
        With ``osm_pbf``: the street networks to build from it,
        ``"walking"``, ``"bike"`` and/or ``"driving"``. Defaults to
        ``("walking",)``.
    area_name, boundaries_path, area_code, province
        The study area, as in :func:`download_network`. Required: everything
        is clipped to it.
    output_dir : str | Path
        Folder to write to (not ``source_dir``). Created if it does not exist.
    crs, formats, buffer_m, connect_parts, gtfs_hour_band_size, \
gtfs_hour_range, gtfs_peak_periods, gtfs_service_date, write_schedule
        As in :func:`download_network` (``connect_parts`` only applies to the
        networks of ``osm_pbf``).
    multimodal, parking_seconds, max_access_m
        The multimodal network, as in :func:`download_network`. It needs a
        walking network (in ``osm_networks`` or ``source_dir``), GTFS feeds
        (in ``gtfs_feeds`` or the ``gtfs_zips/`` of ``source_dir``) and
        ``gtfs_service_date``; without them, ``ValueError`` before anything
        is read.

    Returns
    -------
    dict
        The manifest, as :func:`download_network`'s, also saved as
        ``manifest.json``, with ``built_with`` ``"build_network"`` and the
        sources used (``source_dir``, ``osm_networks``, ``gtfs_feeds``;
        with ``osm_pbf``, also ``osm_source`` ``"pbf"``, ``osm_pbf`` and
        ``osm_data_date``, the date of its data if the file has one).

    Raises
    ------
    ValueError
        If no study area or no source is given, a mode is unknown or a GTFS
        feed is an address; before anything is read.
    FileNotFoundError
        If a GTFS feed of ``gtfs_feeds`` or ``osm_pbf`` does not exist; also
        before.
    OSMNetworkFileError
        If a street network can't be read, lacks the nodes its edges join or
        a geometry, or has no street in the study area.
    OSMDownloadError
        If ``osm_pbf`` can't be read or has no street of a mode of
        ``pbf_modes`` in the study area.
    """
    from ._osm import _network_type

    output_formats, single_output_type = _output_formats(formats)
    _gtfs.check_hour_options(gtfs_hour_range, gtfs_hour_band_size, gtfs_peak_periods)
    service_date = (
        None
        if gtfs_service_date is None
        else _gtfs.parse_service_date(gtfs_service_date)
    )
    if area_name is None and boundaries_path is None and area_code is None:
        raise ValueError(
            "build_network needs the study area: area_name, area_code or "
            "boundaries_path. Everything is clipped to it."
        )
    if not osm_networks and not gtfs_feeds and source_dir is None and osm_pbf is None:
        raise ValueError(
            "Nothing to build from: give osm_networks, osm_pbf, gtfs_feeds or "
            "source_dir."
        )
    # Street networks: the user's, by canonical mode name.
    own_osm: dict[str, OSMSource] = {}
    for mode, own_source in (osm_networks or {}).items():
        own_osm[_network_type(mode)[1]] = own_source
    # ... and those of osm_pbf, which must exist.
    if isinstance(pbf_modes, str):
        pbf_modes = [pbf_modes]
    pbf_labels: list[str] = []
    if osm_pbf is not None:
        if not Path(osm_pbf).is_file():
            raise FileNotFoundError(f"osm_pbf does not exist: {osm_pbf}")
        for mode in pbf_modes:
            label = _network_type(mode)[1]
            if label not in own_osm and label not in pbf_labels:
                pbf_labels.append(label)
    # GTFS feeds: local paths only (and they must exist).
    feed_sources = _gtfs.user_feed_sources(gtfs_feeds)
    addresses = [path for _, path in feed_sources if _gtfs._is_url(path)]
    if addresses:
        raise ValueError(
            "build_network only reads local files; download these with "
            f"download_network(gtfs_feeds=...): {', '.join(addresses)}"
        )
    output_dir = Path(output_dir)
    source = None if source_dir is None else Path(source_dir)
    if source is not None:
        if not source.is_dir():
            raise ValueError(f"source_dir is not a folder: {source}")
        if source.resolve() == output_dir.resolve():
            raise ValueError(
                "output_dir must be another folder than source_dir: building "
                "into it would overwrite the files it reads."
            )
    multimodal_options = None
    if multimodal:
        street_modes = list(own_osm) + pbf_labels
        if source is not None:
            street_modes += _source_dir_osm_modes(source)
        multimodal_options = _multimodal_options(
            street_modes=street_modes,
            transit_requested=bool(feed_sources)
            or (source is not None and any((source / "gtfs_zips").glob("*.zip"))),
            service_date=service_date,
            parking_seconds=parking_seconds,
            max_access_m=max_access_m,
        )

    boundary = find_area(
        area_name,
        boundaries_path,
        area_code=area_code,
        province=province,
        target_crs="EPSG:4326",
    )

    # The street networks: source_dir's, then osm_pbf's, then the user's
    # (which win).
    osm_sources: dict[str, OSMSource] = {}
    if source is not None:
        for label in _source_dir_osm_modes(source):
            osm_sources[label] = source
    for label in pbf_labels:
        osm_sources.pop(label, None)
    osm_sources.update(own_osm)
    osm_results: dict[str, dict[str, Any]] = {}
    pbf_info: dict[str, Any] = {}
    if pbf_labels:
        osm_results.update(
            download_osm(
                boundary,
                modes=pbf_labels,
                output_crs=crs,
                buffer_m=buffer_m,
                connect_parts=connect_parts,
                osm_pbf=osm_pbf,
                source_info=pbf_info,
            )
        )
    for label, osm_source in osm_sources.items():
        osm_results.update(
            load_osm_network(
                osm_source, label, boundary, buffer_m=buffer_m, output_crs=crs
            )
        )

    # The GTFS feeds: source_dir's, then the user's.
    gtfs_report: list[dict[str, object]] = []
    feed_files: list[tuple[Path, str | None, dict[str, object] | None]] = []
    if source is not None:
        feed_files += _source_dir_gtfs(source, gtfs_report)
        if not feed_files and any(
            (source / mode).is_dir() for mode in GTFS_MODE_TO_NAP
        ):
            warnings.warn(
                f"{source} has bus/train networks but not the GTFS zips they "
                "were built from (gtfs_zips/, kept with keep_gtfs_zips=True), "
                "so they are not used.",
                UserWarning,
                stacklevel=2,
            )
    feed_files += _gtfs._fetch_user_feeds(
        feed_sources,
        output_dir / "gtfs_zips",
        gtfs_report,
        taken={path.stem for path, _, _ in feed_files},
    )
    gtfs_results: dict[str, dict[str, Any]] = {}
    skipped_datasets: dict[str, str] = {}
    if feed_files:
        gtfs_results = _gtfs.process_gtfs_feeds(
            feed_files,
            boundary,
            modes=GTFS_MODE_TO_NAP.values(),
            report=gtfs_report,
            output_crs=crs,
            hour_band_size=gtfs_hour_band_size,
            hour_range=gtfs_hour_range,
            peak_periods=gtfs_peak_periods,
            include_schedule_table=write_schedule,
            buffer_m=buffer_m,
            skipped=skipped_datasets,
            service_date=service_date,
        )
    if not osm_results and not gtfs_results and not gtfs_report:
        raise ValueError(
            f"No network to build: {source} has no street network or GTFS zip."
        )
    output_dir.mkdir(parents=True, exist_ok=True)
    gtfs_modes = sorted(
        {str(out.get("mode") or "bus") for out in gtfs_results.values()}
    )
    return _write_networks(
        boundary,
        output_dir,
        output_formats=output_formats,
        single_output_type=single_output_type,
        crs=crs,
        osm_results=osm_results,
        gtfs_results=gtfs_results,
        gtfs_report=gtfs_report,
        gtfs_peak_periods=gtfs_peak_periods,
        gtfs_hour_range=gtfs_hour_range,
        service_date=service_date,
        write_schedule=write_schedule,
        manifest_head={
            "built_with": "build_network",
            "source_dir": None if source is None else str(source),
            "osm_networks": {
                **{label: str(osm_pbf) for label in pbf_labels},
                **{label: str(osm_source) for label, osm_source in osm_sources.items()},
            },
            **pbf_info,
            "boundaries_path": None
            if boundaries_path is None
            else str(boundaries_path),
            "modes": list(osm_results) + gtfs_modes,
            "buffer_m": buffer_m,
        },
        osm_modes=list(osm_results),
        osm_failures={},
        gtfs_requested=bool(feed_files),
        gtfs_error=None,
        warn_no_gtfs=True,
        feed_sources=feed_sources,
        skipped_datasets=skipped_datasets,
        multimodal=multimodal_options,
    )


#: Why the NAP gives an area outside Spain no bus or train feeds.
_NO_PROVINCE_MESSAGE = (
    "The study area has no Spanish province, so the NAP has no bus or train "
    "feeds for it: give them with gtfs_feeds={name: address}."
)


def _outside_spain(boundary: gpd.GeoDataFrame) -> bool:
    """Tell whether :func:`find_area` gave the study area no Spanish province."""
    if "prov_codes" not in boundary.columns:
        return False  # not known: the NAP is asked, as before
    value = boundary["prov_codes"].iloc[0]
    return isinstance(value, (list, tuple)) and len(value) == 0


#: Folder of the multimodal network in the output.
_MULTIMODAL_FOLDER = "multimodal"
#: Folder of the OpenStreetMap data kept with ``keep_osm_pbf``.
_OSM_PBF_FOLDER = "osm_pbf"


def _multimodal_options(**kwargs: Any) -> dict[str, Any]:
    """Check the multimodal options before anything is processed."""
    from . import _multimodal

    parking = _multimodal.check_options(**kwargs)
    return {"parking_seconds": parking, "max_access_m": float(kwargs["max_access_m"])}


def _build_multimodal(
    osm_results: dict[str, dict[str, Any]],
    gtfs_results: dict[str, dict[str, Any]],
    options: dict[str, Any],
    *,
    area_name: str,
    peak_periods: dict[str, tuple[int, int]] | None,
    hour_range: tuple[int, int] | None,
    service_date: datetime.date | None,
) -> tuple[Any, dict[str, Any]]:
    """Build the multimodal network; return it (or None) and its manifest entry.

    It is not built, with the reason, when the walking network could not be
    obtained (a failed download). Without any bus or train layer (no feed
    had trips in the area that day) it is built with the streets only.
    """
    from . import _multimodal

    walking = osm_results.get("walking")
    if walking is None or walking["edges"] is None or walking["edges"].empty:
        return None, {
            "written": False,
            "reason": "there is no walking network (see failed_modes).",
        }
    network = _multimodal.build_multimodal_network(
        osm_results,
        gtfs_results,
        peak_periods=peak_periods,
        hour_range=hour_range,
        parking_seconds=options["parking_seconds"],
        max_access_m=options["max_access_m"],
        meta={
            "area": area_name,
            "gtfs_service_date": None
            if service_date is None
            else service_date.isoformat(),
        },
    )
    status: dict[str, Any] = {
        "written": True,
        "folder": _MULTIMODAL_FOLDER,
        **network.summary,
    }
    if not any(network.summary["datasets"].values()):
        warnings.warn(
            "The multimodal network has no bus or train: no GTFS feed was "
            "written (see gtfs_report). It holds the streets only.",
            UserWarning,
            stacklevel=4,
        )
    return network, status


def _write_networks(
    boundary: gpd.GeoDataFrame,
    output_dir: Path,
    *,
    output_formats: list[str],
    single_output_type: bool,
    crs: str,
    osm_results: dict[str, dict[str, Any]],
    gtfs_results: dict[str, dict[str, Any]],
    gtfs_report: list[dict[str, object]],
    gtfs_peak_periods: dict[str, tuple[int, int]] | None,
    gtfs_hour_range: tuple[int, int] | None,
    service_date: datetime.date | None,
    write_schedule: bool,
    manifest_head: dict[str, Any],
    osm_modes: list[str],
    osm_failures: dict[str, OSMDownloadError],
    gtfs_requested: bool,
    gtfs_error: str | None,
    warn_no_gtfs: bool,
    feed_sources: list[tuple[str | None, str]],
    skipped_datasets: dict[str, str],
    multimodal: dict[str, Any] | None = None,
) -> dict:
    """Write the networks in every format, with the report and the manifest.

    The part of :func:`download_network` that comes after getting the
    data, shared by every way of getting it. ``osm_results`` and
    ``gtfs_results`` are the standardized layers (``{"nodes", "edges"}``
    per OSM mode; ``{"nodes", "edges", "schedule", "mode"}`` per GTFS
    dataset), ``boundary`` the study area as :func:`find_area` returns it
    and ``manifest_head`` the manifest entries that depend on how the data
    was obtained. ``multimodal`` (``{"parking_seconds", "max_access_m"}``,
    or None) also builds and writes the multimodal network. Returns the
    manifest, also saved as ``manifest.json``. The warnings point at the
    caller of the public function.
    """
    import pandas as pd

    area_name = str(boundary["area_name"].iloc[0])
    area_slug = slugify(area_name)
    # The study area as written: its list columns (provinces and
    # municipalities) joined as text, which every format can store.
    boundary_layer = boundary_for_export(boundary).to_crs(crs)
    layers: dict[str, gpd.GeoDataFrame | None] = {"study_area_boundary": boundary_layer}
    # Relative path, without extension, of each layer inside the output folder.
    layer_paths: dict[str, str] = {"study_area_boundary": "study_area_boundary"}
    # Edge columns kept in each GTFS dataset's layers, reused by the
    # networkx export so the graph carries the same attributes.
    gtfs_edge_columns: dict[str, list[str]] = {}
    schedule_tables: dict[str, pd.DataFrame | None] = {}
    for mode, out in osm_results.items():
        layers[f"osm_{mode}_nodes"] = out["nodes"]
        layers[f"osm_{mode}_edges"] = out["edges"]
        layer_paths[f"osm_{mode}_nodes"] = f"{mode}/nodes"
        layer_paths[f"osm_{mode}_edges"] = f"{mode}/edges"

    if gtfs_results:
        # Every column written, including the per-period ones of the
        # periods actually used (``gtfs_peak_periods`` or the defaults).
        GTFS_EDGES_COLUMNS = _gtfs.gtfs_edge_columns(gtfs_peak_periods)
        gtfs_rename = _gtfs.gtfs_edge_rename(gtfs_peak_periods)

        GTFS_NODES_COLUMNS = [
            "node_id",
            "stop_name",
            "station_id",
            "in_area",
            "geometry",
        ]

        for dataset, gtfs_out in gtfs_results.items():
            nodes_gdf = gtfs_out["nodes"]
            keep_node_cols = [c for c in GTFS_NODES_COLUMNS if c in nodes_gdf.columns]
            gtfs_mode = gtfs_out.get("mode") or "bus"

            layers[f"gtfs_{dataset}_nodes"] = nodes_gdf[keep_node_cols]
            layer_paths[f"gtfs_{dataset}_nodes"] = f"{gtfs_mode}/{dataset}/nodes"

            edges_gdf = gtfs_out["edges"]
            keep_cols = [c for c in GTFS_EDGES_COLUMNS if c in edges_gdf.columns]
            gtfs_edge_columns[dataset] = keep_cols
            edges_gdf = edges_gdf[keep_cols].rename(columns=gtfs_rename)

            layers[f"gtfs_{dataset}_edges"] = edges_gdf
            layer_paths[f"gtfs_{dataset}_edges"] = f"{gtfs_mode}/{dataset}/edges"

            if write_schedule and gtfs_out.get("schedule") is not None:
                schedule_tables[f"gtfs_{dataset}_schedule"] = gtfs_out["schedule"]
                layer_paths[f"gtfs_{dataset}_schedule"] = (
                    f"{gtfs_mode}/{dataset}/schedule"
                )

    # The multimodal network, from the layers above: written with them.
    multimodal_network = None
    multimodal_status: dict[str, Any] | None = None
    if multimodal is not None:
        multimodal_network, multimodal_status = _build_multimodal(
            osm_results,
            gtfs_results,
            multimodal,
            area_name=area_name,
            peak_periods=gtfs_peak_periods,
            hour_range=gtfs_hour_range,
            service_date=service_date,
        )
    if multimodal_network is not None:
        layers["multimodal_nodes"] = multimodal_network.nodes
        layers["multimodal_edges"] = multimodal_network.edges
        layer_paths["multimodal_nodes"] = "multimodal/nodes"
        layer_paths["multimodal_edges"] = "multimodal/edges"

    # What happened to every NAP dataset, next to the layers: the copy the
    # NAP client writes in gtfs_zips/ is gone unless keep_gtfs_zips=True.
    gtfs_report_rows = _gtfs_report_rows(gtfs_report)
    if gtfs_report_rows:
        pd.DataFrame(gtfs_report_rows, columns=list(_GTFS_REPORT_COLUMNS)).to_csv(
            output_dir / "gtfs_report.csv", index=False
        )

    # 4) Local write, once per requested format. The download and
    #    normalization (steps 1-3) already happened only once, so
    #    requesting several formats only costs the writing step, not
    #    redoing the whole pipeline.
    written: list[str] = []
    written_by_format: dict[str, list[str]] = {}
    for file_type in output_formats:
        if file_type == "networkx":
            files_here: list[str] = []
            # The boundary is saved as supporting GeoJSON.
            boundary_layer.to_file(
                output_dir / "study_area_boundary.geojson", driver="GeoJSON"
            )
            files_here.append("study_area_boundary.geojson")
            for mode, out in osm_results.items():
                relative = f"{mode}/graph.json"
                _osm_layers_to_graph_json(
                    out["nodes"], out["edges"], output_dir / relative
                )
                files_here.append(relative)
            for dataset, gtfs_out in gtfs_results.items():
                relative = f"{gtfs_out.get('mode') or 'bus'}/{dataset}/graph.json"
                _gtfs_to_graph_json(
                    gtfs_out["nodes"],
                    gtfs_out["edges"],
                    output_dir / relative,
                    edge_columns=gtfs_edge_columns.get(dataset),
                )
                files_here.append(relative)
            if multimodal_network is not None:
                relative = f"{_MULTIMODAL_FOLDER}/graph.json"
                _multimodal_to_graph_json(
                    multimodal_network.nodes,
                    multimodal_network.edges,
                    output_dir / relative,
                )
                files_here.append(relative)
            files_here.extend(
                _write_schedule_tables(
                    schedule_tables,
                    output_dir,
                    file_type,
                    area_slug=area_slug,
                    layer_paths=layer_paths,
                )
            )
        elif file_type == "matrix":
            # As with networkx, the boundary goes alongside as GeoJSON so
            # the folder is self-contained.
            boundary_layer.to_file(
                output_dir / "study_area_boundary.geojson", driver="GeoJSON"
            )
            files_here = ["study_area_boundary.geojson"]
            files_here.extend(
                _write_matrices(
                    osm_results,
                    gtfs_results,
                    layers,
                    output_dir,
                    area_name=area_name,
                    gtfs_peak_periods=gtfs_peak_periods,
                    gtfs_hour_range=gtfs_hour_range,
                    gtfs_service_date=service_date,
                )
            )
            files_here.extend(
                _write_schedule_tables(
                    schedule_tables,
                    output_dir,
                    file_type,
                    area_slug=area_slug,
                    layer_paths=layer_paths,
                )
            )
        else:
            files_here = _write_layers(
                layers,
                output_dir,
                file_type,
                area_slug=area_slug,
                layer_paths=layer_paths,
            )
            files_here.extend(
                _write_schedule_tables(
                    schedule_tables,
                    output_dir,
                    file_type,
                    area_slug=area_slug,
                    layer_paths=layer_paths,
                )
            )
        written_by_format[file_type] = files_here
        written.extend(files_here)

    # The multimodal matrix is written whatever the formats: it is what the
    # analyses read.
    if multimodal_network is not None:
        from . import _matrix

        relative = f"{_MULTIMODAL_FOLDER}/{_matrix.MATRIX_FILE}"
        _matrix.write_matrix(multimodal_network.matrix, output_dir / relative)
        written.append(relative)
        if "matrix" in written_by_format:
            written_by_format["matrix"].append(relative)

    area_row = boundary.iloc[0]
    from . import __version__

    manifest: dict[str, Any] = {
        "multimodalpy_version": __version__,
        "area_name": area_name,
        "boundaries_path": manifest_head.pop("boundaries_path", None),
        "provinces": [
            {"code": int(code), "name": name}
            for code, name in zip(
                area_row.get("prov_codes") or [],
                area_row.get("prov_names") or [],
                strict=True,
            )
        ],
        "municipalities": [
            {"code": code, "name": name}
            for code, name in zip(
                area_row.get("mun_codes") or [],
                area_row.get("mun_names") or [],
                strict=True,
            )
        ],
        "modes": manifest_head.pop("modes"),
        "crs": crs,
        **manifest_head,
        # Returned as it was requested: str if a single format string was
        # passed, list if several were requested.
        "formats": output_formats[0] if single_output_type else output_formats,
        "output_dir": str(output_dir),
        "osm_modes": osm_modes,
        "gtfs_datasets": list(gtfs_results),
        "files": written,
        **({} if single_output_type else {"files_by_format": written_by_format}),
    }
    unconnected_parts = {
        mode: out["unconnected_parts"]
        for mode, out in osm_results.items()
        if out.get("unconnected_parts")
    }
    if unconnected_parts:
        manifest["unconnected_parts"] = unconnected_parts
    if service_date is not None and gtfs_requested:
        manifest["gtfs_service_date"] = service_date.isoformat()
    if feed_sources:
        manifest["gtfs_feeds"] = [
            {"name": name, "source": source} for name, source in feed_sources
        ]
    if gtfs_results:
        # Code of each period in the short column names (tts_m_pam, tm_mor_wd).
        manifest["gtfs_period_codes"] = _gtfs.period_codes(gtfs_peak_periods)
    if gtfs_report_rows:
        manifest["gtfs_report"] = gtfs_report_rows
        unusable = _unusable_gtfs_datasets(gtfs_report_rows)
        if unusable:
            warnings.warn(
                f"{len(unusable)} GTFS dataset(s) could not be used: "
                + "; ".join(unusable)
                + ". See manifest['gtfs_report'] or gtfs_report.csv.",
                UserWarning,
                stacklevel=3,
            )
        duplicates = [
            f"{row['dataset']} ({row['error']})"
            for row in gtfs_report_rows
            if row["status"] == "duplicate"
        ]
        if duplicates:
            warnings.warn(
                f"{len(duplicates)} GTFS feed(s) repeat another one and were not "
                "written: " + "; ".join(duplicates) + ".",
                UserWarning,
                stacklevel=3,
            )
        no_service = [
            f"{row['dataset']} ({row['error']})"
            for row in gtfs_report_rows
            if row["status"] == "no_service_on_date"
        ]
        if no_service:
            warnings.warn(
                f"{len(no_service)} GTFS dataset(s) have no trips on "
                f"{manifest['gtfs_service_date']} and were not written: "
                + "; ".join(no_service)
                + ".",
                UserWarning,
                stacklevel=3,
            )
    if multimodal_status is not None:
        manifest["multimodal"] = multimodal_status
        missing = multimodal_status.get("stops_without_access") or []
        if missing:
            limit = multimodal_status["max_access_m"]
            warnings.warn(
                f"{len(missing)} stop(s) of the multimodal network have no "
                f"walking access: no walking node within {limit:g} m, so they "
                "can't be boarded or left: "
                + ", ".join(missing[:10])
                + (" ..." if len(missing) > 10 else "")
                + ". See manifest['multimodal']['stops_without_access'].",
                UserWarning,
                stacklevel=3,
            )
        if not multimodal_status.get("written"):
            warnings.warn(
                "The multimodal network was not written: "
                f"{multimodal_status['reason']}",
                UserWarning,
                stacklevel=3,
            )
    if skipped_datasets:
        # Feeds the NAP returned for a requested mode whose routes turned
        # out to be of another one (e.g. Cercanías when asking for bus).
        manifest["skipped_datasets"] = skipped_datasets
    if osm_failures:
        manifest["failed_modes"] = {
            mode: str(exc) for mode, exc in osm_failures.items()
        }
        first = next(iter(osm_failures.values()))
        warnings.warn(
            f"The {', '.join(osm_failures)} network(s) could not be downloaded "
            f"and were not written: {first} See manifest['failed_modes'].",
            UserWarning,
            stacklevel=3,
        )
    if gtfs_requested and not gtfs_results:
        # Distinguish "no published datasets" from "the download failed".
        manifest["gtfs_status"] = gtfs_error or (
            "none of the GTFS feeds could be written (see gtfs_report)"
            if gtfs_report_rows
            else "no published datasets"
        )
        # The failure is also logged, but the package logger is silent
        # unless the application configures logging, so without a warning
        # the user just gets a network with no bus/train and no reason.
        # A missing key was already warned about at the start.
        if warn_no_gtfs:
            warnings.warn(
                "No bus/train layers were written: "
                f"{manifest['gtfs_status']}. See manifest['gtfs_status'].",
                UserWarning,
                stacklevel=3,
            )
    # Saved next to the data, so what the call did is still there after it
    # (from the command line there is no returned dict to look at).
    manifest["manifest_file"] = MANIFEST_FILE
    write_manifest(manifest, output_dir)
    return manifest

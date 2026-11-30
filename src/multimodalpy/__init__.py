"""multimodalpy: multimodal transport networks for any study area.

Download the walking, bike and driving networks (OpenStreetMap) and the bus
and train networks (GTFS feeds) of a study area, standardized and written to
disk, join them into one multimodal network, and analyse them::

    import multimodalpy as mmp

    mmp.download_network(
        "Valencia",
        modes=["walking", "bus", "train"],
        gtfs_service_date="2026-12-02",
        multimodal=True,
        output_dir="output",
    )
    areas = mmp.isochrones("output/multimodal", origins=(-0.3763, 39.4699),
                           cutoffs=[15, 30], weight="tts_m_pam")

The study area is a polygon of your own anywhere or, in Spain, the name of a
municipality, whose official feeds come from the National Access Point.

Public modules:
    - network  : download_network(), build_network() (from local files) and
                 the in-memory downloads.
    - area     : find_area(), the study area's boundary.
    - io       : read_matrix() and read_graph(), to read the files written.
    - analysis : isochrones(), shortest_path() and the other network analyses.

The most used functions are also available from the package itself.
"""

from __future__ import annotations

import logging
from importlib.metadata import PackageNotFoundError, version

from . import analysis, area, io, network
from .analysis import isochrones, shortest_path
from .area import find_area
from .io import read_graph, read_matrix
from .network import build_network, download_network

# A library shouldn't write to the terminal on its own: without this
# handler, Python would print WARNING-level alerts to stderr even if the
# application hasn't configured logging. Enable them with
# logging.basicConfig(level=...).
logging.getLogger(__name__).addHandler(logging.NullHandler())

try:
    __version__ = version("multimodalpy")
except PackageNotFoundError:
    __version__ = "0.0.0+unknown"

__all__ = [
    "__version__",
    "analysis",
    "area",
    "build_network",
    "download_network",
    "find_area",
    "io",
    "isochrones",
    "network",
    "read_graph",
    "read_matrix",
    "shortest_path",
]

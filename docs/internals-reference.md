# Internals Reference

The private modules behind the public API, for contributors and for anyone who
wants to know exactly how a value is computed. They may change between versions
without notice: use the [User Reference](user-reference.md) in your own code.

| Module | What it does |
|---|---|
| `multimodalpy._boundaries` | Municipal boundaries (downloaded with pooch), finding the study area by name or polygon |
| `multimodalpy._osm` | OpenStreetMap networks: download (Overpass or PBF), topology, travel times, layers |
| `multimodalpy._pbf` | Geofabrik extracts and PBF files: choose, download, crop and read |
| `multimodalpy._overpass` | Overpass access: settings, retries, `OSMDownloadError` |
| `multimodalpy._local_osm` | Street networks from files of your own |
| `multimodalpy._nap` | The NAP client: API key, `.env`, feed downloads |
| `multimodalpy._gtfs` | GTFS feeds: clipping, stop-to-stop edges, statistics, departures |
| `multimodalpy._multimodal` | Building the multimodal network |
| `multimodalpy._matrix` | The CSR matrix format and loading any network into it |
| `multimodalpy._writers` | Writing every output format |
| `multimodalpy._cli` | The `multimodalpy` command |
| `multimodalpy._text` | Name normalisation, edit distances, slugs |
| `multimodalpy.analysis._common` | Shared steps of the analyses: loading, snapping, vehicles, Dijkstra |
| `multimodalpy.analysis._isochrones` | Isochrone polygons |
| `multimodalpy.analysis._shortest_path` | Shortest-path trees and path measures |

See [Architecture](architecture.md) for how the repository is laid out and how
a call flows through these modules.

```{eval-rst}
.. autosummary::
   :toctree: _autosummary

   multimodalpy._boundaries
   multimodalpy._osm
   multimodalpy._pbf
   multimodalpy._overpass
   multimodalpy._local_osm
   multimodalpy._nap
   multimodalpy._gtfs
   multimodalpy._multimodal
   multimodalpy._matrix
   multimodalpy._writers
   multimodalpy._cli
   multimodalpy._text
   multimodalpy.analysis._common
   multimodalpy.analysis._isochrones
   multimodalpy.analysis._shortest_path
```

```{toctree}
:hidden:

architecture
```

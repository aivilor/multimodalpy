# Architecture

How the repository is laid out and how a call flows through the package.

## Layout

```
multimodalpy/
├── LICENSE, README.md, CHANGELOG.md, CITATION.cff
├── ARCHITECTURE.md, CONTRIBUTING.md, CODE_OF_CONDUCT.md
├── DATA_SCHEMA.md             # every output file and column (also in the docs)
├── pyproject.toml             # metadata, dependencies, dependency groups, tools
├── .readthedocs.yaml
│
├── .github/
│   ├── ISSUE_TEMPLATE/        # bug report and feature request forms
│   └── workflows/
│       ├── tests.yml          # ruff, mypy, pytest on Python 3.11-3.14 (Linux,
│       │                      # macOS) and with the lowest dependency versions
│       ├── docs.yml           # Sphinx build check (warnings are errors)
│       └── publish.yml        # build and publish to (Test)PyPI on a release
│
├── src/multimodalpy/
│   ├── __init__.py            # package shortcuts (download_network, isochrones, ...)
│   ├── __main__.py            # python -m multimodalpy
│   ├── network.py             # public: download_network, build_network,
│   │                          # download_osm, download_gtfs
│   ├── area.py                # public: find_area
│   ├── io.py                  # public: read_matrix, read_graph
│   ├── analysis/              # public: isochrones, shortest_path
│   │   ├── _common.py         # loading, snapping, weights, vehicles, Dijkstra
│   │   ├── _isochrones.py
│   │   └── _shortest_path.py
│   ├── _cli.py                # the `multimodalpy` command (and `build`)
│   ├── _boundaries.py         # municipal boundaries (pooch); study area by name
│   │                          # or polygon, in Spain or outside it
│   ├── _osm.py                # OSM networks: Overpass or PBF answer -> osmnx
│   │                          # graph -> topology, travel times, layers
│   ├── _pbf.py                # Geofabrik extracts and PBF files (pyrosm, osmium)
│   ├── _overpass.py           # Overpass settings, retries, OSMDownloadError
│   ├── _local_osm.py          # street networks from files of your own
│   ├── _nap.py                # NAP client: API key, .env, feed downloads
│   ├── _gtfs.py               # GTFS: clipping, stop-to-stop edges, statistics,
│   │                          # shapes and lengths, departures
│   ├── _multimodal.py         # the multimodal network from the single-mode ones
│   ├── _matrix.py             # CSR matrix format (versions 1 and 2), loading any
│   │                          # network into it
│   ├── _writers.py            # GeoJSON, Shapefile, GeoPackage, graph.json
│   └── _text.py               # name normalisation, edit distances, slugs
│
├── tests/                     # one file per module, plus end-to-end checks
│   ├── conftest.py            # no test reaches the network (NAP, Overpass, Geofabrik)
│   ├── fixtures/multimodal_toy/  # the test network of the multimodal model,
│   │                          # its inputs and expected result (make_toy.py)
│   ├── test_*_spec.py         # specification tests of the multimodal network
│   │                          # and of study areas outside Spain
│   └── test_*.py
│
└── docs/                      # Read the Docs (Sphinx, MyST, pydata-sphinx-theme)
    ├── index.md               # home page
    ├── installation.md, getting-started.md
    ├── user-guide/            # the multimodal network and its model, study area,
    │                          # data sources, analysis, outputs, data schema, CLI
    ├── tutorials/             # Valencia metropolitan area; Almada (Portugal)
    ├── user-reference.md      # public API (autosummary)
    ├── internals-reference.md # private modules (autosummary) and this file
    └── further-reading.md     # citing, contributing, literature, changelog
```

## How a call flows

`download_network()` (and `build_network()`, its offline twin) runs these steps:

1. **Study area** (`_boundaries.find_area`): a municipality by name, or a polygon
   crossed with the municipal boundaries to find its Spanish provinces (none
   outside Spain).
2. **Streets** (`_osm.download_osm`): one Geofabrik extract, or one Overpass
   query, for every street mode; each network is built with osmnx's filters and
   steps, then topology nodes, edge splits and travel times are added.
3. **Bus and train** (`_gtfs.download_gtfs`): the NAP feeds of the provinces and
   the feeds of `gtfs_feeds`, clipped to the area and turned into stop-to-stop
   edges with statistics per period.
4. **Multimodal network** (`_multimodal.build_multimodal_network`), with
   `multimodal=True`: layers, boarding, alighting and parking edges, one weight
   per scenario, and the supra-adjacency matrix (`_matrix.build_supra_matrix`).
5. **Writing** (`network._write_networks`, `_writers`): every layer in every
   format, the GTFS report and the manifest.

The analyses turn any network into the CSR matrix (`_matrix.load_network_matrix`),
snap the points, add the query's vehicles (`analysis._common.plan_query`) and
run scipy's Dijkstra.

## Notes

- No `data/` folder is tracked. The municipal boundaries are downloaded on
  demand with `pooch` from a GitHub release asset and cached, as are the
  Geofabrik extracts; this keeps the repository small.
- `dist/` (from `python -m build`) is git-ignored: each release's wheel and
  sdist names are reserved forever by PyPI once uploaded.
- Read the Docs builds the documentation from `.readthedocs.yaml` and `docs/`;
  `docs.yml` only checks that the build passes.

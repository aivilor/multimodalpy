# Command line

The `multimodalpy` command runs `download_network()`, and `multimodalpy build`
runs `build_network()`. `python -m multimodalpy` works the same way, and
`--help` lists every option of each.

```bash
multimodalpy --area Valencia --modes walking bus train \
    --gtfs-service-date 2026-12-02 --multimodal \
    --output-dir valencia --formats geopackage matrix

multimodalpy --boundaries pateval.geojson --modes walking bus --buffer-m 500

multimodalpy --boundaries almada.geojson --modes walking bus \
    --gtfs-feed carris_metropolitana=https://api.carrismetropolitana.pt/gtfs
```

It prints where the networks were written and what could not be, for
instance:

```text
Written to valencia/ (details in manifest.json)
  streets: walking
  streets from: Geofabrik (valencia), data of 2026-11-29
  bus/train: 2 feed(s): emt_valencia, metrovalencia
  multimodal: multimodal/ (walking 21345, bus 4210, train 512 nodes)
```

The options have the names of the function's arguments, with dashes:
`--gtfs-service-date`, `--osm-source overpass`, `--keep-osm-pbf`,
`--parking-seconds driving=420` (repeat it for each vehicle) or
`--gtfs-peak-period morning=7-10` (repeat it for each period).

Building from files you already have:

```bash
multimodalpy build --source-dir raw/valencia \
    --osm-network walking=data/footpaths.gpkg --area Valencia

multimodalpy build --osm-pbf valencia-latest.osm.pbf \
    --pbf-modes walking driving --area Valencia
```

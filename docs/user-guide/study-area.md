# Study area

Every network is clipped to a study area, given in one of two ways.

## A Spanish municipality, by name

```python
import multimodalpy as mmp

mmp.download_network("Valencia", modes=["walking"])
mmp.find_area("Castejón", province="Navarra")   # two municipalities share it
mmp.find_area(area_code="46250")                 # its INE code
```

The name is matched in the packaged municipal boundaries of peninsular Spain,
the Balearic Islands, Ceuta and Melilla (not the Canary Islands). Accents,
case, bilingual names (`Elche` finds `Elx/Elche`) and small typos are handled;
a loose match raises a `UserWarning` naming the municipality picked. A name
that fits several municipalities raises `AmbiguousAreaError` listing them:
choose one with `province` or `area_code`. A municipality made of several
separate parts (Donostia/San Sebastián and its exclaves) gets the roads that
join them, marked `connector=True` (`connect_parts=True`, the default).

## A polygon of your own

Any other area (a metropolitan area, a district, a planning area, a city
outside Spain) is a Shapefile, GeoJSON or GeoPackage given as
`boundaries_path`. No name or code columns are needed, and any CRS works as
long as the file defines one; several polygons are merged into one:

```python
manifest = mmp.download_network(
    boundaries_path="pateval.geojson",
    modes=["walking", "bus", "train"],
    output_dir="output",
)
manifest["provinces"]       # [{"code": 46, "name": "Valencia/València"}]
manifest["municipalities"]  # every municipality in the area
```

In Spain the polygon is crossed with the municipal boundaries, to know which
provinces' NAP feeds to download: a province counts when it holds at least 5%
of the area, so a polygon drawn with another precision does not add its
neighbours. `find_area(boundaries_path=...)` shows the provinces and
municipalities before downloading. The output files are named after the file
(`pateval.gpkg`) unless you pass `area_name`.

## Outside Spain

A polygon anywhere else works the same way. It has no provinces or
municipalities, the NAP is not asked (no API key is needed), and its bus and
train come from `gtfs_feeds`:

```python
manifest = mmp.download_network(
    boundaries_path="almada.geojson",
    modes=["walking", "bus", "bike", "driving"],
    gtfs_feeds={"carris_metropolitana": "https://api.carrismetropolitana.pt/gtfs"},
    gtfs_service_date="2026-12-02",
    multimodal=True,
    output_dir="almada",
)
```

Without `gtfs_feeds`, bus and train are skipped with a warning and the streets
are written. An area that only grazes Spain (no province holds 5% of it) is
treated as outside Spain, with a warning. See the
[Almada tutorial](../tutorials/almada.md).

## Widening the area

`buffer_m` widens the area used to download and clip by that many metres, so
streets and routes crossing the boundary are not cut there. The exported
`study_area_boundary` stays the exact area.

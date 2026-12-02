# Further Reading

## Citing multimodalpy

If you use multimodalpy in your research, please cite the software and state
the version you used. On GitHub, the "Cite this repository" button gives a
ready-made citation (APA, BibTeX) from
[`CITATION.cff`](https://github.com/aivilor/multimodalpy/blob/main/CITATION.cff).

> Villalba Ortiz, A. (2026). *multimodalpy: Multimodal transport networks from
> OpenStreetMap and GTFS data* (Version X.Y.Z) [Computer software].
> https://doi.org/10.5281/zenodo.24744423

```bibtex
@software{villalba_multimodalpy,
  author    = {Villalba Ortiz, Aida},
  title     = {multimodalpy: Multimodal transport networks from
               OpenStreetMap and GTFS data},
  year      = {2026},
  doi       = {10.5281/zenodo.24744423},
  url       = {https://github.com/aivilor/multimodalpy},
  license   = {MIT}
}
```

Each release is archived on Zenodo with its own DOI; the DOI above stands for
all versions. Use the version DOI listed on the Zenodo record to cite the exact
release you ran. Please also credit the data: © OpenStreetMap contributors, and
the publisher of each GTFS feed.

## Contributing

Bug reports, documentation fixes and new features are welcome: see
[CONTRIBUTING.md](https://github.com/aivilor/multimodalpy/blob/main/CONTRIBUTING.md)
for the development setup and the process, and the
[Code of Conduct](https://github.com/aivilor/multimodalpy/blob/main/CODE_OF_CONDUCT.md).
The [Internals Reference](internals-reference.md) documents the private
modules.

## Literature

The literature behind the multimodal network (multilayer networks, transfer
and parking links, waiting times) is listed with
[the model](user-guide/multimodal-model.md#literature).

## Related software

multimodalpy builds on [osmnx](https://osmnx.readthedocs.io) (street networks),
[pyrosm](https://pyrosm.readthedocs.io) (Geofabrik extracts),
[geopandas](https://geopandas.org), [NetworkX](https://networkx.org) and
[SciPy](https://scipy.org). For other kinds of transport accessibility
analysis, see [r5py](https://r5py.readthedocs.io) (schedule-based routing with
R5), [pandana](https://udst.github.io/pandana/) (network aggregations) and
[gtfs-kit](https://github.com/mrcagney/gtfs_kit) (GTFS analysis).

## Changelog

What changed in each version: see the [Changelog](changelog.md).

```{toctree}
:hidden:

changelog
```

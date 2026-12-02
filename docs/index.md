# multimodalpy

**Multimodal transport networks for any study area, ready for analysis.**

multimodalpy joins walking, bus, train, cycling and driving into one
[multimodal network](user-guide/multimodal-network.md): you walk to a stop,
wait for the line, ride, get off, walk on or change lines, and you can leave a
bike or a car to go on on foot. The network is written as GIS layers and as a
sparse matrix, and [isochrones and shortest paths](user-guide/analysis.md) run
on it directly, with a travel time for each period of the day.

Every layer is built from open data, with the same columns in every mode:
streets from OpenStreetMap, and bus and train from GTFS feeds. A study area is a
polygon of your own anywhere, or in Spain just the name of a municipality, whose
official feeds come from the National Access Point.

```python
import multimodalpy as mmp

mmp.download_network(
    "Valencia",
    modes=["walking", "bus", "train", "driving"],
    gtfs_service_date="2026-12-02",
    multimodal=True,
    output_dir="valencia",
)
areas = mmp.isochrones(
    "valencia/multimodal", (-0.3763, 39.4699), [15, 30], weight="tts_m_pam"
)
```

## Citation

If you use multimodalpy in your work, please cite the software and the version
you used: see [Citing multimodalpy](further-reading.md#citing-multimodalpy).

## Getting started

[Getting Started](getting-started.md) introduces the study area, the
single-mode networks and the multimodal network, and walks through a first
analysis. The [tutorials](tutorials/index.md) go further, with real data from
the Valencia metropolitan area and from Almada, in the Lisbon metropolitan
area.

## Installation

```bash
pip install multimodalpy
```

See [Installation](installation.md) for the requirements, an install from
source and the free API key Spain's bus and train data need.

## Support

The [User Guide](user-guide/index.md) explains each part of the package and the
[User Reference](user-reference.md) every public function. Bugs and feature
requests go to the
[issue tracker](https://github.com/aivilor/multimodalpy/issues) on GitHub.

## License

multimodalpy is released under the
[MIT license](https://github.com/aivilor/multimodalpy/blob/main/LICENSE). The
data it downloads keep their own licences: OpenStreetMap data is
© OpenStreetMap contributors under the
[Open Database License](https://www.openstreetmap.org/copyright), which asks
for attribution in anything made from it, and each GTFS feed has the licence
its publisher gives it (listed on the National Access Point for Spain's feeds).

multimodalpy is maintained by Aida Villalba Ortiz
([Universitat Politècnica de València](https://www.upv.es/ficha-personal/AIVILOR)),
 who is committed to maintaining it for at least the next two years. 
On the use of generative AI in its development, see [CONTRIBUTING.md]
(https://github.com/aivilor/multimodalpy/blob/main/CONTRIBUTING.md#use-of-generative-ai).

## User guides

```{toctree}
:maxdepth: 1

installation
getting-started
user-guide/index
tutorials/index
user-reference
internals-reference
further-reading
```

## Indices

- {ref}`genindex`
- {ref}`modindex`
- {ref}`search`

# multimodalpy

[![Tests](https://github.com/aivilor/multimodalpy/actions/workflows/tests.yml/badge.svg)](https://github.com/aivilor/multimodalpy/actions/workflows/tests.yml)
[![PyPI version](https://img.shields.io/pypi/v/multimodalpy.svg)](https://pypi.org/project/multimodalpy/)
[![Python versions](https://img.shields.io/pypi/pyversions/multimodalpy.svg)](https://pypi.org/project/multimodalpy/)
[![Documentation](https://readthedocs.org/projects/multimodalpy/badge/?version=stable)](https://multimodalpy.readthedocs.io)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

**Multimodal transport networks for any study area, ready for analysis.**

multimodalpy joins walking, bus, train, cycling and driving into one multimodal
network: walk to a stop, wait for the line, ride, change lines, or leave a bike
or a car to go on on foot, with travel times for each period of the day. It
builds every layer from open data, with the same columns in every mode: streets
from OpenStreetMap and bus and train from GTFS feeds, for a polygon of your own
anywhere or, in Spain, just the name of a municipality, with the official feeds
of the National Access Point. The networks are written as GeoJSON, Shapefile,
GeoPackage, NetworkX graphs or sparse matrices, and isochrones and shortest
paths run on them directly.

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
you used: GitHub's "Cite this repository" button gives a ready-made citation
from [`CITATION.cff`](CITATION.cff), and
[Citing multimodalpy](https://multimodalpy.readthedocs.io/en/stable/further-reading.html#citing-multimodalpy)
has the details.

## Getting Started

The [documentation](https://multimodalpy.readthedocs.io) starts with
[Getting Started](https://multimodalpy.readthedocs.io/en/stable/getting-started.html),
a first analysis from start to finish, and has
[tutorials](https://multimodalpy.readthedocs.io/en/stable/tutorials/index.html)
with real data from the Valencia metropolitan area and from Almada, near
Lisbon.

## Installation

```bash
pip install multimodalpy
```

See the
[Installation guide](https://multimodalpy.readthedocs.io/en/stable/installation.html)
for installing from source and for the free API key that Spain's bus and train
data need.

## Support

The [User Guide](https://multimodalpy.readthedocs.io/en/stable/user-guide/index.html)
explains each part of the package, the
[User Reference](https://multimodalpy.readthedocs.io/en/stable/user-reference.html)
every function and the
[Data schema](https://multimodalpy.readthedocs.io/en/stable/user-guide/data-schema.html)
every column. Report bugs and ask for features in the
[issue tracker](https://github.com/aivilor/multimodalpy/issues); to contribute,
see [CONTRIBUTING.md](CONTRIBUTING.md) and the
[Code of Conduct](CODE_OF_CONDUCT.md).

multimodalpy is maintained by Aida Villalba Ortiz
([Universitat Politècnica de València](https://www.upv.es/ficha-personal/AIVILOR)),
 who is committed to maintaining it for at least the next two years. 
On the use of generative AI in its development, see [CONTRIBUTING.md]
(CONTRIBUTING.md#use-of-generative-ai).

## License

multimodalpy is released under the [MIT license](LICENSE). The data it
downloads keep their own licences: OpenStreetMap data is © OpenStreetMap
contributors under the [Open Database License](https://www.openstreetmap.org/copyright),
which asks for attribution in anything made from it, and each GTFS feed has the
licence its publisher gives it.

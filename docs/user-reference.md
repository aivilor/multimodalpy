# User Reference

The public API: every function and class you import from multimodalpy. The most
used are also available from the package itself (`import multimodalpy as mmp`):

| Function | What it does |
|---|---|
| `mmp.download_network()` | Download a study area's networks and write them |
| `mmp.build_network()` | The same from files you already have |
| `mmp.find_area()` | The study area: polygon, provinces and municipalities |
| `mmp.isochrones()` | The area reachable within each travel time |
| `mmp.shortest_path()` | Shortest paths between origins and destinations |
| `mmp.read_matrix()` | Read a `matrix.npz` for scipy |
| `mmp.read_graph()` | Read a network as a NetworkX graph |

```{eval-rst}
.. autosummary::
   :toctree: _autosummary
   :recursive:

   multimodalpy.network
   multimodalpy.area
   multimodalpy.io
   multimodalpy.analysis
```

# Installation

## With pip

```bash
pip install multimodalpy
```

multimodalpy needs Python 3.11 or newer and runs on Linux, macOS and Windows.
Every dependency installs from wheels, with no separate GDAL or osmium setup:
geopandas, pyogrio, osmnx, scipy, pyrosm and osmium among them.

The first run downloads the Spanish municipal boundaries (about 50 MB), used to
find a municipality by name, and caches them. Geofabrik extracts are cached in
the same place, so each region is downloaded once:
`pooch.os_cache("multimodalpy")`, e.g. `~/.cache/multimodalpy` on Linux and
`~/Library/Caches/multimodalpy` on macOS.

## From source

```bash
git clone https://github.com/aivilor/multimodalpy.git
cd multimodalpy
python -m venv .venv
source .venv/bin/activate  # on Windows: .venv\Scripts\activate
pip install -e .
```

For development (tests, linting, type-checking and these docs):

```bash
pip install -e . --group dev
```

`--group` needs pip 25.1 or newer; with [uv](https://docs.astral.sh/uv/),
`uv sync --group dev` does the same. See
[CONTRIBUTING.md](https://github.com/aivilor/multimodalpy/blob/main/CONTRIBUTING.md)
for how to run the tests and propose changes.

## Bus and train in Spain: the NAP API key

Spain's bus and train feeds come from the
[National Access Point (NAP)](https://nap.transportes.gob.es) for transport
data, whose API needs a free key. Streets, feeds you give with `gtfs_feeds`
and study areas outside Spain need no key.

1. Register on the [NAP portal](https://nap.transportes.gob.es) and sign in.
2. Get your API key there, as the portal's API documentation explains. It is
   a code like `xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx`.
3. Give it to multimodalpy. The key is looked for in this order:
   1. `download_network(..., api_key="...")`, or `--api-key` in the command
      line;
   2. the `NAP_API_KEY` environment variable;
   3. a `.env` file in the folder you run Python from **or any parent folder**
      (a `.env` at the root of your project also works from `notebooks/`):

      ```bash
      NAP_API_KEY=your-key-here
      ```

Prefer the environment variable or `.env`: a key written in code or typed with
`--api-key` ends up in notebooks, scripts or the shell history. Keep `.env` out
of version control (multimodalpy's own `.gitignore` lists it). If a key has
been shared by mistake, ask the NAP for a new one.

The key is checked before anything is downloaded. Without one, a warning says
so straight away and bus and train are skipped; the street networks are still
written. If the NAP rejects the key or has no feeds for the area, the streets
are written too and the manifest's `gtfs_status` says why.

# georing-mosaic

Hourly colour imagery of the whole Earth, made from the raw scans of five
geostationary satellites. Each hour it downloads one full-disk scan per
satellite, renders each in colour (true colour by day, infrared cloud over
city lights by night) and joins them into one global image.

It is a Python pipeline: [satpy](https://satpy.readthedocs.io) renders,
[Prefect](https://docs.prefect.io) runs it every hour, and the output is
Cloud Optimized GeoTIFFs with a static STAC catalogue, in a directory or an
S3 bucket.

## What it makes

For each hour, called a **Slot**, one **Mosaic**: the whole Earth in Web
Mercator at 611 m per pixel (65,536 px across), as a WebP-compressed COG of
280 to 420 MB. It is stored so that its internal tiles are the standard web map
tiles, and a client can read one tile with one byte-range request.

Beside the Mosaics lies the catalogue:

```
catalog.json                      the STAC root
latest.json                       the newest Slot that has a Mosaic
mosaic/collection.json            the list of every Mosaic
mosaic/2026/11/11/<id>.tif        a Mosaic, with its Item <id>.json
```

A Slot rebuilt for a Disk that came late gets its Mosaic under a new name,
`<id>_built<time>.tif`; its Item points to it.

Each Item link in `collection.json` carries the Item's `datetime`, so the list
of Slots can be read from that one file.

Nothing is ever deleted; how long products are kept is up to you.

The words Slot, Disk, Recipe, Rendering, Mosaic and Seam have exact meanings
here; [GLOSSARY.md](GLOSSARY.md) defines them.

## The satellites

| Position | Satellite | Below it | Source |
|---|---|---|---|
| `goes-east` | GOES-19 | 75.2°W | NOAA's open bucket on AWS |
| `goes-west` | GOES-18 | 137.0°W | NOAA's open bucket on AWS |
| `himawari` | Himawari-9 | 140.7°E | NOAA's open bucket on AWS |
| `meteosat-0` | Meteosat-12 (MTG-I1) | 0° | EUMETSAT Data Store, with a free key |
| `meteosat-iodc` | Meteosat-9 | 45.5°E | EUMETSAT Data Store, with the same key |

Each place in a Mosaic comes from the satellite whose pixel is finest there,
by its view angle and its imager's pixel size, unless that one looks into the
sun's glint or through a long slant of sunlit air there; where two meet, they
are blended across a Seam. These rules are called best-view selection
(ADR 0007). Meteosat-9 fills the gap around India, where Meteosat at 0° and
Himawari both view the ground at about 80° from vertical. Its imager is 3 km,
so by night it takes only about 63 to 75°E, where its neighbours' 1 km
pixels, seen that slantwise, are larger; by day also what they see only
through haze or glint. It has no blue or green band, so its day colour is
looked up in a table of what MTG-I1 and Himawari show of the same ground.

[docs/coverage/index.html](docs/coverage/index.html) maps which satellite each
place comes from, where the Seams lie and how large the observed pixel is, for
any Slot: open it in a browser.

Each Slot uses the scan that starts on the hour. The scans arrive between 11
and about 15 minutes past, Meteosat's sometimes near 30 past. A Slot is built
without a Disk that has not arrived by 35 past, and rebuilt when it does.

## Run it

You need Docker, 8 CPUs, 32 GB of memory and a disk with room to grow: the
Mosaics in `./out` take up to 10 GB a day, and a build does not start with
less than 40 GB free. A Slot is about 3 GB of download and takes about 20
minutes to build.

```bash
cp .env.example .env        # add the credentials and set GEORING_CPU_LIMIT on hosts below 16 CPUs
mkdir -p out
docker compose up -d --build
```

The worker writes `./out` as user 1000. If `id -u` shows another number for
you, set `GEORING_UID` and `GEORING_GID` in `.env` first.

The worker then builds a Slot at 10 past every hour and writes to `./out`.
The Prefect UI at <http://localhost:4200> shows each run and its steps.

Without an EUMETSAT key the flow skips both Meteosats immediately.
The other three satellites fill what they can see and the rest stays
transparent. The key is free: <https://api.eumetsat.int/api-key/>.

To build one Slot by hand, or every Slot since a time that is not done:

```bash
docker compose exec worker prefect deployment run georing-slot/hourly -p slot=2026-11-11T21:00:00+00:00
docker compose exec worker georing-backfill 2026-11-11T04:00
```

## Settings

Everything in `.env` is described in [.env.example](.env.example). The ones
that matter most:

| Variable | What it does |
|---|---|
| `EUMETSAT_CONSUMER_KEY`, `EUMETSAT_CONSUMER_SECRET` | Meteosat's downloads |
| `EARTHDATA_USERNAME`, `EARTHDATA_PASSWORD` | a NASA Earthdata login, for the city lights, which the first Slot builds once (51 GB of download, about 20 minutes) |
| `GEORING_OUTPUT_URL` | where products go: empty for `./out`, or `s3://bucket/prefix` |
| `GEORING_S3_ENDPOINT_URL`, `GEORING_S3_ACCESS_KEY_ID`, `GEORING_S3_SECRET_ACCESS_KEY` | the bucket, on AWS or a service that speaks S3, such as Cloudflare R2 |
| `GEORING_PARALLEL_RENDERS` | renders at once; two want 16 CPUs and 64 GB |
| `GEORING_CPU_LIMIT` | Docker CPU quota for the entire worker, default 16 |
| `GEORING_REBUILD_LATE` | `false` stops the run of the hour from rebuilding earlier Slots that lack a Disk; `georing-backfill` still does |

Docker limits the worker's total CPU time and Linux chooses where its
threads run. On an 8-CPU host set `GEORING_CPU_LIMIT=8`. A render uses
`GEORING_CORES` threads (default 8), and the join and encode use
`GEORING_CORES × GEORING_PARALLEL_RENDERS`. The quota applies across all
these processes. Commands run outside Docker have no Compose quota.

Every other setting, with its default and its meaning, is in
[src/georing/settings.py](src/georing/settings.py). Each can be set as
`GEORING_<NAME>` in `.env`.

The pipeline deletes no product. In a bucket, set a lifecycle rule on
`mosaic/` for how long to keep them; the catalogue follows what it removes. A directory is meant for testing and is yours to clear.

## Work on it

Python 3.14 and [uv](https://docs.astral.sh/uv/).

```bash
uv sync
uv run pytest
uv run ruff check
```

The tests fake the heavy steps, so they run in two to three minutes. One runs
the coverage page's script against the join and needs Node.js. To build a
real Slot from a shell, with the same flow and a temporary Prefect server of
its own, and to judge the look against CIRA's GeoColor on fixed scenes:

```bash
uv run georing-slot 2026-11-10T18:00 --out out --work work
uv run georing-compare day night
```

To check whether chunk boundaries change a Rendering, run the full Disk
test separately. It needs the saved Disks listed in `tests/render_pixels.py`
under `work/comparison/disks/`, the static files and the city lights.
It renders each Disk twice on eight threads using the same Recipe, first
with the reader's chunks and then with the full Disk settings. It compares
all four channels, the grid, tags and missing share. Select one position
with `-k` or omit it to check all of them.

```bash
uv run pytest -q tests/render_pixels.py -k meteosat
```

A render takes three to seven minutes on eight cores. MTG-I1 peaked at
about 17 GiB in local runs, so run one build at a time. The notes explain how
to remake Meteosat-9's colour table with `georing-fit-colour`.

## Where things are written down

- [GLOSSARY.md](GLOSSARY.md): the vocabulary.
- [docs/plan.md](docs/plan.md): what is decided and what is open.
- [docs/notes.md](docs/notes.md): what was looked up and measured.
- [docs/adr/](docs/adr/): the decisions that were trade-offs, with the
  alternatives they lost to.
- [AGENTS.md](AGENTS.md): how to work in this repository, for people and for
  coding agents.

## Data and attribution

The imagery is made from data of NOAA (GOES), the Japan Meteorological Agency
(Himawari, distributed by NOAA) and EUMETSAT (Meteosat). Each STAC Item
carries the attribution its providers ask for, in at most two lines; show it
wherever an image is shown. NOAA's attribution implies no endorsement by NOAA. Images that
include Meteosat carry "Contains modified EUMETSAT Meteosat data" with the
year.

The city lights are NASA's Black Marble; the look follows CIRA's GeoColor
(Miller et al. 2020), which is also the reference the Recipe is judged
against.

## Licence

The code is under the [MIT licence](LICENSE). The imagery is subject to its
providers' terms above.

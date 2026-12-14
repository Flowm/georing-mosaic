"""Judge the Recipe against GeoColor on the Comparison scenes.

    georing-compare                      # every scene, with the current Recipe
    georing-compare --set holdout        # only the holdout scenes
    georing-compare day snow --recipe geo_color

For each scene this renders the scene's corner of its Disk and fetches CIRA's
GeoColor of the same scan from SLIDER. Both are in the satellite's own view,
on SLIDER's finest pixels (1 km, or 3 km for Meteosat-9), and are written side
by side: ours on the left, the reference on the right.

The scenes come in two sets. The Recipe is fitted to and looked at on the
tuning set; the holdout set, on another day and at other places, only tells
whether a change holds where it was not tuned.
"""

from __future__ import annotations

import argparse
import json
import os
import tempfile
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np

SLIDER = "https://slider.cira.colostate.edu/data"


@dataclass(frozen=True)
class SliderDisk:
    """How SLIDER tiles one satellite's full disk at its finest level."""

    name: str  # SLIDER's name for the satellite
    tile: int  # tile size in pixels
    level: int = 4  # the finest zoom level: 1 km, or 3 km for SEVIRI
    tiles_across: int = 16
    disk_pixels: int = 2  # the Disk's finest pixels across one of SLIDER's


SLIDER_DISKS = {
    "goes-east": SliderDisk("goes-19", 678),
    "goes-west": SliderDisk("goes-18", 678),
    "meteosat-0": SliderDisk("meteosat-12", 696),
    "himawari": SliderDisk("himawari", 688),
    "meteosat-iodc": SliderDisk("meteosat-9", 464, level=3, tiles_across=8, disk_pixels=1),
}


@dataclass(frozen=True)
class ComparisonScene:
    """A fixed place and time at which a Rendering is judged against GeoColor."""

    name: str
    position: str
    slot: datetime
    bbox: tuple[float, float, float, float]  # west, south, east, north in degrees
    shows: str
    set: str = "tuning"  # or "holdout": never fitted to nor tuned by eye


def _slot(day: int, hour: int, month: int = 11) -> datetime:
    return datetime(2026, month, day, hour, tzinfo=UTC)


SETS = ("tuning", "holdout")

COMPARISON_SCENES = (
    # The tuning set.
    ComparisonScene(
        "day",
        "goes-east",
        _slot(10, 18),
        (-90, 15, -75, 30),
        "Florida, Cuba and the Bahamas: land, shallow water, cumulus",
    ),
    ComparisonScene(
        "night",
        "goes-east",
        _slot(10, 6),
        (-90, 28, -72, 42),
        "the eastern United States: city lights, low and high cloud",
    ),
    ComparisonScene(
        "terminator", "meteosat-0", _slot(10, 18), (-28, 0, -8, 20), "dusk over West Africa and the Atlantic"
    ),
    ComparisonScene("glint", "goes-west", _slot(10, 18), (-124, -18, -106, 0), "the sun's reflection on the Pacific"),
    ComparisonScene("snow", "himawari", _slot(10, 6), (95, 40, 120, 55), "Mongolia and Lake Baikal in November"),
    ComparisonScene(
        "dust", "meteosat-0", _slot(10, 11), (5, 8, 25, 25), "the Sahara and the Sahel around Lake Chad before noon"
    ),
    ComparisonScene(
        "day-ahi", "himawari", _slot(10, 6), (120, -35, 155, -10), "Australia and the Coral Sea under a high sun"
    ),
    ComparisonScene(
        "day-fci",
        "meteosat-0",
        _slot(10, 11),
        (-15, -20, 15, 5),
        "the Gulf of Guinea and central Africa under a high sun",
    ),
    ComparisonScene(
        "night-warm", "meteosat-0", _slot(10, 0), (0, 12, 20, 25), "the Sahara and the Sahel at midnight: warm ground"
    ),
    ComparisonScene("dawn", "goes-east", _slot(10, 11), (-80, 8, -58, 26), "dawn over the Caribbean and Venezuela"),
    ComparisonScene(
        "glint-ahi", "himawari", _slot(10, 2), (136, -18, 158, 0), "the sun's reflection around New Guinea"
    ),
    ComparisonScene(
        "storms", "meteosat-0", _slot(10, 0), (12, -8, 28, 4), "thunderstorms over the Congo basin at midnight"
    ),
    ComparisonScene(
        "storms-east",
        "meteosat-0",
        _slot(10, 18),
        (28, -12, 42, 2),
        "thunderstorms over Tanzania and Lake Victoria by night",
    ),
    # Bright cloud under a low midday sun: in November the sun stands 74 to 86
    # degrees from the zenith here for hours, where the twilight scenes are
    # mostly dark sea at dusk.
    ComparisonScene(
        "lowsun", "goes-west", _slot(15, 19), (-170, 38, -130, 58), "the North Pacific under a low midday sun"
    ),
    # A limb at twilight: MTG-I1 sees the Indian Ocean 60 to 80 degrees off
    # vertical as the sun rises on it, and the bands, divided by a low sun,
    # burnt it out to white.
    ComparisonScene(
        "limb-dawn", "meteosat-0", _slot(16, 2), (40, -45, 62, 5), "MTG-I1's eastern limb at dawn over the Indian Ocean"
    ),
    # Ice and cloud on MTG-I1's southern limb under a sun about 82 degrees
    # from the zenith, away from the sun's reflection: it burnt out to white.
    ComparisonScene(
        "limb-south-dawn",
        "meteosat-0",
        _slot(19, 3),
        (0, -72, 40, -52),
        "sea ice and cloud on MTG-I1's southern limb at dawn",
    ),
    ComparisonScene(
        "day-seviri",
        "meteosat-iodc",
        _slot(10, 6),
        (68, 8, 84, 26),
        "India before noon: the made-up blue and green over land",
    ),
    ComparisonScene(
        "snow-seviri",
        "meteosat-iodc",
        _slot(10, 6),
        (70, 30, 84, 38),
        "the Karakoram, the Himalaya and Tibet in November",
    ),
    ComparisonScene(
        "dusk-seviri", "meteosat-iodc", _slot(10, 13), (60, 0, 80, 22), "dusk over the Arabian Sea and southern India"
    ),
    ComparisonScene(
        "night-seviri",
        "meteosat-iodc",
        _slot(10, 18),
        (68, 8, 84, 26),
        "India at midnight: city lights, low and high cloud",
    ),
    # The sun's reflection south of India, which the colour table made beige.
    ComparisonScene(
        "glint-seviri",
        "meteosat-iodc",
        _slot(19, 3),
        (72, -22, 98, 2),
        "the sun's reflection on the Indian Ocean south of India",
    ),
    # Low cloud by night that MTG-I1, 67 degrees off vertical, shows bright
    # and Meteosat-9, at 39, dim: best-view selection gives the place to
    # MTG-I1, and on 2026-12-12 from 16:00 it turned from about 55 to 150
    # levels as it did. Which of the two is right is judged here.
    ComparisonScene(
        "night-low-fci",
        "meteosat-0",
        _slot(12, 17, month=12),
        (44, -40, 60, -26),
        "low cloud by night off South Africa, as MTG-I1 sees it from far off",
    ),
    ComparisonScene(
        "night-low-seviri",
        "meteosat-iodc",
        _slot(12, 17, month=12),
        (44, -40, 60, -26),
        "the same low cloud by night, as Meteosat-9 sees it steeply",
    ),
    # The holdout set: another day, other places. SLIDER no longer held the
    # references of five, two of Himawari, the day of FCI and its warm night,
    # when they were first kept, and they were dropped. On 2026-12-10 it no
    # longer held five more, GOES-East's three and Meteosat-9's two, which
    # were not kept either, and they were dropped too.
    ComparisonScene(
        "h-lowsun",
        "meteosat-0",
        _slot(14, 13),
        (-40, 45, -5, 62),
        "the North Atlantic under a low midday sun",
        "holdout",
    ),
    ComparisonScene(
        "h-limb-dusk",
        "meteosat-0",
        _slot(14, 21),
        (-68, -40, -45, 5),
        "MTG-I1's western limb at dusk over Brazil and the South Atlantic",
        "holdout",
    ),
)


@dataclass(frozen=True)
class Window:
    """A scene's rectangle of SLIDER's finest pixel grid of one Disk."""

    crs: object
    left: float  # of the whole Disk, in projection metres
    top: float
    metres: float  # pixel size
    row: int
    col: int
    height: int
    width: int

    @property
    def transform(self):
        from rasterio.transform import from_origin

        return from_origin(
            self.left + self.col * self.metres, self.top - self.row * self.metres, self.metres, self.metres
        )

    def bounds(self, margin: int = 0) -> tuple[float, float, float, float]:
        """Return the window's west, south, east, north in projection metres.

        ``margin`` widens it by that many of its pixels on every side.
        """
        west = self.left + (self.col - margin) * self.metres
        north = self.top - (self.row - margin) * self.metres
        size = 2 * margin
        return (west, north - (self.height + size) * self.metres, west + (self.width + size) * self.metres, north)


def window(scene: ComparisonScene, disk_area) -> Window:
    """Return where ``scene`` lies in SLIDER's grid of the Disk with ``disk_area``."""
    from pyproj import Transformer

    # FCI's extent lists its top edge before its bottom one.
    x0, y0, x1, y1 = disk_area.area_extent
    left, right, top = min(x0, x1), max(x0, x1), max(y0, y1)
    # SLIDER's pixels are 1 km, two of the Disk's finest, or for SEVIRI 3 km,
    # one. Where its tiles cover more than the Disk (Himawari: 11008 px for
    # 11000), the Disk sits in their middle.
    slider = SLIDER_DISKS[scene.position]
    across = disk_area.width // slider.disk_pixels
    metres = (right - left) / across
    margin = (slider.tile * slider.tiles_across - across) / 2 * metres
    left, top = left - margin, top + margin
    west, south, east, north = scene.bbox
    lon = np.concatenate([np.linspace(west, east, 50)] * 2 + [np.full(50, west), np.full(50, east)])
    lat = np.concatenate([np.full(50, south), np.full(50, north)] + [np.linspace(south, north, 50)] * 2)
    x, y = Transformer.from_crs("EPSG:4326", disk_area.crs, always_xy=True).transform(lon, lat)
    col, row = int((x.min() - left) / metres), int((top - y.max()) / metres)
    return Window(
        disk_area.crs,
        left,
        top,
        metres,
        row,
        col,
        int((top - y.min()) / metres) - row,
        int((x.max() - left) / metres) - col,
    )


def _get(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "georing"})
    with urllib.request.urlopen(request, timeout=120) as response:
        return response.read()


def reference(scene: ComparisonScene, win: Window, cache: Path) -> np.ndarray:
    """Return CIRA's GeoColor of ``scene`` as RGB on ``win``.

    The references are kept in ``cache``: SLIDER holds only some weeks.
    """
    import rasterio
    from rasterio.io import MemoryFile

    path = cache / f"{scene.name}.png"
    if not path.exists():
        slider = SLIDER_DISKS[scene.position]
        name, tile = slider.name, slider.tile
        scans = json.loads(_get(f"{SLIDER}/json/{name}/full_disk/geocolor/{scene.slot:%Y%m%d}_by_hour.json"))[
            "timestamps_int"
        ].get(f"{scene.slot:%H}", [])
        # The scan that starts on the hour, as for a Disk.
        first, last = int(f"{scene.slot:%Y%m%d%H%M%S}"), int(f"{scene.slot + timedelta(minutes=1):%Y%m%d%H%M%S}")
        stamps = [s for s in scans if first <= s < last]
        if not stamps:
            raise LookupError(f"SLIDER has no {name} GeoColor for {scene.slot:%Y-%m-%d %H:%M}")
        rows = range(win.row // tile, (win.row + win.height - 1) // tile + 1)
        cols = range(win.col // tile, (win.col + win.width - 1) // tile + 1)

        def fetch(row_col: tuple[int, int]) -> np.ndarray:
            url = (
                f"{SLIDER}/imagery/{scene.slot:%Y/%m/%d}/{name}---full_disk/geocolor/"
                f"{stamps[0]}/{slider.level:02d}/{row_col[0]:03d}_{row_col[1]:03d}.png"
            )
            with MemoryFile(_get(url)) as memory, memory.open() as src:
                return src.read()[:3]

        with ThreadPoolExecutor(8) as pool:
            tiles = list(pool.map(fetch, [(r, c) for r in rows for c in cols]))
        stitched = np.concatenate(
            [np.concatenate(tiles[i * len(cols) : (i + 1) * len(cols)], axis=2) for i in range(len(rows))],
            axis=1,
        )
        top, left = win.row - rows[0] * tile, win.col - cols[0] * tile
        cache.mkdir(parents=True, exist_ok=True)
        _write_png(path, stitched[:, top : top + win.height, left : left + win.width])
    with rasterio.open(path) as src:
        return src.read()


def comparison_disk(position: str, slot: datetime, work: Path) -> Path:
    """Return the directory of a Disk kept for the Comparison scenes; download it first if it is not whole."""
    from georing.catalogue import stamp
    from georing.download import download_disk

    disk_dir = work / "comparison" / "disks" / stamp(slot) / position
    if not (disk_dir / ".complete").exists():
        download_disk(position, slot.isoformat(), str(disk_dir))
        (disk_dir / ".complete").touch()
    return disk_dir


def ours(scene: ComparisonScene, recipe: str, work: Path) -> tuple[np.ndarray, Window]:
    """Render ``scene`` with ``recipe``; return it as RGB on SLIDER's grid, and that grid."""
    import rasterio
    from rasterio.warp import Resampling, reproject

    from georing.render import load_recipe

    disk_dir = comparison_disk(scene.position, scene.slot, work)
    scn = load_recipe(scene.position, str(disk_dir), str(work / "grids"), recipe)
    win = window(scene, scn.finest_area())
    # Crop to the window itself, with a margin. Cropped to the scene's
    # longitudes and latitudes, the Rendering fell 3 to 10 km short of it on
    # every side and left a black frame that counted in every figure.
    crop = scn.crop(xy_bbox=win.bounds(margin=4))
    native = crop.resample(crop.finest_area(), resampler="native")
    tif = Path(os.environ.get("TMPDIR", work / "comparison" / "tmp")) / f"{scene.name}.tif"
    native.save_dataset(recipe, filename=str(tif), writer="geotiff")
    with rasterio.open(tif) as src:
        pixels, transform, crs = src.read()[:3], src.transform, src.crs
    tif.unlink()
    # The Rendering is finer than SLIDER's grid, or as fine, so average it down.
    out = np.zeros((3, win.height, win.width), dtype=np.uint8)
    reproject(
        pixels,
        out,
        src_transform=transform,
        src_crs=crs,
        dst_transform=win.transform,
        dst_crs=crs,
        resampling=Resampling.average,
    )
    return out, win


def _write_png(path: Path, rgb: np.ndarray) -> None:
    import rasterio

    with rasterio.open(path, "w", driver="PNG", width=rgb.shape[2], height=rgb.shape[1], count=3, dtype="uint8") as dst:
        dst.write(rgb)
    path.with_name(path.name + ".aux.xml").unlink(missing_ok=True)


def difference(mine: np.ndarray, theirs: np.ndarray) -> dict:
    """Summarise how far ``mine`` is from ``theirs``, per channel on a 0 to 255 scale."""
    a, b = mine.reshape(3, -1).astype(np.float32), theirs.reshape(3, -1).astype(np.float32)
    return {
        "ours_mean": [round(float(v), 1) for v in a.mean(axis=1)],
        "reference_mean": [round(float(v), 1) for v in b.mean(axis=1)],
        "mean_abs_difference": [round(float(v), 1) for v in np.abs(a - b).mean(axis=1)],
    }


def worst_channel(figures: dict) -> tuple[str, float]:
    """Return the channel furthest from the reference and its difference."""
    diffs = figures["mean_abs_difference"]
    i = int(np.argmax(diffs))
    return "RGB"[i], diffs[i]


def merge_report(path: Path, report: dict) -> dict:
    """Add ``report`` to the figures kept at ``path`` and return them all.

    A run of some scenes replaces their figures and keeps the others'.
    """
    kept = json.loads(path.read_text()) if path.exists() else {}
    kept.update(report)
    path.write_text(json.dumps(kept, indent=2))
    return kept


def select(names: list[str], set_name: str | None) -> list[ComparisonScene]:
    """Return the Comparison scenes named, or else those of ``set_name``, or else all."""
    if names:
        return [s for s in COMPARISON_SCENES if s.name in names]
    return [s for s in COMPARISON_SCENES if set_name in (None, "all", s.set)]


def tool_options(parser: argparse.ArgumentParser) -> None:
    """Add the options of the tools that render Disks here: this one and ``georing-fit-colour``."""
    parser.add_argument("--work", type=Path, default=Path("work"))
    parser.add_argument("--cores", type=int, default=8)
    parser.add_argument("--env-file", type=Path, default=Path(".env"))


def tool_environment(work: Path, cores: int, env_file: Path, lights: bool = False) -> None:
    """Set this process up to render as a step does (``georing.step``), on ``cores`` CPUs.

    The static files are fetched if missing, under the ``static_dir``
    setting or else ``<work>/static``, and ``env_file``'s secrets go into the
    environment. The city lights are named in it, as satpy cannot read the
    Recipe without; with ``lights`` they are built first if they are
    missing, for a render that reads them.
    """
    from georing.lights.cog import build_city_lights, lights_path
    from georing.settings import load_dotenv, settings
    from georing.static import fetch_static
    from georing.step import runtime_env

    os.sched_setaffinity(0, sorted(os.sched_getaffinity(0))[:cores])
    static = settings().static if settings().static_dir else work / "static"
    fetch_static(str(static))
    secrets = load_dotenv(env_file)
    path = lights_path(work)
    if lights:
        build_city_lights(str(path), secrets)
    os.environ.update(runtime_env(static, cores, path), **secrets)


def main(argv: list[str] | None = None) -> int:
    from georing.render import RECIPE

    names = [s.name for s in COMPARISON_SCENES]
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("scenes", nargs="*", help=f"any of: {', '.join(names)}; default: all")
    parser.add_argument(
        "--set",
        choices=[*SETS, "all"],
        default="all",
        help="run only this set of scenes (ignored when scenes are named)",
    )
    parser.add_argument("--recipe", default=RECIPE, help="satpy composite to render")
    parser.add_argument("--out", type=Path, help="where the images and figures go; default: <work>/comparison/<recipe>")
    tool_options(parser)
    args = parser.parse_args(argv)
    if unknown := set(args.scenes) - set(names):
        parser.error(f"no Comparison scene named {', '.join(sorted(unknown))}")

    work = args.work.resolve()
    out = args.out or work / "comparison" / args.recipe
    tool_environment(work, args.cores, args.env_file, lights=True)
    out.mkdir(parents=True, exist_ok=True)
    scratch = work / "comparison" / "tmp"
    scratch.mkdir(parents=True, exist_ok=True)
    previous = os.environ.get("TMPDIR")
    # Leave the context before os._exit so unpacked segments are removed.
    with tempfile.TemporaryDirectory(dir=scratch) as tmp:
        os.environ["TMPDIR"] = tmp
        try:
            _compare(select(args.scenes, args.set), args.recipe, work, out)
        finally:
            if previous is None:
                del os.environ["TMPDIR"]
            else:
                os.environ["TMPDIR"] = previous
    os._exit(0)  # without teardown, as a step leaves (georing.step)


def _compare(scenes: list[ComparisonScene], recipe: str, work: Path, out: Path) -> None:
    for scene in scenes:
        mine, win = ours(scene, recipe, work)
        theirs = reference(scene, win, work / "comparison" / "reference")
        _write_png(out / f"{scene.name}.png", np.concatenate([mine, theirs], axis=2))
        figures = {"set": scene.set, **difference(mine, theirs)}
        merge_report(out / "difference.json", {scene.name: figures})  # each as it is done
        channel, worst = worst_channel(figures)
        print(
            f"{scene.name:<13}{scene.set:<8}{scene.position:<11}{scene.slot:%Y-%m-%d %H:%M}  "
            f"ours {figures['ours_mean']}  reference {figures['reference_mean']}  "
            f"|difference| {figures['mean_abs_difference']}  worst {channel} {worst}",
            flush=True,
        )
    print(f"\nSide by side, ours on the left: {out}", flush=True)


if __name__ == "__main__":
    raise SystemExit(main())

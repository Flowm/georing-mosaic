"""Turn one Disk into a Rendering."""

from __future__ import annotations

import bz2
import logging
import os
import shutil
import tempfile
import warnings
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from functools import wraps
from pathlib import Path

# Ten 512-pixel GeoTIFF tiles across at 500 m. An even width keeps the
# 2x2 groups that satpy uses when sharpening the other colours with red.
FCI_COLUMNS = 5120
# About 384 KiB per float64 array inside the satellite angle calculation.
ANGLE_STRIP_PIXELS = 48 * 1024
RECIPE = "georing"  # the satpy composite under src/georing/satpy
# The land mask the Recipe reads (visir.yaml); the city lights take Antarctica from it.
LAND_MASK = "gshhs_land_water_mask_3km_i.tif"
# What satpy and its libraries say on every render. Each was traced to a
# cause that leaves the image as it is (the notes, under "satpy"), so it is
# not shown. Anything else they say still is.
KNOWN_WARNINGS = (
    # (start of the message, module it is raised in)
    ("divide by zero encountered in scalar divide", "trollimage"),
    ("invalid value encountered in scalar multiply", "trollimage"),
    ("invalid value encountered in log$", "dask"),
    ("The specified chunks separate the stored chunks", "satpy"),
    # Meteosat-9: SEVIRI's brightness temperature of a zero radiance, and
    # satpy's background compositor where both layers are transparent.
    ("divide by zero encountered in divide", "dask"),
    ("invalid value encountered in divide", "dask"),
    # satpy's ratio sharpening, off the Disk.
    ("invalid value encountered in divide", "satpy"),
    ("Mean of empty slice", "satpy"),
)
KNOWN_LOG_LINES = {
    "satpy.scene": ("The following datasets were not created and may require resampling",),
    "pyspectral.rsr_reader": ("No sensor name specified in HDF5 file", "No 'platform_name' in HDF5 file"),
    "satpy.readers.generic_image": ("cannot convert float NaN to integer",),
}


# A Disk can lack part of a band: on 2026-12-11 at 19:00 GOES-18's blue band
# flagged 22 million of its pixels as holding no value, the other bands were
# whole, and the Mosaic had a hole in the South Pacific. The share of the
# Rendering's disk that is transparent is measured within this view angle,
# where every whole Rendering is opaque.
CHECKED_VIEW_DEG = 80.0


def render_disk(position: str, disk_dir: str, grid_dir: str, dest: str, threads: int) -> dict:
    """Render the Disk in ``disk_dir`` to ``dest``, lossless, in the satellite's own view.

    The Mosaic is joined from these files, so it is compressed once.
    Returns ``{"missing_share": ...}``, the share of the disk the Rendering
    is transparent in (`missing_share`).
    """
    # satpy unpacks the segments one at a time. Keep all of them available
    # until the writer has finished reading the lazy arrays.
    if position == "himawari":
        segments = sorted(Path(disk_dir).glob("HS_*.DAT.bz2"), key=lambda p: p.stat().st_size, reverse=True)
        if segments and not any(Path(disk_dir).glob("HS_*.DAT")):
            with tempfile.TemporaryDirectory() as tmp:
                _unpack_himawari(segments, Path(tmp), threads)
                return _render(position, tmp, grid_dir, dest, threads)
    return _render(position, disk_dir, grid_dir, dest, threads)


def _unpack_himawari(segments: list[Path], directory: Path, threads: int) -> None:
    """Start with the largest segments so they do not finish alone."""

    def unpack(segment: Path) -> None:
        with bz2.open(segment, "rb") as source, (directory / segment.stem).open("wb") as target:
            shutil.copyfileobj(source, target, length=1024 * 1024)

    with ThreadPoolExecutor(max_workers=threads) as pool:
        list(pool.map(unpack, segments))


@contextmanager
def _sensor_angle_strips():
    """Limit pyorbital's temporary arrays without splitting the rest of the graph.

    A single dask chunk can hold several million pixels. Each worker
    needs many float64 arrays of that size for the satellite angles.
    Give satpy a few rows at a time, keeping its calculation unchanged.
    Each render builds its graph in a process of its own.
    """
    import numpy as np
    from satpy.modifiers import angles

    original = angles._get_sensor_angles_ndarray

    @wraps(original)
    def in_strips(lons, lats, *args, **kwargs):
        if lons.ndim != 2 or lons.dtype != np.float64 or lons.size <= ANGLE_STRIP_PIXELS:
            return original(lons, lats, *args, **kwargs)
        rows = max(1, ANGLE_STRIP_PIXELS // lons.shape[1])
        result = np.empty((2, *lons.shape), dtype=lons.dtype)
        for start in range(0, len(lons), rows):
            strip = slice(start, start + rows)
            result[:, strip] = original(lons[strip], lats[strip], *args, **kwargs)
        return result

    angles._get_sensor_angles_ndarray = in_strips
    try:
        yield
    finally:
        angles._get_sensor_angles_ndarray = original


def _render(position: str, disk_dir: str, grid_dir: str, dest: str, threads: int) -> dict:
    with _sensor_angle_strips():
        scn = load_recipe(position, disk_dir, grid_dir, full_disk=True)
        position_tags = satellite_position_tags(scn)
        if position == "meteosat-0":
            native = _resample_fci(scn)
        else:
            native = scn.resample(scn.finest_area(), resampler="native")
    position_tags = position_tags or satellite_position_tags(native)
    Path(dest).parent.mkdir(parents=True, exist_ok=True)
    native.save_dataset(
        RECIPE,
        filename=dest,
        writer="geotiff",
        tags=position_tags,
        compress="ZSTD",
        zstd_level=1,
        blockxsize=512,
        blockysize=512,
        bigtiff="YES",
        num_threads=threads,
    )
    return {"missing_share": missing_share(dest)}


def missing_share(path: str) -> float:
    """Return the share of a Rendering's disk, seen within ``CHECKED_VIEW_DEG``, where it is transparent.

    On the satellite's own grid (geostationary, in metres of scan angle
    times its height) that part of the disk is a circle about the centre,
    the Earth taken as a sphere. Read at about 1,000 px across.
    """
    import numpy as np
    import rasterio
    from rasterio.enums import Resampling

    from georing.mosaic import EARTH_RADIUS

    with rasterio.open(path) as src:
        step = max(1, src.width // 1024)
        rows, cols = src.height // step, src.width // step
        alpha = src.read(src.count, out_shape=(rows, cols), resampling=Resampling.nearest)
        t = src.transform @ src.transform.scale(src.width / cols, src.height / rows)
        height = src.crs.to_dict()["h"]
    x = t.c + (np.arange(cols) + 0.5) * t.a
    y = t.f + (np.arange(rows) + 0.5) * t.e
    scan = np.hypot(x[None, :], y[:, None]) / height
    limit = np.arcsin(EARTH_RADIUS / (EARTH_RADIUS + height) * np.sin(np.radians(CHECKED_VIEW_DEG)))
    disk = scan < limit
    return round(float((alpha[disk] == 0).mean()), 4) if disk.any() else 1.0


def satellite_position_tags(scn) -> dict[str, str]:
    """Return where the satellite actually was during the scan, as the Rendering's tags.

    The bands' grid places the satellite on the equator at its nominal
    longitude; Meteosat-9's inclined orbit takes it several degrees off. The
    Mosaic works out view angles from these tags (georing.mosaic). Empty if
    no band says.
    """
    from georing.mosaic import POSITION_TAGS

    for dataset in scn.values():
        orbit = dataset.attrs.get("orbital_parameters") or {}
        values = [orbit.get(f"satellite_actual_{k}") for k in ("longitude", "altitude", "latitude")]
        if all(v is not None for v in values):
            return {tag: f"{float(v):.4f}" for tag, v in zip(POSITION_TAGS, values, strict=True)}
    return {}


def open_disk(position: str, disk_dir: str):
    """Return the Disk of ``position`` in ``disk_dir`` as a satpy Scene, nothing loaded yet."""
    import hdf5plugin  # noqa: F401  (FCI files are compressed with its filters)
    from satpy import Scene

    from georing.satellites import by_position

    files = sorted(str(p) for p in Path(disk_dir).iterdir() if not p.name.startswith(".") and p.suffix != ".part")
    _serialise_netcdf_reads()
    quiet_known_warnings()
    return Scene(filenames=files, reader=by_position(position).reader)


def load_recipe(position: str, disk_dir: str, grid_dir: str, recipe: str = RECIPE, *, full_disk: bool = False):
    """Open the Disk in ``disk_dir`` and make ``recipe`` up to the last resample.

    Returns a satpy Scene whose day layer is still at each band's own
    resolution and whose night layer is finished. Resampling it to its finest
    grid with the ``native`` resampler makes the Recipe itself. For a full
    MTG-I1 Disk, use ``_resample_fci`` to finish it. GOES bands are aligned
    before cropping too. Only full Disks use the MTG-I1 column split
    and the smaller Himawari chunks.
    """
    from georing.lights import layer as lights

    scn = open_disk(position, disk_dir)
    if full_disk and position == "meteosat-0":
        scn.load([recipe], generate=False)
        # satpy restarts row pairs at each FCI segment, even after an
        # odd row. Split only across columns before calculating angles.
        _split_fci_columns(scn["vis_06"], FCI_COLUMNS)
        scn.generate_possible_composites(unload=True)
    elif full_disk and position == "himawari":
        import dask

        # The AHI reader aligns all resolutions to the same chunks. At
        # 16 MiB it uses 1,100 by 1,100 fine pixels, keeping the arrays
        # for the two sets of view angles small.
        with dask.config.set({"array.chunk-size": "16MiB"}):
            scn.load([recipe])
    elif position in ("goes-east", "goes-west"):
        scn.load([recipe], generate=False)
        _align_abi_bands(scn)
        scn.generate_possible_composites(unload=True)
    else:
        scn.load([recipe])
    # satpy has now made what it can without resampling. The night layer is
    # stuck on its two static images, which sit on their own lat/lon grids
    # (satpy issue #2733). The land mask goes onto the infrared grid, where
    # the cloud layers are made at 1 or 2 km before anything is brought up to
    # 0.5 km: the cloud compositors build whole-Disk arrays in memory. The
    # city lights go onto the finest grid, where the night layer is finished
    # after the last resample, so that towns and roads keep their 500 m.
    # A Scene iterates over its datasets, not their keys.
    static = [k for k in scn.keys() if scn[k].attrs["area"].crs.is_geographic]  # noqa: SIM118
    gridded = sorted(
        (d for d in scn.values() if not d.attrs["area"].crs.is_geographic),
        key=lambda d: d.attrs["area"].pixel_size_x,
    )
    finest, coarsest = gridded[0], gridded[-1]
    cache = Path(grid_dir) / position
    for ds_id in static:
        if lights.is_city_lights(scn[ds_id]):
            sunz = sun_zenith(coarsest, finest)
            on_grid = lights.on_grid(scn[ds_id], finest.attrs["area"], sunz.chunks, cache, _land_mask())
            scn[ds_id] = lights.after_sunset(on_grid, sunz)
        else:
            scn[ds_id] = static_on_grid(scn[ds_id], coarsest.attrs["area"], coarsest)
    scn.generate_possible_composites(unload=True)
    return scn


def _split_fci_columns(band, width: int) -> None:
    band.data = band.data.rechunk({band.get_axis_num("x"): width})


def _resample_fci(scn):
    """Reuse the red band's angles for the other bands and twilight.

    The 1 km bands can differ by one fine row at segment boundaries.
    Match their chunks to red after native upsampling, when both grids
    have the same number of rows.
    """
    area = scn.finest_area()
    # Keep the original chunks while satpy builds the infrared clouds.
    for band in scn.values():
        width = FCI_COLUMNS // 2 if band.sizes["x"] * 2 == area.width else FCI_COLUMNS
        _split_fci_columns(band, width)
    native = scn.resample(area, resampler="native", generate=False)
    rows = native["vis_06"].chunksizes["y"]
    for band in native.values():
        band.data = band.data.rechunk({band.get_axis_num("y"): rows})
    native.generate_possible_composites(unload=True)
    return native


def _align_abi_bands(scn) -> None:
    """Give each ABI band the same chunk boundaries after native resampling.

    Otherwise the day layer has 336 rows per chunk and the night layer
    288. Matching them for twilight makes satpy compute the same sun and
    satellite angles a second time on the resulting irregular chunks.
    """
    for band in scn.values():
        if band.dims != ("y", "x") or band.attrs.get("sensor") != "abi":
            continue
        rows = {500: 168, 1000: 84, 2000: 42}.get(band.attrs["resolution"])
        if rows:
            band.data = band.data.rechunk({0: rows})


def sun_zenith(coarse, fine):
    """Work out the sun zenith on the infrared grid and repeat it onto the finest grid.

    The sun moves a fiftieth of a degree over 2 km. Each coarse pixel
    stands for the fine ones under it when the grids divide evenly. Use
    the same chunks for the sun and lights as the upsampled clouds, which
    saved 2.3 GB on a GOES-East render.
    """
    import dask.array as da
    import numpy as np
    from satpy.modifiers.angles import get_cos_sza

    factor = round(coarse.attrs["area"].pixel_size_x / fine.attrs["area"].pixel_size_x)
    if tuple(s * factor for s in coarse.shape[-2:]) != fine.shape[-2:]:
        coarse, factor = fine, 1
    chunks = tuple(tuple(c * factor for c in axis) for axis in coarse.chunks[-2:])
    sunz = da.degrees(da.arccos(get_cos_sza(coarse).data)).astype(np.float32)
    if factor > 1:
        sunz = da.repeat(da.repeat(sunz, factor, axis=0), factor, axis=1)
    return sunz.rechunk(chunks)


class _Known(logging.Filter):
    """Drops the lines that start with any of some texts."""

    def __init__(self, starts: tuple[str, ...]):
        super().__init__()
        self.starts = starts

    def filter(self, record: logging.LogRecord) -> bool:
        return not record.getMessage().startswith(self.starts)


_KNOWN_FILTERS = {name: _Known(starts) for name, starts in KNOWN_LOG_LINES.items()}


def quiet_known_warnings() -> None:
    """Stop the lines in ``KNOWN_WARNINGS`` and ``KNOWN_LOG_LINES`` from being printed."""
    for message, module in KNOWN_WARNINGS:
        warnings.filterwarnings("ignore", message=message, module=module)
    for name, known in _KNOWN_FILTERS.items():
        logging.getLogger(name).addFilter(known)  # a filter already there is not added again


def _serialise_netcdf_reads() -> None:
    """Make satpy read its open NetCDF files one thread at a time.

    The FCI reader keeps its files open and hands their variables to dask
    without a lock. netCDF4 1.7.5 on HDF5 2.2 fails on concurrent reads with
    "NetCDF: HDF error", so this replaces that one method with a locked copy.
    """
    import dask.array as da
    import xarray as xr
    from dask.utils import SerializableLock
    from satpy.readers.core.netcdf import NetCDF4FileHandler

    lock = SerializableLock()

    def _get_var_from_filehandle(self, group, key):
        variable = (self.file_handle if group is None else self.file_handle[group])[key]
        return xr.DataArray(
            da.from_array(variable, lock=lock),
            dims=variable.dimensions,
            attrs=self.accessor.get_object_attrs(variable),
            name=variable.name,
        )

    NetCDF4FileHandler._get_var_from_filehandle = _get_var_from_filehandle


def _land_mask() -> str:
    """Return the land mask the Recipe reads, under satpy's data directory."""
    from satpy import config

    return str(Path(config.get("data_dir")) / "composites" / LAND_MASK)


def static_on_grid(image, area, like):
    """Return one of the Recipe's static images on a satellite's grid.

    It is warped by nearest neighbour, as the land mask holds classes, and
    comes in the chunks of ``like``, a band already on the grid: satpy's own
    resamplers return other chunks, and joining the two holds the whole Disk
    in memory.
    """
    import dask.array as da
    import numpy as np
    import xarray as xr
    from rasterio.transform import from_bounds
    from rasterio.warp import Resampling, reproject

    height, width = area.shape
    source = image.attrs["area"]
    pixels = image.values
    # A last band of ones marks what the satellite can see at all.
    pixels = np.concatenate([pixels, np.full_like(pixels[:1], 255)])
    warped = np.zeros((pixels.shape[0], height, width), dtype=pixels.dtype)
    reproject(
        pixels,
        warped,
        src_transform=from_bounds(*source.area_extent, source.width, source.height),
        src_crs=source.crs,
        dst_transform=from_bounds(*area.area_extent, width, height),
        dst_crs=area.crs,
        resampling=Resampling.nearest,
        num_threads=os.cpu_count(),
    )
    grid = da.from_array(warped, chunks=(-1, *like.chunks[-2:]))
    out = xr.DataArray(grid[:-1], dims=("bands", "y", "x"), coords={"bands": image["bands"].values})
    return out.where(grid[-1] > 0).assign_attrs({**image.attrs, "area": area})

import bz2
import logging
import warnings
from pathlib import Path

import dask.array as da
import numpy as np
import pytest
import xarray as xr
from pyresample.geometry import AreaDefinition

from georing import render

WORLD = AreaDefinition("world", "", "", "EPSG:4326", 36, 18, (-180, -90, 180, 90))
DISK = AreaDefinition(
    "disk",
    "",
    "",
    {"proj": "geos", "lon_0": 0, "h": 35786023, "a": 6378137, "rf": 298.257, "units": "m"},
    20,
    20,
    (-5.5e6, -5.5e6, 5.5e6, 5.5e6),
)


def static_image(level: int) -> xr.DataArray:
    return xr.DataArray(
        np.full((3, 18, 36), level, dtype=np.uint8),
        dims=("bands", "y", "x"),
        coords={"bands": ["R", "G", "B"]},
        attrs={"name": "_land_water_mask", "area": WORLD},
    )


def test_a_static_image_is_warped_onto_a_satellites_grid_in_its_chunks():
    like = xr.DataArray(da.zeros((20, 20), chunks=10), dims=("y", "x"))
    out = render.static_on_grid(static_image(100), DISK, like)
    assert out.chunks[1:] == like.chunks
    pixels = out.values
    assert pixels.shape == (3, 20, 20)
    assert pixels[0, 10, 10] == 100  # below the satellite
    assert np.isnan(pixels[0, 0, 0])  # off the Earth


def test_only_the_known_lines_of_the_libraries_are_kept_quiet(caplog):
    with warnings.catch_warnings(record=True) as shown:
        warnings.simplefilter("always")
        render.quiet_known_warnings()
        for message, module in [
            ("divide by zero encountered in scalar divide", "trollimage.xrimage"),
            ("invalid value encountered in log", "dask._task_spec"),
            ("invalid value encountered in log10", "dask._task_spec"),
            ("divide by zero encountered in divide", "dask._task_spec"),
            ("Mean of empty slice", "satpy.composites.resolution"),
            ("All-NaN slice encountered", "dask.array.reductions"),
            ("divide by zero encountered in scalar divide", "georing.recipe"),
        ]:
            warnings.warn_explicit(message, RuntimeWarning, "file.py", 1, module=module)
    assert [(str(w.message), w.category) for w in shown] == [
        ("invalid value encountered in log10", RuntimeWarning),
        ("All-NaN slice encountered", RuntimeWarning),
        ("divide by zero encountered in scalar divide", RuntimeWarning),
    ]

    with caplog.at_level(logging.WARNING):
        logging.getLogger("satpy.scene").warning("The following datasets were not created and may require resampling")
        logging.getLogger("satpy.scene").warning("Something else went wrong")
        logging.getLogger("pyspectral.rsr_reader").warning("No sensor name specified in HDF5 file")
        logging.getLogger("pyspectral.rsr_reader").warning("No 'platform_name' in HDF5 file")
    assert caplog.messages == ["Something else went wrong"]


def test_the_lights_are_read_in_the_chunks_the_cloud_layers_will_have(monkeypatch):
    from satpy.modifiers import angles

    monkeypatch.setattr(angles, "get_cos_sza", lambda band: band)

    class Area:
        def __init__(self, size, shape):
            self.pixel_size_x, self.shape = size, shape

    coarse = xr.DataArray(da.zeros((6, 6), chunks=(4, 3)), dims=("y", "x"), attrs={"area": Area(2000, (6, 6))})
    fine = xr.DataArray(da.zeros((24, 24), chunks=8), dims=("y", "x"), attrs={"area": Area(500, (24, 24))})
    assert render.sun_zenith(coarse, fine).chunks == ((16, 8), (12, 12))
    odd = xr.DataArray(da.zeros((25, 24), chunks=8), dims=("y", "x"), attrs={"area": Area(500, (25, 24))})
    assert render.sun_zenith(coarse, odd).chunks == odd.chunks


def test_the_sun_is_worked_out_on_the_coarse_grid_and_stands_for_the_fine_pixels_under_it():
    from datetime import datetime

    from satpy.modifiers.angles import get_cos_sza

    fine_area = AreaDefinition("f", "", "", DISK.crs, 40, 40, DISK.area_extent)
    when = datetime(2026, 11, 22, 12)
    coarse = xr.DataArray(
        da.zeros((20, 20), chunks=10, dtype=np.float32), dims=("y", "x"), attrs={"area": DISK, "start_time": when}
    )
    fine = xr.DataArray(
        da.zeros((40, 40), chunks=20, dtype=np.float32), dims=("y", "x"), attrs={"area": fine_area, "start_time": when}
    )
    sunz = render.sun_zenith(coarse, fine)
    assert sunz.chunks == ((20, 20), (20, 20)) and sunz.dtype == np.float32
    on_coarse = np.degrees(np.arccos(get_cos_sza(coarse).values))
    np.testing.assert_allclose(sunz.compute()[::2, ::2], on_coarse, rtol=1e-5)
    np.testing.assert_array_equal(sunz.compute()[1::2, 1::2], sunz.compute()[::2, ::2])


def test_a_rendering_carries_where_the_satellite_actually_was():
    class Band:
        def __init__(self, attrs):
            self.attrs = attrs

    class Scene:
        def __init__(self, *bands):
            self.bands = bands

        def values(self):
            return self.bands

    sevir = Band(
        {
            "orbital_parameters": {
                "satellite_actual_longitude": np.float32(46.123),
                "satellite_actual_latitude": -6.476,
                "satellite_actual_altitude": 35784582.8,
            }
        }
    )
    tags = render.satellite_position_tags(Scene(Band({}), sevir))
    assert tags == {
        "GEORING_SATELLITE_LON": "46.1230",
        "GEORING_SATELLITE_HEIGHT": "35784582.8000",
        "GEORING_SATELLITE_LAT": "-6.4760",
    }
    assert render.satellite_position_tags(Scene(Band({"orbital_parameters": {"projection_longitude": -75.0}}))) == {}


def sharpened_rgb(red):
    """Reveal shifts in satpy's 2×2 groups as changes in the sharpened channels."""
    from satpy.composites.resolution import SelfSharpenedRGB

    green = xr.ones_like(red)
    return SelfSharpenedRGB("day")([red, green, green]).values


def test_abi_alignment_keeps_sharpened_pixels():
    values = np.random.default_rng(42).uniform(1, 100, (336 + 8, 20)).astype(np.float32)
    red = xr.DataArray(
        da.from_array(values, chunks=(336, -1)), dims=("y", "x"), attrs={"sensor": "abi", "resolution": 500}
    )
    expected = sharpened_rgb(red)
    render._align_abi_bands({"C02": red})
    np.testing.assert_array_equal(sharpened_rgb(red), expected)


def test_abi_chunks_cover_the_same_rows_at_every_resolution():
    def band(resolution, sensor="abi"):
        size = 768 * 500 // resolution
        return xr.DataArray(
            da.zeros((size, size), chunks=(72, -1)),
            dims=("y", "x"),
            attrs={"resolution": resolution, "sensor": sensor},
        )

    bands = {size: band(size) for size in (500, 1000, 2000)}
    mask = band(2000, "other")
    render._align_abi_bands({**bands, "mask": mask})
    assert bands[500].chunks[0][0] == 168
    for size, data in bands.items():
        assert tuple(rows * (size // 500) for rows in data.chunks[0]) == bands[500].chunks[0]
    assert mask.chunks[0][0] == 72


def write_rendering(path, alpha):
    """Write a Rendering of GOES-East's full disk, opaque where ``alpha`` is."""
    import rasterio
    from rasterio.transform import from_bounds

    height = 35786023.0
    half = 0.151872 * height  # the edge of a full disk, in metres of scan angle
    size = alpha.shape[0]
    profile = {
        "driver": "GTiff",
        "width": size,
        "height": size,
        "count": 4,
        "dtype": "uint8",
        "crs": f"+proj=geos +lon_0=-75 +h={height} +sweep=x +ellps=GRS80",
        "transform": from_bounds(-half, -half, half, half, size, size),
    }
    with rasterio.open(path, "w", **profile) as dst:
        dst.write(np.full((3, size, size), 128, np.uint8), [1, 2, 3])
        dst.write(alpha, 4)


def test_a_rendering_that_lacks_part_of_its_disk_says_how_much(tmp_path):
    size = 2100
    # Transparent beyond the Earth's limb, as every Rendering is.
    whole = np.zeros((size, size), np.uint8)
    edge = (np.arange(size) + 0.5) / size * 2 - 1
    whole[np.hypot(edge[None, :], edge[:, None]) < 0.99] = 255
    write_rendering(tmp_path / "whole.tif", whole)
    assert render.missing_share(str(tmp_path / "whole.tif")) == 0.0

    # A quarter of the disk with no value, as in one band of a Disk.
    lacking = whole.copy()
    lacking[size // 2 :, size // 2 :] = 0
    write_rendering(tmp_path / "lacking.tif", lacking)
    assert abs(render.missing_share(str(tmp_path / "lacking.tif")) - 0.25) < 0.01


def test_himawari_reads_unpacked_segments_until_the_writer_finishes(tmp_path, monkeypatch):
    disk = tmp_path / "disk"
    disk.mkdir()
    segments = {"HS_a.DAT": b"first", "HS_b.DAT": b"second"}
    for name, data in segments.items():
        (disk / (name + ".bz2")).write_bytes(bz2.compress(data))
    (disk / ".complete").touch()
    (disk / "HS_c.DAT.bz2.part").touch()
    paths = []

    def read(position, disk_dir, grid_dir, dest, threads):
        paths.append(Path(disk_dir))
        assert {file.name: file.read_bytes() for file in paths[0].iterdir()} == segments
        return {"missing_share": 0.0}

    monkeypatch.setattr(render, "_render", read)
    assert render.render_disk("himawari", str(disk), "", "", 2) == {"missing_share": 0.0}
    assert not paths[0].exists()
    assert len(list(disk.iterdir())) == 4


def test_bad_himawari_segment_fails_before_rendering(tmp_path, monkeypatch):
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    monkeypatch.setattr(render.tempfile, "tempdir", str(scratch))
    (tmp_path / "HS_a.DAT.bz2").write_bytes(b"bad")
    (tmp_path / "HS_b.DAT.bz2").write_bytes(bz2.compress(b"good"))
    monkeypatch.setattr(render, "_render", lambda *args: pytest.fail("rendered a broken Disk"))
    with pytest.raises(OSError):
        render.render_disk("himawari", str(tmp_path), "", "", 2)
    assert not list(scratch.iterdir())


def test_fci_columns_preserve_satpys_sharpening_pairs_after_odd_segments():
    segments = (5, 6, 5)
    width = render.FCI_COLUMNS + 4
    pixels = np.random.default_rng(42).uniform(1, 100, (sum(segments), width)).astype(np.float32)
    red = xr.DataArray(da.from_array(pixels, chunks=(segments, -1)), dims=("y", "x"), attrs={"resolution": 500})
    expected = sharpened_rgb(red)

    render._split_fci_columns(red, render.FCI_COLUMNS)

    assert red.chunksizes["y"] == segments
    assert red.chunksizes["x"] == (render.FCI_COLUMNS, 4)
    np.testing.assert_array_equal(sharpened_rgb(red), expected)


def test_fci_bands_match_red_before_satpy_computes_the_remaining_angles():
    from types import SimpleNamespace

    width = render.FCI_COLUMNS + 4
    area = SimpleNamespace(width=width)
    red = xr.DataArray(da.zeros((10, width), chunks=((5, 5), -1)), dims=("y", "x"))
    clouds = xr.DataArray(da.zeros((3, 5, width // 2), chunks=(1, (2, 3), -1)), dims=("bands", "y", "x"))

    class Scene(dict):
        def finest_area(self):
            return area

        def resample(self, destination, resampler, generate):
            assert destination is area and resampler == "native" and not generate
            assert red.chunksizes["x"] == (render.FCI_COLUMNS, 4)
            assert clouds.chunksizes["x"] == (render.FCI_COLUMNS // 2, 2)
            upsampled = da.zeros((3, 10, width), chunks=(1, (4, 6), red.chunksizes["x"]))
            return Scene(vis_06=red, clouds=xr.DataArray(upsampled, dims=clouds.dims))

        def generate_possible_composites(self, unload):
            assert unload
            assert self["clouds"].chunks == ((1, 1, 1), *self["vis_06"].chunks)
            self.generated = True

    assert render._resample_fci(Scene(vis_06=red, clouds=clouds)).generated


def test_only_full_himawari_disks_load_in_small_aligned_chunks(monkeypatch):
    import dask
    from satpy.utils import normalize_low_res_chunks

    class Scene(dict):
        def load(self, recipes):
            self.chunks = []
            for factor in (1, 2, 4):
                shape = (2200 // factor, 22000 // factor)
                chunk = normalize_low_res_chunks(("auto", "auto"), shape, (1100, 1100), (factor, factor), np.float32)
                self.chunks.append(tuple(n * factor for n in chunk))

        def generate_possible_composites(self, unload):
            assert unload

    band = xr.DataArray(attrs={"area": DISK})
    monkeypatch.setattr(render, "open_disk", lambda *args: Scene(B03=band))
    with dask.config.set({"array.chunk-size": "32MiB"}):
        full = render.load_recipe("himawari", "", "", full_disk=True)
        assert full.chunks == [(1100, 1100)] * 3
        assert dask.config.get("array.chunk-size") == "32MiB"
        normal = render.load_recipe("himawari", "", "")
        assert normal.chunks == [(2200, 3300)] * 3

    # Cross the first new boundary in both directions.
    pixels = np.random.default_rng(42).uniform(1, 100, (1104, 1104)).astype(np.float32)
    red = xr.DataArray(da.from_array(pixels, chunks=normal.chunks[0]), dims=("y", "x"), attrs={"resolution": 500})
    rows, cols = full.chunks[0]
    np.testing.assert_array_equal(sharpened_rgb(red.chunk(y=rows, x=cols)), sharpened_rgb(red))


def test_satellite_angles_use_strips_inside_each_lazy_chunk(monkeypatch):
    from datetime import datetime

    from satpy.modifiers import angles

    orbit = {"satellite_actual_longitude": 0.1, "satellite_actual_latitude": 0.2, "satellite_actual_altitude": 35786023}
    band = xr.DataArray(
        da.zeros(DISK.shape, chunks=DISK.shape, dtype=np.float32),
        dims=("y", "x"),
        attrs={"area": DISK, "start_time": datetime(2026, 11, 10, 18), "orbital_parameters": orbit},
    )
    expected = da.stack([a.data for a in angles.get_angles(band)[:2]])
    original = angles._get_sensor_angles_ndarray
    calls = []

    def record(lons, lats, *args, **kwargs):
        calls.append(lons.shape)
        return original(lons, lats, *args, **kwargs)

    monkeypatch.setattr(angles, "_get_sensor_angles_ndarray", record)
    monkeypatch.setattr(render, "ANGLE_STRIP_PIXELS", 6 * DISK.width)
    with render._sensor_angle_strips():
        actual = da.stack([a.data for a in angles.get_angles(band)[:2]])

    assert angles._get_sensor_angles_ndarray is record
    assert not calls
    assert actual.chunks == expected.chunks
    reference = expected.compute()

    def late_lookup(*args, **kwargs):
        pytest.fail("satpy looked up the angle function after the graph was built")

    monkeypatch.setattr(angles, "_get_sensor_angles_ndarray", late_lookup)
    np.testing.assert_array_equal(actual.compute(), reference, strict=True)
    assert calls == [(6, 20), (6, 20), (6, 20), (2, 20)]


def test_a_failed_render_restores_satpys_angle_function(monkeypatch):
    from satpy.modifiers import angles

    original = angles._get_sensor_angles_ndarray

    def fail(*args, **kwargs):
        assert angles._get_sensor_angles_ndarray is not original
        raise ValueError("unreadable Disk")

    monkeypatch.setattr(render, "load_recipe", fail)
    with pytest.raises(ValueError, match="unreadable Disk"):
        render.render_disk("goes-east", "", "", "", 8)
    assert angles._get_sensor_angles_ndarray is original

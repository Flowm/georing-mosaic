"""Opt-in full Disk pixel check. Run with pytest -s tests/render_pixels.py."""

import tempfile
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pytest
import rasterio
from rasterio.windows import Window

from georing.lights.cog import lights_path
from georing.step import run_step, runtime_env


def render_original_chunks(**kwargs):
    """Use the same Recipe, unpacking and writer with the reader's original chunks."""
    from georing import render

    load = render.load_recipe

    def original(position, disk_dir, grid_dir, *, full_disk):
        return load(position, disk_dir, grid_dir, full_disk=False)

    def native(scene):
        return scene.resample(scene.finest_area(), resampler="native")

    with (
        patch.object(render, "load_recipe", original),
        patch.object(render, "_align_abi_bands", lambda scene: None),
        patch.object(render, "_resample_fci", native),
    ):
        return render.render_disk(**kwargs)


def compare(original, current):
    with rasterio.open(original) as a, rasterio.open(current) as b:
        assert a.profile == b.profile
        assert a.colorinterp == b.colorinterp
        assert a.tags() == b.tags()
        for row in range(0, a.height, 512):
            window = Window(0, row, a.width, min(512, a.height - row))
            np.testing.assert_array_equal(a.read(window=window), b.read(window=window), err_msg=f"from row {row}")


@pytest.mark.parametrize(
    "position, stamp",
    [
        ("goes-east", "20261110T1800Z"),
        ("goes-west", "20261110T1800Z"),
        ("meteosat-0", "20261110T1800Z"),
        ("himawari", "20261110T0600Z"),
    ],
)
def test_full_disk_pixels(position, stamp):
    work = Path("work").resolve()
    disk = work / "comparison" / "disks" / stamp / position
    assert (disk / ".complete").is_file(), f"Missing Comparison Disk at {disk}"
    threads = 8
    env = runtime_env(work / "static", threads, lights_path(work))
    targets = {"original": "render_pixels:render_original_chunks", "current": "georing.render:render_disk"}
    with tempfile.TemporaryDirectory(dir=work) as tmp:
        env.update(TMPDIR=tmp, PYTHONPATH=str(Path(__file__).resolve().parent))
        outputs = {key: Path(tmp) / f"{key}.tif" for key in targets}
        results = {}
        for key, target in targets.items():
            results[key] = run_step(
                "render",
                target,
                env,
                position=position,
                disk_dir=str(disk),
                grid_dir=str(Path(tmp) / "grids"),
                dest=str(outputs[key]),
                threads=threads,
            )
        assert results["original"] == results["current"]
        compare(outputs["original"], outputs["current"])

"""docs/coverage/core.js copies the join's rules from georing.mosaic; these keep the copy true."""

import json
import re
import shutil
import subprocess
from datetime import datetime
from pathlib import Path

import numpy as np
import pytest

from georing import mosaic
from georing.satellites import SATELLITE_SET

CORE = Path(__file__).parent.parent / "docs" / "coverage" / "core.js"
SOURCE = CORE.read_text()


@pytest.mark.parametrize(
    "name",
    [
        "EARTH_RADIUS",
        "SEAM_WIDTH_DEG",
        "MAX_VIEW_ZENITH_DEG",
        "LIMB_FADE_DEG",
        "GLINT_PENALTY_DEG",
        "GLINT_ANGLE_DEG",
        "GLINT_FEATHER",
        "GLINT_WEIGHT",
    ],
)
def test_the_page_uses_the_joins_constants(name):
    match = re.search(rf"const {name} = (.+?);", SOURCE)
    assert match, f"core.js does not define {name}"
    value = json.loads(match.group(1))
    expected = getattr(mosaic, name)
    assert value == (list(expected) if isinstance(expected, tuple) else expected)


def test_the_page_shows_the_satellite_set():
    shown = re.findall(r'position: "([^"]+)", label: "[^"]+", platform: "([^"]+)"', SOURCE)
    assert sorted(shown) == sorted((sat.position, sat.platform) for sat in SATELLITE_SET)


# Runs core.js on the points read from stdin; prints what it makes of each.
HARNESS = """
const C = require(process.argv[1]);
const when = new Date(process.argv[2]);
const points = JSON.parse(require("fs").readFileSync(0, "utf8"));
const sun = C.sunDirection(when);
const rows = points.map(([lat, lon]) => {
  const r = Math.PI / 180, cl = Math.cos(lat * r), sl = Math.sin(lat * r), co = Math.cos(lon * r), so = Math.sin(lon * r);
  const positions = C.SATELLITES.map((s) => C.positions(s, when));
  const angle = positions.map((p) => C.viewAngle(lat, lon, p));
  const penalty = positions.map((p) => C.glintPenalty(cl, sl, co, so, sun, C.satVector(p[1])));
  const share = new Array(angle.length);
  C.shares(angle.map((a) => (a <= C.MAX_VIEW_ZENITH_DEG ? a : NaN)), penalty, share);
  return { angle, penalty, share };
});
const positions = C.SATELLITES.map((s) => [s.position, C.positions(s, when)]);
console.log(JSON.stringify({ sun, positions, rows }));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node.js")
def test_the_page_works_out_view_angles_glint_and_shares_as_the_join_does():
    when = "2026-11-17T14:00:00+00:00"  # a low sun over the Indian Ocean
    rng = np.random.default_rng(0)
    points = np.column_stack([rng.uniform(-80, 80, 300), rng.uniform(-180, 180, 300)]).tolist()
    run = subprocess.run(
        ["node", "-e", HARNESS, str(CORE), when],
        input=json.dumps(points), capture_output=True, text=True, check=True,
    )
    page = json.loads(run.stdout)
    sun = mosaic.sun_direction(datetime.fromisoformat(when))
    np.testing.assert_allclose(page["sun"], sun, atol=1e-9)

    positions = [[tuple(p) for p in pos] for _, pos in page["positions"]]
    for (lat, lon), row in zip(points, page["rows"], strict=True):
        la, lo = np.array([lat]), np.array([lon])
        angles = [float(mosaic.view_angle(la, lo, pos)[0, 0]) for pos in positions]
        penalties = [float(mosaic.glint_penalty(la, lo, sun, *pos[-1])[0, 0]) for pos in positions]
        np.testing.assert_allclose(row["angle"], angles, atol=1e-3)
        np.testing.assert_allclose(row["penalty"], penalties, atol=1e-3)
        seen = [a <= mosaic.MAX_VIEW_ZENITH_DEG for a in angles]
        if not any(seen):
            continue
        # blend's share of each satellite: its colour alone in the red channel.
        for i in range(len(positions)):
            layers = []
            for j, (angle, penalty) in enumerate(zip(angles, penalties, strict=True)):
                rgba = np.zeros((4, 1, 1), np.uint8)
                rgba[3] = 255 if seen[j] else 0
                rgba[0] = 255 if j == i else 0
                layers.append((np.full((1, 1), angle, np.float32), rgba, np.full((1, 1), angle + penalty, np.float32)))
            assert row["share"][i] == pytest.approx(mosaic.blend(layers)[0, 0, 0] / 255, abs=2 / 255)

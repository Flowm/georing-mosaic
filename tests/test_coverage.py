"""docs/coverage/core.js copies best-view selection from georing.mosaic; these keep the copy true."""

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
        "GLINT_WEIGHT",
        "HAZE_START",
        "HAZE_DEG_PER_UNIT",
        "HAZE_SUN_FLOOR_DEG",
        "PENALTY_SUN_ZENITH_DEG",
        "HAZE_PHASE",
        "HAZE_PHASE_SUN_DEG",
        "HAZE_HOT_SPOT_DEG",
        "HAZE_FORWARD_DEG",
        "HAZE_FACING",
        "HAZE_FACING_DEG",
        "HAZE_FACING_SUN_DEG",
        "HAZE_FACING_WATER_DEG",
        "PENALTY_FEATHER_CAP_DEG",
        "PENALTY_SHARED_FEATHER",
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


def test_the_page_puts_goes_where_the_join_does():
    # GOES Renderings carry no position tags, so the join has the grid's alone.
    for position, grid in (("goes-west", -137.0), ("goes-east", -75.0)):
        entry = re.search(rf'position: "{position}".*?grid: \[([^,]+), (\d+)\], actual: (\w+)', SOURCE)
        assert entry and float(entry.group(1)) == grid and entry.group(3) == "null"
        assert mosaic.positions_from({"lon_0": grid, "h": float(entry.group(2))}, {}) == [
            (grid, float(entry.group(2)), 0.0)
        ]


def test_the_page_ranks_each_satellite_by_its_pixel_as_the_join_does():
    coarse = dict(re.findall(r'position: "([^"]+)".*?coarse: ([\d.]+)', SOURCE))
    for sat in SATELLITE_SET:
        assert float(coarse.get(sat.position, 1)) == sat.pixel_km


# Runs core.js on the points read from stdin; prints what it makes of each.
HARNESS = """
const C = require(process.argv[1]);
const when = new Date(process.argv[2]);
const points = JSON.parse(require("fs").readFileSync(0, "utf8"));
const sun = C.sunDirection(when);
const rows = points.map(([lat, lon, water]) => {
  const r = Math.PI / 180, cl = Math.cos(lat * r), sl = Math.sin(lat * r), co = Math.cos(lon * r), so = Math.sin(lon * r);
  const positions = C.SATELLITES.map((s) => C.positions(s, when));
  const angle = positions.map((p) => C.viewAngle(lat, lon, p));
  const penalty = positions.map((p, i) => C.viewPenalty(cl, sl, co, so, sun, C.satVector(p[1]), angle[i], water));
  const share = new Array(angle.length);
  const weight = C.penaltyWeight(cl * (sun[0] * co + sun[1] * so) + sun[2] * sl);
  C.shares(angle.map((a) => (a <= C.MAX_VIEW_ZENITH_DEG ? a : NaN)), penalty, share, weight);
  return { angle, penalty, share, weight };
});
const positions = C.SATELLITES.map((s) => [s.position, C.positions(s, when)]);
console.log(JSON.stringify({ sun, positions, rows }));
"""


def test_the_page_works_out_view_angles_glint_and_shares_as_the_join_does():
    # Not skipped without Node: this is what keeps the page's copy true.
    assert shutil.which("node"), "Node.js is needed to run docs/coverage/core.js against the join"
    when = "2026-11-17T14:00:00+00:00"  # a low sun over the Indian Ocean
    rng = np.random.default_rng(0)
    sun = mosaic.sun_direction(datetime.fromisoformat(when))
    points = np.column_stack(
        [rng.uniform(-80, 80, 300), rng.uniform(-180, 180, 300), rng.choice([0.0, 0.4, 1.0], 300)]
    ).tolist()
    # And some where the selections by day and by night are mixed.
    lat, lon = rng.uniform(-80, 80, 20000), rng.uniform(-180, 180, 20000)
    la, lo = np.radians(lat), np.radians(lon)
    weight = mosaic.penalty_weight(np.cos(la) * (sun[0] * np.cos(lo) + sun[1] * np.sin(lo)) + sun[2] * np.sin(la))
    twilight = np.flatnonzero((weight > 0) & (weight < 1))[:30]
    assert len(twilight) == 30
    points += [[float(lat[k]), float(lon[k]), 1.0] for k in twilight]
    run = subprocess.run(
        ["node", "-e", HARNESS, str(CORE), when],
        input=json.dumps(points),
        capture_output=True,
        text=True,
        check=True,
    )
    page = json.loads(run.stdout)
    np.testing.assert_allclose(page["sun"], sun, atol=1e-9)

    positions = [[tuple(p) for p in pos] for _, pos in page["positions"]]
    for (lat, lon, water), row in zip(points, page["rows"], strict=True):
        la, lo = np.array([lat]), np.array([lon])
        angles = [float(mosaic.view_angle(la, lo, pos)[0, 0]) for pos in positions]
        sun_up = mosaic._up_dot(la, lo, sun)
        elevation = np.degrees(np.arcsin(sun_up.clip(-1, 1)))
        penalties = [
            float(
                mosaic.view_penalty(
                    la,
                    lo,
                    np.full((1, 1), a, np.float32),
                    sun,
                    sun_up,
                    elevation,
                    pos[-1],
                    water=np.full((1, 1), water, np.float32),
                )[0, 0]
            )
            for a, pos in zip(angles, positions, strict=True)
        ]
        np.testing.assert_allclose(row["angle"], angles, atol=1e-3)
        # The join works in float32; the haze index divides by the sine of a low sun.
        np.testing.assert_allclose(row["penalty"], penalties, atol=1e-3, rtol=1e-3)
        seen = [a <= mosaic.MAX_VIEW_ZENITH_DEG for a in angles]
        if not any(seen):
            continue
        weight = mosaic.penalty_weight(sun_up)
        assert row["weight"] == pytest.approx(float(weight[0, 0]), abs=1e-5)
        # The join's share of each satellite: its colour alone in the red
        # channel, by day and by night mixed.
        for i in range(len(positions)):
            by = {"day": [], "night": []}
            for j, (angle, penalty) in enumerate(zip(angles, penalties, strict=True)):
                rgba = np.zeros((4, 1, 1), np.uint8)
                rgba[3] = 255 if seen[j] else 0
                rgba[0] = 255 if j == i else 0
                zenith = np.full((1, 1), angle, np.float32)
                rank = mosaic.seam_rank(zenith, mosaic.PIXEL_KM[page["positions"][j][0]])
                by["day"].append((zenith, rgba, rank + penalty, np.full((1, 1), penalty, np.float32)))
                by["night"].append((zenith, rgba, rank, np.zeros((1, 1), np.float32)))
            joined = mosaic.mix(mosaic.blend(by["night"]), mosaic.blend(by["day"]), weight)
            assert row["share"][i] == pytest.approx(joined[0, 0, 0] / 255, abs=2 / 255)


def test_cursor_reports_the_selection_in_use():
    # Run the page's actual readout against the same core as the map.
    script = CORE.with_name("index.html").read_text()
    readout = script[script.index("  function updateReadout()") : script.index("  // ----- update loop")]
    helpers = script[script.index("  const fmtLat") : script.index("  function buildChips")]
    setup = """
const C = require(process.argv[1]), SATS = C.SATELLITES, N = SATS.length, RAD = Math.PI / 180;
const state = {cursor: {lat: 0, lon: 60}, enabled: SATS.map(() => true), glint: true, band: 'red'};
const variant = () => !state.glint;
const fields = {}, $ = id => fields[id] ??= {};
const when = new Date("2026-12-09T00:00:00Z");
const last = {when, sun: C.sunDirection(when), pos: SATS.map(s => C.positions(s, when)),
              g: {step: 360, W: 1, H: 1, land: [0]}};
"""
    check = """
updateReadout();
const night = fields.readout.innerHTML;
last.sun = [Math.sin(3 * RAD), Math.cos(3 * RAD), 0];
state.cursor.lon = 0;
updateReadout();
console.log(JSON.stringify({night, fields}));
"""
    run = subprocess.run(
        ["node", "-e", setup + helpers + readout + check, str(CORE)], capture_output=True, text=True, check=True
    )
    data = json.loads(run.stdout)
    assert "68.1°</td><td></td><td></td><td>68.1°" in data["night"]
    assert data["fields"]["pixelRankLabel"]["textContent"] == "Night rank"
    assert data["fields"]["rankLabel"]["textContent"] == "Day rank"
    assert "day 50." in data["fields"]["where"]["textContent"]

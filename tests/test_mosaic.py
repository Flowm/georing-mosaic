import numpy as np
import pytest

from georing.mosaic import (
    GLINT_PENALTY_DEG,
    _up_dot,
    blend,
    glint_penalty,
    haze_penalty,
    scattering_angles,
    seam_rank,
    sun_direction,
    view_zenith,
)

HEIGHT = 35786023.0
EAST, WEST = -75.2, -137.0


def layer(colour: int, zenith: np.ndarray, penalty: float = 0.0) -> tuple[np.ndarray, ...]:
    rgba = np.zeros((4, *zenith.shape), dtype=np.uint8)
    rgba[0], rgba[3] = colour, 255
    return zenith, rgba, zenith + penalty, np.full_like(zenith, penalty)


def test_view_zenith_is_zero_below_the_satellite_and_90_at_the_limb():
    zenith = view_zenith(np.array([0.0]), np.array([EAST, EAST + 81.3]), EAST, HEIGHT)
    assert zenith[0, 0] == pytest.approx(0, abs=1e-3)
    assert zenith[0, 1] == pytest.approx(90, abs=0.1)


def test_the_india_seam_is_viewed_at_about_80_degrees_from_both_sides():
    meteosat = view_zenith(np.array([0.0]), np.array([70.35]), 0.0, HEIGHT)
    himawari = view_zenith(np.array([0.0]), np.array([70.35]), 140.7, HEIGHT)
    assert meteosat[0, 0] == pytest.approx(himawari[0, 0], abs=1e-3)
    assert 78 < meteosat[0, 0] < 85  # inside the default limit


def test_a_satellite_off_the_equator_sees_the_far_side_more_slantwise():
    # Meteosat-9 at 6.5 S, as on 2026-11-15 at 18:00.
    below = view_zenith(np.array([-6.5]), np.array([46.1]), 46.1, HEIGHT, sat_lat=-6.5)
    assert below[0, 0] == pytest.approx(0, abs=1e-3)
    north = np.array([70.0])
    assert (
        view_zenith(north, np.array([46.1]), 46.1, HEIGHT, sat_lat=-6.5)[0, 0]
        > view_zenith(north, np.array([46.1]), 46.1, HEIGHT)[0, 0] + 5
    )


def test_a_3_km_pixel_ranks_as_a_1_km_one_seen_as_large():
    zenith = np.array([0.0, 30.0, 60.0], np.float32)
    assert seam_rank(zenith, 1.0) is zenith
    rank = seam_rank(zenith, 3.0)
    assert rank[0] == pytest.approx(70.53, abs=0.01)  # arccos(1/3)
    assert np.cos(np.radians(rank)) == pytest.approx(np.cos(np.radians(zenith)) / 3, abs=1e-6)


def test_blend_takes_the_steeper_view_and_feathers_only_at_the_seam():
    lon = np.array([-110.0, (EAST + WEST) / 2, -102.0])
    lat = np.array([0.0])
    out = blend(
        [
            layer(200, view_zenith(lat, lon, EAST, HEIGHT)),
            layer(100, view_zenith(lat, lon, WEST, HEIGHT)),
        ]
    )
    assert out[0, 0].tolist() == [100, 150, 200]
    assert out[3, 0].tolist() == [255, 255, 255]


def test_blend_feather_ends_where_the_views_differ_by_the_seam_width():
    near = np.full((1, 1), 30.0, dtype=np.float32)
    out = blend([layer(200, near), layer(100, near + 5.0)])
    assert out[0, 0, 0] == 200


def test_a_satellite_without_data_leaves_the_pixel_to_its_neighbour():
    steep, shallow = np.full((1, 2), 20.0, np.float32), np.full((1, 2), 60.0, np.float32)
    hole = layer(200, steep)
    hole[1][3, 0, 0] = 0
    out = blend([hole, layer(100, shallow)])
    assert out[0, 0].tolist() == [100, 200]
    assert out[3, 0].tolist() == [255, 255]


def test_a_satellite_crossing_its_limit_leaves_no_step_in_colour():
    # One satellite's view goes past the limit while its neighbour, just
    # steeper, stays: its share must fade out, not stop at the limit.
    going = np.arange(83.0, 86.0, 0.05, dtype=np.float32)[None, :]
    past = layer(200, going)
    past[1][3][going > 85.0] = 0  # beyond the limit a Rendering is read as transparent
    out = blend([past, layer(100, np.full_like(going, 83.5))])[0, 0].astype(int)
    assert out[0] > 140 and out[-1] == 100
    assert np.abs(np.diff(out)).max() <= 5


def test_a_view_into_the_suns_reflection_gives_way_to_a_neighbour_without():
    steep, shallow = np.full((1, 1), 30.0, np.float32), np.full((1, 1), 45.0, np.float32)
    assert blend([layer(200, steep, penalty=20.0), layer(100, shallow)])[0, 0, 0] == 100
    # Alone, the satellite keeps its glint.
    assert blend([layer(200, steep, penalty=20.0)])[0, 0, 0] == 200


def test_where_glint_moved_the_seam_the_glint_fades_out_instead_of_ending_at_an_edge():
    def red(glint_zenith: float, clear_zenith: float) -> int:
        glint = layer(200, np.full((1, 1), glint_zenith, np.float32), penalty=20.0)
        return int(blend([glint, layer(100, np.full((1, 1), clear_zenith, np.float32))])[0, 0, 0])

    # Where the ranks are equal, the view without glint already counts most.
    assert red(30.0, 50.0) == 117
    # Ahead by twice the Seam width, the glinting view still shares the pixel.
    assert 100 < red(30.0, 60.0) < 200
    # Where the view without glint ranks lower, the glint stays out as before.
    assert red(30.0, 44.0) == 100


def test_two_views_that_both_carry_a_penalty_blend_over_a_wider_seam():
    # Two hazy views 10 degrees of rank apart: a 5-degree Seam keeps them
    # apart, a quarter of a 100-degree penalty more blends them.
    near, far = np.full((1, 1), 60.0, np.float32), np.full((1, 1), 70.0, np.float32)
    clear = blend([layer(200, near), layer(100, far)])[0, 0, 0]
    hazy = blend([layer(200, near, penalty=100.0), layer(100, far, penalty=100.0)])[0, 0, 0]
    assert clear == 200
    assert 100 < hazy < 200


def test_between_two_hazy_views_the_seam_is_as_wide_on_either_side():
    def share_of_hazier(lead: float) -> float:
        # The hazier view (65 degrees of penalty) ``lead`` degrees of rank
        # behind the other (40), or ahead of it where negative.
        less = layer(0, np.full((1, 1), 50.0, np.float32), penalty=40.0)
        more = layer(255, np.full((1, 1), 25.0 + lead, np.float32), penalty=65.0)
        return blend([less, more])[0, 0, 0] / 255

    # As far behind as the other is ahead, it keeps as much as the other does.
    for lead in (5.0, 15.0, 25.0):
        assert share_of_hazier(lead) == pytest.approx(1 - share_of_hazier(-lead), abs=0.01)
    assert 0.05 < share_of_hazier(15.0) < 0.45


def test_the_sun_stands_over_the_tropic_of_capricorn_in_december():
    from datetime import datetime

    sun = sun_direction(datetime.fromisoformat("2026-12-21T12:00:00+00:00"))
    assert np.degrees(np.arcsin(sun[2])) == pytest.approx(-23.4, abs=0.1)
    assert np.degrees(np.arctan2(sun[1], sun[0])) == pytest.approx(0.0, abs=1.0)  # noon at Greenwich


def test_the_glint_penalty_is_full_at_the_suns_reflection_and_none_far_from_it():
    from datetime import datetime

    sun = sun_direction(datetime.fromisoformat("2026-03-20T12:00:00+00:00"))  # overhead at 0 N, 0 E
    lat, lon = np.array([0.0]), np.array([0.0, 60.0])
    # Seen from overhead: the reflection; from 60 E: far off it.
    glint, _ = scattering_angles(lat, lon, sun, _up_dot(lat, lon, sun), 0.0, HEIGHT)
    penalty = glint_penalty(glint)[0]
    assert penalty[0] == pytest.approx(GLINT_PENALTY_DEG)
    assert penalty[1] == 0.0


def haze_for(lat, lon, zenith, sun, sat_lon, height, water=0.0):
    sun_up = _up_dot(lat, lon, sun)
    _, phase = scattering_angles(lat, lon, sun, sun_up, sat_lon, height)
    return haze_penalty(zenith, phase, np.degrees(np.arcsin(sun_up.clip(-1, 1))), water)


def test_a_slanted_view_under_a_low_sun_counts_as_hazy():
    from datetime import datetime

    sun = sun_direction(datetime.fromisoformat("2026-03-20T12:00:00+00:00"))  # overhead at 0 N, 0 E
    lat = np.array([0.0])
    lon = np.array([0.0, 40.0, 50.0, 55.0])
    zenith = view_zenith(lat, lon, 0.0, HEIGHT)
    haze = haze_for(lat, lon, zenith, sun, 0.0, HEIGHT)[0]
    # Straight down under the sun: no haze. 40 E: a 46 degree view, the sun at 50: none.
    assert haze[0] == 0.0 and haze[1] == 0.0
    # 50 E and 55 E: views of 57 and 63 degrees as the sun sinks to 40 and 35, the
    # sun behind the satellite: hazy, and hazier further out.
    assert 10.0 < haze[2] < haze[3]
    # 55 E from a satellite overhead there: a steep view, no haze.
    assert haze_for(lat, lon[3:4], view_zenith(lat, lon[3:4], 55.0, HEIGHT), sun, 55.0, HEIGHT)[0, 0] == 0.0


def test_the_penalties_hold_wherever_the_recipe_shows_its_day_layer():
    from importlib.resources import files

    import yaml

    from georing.mosaic import PENALTY_SUN_ZENITH_DEG, penalty_weight

    # The TwilightCompositor's blend: the day layer comes in at a sun zenith of lim_high.
    recipe = yaml.safe_load(
        (files("georing") / "satpy" / "composites" / "visir.yaml").read_text().replace("!!python/name:", "")
    )["composites"]["georing"]
    assert PENALTY_SUN_ZENITH_DEG[1] == recipe["lim_high"]
    weight = penalty_weight(np.sin(np.radians([1.9, 3.0, 4.1])))
    assert weight[0] == 0.0 and 0.0 < weight[1] < 1.0 and weight[2] == 1.0


def test_the_blends_by_day_and_by_night_mix_by_weight_and_keep_what_either_covers():
    from georing.mosaic import mix

    night, day = np.zeros((4, 1, 3), np.uint8), np.zeros((4, 1, 3), np.uint8)
    night[0], night[3] = 100, 255
    day[0], day[3] = 200, 255
    day[3, 0, 2] = 0  # the day's blend sees nothing there
    out = mix(night, day, np.array([[0.0, 0.25, 1.0]], np.float32))
    assert out[0, 0].tolist() == [100, 125, 100]
    assert out[3, 0].tolist() == [255, 255, 255]


def test_a_view_facing_a_high_sun_counts_as_hazier_over_water():
    from datetime import datetime

    sun = sun_direction(datetime.fromisoformat("2026-03-20T12:00:00+00:00"))  # overhead at 0 N, 0 E
    lat, lon = np.array([0.0]), np.array([30.0])
    # From 100 E the view at 30 E runs east, away from a sun 60 degrees up in the west: a
    # phase of about 108 degrees, short of the facing ramp over land, within it over water.
    zenith = view_zenith(lat, lon, 100.0, HEIGHT)
    land = haze_for(lat, lon, zenith, sun, 100.0, HEIGHT)[0, 0]
    sea = haze_for(lat, lon, zenith, sun, 100.0, HEIGHT, water=np.ones((1, 1)))[0, 0]
    assert sea > land + 10.0
    assert haze_for(lat, lon, zenith, sun, 100.0, HEIGHT, water=np.zeros((1, 1)))[0, 0] == land


def test_the_water_share_is_blurred_across_the_coast(tmp_path):
    import rasterio
    from rasterio.transform import from_origin

    from georing.mosaic import water_at, water_share

    mask = np.zeros((180, 360), dtype=np.uint8)
    mask[:, :180] = 100  # land west of 0 E, sea east of it
    path = tmp_path / "mask.tif"
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        width=360,
        height=180,
        count=1,
        dtype="uint8",
        crs="EPSG:4326",
        transform=from_origin(-180, 90, 1, 1),
    ) as dst:
        dst.write(mask, 1)
    share = water_share(str(path))
    water = water_at(share, np.array([0.0]), np.array([-90.0, -0.05, 0.05, 90.0]))[0]
    assert water[0] == pytest.approx(0, abs=1e-3) and water[3] == pytest.approx(1, abs=1e-3)
    assert 0.2 < water[1] < 0.5 < water[2] < 0.8

    with rasterio.open(
        tmp_path / "half.tif",
        "w",
        driver="GTiff",
        width=180,
        height=180,
        count=1,
        dtype="uint8",
        crs="EPSG:4326",
        transform=from_origin(0, 90, 1, 1),
    ) as dst:
        dst.write(mask[:, 180:], 1)
    with pytest.raises(ValueError, match="does not span the world"):
        water_share(str(tmp_path / "half.tif"))


def test_a_pixel_no_satellite_sees_stays_transparent():
    empty = layer(200, np.full((1, 1), 20.0, np.float32))
    empty[1][3] = 0
    assert blend([empty, empty])[:, 0, 0].tolist() == [0, 0, 0, 0]


# -- the join and encode steps, on two small Disks ---------------------------


def write_render(path, lon_0: float, red: int, tags: dict | None = None) -> str:
    """Write a 220 px full-disk render of one colour, as the render step's lossless copy."""
    import rasterio
    from rasterio.transform import from_origin

    crs = {"proj": "geos", "lon_0": lon_0, "h": HEIGHT, "a": 6378137, "b": 6356752.3, "sweep": "x", "units": "m"}
    rgba = np.zeros((4, 220, 220), dtype=np.uint8)
    rgba[0], rgba[3] = red, 255
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        width=220,
        height=220,
        count=4,
        dtype="uint8",
        crs=crs,
        transform=from_origin(-5.5e6, 5.5e6, 50e3, 50e3),
    ) as dst:
        dst.write(rgba)
        dst.update_tags(**(tags or {}))
    return str(path)


def pixel(src, lon: float, lat: float = 0.0) -> list[int]:
    from pyproj import Transformer

    x, y = Transformer.from_crs("EPSG:4326", src.crs, always_xy=True).transform(lon, lat)
    return next(src.sample([(x, y)])).tolist()


def test_two_disks_are_joined_at_their_seam_and_published_on_the_web_tile_grid(tmp_path):
    import rasterio

    from georing.mosaic import encode_mosaic, join_renderings

    renders = {
        "goes-east": write_render(tmp_path / "east.tif", EAST, 200),
        "goes-west": write_render(tmp_path / "west.tif", WEST, 100),
    }
    joined = str(tmp_path / "joined.tif")
    # Night over the Pacific, so that no glint moves the Seam.
    join_renderings(renders, joined, slot="2026-11-10T06:00:00+00:00", threads=2, zoom=3)

    with rasterio.open(joined) as src:
        assert src.tags()["GEORING_DISKS"] == "goes-east,goes-west"
        assert (src.width, src.height) == (2048, 2048)
        assert pixel(src, EAST) == [200, 0, 0, 255]
        assert pixel(src, WEST) == [100, 0, 0, 255]
        seam = pixel(src, (EAST + WEST) / 2)
        assert 140 <= seam[0] <= 160 and seam[3] == 255  # feathered
        assert pixel(src, -112.0)[0] == 100  # outside the Seam, the steeper view alone
        assert pixel(src, 60.0)[3] == 0  # no satellite sees India
        assert pixel(src, EAST, 84.0)[3] == 0  # beyond the limb

    published = str(tmp_path / "mosaic.tif")
    encode_mosaic(joined, published, threads=2, zoom=3)  # checks its own tile layout

    with rasterio.open(published) as src:
        assert [src.width, *(src.width // f for f in src.overviews(1))] == [2048, 1024, 512]
        assert src.compression.value == "WEBP"
        assert abs(pixel(src, EAST)[0] - 200) <= 6 and pixel(src, 60.0)[3] == 0


def test_each_pixel_comes_from_the_satellite_whose_pixel_is_finest_there(tmp_path):
    import rasterio

    from georing.mosaic import join_renderings

    renders = {
        "meteosat-0": write_render(tmp_path / "zero.tif", 0.0, 200),
        "meteosat-iodc": write_render(tmp_path / "iodc.tif", 45.5, 100),
    }
    joined = str(tmp_path / "joined.tif")
    # Night over the Indian Ocean, so that no glint moves the Seam.
    join_renderings(renders, joined, slot="2026-11-10T18:00:00+00:00", threads=2, zoom=3)

    with rasterio.open(joined) as src:
        # Halfway, at 22.75E, both see as steeply; MTG-I1's 1 km pixels win
        # there and beyond, until its view is so slanted that they are as large
        # as Meteosat-9's 3 km (about 60E at the equator).
        assert pixel(src, 10.0) == [200, 0, 0, 255]
        assert pixel(src, 35.0) == [200, 0, 0, 255]
        assert pixel(src, 72.0) == [100, 0, 0, 255]


def test_by_day_the_join_reads_the_sea_from_the_land_mask(tmp_path):
    import rasterio
    from rasterio.transform import from_origin

    from georing.mosaic import join_renderings

    renders = {
        "meteosat-0": write_render(tmp_path / "zero.tif", 0.0, 200),
        "meteosat-iodc": write_render(tmp_path / "iodc.tif", 45.5, 100),
    }
    # At 05:00 on the equinox MTG-I1 sees 32 E facing a sun 15 degrees up in
    # the east: short of the facing ramp over land, within it over the sea,
    # where Meteosat-9's steep view takes most of the place.
    red = {}
    for name, value in (("land", 100), ("sea", 0)):
        mask = str(tmp_path / f"{name}.tif")
        with rasterio.open(
            mask,
            "w",
            driver="GTiff",
            width=360,
            height=180,
            count=1,
            dtype="uint8",
            crs="EPSG:4326",
            transform=from_origin(-180, 90, 1, 1),
        ) as dst:
            dst.write(np.full((1, 180, 360), value, dtype=np.uint8))
        joined = str(tmp_path / f"joined-{name}.tif")
        join_renderings(renders, joined, slot="2026-03-20T05:00:00+00:00", threads=2, zoom=3, land_mask=mask)
        with rasterio.open(joined) as src:
            red[name] = pixel(src, 32.0)[0]
    assert red["land"] == 200 and red["sea"] <= 130


def test_by_night_the_join_ranks_by_pixel_size_alone(tmp_path):
    import rasterio
    from rasterio.transform import from_origin

    from georing.mosaic import join_renderings

    renders = {
        "meteosat-0": write_render(tmp_path / "zero.tif", 0.0, 200),
        "meteosat-iodc": write_render(tmp_path / "iodc.tif", 45.5, 100),
    }
    mask = str(tmp_path / "sea.tif")
    with rasterio.open(
        mask,
        "w",
        driver="GTiff",
        width=360,
        height=180,
        count=1,
        dtype="uint8",
        crs="EPSG:4326",
        transform=from_origin(-180, 90, 1, 1),
    ) as dst:
        dst.write(np.zeros((1, 180, 360), dtype=np.uint8))
    # The sea at 32 E that Meteosat-9 takes at 05:00 (above) is MTG-I1's at
    # 03:00, the sun 15 degrees below the horizon: its 1 km pixel is finer.
    joined = str(tmp_path / "joined.tif")
    join_renderings(renders, joined, slot="2026-03-20T03:00:00+00:00", threads=2, zoom=3, land_mask=mask)
    with rasterio.open(joined) as src:
        assert pixel(src, 32.0)[0] == 200


def test_a_position_is_taken_from_the_tags_only_if_all_three_are_there():
    from georing.mosaic import positions_from

    grid = {"lon_0": 45.5, "h": HEIGHT}
    tags = {"GEORING_SATELLITE_LON": "46.1", "GEORING_SATELLITE_HEIGHT": "35785831", "GEORING_SATELLITE_LAT": "-8.5"}
    assert positions_from(grid, tags) == [(45.5, HEIGHT, 0.0), (46.1, 35785831.0, -8.5)]
    assert positions_from(grid, {k: v for k, v in tags.items() if k != "GEORING_SATELLITE_LAT"}) == [
        (45.5, HEIGHT, 0.0)
    ]


@pytest.mark.parametrize("shift_px, aligned", [(0, True), (1, False)])
def test_a_mosaic_off_the_web_tile_grid_is_refused(tmp_path, shift_px, aligned):
    import rasterio
    from rasterio.transform import from_origin

    from georing.mosaic import HALF_WORLD, TILE, check_tile_grid

    size = 2 * HALF_WORLD / TILE
    path = str(tmp_path / "level0.tif")
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        width=TILE,
        height=TILE,
        count=1,
        dtype="uint8",
        crs="EPSG:3857",
        tiled=True,
        blockxsize=TILE,
        blockysize=TILE,
        transform=from_origin(-HALF_WORLD + shift_px * size, HALF_WORLD, size, size),
    ) as dst:
        dst.write(np.zeros((1, TILE, TILE), np.uint8))
    if aligned:
        check_tile_grid(path)
    else:
        with pytest.raises(RuntimeError, match="not aligned"):
            check_tile_grid(path)


def test_the_join_takes_a_satellite_where_it_actually_was(tmp_path):
    import rasterio

    from georing.mosaic import join_renderings, satellite_positions

    at_equator = write_render(tmp_path / "nominal.tif", 45.5, 100)
    south = write_render(
        tmp_path / "south.tif",
        45.5,
        100,
        tags={"GEORING_SATELLITE_LON": "45.5", "GEORING_SATELLITE_HEIGHT": str(HEIGHT), "GEORING_SATELLITE_LAT": "-10"},
    )
    assert satellite_positions(at_equator) == [(45.5, HEIGHT, 0.0)]
    assert satellite_positions(south) == [(45.5, HEIGHT, 0.0), (45.5, HEIGHT, -10.0)]
    for path, far_north_seen in ((at_equator, True), (south, False)):
        joined = str(tmp_path / "joined.tif")
        join_renderings({"meteosat-iodc": path}, joined, slot="2026-11-15T18:00:00+00:00", threads=2, zoom=3)
        with rasterio.open(joined) as src:
            # 74N is seen at 83 degrees from the equator, at 93 from 10 S: the
            # satellite did not see it. 74S at 83 and at 72: seen. 78S at 87 and
            # at 78: the satellite saw it, but its grid holds nothing there.
            assert (pixel(src, 45.5, 74.0)[3] == 255) is far_north_seen
            assert pixel(src, 45.5, -74.0)[3] == 255
            assert pixel(src, 45.5, -78.0)[3] == 0


def test_a_mosaic_cannot_skip_a_web_tile_level(tmp_path):
    import rasterio
    from rasterio.transform import from_origin

    from georing.mosaic import HALF_WORLD, TILE, check_tile_grid

    path = tmp_path / "skipped.tif"
    width = TILE * 4
    size = 2 * HALF_WORLD / width
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        width=width,
        height=width,
        count=1,
        dtype="uint8",
        crs="EPSG:3857",
        tiled=True,
        blockxsize=TILE,
        blockysize=TILE,
        transform=from_origin(-HALF_WORLD, HALF_WORLD, size, size),
    ) as dst:
        dst.build_overviews([4])
    with pytest.raises(RuntimeError, match="overview factors"):
        check_tile_grid(path)


def test_a_gap_keeps_a_lower_ranked_view_in_contention():
    from georing.mosaic import _blend_layers, _read_layers, _View

    near = np.full((1, 2), 20.0, np.float32)
    far = near + 30
    views = [_View("near", near, near), _View("far", far, far), _View("last", far + 10, far + 10)]
    first = layer(200, near)[1]
    first[3, 0, 1] = 0
    images = {"near": first, "far": layer(100, far)[1]}
    day = np.array([[0, 1]], np.float32)
    layers = _read_layers(views, day, images.__getitem__)  # reading "last" would fail
    assert _blend_layers(layers, day)[0, 0].tolist() == [200, 100]


def test_scattering_angles_agree_with_the_view_vector():
    from datetime import UTC, datetime

    lat, lon = np.arange(-60, 61, 10), np.arange(-30, 121, 10)
    sun = sun_direction(datetime(2026, 11, 17, 8, tzinfo=UTC))
    glint, phase = scattering_angles(lat, lon, sun, _up_dot(lat, lon, sun), 46.1, HEIGHT, -7)
    la, lo = np.meshgrid(np.radians(lat), np.radians(lon), indexing="ij")
    up = np.stack([np.cos(la) * np.cos(lo), np.cos(la) * np.sin(lo), np.sin(la)], axis=-1)
    a, b = np.radians([-7, 46.1])
    sat = (1 + HEIGHT / 6378137) * np.array([np.cos(a) * np.cos(b), np.cos(a) * np.sin(b), np.sin(a)])
    view = sat - up
    view /= np.linalg.norm(view, axis=-1, keepdims=True)
    reflection = 2 * (up @ sun)[..., None] * up - sun
    np.testing.assert_allclose(np.cos(np.radians(phase)), view @ sun, atol=1e-6)
    np.testing.assert_allclose(np.cos(np.radians(glint)), (view * reflection).sum(axis=-1), atol=1e-6)


def test_reduced_join_reads_a_full_size_rendering(tmp_path):
    """The centre of a bright patch survives a warp larger than GDAL's memory budget."""
    import rasterio
    from pyproj import Transformer
    from rasterio.transform import from_origin
    from rasterio.windows import Window

    from georing.mosaic import join_renderings

    path = tmp_path / "himawari.tif"
    crs = {"proj": "geos", "lon_0": 140.7, "h": HEIGHT, "a": 6378137, "b": 6356752.3, "sweep": "y", "units": "m"}
    # A full-size but sparse Disk. Only the patch at 85 E, 5 S takes space.
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        width=22000,
        height=22000,
        count=4,
        dtype="uint8",
        tiled=True,
        sparse_ok=True,
        crs=crs,
        transform=from_origin(-5.5e6, 5.5e6, 500, 500),
    ) as disk:
        x, y = Transformer.from_crs("EPSG:4326", disk.crs, always_xy=True).transform(85, -5)
        row, col = disk.index(x, y)
        disk.write(np.full((4, 256, 256), 255, np.uint8), window=Window(col - 128, row - 128, 256, 256))

    joined = str(tmp_path / "joined.tif")
    join_renderings({"himawari": str(path)}, joined, "2026-11-17T14:00:00+00:00", threads=2, zoom=5)
    with rasterio.open(joined) as src:
        assert pixel(src, 85, -5) == [255] * 4


def test_grid_reach_keeps_the_last_pixel_at_the_view_angle_limit():
    from georing import mosaic as m

    # On the equator the longitude at the cutoff is the
    # view angle less the angle at the satellite (sine rule).
    limit = np.radians(m.MAX_VIEW_ZENITH_DEG)
    cutoff = np.degrees(limit - np.arcsin(m.EARTH_RADIUS / (m.EARTH_RADIUS + HEIGHT) * np.sin(limit)))
    lat = np.arange(-8, 9, dtype=float)
    orbit = (0.0, HEIGHT, 0.0)
    for offset in (-0.0001, 0.0, 0.0001):
        lon = cutoff + offset + np.arange(17)
        visible = view_zenith(lat, lon, *orbit).min() <= m.MAX_VIEW_ZENITH_DEG
        assert visible == (offset <= 0)
        assert m._grid_reaches(lat, lon, orbit) == visible


def test_grid_reach_matches_full_grid_including_the_date_line():
    from georing import mosaic as m

    rng = np.random.default_rng(42)
    for lon, height, lat in [(-137, 35786023, 0), (140.7, 35785863, 0), (45.5, 35785831, 0)]:
        for _ in range(100):
            y = np.linspace(*rng.uniform(-85, 85, 2), 19)
            x = np.linspace(*rng.uniform(-180, 180, 2), 29)
            orbit = lon, height, lat
            assert m._grid_reaches(y, x, orbit) == (m.view_zenith(y, x, *orbit).min() <= m.MAX_VIEW_ZENITH_DEG)


@pytest.mark.parametrize("with_water", [False, True])
def test_seam_strips_match_the_whole_chunk_across_twilight(monkeypatch, with_water):
    from georing import mosaic

    lat = np.linspace(20, -20, 17)
    lon = np.linspace(-110, -102, 9)
    orbits = {"goes-east": [(EAST, HEIGHT, 0.0)], "goes-west": [(WEST, HEIGHT, 0.0)]}
    # Sun above the north pole gives strips of day, twilight and night.
    sun = np.array([0.0, 0.0, 1.0])
    monkeypatch.setattr(mosaic, "WATER_GRID_DEG", 18.0)
    water = np.linspace(0, 1, 200, dtype=np.float32).reshape(10, 20) if with_water else None

    def joined(rows):
        monkeypatch.setattr(mosaic, "SEAM_ROWS", rows)
        views, day = mosaic._candidates(lat, lon, orbits, sun, water)
        assert len(views) == 2 and np.any((day > 0) & (day < 1))
        layers = [(v, layer(colour, v.zenith)[1]) for v, colour in zip(views, [100, 200], strict=True)]
        layers[0][1][3, 3:10, 1] = 0
        layers[1][1][3, 8:, 1] = 0
        return [v.penalty for v in views], mosaic._blend_layers(layers, day)

    penalties, rgba = joined(len(lat))
    in_strips, result = joined(4)
    np.testing.assert_array_equal(in_strips, penalties)
    np.testing.assert_array_equal(result, rgba)

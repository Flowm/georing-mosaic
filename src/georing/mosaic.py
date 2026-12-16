"""Join the Renderings of one Slot into a Mosaic on the web tile grid."""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import numpy as np

from georing.satellites import SATELLITE_SET

EARTH_RADIUS = 6378137.0
HALF_WORLD = np.pi * EARTH_RADIUS  # Web Mercator spans +-20037508.34 m
TILE = 512
# The Mosaic's resolution is that of this standard web zoom level: 611 m per
# pixel at the equator, 65,536 px and 128 tiles of 512 px across. Its readers
# count on it (ADR 0001).
ZOOM = 8
# Half-width of the Seam: two satellites are feathered into each other where
# their ranks (seam_rank, with the view penalty) differ by less than this.
# Chosen on real Slots; see the plan.
SEAM_WIDTH_DEG = 5.0
# Beyond this view angle a Rendering is smeared along the limb and is left out.
MAX_VIEW_ZENITH_DEG = 85.0
# Over this many degrees short of that limit a Rendering's share fades out, so
# that where a neighbour takes over there is no line.
LIMB_FADE_DEG = 5.0
# Where a satellite looks into the sun's reflection on the sea, its view counts
# as this many degrees more slanted when the Seam is drawn: a neighbour that
# sees the place without glint takes it, and no glint patch is cut off at a
# Seam. Full within the first glint angle, none beyond the second, on a smooth
# step: about a degree per level the glint brightens clear sea by (GOES-East
# on 2026-11-19, the notes), so that it weighs against the haze penalty below
# in the same units (ADR 0007).
GLINT_PENALTY_DEG = 90.0
GLINT_ANGLE_DEG = (10.0, 40.0)
# Where glint moved the Seam it lies in the glint, and a 5-degree feather drew
# an edge across it. There a neighbour without glint feathers into the glinting
# view one degree further per degree of penalty (blend), and a view with
# PENALTY_FEATHER_CAP_DEG of penalty or more keeps this much of its weight:
# the glint fades out instead.
GLINT_WEIGHT = 0.2
# Where a satellite looks through a long slant of sunlit air, its view counts
# as more slanted too: the Recipe leaves the light the air scatters into the
# view as a milky veil, and at twilight as a band of colour (ADR 0007). The
# haze index is (1 / cos(view angle) - 1) / sin(sun elevation), the sun taken
# no lower than HAZE_SUN_FLOOR_DEG, times 1 + HAZE_PHASE where the sun stands
# behind the satellite or ahead of it: the phase angle between the two, seen
# from the ground, ramps it in from the first of HAZE_HOT_SPOT_DEG and of
# HAZE_FORWARD_DEG to full at the second. Past HAZE_START
# the view counts HAZE_DEG_PER_UNIT degrees more slanted per unit of the index,
# with no cap, by day (PENALTY_SUN_ZENITH_DEG): in its night layer alone a
# Rendering is infrared and the air does not show. Fitted on clear sea,
# where a neighbour's Rendering is brighter than Meteosat-9's steep view by
# about 22 levels per unit of the index past 0.6; see the notes.
HAZE_START = 1.0
HAZE_DEG_PER_UNIT = 22.0
HAZE_SUN_FLOOR_DEG = 5.0
HAZE_PHASE = 0.6
# The phase term only where the sun stands as high as where it was measured
# (over 15 degrees): none below the first, full above the second. Under a
# rising sun it alone decided between two equally slanted views, and gave
# Greece at 06:00 to Meteosat-9's 3 km for MTG-I1 facing the sunrise.
HAZE_PHASE_SUN_DEG = (10.0, 20.0)
HAZE_HOT_SPOT_DEG = (40.0, 30.0)
HAZE_FORWARD_DEG = (70.0, 90.0)
# A view that faces the sun, the phase angle past the first of
# HAZE_FACING_DEG, has its index HAZE_FACING times larger again by the second,
# at any height of the sun past the first of HAZE_FACING_SUN_DEG (full at the
# second). With the sun 6-15 degrees up such a view shows clear sea 100-150
# levels brighter, the sun's glint off it more than the air, and land under a
# bluish veil with no more detail; in twilight both views are dark.
HAZE_FACING = 1.5
HAZE_FACING_DEG = (110.0, 130.0)
HAZE_FACING_SUN_DEG = (3.0, 6.0)
# Over water the facing ramp starts HAZE_FACING_WATER_DEG lower, as the
# phase term comes in with the sun (HAZE_PHASE_SUN_DEG): from a phase of 95
# degrees, sea under a high sun shows the veil where land shows no more than
# haze it keeps its detail through. Water is the share of the Recipe's land
# mask's water in cells of WATER_GRID_DEG, blurred by WATER_BLUR_DEG so that
# the rank does not draw the coast.
HAZE_FACING_WATER_DEG = 15.0
WATER_GRID_DEG = 0.1
WATER_BLUR_DEG = 0.5
# A Seam widens toward, and a view loses weight to, a neighbour with less
# penalty by at most this much of the difference, glint and haze together:
# a large haze penalty decides who takes a place, not how wide the feather is.
PENALTY_FEATHER_CAP_DEG = 20.0
# Where both views carry a penalty, the Seam widens by this much of the
# smaller one, and on either side alike (blend): two hazy views near their limbs under a low sun rank steeply
# against each other, and a 5-degree feather drew a hard line between them
# (90E over Tibet at 09:00, 89E at 58N at 07:00, 99E at 60S at 13:00 on
# 2026-11-29). The less certain the choice, the wider the blend.
PENALTY_SHARED_FEATHER = 0.25
# WebP quality of the published Mosaic (ADR 0004).
QUALITY = 90
CHUNK = 2048
SEAM_ROWS = 64


def view_zenith(
    lat: np.ndarray, lon: np.ndarray, sat_lon: float, sat_height: float, sat_lat: float = 0.0
) -> np.ndarray:
    """Return the angle from vertical, in degrees, at which a satellite is seen.

    ``lat`` is a column and ``lon`` a row, both in degrees; the result is
    their grid. 90 and above means the satellite is below the horizon. The
    satellite is at ``sat_lat``, ``sat_lon`` and ``sat_height`` metres up: an
    inclined orbit, as Meteosat-9's, takes it several degrees off the
    equator. The Earth is taken as a sphere, which shifts every satellite
    alike.
    """
    lat_r, sat_r = np.radians(lat)[:, None], np.radians(sat_lat)
    cos_g = np.sin(lat_r) * np.sin(sat_r) + np.cos(lat_r) * np.cos(sat_r) * np.cos(np.radians(lon - sat_lon))[None, :]
    sin_g = np.sqrt(np.clip(1.0 - cos_g * cos_g, 0.0, None))
    ratio = EARTH_RADIUS / (EARTH_RADIUS + sat_height)
    return np.degrees(np.arctan2(sin_g, cos_g - ratio)).astype(np.float32)


def sun_direction(when: datetime) -> np.ndarray:
    """Return the unit vector toward the sun at ``when``, in Earth-fixed coordinates (x to 0 E, z to the pole)."""
    from pyorbital.astronomy import gmst, sun_ra_dec

    utc = np.datetime64(when.astimezone(UTC).replace(tzinfo=None))
    ra, dec = sun_ra_dec(utc)
    lon = ra - gmst(utc)
    return np.array([np.cos(dec) * np.cos(lon), np.cos(dec) * np.sin(lon), np.sin(dec)])


# The penalties weigh what the Recipe's day layer shows, glint and the air's
# veil. So where the sun is low a Slot is joined twice, by day with every
# view's penalty and by night by pixel size alone, and the two are mixed:
# from none of the day's at the first of these sun zeniths to all of it at
# the second, linear in their cosine. The second is where the Recipe's day
# layer comes in (lim_high in composites/visir.yaml), so the penalties hold
# wherever a Rendering shows any of it, and the views change hands below,
# where both are their night layer alone. Faded in with the day layer
# instead (sun zenith 86 to 82), the penalties crossed at a sun of 4-5
# degrees and the 5-degree feather drew a line of the slanted view's
# twilight colour there (2026-12-13 12:00, 99E 35S); mixed over that range,
# the slanted view's colour lay across all of it. From a sun of -2 degrees
# (haze) and 0 (glint) they had chosen between night layers, and gave the
# strip along the terminator to Meteosat-9's 3 km, its false low cloud over
# land included (the notes).
PENALTY_SUN_ZENITH_DEG = (88.0, 86.0)


def penalty_weight(sun_up: np.ndarray) -> np.ndarray:
    """Return the share, 0 to 1, of the join by day, from the sine of the sun's elevation (``PENALTY_SUN_ZENITH_DEG``)."""
    night, day = (float(np.cos(np.radians(z))) for z in PENALTY_SUN_ZENITH_DEG)
    return np.clip((sun_up - night) / (day - night), 0.0, 1.0)


def _up_dot(lat: np.ndarray, lon: np.ndarray, vector: np.ndarray) -> np.ndarray:
    """Dot the local vertical at every point of the grid with an Earth-fixed vector."""
    lat_r = np.radians(lat, dtype=np.float32)[:, None]
    lon_r = np.radians(lon, dtype=np.float32)[None, :]
    x, y, z = (float(c) for c in vector)  # numpy scalars would promote the arrays to float64
    return np.cos(lat_r) * (x * np.cos(lon_r) + y * np.sin(lon_r)) + z * np.sin(lat_r)


def scattering_angles(lat, lon, sun, sun_up, sat_lon, sat_height, sat_lat=0.0):
    """Return glint and phase angles in degrees, sharing the geometry of the view.

    In Earth radii the view from the ground to the satellite is sat - up.
    Dot it with the reflected sun (2 * sun_up * up - sun) for glint, and
    with the sun itself for phase. Both use the same distance to the satellite.
    """
    sat_r, sat_l = np.radians(sat_lat), np.radians(sat_lon)
    sat = (1 + sat_height / EARTH_RADIUS) * np.array(
        [np.cos(sat_r) * np.cos(sat_l), np.cos(sat_r) * np.sin(sat_l), np.sin(sat_r)]
    )
    sat_up = _up_dot(lat, lon, sat)
    sun_sat = float(sun @ sat)
    distance = np.sqrt(float(sat @ sat) + 1 - 2 * sat_up)

    def degrees(dot):
        return np.degrees(np.arccos(np.clip(dot / distance, -1.0, 1.0)))

    return degrees(2 * sun_up * sat_up - sun_up - sun_sat), degrees(sun_sat - sun_up)


def glint_penalty(glint: np.ndarray) -> np.ndarray:
    """Penalty in degrees for looking into the sun's reflection, fading with the glint angle."""
    near = np.clip((GLINT_ANGLE_DEG[1] - glint) / (GLINT_ANGLE_DEG[1] - GLINT_ANGLE_DEG[0]), 0.0, 1.0)
    near = near * near * (3.0 - 2.0 * near)
    return (GLINT_PENALTY_DEG * near).astype(np.float32)


# Each position's colour pixel straight down, in km (satellites.Satellite.pixel_km).
PIXEL_KM = {sat.position: sat.pixel_km for sat in SATELLITE_SET}


def seam_rank(zenith: np.ndarray, pixel_km: float) -> np.ndarray:
    """Return the view angle at which a 1 km imager's pixel is as large as this one's (ADR 0007).

    A pixel's footprint grows about as 1 / cos of the view angle, so one of
    ``pixel_km`` seen at ``zenith`` is as large as a 1 km one seen at
    arccos(cos(zenith) / pixel_km). For a 1 km imager it is the view angle
    itself; Meteosat-9's 3 km straight down counts as 70.5 degrees.
    """
    if pixel_km == 1:
        return zenith
    cos = np.cos(np.radians(zenith, dtype=np.float32)) / np.float32(pixel_km)
    return np.degrees(np.arccos(np.clip(cos, -1.0, 1.0))).astype(np.float32)


def _ramp(values, limits):
    return np.clip((values - limits[0]) / (limits[1] - limits[0]), 0.0, 1.0)


def haze_penalty(
    zenith: np.ndarray, phase: np.ndarray, elevation: np.ndarray, water: np.ndarray | float = 0.0
) -> np.ndarray:
    """Penalty in degrees for sunlit air along the view. All three angles are in degrees."""
    hot = _ramp(phase, HAZE_HOT_SPOT_DEG)
    forward = _ramp(phase, HAZE_FORWARD_DEG)
    high = _ramp(elevation, HAZE_PHASE_SUN_DEG)
    risen = _ramp(elevation, HAZE_FACING_SUN_DEG)
    shift = HAZE_FACING_WATER_DEG * high * water
    facing = _ramp(phase + shift, HAZE_FACING_DEG) * risen
    slant = 1 / np.cos(np.radians(np.minimum(zenith, 89.0))) - 1
    index = (
        slant
        / np.sin(np.radians(np.maximum(elevation, HAZE_SUN_FLOOR_DEG)))
        * (1 + HAZE_PHASE * high * (hot + forward) + HAZE_FACING * facing)
    )
    haze = HAZE_DEG_PER_UNIT * np.maximum(index - HAZE_START, 0.0)
    return haze.astype(np.float32)


def view_penalty(lat, lon, zenith, sun, sun_up, elevation, position, water=0.0):
    """Add glint and haze for one view using the sun angles shared by the chunk."""
    glint, phase = scattering_angles(lat, lon, sun, sun_up, *position)
    return glint_penalty(glint) + haze_penalty(zenith, phase, elevation, water)


def water_share(land_mask: str) -> np.ndarray:
    """Return the share of water, 0 to 1, in cells of ``WATER_GRID_DEG`` from north and from 180 degrees west.

    ``land_mask`` is the Recipe's GSHHS mask, a whole-world grid in degrees
    with 0 for water and 100 for land. The share is blurred by
    ``WATER_BLUR_DEG`` (``HAZE_FACING_WATER_DEG``).
    """
    import rasterio
    from rasterio.enums import Resampling
    from scipy.ndimage import gaussian_filter

    rows, cols = round(180 / WATER_GRID_DEG), round(360 / WATER_GRID_DEG)
    with rasterio.open(land_mask) as src:
        if any(abs(a - b) > 1e-3 for a, b in zip(src.bounds, (-180, -90, 180, 90))):
            raise ValueError(f"{land_mask} does not span the world in degrees: {src.bounds}")
        land = src.read(1, out_shape=(rows, cols), resampling=Resampling.average).astype(np.float32) / 100
    sigma = WATER_BLUR_DEG / WATER_GRID_DEG
    return (1 - gaussian_filter(land, sigma, mode=("nearest", "wrap"))).astype(np.float32)


def water_at(share: np.ndarray, lat: np.ndarray, lon: np.ndarray) -> np.ndarray:
    """Return `water_share` on the grid of a column ``lat`` and a row ``lon``."""
    rows, cols = share.shape
    iy = np.clip(((90 - np.asarray(lat)) / WATER_GRID_DEG).astype(int), 0, rows - 1)
    ix = np.clip(((np.asarray(lon) + 180) / WATER_GRID_DEG).astype(int), 0, cols - 1)
    return share[iy[:, None], ix[None, :]]


def blend(
    layers: list[tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]], width: float = SEAM_WIDTH_DEG
) -> np.ndarray:
    """Blend RGBA ``layers`` of ``(view angle, rgba, rank, penalty)`` into one RGBA array.

    ``rank`` is the angle the view counts as when the Seam is drawn:
    `seam_rank` with the `view_penalty` added. Each pixel comes from the
    satellite of the lowest rank. Where another satellite's rank is within
    ``width`` degrees of that, the two are feathered into each other. Where
    the lowest rank carries more penalty than another, that one reaches
    a degree further per degree of the difference; where it
    carries less, the other reaches as far, as far as both carry
    ``PENALTY_FEATHER_CAP_DEG``. Each
    view's weight drops toward ``GLINT_WEIGHT`` with its penalty, both up to
    ``PENALTY_FEATHER_CAP_DEG`` of it. Every view reaches further by
    ``PENALTY_SHARED_FEATHER`` of the smaller of its penalty and the lowest
    rank's. Each one's
    share also fades out over the last ``LIMB_FADE_DEG`` of its view
    angle before ``MAX_VIEW_ZENITH_DEG``; beyond it a layer is transparent,
    as `join_renderings` reads it. A satellite with no data at a pixel takes
    no part there, so its neighbours fill the gap; one alone at a pixel keeps
    its colour however small its share.
    """
    best = np.full(layers[0][0].shape, np.inf, dtype=np.float32)
    best_penalty = np.zeros(best.shape, dtype=np.float32)
    for _, rgba, rank, penalty in layers:
        lower = (rgba[3] > 0) & (rank < best)
        np.copyto(best, rank, where=lower)
        np.copyto(best_penalty, penalty, where=lower)
    colour = np.zeros((3, *best.shape), dtype=np.float32)
    opacity = np.zeros(best.shape, dtype=np.float32)
    weight = np.zeros(best.shape, dtype=np.float32)
    for angle, rgba, rank, penalty in layers:
        shared = np.minimum(best_penalty, penalty)
        spared = np.clip(best_penalty - penalty, 0.0, PENALTY_FEATHER_CAP_DEG)
        # A view with more penalty than the lowest rank's reaches as far, as
        # far as both carry one: a glinting view does not feather back into
        # a clean one, but two hazy ones blend as far on either side.
        burdened = np.clip(penalty - best_penalty, 0.0, PENALTY_FEATHER_CAP_DEG) * np.minimum(
            shared / PENALTY_FEATHER_CAP_DEG, 1.0
        )
        reach = width + (spared + burdened) + PENALTY_SHARED_FEATHER * shared
        w = np.clip((best + reach - rank) / reach, 0.0, 1.0)
        w = w * w * (3.0 - 2.0 * w) * np.clip((MAX_VIEW_ZENITH_DEG - angle) / LIMB_FADE_DEG, 1e-3, 1.0)
        w *= 1.0 - (1.0 - GLINT_WEIGHT) * np.minimum(penalty / PENALTY_FEATHER_CAP_DEG, 1.0)
        w[rgba[3] == 0] = 0.0
        wa = w * rgba[3]
        colour += wa * rgba[:3]
        opacity += wa
        weight += w
    return _rgba(colour, opacity, weight)


def _rgba(colour, opacity, weight=None):
    """Normalise the accumulators in place, keeping unseen pixels at zero."""
    seen = opacity > 0
    np.divide(colour, opacity, where=seen, out=colour)
    if weight is not None:
        np.divide(opacity, weight, where=seen, out=opacity)
    out = np.empty((4, *opacity.shape), dtype=np.uint8)
    np.rint(colour, out=out[:3], casting="unsafe")
    np.rint(opacity, out=out[3], casting="unsafe")
    return out


def mix(night: np.ndarray, day: np.ndarray, weight: np.ndarray) -> np.ndarray:
    """Mix two RGBA blends of the same Renderings, ``day``'s share being ``weight`` (`penalty_weight`).

    Where one of them is transparent the other is kept, so the mix covers
    what either does, as `blend` does for its views.
    """
    w_day = np.where(day[3] > 0, np.where(night[3] > 0, weight, 1.0), 0.0).astype(np.float32)
    a_day, a_night = w_day * day[3], (1.0 - w_day) * night[3]
    opacity = a_day + a_night
    colour = day[:3].astype(np.float32) * a_day + night[:3].astype(np.float32) * a_night
    return _rgba(colour, opacity)


# The tags a Rendering carries the satellite's actual position in (georing.render).
POSITION_TAGS = ("GEORING_SATELLITE_LON", "GEORING_SATELLITE_HEIGHT", "GEORING_SATELLITE_LAT")


def satellite_positions(path: str) -> list[tuple[float, float, float]]:
    """Return the positions a Rendering's view angles are worked out from: (longitude, height, latitude).

    The first is the Rendering's own grid, which places the satellite on the
    equator at its nominal longitude; the second, if the render step wrote
    it in the tags, where the satellite actually was. The join takes the
    larger view angle of the two. With an inclined orbit (Meteosat-9) the
    satellite saw the far side of its grid more slantwise than the grid
    says, and the near side less, but the grid holds nothing beyond its own
    limb there.
    """
    import rasterio

    with rasterio.open(path) as src:
        return positions_from(src.crs.to_dict(), src.tags())


def positions_from(proj: dict, tags: dict[str, str]) -> list[tuple[float, float, float]]:
    """Return `satellite_positions` from a grid's projection and the tags a render writes (``POSITION_TAGS``)."""
    positions = [(proj["lon_0"], proj["h"], 0.0)]
    if all(tag in tags for tag in POSITION_TAGS):
        positions.append(tuple(float(tags[tag]) for tag in POSITION_TAGS))
    return positions


def _strips(height):
    """Keep the per-worker arrays small while reading and writing whole chunks."""
    for start in range(0, height, SEAM_ROWS):
        yield slice(start, start + SEAM_ROWS)


def view_angle(lat: np.ndarray, lon: np.ndarray, positions: list[tuple[float, float, float]]) -> np.ndarray:
    """Return the view angle the join counts a satellite at: the largest from its ``positions`` (`view_zenith`)."""
    # Keep the float64 intermediates of view_zenith in cache. A full
    # 2048 by 2048 array takes 32 MiB, and several threads join at once.
    angles = np.empty((len(lat), len(lon)), dtype=np.float32)
    for rows in _strips(len(lat)):
        angles[rows] = view_zenith(lat[rows], lon, *positions[0])
        for position in positions[1:]:
            np.maximum(angles[rows], view_zenith(lat[rows], lon, *position), out=angles[rows])
    return angles


def _grid_reaches(lat, lon, grid):
    """Can the nominal grid see any pixel of this chunk within the view limit?

    Its satellite is on the equator. On the near side the closest pixel
    maximises cos(latitude) times cos(longitude difference). On the far
    side every pixel fails. The actual position can only raise the angle.
    """
    i = np.abs(lat).argmin()
    j = np.cos(np.radians(lon - grid[0])).argmax()
    return view_zenith(lat[i : i + 1], lon[j : j + 1], *grid)[0, 0] <= MAX_VIEW_ZENITH_DEG


@dataclass
class _View:
    position: str
    zenith: np.ndarray
    rank: np.ndarray  # by night, before the penalty
    penalty: np.ndarray | float = 0.0


def _candidates(lat, lon, orbits, sun, share):
    """Rank the views that reach this chunk and calculate the day's share."""
    views = []
    for position, orbit in orbits.items():
        if not _grid_reaches(lat, lon, orbit[0]):
            continue
        zenith = view_angle(lat, lon, orbit)
        if zenith.min() <= MAX_VIEW_ZENITH_DEG:
            views.append(_View(position, zenith, seam_rank(zenith, PIXEL_KM[position])))
    # A satellite alone has no Seam to draw.
    if len(views) < 2:
        return views, np.zeros((1, 1), np.float32)

    sun_up = _up_dot(lat, lon, sun)
    day = penalty_weight(sun_up)
    if day.any():
        # Keep the temporary grids for glint and haze small across join workers.
        for view in views:
            view.penalty = np.empty_like(day)
        for rows in _strips(len(lat)):
            elevation = np.degrees(np.arcsin(np.clip(sun_up[rows], -1.0, 1.0)))
            water = water_at(share, lat[rows], lon) if share is not None else 0.0
            for view in views:
                view.penalty[rows] = view_penalty(
                    lat[rows], lon, view.zenith[rows], sun, sun_up[rows], elevation, orbits[view.position][-1], water
                )
    return sorted(views, key=lambda v: v.rank.min()), day


def _read_layers(views, day, read):
    """Read the best candidates first and skip those outside both Seams.

    Only opaque pixels rule out a neighbour. A gap in a better Rendering
    still needs to be filled by the next view that sees it.
    """
    by_day, by_night = day.any(), (day < 1).any()
    if by_day:
        most = np.maximum.reduce([v.penalty for v in views])
        reach = SEAM_WIDTH_DEG + np.minimum(most, PENALTY_FEATHER_CAP_DEG) + PENALTY_SHARED_FEATHER * most
    best_day = best_night = np.inf
    layers = []
    for view in views:
        if by_day:
            rank = view.rank + view.penalty
        if layers:
            outside_day = not by_day or ((rank >= best_day + reach) | (day == 0)).all()
            outside_night = not by_night or ((view.rank >= best_night + SEAM_WIDTH_DEG) | (day == 1)).all()
            if outside_day and outside_night:
                continue
        rgba = read(view.position)
        rgba[3][view.zenith > MAX_VIEW_ZENITH_DEG] = 0
        opaque = rgba[3] > 0
        if not opaque.any():
            continue
        layers.append((view, rgba))
        if view is views[-1]:
            break  # no more candidates to rule out
        if by_day:
            best_day = np.minimum(best_day, np.where(opaque, rank, np.inf))
        if by_night:
            best_night = np.minimum(best_night, np.where(opaque, view.rank, np.inf))
    return layers


def _blend_layers(layers, day):
    """Join the visible Renderings once in daylight or darkness, twice at twilight."""
    if not layers:
        return None
    if len(layers) == 1:
        return layers[0][1]
    result = np.empty_like(layers[0][1])
    for rows in _strips(len(day)):
        result[:, rows] = _blend_rows(layers, day[rows], rows)
    return result


def _blend_rows(layers, day, rows):
    night = None
    if (day < 1).any():
        night = blend([(v.zenith[rows], rgba[:, rows], v.rank[rows], np.float32(0)) for v, rgba in layers])
    if not day.any():
        return night
    daylight = []
    for view, rgba in layers:
        penalty = view.penalty[rows] if np.ndim(view.penalty) else view.penalty
        daylight.append((view.zenith[rows], rgba[:, rows], view.rank[rows] + penalty, penalty))
    lit = blend(daylight)
    return lit if night is None else mix(night, lit, day)


def join_renderings(
    renders: dict[str, str],
    dest: str,
    slot: str,
    threads: int,
    zoom: int = ZOOM,
    land_mask: str | None = None,
) -> None:
    """Join the lossless renders into one lossless Mosaic at ``dest``.

    ``renders`` maps each contributing position to its render. A position
    left out is a missing Disk: the others fill what they can see. Beyond
    ``MAX_VIEW_ZENITH_DEG`` a Rendering is smeared along the limb and is left out.
    Each pixel comes from the satellite whose pixel there is finest by
    `seam_rank`, unless by day it looks into the sun's reflection or through
    a long slant of sunlit air there at ``slot`` (`view_penalty`, ``blend``).
    Where the sun is low the blends by day and by night are mixed
    (`penalty_weight`, `mix`).
    ``land_mask`` is the Recipe's (`water_share`); without it all is land.
    """
    import rasterio
    from rasterio.enums import ColorInterp, Resampling
    from rasterio.transform import from_origin
    from rasterio.vrt import WarpedVRT
    from rasterio.windows import Window

    pixels = 256 << zoom  # across the whole world at web zoom level ``zoom``
    res = 2 * HALF_WORLD / pixels
    transform = from_origin(-HALF_WORLD, HALF_WORLD, res, res)
    centres = HALF_WORLD - (np.arange(pixels) + 0.5) * res  # also x, negated
    lon_all = -np.degrees(centres / EARTH_RADIUS)
    lat_all = np.degrees(2 * np.arctan(np.exp(centres / EARTH_RADIUS)) - np.pi / 2)

    orbits = {position: satellite_positions(path) for position, path in renders.items()}
    sun = sun_direction(datetime.fromisoformat(slot))
    share = water_share(land_mask) if land_mask else None

    local = threading.local()

    def warped() -> dict:
        # GDAL datasets are not shared between threads.
        if not hasattr(local, "vrts"):
            # A reduced chunk can span more source pixels than GDAL can
            # warp at once. Its direct read then leaves the buffer untouched.
            options = {"GDAL_FORCE_CACHING": "YES"} if zoom < ZOOM else {}
            with rasterio.Env(**options):
                local.vrts = {
                    position: WarpedVRT(
                        rasterio.open(path),
                        crs="EPSG:3857",
                        transform=transform,
                        width=pixels,
                        height=pixels,
                        resampling=Resampling.bilinear,
                        src_alpha=4,
                    )
                    for position, path in renders.items()
                }
        return local.vrts

    def chunk(origin: tuple[int, int]) -> tuple[Window, np.ndarray | None]:
        row, col = origin
        window = Window(col, row, CHUNK, CHUNK)
        lat, lon = lat_all[row : row + CHUNK], lon_all[col : col + CHUNK]
        views, day = _candidates(lat, lon, orbits, sun, share)
        layers = _read_layers(views, day, lambda position: warped()[position].read(window=window))
        return window, _blend_layers(layers, day)

    Path(dest).parent.mkdir(parents=True, exist_ok=True)
    origins = [(r, c) for r in range(0, pixels, CHUNK) for c in range(0, pixels, CHUNK)]
    with rasterio.open(
        dest,
        "w",
        driver="GTiff",
        width=pixels,
        height=pixels,
        count=4,
        dtype="uint8",
        crs="EPSG:3857",
        transform=transform,
        tiled=True,
        blockxsize=TILE,
        blockysize=TILE,
        compress="ZSTD",
        zstd_level=1,
        num_threads=threads,
        bigtiff="YES",
        sparse_ok=True,
    ) as dst:
        dst.colorinterp = (ColorInterp.red, ColorInterp.green, ColorInterp.blue, ColorInterp.alpha)
        dst.update_tags(GEORING_SLOT=slot, GEORING_DISKS=",".join(renders))
        with ThreadPoolExecutor(threads) as pool:
            for window, rgba in pool.map(chunk, origins):
                if rgba is not None:
                    dst.write(rgba, window=window)


def encode_mosaic(source: str, dest: str, threads: int, zoom: int = ZOOM) -> None:
    """Write the joined Mosaic as the published COG, in WebP, and check its tile layout."""
    import rasterio
    from rasterio.shutil import copy

    Path(dest).parent.mkdir(parents=True, exist_ok=True)
    # NUM_THREADS covers the encoding; GDAL_NUM_THREADS also unpacks the
    # source on several threads. GDAL's cache size is left to the environment
    # (georing.step): rasterio.Env(GDAL_CACHEMAX=...) counts in bytes.
    with rasterio.Env(GDAL_NUM_THREADS=threads):
        copy(
            source,
            dest,
            driver="COG",
            COMPRESS="WEBP",
            QUALITY=QUALITY,
            BLOCKSIZE=TILE,
            OVERVIEW_RESAMPLING="AVERAGE",
            NUM_THREADS=threads,
            TILING_SCHEME="GoogleMapsCompatible",
            # GDAL counts zoom in tiles of BLOCKSIZE: 512 px tiles are one level down.
            ZOOM_LEVEL=zoom - 1,
            # The source is already on the grid, so nothing is resampled here.
            WARP_RESAMPLING="NEAREST",
            SPARSE_OK="TRUE",
            # Classic TIFF halves the tile index a client reads first, and a
            # Mosaic is far below its 4 GB limit.
            BIGTIFF="NO",
        )
    check_tile_grid(dest, zoom)


def check_tile_grid(path: str, zoom: int | None = None) -> None:
    """Check that every level's internal tiles are web map tiles.

    Level ``k`` must be a square of ``512 * 2**z`` pixels that starts at the
    grid's corner and spans the whole world in 512 px blocks. Then its block
    ``(x, y)`` is exactly web tile ``z/x/y``. Raises if any level is not.
    """
    import rasterio

    levels = []
    with rasterio.open(path) as full:
        factors = [1, *full.overviews(1)]
        pixels = full.width if zoom is None else 256 << zoom
        expected = [1 << k for k in range((pixels // TILE).bit_length())]
        if factors != expected:
            raise RuntimeError(f"{path}: expected overview factors {expected}, found {factors}")
    for k, factor in enumerate(factors):
        options = {"OVERVIEW_LEVEL": k - 1} if k else {}
        with rasterio.open(path, **options) as ds:
            t = ds.transform
            aligned = (
                ds.width == ds.height
                and ds.width * factor == pixels
                and ds.crs == rasterio.crs.CRS.from_epsg(3857)
                and t.b == t.d == 0
                and set(ds.block_shapes) == {(TILE, TILE)}
                and abs(t.c + HALF_WORLD) < 1e-6 * t.a
                and abs(t.f - HALF_WORLD) < 1e-6 * t.a
                and abs(t.a * ds.width - 2 * HALF_WORLD) < 1e-6 * t.a
                and abs(t.e + t.a) < 1e-9
            )
            levels.append({"factor": factor, "pixels": ds.width, "aligned": bool(aligned)})
    if not all(level["aligned"] for level in levels) or levels[-1]["pixels"] != TILE:
        raise RuntimeError(f"{path}: tiles are not aligned to the web tile grid: {levels}")

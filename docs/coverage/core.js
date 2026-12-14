// Best-view selection from georing.mosaic, ported for the coverage map.
// Every constant and formula mirrors src/georing/mosaic.py, and the
// positions src/georing/satellites.py; tests/test_coverage.py checks both.
(function (root) {
  const EARTH_RADIUS = 6378137.0;
  const SEAM_WIDTH_DEG = 5.0;
  const MAX_VIEW_ZENITH_DEG = 85.0;
  const LIMB_FADE_DEG = 5.0;
  const GLINT_PENALTY_DEG = 90.0;
  const GLINT_ANGLE_DEG = [10.0, 40.0];
  const GLINT_FEATHER = 1.0;
  const GLINT_WEIGHT = 0.2;
  // haze_penalty's constants (georing.mosaic).
  const HAZE_START = 1.0;
  const HAZE_DEG_PER_UNIT = 22.0;
  const HAZE_SUN_FLOOR_DEG = 5.0;
  const HAZE_PHASE = 0.6;
  const HAZE_PHASE_SUN_DEG = [10.0, 20.0];
  const HAZE_HOT_SPOT_DEG = [40.0, 30.0];
  const HAZE_FORWARD_DEG = [70.0, 90.0];
  const HAZE_FACING = 1.5;
  const HAZE_FACING_DEG = [110.0, 130.0];
  const HAZE_FACING_SUN_DEG = [3.0, 6.0];
  const HAZE_FACING_WATER_DEG = 15.0;
  // The selection by day (with the penalties) and by night (without) are
  // mixed from none of the day's at the first sun zenith to all at the
  // second, where the Recipe's day layer comes in.
  const PENALTY_SUN_ZENITH_DEG = [88.0, 86.0];
  const PENALTY_FEATHER_CAP_DEG = 20.0;
  const PENALTY_SHARED_FEATHER = 0.25;
  const RAD = Math.PI / 180;
  const SIDEREAL_DAY_S = 86164.0905;

  // The Satellite set. `grid` is the Rendering's own projection (satpy's
  // area: lon_0, h, on the equator); `actual` where the spacecraft is.
  const SATELLITES = [
    { position: "goes-west", label: "GOES-West", platform: "GOES-18", grid: [-137.0, 35786023], actual: null, km: { red: 0.5, blue: 1, ir: 2 } },
    { position: "goes-east", label: "GOES-East", platform: "GOES-19", grid: [-75.0, 35786023], actual: null, km: { red: 0.5, blue: 1, ir: 2 } },
    { position: "meteosat-0", label: "Meteosat 0°", platform: "MTG-I1", grid: [0.0, 35786400], actual: [0.0, 35786400], km: { red: 0.5, blue: 1, ir: 1 } },
    { position: "meteosat-iodc", label: "Meteosat IODC", platform: "Meteosat-9", grid: [45.5, 35785831], actual: [46.1, 35785831], km: { red: 3, blue: 3, ir: 3 }, inclined: true, coarse: 3 },
    { position: "himawari", label: "Himawari", platform: "Himawari-9", grid: [140.7, 35785863], actual: [140.7, 35785863], km: { red: 0.5, blue: 1, ir: 2 } },
  ];

  // The bands a Rendering is made from, by their pixel straight down (km):
  // the red band carries the day's detail, blue and green its colour (for
  // Meteosat-9, looked up from its 3 km bands), the infrared the night's
  // clouds (docs/notes.md, "Data sources" and "satpy").
  const BANDS = {
    red: "Red band, the day's detail",
    blue: "Blue and green, the day's colour",
    ir: "Infrared, the night's clouds",
  };
  // The Mosaic's pixel at the equator: zoom 8 with 512 px tiles (ADR 0001).
  const MOSAIC_KM = (2 * Math.PI * EARTH_RADIUS) / 65536 / 1000;

  // Meteosat-9's inclined orbit swings it north and south once a sidereal
  // day, and east and west twice, in a figure of eight. Fitted to the
  // position 23 of its Renderings carry (GEORING_SATELLITE_LAT and _LON,
  // 2026-11-17 to 11-29): latitude to 0.013°, longitude to 0.05°. The
  // inclination grows by under a degree a year, so the fit holds for weeks.
  const INCLINATION_DEG = 9.718;
  const PEAK_MS = Date.UTC(2026, 10, 17, 2, 42, 11);  // northernmost
  const LON_FIT = { mean: 45.698, cos1: 0.0194, sin1: 0.0016, cos2: -0.4072, sin2: 0.0795 };
  const LON_REF_MS = Date.UTC(2026, 10, 17, 0, 0);

  function meteosat9Latitude(when) {
    const cycles = (when.getTime() - PEAK_MS) / 1000 / SIDEREAL_DAY_S;
    return INCLINATION_DEG * Math.cos(2 * Math.PI * cycles);
  }

  function meteosat9Longitude(when) {
    const w = (2 * Math.PI * (when.getTime() - LON_REF_MS)) / 1000 / SIDEREAL_DAY_S;
    const f = LON_FIT;
    return f.mean + f.cos1 * Math.cos(w) + f.sin1 * Math.sin(w) + f.cos2 * Math.cos(2 * w) + f.sin2 * Math.sin(2 * w);
  }

  // The positions the selection works view angles out from: the grid's, and the
  // actual one (satellite_positions). The glint uses the last. GOES Renderings
  // carry no actual position (satpy's ABI reader gives none), so the join has
  // only the grid's, 0.2° off the satellites' 75.2°W and 137.2°W. MTG-I1's
  // tags swing about half a degree about [0, 0]; the page leaves that out.
  // Two entries always: the last is the one the glint is seen from.
  function positions(sat, when) {
    const grid = [sat.grid[0], sat.grid[1], 0.0];
    if (!sat.actual) return [grid, grid];
    if (!sat.inclined) return [grid, [sat.actual[0], sat.actual[1], 0.0]];
    return [grid, [meteosat9Longitude(when), sat.actual[1], meteosat9Latitude(when)]];
  }

  function viewZenith(lat, lon, satLon, satHeight, satLat) {
    const latR = lat * RAD, satR = satLat * RAD;
    const cosG = Math.sin(latR) * Math.sin(satR) + Math.cos(latR) * Math.cos(satR) * Math.cos((lon - satLon) * RAD);
    const sinG = Math.sqrt(Math.max(1 - cosG * cosG, 0));
    const ratio = EARTH_RADIUS / (EARTH_RADIUS + satHeight);
    return Math.atan2(sinG, cosG - ratio) / RAD;
  }

  function viewAngle(lat, lon, pos) {
    let a = -Infinity;
    for (const p of pos) a = Math.max(a, viewZenith(lat, lon, p[0], p[1], p[2]));
    return a;
  }

  // pyorbital.astronomy: jdays2000, gmst, sun_ecliptic_longitude, sun_ra_dec.
  function sunDirection(when) {
    const days = (when.getTime() - Date.UTC(2000, 0, 1, 12, 0)) / 86400000;
    const t = days / 36525.0;
    const theta = 67310.54841 + t * (876600 * 3600 + 8640184.812866 + t * (0.093104 - t * 6.2 * 10e-6));
    const gmst = (((theta / 240.0) * RAD) % (2 * Math.PI) + 2 * Math.PI) % (2 * Math.PI);
    const ma = (357.5291 + 35999.0503 * t - 0.0001559 * t * t - 0.00000048 * t * t * t) * RAD;
    const l0 = 280.46645 + 36000.76983 * t + 0.0003032 * t * t;
    const dl = (1.9146 - 0.004817 * t - 0.000014 * t * t) * Math.sin(ma) + (0.019993 - 0.000101 * t) * Math.sin(2 * ma) + 0.00029 * Math.sin(3 * ma);
    const eclon = (l0 + dl) * RAD;
    const eps = (23.0 + 26.0 / 60.0 + 21.448 / 3600.0 - (46.815 * t + 0.00059 * t * t - 0.001813 * t * t * t) / 3600) * RAD;
    const x = Math.cos(eclon), y = Math.cos(eps) * Math.sin(eclon), z = Math.sin(eps) * Math.sin(eclon);
    const r = Math.sqrt(1 - z * z);
    const dec = Math.atan2(z, r);
    const ra = 2 * Math.atan2(y, x + r);
    const lon = ra - gmst;
    return [Math.cos(dec) * Math.cos(lon), Math.cos(dec) * Math.sin(lon), Math.sin(dec)];
  }

  function satVector(p) {
    const k = 1 + p[1] / EARTH_RADIUS, r = p[2] * RAD, l = p[0] * RAD;
    return [k * Math.cos(r) * Math.cos(l), k * Math.cos(r) * Math.sin(l), k * Math.sin(r)];
  }

  // penalty_weight: the selection by day's share, from the sine of the sun's elevation.
  function penaltyWeight(sunUp) {
    const night = Math.cos(PENALTY_SUN_ZENITH_DEG[0] * RAD), day = Math.cos(PENALTY_SUN_ZENITH_DEG[1] * RAD);
    return Math.min(1, Math.max(0, (sunUp - night) / (day - night)));
  }

  // glint_penalty, for one point; `sat` is satVector of the last position.
  function glintPenalty(cosLat, sinLat, cosLon, sinLon, sun, sat) {
    const upDot = (v) => cosLat * (v[0] * cosLon + v[1] * sinLon) + v[2] * sinLat;
    const sunUp = upDot(sun);
    const satUp = upDot(sat);
    const sunSat = sun[0] * sat[0] + sun[1] * sat[1] + sun[2] * sat[2];
    const satSat = sat[0] * sat[0] + sat[1] * sat[1] + sat[2] * sat[2];
    const cosGlint = (2 * sunUp * satUp - sunUp - sunSat) / Math.sqrt(satSat + 1 - 2 * satUp);
    const glint = Math.acos(Math.min(1, Math.max(-1, cosGlint))) / RAD;
    let near = Math.min(1, Math.max(0, (GLINT_ANGLE_DEG[1] - glint) / (GLINT_ANGLE_DEG[1] - GLINT_ANGLE_DEG[0])));
    near = near * near * (3 - 2 * near);
    return GLINT_PENALTY_DEG * near;
  }

  // haze_penalty, for one point at view angle `zenith`; `sat` as above.
  // `water` is the share of water there, 0 to 1 (the selection's water_share; the
  // page passes its own land mask, unblurred).
  function hazePenalty(cosLat, sinLat, cosLon, sinLon, sun, sat, zenith, water = 0) {
    const up = [cosLat * cosLon, cosLat * sinLon, sinLat];
    const sunUp = up[0] * sun[0] + up[1] * sun[1] + up[2] * sun[2];
    const elevation = Math.asin(Math.min(1, Math.max(-1, sunUp))) / RAD;
    const v = [sat[0] - up[0], sat[1] - up[1], sat[2] - up[2]];
    const norm = Math.hypot(v[0], v[1], v[2]);
    const phase = Math.acos(Math.min(1, Math.max(-1, (v[0] * sun[0] + v[1] * sun[1] + v[2] * sun[2]) / norm))) / RAD;
    const ramp = (e) => Math.min(1, Math.max(0, (phase - e[0]) / (e[1] - e[0])));
    const slant = 1 / Math.cos(Math.min(zenith, 89) * RAD) - 1;
    const high = Math.min(1, Math.max(0, (elevation - HAZE_PHASE_SUN_DEG[0]) / (HAZE_PHASE_SUN_DEG[1] - HAZE_PHASE_SUN_DEG[0])));
    const risen = Math.min(1, Math.max(0, (elevation - HAZE_FACING_SUN_DEG[0]) / (HAZE_FACING_SUN_DEG[1] - HAZE_FACING_SUN_DEG[0])));
    const shift = HAZE_FACING_WATER_DEG * high * water;
    const facing = Math.min(1, Math.max(0, (phase - HAZE_FACING_DEG[0] + shift) / (HAZE_FACING_DEG[1] - HAZE_FACING_DEG[0]))) * risen;
    const index = slant / Math.sin(Math.max(elevation, HAZE_SUN_FLOOR_DEG) * RAD) * (1 + HAZE_PHASE * high * (ramp(HAZE_HOT_SPOT_DEG) + ramp(HAZE_FORWARD_DEG)) + HAZE_FACING * facing);
    return HAZE_DEG_PER_UNIT * Math.max(index - HAZE_START, 0);
  }

  // view_penalty: glint and haze together.
  function viewPenalty(cosLat, sinLat, cosLon, sinLon, sun, sat, zenith, water = 0) {
    return glintPenalty(cosLat, sinLat, cosLon, sinLon, sun, sat) + hazePenalty(cosLat, sinLat, cosLon, sinLon, sun, sat, zenith, water);
  }

  // A pixel's footprint on the ground, in km. The imager steps by a fixed
  // angle, the pixel straight down (`km`) seen from `height` metres up. At
  // view angle `zenith` the pixel is `slant / height` times as large across
  // the line of sight and a further 1 / cos(zenith) along it. `size` is the
  // side of the square of the same area.
  function footprint(zenith, height, km) {
    const R = EARTH_RADIUS, r = R + height, z = zenith * RAD;
    const s = Math.sin(z), c = Math.cos(z);
    const slant = Math.sqrt(r * r - R * R * s * s) - R * c;
    const across = (km * slant) / height;
    return { across, along: across / c, size: across / Math.sqrt(c), slant: slant / 1000 };
  }

  // Seam rules. Best-view selection is "pixel" at gamma 1 (SELECTION_RULE, ADR 0007,
  // georing.mosaic.seam_rank); the others are variants tried against it,
  // which the selection does not have. Each gives the rank a view counts at,
  // glint penalty included. A satellite's `coarse` is its colour pixel in km
  // against the others' 1 km (satellites.Satellite.pixel_km; Meteosat-9: 3).
  //   pixel     the angle at which a pixel 1 / coarse ** gamma as large
  //             would be as large: cos(rank) = cos(angle) / coarse ** gamma
  //   steepest  the view angle alone (the selection from 2026-11-18 to 11-25)
  //   floor     a coarse view never counts below `floor` degrees:
  //             rank = max(angle + glint, floor)
  //   dayfloor  the floor while the sun is up: full above `sunHigh`
  //             degrees of sun, none below `sunLow`
  //   offset    a coarse view counts `offset` degrees more slanted, and,
  //             with `floor` above 0, no lower than the floor by day:
  //             rank = r + day * max(floor - r, 0), r = angle + glint + offset
  const RULES = {
    pixel: "Pixel size in the rank (best-view selection at γ = 1)",
    steepest: "Steepest view",
    offset: "Offset, and a floor by day",
    dayfloor: "Floor on the coarse view, by day",
    floor: "Floor on the coarse view",
  };
  const SELECTION_RULE = { rule: "pixel", gamma: 1 };
  const DEFAULT_RULE = { ...SELECTION_RULE, floor: 55, sunLow: 25, sunHigh: 40, offset: 5 };
  const isSelection = (rule) => rule.rule === SELECTION_RULE.rule && rule.gamma === SELECTION_RULE.gamma;

  // `sunUp` is the sine of the sun's elevation at the pixel.
  // seam_rank: the view angle at which a 1 km pixel is as large as this
  // satellite's, before any penalty. A 1 km imager's is its view angle.
  function pixelRank(sat, angle) {
    if (!sat.coarse) return angle;
    return Math.acos(Math.min(1, Math.max(-1, Math.cos(angle * RAD) / sat.coarse))) / RAD;
  }

  function rankOf(rule, sat, angle, penalty, sunUp) {
    const base = angle + penalty;
    if (!rule || rule.rule === "steepest" || !sat.coarse) return base;
    if (rule.rule === "pixel") {
      const c = Math.cos(angle * RAD) / Math.pow(sat.coarse, rule.gamma);
      return Math.acos(Math.min(1, Math.max(-1, c))) / RAD + penalty;
    }
    if (rule.rule === "offset") {
      const r = base + rule.offset;
      if (!(rule.floor > 0)) return r;
      const lo = Math.sin(rule.sunLow * RAD), hi = Math.sin(rule.sunHigh * RAD);
      const day = Math.min(1, Math.max(0, (sunUp - lo) / (hi - lo)));
      return r + day * Math.max(rule.floor - r, 0);
    }
    let day = 1;
    if (rule.rule === "dayfloor") {
      const lo = Math.sin(rule.sunLow * RAD), hi = Math.sin(rule.sunHigh * RAD);
      day = Math.min(1, Math.max(0, (sunUp - lo) / (hi - lo)));
    }
    return base + day * Math.max(rule.floor - base, 0);
  }

  // blend's weights at one pixel, by day (with `penalty`) and by night
  // (without), mixed as the join mixes them: `weight` is the day's share
  // (penaltyWeight; 1 if not given). angle, penalty: one per satellite, NaN
  // where it takes no part (dropped, or beyond MAX_VIEW_ZENITH_DEG).
  // `ranks`, if given, is each one's rank by day under a Seam rule (rankOf),
  // and `nightRanks` without the penalty; without them, best-view
  // selection's (SELECTION_RULE), for SATELLITES in their order. Writes each
  // one's share into `share`; returns the index of the lowest rank (which
  // side of the Seam) in the selection with the larger share, or -1 where
  // nothing sees it.
  const dayShare = new Float64Array(16), nightShare = new Float64Array(16), noPenalty = new Float64Array(16);
  function shares(angle, penalty, share, ranks, weight = 1, nightRanks) {
    const n = angle.length;
    if (!ranks) ranks = Array.from(angle, (a, i) => rankOf(SELECTION_RULE, SATELLITES[i], a, penalty[i], 0));
    if (!(weight < 1)) return selection(angle, penalty, share, ranks);
    if (!nightRanks) nightRanks = Array.from(angle, (a, i) => rankOf(SELECTION_RULE, SATELLITES[i], a, 0, 0));
    const night = selection(angle, noPenalty, nightShare, nightRanks);
    const day = weight > 0 ? selection(angle, penalty, dayShare, ranks) : -1;
    for (let i = 0; i < n; i++) share[i] = weight * (weight > 0 ? dayShare[i] : 0) + (1 - weight) * nightShare[i];
    return weight >= 0.5 ? day : night;
  }

  function selection(angle, penalty, share, ranks) {
    const n = angle.length;
    let best = Infinity, bestPenalty = 0, owner = -1;
    for (let i = 0; i < n; i++) {
      if (!(angle[i] <= MAX_VIEW_ZENITH_DEG)) continue;
      const rank = ranks[i];
      if (rank < best) { best = rank; bestPenalty = penalty[i]; owner = i; }
    }
    let total = 0;
    for (let i = 0; i < n; i++) {
      share[i] = 0;
      if (!(angle[i] <= MAX_VIEW_ZENITH_DEG)) continue;
      const rank = ranks[i];
      const shared = Math.min(bestPenalty, penalty[i]);
      const spared = Math.min(Math.max(bestPenalty - penalty[i], 0), PENALTY_FEATHER_CAP_DEG);
      const burdened = Math.min(Math.max(penalty[i] - bestPenalty, 0), PENALTY_FEATHER_CAP_DEG) * Math.min(shared / PENALTY_FEATHER_CAP_DEG, 1);
      const reach = SEAM_WIDTH_DEG + GLINT_FEATHER * (spared + burdened) + PENALTY_SHARED_FEATHER * shared;
      let w = Math.min(1, Math.max(0, (best + reach - rank) / reach));
      w = w * w * (3 - 2 * w) * Math.min(1, Math.max(1e-3, (MAX_VIEW_ZENITH_DEG - angle[i]) / LIMB_FADE_DEG));
      w *= 1 - (1 - GLINT_WEIGHT) * Math.min(penalty[i] / PENALTY_FEATHER_CAP_DEG, 1);
      share[i] = w;
      total += w;
    }
    if (total > 0) for (let i = 0; i < n; i++) share[i] /= total;
    return owner;
  }

  const api = {
    EARTH_RADIUS, SEAM_WIDTH_DEG, MAX_VIEW_ZENITH_DEG, LIMB_FADE_DEG, GLINT_PENALTY_DEG, GLINT_ANGLE_DEG,
    SATELLITES, BANDS, MOSAIC_KM, INCLINATION_DEG, footprint, meteosat9Latitude, meteosat9Longitude, positions, viewZenith, viewAngle, sunDirection, satVector,
    HAZE_START, HAZE_DEG_PER_UNIT, HAZE_SUN_FLOOR_DEG, HAZE_PHASE, HAZE_PHASE_SUN_DEG, HAZE_HOT_SPOT_DEG, HAZE_FORWARD_DEG, HAZE_FACING, HAZE_FACING_DEG, HAZE_FACING_SUN_DEG, HAZE_FACING_WATER_DEG,
    PENALTY_SUN_ZENITH_DEG, PENALTY_FEATHER_CAP_DEG, PENALTY_SHARED_FEATHER, penaltyWeight, glintPenalty, hazePenalty, viewPenalty, pixelRank, shares, RULES, SELECTION_RULE, DEFAULT_RULE, isSelection, rankOf,
  };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.Coverage = api;
})(typeof globalThis !== "undefined" ? globalThis : this);

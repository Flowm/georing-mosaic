# Plan

Agreed in a design session and confirmed by the owner on 2026-11-11. Milestones
one to four of "Build order" are built: the compose stack builds a Slot every
hour, `georing-slot` builds one from a shell with the same flow,
`georing-backfill` queues past Slots, and `georing-compare` judges the Recipe
on the Comparison scenes.

Terms in capitals are defined in `GLOSSARY.md`. Reasons for the seven decisions
that were real trade-offs are in `docs/adr/`; this file does not repeat them.
What was looked up and measured on the way, such as the data sources, the
behaviour of satpy, Prefect and the COG driver, and what a Slot costs, is in
[notes.md](notes.md).

## Decisions

### Inputs

- **Satellite set:** GOES-East (GOES-19), GOES-West (GOES-18), Meteosat at 0°
  (MTG-I1, also called Meteosat-12), Meteosat over the Indian Ocean
  (Meteosat-9, position `meteosat-iodc`, since 2026-11-14) and Himawari
  (Himawari-9). The set is a setting. Meteosat-9 fills the India seam, where
  the others view the ground at about 80° (ADR 0005), and takes the ground
  where its 3 km pixels are finer than its neighbours' slanted ones, or
  where they look through haze, glint or twilight: 25–54% of 10 to 110°E
  (ADR 0007).
- **Slot:** a full clock hour. A Slot uses each satellite's scan that starts on
  that hour (ADR 0002).
- **No detail is discarded in processing.** The 0.5 km red band is used, so
  Meteosat at 0° needs both of its collections (normal and high resolution).
  The one exception is Meteosat-9's 1 km HRV band, which covers part of its
  disk only (ADR 0005); see "Open items".
- **City lights:** NASA's yearly Black Marble from NOAA-20 (VJ146A4, 2025),
  radiance and a land mask at 500 m, which the flow builds once into a COG
  under the work directory with the owner's NASA Earthdata login, and which
  the Recipe puts on each satellite's finest grid (ADR 0006). Black Marble
  has no tiles south of 70°S; there the land comes from the GSHHS mask.

### Products

- **Each Slot publishes one file, its Mosaic.** The four Renderings were
  published too at first, as COGs in each satellite's own view at 0.5 km.
  They were taken out on 2026-11-12: satvis, the one consumer, reads only the
  Mosaic, and they were half the storage and four encodes per Slot.
- **Rendering:** the satellite's own geostationary projection at its finest
  resolution, 0.5 km (3 km for Meteosat-9), written lossless to scratch, where
  the Mosaic is joined from it and compressed once.
- **Mosaic:** Web Mercator at the resolution of zoom 8 (611 m per pixel at the
  equator, 65,536 px across) in 512 px tiles aligned to the web tile grid
  (ADR 0001), lossy WebP at quality 90 (ADR 0004). The full-resolution tiles
  are the 512 px web tiles of level 7, and each overview is the level below.
- **Recipe:** our own satpy composite, `georing`, under `src/georing/satpy`.
  It keeps the structure of satpy's `geo_color` and is tuned toward CIRA's
  GeoColor ([Miller et al.
  2020](https://journals.ametsoc.org/view/journals/atot/37/3/JTECH-D-19-0134.1.xml))
  on the tuning set of Comparison scenes and checked on the holdout set. What
  it changes and what is left is in the notes, under "Recipe". It departs
  from CIRA on purpose in four places. Where a satellite looks into a low sun's
  reflection over the sea, along its limb at dawn or dusk, CIRA's day layer
  burns out to white and ours gives way to the night layer. And the city
  lights come on as the sun sets: CIRA's, and ours until 2026-11-22, are at
  full strength once the night layer is in, at a sun of 86°, 4° above the
  horizon. Ours are dimmed by up to three powers of ten, lifted on a smooth
  step as the sun goes from 80° to 90°, so that they are full by sunset and
  the bright city cores come on first. CIRA's Himawari draws cloud about 4%
  bluer than its other satellites, and ours did until 2026-12-09; Himawari's
  tone curve from level 140 up now draws it as white as theirs, so cloud
  matches at a Seam. And bright ground and cloud seen slantwise, from a view
  of 68° to 80°, lose their tint, which turned Antarctic ice cyan on every
  limb. The owner judges when it is close
  enough; that judgement is open.
- **Meteosat-9's day colour** is looked up in a table of the colour its
  neighbours show for each combination of SEVIRI's red, 0.8 µm and 1.6 µm
  bands, made by `georing-fit-colour` from what each pair sees at the same
  time: MTG-I1 everywhere, and Himawari over clear land, which brings South Asia's
  green (the notes, under "SEVIRI", say why not its sea). It then takes
  FCI's tone curves (ADR 0005). Where the table never saw the bands the
  colour fades to a neutral grey: from a view of 58° to 66°, a sun of 80° to
  88°, the brightest band from 110 to 130%, and over water a glint angle
  from 22° to 12°. Before that, cloud and haze over water lose their tint,
  keeping their brightness, as the sun goes from 64° to 76°; over land it
  greyed bright desert and hazy fields too. The grey is the uncorrected
  0.8 µm band divided by the sun taken no lower than 60°. By night its low-cloud ramp starts 2.6 K
  higher over land and 3.3 K over sea than the other sensors': SEVIRI's
  10.8 − 3.9 µm difference runs that much above FCI's over the same clear
  ground. How both were measured is in the notes, under "SEVIRI".
- **Comparison scenes:** a tuning set of twenty-three, seventeen on
  2026-11-10, the low-sun, two limb and Meteosat-9 glint scenes on 15, 16
  and 19 November and two low-cloud scenes on 12 December, which the Recipe is
  fitted to, and a holdout set of two at other places, which is only
  measured: Meteosat's two on 2026-11-14. Ten more holdout scenes were
  dropped when SLIDER no longer held their references: Himawari's three and
  two of Meteosat's on 2026-09-14 on 2026-11-18, GOES-East's three on
  2026-09-14 and Meteosat-9's two on 2026-10-01 on 2026-12-10. Only MTG-I1
  has holdout scenes now (see "Open items"). They are listed in the notes,
  under "Recipe". The reference is CIRA's GeoColor from
  SLIDER, in each satellite's own view at 1 km (3 km for Meteosat-9).
  `georing-compare` renders each scene and writes it beside its reference.
  For Meteosat-9 the reference is a check of the look only: its colour
  follows MTG-I1, not CIRA.
- **Seam:** a feathered band, written in our own code. satpy's multi-scene
  blend is experimental and a wide weighted average shows high clouds twice.
  By best-view selection (GLOSSARY.md), a pixel comes from the satellite
  whose pixel is finest there: each view
  ranks as the view angle at which a 1 km pixel would be as large as its
  own, cos(rank) = cos(view angle) / pixel km, plus a penalty for the light
  it sees scattered: glint and haze, below (ADR 0007). For the four
  satellites of 1 km colour that is the view angle, so their Seams lie
  halfway, where both see the ground at about the same angle; Meteosat-9's
  3 km counts as 70.5° straight down. From 2026-11-18 to 11-29 the view
  angle alone ranked every satellite (ADR 0005). The band is where the two
  ranks differ by less than 5°, about 470 km on the ground between the two
  GOES. The width was chosen on the
  Slots of 2026-11-10 18:00 and 06:00 joined at 0.5°, 2°, 5° and 10°: 0.5°
  and 2° leave a line where the two satellites see haze, glint or dawn in
  different colours (off Brazil by day, at the date line at dawn, over India
  by day); 5° is the narrowest that turns each into a gradient; at 10° cloud
  is plainly doubled, most of all at 70°E. The mean gradient in the band falls
  to 0.92–0.97 of its value at 0.5° with 5°, and to 0.83–0.93 with 10°.
- **Glint at a Seam:** where a satellite looks into the sun's reflection on
  the sea, its view counts as up to 90° more slanted when the Seam is drawn:
  90° within a glint angle of 10°, fading on a smooth step to none at 40°,
  by day only (as the haze, below): about a degree per level the glint brightens
  clear sea, so that it weighs against the haze penalty (ADR 0007). From
  2026-11-20 to 11-29 it was 20° within 30°, none at 45°. Each satellite sees its glint in another place, and halfway
  between two of them one often does: GOES-East's at the GOES Seam at
  21:00, MTG-I1's off Brazil at 18:00, Meteosat-9's south of India at 01:00
  (2026-11-19/20). The Seam cut each patch off in a straight line; now the
  neighbour without glint takes the place, and where none sees it better the
  glint stays. It moves 1–3% of the Earth seen to a view up to 20° more
  slanted. A Seam moved by glint lies in the glint, and the 5° feather drew
  a soft straight edge across it (172°E at 22:00 and 28°W at 16:00 on
  2026-11-20). There the neighbour without glint feathers into the glinting
  view over 1° more per degree of penalty between them, and a view's weight
  falls to 0.2 at the full penalty: the glint fades out over about 8° of
  longitude. Only the neighbour's side widens, so no glint comes back where
  the neighbour took the place; both by at most 20° of the difference. The
  measurements are in the notes, under "satpy".
- **Haze at a Seam:** where a satellite looks through a long slant of sunlit
  air, its view counts as more slanted too (ADR 0007):
  - 22° per unit of the index (1 / cos(view angle) − 1) / sin(sun elevation)
    past 1, with no cap, the sun taken no lower than 5°;
  - the index 1.6 times as large with the sun behind the satellite (phase
    angle under 30–40°) or ahead of it (over 70–90°) once the sun is above
    10–20°, as high as where that was measured;
  - another 1.5 times its value added where the view faces the sun (phase
    over 110–130°) once it is 3–6° up, over water from 15° less once the sun
    is above 10–20° (the Recipe's land mask, blurred by 0.5°);
  - by day only, as the glint: where the sun is low the join by day, with
    the penalties, and the join by night, without, are mixed from a sun of 2°
    to 4° (sun zenith 88° to 86°, `PENALTY_SUN_ZENITH_DEG`), where the
    Recipe's day layer comes in (the TwilightCompositor's `lim_high`). Below
    4° a Rendering is its infrared night layer, so the views change hands
    there, where both are infrared;
  - where both views carry a penalty the Seam widens by a quarter of the
    smaller one, and the view with more penalty reaches as far as the one
    with less, as far as both carry 20°. A glinting view against a clean one
    still feathers in only from the clean side.

  Over sea such a view shows the sun's light off the water as a veil, over
  land only haze it keeps its detail through (2026-12-09, the Bay of Bengal
  at 09:00): the Recipe leaves the light the air scatters into such a view as
  a milky veil, and at twilight as a band of colour. Fitted on clear sea,
  against Meteosat-9's steep view, on 20 Slots. What changed, with the
  figures in the notes under "satpy":
  - Until 2026-12-13 the haze penalty faded in from a sun of −2° to 2° and
    the glint's from 0° to 5°, so they chose between night layers: on
    2026-11-24 04:00 at 25°N, 38–42°E (sun 1–4°) MTG-I1 at 51–55° carried
    99–217° of haze and Meteosat-9 at 32° 20–24°, and Meteosat-9's 3 km took
    ground, with a pale blue sheet of false low cloud, in a strip along the
    terminator. With the day layer, 2.3–14% of the ground under a sun of −2°
    to 8° changes owner on five Slots, the land there gains MTG-I1's 1 km
    lights and the sea shows the slanted night layer, 3–12 levels greyer, as
    by night.
  - Faded in that way (2026-12-13), the penalties crossed at a sun of 4–5°,
    inside the day layer's ramp, and the 5° feather drew a line of the
    slanted view's twilight colour along the dusk (99°E, 35°S at 12:00);
    mixing the two joins over that ramp laid the colour across all of it.
    Mixed from 2° to 4°, the land under a sun of −2° to 2° keeps that gain,
    the land at 2–4° comes halfway back, from 4° the Mosaic is as before, and
    a straight Seam across the night side south of Madagascar (2026-11-28
    15:00) went too.
  - A cap of 80° let both views saturate near the terminator, and the
    slanted one won back a band (south of Madagascar at 15:00 on
    2026-11-28).
  - Without the wider Seam two hazy views rank steeply against each other,
    and the 5° feather alone drew hard lines between them near their limbs
    (over Tibet at 09:00, at 58°N and 60°S, on 2026-11-29).
  - Until 2026-12-14 only the side of the view with less penalty widened,
    and where Meteosat-9's dark sea met Himawari's veil over the Bay of
    Bengal at 08:00–10:00 Himawari's share rose from none to half within
    about 1° of longitude, a straight line at about 91°E on the test stack.
- **Limb:** a Rendering is not used where its satellite is more than 85° from
  vertical. Beyond that the pixels are smeared streaks. Its share fades out
  over the last 5° before that, so that where a neighbour takes over there
  is no line: near the poles both neighbours often see a place within 5° of
  each other, and a share cut off at 85° left hard arcs (north of
  Scandinavia at 2026-11-19 03:00, where MTG-I1 still had about 0.7 of the
  blend when it stopped). Where no neighbour sees the place, the Rendering
  keeps its colour to its limit. The angle is the
  larger of two: from where the satellite actually was during the scan,
  which the Rendering carries in its tags, and from its grid's nominal
  position on the equator. Meteosat-9's inclined orbit takes it up to about
  9.7° off the equator; the true position cuts what it did not scan, the
  grid's what its grid does not hold. The limit was tuned on
  real images like the Seam. Without Meteosat-9 this opens a gap around 70°E
  poleward of about 45° latitude; with it the gap there begins near 70°.
  Poleward of 76.5° no geostationary satellite sees any longitude. Where a
  satellite scanned nothing its Rendering is transparent, by night too, so a
  neighbour or the gap shows: Meteosat-9's scans miss rows at the ends of
  its grid, and its night layer drew them as opaque black (the notes, under
  "satpy").
- **Deadline:** a Slot builds as soon as all its Disks are present, typically
  from 14 minutes past the hour. At 35 minutes past it builds without any Disk
  still missing. The measurement behind 35 is in the notes, under "Arrival
  times".
- **Missing Disk:** the neighbours fill what they can see and the rest stays
  transparent. The catalogue records which Disks contributed. A Disk that
  arrives later causes the Slot to be built again from all its Disks, and
  replaced if that adds a Disk. Joining the late Disk with the published
  Renderings of the others would save about 12 minutes and 3 GB per rebuild,
  for about one Slot in ten; it was built first and taken out, because it
  was the most delicate path in the flow and made a rebuilt Mosaic from
  lossy copies. A rebuild replaces a Mosaic only by a better one: a rebuild
  that would lose a Disk, or add none, publishes nothing. It fetches the
  Disks the Mosaic lacks first and stops if none of them can be had, before
  downloading and rendering the others: in the EUMETSAT outage of
  2026-11-17/18 every rebuild took 24–30 minutes to find that out, and each
  pushed the next Slot of the hour back by up to 40 minutes. Imagery from
  another Slot is never used as a stand-in, and that includes the same
  satellite's scan at 10 minutes past: a possible later addition for GOES and
  Himawari, ruled out for Meteosat by ADR 0002.

### Flow

- **One Prefect flow per Slot,** with the Slot time as its parameter, scheduled
  at 10 minutes past each hour. The same flow serves backfills and rebuilds.
  A scheduled run builds the hour it was scheduled in, however late it
  starts: after an outage the worker runs the runs it missed, and each must
  build its own hour. A Slot that has not begun is refused.
- **One flow, named after the project.** The flow is `georing-slot`, and a
  run is named after its Slot, such as `georing-slot-20261111T2000Z`, so that
  it can be told apart on a Prefect server shared with other projects. There
  is no second flow for backfills: a backfill is runs of the same flow for
  past Slots. A run the scheduler creates ahead keeps Prefect's random name
  until it starts.
- **Steps:** per satellite a download step that polls once a minute until its
  files exist or the deadline passes, then a render step; then the Mosaic's
  join, encode and publish steps; then one index step. Each step that computes
  runs in a child process of its own (`georing.step`). After 30 minutes the
  flow kills an unfinished compute step and its children and marks it failed.
  A download gets five minutes, so a source in trouble holds a Slot's downloads
  no more than five minutes past its deadline. Most take under 80 s.
  From 2026-12-10 to 12-13 the Data Store's downloads hit the limit six
  times and were tried again. In the EUMETSAT outage of 2026-11-17/18
  Slots ran 40 to 48 minutes. A step inherits none of the EUMETSAT and
  bucket credentials and has only those it is handed: the two Meteosat
  downloads and the look-back for late Disks get the EUMETSAT key.
- **One Disk's failure does not cost the Slot.** A Disk that cannot be
  downloaded or rendered is left out and recorded as missing. Without an
  EUMETSAT key the flow skips both Meteosats without polling. A Disk the
  source does not hold by the deadline is to be expected, so its download
  task ends without failing and the run logs one warning line for it; until
  2026-11-22 the task failed, and Prefect logged each with a traceback.
- **A Disk is whole when each of its files is there,** named by what it
  holds: each band of a GOES scan, each of the ten segments of each Himawari
  band, a product of the scan on the hour in each Meteosat collection that is
  not cut short, with chunks 1 through 40 in each FCI collection or one
  native file for SEVIRI. Of two productions of one file the later is taken, and one
  fetched in an earlier poll is removed. Until 2026-12-14 the files a pattern
  matched were counted, so two productions of one band could pass for a
  missing other, and a Meteosat scan both cut short (a `-PART-` product of
  15 s, as MTG-I1's of 2026-12-12 09:00) and whole would have read as no
  Disk.
- **A Rendering that lacks part of its disk is joined and named.** The
  render step measures the share of its disk, within 80° of vertical, that
  is transparent; above 1 % the run logs a warning and the Item names the
  Disk in `georing:partial_disks` with that share. Whole Renderings lack
  0.1 % at most. Such a Disk is not left out: what it holds is still the best
  view of most of its disk, and no rebuild is asked for it, as the source
  rarely mends a scan. Until 2026-12-14 nothing noticed: GOES-18's blue band
  of 2026-12-11 19:00 held no value in 22 million pixels, and the Item listed
  all five Disks as whole.
- **Scratch is removed when a run ends,** failed or not. What a run that was
  killed leaves is removed by a later run once nothing has touched it for
  three hours. Each attempt at a Slot has a scratch directory of its
  own: until 2026-12-14 a second attempt in those three hours downloaded into
  the first one's, and what that had left of a Disk was read with it.
- **Late Disks:** after its own Slot, the run of the hour looks back over the
  last 48 Slots and queues a rebuild for each one that
  lacks a Disk its source now holds. A Slot with no Mosaic at all, whose run
  failed or never started, lacks every Disk; it counts for six hours, and only
  if an older Mosaic exists, so neither a new deployment nor a long outage
  builds days of Slots unasked. A longer gap is a backfill. The same rebuild
  is queued once in six hours: a source can answer a search but fail the
  download, and a rebuild queued every hour for each of 48 Slots would fill
  the catch-up queue, while one queued once was never tried again. A source that cannot be asked is
  asked again next hour and does not fail the run. The sources are asked in a
  step of its own, under the time limit, and never from the flow's own
  process. The setting `rebuild_late` (`GEORING_REBUILD_LATE=false`) turns
  the looking back off, for a source's outage; a backfill then fetches what
  is lacking.
- **What a Slot lacks is read against the Satellite set as it is now:** the
  positions in it that its Item's `georing:disks` does not name. The run of
  a Slot, the look-back and a backfill all ask so (`flow._lacking`). Until
  2026-12-14 the look-back and a backfill read the Item's
  `georing:missing_disks`, so a Slot built whole before a position was added
  was never rebuilt for it, while its own run would have been.
- **One flow run at a time:** the worker starts with `--limit 1`.
- **Catching up never holds up the Slot of the hour.** Rebuilds and backfilled
  Slots wait in a work queue of their own, `catch-up`, which the worker serves
  after the default one. A run that has started is not interrupted, so a
  long rebuild still delays the next Slot; a rebuild that adds nothing now
  ends after its first downloads.
- **Backfill:** the command `georing-backfill START [END]`, run in the worker
  container, queues a run of `georing-slot/hourly` for every Slot in that time
  that is not done or lacks a Disk, newest first, in the catch-up queue. With
  `--force` it queues every Slot, to build each again whatever it has. It was
  a flow of its own at first; that put a second flow on the server whose runs
  built nothing. Beside the hourly run there is room for one or two caught-up
  Slots an hour.
- **GOES band alignment.** Match ABI chunk boundaries across resolutions
  before generating the layers, for both full Disks and Comparison
  scenes. This lets the day layer and twilight share angles. Keep
  satpy's 2×2 sharpening groups together.
- **Renders run one at a time by default,** in the order their Disks arrive.
  A render uses eight threads by default (`GEORING_CORES`). On a larger machine,
  `GEORING_PARALLEL_RENDERS` lets the worker run several at once. The join
  and encode use the combined thread count.
- **Satellite angles in strips.** Within each dask chunk, have satpy
  compute the satellite azimuth and zenith a few rows at a time. This
  keeps pyorbital's temporary arrays small when two renders run together
  and preserves the chunk boundaries used for the rest of the Recipe.
  Each render builds its graph in a separate process. Check the wrapper
  around satpy's private `_get_sensor_angles_ndarray` when upgrading satpy
  or changing that process model. The lazy chunk test checks that the
  graph retains the wrapper after the original function is restored.
- **MTG-I1 render memory.** Keep FCI's red band in its original rows
  and split it across columns. After upsampling, match the other bands
  to red's chunks so dask can reuse the sun and satellite angles. This
  keeps satpy's sharpening pairs intact and brought peak RSS down to
  about 17 GiB on eight threads (notes, "FCI"). Cropped Comparison
  scenes keep the reader's chunks. Check full Disks with
  `tests/render_pixels.py` when changing the Recipe or upgrading satpy.
- **Himawari render memory.** Set dask's chunk target to 16 MiB while
  satpy loads a full AHI Disk. The visible bands and twilight use
  different satellite positions. Smaller chunks let satpy compute both
  sets of angles with a peak RSS of about 9 GiB on eight threads. Cropped
  Comparison scenes keep the usual 32 MiB target. The full Disk test
  checks both layouts on the same Himawari Disk.
- **Docker limits CPU time for the whole worker** with `GEORING_CPU_LIMIT`
  (default 16 CPUs). Linux schedules the threads across the available CPUs.
  Previously, two workers on one host both chose the first 16 logical CPUs
  and left the other 16 mostly idle. The Prefect server has no CPU quota.
  Compose sets no memory limit.
- **No push notifications.** The AWS and EUMETSAT feeds exist but are not used.

### Catalogue and storage

- **Static STAC,** written as JSON files beside the Mosaics: a root
  `catalog.json`, one Collection `mosaic` that lists every Item, and one Item
  per Slot. A reader has every Slot after two requests. Until 2026-11-13 the
  Collection listed one catalogue file per day, which cost a reader a request
  per day and the code a walk over the folders. The Item records which Disks
  the Mosaic was built from, which it lacks, which lack part of their disk,
  and the attribution each provider asks for.
- **Each item link in the Collection carries its Item's `datetime`,** the
  Slot in RFC 3339 UTC (`2026-11-13T15:00:00Z`), so a client builds the
  timeline from `collection.json` alone. Consumers may rely on it. STAC 1.1
  allows Common Metadata on links, and its schemas check the field there. Before
  2026-11-13 a link carried no time, so a client had to read the Slot off the
  file name or fetch every Item. If Slots ever get `start_datetime` and
  `end_datetime`, those go on the links the same way. Item ids, file names and
  `latest.json` stay as they are, so a client that reads the name still works.
- **`latest.json`** names the newest Slot that has a Mosaic, with the Disks it
  was built from and the ones it lacks, for clients that want only that, and
  so a consumer can tell when the data is stale.
- **Links are relative** and Items sit beside their products, so the tree can
  be served from any prefix. The layout is in `src/georing/catalogue.py`.
- **Each Item carries the attribution** its data providers ask for, as two
  lines at most (`georing.satellites.attribution`): the satellites NOAA
  distributes grouped by provider, with NOAA's disclaimer once
  ("GOES-19, GOES-18: NOAA. Himawari-9: JMA, via NOAA. No endorsement by NOAA
  is implied."), and EUMETSAT's own line once for both Meteosats. Until
  2026-11-23 each satellite had a line of its own, with the disclaimer on
  each GOES and the JMA's name in full; Items written before keep theirs.
- **The catalogue is the record of which Slots are done** (ADR 0003).
- **The output location is a URL setting,** `output_url`: a path for a host
  directory, the default, or `s3://bucket/prefix` for a bucket (Cloudflare R2
  is the one meant). `georing.storage` holds the two behind one interface.
  Paths start with the product and then the date: `mosaic/YYYY/MM/DD/…`.
- **A bucket is reached with settings of our own,** `GEORING_S3_ENDPOINT_URL`,
  `GEORING_S3_ACCESS_KEY_ID` and `GEORING_S3_SECRET_ACCESS_KEY` in `.env`, not
  with the `AWS_` variables: those would also reach the anonymous client that
  downloads from NOAA's buckets, and an endpoint set there sends the
  downloads to the wrong host. The key needs to read and write objects; it
  needs no delete, because an upload to a bucket shows up only when complete
  and nothing is renamed.
- **JSON in a bucket is stored with `Cache-Control: no-cache`:** every
  catalogue file is rewritten as Slots arrive.
- **The pipeline deletes no product.** How long Mosaics are kept is for
  whoever runs it: a lifecycle rule on a bucket, or nothing at all for a
  directory, which is meant for testing and grows by up to 10 GB a day.
- **The index step lists the store and rewrites the Collection, the root and
  `latest.json`.** The list is read off the store each time, so it follows a
  rebuild, a backfill and whatever a lifecycle rule removes. Its cost grows
  with what is kept: 124 bytes of list and two keys to look through per Slot,
  which is 1.1 MB and 18 list requests after a year kept in full. An Item is
  written after its image, so an Item means both are there; where a lifecycle
  rule removes them, one rule for the `mosaic/` prefix keeps it so. If every
  try of the index step fails, the Slot is there but not listed until the
  next build writes the list again.
- **A rebuild writes its image under a name of its own** and then replaces
  the Item, which points to it: `georing_mosaic_20261110T1800Z.tif` first,
  then `georing_mosaic_20261110T1800Z_built20261110T2014Z.tif`. Until the
  Item is replaced the old Item and image stand as they were, so a failure
  between the two leaves nothing that disagrees, and a cache in front of the
  bucket has nothing under the new name to serve stale. The old image stays,
  like every product, until whatever removes products removes it. A reader
  takes the image from the Item's `assets.image.href` or from `latest.json`,
  never from the Item's name. Until 2026-12-14 a rebuild replaced the image
  under the same name, and Cloudflare served the old one's byte ranges for
  hours after (2026-11-29 06:00, `geo-test`).
- **Raw downloads** live on the worker's scratch disk and are removed when
  their Slot finishes.

### Hosting and packaging

- **Compose file with two services:** the Prefect server as a single container
  on SQLite with no Redis, and the worker (ADR 0003).
- **Worker size:** 8 cores and 32 GB of RAM. Milestone one built both test
  Slots inside that: 23 minutes per Slot and a peak of 21 GB.
- **Python 3.14.** Prefect supports 3.15, but `pyresample`, `pykdtree`, `h5py`,
  `numcodecs` and `bottleneck` publish wheels only up to 3.14. satpy 0.60.0's
  own tests stop at 3.13, but it built both test Slots on 3.14.7; the two
  workarounds that needed are in the notes, under "Python 3.14".
- **`uv`** for dependencies, and one Docker image for the worker. The server
  uses Prefect's official image at the same pinned version.
- **satpy is pinned to a release.** Its static files are fetched when the image
  is built, so a run downloads only satellite data.
- **Settings** are what differs between places it runs: the satellite set, the
  output URL and the bucket's address and key, the work and static
  directories, the cores a render uses and how many renders run at once.
  Their defaults are in `src/georing/settings.py`, and an environment variable
  named `GEORING_` and the setting overrides each; a deployment keeps them in
  `.env`. What nothing
  varies is a constant beside the code that uses it: the Seam width, the limb
  limit, the WebP quality, the deadline and the step time limit.
- **The EUMETSAT key and secret** come from the environment variables
  `EUMETSAT_CONSUMER_KEY` and `EUMETSAT_CONSUMER_SECRET`, kept in a `.env`
  file that git ignores (`.env.example` shows the shape).
- **Deployments** are declared in `prefect.yaml` and registered when the worker
  container starts: `georing-slot/hourly`, on the schedule.
- **The worker runs as the owner of the output directory,** not as root, so
  the products in a host directory belong to that user: user 1000, unless
  `GEORING_UID` and `GEORING_GID` in `.env` name another.
- **Names:** the repository is `georing-mosaic`; the Python package, Docker
  image and bucket prefix are `georing`.
- **Alerting:** none in the first version beyond the Prefect UI.
- **Licence:** MIT, in `LICENSE` since 2026-11-12. The repository is private at
  first.

### Consumer

satvis reads the Mosaic directly from the bucket. That is a separate change in
the satvis repository; what it needs is in the notes, under "COG, writing and
reading".

## Build order

1. **One Slot as a plain script, without Prefect.** Done on 2026-11-11: all of
   these held then. The report of each step was removed once its figures
   were in the notes.
   - For one daytime Slot and one night-time Slot it writes four Renderings and
     a Mosaic to a directory.
   - It reports, per step, wall time, peak memory, bytes downloaded and output
     file size.
   - The Mosaic's tiles are confirmed aligned to the web tile grid at every
     overview level.
   - It ran on a machine no larger than 8 cores and 32 GB, or the report says
     what size it needed.
   - Each estimate is replaced by its measurement; they are in the notes,
     under "Measurements".
2. **Comparison scenes** against the reference products, and the Recipe tuning
   that follows from them. Built on 2026-11-11; the owner's judgement is open.
3. **The Prefect flow and the compose file.** Built on 2026-11-11. The stack
   built the Slot of 09:00 UTC that day on its schedule: started at 09:10,
   done at 09:32, with all four Disks.
4. **Backfill.** Built on 2026-11-11. A backfill of 04:00 and 05:00 UTC built
   both Slots, newest first.
5. **The satvis layer,** in the satvis repository.

## Open items

- **Meteosat-9's night is darker than CIRA's.** On night-low-seviri
  (2026-12-12 17:00) its low cloud and sea are 7–12 levels darker than
  CIRA's GeoColor of Meteosat-9, while MTG-I1's matches CIRA's within 1–2.
  Where best-view selection hands a place between the two by night, the
  low cloud jumps in brightness; part of that is the satellites' infrared
  (CIRA's two differ too), part this. Look at the night layer's constants
  for SEVIRI against night-seviri and night-low-seviri.
- **EUMETSAT licence.** Confirm the reading in ADR 0002 with EUMETSAT before
  the product is public. The policy lists hourly SEVIRI data, Meteosat-9's
  among them, as Core data like FCI's (notes, "Licences and attribution").
- **Meteosat's late cluster.** Find out whether products stamped near 30 past
  were already downloadable near 14 past: try the download at 15 past on such
  a Slot, or poll the search API for several hours (about one such scan every
  two hours). If they were, nearly every Slot is complete by 17 past and the
  deadline can come down from 35.
- **Cross-origin range requests on R2.** Whether a public R2 bucket needs extra
  CORS settings for them is unknown.
- **The owner's judgement of the Recipe.** The side-by-side images are in
  `work/comparison/georing/` after `georing-compare`, those of the Recipe
  before it was tuned in `work/comparison/baseline-4beb0f0/`. The holdout set
  says the night changes and the twilight compositor hold on another day;
  Himawari's sun glint and snow miss their targets. On 2026-11-15 the owner
  judged the twilight at 78–84° closest to CIRA's, and named two gaps: low
  cloud and sea past 84°, which CIRA draws with ProxyVis over the ocean, and
  the city lights, then 3 km and finished on the infrared grid. The lights
  are now 500 m (ADR 0006); ProxyVis is open. What still differs from CIRA is
  listed in the notes, under "Recipe".
- **The references are not kept.** SLIDER holds some weeks, and the copies
  under `work/comparison/reference/` are not in git: they are CIRA's images.
  On 2026-11-15 the local `work/` was deleted and five holdout references
  (2026-09-14, Himawari and Meteosat) were lost for good; their scenes were
  dropped. On 2026-11-18 every remaining scene's reference was in
  `work/comparison/reference/`; that directory was deleted again later, and
  on 2026-12-10 five more holdout references (GOES-East's three and
  Meteosat-9's two) were gone from SLIDER, their scenes dropped. The holdout
  set is now h-lowsun and h-limb-dusk, both MTG-I1's. Decide where the
  Comparison scenes' references and Disks are to live, and build a new
  holdout set for every satellite on a day SLIDER still holds.
- **The two sides of a Seam differ in colour.** The 5° feather turns the line
  into a gradient; the difference itself remains. Off Brazil at 18:00
  Meteosat's side of the sea was grey-beige and GOES-East's blue, until the
  Seam gave way to glint (above); at the date
  line at dawn Himawari's side is grey and GOES-West's blue; at 70°E, viewed
  at a low angle from both sides, haze differed by day until Meteosat-9 came
  between them. Each satellite looks at
  the same sea from another side of the sun, so the Recipe would have to
  correct for the direction of view to close it. The feather was chosen on two
  Slots between 32°S and 32°N. Poleward of 50° it was looked at on the 18:00
  Slot only: the Seams are gone there too, and the Mosaic covers the same
  pixels as at 0.5°.
- **A third view's share jumps at a Seam.** How far a view feathers in
  depends on the penalty of the lowest-ranked view, so where the two best
  views carry different penalties a third view near them reaches a different
  distance on either side of their Seam line: 0 to 7.5% of its weight
  across 0.02° of rank in a constructed case (Meteosat-9 clear, MTG-I1 and
  Himawari hazy). Where three views overlap (India, Tibet, the Bay of
  Bengal) that can be a step of a few levels; not yet looked for in a
  Mosaic. Taking the smaller penalty of the best two would make it
  continuous.
- **The catalogue is not checked against the STAC schemas in the tests.** The
  tests follow every link and check the fields we set. On 2026-11-13
  `stac-validator validate --recursive` passed on a catalogue of three Slots
  written by the index step (the Catalog, the Collection and three Items, all
  valid STAC 1.1.0). It fetches the schemas over the network, so it is not
  part of the tests.
- **Output to a real bucket.** The compose stack has written to a Cloudflare
  R2 bucket since 2026-11-12. On 2026-11-13 it built the eleven Slots from
  03:00 to 13:00 on its schedule, each with all four Disks, in 14.5 to 16.8
  minutes with two renders at once on 32 CPUs. The publish step of the 13:00
  Slot took 5 s for a Mosaic of 328 MB. Read back through the S3 interface on
  2026-11-12, a Mosaic answered a byte-range request with 206 and an
  `If-Match` with a wrong ETag with 412. Not yet checked: reading it over the
  bucket's public address and from a browser (cross-origin), and lifecycle
  rules.
- **Meteosat-9's HRV band.** SEVIRI's 1 km broadband band could sharpen its
  part of the Mosaic where it covers the disk, at the cost of a step in
  sharpness where it ends. Not tried.
- **Meteosat-9's colour against CIRA.** Its Comparison scenes differ from
  CIRA's Meteosat-9 GeoColor by 11 to 29 levels by day: CIRA paints its sea
  grey and its land greener than MTG-I1 shows them. By night they differ by
  4 to 26. Whether the made-up colour is close enough at its Seams is the
  owner's judgement, with the Recipe's.
- **Meteosat-9's colour table** was made from MTG-I1 on five Slots, three
  in November and two in September, and Himawari's clear land on six. Snow is
  thinly covered, and the hazy Arabian Sea stays salmon in the morning: the
  table cannot tell pollution haze from dust. A table made from more seasons would tell whether it
  holds through the year.
- **Who serves the Indian Ocean next.** Meteosat-9 is old and serves the
  Indian Ocean as EUMETSAT's "best effort". When it is replaced, the new
  satellite's bands decide whether its colour table still applies.

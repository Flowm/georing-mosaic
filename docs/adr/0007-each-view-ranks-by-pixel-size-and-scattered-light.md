---
status: accepted
---

# Each view ranks by its pixel size and the scattered light it sees

From 2026-11-18 each pixel of the Mosaic came from the satellite that sees it
most steeply (ADR 0005), and Meteosat-9 took 23 to 93°E. Its pixels are 3 km
straight down; MTG-I1's and Himawari's colour bands are 0.5 to 1 km. Over East
Africa, Arabia, Turkey, the Black Sea and Tibet the Mosaic showed Meteosat-9's
3 km where a neighbour saw the same ground at 0.5 to 1 km, often at nearly the
same view angle (49.4°N 24.3°E at 10:00 on 2026-11-24: Meteosat-9 at 60.1°,
3.2 × 6.5 km; MTG-I1 at 61.2°, 0.5 × 1.1 km).

Ranking by pixel size alone ran on a test stack (prefix `geo-test`) from
2026-11-25 00:00, beside `geo` from the main branch. It kept the detail but
showed what a slanted view sees through sunlit air: milky bands where MTG-I1
or Himawari looked in at 55–75° (Arabian Sea, India, the Bay of Bengal), a
white band down 55–70°E in the afternoon, a cyan band over Madagascar at dusk,
a dark one along East Africa at dawn, and neighbours' glint kept where
Meteosat-9's steep view was clean. By day 7–10% of 10 to 110°E was more than
25 levels brighter than in `geo` on ground `geo` showed dark. So best-view
selection, the rules by which the join gives each place to a Rendering
(GLOSSARY.md), ranks every view of a place:

- **Each view ranks as the view angle at which a 1 km pixel would be as
  large as its own** (`georing.mosaic.seam_rank`): a pixel's footprint grows
  about as 1 / cos of the view angle, so cos(rank) = cos(view angle) /
  `pixel_km`. A 1 km imager's rank is its view angle; Meteosat-9's 3 km
  straight down counts as 70.5°. The pixel size is the satellite's,
  `Satellite.pixel_km` in `satellites.py`: 3 for Meteosat-9, 1 for the others.
- **The light a view sees scattered adds to its rank**, for every satellite
  alike (`view_penalty`), in degrees of about a level of brightness each:
  - *glint* (`glint_penalty`): 90° within 10° of the sun's mirror image,
    none beyond 40°, on a smooth step. That follows how much glint
    brightened GOES-East's clear sea on 2026-11-19 (75 levels at 15–20°,
    47 at 20–25°, 29 at 25–30°, 20 at 30–35°, 7 beyond 40°). It was 20°
    from 30° to 45°, which a neighbour could not outweigh against
    Meteosat-9's 70.5°;
  - *haze* (`haze_penalty`): 22° per unit of the index (1 / cos(view
    angle) − 1) / sin(sun elevation) past 1, with no cap, the sun taken no
    lower than 5°, the index 1.6 times as large where the sun stands behind
    the satellite (phase angle under 30–40°) or ahead of it (over 70–90°)
    with the sun above 20°, not at all below 10°, where it was not measured,
    with another 1.5 times its value added where the view faces the sun
    (phase over 110–130°) and the sun is above 3–6°, at any height of it,
    and over water from 15° less as the sun rises from 10° to 20° (the
    Recipe's land mask, its share of water at 0.1° blurred by 0.5°);
    all by day only: where the sun is low the selection by day and one by
    night, without the penalties, are mixed from a sun of 2° to 4°
    (`penalty_weight`), where the Recipe's day layer comes in; below it the
    Rendering is its infrared night layer. On clear sea a neighbour's Rendering was brighter than
    Meteosat-9's steep view by a median of 9 levels where the index was
    0.9–1.2, 17 at 1.2–1.6, 33 at 1.6–2.2, 44 at 2.2–3 and 61 at 3–5 (20
    Slots, 2026-06-21 to 11-24); at phases under 35° or over 70° by 20–30
    levels more.
- A Seam widens toward, and a view loses weight to, a neighbour with less
  penalty by at most 20° of the difference, as glint did before: a large
  penalty decides who takes a place, not how wide the feather is.
- Where both views carry a penalty, the Seam widens by a quarter of the
  smaller one. Two hazy views near their limbs under a low sun rank steeply
  against each other, 15° of rank per degree of longitude over Tibet at
  09:00, and the 5° feather drew a hard straight line between them on the
  test stack (90°E at 20–48°N at 09:00, 89–93°E at 52–61°N at 06:00–08:00,
  93–99°E at 58–69°S at 11:00–16:00 on 2026-11-29). With it each is a
  gradient over 2–3° of longitude; the lift of dark sea on 12 Slots moved by
  at most 1 point.
- And as far as both views carry 20° of penalty, the one with more reaches
  as far as the one with less, so the Seam between two hazy views is as wide
  on either side; a glinting view still does not feather back into a clean
  one. Until 2026-12-14 only the side of the view with less penalty
  widened: over the Bay of Bengal at 08:00–10:00 Himawari's share rose from
  none to half within about 1° of longitude where it met Meteosat-9's dark
  sea, a straight line at about 91°E (2026-12-11 to 12-13). Widened on both
  sides, 0–3 points more of the Bay's dark sea is lifted more than 20
  levels (2026-11-17 05:00, 11-24 10:00, 11-28 09:00).

The result keeps a neighbour's finer view where it is clear and falls back
to Meteosat-9 where the neighbour looks through haze, glint or twilight;
where Meteosat-9 is the one in glint, its glint goes to a clear neighbour.

## Considered Options

- **The steepest view (ADR 0005), kept.** Seams are least visible; East
  Africa to Tibet stays at 3 km, and Meteosat-9's own glint shows as a flat
  grey disk over the Indian Ocean every morning.
- **Pixel size alone** (the test stack): the haze and twilight bands above;
  the colour difference along Meteosat-9's Seams 19–68 levels against 15–36.
- **Pixel size with the haze penalty, glint left at 20°**: no bands, but
  Meteosat-9's glint disk stays, since haze outweighed 20° of glint.
- **Glint as heavy, from 30° to 45° as before (50° at full)**: Meteosat-9's
  faint glint rim went to hazier neighbours; a lift of 20 levels or more on
  a ring of clear sea around it (2026-11-23 08:00).
- **Haze capped at 80°**: near the terminator both views saturated and the
  slanted one won back a band of twilight (south of Madagascar at 15:00 on
  2026-11-28); 20–25% of the dark sea lifted more than 20 levels at dusk,
  against 18–20% without the cap.
- **The phase at any height of the sun**: under a rising sun it alone
  decided between two equally slanted views. Greece at 06:00 (sun 5°,
  MTG-I1 at 50.5° and Meteosat-9 at 49.6°) went to Meteosat-9's 3 km for
  one Slot each morning, MTG-I1 facing the sunrise and its penalty 180–230°
  against 100–140°, though MTG-I1's Rendering was the clearer and much the
  sharper. Faded in from 10° to 20° of sun it goes to MTG-I1, and the lift
  of dark sea on 10 Slots moves by at most 1.6 points.
- **No more weight for a view facing a low sun**: with the phase term
  only above 10–20° of sun, a view facing a sun 6–15° up was ranked by its
  air mass alone. Himawari took the sea west of 100°E at dusk (11:00–12:00,
  10–35°S) facing the sun, 25–35° from its mirror image, its clear sea
  100–150 levels brighter than Meteosat-9's in a band with a hard edge,
  and MTG-I1 took inland southern Africa at 04:00 under a bluish veil with
  no more detail. The glint there is the sun's mirror image widened by a
  grazing sun (a Cox–Munk model with Fresnel reflection gives it 10 to 100
  times the brightness it has at the same angle under a high sun), but over
  land the veil is the air's. Adding another 1.5 times the index past
  110–130° of phase gives both to Meteosat-9, and leaves Greece at sunrise
  (phase 88°) to MTG-I1.
- **The facing ramp from 110° over land as over sea** (until 2026-12-09):
  under a high sun a view at a phase of 95–110° shows clear sea milky, and
  it kept the Bay of Bengal at 09:00, 43.5% of its dark sea lifted more than
  20 levels. Starting the ramp 15° lower everywhere fixed the sea but handed
  land to Meteosat-9's 3 km where the slanted view kept its detail (inland
  southern Africa at 05:00, 5.79 to 5.47); over water only, 31.3% in the Bay
  and the land as before. A ramp from 95° at any sun handed dusk to
  Meteosat-9's night layer (8 points more lift at 16:00).
- **A haze penalty that flattens as the measurements do**, 60° · ln(1 +
  0.45 (index − 1)): it fits the excess brightness within 4 levels up to an
  index of 8, but lifted 1–2 points more of the dark sea than the linear
  one with the phase faded in.
- **Haze by air mass alone, without the phase**: the hot spot stayed, MTG-I1
  with the afternoon sun behind it, 21% of the dark sea of 10 to 110°E lifted
  more than 20 levels at 13:00 on 2026-11-24 against 12% with it.
- **The penalties from a sun of −2° (haze) and 0° (glint)** (until
  2026-12-13): below a sun of 4° the Renderings show only their night layer,
  so the penalties chose between infrared pictures, and Meteosat-9's 3 km took
  a strip along the terminator from MTG-I1's 1 km, with a pale blue sheet of
  false low cloud over Arabia and northern India (blue − red 17.8–33.9 levels
  on land under a sun of −2° to 4°, against 15.4–24.9 with the day layer, on
  five Slots at zoom 7).
- **The penalties faded in with the Recipe's day layer, from a sun of 4°
  to 8°** (2026-12-13): they crossed at a sun of 4–5°, inside the day
  layer's ramp, and the 5° feather drew a line of the slanted view's
  twilight colour along the dusk (99°E, 35°S at 12:00 that day).
- **The selections by day and by night mixed over that ramp**: the slanted
  view's twilight colour lay across all of it, a brown band as wide as the
  ramp (2026-11-28 12:00, 90–100°E).
- **By night, each view ranked by its infrared pixel** (1 km for MTG-I1,
  2 km for GOES and Himawari, 3 km for Meteosat-9, as the night layer's
  clouds are made): Meteosat-9 took the night east of India from Himawari,
  and its storms went soft, the mean luminance gradient over 75–95°E,
  20°S–25°N 5.25 against 5.78 (2026-11-17 16:00). SEVIRI's 3 km looks
  coarser than Himawari's 2 km seen at 60°, more than the pixel sizes say,
  so the colour pixel ranks by night too.
- **An offset of 5° and a floor of 55° by day on Meteosat-9's rank**:
  simpler, but a rule for one satellite; the slanted views it handed over
  were not judged by what they saw.

## Consequences

Joined again from the stored Renderings of 12 Slots (2026-11-17 to 11-28)
with the rules as they stand on 2026-12-10:

- Meteosat-9 keeps 25–54% of 10 to 110°E, against 61–76% by the steepest
  view and 13–26% by pixel size alone. Visible detail by day, as the mean
  luminance gradient, is 0.8–2.3 times the steepest view's by zone, the
  middle half 1.0–1.4, against 1.0–2.8 (1.4–2.0) by pixel size alone; where
  a neighbour's view is hazy the steep one is kept. It falls below the
  steepest view's only over India at 03:00 (75–83°E, 0.83–0.85).
- The colour difference along Meteosat-9's Seams is 20–33 levels with MTG-I1
  and 20–34 with Himawari, against 15–29 and 18–36 by the steepest view and
  29–66 and 19–68 by pixel size alone. Most of what remains is the
  difference between a steep and a slanted view at the same place.
- On dark sea the Mosaic lies more than 20 levels above the darkest
  Rendering on 4.5–20% of it by day, against 2–15% by the steepest view and
  37–85% by pixel size alone. At dawn it is 4.5–5.4% against 13–15%:
  Meteosat-9's own dawn glint goes to a clear neighbour. From 06:00 to 10:00
  it is 10–16% against 2–8%: haze up to an index of 1 is let through, about
  9 levels on clear sea, for the neighbours' finer pixels. At 14:00–15:00 it
  is 19–20% against 13–15%.
- Over the Bay of Bengal, on the flow's own Slots of 2026-12-10, 0.1–24% of
  the dark sea lies more than 20 levels above `geo`'s (04:00 to 10:00),
  against 10–36% on 12-08 and 12-09, before the facing ramp started lower
  over water; the land's detail did not change.
- The glint and haze penalties apply at every Seam. At the Atlantic Seam
  at 12:00 on 2026-11-28 the haze penalty gave GOES-East's clearer view of
  the hazy north-west Atlantic to it; no new line showed.
- Where Meteosat-9's glint core goes to a neighbour seen at 70–76°, both
  views carry a full penalty and blend at their weight floor: a mottled
  edge around the disk, in place of a flat grey one.
- Joining a Slot took about a third longer: 380–430 s on the test stack from
  2026-11-30, against 288–297 s by pixel size alone (11-25 to 11-28). From
  2026-12-12 to 12-13 it took 253–377 s, median 362 s. The
  haze penalty is worked out for every satellite that sees a chunk where the
  sun is up.
- `docs/coverage/core.js` copies best-view selection (`pixelRank`,
  `viewPenalty`, `shares`). Until 2026-12-14 the page also offered the rules
  tried against it (steepest view, floors, offsets) as variants; they were
  removed with nothing in the join to match.

"""The static STAC catalogue beside the Mosaics.

It is plain JSON with relative links, so the whole tree can be moved or
served from any prefix:

    catalog.json                      the root
    latest.json                       the newest Slot, for clients that want only that
    mosaic/collection.json            the Collection, which lists every Item
    mosaic/2026/11/10/<id>.json       one Item per Slot, beside its <id>.tif

The catalogue is the record of which Slots are done (ADR 0003). It is kept
in a store (``georing.storage``): a directory or an S3 bucket.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from georing.satellites import attribution
from georing.storage import JSON, Bucket, Directory

STAC_VERSION = "1.1.0"
COG = "image/tiff; application=geotiff; profile=cloud-optimized"
# Web Mercator ends at 85.05 degrees.
WORLD = [-180.0, -85.0511, 180.0, 85.0511]


def to_slot(when: datetime | None) -> datetime:
    """Return the Slot ``when`` falls in: its full clock hour in UTC. None means now."""
    when = when or datetime.now(UTC)
    when = when.replace(tzinfo=UTC) if when.tzinfo is None else when.astimezone(UTC)
    return when.replace(minute=0, second=0, microsecond=0)


def stamp(slot: datetime) -> str:
    """Return the Slot time as it appears in file names."""
    return f"{slot:%Y%m%dT%H%MZ}"


def mosaic_id(slot: datetime) -> str:
    """Return the id of a Slot's Mosaic, which is also its file name without the suffix."""
    return f"georing_mosaic_{stamp(slot)}"


def day_path(slot: datetime) -> str:
    """Return the folder of the Mosaics of a Slot's day, relative to the catalogue root."""
    return f"mosaic/{slot:%Y/%m/%d}"


def mosaic_item(
    slot: datetime,
    disks: list[str],
    missing: list[str],
    partial: dict[str, float] | None = None,
    image: str | None = None,
    created: datetime | None = None,
) -> dict:
    """Return the Item of a Mosaic: which Disks it was built from, and whose data they are.

    ``partial`` holds the Disks whose Renderings lack part of their disk, and
    the share each lacks. ``image`` names the Mosaic's file beside the Item;
    it defaults to the Item's own name.
    """
    west, south, east, north = WORLD
    return {
        "type": "Feature",
        "stac_version": STAC_VERSION,
        "id": mosaic_id(slot),
        "collection": "mosaic",
        "geometry": {
            "type": "Polygon",
            "coordinates": [[[west, south], [east, south], [east, north], [west, north], [west, south]]],
        },
        "bbox": WORLD,
        "properties": {
            "datetime": _iso(slot),
            "created": _iso(created or datetime.now(UTC)),
            "georing:disks": disks,
            "georing:missing_disks": missing,
            "georing:partial_disks": partial or {},
            "georing:attribution": attribution(disks, slot.year),
        },
        "assets": {
            "image": {"href": f"./{image or mosaic_id(slot) + '.tif'}", "type": COG, "roles": ["data", "visual"]}
        },
        "links": [
            {"rel": "root", "href": "../../../../catalog.json", "type": JSON},
            {"rel": "parent", "href": "../../../collection.json", "type": JSON},
            {"rel": "collection", "href": "../../../collection.json", "type": JSON},
        ],
    }


def _image_of(item: dict) -> str:
    """Return the name of the Mosaic's file that ``item`` points to, beside the Item."""
    return item["assets"]["image"]["href"].removeprefix("./")


def _iso(when: datetime) -> str:
    return when.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _slot_of(key: str) -> datetime:
    """Return the Slot of the Item at ``key``, read off its name."""
    return datetime.strptime(key.rsplit("_", 1)[-1], "%Y%m%dT%H%MZ.json").replace(tzinfo=UTC)


class Catalogue:
    """The catalogue and the Mosaics in one store."""

    def __init__(self, store: Directory | Bucket):
        self.store = store

    def mosaic(self, slot: datetime) -> dict | None:
        """Return the Mosaic Item of ``slot``, or None if the Slot is not done.

        The Item is written after its image, so an Item means both are there.
        """
        return self.store.read_json(f"{day_path(slot)}/{mosaic_id(slot)}.json")

    def disks(self, slot: datetime) -> list[str] | None:
        """Return contributing positions, or None if the Slot has no Item."""
        item = self.mosaic(slot)
        return item["properties"]["georing:disks"] if item is not None else None

    def items(self) -> list[str]:
        """Return the keys of every Item, oldest Slot first."""
        return [
            key
            for key in self.store.list("mosaic/")
            if key.rsplit("/", 1)[-1].startswith("georing_") and key.endswith(".json")
        ]

    def publish(
        self, slot: datetime, local: Path, disks: list[str], missing: list[str], partial: dict[str, float] | None = None
    ) -> None:
        """Put the Mosaic of ``slot`` at ``local`` in its place and write its Item beside it (`mosaic_item`).

        A first build's image is named after its Item. A rebuild's gets a name
        of its own, with when it was built: the old Item and the old image stay
        as they were until the new image is whole, a reader never gets the new
        file under a name it read the old one by, and a cache in front of the
        bucket holds nothing under the new name. The old image is left, as
        every product is, to whatever removes them (plan, "Catalogue and
        storage"); a reader that read the old Item can still read it.
        """
        folder = day_path(slot)
        previous = self.mosaic(slot)
        created = datetime.now(UTC)
        image = f"{mosaic_id(slot)}.tif" if previous is None else f"{mosaic_id(slot)}_built{created:%Y%m%dT%H%M%SZ}.tif"
        self.store.put_file(local, f"{folder}/{image}", COG)
        self.store.write_json(
            f"{folder}/{mosaic_id(slot)}.json", mosaic_item(slot, disks, missing, partial, image, created)
        )

    def index(self) -> dict:
        """Rewrite the Collection, the root and ``latest.json``.

        The Collection lists every Item. The list is read off the store each
        time, so it holds what is there: also after a rebuild, a backfill or a
        lifecycle rule that removed old Mosaics.

        Each item link carries its Item's ``datetime`` (STAC Common Metadata,
        which STAC 1.1 allows on links), so a client builds the timeline from
        the Collection alone. It is read off the key, which ``publish`` names
        after that same ``datetime``, so the Items need not be fetched.
        """
        items = self.items()
        self.store.write_json(
            "mosaic/collection.json",
            {
                "type": "Collection",
                "stac_version": STAC_VERSION,
                "id": "mosaic",
                "description": "The satellites' views of one Slot joined on one global grid: "
                "Web Mercator, 611 m per pixel.",
                "license": "other",
                "extent": {
                    "spatial": {"bbox": [WORLD]},
                    "temporal": {"interval": [[_iso(_slot_of(items[0])), _iso(_slot_of(items[-1]))]]},
                },
                "links": [
                    {"rel": "root", "href": "../catalog.json", "type": JSON},
                    {"rel": "parent", "href": "../catalog.json", "type": JSON},
                    *(
                        {
                            "rel": "item",
                            "href": f"./{key.removeprefix('mosaic/')}",
                            "type": "application/geo+json",
                            "datetime": _iso(_slot_of(key)),
                        }
                        for key in items
                    ),
                ],
            },
        )
        self.store.write_json(
            "catalog.json",
            {
                "type": "Catalog",
                "stac_version": STAC_VERSION,
                "id": "georing",
                "description": "Hourly colour imagery of the whole Earth from geostationary satellites.",
                "links": [
                    {"rel": "root", "href": "./catalog.json", "type": JSON},
                    {"rel": "child", "href": "./mosaic/collection.json", "type": JSON},
                ],
            },
        )
        newest = self.store.read_json(items[-1])
        latest = {
            "slot": newest["properties"]["datetime"],
            "item": items[-1],
            "mosaic": f"{items[-1].rsplit('/', 1)[0]}/{_image_of(newest)}",
            "disks": newest["properties"]["georing:disks"],
            "missing_disks": newest["properties"]["georing:missing_disks"],
            "updated": _iso(datetime.now(UTC)),
        }
        self.store.write_json("latest.json", latest)
        return {"latest": latest["slot"]}

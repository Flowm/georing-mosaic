"""The Satellite set: the positions that contribute Disks, and where each Disk comes from."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from typing import ClassVar


@dataclass(frozen=True)
class Satellite:
    """One position of the Satellite set."""

    position: str
    platform: str
    reader: str
    # Its colour bands' pixel straight down, in km, as the join ranks its view
    # (georing.mosaic.seam_rank): the others' blue and green are 1 km.
    pixel_km: float = 1.0


@dataclass(frozen=True)
class InBucket(Satellite):
    """A position whose Disks are in an anonymous S3 bucket in us-east-1."""

    bucket: str = ""
    # Whose data it is, as the credit names them; NOAA distributes it.
    provider: ClassVar[str] = ""

    def prefix(self, slot: datetime) -> str:
        """Return the bucket prefix holding the Disk that starts at ``slot``."""
        raise NotImplementedError

    def key_pattern(self, slot: datetime) -> re.Pattern[str]:
        """Return the pattern matching the Disk's files under :meth:`prefix`.

        Its named groups, ``band`` and for some ``segment``, say which of
        the Disk's files a key is (:meth:`file_ids`).
        """
        raise NotImplementedError

    def file_ids(self) -> frozenset[tuple[str, ...]]:
        """Return the files a whole Disk is made of, as the groups of :meth:`key_pattern` name them."""
        raise NotImplementedError


@dataclass(frozen=True)
class InDataStore(Satellite):
    """A Meteosat position: its Disks are products in the EUMETSAT Data Store, which wants a key."""

    collections: tuple[str, ...] = ()
    # The product's files that make the Disk, by their names.
    entries: str = ""
    # A single file, or numbered chunks 1 through this many in each collection.
    chunks_per_product: int | None = None


@dataclass(frozen=True)
class Goes(InBucket):
    """A GOES position: one NetCDF file per band per scan."""

    number: int = 0
    bands: tuple[str, ...] = ("C01", "C02", "C03", "C07", "C13")

    provider: ClassVar[str] = "NOAA"

    def prefix(self, slot: datetime) -> str:
        return f"ABI-L1b-RadF/{slot:%Y/%j/%H}/"

    def key_pattern(self, slot: datetime) -> re.Pattern[str]:
        bands = "|".join(self.bands)
        return re.compile(
            rf"OR_ABI-L1b-RadF-M\d(?P<band>{bands})"
            rf"_G{self.number}_s{slot:%Y%j%H%M}\d{{3}}_.*\.nc$"
        )

    def file_ids(self) -> frozenset[tuple[str, ...]]:
        return frozenset((band,) for band in self.bands)


@dataclass(frozen=True)
class Himawari(InBucket):
    """Himawari: ten bz2 segments per band."""

    number: int = 9
    bands: tuple[str, ...] = ("B01", "B02", "B03", "B04", "B07", "B13")

    provider: ClassVar[str] = "JMA, via NOAA"

    def prefix(self, slot: datetime) -> str:
        return f"AHI-L1b-FLDK/{slot:%Y/%m/%d/%H%M}/"

    def key_pattern(self, slot: datetime) -> re.Pattern[str]:
        bands = "|".join(self.bands)
        return re.compile(
            rf"HS_H{self.number:02d}_{slot:%Y%m%d_%H%M}_(?P<band>{bands})"
            rf"_FLDK_R\d\d_S(?P<segment>\d\d)10\.DAT\.bz2$"
        )

    def file_ids(self) -> frozenset[tuple[str, ...]]:
        return frozenset((band, f"{segment:02d}") for band in self.bands for segment in range(1, 11))


SATELLITE_SET: tuple[Satellite, ...] = (
    Goes("goes-east", "GOES-19", "abi_l1b", bucket="noaa-goes19", number=19),
    Goes("goes-west", "GOES-18", "abi_l1b", bucket="noaa-goes18", number=18),
    Himawari("himawari", "Himawari-9", "ahi_hsd", bucket="noaa-himawari9"),
    InDataStore(
        "meteosat-0",
        "MTG-I1",
        "fci_l1c_nc",
        # Normal resolution and high resolution: 40 body chunks each. satpy
        # cannot open the trailer chunk, so it is left out.
        collections=("EO:EUM:DAT:0662", "EO:EUM:DAT:0665"),
        entries=r"-BODY-.*?(?P<chunk>\d{4})\.nc$",
        chunks_per_product=40,
    ),
    InDataStore(
        "meteosat-iodc",
        "Meteosat-9",
        "seviri_l1b_native",
        # Indian Ocean Data Coverage: one native-format file per scan.
        collections=("EO:EUM:DAT:MSG:HRSEVIRI-IODC",),
        entries=r"\.nat$",
        pixel_km=3.0,
    ),
)


def attribution(positions: list[str], year: int) -> list[str]:
    """Return the credit lines the providers of ``positions``' data ask for, for a Mosaic of ``year``.

    The satellites NOAA distributes share one line, grouped by provider and
    with NOAA's disclaimer once; EUMETSAT's line is the policy's own wording
    and names no satellite.
    """
    used = [sat for sat in SATELLITE_SET if sat.position in positions]
    by_provider: dict[str, list[str]] = {}
    for sat in used:
        if isinstance(sat, InBucket):
            by_provider.setdefault(sat.provider, []).append(sat.platform)
    lines = []
    if by_provider:
        named = " ".join(f"{', '.join(platforms)}: {who}." for who, platforms in by_provider.items())
        lines.append(f"{named} No endorsement by NOAA is implied.")
    if any(isinstance(sat, InDataStore) for sat in used):
        lines.append(f"Contains modified EUMETSAT Meteosat data {year}")
    return lines


def by_position(position: str) -> Satellite:
    """Return the satellite serving ``position``."""
    for sat in SATELLITE_SET:
        if sat.position == position:
            return sat
    raise KeyError(position)

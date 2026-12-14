"""Download the files of one Disk to the scratch directory."""

from __future__ import annotations

import os
import re
import shutil
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path

from georing.satellites import InBucket, InDataStore, by_position


class DiskMissing(RuntimeError):
    """The source does not hold a complete Disk for the Slot."""


def download_disk(position: str, slot: str, dest: str) -> None:
    """Download the Disk of ``position`` that starts at ``slot`` into ``dest``.

    Files already present at their full size are kept. Raises ``DiskMissing``
    while the source does not hold the whole Disk.
    """
    out = Path(dest)
    out.mkdir(parents=True, exist_ok=True)
    _disk(position, datetime.fromisoformat(slot), out)


def _disk(position: str, slot: datetime, out: Path | None = None) -> None:
    """Check that the source holds a whole Disk, fetching its files if asked."""
    sat = by_position(position)
    if isinstance(sat, InBucket):
        s3 = _s3()
        objects = _bucket_objects(s3, sat, slot)
        if out is not None:
            # Keep downloading the bands that have arrived between polls.
            _from_bucket(s3, sat, slot, objects, out)
        expected = len(sat.file_ids())
        if len(objects) != expected:
            raise DiskMissing(f"{position}: {len(objects)} of {expected} files for {slot.isoformat()}")
    else:
        entries = _eumetsat_entries(sat, slot)
        if out is not None:
            _from_eumetsat(sat, entries, out)


def poll_disk(position: str, slot: str, dest: str) -> str | None:
    """Download the Disk as ``download_disk`` does; return None, or what the source still lacks.

    The step the flow asks with, minute after minute: a Disk that is not
    there yet is the usual answer and not an error.
    """
    try:
        download_disk(position, slot, dest)
    except DiskMissing as lacking:
        return str(lacking)
    return None


def disk_available(position: str, slot: datetime) -> bool:
    """Return whether the source holds the whole Disk of ``position`` for ``slot``."""
    try:
        _disk(position, slot)
        return True
    except DiskMissing:
        return False


def disks_available(wanted: dict[str, list[str]]) -> dict[str, list[str]]:
    """Return, of the Disks asked for by Slot time, those their sources hold whole.

    A source that cannot be asked counts as not holding the Disk.
    """
    found = {}
    for slot, positions in wanted.items():
        available = []
        for position in positions:
            try:
                if disk_available(position, datetime.fromisoformat(slot)):
                    available.append(position)
            except Exception as error:  # noqa: BLE001 (whatever the source's client raises)
                print(f"Could not ask for the Disk of {position} for {slot}: {error!r}", file=sys.stderr)
        if available:
            found[slot] = available
    return found


def _s3():
    import boto3
    from botocore import UNSIGNED
    from botocore.config import Config

    return boto3.client(
        "s3",
        region_name="us-east-1",
        config=Config(signature_version=UNSIGNED, max_pool_connections=16),
    )


def _bucket_objects(s3, sat: InBucket, slot: datetime) -> list[dict]:
    """Return the objects of the Disk's files that the bucket holds, one for each (`InBucket.file_ids`).

    Counting the files a pattern matches is not enough: two productions of
    one band and none of another would pass as a whole Disk. Of two, the
    later is taken; their names sort by when each was made.
    """
    pattern = sat.key_pattern(slot)
    expected = sat.file_ids()
    chosen: dict[tuple[str, ...], dict] = {}
    for page in s3.get_paginator("list_objects_v2").paginate(
        Bucket=sat.bucket, Prefix=sat.prefix(slot)
    ):
        for obj in page.get("Contents", []):
            if not (match := pattern.search(obj["Key"])):
                continue
            file_id = tuple(group for _, group in sorted(match.groupdict().items()))
            if file_id in expected and obj["Key"] > chosen.get(file_id, {}).get("Key", ""):
                chosen[file_id] = obj
    return list(chosen.values())


def _remove_superseded(out: Path, pattern: re.Pattern[str], names: set[str]) -> None:
    """Keep only the selected productions among this Disk's files."""
    for path in out.iterdir():
        if pattern.search(path.name) and path.name not in names:
            path.unlink()


def _from_bucket(s3, sat: InBucket, slot: datetime, objects: list[dict], out: Path) -> None:
    names = {obj["Key"].rsplit("/", 1)[-1] for obj in objects}
    _remove_superseded(out, sat.key_pattern(slot), names)

    def fetch(obj: dict) -> None:
        path = out / obj["Key"].rsplit("/", 1)[-1]
        if path.exists() and path.stat().st_size == obj["Size"]:
            return
        # boto3 writes under another name and renames when the file is whole.
        s3.download_file(sat.bucket, obj["Key"], str(path))

    with ThreadPoolExecutor(8) as pool:
        list(pool.map(fetch, objects))


def _eumetsat_entries(sat: InDataStore, slot: datetime) -> list[tuple]:
    """Return ``(product, entry)`` for every file of the Disk in the Data Store."""
    import eumdac

    token = eumdac.AccessToken(
        (os.environ["EUMETSAT_CONSUMER_KEY"], os.environ["EUMETSAT_CONSUMER_SECRET"])
    )
    store = eumdac.DataStore(token)

    pattern = re.compile(sat.entries)
    jobs = []
    for collection_id in sat.collections:
        found = store.get_collection(collection_id).search(
            dtstart=slot, dtend=slot + timedelta(minutes=10)
        )
        # The scan that starts on the hour: sensing begins seconds past it.
        products = [
            p for p in found
            if slot <= p.sensing_start.replace(tzinfo=slot.tzinfo) < slot + timedelta(minutes=1)
        ]
        # A scan cut short is a PART product, of a few seconds. Of two whole
        # ones the later made is taken: the name says when.
        whole = [p for p in products if "-PART-" not in str(p)]
        if not whole:
            partial = f", {len(products)} cut short" if products else ""
            raise DiskMissing(f"{sat.position}: no whole product in {collection_id}{partial}")
        product = max(whole, key=str)
        entries = [match for e in product.entries if (match := pattern.search(e))]
        if count := sat.chunks_per_product:
            chunks = {int(match["chunk"]) for match in entries}
            if len(entries) != count or chunks != set(range(1, count + 1)):
                raise DiskMissing(f"{sat.position}: expected chunks 1 to {count} in {collection_id}")
        elif len(entries) != 1:
            raise DiskMissing(f"{sat.position}: expected one file in {collection_id}")
        jobs.extend((product, match.string) for match in entries)
    if len({Path(entry).name for _, entry in jobs}) != len(jobs):
        raise DiskMissing(f"{sat.position}: duplicate file names across collections")
    return jobs


def _from_eumetsat(sat: InDataStore, jobs: list[tuple], out: Path) -> None:
    names = {Path(entry).name for _, entry in jobs}
    _remove_superseded(out, re.compile(sat.entries), names)

    def fetch(job) -> None:
        product, entry = job
        path = out / entry.rsplit("/", 1)[-1]
        if path.exists():
            return
        part = path.with_name(path.name + ".part")
        with product.open(entry=entry) as src, open(part, "wb") as dst:
            shutil.copyfileobj(src, dst, 1 << 20)
        part.rename(path)

    with ThreadPoolExecutor(4) as pool:
        list(pool.map(fetch, jobs))

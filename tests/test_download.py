import io
from datetime import UTC, datetime
from pathlib import Path

import pytest

from georing import download

SLOT = datetime(2026, 11, 10, 18, tzinfo=UTC)
PREFIX = "ABI-L1b-RadF/2026/314/18/"


def goes_key(band: str, created: str = "20263141809550", start: str = "20263141800203") -> str:
    return f"{PREFIX}OR_ABI-L1b-RadF-M6{band}_G19_s{start}_e20263141809512_c{created}.nc"


class FakeS3:
    """A bucket of the given keys, each holding its own name."""

    def __init__(self, keys: list[str]):
        self.keys = keys
        self.fetched: list[str] = []

    def get_paginator(self, operation):
        return self

    def paginate(self, Bucket, Prefix):
        yield {"Contents": [{"Key": k, "Size": len(k)} for k in self.keys if k.startswith(Prefix)]}

    def download_file(self, bucket, key, path):
        self.fetched.append(key)
        Path(path).write_text(key)


@pytest.fixture
def bucket(monkeypatch):
    s3 = FakeS3([goes_key(band) for band in ("C01", "C02", "C03", "C07", "C13")])
    monkeypatch.setattr(download, "_s3", lambda: s3)
    return s3


def test_a_disk_is_its_needed_bands_of_the_scan_on_the_hour(bucket, tmp_path):
    bucket.keys += [goes_key("C05"), goes_key("C02", start="20263141810203")]

    download.download_disk("goes-east", SLOT.isoformat(), str(tmp_path))

    assert sorted(p.name[18:21] for p in tmp_path.iterdir()) == ["C01", "C02", "C03", "C07", "C13"]
    assert not list(tmp_path.glob("*.part"))
    assert download.disk_available("goes-east", SLOT)


def test_a_disk_with_a_band_missing_is_not_there_yet(bucket, tmp_path):
    bucket.keys.remove(goes_key("C13"))
    assert not download.disk_available("goes-east", SLOT)
    with pytest.raises(download.DiskMissing, match="4 of 5 files"):
        download.download_disk("goes-east", SLOT.isoformat(), str(tmp_path))
    assert "4 of 5 files" in download.poll_disk("goes-east", SLOT.isoformat(), str(tmp_path))

    bucket.keys.append(goes_key("C13"))
    assert download.poll_disk("goes-east", SLOT.isoformat(), str(tmp_path)) is None


def test_the_sources_are_asked_for_many_disks_and_one_that_fails_is_skipped(bucket, monkeypatch):
    def disk_available(position, slot):
        if position == "meteosat-0":
            raise ConnectionError("no answer")
        return position != "himawari"

    monkeypatch.setattr(download, "disk_available", disk_available)
    asked = {SLOT.isoformat(): ["goes-east", "himawari", "meteosat-0"], "2026-11-10T17:00:00+00:00": ["himawari"]}
    assert download.disks_available(asked) == {SLOT.isoformat(): ["goes-east"]}


def test_a_file_already_on_disk_at_its_full_size_is_not_fetched_again(bucket, tmp_path):
    download.download_disk("goes-east", SLOT.isoformat(), str(tmp_path))
    assert len(bucket.fetched) == 5
    bucket.fetched.clear()
    (tmp_path / goes_key("C01").rsplit("/", 1)[-1]).write_text("cut short")

    download.download_disk("goes-east", SLOT.isoformat(), str(tmp_path))

    assert bucket.fetched == [goes_key("C01")]


def test_two_productions_of_one_band_do_not_stand_in_for_another(bucket, tmp_path):
    bucket.keys.remove(goes_key("C13"))
    bucket.keys.append(goes_key("C01", created="20263141812000"))
    assert not download.disk_available("goes-east", SLOT)
    with pytest.raises(download.DiskMissing, match="4 of 5 files"):
        download.download_disk("goes-east", SLOT.isoformat(), str(tmp_path))


def test_of_two_productions_of_a_band_the_later_is_taken_and_the_earlier_removed(bucket, tmp_path):
    download.download_disk("goes-east", SLOT.isoformat(), str(tmp_path))
    later = goes_key("C01", created="20263141812000")
    bucket.keys.append(later)
    assert download.disk_available("goes-east", SLOT)

    download.download_disk("goes-east", SLOT.isoformat(), str(tmp_path))

    assert sorted(p.name for p in tmp_path.glob("*C01*")) == [later.rsplit("/", 1)[-1]]
    assert len(list(tmp_path.iterdir())) == 5


def test_a_himawari_disk_is_each_segment_of_each_band(monkeypatch):
    prefix = "AHI-L1b-FLDK/2026/11/10/1800/"
    keys = [
        f"{prefix}HS_H09_20261110_1800_{band}_FLDK_R10_S{segment:02d}10.DAT.bz2"
        for band in ("B01", "B02", "B03", "B04", "B07", "B13")
        for segment in range(1, 11)
    ]
    s3 = FakeS3(keys)
    monkeypatch.setattr(download, "_s3", lambda: s3)
    assert download.disk_available("himawari", SLOT)
    # One segment twice, at another resolution, and another not at all.
    s3.keys = [k for k in keys if "B13_FLDK_R10_S0410" not in k] + [keys[0].replace("_R10_", "_R20_")]
    assert not download.disk_available("himawari", SLOT)


class FakeProduct:
    def __init__(self, name: str, start: datetime, bodies: int):
        self.name, self.sensing_start = name, start.replace(tzinfo=None)
        self.entries = [f"{name}-BODY-{i:04d}.nc" for i in range(1, bodies + 1)]

    def open(self, entry):
        return io.BytesIO(entry.encode())

    def __str__(self):
        return self.name


def data_store(monkeypatch, products: list[FakeProduct] | dict[str, list[FakeProduct]]):
    import sys
    import types

    def collection(collection_id):
        found = products[collection_id] if isinstance(products, dict) else products
        return types.SimpleNamespace(search=lambda dtstart, dtend: found)

    store = types.SimpleNamespace(get_collection=collection)
    eumdac = types.SimpleNamespace(AccessToken=lambda credentials: None, DataStore=lambda token: store)
    monkeypatch.setitem(sys.modules, "eumdac", eumdac)
    monkeypatch.setenv("EUMETSAT_CONSUMER_KEY", "key")
    monkeypatch.setenv("EUMETSAT_CONSUMER_SECRET", "secret")


def test_a_meteosat_scan_cut_short_is_passed_over_for_the_whole_one(monkeypatch):
    start = SLOT.replace(second=7)
    part = FakeProduct("FCI-1C-RRAD-FDHSI-FD-PART-x_C_EUMT_20261110180331", start, 1)
    data_store(monkeypatch, [part])
    assert not download.disk_available("meteosat-0", SLOT)
    with pytest.raises(download.DiskMissing, match="no whole product .* 1 cut short"):
        download._eumetsat_entries(download.by_position("meteosat-0"), SLOT)

    whole = FakeProduct("FCI-1C-RRAD-FDHSI-FD--x_C_EUMT_20261110181013", start, 40)
    normal, high = download.by_position("meteosat-0").collections
    data_store(monkeypatch, {normal: [part, whole], high: [FakeProduct("HRFI", start, 40)]})
    assert download.disk_available("meteosat-0", SLOT)


@pytest.mark.parametrize("counts", [(39, 41), (40, 40)])
def test_fci_needs_every_chunk_in_each_collection(monkeypatch, tmp_path, counts):
    normal, high = download.by_position("meteosat-0").collections
    first = FakeProduct("FDHSI", SLOT, counts[0])
    if counts == (40, 40):
        first.entries[-1] = first.entries[0]
    data_store(monkeypatch, {normal: [first], high: [FakeProduct("HRFI", SLOT, counts[1])]})
    assert not download.disk_available("meteosat-0", SLOT)
    with pytest.raises(download.DiskMissing, match="chunks"):
        download.download_disk("meteosat-0", SLOT.isoformat(), str(tmp_path))


def test_a_republished_meteosat_disk_replaces_the_interrupted_one(monkeypatch, tmp_path):
    normal, high = download.by_position("meteosat-0").collections
    first = FakeProduct("FDHSI-1", SLOT, 40)
    later = FakeProduct("FDHSI-2", SLOT, 40)
    other = FakeProduct("HRFI", SLOT, 40)
    data_store(monkeypatch, {normal: [first, later], high: [other]})
    for entry in first.entries[:-1]:
        (tmp_path / entry).touch()
    download.download_disk("meteosat-0", SLOT.isoformat(), str(tmp_path))
    assert {p.name for p in tmp_path.iterdir()} == set(later.entries + other.entries)
